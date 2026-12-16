"""
Gestión unificada de sesiones persistentes de navegador (Chromium `launch_persistent_context`
+ respaldo `storage_state` en JSON + estado en MongoDB) y selección de CV acorde a la vacante.

Centraliza la arquitectura común de automatización para todos los portales:
1. Contexto Chromium aislado por `(usuario_id, plataforma)` que guarda Cookies SQLite, LocalStorage
   e IndexedDB en disco para evitar que el usuario tenga que volver a registrarse o iniciar sesión.
2. Bloqueo por archivo (`fcntl.flock`) + `asyncio.Lock` + limpieza de `SingletonLock` huérfanos.
3. Limpieza opcional de tokens OIDC vencidos y sembrado incremental de cookies desde `storage_state`.
4. Selección automática del CV más afín de MongoDB según el puesto y descripción de la vacante.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import shutil
import sys
import threading
import time
from typing import Any, Dict, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
QDRANT_DB_DIR = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
for _p in (BASE_DIR, QDRANT_DB_DIR):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import Prueba_registrar_usuario as pru

try:
    from usuarios_db import db_obtener_usuario_por_id
except Exception:
    db_obtener_usuario_por_id = None  # type: ignore

_DISK_CACHE_BYTES = 64 * 1024 * 1024
_MEM_LOCKS_GUARD = threading.Lock()
_MEM_LOCKS: Dict[str, asyncio.Lock] = {}


def obtener_profile_dir_plataforma(
    usuario_id: str = "default_user",
    plataforma: str = "trabajosdiarios",
    state_path: Optional[str] = None,
) -> str:
    """Devuelve el directorio persistente de perfil Chromium aislado para `(usuario_id, plataforma)`."""
    uid = (usuario_id or "default_user").strip() or "default_user"
    plat = re.sub(r"[^a-zA-Z0-9_-]+", "_", (plataforma or "portal").strip().lower()) or "portal"
    default_state, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma=plat)
    base_dir = os.path.dirname(os.path.abspath(state_path or default_state))
    uid_slug = "default_user" if uid == "default_user" else pru._slug_seguro(uid)
    return os.path.join(base_dir, f"{plat}_{uid_slug}_chrome_profile")


def _limpiar_singleton_lock_huerfano(profile_dir: str) -> None:
    """Elimina bloqueos `SingletonLock` huérfanos si el proceso propietario ya terminó."""
    lock_link = os.path.join(profile_dir, "SingletonLock")
    try:
        if os.path.islink(lock_link):
            destino = os.readlink(lock_link)
            m = re.search(r"-(\d+)$", destino)
            if m:
                pid = int(m.group(1))
                try:
                    os.kill(pid, 0)
                    return
                except ProcessLookupError:
                    pass
                except PermissionError:
                    return
            for fn in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
                fp = os.path.join(profile_dir, fn)
                if os.path.lexists(fp):
                    try:
                        os.unlink(fp)
                    except OSError:
                        pass
    except Exception:
        pass


async def adquirir_lock_perfil(
    profile_dir: str,
    timeout_seg: float = 45.0,
) -> Tuple[asyncio.Lock, Any]:
    """Serializa el acceso por proceso e hilo al mismo perfil persistente Chromium."""
    os.makedirs(profile_dir, mode=0o700, exist_ok=True)
    with _MEM_LOCKS_GUARD:
        async_lock = _MEM_LOCKS.get(profile_dir)
        if async_lock is None:
            async_lock = asyncio.Lock()
            _MEM_LOCKS[profile_dir] = async_lock

    await async_lock.acquire()
    lock_file_path = f"{profile_dir}.lock"
    fh = None
    try:
        fh = open(lock_file_path, "w", encoding="utf-8")
        try:
            os.chmod(lock_file_path, 0o600)
        except Exception:
            pass
        deadline = time.monotonic() + timeout_seg
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Otro proceso está usando el perfil de navegador ({profile_dir}).")
                await asyncio.sleep(0.2)
        return async_lock, fh
    except Exception:
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass
        if async_lock.locked():
            async_lock.release()
        raise


def liberar_lock_perfil(lock_handle: Any) -> None:
    """Libera el bloqueo de archivo y el lock asyncio del perfil."""
    if not lock_handle:
        return
    try:
        async_lock, fh = lock_handle
    except Exception:
        return
    try:
        if fh is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                fh.close()
            except Exception:
                pass
    finally:
        try:
            if async_lock is not None and async_lock.locked():
                async_lock.release()
        except Exception:
            pass


def preparar_storage_state_json(
    state_path: Optional[str],
    limpiar_oidc_expirado: bool = False,
) -> Optional[Dict[str, Any]]:
    """Valida `storage_state` JSON en disco y purga tokens OIDC expirados si se indica."""
    if not state_path or not os.path.isfile(state_path):
        return None
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            raw_state = json.load(f)
        if not isinstance(raw_state, dict):
            return None
        cookies = raw_state.get("cookies")
        origins = raw_state.get("origins")
        if not (isinstance(cookies, list) and cookies) and not (isinstance(origins, list) and origins):
            return None
        if not limpiar_oidc_expirado:
            return raw_state

        ahora = time.time()
        origins_limpios = []
        for orig in (origins or []):
            if not isinstance(orig, dict):
                continue
            ls_items = []
            for item in (orig.get("localStorage") or []):
                if not isinstance(item, dict):
                    continue
                if str(item.get("name") or "").startswith("oidc.user:"):
                    try:
                        parsed = json.loads(item.get("value") or "{}")
                        exp = parsed.get("expires_at")
                        if not parsed.get("access_token") or (exp is not None and float(exp) <= ahora + 45):
                            continue
                    except Exception:
                        continue
                ls_items.append(item)
            origins_limpios.append({**orig, "localStorage": ls_items})
        return {**raw_state, "origins": origins_limpios}
    except Exception:
        return None


async def guardar_storage_state_completo(context, state_path: Optional[str]) -> None:
    """Guarda cookies, localStorage e IndexedDB en `state_path` (`0o600`)."""
    if not context or not state_path:
        return
    os.makedirs(os.path.dirname(os.path.abspath(state_path)), exist_ok=True)
    try:
        await context.storage_state(path=state_path, indexed_db=True, credentials=True)
    except TypeError:
        await context.storage_state(path=state_path)
    try:
        os.chmod(state_path, 0o600)
    except Exception:
        pass


async def abrir_contexto_persistente_plataforma(
    pw_ctx,
    usuario_id: str,
    plataforma: str,
    *,
    headless: bool = True,
    state_path: Optional[str] = None,
    mismo_correo: bool = True,
    locale: str = "es-DO",
    viewport: Optional[Dict[str, int]] = None,
    limpiar_oidc_expirado: bool = False,
) -> Tuple[Any, str, str, Any, bool]:
    """
    Abre un perfil persistente Chromium (`launch_persistent_context`) por `(usuario_id, plataforma)`.
    Si cambió el correo del usuario en MongoDB (`not mismo_correo`), limpia el perfil anterior.
    Retorna `(context, profile_dir, state_path_final, lock_handle, perfil_persistente_existia)`.
    """
    uid = (usuario_id or "default_user").strip() or "default_user"
    default_state, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma=plataforma)
    state_path_final = state_path or default_state
    os.makedirs(os.path.dirname(os.path.abspath(state_path_final)), exist_ok=True)
    profile_dir = obtener_profile_dir_plataforma(uid, plataforma=plataforma, state_path=state_path_final)

    if not mismo_correo and os.path.isdir(profile_dir):
        try:
            shutil.rmtree(profile_dir, ignore_errors=True)
        except Exception:
            pass

    seed_state = (
        preparar_storage_state_json(state_path_final, limpiar_oidc_expirado=limpiar_oidc_expirado)
        if mismo_correo
        else None
    )
    perfil_existia = os.path.exists(os.path.join(profile_dir, "Default", "Cookies"))

    lock_handle = await adquirir_lock_perfil(profile_dir)
    os.makedirs(profile_dir, mode=0o700, exist_ok=True)
    try:
        os.chmod(profile_dir, 0o700)
    except Exception:
        pass
    _limpiar_singleton_lock_huerfano(profile_dir)

    kwargs: Dict[str, Any] = {
        "headless": headless,
        "locale": locale,
        "viewport": viewport or {"width": 1366, "height": 900},
        "accept_downloads": False,
        "args": [f"--disk-cache-size={_DISK_CACHE_BYTES}"],
    }

    ctx = None
    try:
        try:
            ctx = await pw_ctx.chromium.launch_persistent_context(profile_dir, **kwargs)
        except Exception:
            candidatos = [{"channel": "chrome"}, {"channel": "chromium"}]
            for bin_name in ("google-chrome", "chromium", "chromium-browser"):
                res_bin = shutil.which(bin_name)
                if res_bin:
                    candidatos.append({"executable_path": res_bin})
            for p_bin in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
                if os.path.exists(p_bin):
                    candidatos.append({"executable_path": p_bin})
            last_err = None
            for extra in candidatos:
                try:
                    ctx = await pw_ctx.chromium.launch_persistent_context(profile_dir, **{**kwargs, **extra})
                    break
                except Exception as exc:
                    last_err = exc
            if ctx is None and last_err is not None:
                raise last_err
    except Exception:
        liberar_lock_perfil(lock_handle)
        raise

    if isinstance(seed_state, dict) and seed_state.get("cookies"):
        try:
            if not perfil_existia:
                await ctx.add_cookies(seed_state["cookies"])
            else:
                existentes = {
                    (c.get("name"), c.get("domain"), c.get("path"))
                    for c in await ctx.cookies()
                }
                faltantes = [
                    c for c in seed_state["cookies"]
                    if (c.get("name"), c.get("domain"), c.get("path")) not in existentes
                ]
                if faltantes:
                    await ctx.add_cookies(faltantes)
        except Exception:
            pass

    return ctx, profile_dir, state_path_final, lock_handle, perfil_existia


async def cerrar_contexto_persistente(
    context: Any = None,
    browser: Any = None,
    lock_handle: Any = None,
) -> None:
    """Cierra limpiamente contexto/navegador y libera el bloqueo del perfil en disco."""
    try:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        elif context is not None:
            try:
                await context.close()
            except Exception:
                pass
    finally:
        liberar_lock_perfil(lock_handle)


def consultar_registro_plataforma_bd(
    usuario_doc: Optional[Dict[str, Any]],
    plataforma: str,
    email_objetivo: str = "",
) -> Tuple[bool, bool, Dict[str, Any]]:
    """
    Consulta en MongoDB si el usuario ya está registrado en `plataforma` para `email_objetivo`.
    Retorna `(cuenta_en_bd, mismo_correo, plat_guardada)`.
    """
    plat = (plataforma or "").strip().lower()
    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get(plat)
    if not isinstance(plat_guardada, dict):
        plat_guardada = {}
    plat_regs = (usuario_doc or {}).get("plataformas_registradas")
    if not isinstance(plat_regs, dict):
        plat_regs = {}

    correo_guardado = (plat_guardada.get("correo_usado") or "").strip().lower()
    mismo_correo = (not email_objetivo) or (not correo_guardado) or (correo_guardado == email_objetivo.strip().lower())
    if plat in plat_regs:
        reg_bool = bool(plat_regs.get(plat))
    else:
        reg_bool = bool(plat_guardada.get("registrada"))
    return bool(mismo_correo and reg_bool), mismo_correo, plat_guardada


def resolver_usuario_y_cv(
    usuario_id: str = "default_user",
    email: Optional[str] = None,
    usuario_doc: Optional[Dict[str, Any]] = None,
    puesto_objetivo: Optional[str] = None,
    descripcion_objetivo: Optional[str] = None,
    cv_id: Optional[str] = None,
    perfil_cv: Optional[Dict[str, Any]] = None,
) -> Tuple[str, Optional[Dict[str, Any]], str, Dict[str, Any]]:
    """
    Resuelve `(uid, usuario_doc_con_credenciales, email_objetivo, perfil_cv_elegido)` garantizando
    selección del CV acorde a la vacante cuando hay múltiples CVs en MongoDB.
    """
    uid = (usuario_id or "default_user").strip() or "default_user"
    doc = usuario_doc
    if uid != "default_user" and db_obtener_usuario_por_id is not None:
        falta_cred = (
            doc is None
            or (bool(doc.get("tiene_numero_documento")) and not doc.get("numero_documento") and not doc.get("cedula"))
            or (
                isinstance(doc.get("plataformas_cuentas"), dict)
                and any(isinstance(v, dict) and v.get("registrada") and "clave" not in v for v in doc.get("plataformas_cuentas", {}).values())
            )
        )
        if falta_cred:
            try:
                doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True) or doc
            except TypeError:
                doc = db_obtener_usuario_por_id(uid) or doc
            except Exception:
                pass

    email_objetivo = (
        (email or "").strip()
        or ((doc or {}).get("correo_vacantes") or "").strip()
        or ((doc or {}).get("email") or "").strip()
        or pru.DEFAULT_EMAIL
    ).lower()

    cv = perfil_cv or pru.cargar_perfil_cv(
        email=email_objetivo,
        usuario_id=uid,
        usuario_doc=doc,
        puesto_objetivo=puesto_objetivo,
        descripcion_objetivo=descripcion_objetivo,
        cv_id=cv_id,
    )
    return uid, doc, email_objetivo, cv


def split_nombre_apellidos_do(
    perfil: Dict[str, Any],
    usuario_doc: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str, str]:
    """Separa `(nombres, primer_apellido, segundo_apellido)` a partir del CV o perfil de usuario."""
    nombres = re.sub(
        r"\s+",
        " ",
        str(perfil.get("nombres") or (usuario_doc or {}).get("nombre") or "").strip(),
    )
    apellidos = re.sub(
        r"\s+",
        " ",
        str(perfil.get("apellidos") or (usuario_doc or {}).get("apellidos") or "").strip(),
    )
    if not nombres and not apellidos:
        full = re.sub(
            r"\s+",
            " ",
            str(
                perfil.get("nombre_completo")
                or (usuario_doc or {}).get("nombre_completo")
                or "Candidato"
            ).strip(),
        )
        partes = full.split(" ")
        if len(partes) >= 4:
            nombres = " ".join(partes[:2])
            apellidos = " ".join(partes[2:])
        elif len(partes) == 3:
            nombres = partes[0]
            apellidos = " ".join(partes[1:])
        elif len(partes) == 2:
            nombres, apellidos = partes[0], partes[1]
        else:
            nombres, apellidos = full, ""

    ap_parts = [p for p in apellidos.split(" ") if p]
    ap1 = ap_parts[0] if ap_parts else ""
    ap2 = " ".join(ap_parts[1:]) if len(ap_parts) > 1 else ap1
    return nombres or "Candidato", ap1, ap2


def extraer_documento_usuario(
    usuario_doc: Optional[Dict[str, Any]],
    perfil: Dict[str, Any],
) -> Tuple[str, str]:
    """Devuelve `(tipo_doc, numero_sin_guiones)` desde MongoDB sin inventar documentos."""
    udoc = usuario_doc or {}
    tipo = str(
        udoc.get("tipo_documento")
        or udoc.get("tipoIdentificacion")
        or perfil.get("tipo_documento")
        or ""
    ).strip().lower()
    raw_num = str(
        udoc.get("cedula")
        or udoc.get("numero_documento")
        or udoc.get("documento")
        or perfil.get("cedula")
        or perfil.get("numero_documento")
        or ""
    ).strip()
    solo_dig = re.sub(r"\D+", "", raw_num)
    if solo_dig and not any(k in tipo for k in ("pasaporte", "passport")):
        return "cedula", solo_dig
    if raw_num:
        return ("pasaporte" if "pasaporte" in tipo else "cedula"), re.sub(r"\s+", "", raw_num)
    return "", ""


async def detectar_captcha_en_pagina(page) -> Tuple[bool, str]:
    """Detecta si una página contiene un desafío CAPTCHA o anti-bot activo sin intentar evadirlo."""
    try:
        res = await page.evaluate(
            """() => {
                const title = (document.title || '').toLowerCase();
                const txt = (document.body?.innerText || '').slice(0, 1200).toLowerCase();
                if (title.includes('just a moment') || txt.includes('verify you are human') || txt.includes('checking your browser')) {
                    return {bloqueado: true, tipo: 'cloudflare_turnstile'};
                }
                const iframes = [...document.querySelectorAll('iframe')].map(i => (i.src || '').toLowerCase());
                for (const s of iframes) {
                    if (s.includes('hcaptcha.com')) return {bloqueado: true, tipo: 'hcaptcha'};
                    if (s.includes('challenges.cloudflare.com') || s.includes('turnstile')) return {bloqueado: true, tipo: 'turnstile'};
                    if (s.includes('recaptcha') && !s.includes('enterprise/anchor?k=') && !document.querySelector('.grecaptcha-badge')) {
                        return {bloqueado: true, tipo: 'recaptcha'};
                    }
                }
                const visRecap = document.querySelector('.g-recaptcha:not([data-size="invisible"]), .h-captcha, .cf-turnstile');
                if (visRecap && (visRecap.offsetWidth || visRecap.offsetHeight || visRecap.querySelector('iframe'))) {
                    const cls = (visRecap.className || '').toLowerCase();
                    if (cls.includes('h-captcha')) return {bloqueado: true, tipo: 'hcaptcha'};
                    if (cls.includes('turnstile')) return {bloqueado: true, tipo: 'turnstile'};
                    return {bloqueado: true, tipo: 'recaptcha'};
                }
                return {bloqueado: false, tipo: ''};
            }"""
        )
        return bool(res.get("bloqueado")), str(res.get("tipo") or "")
    except Exception:
        return False, ""


async def exportar_cv_pdf_usuario(
    context,
    perfil: Dict[str, Any],
    usuario_id: str,
    plataforma: str,
    reporte: Dict[str, Any],
) -> Tuple[str, Dict[str, Any]]:
    """Exporta el CV elegido en formato PDF reutilizando el generador oficial del proyecto."""
    from Pruebas_aplicar_vacantes import exportar_cv_principal_app_pdf

    uid_clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", (usuario_id or "default_user").strip()) or "default_user"
    plat_clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", (plataforma or "portal").strip().lower()) or "portal"
    base_plats_dir = os.path.dirname(
        os.path.abspath(pru.obtener_paths_plataforma_usuario(uid_clean, plataforma="trabajosdiarios")[0])
    )
    out_dir = os.path.join(base_plats_dir, "cv_exportado")
    os.makedirs(out_dir, exist_ok=True)
    ruta_pdf = os.path.join(out_dir, f"cv_{plat_clean}_{uid_clean}.pdf")
    info = await exportar_cv_principal_app_pdf(context, perfil, ruta_pdf, reporte, usuario_id=uid_clean)
    return ruta_pdf, (info or {})


def responder_texto_corto_con_cv(
    pregunta: str,
    perfil: Dict[str, Any],
    puesto_objetivo: str = "",
    max_chars: int = 380,
) -> str:
    """Genera una respuesta breve basada estrictamente en el CV elegido."""
    titulo = str(perfil.get("titulo_profesional") or "").strip()
    habs = [
        str(h.get("nombre") if isinstance(h, dict) else h).strip()
        for h in (perfil.get("habilidades") or [])
        if (h.get("nombre") if isinstance(h, dict) else h)
    ][:6]
    resumen = re.sub(r"\s+", " ", str(perfil.get("resumen") or "").strip())
    p_low = str(pregunta or "").lower()

    if any(k in p_low for k in ("salario", "salary", "aspiracion", "expectativa", "compensation")):
        return "Negociable según responsabilidades del puesto"[:max_chars]
    if any(k in p_low for k in ("linkedin", "github", "portfolio", "website", "url")):
        for key in ("linkedin", "github", "portafolio", "sitio_web", "web"):
            val = str(perfil.get(key) or "").strip()
            if val:
                return val[:max_chars]
    if any(k in p_low for k in ("city", "ciudad", "ubicacion", "location", "pais", "country", "republic")):
        ub = str(perfil.get("ubicacion") or "").strip()
        if ub:
            return ub[:max_chars]

    base = resumen or (
        f"Candidato con perfil en {titulo or puesto_objetivo or 'el área solicitada'}, "
        f"con experiencia práctica en {', '.join(habs) if habs else 'las funciones del puesto'}."
    )
    if len(base) > max_chars:
        base = base[: max(40, max_chars - 3)].rsplit(" ", 1)[0].rstrip(".,;:") + "."
    return base
