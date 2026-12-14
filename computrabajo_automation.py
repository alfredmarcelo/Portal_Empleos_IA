"""
Automatización con Playwright e IA local (Ollama) para Computrabajo RD (`https://do.computrabajo.com/`).

Soporta:
1. Perfil Chromium persistente por usuario (`launch_persistent_context`) + respaldo `storage_state`
   para reutilizar sesión OIDC entre `candidato.do.computrabajo.com`, `do.computrabajo.com` y `secure.computrabajo.com`.
2. Verificación de cuenta e inicio de sesión en `/Account/Login` (`#Email` -> `#continueWithMailButton`
   -> `#password` -> `#btnSubmitPass`) sin evadir ni resolver CAPTCHAs.
3. Detección estricta de Google reCAPTCHA v2 / Turnstile / hCaptcha (por ejemplo en `/Account/step1`),
   deteniendo el flujo con estado `captcha_registro_requerido` y captura diagnóstica para que el usuario
   complete el registro inicial manualmente una sola vez.
4. Postulación a vacantes (`do.computrabajo.com/ofertas-de-trabajo/...`) con detección de expiradas,
   ya aplicadas (`already-applied-box-info` / `already-applied-btn`) y rellenado asistido por IA local
   en preguntas filtro (`[form-apply-kq]` / `/match/?oi=...`) usando el CV real de MongoDB.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

import Prueba_registrar_usuario as pru

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_QDRANT_DIR = os.path.join(_BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
if os.path.isdir(_QDRANT_DIR) and _QDRANT_DIR not in sys.path:
    sys.path.insert(0, _QDRANT_DIR)

try:
    from usuarios_db import db_obtener_usuario_por_id
except Exception:
    db_obtener_usuario_por_id = None


COMPUTRABAJO_WEB = "https://do.computrabajo.com"
COMPUTRABAJO_CANDIDATO_WEB = "https://candidato.do.computrabajo.com"
COMPUTRABAJO_LOGIN_URL = f"{COMPUTRABAJO_CANDIDATO_WEB}/acceso"
COMPUTRABAJO_SECURE_HOST = "https://secure.computrabajo.com"

# Catálogo oficial de `<select id="LocationId">` verificado en el DOM de Computrabajo RD
COMPUTRABAJO_PROVINCIAS_IDS: Dict[str, str] = {
    "6": "Distrito Nacional",
    "32": "Santo Domingo",
    "29": "Santiago",
    "13": "La Altagracia",
    "14": "La Romana",
    "15": "La Vega",
    "24": "San Cristóbal",
    "22": "Puerto Plata",
    "27": "San Pedro de Macorís",
    "7": "Duarte",
    "17": "Monseñor Nouel",
    "10": "Espaillat",
    "21": "Peravia",
    "26": "San Juan",
    "4": "Barahona",
    "2": "Azua",
    "3": "Baoruco",
    "5": "Dajabón",
    "8": "El Seibo",
    "9": "Elías Piña",
    "11": "Hato Mayor",
    "33": "Hermanas Mirabal",
    "12": "Independencia",
    "16": "María Trinidad Sánchez",
    "18": "Montecristi",
    "19": "Monte Plata",
    "20": "Pedernales",
    "23": "Samaná",
    "25": "San José de Ocoa",
    "28": "Sánchez Ramírez",
    "30": "Santiago Rodríguez",
    "31": "Valverde",
}

_COMPUTRABAJO_PROFILE_ASYNC_LOCKS: Dict[str, asyncio.Lock] = {}
_COMPUTRABAJO_DISK_CACHE_BYTES = 104857600  # 100 MB máx. de caché de disco para el perfil persistente


def _norm(texto: Any) -> str:
    nfkd = unicodedata.normalize("NFKD", str(texto or ""))
    sin_ac = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", sin_ac.lower()).strip()


def extraer_id_computrabajo_url(url: Optional[str]) -> str:
    """Extrae el ID hexadecimal de Computrabajo desde `/ofertas-de-trabajo/...-<HEX>` o `oi=<HEX>`."""
    if not url:
        return ""
    s = str(url).strip()
    m_oi = re.search(r"[?&#]oi=([A-Fa-f0-9]{16,40})\b", s)
    if m_oi:
        return m_oi.group(1).upper()
    m_slug = re.search(r"-([A-Fa-f0-9]{20,40})(?:[?#]|$)", s)
    if m_slug:
        return m_slug.group(1).upper()
    return ""


def obtener_profile_dir_computrabajo(usuario_id: str = "default_user", state_path: Optional[str] = None) -> str:
    """Devuelve el directorio aislado de perfil Chromium persistente exclusivamente para Computrabajo."""
    uid = (usuario_id or "default_user").strip() or "default_user"
    base_state = state_path or pru.obtener_paths_plataforma_usuario(uid, plataforma="computrabajo")[0]
    stem = os.path.splitext(base_state)[0]
    if stem.endswith("_state"):
        stem = stem[:-6]
    return f"{stem}_chrome_profile"


def _obtener_pid_lock_perfil(profile_dir: str) -> Optional[int]:
    """Devuelve el PID del proceso Chrome activo dueño de `SingletonLock`, ignorando procesos zombis/muertos."""
    lock_link = os.path.join(profile_dir, "SingletonLock")
    if not os.path.lexists(lock_link):
        return None
    try:
        target = os.readlink(lock_link)
        m = re.search(r"-(\d+)$", target)
        if not m:
            return None
        pid = int(m.group(1))
        stat_path = f"/proc/{pid}/stat"
        if os.path.exists(stat_path):
            try:
                with open(stat_path, "r", encoding="utf-8", errors="ignore") as f:
                    stat_txt = f.read()
                rpar = stat_txt.rfind(")")
                if rpar != -1 and len(stat_txt) > rpar + 2:
                    state_char = stat_txt[rpar + 2]
                    if state_char in ("Z", "X", "x"):
                        return None
            except OSError:
                pass
        cmdline_path = f"/proc/{pid}/cmdline"
        if os.path.exists(cmdline_path):
            try:
                with open(cmdline_path, "rb") as f:
                    cmd_raw = f.read().decode("utf-8", errors="ignore").lower()
                if cmd_raw and "chrome" not in cmd_raw and "chromium" not in cmd_raw:
                    return None
            except OSError:
                pass
        try:
            os.kill(pid, 0)
            return pid
        except ProcessLookupError:
            return None
        except PermissionError:
            return pid
    except OSError:
        return None


def perfil_chrome_en_uso(usuario_id: str = "default_user", state_path: Optional[str] = None) -> Tuple[bool, Optional[int]]:
    """Indica si el perfil Chrome persistente de Computrabajo está abierto actualmente."""
    profile_dir = obtener_profile_dir_computrabajo(usuario_id, state_path=state_path)
    pid = _obtener_pid_lock_perfil(profile_dir)
    return (pid is not None), pid


def _buscar_binario_chrome_usuario() -> Optional[str]:
    """Localiza un navegador Chromium/Chrome de escritorio para apertura manual por el usuario."""
    for cand in (
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
        "/usr/bin/google-chrome",
        "/opt/google/chrome/google-chrome",
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        "/usr/bin/chromium",
    ):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def abrir_ventana_acceso_manual_computrabajo(
    usuario_id: str = "default_user",
    url: str = COMPUTRABAJO_LOGIN_URL,
) -> Dict[str, Any]:
    """
    Abre una ventana normal de Google Chrome para el usuario humano apuntando al perfil persistente
    de Computrabajo (`computrabajo_<uid>_chrome_profile`), permitiéndole completar manualmente
    el registro/reCAPTCHA sin intervención ni evasión automatizada.
    """
    uid = (usuario_id or "default_user").strip() or "default_user"
    state_path, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma="computrabajo")
    profile_dir = obtener_profile_dir_computrabajo(uid, state_path=state_path)
    target_url = (url or COMPUTRABAJO_LOGIN_URL).strip() or COMPUTRABAJO_LOGIN_URL

    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return {
            "ok": False,
            "abierto": False,
            "profile_dir": profile_dir,
            "url": target_url,
            "error": "No hay entorno gráfico (DISPLAY/WAYLAND_DISPLAY) disponible para abrir Chrome manualmente.",
        }

    pid_activo = _obtener_pid_lock_perfil(profile_dir)
    if pid_activo is not None:
        return {
            "ok": True,
            "abierto": True,
            "ya_abierto": True,
            "pid": pid_activo,
            "profile_dir": profile_dir,
            "url": target_url,
            "mensaje": (
                f"Ya hay una ventana manual de Chrome abierta para Computrabajo (PID {pid_activo}). "
                "Completa el registro/reCAPTCHA allí y ciérrala cuando termines."
            ),
        }

    os.makedirs(profile_dir, mode=0o700, exist_ok=True)
    _limpiar_singleton_lock_huerfano(profile_dir)

    chrome_bin = _buscar_binario_chrome_usuario()
    if not chrome_bin:
        return {
            "ok": False,
            "abierto": False,
            "profile_dir": profile_dir,
            "url": target_url,
            "error": "No se encontró Google Chrome o Chromium instalado en el sistema.",
        }

    cmd = [
        chrome_bin,
        f"--user-data-dir={profile_dir}",
        f"--disk-cache-size={_COMPUTRABAJO_DISK_CACHE_BYTES}",
        "--no-first-run",
        "--no-default-browser-check",
        target_url,
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    # Recoger el proceso al cerrarse para evitar procesos zombis (<defunct>) bajo uvicorn
    threading.Thread(target=proc.wait, daemon=True).start()
    return {
        "ok": True,
        "abierto": True,
        "ya_abierto": False,
        "pid": proc.pid,
        "profile_dir": profile_dir,
        "url": target_url,
        "mensaje": (
            "Se abrió una ventana de Google Chrome en Computrabajo. Completa tu registro/reCAPTCHA o inicio de sesión, "
            "cierra esa ventana al terminar y luego pulsa 'Ya activé mi cuenta / Reintentar'."
        ),
    }


def _limpiar_singleton_lock_huerfano(profile_dir: str) -> None:
    """Elimina `Singleton*` huérfanos únicamente si el PID propietario ya no existe."""
    if not os.path.lexists(os.path.join(profile_dir, "SingletonLock")):
        return
    if _obtener_pid_lock_perfil(profile_dir) is not None:
        return
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        p = os.path.join(profile_dir, name)
        try:
            if os.path.lexists(p):
                os.unlink(p)
        except OSError:
            pass


async def _adquirir_lock_perfil_computrabajo(profile_dir: str, timeout_seg: float = 45.0) -> Tuple[asyncio.Lock, Any]:
    """Serializa el acceso al `user_data_dir` de Computrabajo entre corrutinas y procesos Python."""
    real_dir = os.path.realpath(profile_dir)
    os.makedirs(os.path.dirname(real_dir), exist_ok=True)
    async_lock = _COMPUTRABAJO_PROFILE_ASYNC_LOCKS.setdefault(real_dir, asyncio.Lock())
    await async_lock.acquire()

    lock_file_path = f"{real_dir}.lock"
    fd = open(lock_file_path, "w", encoding="utf-8")
    deadline = time.monotonic() + timeout_seg
    try:
        while True:
            try:
                fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fd.write(f"{os.getpid()}\n")
                fd.flush()
                return async_lock, fd
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "Ya hay otra automatización de Computrabajo usando el perfil del navegador para este usuario."
                    )
                await asyncio.sleep(0.25)
    except Exception:
        try:
            fd.close()
        except Exception:
            pass
        if async_lock.locked():
            async_lock.release()
        raise


def _liberar_lock_perfil_computrabajo(lock_handle: Optional[Tuple[asyncio.Lock, Any]]) -> None:
    """Libera de forma segura el lock de archivo y el lock asyncio del perfil."""
    if not lock_handle:
        return
    async_lock, fd = lock_handle
    try:
        fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        fd.close()
    except Exception:
        pass
    try:
        if async_lock.locked():
            async_lock.release()
    except Exception:
        pass


def _preparar_storage_state_computrabajo(state_path: Optional[str]) -> Optional[Dict[str, Any]]:
    """Valida JSON del estado guardado antes de sembrar cookies en el perfil persistente."""
    if not state_path or not os.path.exists(state_path):
        return None
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        cookies = data.get("cookies")
        origins = data.get("origins")
        if cookies or origins:
            return data
    except Exception:
        pass
    return None


async def _guardar_estado_sesion_computrabajo(context, state_path: Optional[str]) -> None:
    """Respalda `storage_state` completo (`indexed_db=True` y `credentials=True`) junto al perfil en disco."""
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


async def _lanzar_chromium_computrabajo(pw_ctx, headless: bool = True):
    try:
        return await pw_ctx.chromium.launch(headless=headless)
    except Exception:
        for extra in ({"channel": "chrome"}, {"channel": "chromium"}, {"executable_path": "/usr/bin/google-chrome"}):
            try:
                return await pw_ctx.chromium.launch(headless=headless, **extra)
            except Exception:
                continue
        raise


async def _abrir_contexto_persistente_computrabajo(
    pw_ctx,
    profile_dir: str,
    headless: bool = True,
    seed_state: Optional[Dict[str, Any]] = None,
):
    """Abre un contexto Chromium persistente (`launch_persistent_context`) aislado para Computrabajo."""
    perfil_nuevo = not os.path.exists(os.path.join(profile_dir, "Default", "Cookies"))
    os.makedirs(profile_dir, mode=0o700, exist_ok=True)
    try:
        os.chmod(profile_dir, 0o700)
    except Exception:
        pass
    _limpiar_singleton_lock_huerfano(profile_dir)

    kwargs: Dict[str, Any] = {
        "headless": headless,
        "viewport": {"width": 1366, "height": 900},
        "accept_downloads": False,
        "args": [f"--disk-cache-size={_COMPUTRABAJO_DISK_CACHE_BYTES}"],
    }
    ctx = None
    try:
        ctx = await pw_ctx.chromium.launch_persistent_context(profile_dir, **kwargs)
    except Exception:
        last_err = None
        for extra in ({"channel": "chrome"}, {"channel": "chromium"}, {"executable_path": "/usr/bin/google-chrome"}):
            try:
                ctx = await pw_ctx.chromium.launch_persistent_context(profile_dir, **{**kwargs, **extra})
                break
            except Exception as exc:
                last_err = exc
        if ctx is None and last_err is not None:
            raise last_err

    if isinstance(seed_state, dict) and seed_state.get("cookies"):
        try:
            if perfil_nuevo:
                await ctx.add_cookies(seed_state["cookies"])
            else:
                existentes = {
                    (c.get("name"), c.get("domain"), c.get("path"))
                    for c in await ctx.cookies()
                }
                faltantes = [
                    c
                    for c in seed_state["cookies"]
                    if (c.get("name"), c.get("domain"), c.get("path")) not in existentes
                ]
                if faltantes:
                    await ctx.add_cookies(faltantes)
        except Exception:
            pass
    return ctx


def _resolver_provincia_computrabajo(ubicacion: str) -> str:
    low = _norm(ubicacion)
    if not low:
        return "6"  # Distrito Nacional por defecto
    if "distrito nacional" in low or "santo domingo de guzman" in low or "dn" == low:
        return "6"
    for pid, nombre in COMPUTRABAJO_PROVINCIAS_IDS.items():
        if _norm(nombre) in low:
            return pid
    if "bavaro" in low or "punta cana" in low or "higuey" in low:
        return "13"
    if "bonao" in low:
        return "17"
    if "bani" in low:
        return "21"
    if "mao" in low:
        return "31"
    if "cotui" in low:
        return "28"
    if "moca" in low:
        return "10"
    if "nagua" in low:
        return "16"
    if "san francisco" in low:
        return "7"
    return "32" if "santo domingo" in low else "6"


def preparar_datos_registro_computrabajo(
    perfil: Dict[str, Any],
    email_objetivo: str = "",
    usuario_doc: Optional[Dict[str, Any]] = None,
    puesto_objetivo: str = "",
) -> Dict[str, Any]:
    """Prepara nombre, apellidos, cargo deseado y provincia RD para Computrabajo a partir de MongoDB/CV."""
    cv_comp = perfil.get("cv_completo") or {}
    nombre_completo = (
        (perfil.get("nombre_completo") or "").strip()
        or f"{(usuario_doc or {}).get('nombre', '')} {(usuario_doc or {}).get('apellidos', '')}".strip()
        or "Usuario Candidato"
    )
    partes = [p for p in re.split(r"\s+", nombre_completo) if p]
    nombre = ((usuario_doc or {}).get("nombre") or "").strip() or (partes[0] if partes else "Usuario")
    apellidos = ((usuario_doc or {}).get("apellidos") or "").strip() or (" ".join(partes[1:]) if len(partes) > 1 else nombre)
    cargo = (
        (puesto_objetivo or "").strip()
        or (perfil.get("titulo_profesional") or "").strip()
        or (cv_comp.get("cargo") or "").strip()
        or "Profesional General"
    )[:100]
    ubicacion_raw = (
        (perfil.get("ubicacion") or "").strip()
        or (usuario_doc or {}).get("ciudad")
        or (usuario_doc or {}).get("provincia")
        or "Santo Domingo"
    )
    return {
        "nombre_completo": f"{nombre} {apellidos}".strip(),
        "nombre": nombre[:60],
        "apellidos": apellidos[:60],
        "email": (email_objetivo or perfil.get("email") or "").strip().lower(),
        "cargo": cargo,
        "location_id": _resolver_provincia_computrabajo(ubicacion_raw),
        "ubicacion": ubicacion_raw,
    }


async def _detectar_captcha_computrabajo(page) -> Optional[str]:
    """Detecta reCAPTCHA v2 (`g-recaptcha`), Turnstile, hCaptcha o retos anti-bot sin intentar evadirlos."""
    msg = await pru.detectar_bloqueo_antibot(page)
    if msg:
        return msg
    try:
        info = await page.evaluate(
            """() => {
                const bodyTxt = (document.body ? document.body.innerText : '').toLowerCase();
                const hasRecaptchaDiv = !!document.querySelector('.g-recaptcha, #g-recaptcha, [data-valmsg-for="Recaptcha Es"]');
                const hasRecaptchaScript = Array.from(document.scripts || []).some(s => (s.src || '').toLowerCase().includes('recaptcha'));
                const isStep1 = (window.location.href || '').toLowerCase().includes('/account/step1');
                const txtGate = bodyTxt.includes('no soy un robot') || bodyTxt.includes('verify you are human') || bodyTxt.includes('cloudflare');
                return { hasRecaptchaDiv, hasRecaptchaScript, isStep1, txtGate };
            }"""
        )
    except Exception:
        return None
    if info.get("hasRecaptchaDiv") or (info.get("isStep1") and info.get("hasRecaptchaScript")) or info.get("txtGate"):
        return "Computrabajo solicita verificación Google reCAPTCHA ('No soy un robot')."
    return None


async def verificar_sesion_activa_computrabajo(page, esperar_ms: int = 900) -> bool:
    """
    Detecta de forma estricta si el navegador posee sesión autenticada de candidato en Computrabajo RD
    usando los marcadores DOM oficiales (`#ulogg`, `#ic`, `#iu`, `#logout`, `[already-applied-btn]`).
    """
    if esperar_ms > 0:
        await page.wait_for_timeout(esperar_ms)
    try:
        info = await page.evaluate(
            """() => {
                const url = (window.location.href || '').toLowerCase();
                const isAuthGateway = url.includes('secure.computrabajo.com');
                const hasLoginEmail = !!document.querySelector('#loginForm #Email, #continueWithMailButton');
                const hasStep1Form = !!document.querySelector('#LocationId, .js_step1Form');
                const ulogg = (document.querySelector('#ulogg')?.value || '').trim();
                const ic = (document.querySelector('#ic')?.value || '').trim();
                const iu = (document.querySelector('#iu')?.value || '').trim();
                const fnLogged = (typeof window._IsUserLogged === 'function') ? Boolean(window._IsUserLogged()) : false;
                const logoutEl = document.querySelector('#logout');
                const hasLogoutVisible = Boolean(logoutEl && (logoutEl.offsetWidth || logoutEl.offsetHeight || logoutEl.getClientRects().length));
                const guestBtn = document.querySelector('[data-login-button-desktop]');
                const guestVisible = Boolean(guestBtn && (guestBtn.offsetWidth || guestBtn.offsetHeight || guestBtn.getClientRects().length));
                const appliedBox = document.querySelector('[already-applied-box-info]:not(.hide), [already-applied-btn]:not(.hide)');
                const isCandidatePrivateUrl = (
                    url.includes('candidato.do.computrabajo.com/') &&
                    !url.includes('/acceso') &&
                    !url.includes('/error') &&
                    !url.includes('404')
                );
                return {
                    url, isAuthGateway, hasLoginEmail, hasStep1Form,
                    ulogg, ic, iu, fnLogged, hasLogoutVisible, guestVisible,
                    appliedBox: !!appliedBox, isCandidatePrivateUrl,
                };
            }"""
        )
    except Exception:
        return False

    if info.get("isAuthGateway") or info.get("hasLoginEmail") or info.get("hasStep1Form"):
        return False
    if info.get("ulogg") == "1" or info.get("fnLogged") or info.get("ic") or info.get("iu"):
        return True
    if info.get("hasLogoutVisible") or info.get("appliedBox"):
        return True
    if info.get("isCandidatePrivateUrl") and not info.get("guestVisible"):
        return True
    return False


async def _intentar_login_computrabajo(
    page,
    email: str,
    password: str,
    reporte: Dict[str, Any],
) -> Tuple[bool, str, str]:
    """
    Ejecuta el flujo de acceso OIDC en `https://candidato.do.computrabajo.com/acceso` -> `secure.computrabajo.com/Account/Login`:
    - Si la cuenta existe (`#password` visible), inicia sesión sin CAPTCHA.
    - Si no existe y redirige a `/Account/step1` (con reCAPTCHA v2), detiene de inmediato retornando `captcha_registro_requerido`.
    """
    try:
        resp_login = await page.goto(COMPUTRABAJO_LOGIN_URL, wait_until="domcontentloaded", timeout=35000)
        await page.wait_for_timeout(1200)
    except Exception as exc:
        return False, f"No se pudo abrir {COMPUTRABAJO_LOGIN_URL}: {exc}", "red"

    status_login = getattr(resp_login, "status", None) if resp_login is not None else None
    title_login = _norm(await page.title())
    if status_login in (401, 403, 429) or "403 forbidden" in title_login or "access denied" in title_login:
        await pru._capturar(page, "computrabajo_403_acceso.png", reporte)
        return (
            False,
            f"Computrabajo devolvió HTTP {status_login or 403} ({title_login or '403 Forbidden'}) al abrir {COMPUTRABAJO_LOGIN_URL}. "
            "Computrabajo rechaza navegadores en modo headless; requiere ventana gráfica visible (headless=False) o sesión previa guardada.",
            "acceso_403_headless",
        )

    if await verificar_sesion_activa_computrabajo(page, esperar_ms=600):
        return True, "", ""

    bloqueo_pre = await _detectar_captcha_computrabajo(page)
    if bloqueo_pre:
        await pru._capturar(page, "computrabajo_captcha_acceso.png", reporte)
        return False, bloqueo_pre, "captcha_registro_requerido"

    try:
        await page.wait_for_selector("#Email", timeout=12000)
        await page.locator("#Email").fill("")
        await page.locator("#Email").fill(email)
        await page.wait_for_timeout(300)
        btn_mail = page.locator("#continueWithMailButton").first
        if await btn_mail.count() > 0:
            await btn_mail.click()
        else:
            await page.locator("#Email").press("Enter")
    except Exception as exc:
        return False, f"Error ingresando correo en Computrabajo: {exc}", "interaccion"

    # Esperar transición AJAX de GetUserRegistered hacia contraseña, aviso Gmail o /Account/step1
    estado_transicion = "timeout"
    for _ in range(28):
        await page.wait_for_timeout(400)
        url_act = (page.url or "").lower()
        if await verificar_sesion_activa_computrabajo(page, esperar_ms=0):
            return True, "", ""
        if "/account/step1" in url_act:
            estado_transicion = "step1"
            break
        trans = await page.evaluate(
            """() => {
                const pwdWrap = document.querySelector('#divUserLogin');
                const pwdVisible = !!(pwdWrap && !pwdWrap.classList.contains('leftOut') && document.querySelector('#password')?.offsetParent);
                const btnGmailPass = document.querySelector('#continueWithPassword');
                const gmailPassVisible = !!(btnGmailPass && !btnGmailPass.classList.contains('hide'));
                const errMail = (document.querySelector("[data-valmsg-for='Email']")?.innerText || '').trim();
                return { pwdVisible, gmailPassVisible, errMail };
            }"""
        )
        if trans.get("pwdVisible"):
            estado_transicion = "password"
            break
        if trans.get("gmailPassVisible"):
            estado_transicion = "gmail_notice"
            break
        if trans.get("errMail"):
            return False, trans["errMail"], "error_email"

    if estado_transicion == "gmail_notice":
        # En @gmail.com nuevas, Computrabajo muestra "Continúa con Google" y #continueWithPassword antes de step1
        try:
            await page.locator("#continueWithPassword").click()
            await page.wait_for_timeout(2000)
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=12000)
            except Exception:
                pass
            url_post = (page.url or "").lower()
            if "/account/step1" in url_post:
                estado_transicion = "step1"
        except Exception as exc:
            return False, f"Error avanzando desde aviso de Gmail en Computrabajo: {exc}", "interaccion"

    if estado_transicion == "step1" or "/account/step1" in (page.url or "").lower():
        await pru._capturar(page, "computrabajo_registro_step1.png", reporte)
        cap_msg = await _detectar_captcha_computrabajo(page)
        return (
            False,
            cap_msg
            or "La cuenta aún no existe en Computrabajo y el registro inicial (/Account/step1) exige completar Google reCAPTCHA v2 manualmente.",
            "captcha_registro_requerido",
        )

    if estado_transicion != "password":
        await pru._capturar(page, "computrabajo_login_inesperado.png", reporte)
        return False, "Computrabajo no mostró el campo de contraseña ni el paso de registro tras validar el correo.", "timeout"

    # Flujo de contraseña para cuenta existente
    try:
        await page.locator("#password").fill("")
        await page.locator("#password").fill(password)
        await page.wait_for_timeout(300)
        btn_sub = page.locator("#btnSubmitPass").first
        if await btn_sub.count() > 0:
            await btn_sub.click()
        else:
            await page.locator("#password").press("Enter")
    except Exception as exc:
        return False, f"Error enviando contraseña en Computrabajo: {exc}", "interaccion"

    for _ in range(30):
        await page.wait_for_timeout(500)
        if await verificar_sesion_activa_computrabajo(page, esperar_ms=0):
            await pru._capturar(page, "computrabajo_post_login.png", reporte)
            return True, "", ""
        cap_post = await _detectar_captcha_computrabajo(page)
        if cap_post:
            await pru._capturar(page, "computrabajo_captcha_post_login.png", reporte)
            return False, cap_post, "captcha_registro_requerido"
        err_pwd = await page.evaluate(
            """() => {
                const pErr = (document.querySelector("[data-valmsg-for='Password']")?.innerText || '').trim();
                const summary = (document.querySelector('.validation-summary-errors, .alert-danger')?.innerText || '').trim();
                return pErr || summary;
            }"""
        )
        if err_pwd:
            await pru._capturar(page, "computrabajo_login_error.png", reporte)
            low_e = _norm(err_pwd)
            if any(k in low_e for k in ("contrasena", "password", "incorrect", "invalid", "datos incorrectos")):
                return (
                    False,
                    f"No se pudo autenticar en Computrabajo con ese correo/contraseña ({err_pwd}).",
                    "credenciales_invalidas",
                )
            return False, err_pwd, "error_login"

    await pru._capturar(page, "computrabajo_post_login_timeout.png", reporte)
    return False, "No se confirmó el inicio de sesión OIDC en Computrabajo tras enviar credenciales.", "timeout"


async def asegurar_cuenta_y_sesion_computrabajo(
    email: Optional[str] = None,
    password: Optional[str] = None,
    headless: bool = True,
    storage_state_path: Optional[str] = None,
    usuario_id: str = "default_user",
    usuario_doc: Optional[Dict[str, Any]] = None,
    solo_validar_formulario: bool = False,
    puesto_objetivo: Optional[str] = None,
    cv_id: Optional[str] = None,
    context_externo: Any = None,
    page_externa: Any = None,
    url_verificacion_sesion: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Reutiliza perfil Chromium persistente en Computrabajo (aislado por usuario) o inicia sesión vía
    `/Account/Login` si la cuenta ya existe. Si la cuenta aún no existe y `/Account/step1` muestra
    Google reCAPTCHA v2, se detiene limpiamente retornando `estado='captcha_registro_requerido'`.
    """
    uid = (usuario_id or "default_user").strip() or "default_user"
    if usuario_doc is None and uid != "default_user" and db_obtener_usuario_por_id is not None:
        try:
            usuario_doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True)
        except TypeError:
            usuario_doc = db_obtener_usuario_por_id(uid)
        except Exception:
            usuario_doc = None

    email_objetivo = (
        email
        or (usuario_doc or {}).get("correo_vacantes")
        or (usuario_doc or {}).get("email")
        or pru.DEFAULT_EMAIL
    ).strip().lower()

    default_state_path, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma="computrabajo")
    state_path_final = storage_state_path or default_state_path
    os.makedirs(os.path.dirname(state_path_final), exist_ok=True)
    profile_dir_final = obtener_profile_dir_computrabajo(uid, state_path=state_path_final)

    password_final = pru.obtener_o_crear_credencial_plataforma(
        uid,
        email_objetivo,
        password_explicita=password,
        plataforma="computrabajo",
        usuario_doc=usuario_doc,
    )

    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get("computrabajo") or {}
    plat_regs = (usuario_doc or {}).get("plataformas_registradas") or {}
    correo_guardado = (plat_guardada.get("correo_usado") or "").strip().lower()
    mismo_correo = (not correo_guardado) or (correo_guardado == email_objetivo)
    cuenta_en_bd = bool(
        mismo_correo and (bool(plat_regs.get("computrabajo")) or bool(plat_guardada.get("registrada")))
    )

    reporte: Dict[str, Any] = {
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "plataforma": "computrabajo",
        "base_url": COMPUTRABAJO_WEB,
        "usuario_id": uid,
        "email": email_objetivo,
        "correo_usado": email_objetivo,
        "candidato": "",
        "estado": "pendiente",
        "detalle": "",
        "registrada": False,
        "ya_existia": cuenta_en_bd,
        "ya_registrado": cuenta_en_bd,
        "cuenta_creada": False,
        "correo_validado": bool(plat_guardada.get("correo_validado") or plat_guardada.get("validada_correo")),
        "validada_correo": bool(plat_guardada.get("correo_validado") or plat_guardada.get("validada_correo")),
        "perfil_plataforma_completo": bool(plat_guardada.get("perfil_plataforma_completo")),
        "reutilizo_estado_guardado": False,
        "sesion_activa": False,
        "sesion_reutilizada": False,
        "storage_state": state_path_final,
        "browser_profile_dir": profile_dir_final,
        "capturas": [],
        "errores": [],
    }

    perfil = pru.cargar_perfil_cv(
        email=email_objetivo,
        usuario_id=uid,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto_objetivo,
        cv_id=cv_id,
    )
    datos_reg = preparar_datos_registro_computrabajo(
        perfil,
        email_objetivo=email_objetivo,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto_objetivo or "",
    )
    reporte["candidato"] = datos_reg.get("nombre_completo") or ""

    if solo_validar_formulario:
        reporte["estado"] = "solo_validacion_formulario"
        reporte["detalle"] = "Datos de perfil Computrabajo preparados sin enviar registro ni login."
        return reporte

    state_limpio = _preparar_storage_state_computrabajo(state_path_final) if mismo_correo else None
    if not mismo_correo and os.path.isdir(profile_dir_final):
        try:
            shutil.rmtree(profile_dir_final, ignore_errors=True)
        except Exception:
            pass
    perfil_persistente_existia = os.path.exists(os.path.join(profile_dir_final, "Default", "Cookies"))

    pw_ctx = None
    lock_handle = None
    context = context_externo
    page = page_externa

    try:
        if context is None:
            en_uso, pid_uso = perfil_chrome_en_uso(uid, state_path=state_path_final)
            if en_uso:
                msg_uso = (
                    f"La ventana manual de Chrome para Computrabajo sigue abierta (PID {pid_uso}). "
                    "Termina de registrarte/iniciar sesión allí, cierra esa ventana de Chrome y vuelve a intentar."
                )
                reporte["estado"] = "perfil_en_uso"
                reporte["detalle"] = msg_uso
                reporte["errores"].append(msg_uso)
                return reporte
            pw_ctx = await async_playwright().start()
            lock_handle = await _adquirir_lock_perfil_computrabajo(profile_dir_final)
            context = await _abrir_contexto_persistente_computrabajo(
                pw_ctx,
                profile_dir=profile_dir_final,
                headless=headless,
                seed_state=state_limpio,
            )
            page = context.pages[0] if context.pages else await context.new_page()
        elif page is None:
            page = context.pages[0] if context.pages else await context.new_page()

        # Fase 1: Verificar si el perfil persistente o storage_state ya tiene sesión iniciada
        if perfil_persistente_existia or state_limpio is not None:
            try:
                url_probe = url_verificacion_sesion or COMPUTRABAJO_CANDIDATO_WEB
                await page.goto(url_probe, wait_until="domcontentloaded", timeout=30000)
                if await verificar_sesion_activa_computrabajo(page, esperar_ms=900):
                    reporte["sesion_activa"] = True
                    reporte["sesion_reutilizada"] = True
                    reporte["reutilizo_estado_guardado"] = True
                    reporte["registrada"] = True
                    reporte["ya_existia"] = True
                    reporte["ya_registrado"] = True
                    reporte["correo_validado"] = True
                    reporte["perfil_plataforma_completo"] = True
                    reporte["estado"] = "cuenta_existente_reutilizada"
                    reporte["detalle"] = f"Se reutilizó la sesión guardada en Computrabajo para {email_objetivo}."
                    await _guardar_estado_sesion_computrabajo(context, state_path_final)
                    pru._guardar_estado_plataforma_mongodb(
                        uid,
                        "computrabajo",
                        reporte,
                        email_objetivo,
                        COMPUTRABAJO_WEB,
                        state_path_final,
                        clave_usada=password_final,
                        nombre_portal="Computrabajo",
                    )
                    return reporte
            except Exception:
                pass

        # Fase 2: Flujo unificado /acceso -> /Account/Login
        ok_login, err_login, cod_login = await _intentar_login_computrabajo(page, email_objetivo, password_final, reporte)
        if ok_login:
            reporte["sesion_activa"] = True
            reporte["registrada"] = True
            reporte["ya_existia"] = True
            reporte["ya_registrado"] = True
            reporte["correo_validado"] = True
            reporte["validada_correo"] = True
            reporte["perfil_plataforma_completo"] = True
            reporte["estado"] = "cuenta_existente_autenticada"
            reporte["detalle"] = f"Sesión iniciada en Computrabajo para {email_objetivo}."
            await _guardar_estado_sesion_computrabajo(context, state_path_final)
            pru._guardar_estado_plataforma_mongodb(
                uid,
                "computrabajo",
                reporte,
                email_objetivo,
                COMPUTRABAJO_WEB,
                state_path_final,
                clave_usada=password_final,
                nombre_portal="Computrabajo",
            )
            return reporte

        if cod_login == "captcha_registro_requerido":
            reporte["estado"] = "captcha_registro_requerido"
            reporte["detalle"] = (
                f"Computrabajo solicita Google reCAPTCHA v2 ('No soy un robot') en el registro inicial para {email_objetivo}. "
                "Crea o inicia tu cuenta una sola vez en https://candidato.do.computrabajo.com/acceso con ese correo "
                "y vuelve a ejecutar la automatización."
            )
            reporte["errores"].append(err_login or reporte["detalle"])
            return reporte

        if cod_login == "acceso_403_headless":
            reporte["estado"] = "acceso_403_headless"
            reporte["detalle"] = err_login
            reporte["errores"].append(err_login)
            return reporte

        if cod_login == "credenciales_invalidas":
            reporte["ya_existia"] = True
            reporte["ya_registrado"] = True
            reporte["registrada"] = True
            reporte["estado"] = "cuenta_existente_requiere_clave"
            reporte["detalle"] = err_login
            reporte["errores"].append(err_login)
            pru._guardar_estado_plataforma_mongodb(
                uid,
                "computrabajo",
                reporte,
                email_objetivo,
                COMPUTRABAJO_WEB,
                state_path_final,
                clave_usada=None,
                nombre_portal="Computrabajo",
            )
            return reporte

        reporte["estado"] = "error_autenticacion"
        reporte["detalle"] = err_login or "No se pudo autenticar en Computrabajo."
        if err_login:
            reporte["errores"].append(err_login)
        return reporte

    except PlaywrightTimeoutError as exc:
        reporte["estado"] = "error_red"
        reporte["detalle"] = f"Timeout conectando a Computrabajo: {exc}"
        reporte["errores"].append(reporte["detalle"])
        return reporte
    except Exception as exc:
        reporte["estado"] = "error"
        reporte["detalle"] = f"Error autenticando en Computrabajo: {exc}"
        reporte["errores"].append(reporte["detalle"])
        return reporte
    finally:
        if context_externo is None:
            if reporte.get("sesion_activa"):
                try:
                    await _guardar_estado_sesion_computrabajo(context, state_path_final)
                except Exception:
                    pass
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
            _liberar_lock_perfil_computrabajo(lock_handle)
            if pw_ctx is not None:
                try:
                    await pw_ctx.stop()
                except Exception:
                    pass


async def _inspeccionar_y_responder_preguntas_computrabajo(
    page,
    perfil_cv: Dict[str, Any],
    puesto_objetivo: str,
    ruta_pdf_cv: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Detecta preguntas filtro (`[form-apply-kq]`, `<form>` en `/match/`, radios/selects/inputs/textareas
    y adjuntos `input[type='file']`) y las responde con Ollama local estrictamente con base en el CV real.
    """
    resumen: Dict[str, Any] = {"campos_detectados": 0, "campos_respondidos": [], "cv_adjuntado": False}

    # Adjuntar CV PDF si el portal solicita carga de archivo visible
    try:
        file_inputs = page.locator("input[type='file']:visible")
        if await file_inputs.count() > 0 and ruta_pdf_cv and os.path.exists(ruta_pdf_cv):
            await file_inputs.first.set_input_files(ruta_pdf_cv)
            resumen["cv_adjuntado"] = True
            await page.wait_for_timeout(800)
    except Exception:
        pass

    campos = await page.evaluate(
        """() => {
            const root = document.querySelector('[form-apply-kq], form[action*="apply"], form[action*="match"], main form, form') || document.body;
            if (!root) return [];
            const isVis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
            const out = [];
            const seenRadioGroups = new Set();

            root.querySelectorAll('input, textarea, select').forEach((el, idx) => {
                const tag = el.tagName.toLowerCase();
                const type = (el.getAttribute('type') || (tag === 'select' ? 'select' : tag === 'textarea' ? 'textarea' : 'text')).toLowerCase();
                if (['hidden', 'submit', 'button', 'file', 'search'].includes(type)) return;
                if (!isVis(el)) return;
                const name = el.getAttribute('name') || '';
                const id = el.getAttribute('id') || '';
                if (name === '__RequestVerificationToken') return;

                if (type === 'radio') {
                    const gKey = name || id || `radio_${idx}`;
                    if (seenRadioGroups.has(gKey)) return;
                    seenRadioGroups.add(gKey);
                    const radios = Array.from(root.querySelectorAll(`input[type="radio"][name="${name}"]`));
                    const opts = radios.map(r => {
                        const lbl = (r.id && root.querySelector(`label[for="${CSS.escape(r.id)}"]`)?.innerText)
                            || r.closest('label')?.innerText || r.value || '';
                        return { value: r.value, texto: lbl.trim(), checked: r.checked };
                    });
                    const qCont = el.closest('div, li, fieldset, section');
                    const qTxt = (qCont?.querySelector('label, p, h3, h4, span')?.innerText || name || 'Pregunta').trim();
                    out.push({ kind: 'radio', name, id, label: qTxt.slice(0, 260), options: opts });
                    return;
                }

                const lbl = (id && root.querySelector(`label[for="${CSS.escape(id)}"]`)?.innerText)
                    || el.closest('label')?.innerText
                    || el.closest('div, li')?.querySelector('label, p')?.innerText
                    || el.getAttribute('placeholder') || name || id || `campo_${idx}`;
                const curVal = tag === 'select'
                    ? (el.options[el.selectedIndex]?.value || '')
                    : (el.value || '');
                const options = tag === 'select'
                    ? Array.from(el.options).map(o => ({ value: o.value, texto: (o.innerText || '').trim() })).slice(0, 40)
                    : [];
                out.push({ kind: type, tag, name, id, label: lbl.trim().slice(0, 260), value: curVal, options });
            });
            return out;
        }"""
    )
    resumen["campos_detectados"] = len(campos or [])
    if not campos:
        return resumen

    try:
        import Pruebas_aplicar_vacantes as pav
        cv_txt = pav.formatear_cv_para_ia(perfil_cv)
    except Exception:
        pav = None
        cv_txt = json.dumps(perfil_cv, ensure_ascii=False)[:2500]

    for c in campos:
        label = c.get("label") or ""
        low_lbl = _norm(label)
        if any(k in low_lbl for k in ("salario", "sueldo", "remuneracion", "pretension")):
            if str(c.get("value") or "").strip():
                continue

        if c.get("kind") == "radio":
            opts = c.get("options") or []
            if any(o.get("checked") for o in opts) or not opts:
                continue
            elegida = opts[0]["value"]
            if pav is not None:
                prompt = (
                    f"Eres el asistente de postulación del candidato para Computrabajo ({puesto_objetivo}).\n"
                    f"CV REAL:\n{cv_txt}\n\n"
                    f"PREGUNTA: {label}\n"
                    f"OPCIONES: {json.dumps(opts, ensure_ascii=False)}\n"
                    "Elige la opción más veraz según el CV real. Devuelve JSON exacto: {\"value\": \"...\"}"
                )
                try:
                    ia = pav.consultar_ollama_json(prompt)
                    cand = str((ia or {}).get("value") or "").strip()
                    if any(str(o.get("value")) == cand for o in opts):
                        elegida = cand
                except Exception:
                    pass
            try:
                name_r = c.get("name") or ""
                if name_r:
                    sel = page.locator(f'input[type="radio"][name="{name_r}"][value="{elegida}"]').first
                    if await sel.count() > 0:
                        await sel.check()
                        resumen["campos_respondidos"].append({"label": label, "valor": elegida})
            except Exception:
                pass
            continue

        if c.get("kind") == "checkbox":
            if "politica" in low_lbl or "terminos" in low_lbl or "privacidad" in low_lbl or "acepto" in low_lbl:
                try:
                    loc = page.locator(f'#{c["id"]}') if c.get("id") else page.locator(f'input[name="{c.get("name")}"]')
                    if await loc.count() > 0 and not await loc.first.is_checked():
                        await loc.first.check()
                        resumen["campos_respondidos"].append({"label": label, "valor": True})
                except Exception:
                    pass
            continue

        if str(c.get("value") or "").strip():
            continue

        respuesta = ""
        if c.get("kind") == "select" and c.get("options"):
            opts_validas = [o for o in c["options"] if str(o.get("value") or "").strip() not in ("", "0")]
            if opts_validas:
                respuesta = opts_validas[0]["value"]
                if pav is not None:
                    try:
                        ia = pav.consultar_ollama_json(
                            f"CV REAL:\n{cv_txt}\n\nCAMPO: {label}\nOPCIONES: {json.dumps(opts_validas, ensure_ascii=False)}\n"
                            "Elige el value más fiel al CV. JSON: {\"value\": \"...\"}"
                        )
                        cand = str((ia or {}).get("value") or "").strip()
                        if any(str(o.get("value")) == cand for o in opts_validas):
                            respuesta = cand
                    except Exception:
                        pass
            if respuesta:
                try:
                    sel_css = f'select[name="{c["name"]}"]' if c.get("name") else f'select#{c["id"]}'
                    await page.locator(sel_css).first.select_option(value=respuesta)
                    resumen["campos_respondidos"].append({"label": label, "valor": respuesta})
                except Exception:
                    pass
        elif pav is not None:
            try:
                ia = pav.consultar_ollama_json(
                    f"Responde brevemente y con total veracidad usando únicamente el CV real del candidato.\n"
                    f"Puesto objetivo: {puesto_objetivo}\nCV REAL:\n{cv_txt}\n\nPREGUNTA: {label}\n"
                    "Devuelve JSON: {\"respuesta\": \"...\"}"
                )
                respuesta = str((ia or {}).get("respuesta") or "").strip()
            except Exception:
                respuesta = ""
            if respuesta:
                try:
                    fld_css = f'[name="{c["name"]}"]' if c.get("name") else f'#{c["id"]}'
                    await page.locator(fld_css).first.fill(respuesta)
                    resumen["campos_respondidos"].append({"label": label, "valor": respuesta})
                except Exception:
                    pass

    return resumen


async def aplicar_vacante_computrabajo(
    usuario_id: str = "default_user",
    email: Optional[str] = None,
    password: Optional[str] = None,
    id_oferta: Optional[str] = None,
    url_vacante: Optional[str] = None,
    puesto_objetivo: Optional[str] = None,
    empresa_objetivo: Optional[str] = None,
    enviar: bool = False,
    headless: bool = True,
    perfil_cv: Optional[Dict[str, Any]] = None,
    pdf_cv_path: Optional[str] = None,
    cv_id: Optional[str] = None,
    usuario_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Flujo completo de postulación a una vacante de `do.computrabajo.com`:
    - Restaura sesión persistente o autentica en `candidato.do.computrabajo.com/acceso`.
    - Detiene limpiamente con `estado='captcha_registro_requerido'` si la cuenta aún no existe y `/Account/step1` exige reCAPTCHA.
    - Abre la oferta, detecta expiradas o ya aplicadas (`already-applied-box-info`), pulsa `Postularme`,
      completa preguntas filtro `[form-apply-kq]` / `/match/` con IA local si existen y confirma el envío con `enviar=True`.
    """
    uid = (usuario_id or "default_user").strip() or "default_user"
    if usuario_doc is None and uid != "default_user" and db_obtener_usuario_por_id is not None:
        try:
            usuario_doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True)
        except TypeError:
            usuario_doc = db_obtener_usuario_por_id(uid)
        except Exception:
            usuario_doc = None

    email_objetivo = (
        email
        or (usuario_doc or {}).get("correo_vacantes")
        or (usuario_doc or {}).get("email")
        or pru.DEFAULT_EMAIL
    ).strip().lower()

    url_objetivo = str(url_vacante or "").strip()
    if url_objetivo and not url_objetivo.startswith("http"):
        url_objetivo = urljoin(COMPUTRABAJO_WEB, url_objetivo)
    id_target = str(id_oferta or "").strip() or extraer_id_computrabajo_url(url_objetivo)

    state_path, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma="computrabajo")
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    profile_dir = obtener_profile_dir_computrabajo(uid, state_path=state_path)
    password_final = pru.obtener_o_crear_credencial_plataforma(
        uid,
        email_objetivo,
        password_explicita=password,
        plataforma="computrabajo",
        usuario_doc=usuario_doc,
    )

    reporte: Dict[str, Any] = {
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "plataforma": "computrabajo",
        "usuario_id": uid,
        "email": email_objetivo,
        "vacante_id": id_target,
        "vacante_url": url_objetivo,
        "titulo": puesto_objetivo or "",
        "empresa": empresa_objetivo or "",
        "browser_profile_dir": profile_dir,
        "enviado": False,
        "ya_postulada": False,
        "imposible": False,
        "modo": "pre_envio" if not enviar else "pendiente",
        "motivo_pausa": "",
        "motivo_imposible": "",
        "capturas": [],
        "errores": [],
    }

    if not url_objetivo or "computrabajo.com" not in url_objetivo.lower():
        reporte["errores"].append("URL de vacante de Computrabajo inválida o faltante.")
        return reporte

    perfil = perfil_cv or pru.cargar_perfil_cv(
        email=email_objetivo,
        usuario_id=uid,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto_objetivo,
        cv_id=cv_id,
    )

    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get("computrabajo") or {}
    correo_guardado = (plat_guardada.get("correo_usado") or "").strip().lower()
    mismo_correo = (not correo_guardado) or (correo_guardado == email_objetivo)
    state_limpio = _preparar_storage_state_computrabajo(state_path) if mismo_correo else None
    if not mismo_correo and os.path.isdir(profile_dir):
        try:
            shutil.rmtree(profile_dir, ignore_errors=True)
        except Exception:
            pass

    en_uso, pid_uso = perfil_chrome_en_uso(uid, state_path=state_path)
    if en_uso:
        msg_uso = (
            f"La ventana manual de Chrome para Computrabajo sigue abierta (PID {pid_uso}). "
            "Termina tu registro/inicio de sesión allí, cierra esa ventana de Chrome y vuelve a intentar."
        )
        reporte["estado"] = "perfil_en_uso"
        reporte["errores"].append(msg_uso)
        return reporte

    lock_handle = await _adquirir_lock_perfil_computrabajo(profile_dir)
    try:
        async with async_playwright() as p:
            context = await _abrir_contexto_persistente_computrabajo(
                p,
                profile_dir=profile_dir,
                headless=headless,
                seed_state=state_limpio,
            )
            page = context.pages[0] if context.pages else await context.new_page()

            try:
                # 1. Generar PDF del CV principal por si la etapa de postulación pide adjunto
                ruta_pdf_usar = pdf_cv_path
                if not ruta_pdf_usar or not os.path.exists(ruta_pdf_usar):
                    try:
                        import Pruebas_aplicar_vacantes as pav
                        cv_dir = os.path.join(os.path.dirname(state_path), "cv_exportado")
                        os.makedirs(cv_dir, exist_ok=True)
                        ruta_pdf_usar = os.path.join(cv_dir, f"cv_computrabajo_{pru._slug_seguro(uid)}.pdf")
                        await pav.exportar_cv_principal_app_pdf(
                            context,
                            perfil.get("cv_completo") or perfil,
                            ruta_pdf_usar,
                            reporte,
                            usuario_id=uid,
                        )
                        reporte["pdf_cv_generado"] = ruta_pdf_usar
                    except Exception:
                        pass

                # 2. Garantizar sesión autenticada en Computrabajo antes de postular
                res_auth = await asegurar_cuenta_y_sesion_computrabajo(
                    email=email_objetivo,
                    password=password_final,
                    headless=headless,
                    storage_state_path=state_path,
                    usuario_id=uid,
                    usuario_doc=usuario_doc,
                    puesto_objetivo=puesto_objetivo,
                    cv_id=cv_id,
                    context_externo=context,
                    page_externa=page,
                    url_verificacion_sesion=url_objetivo,
                )
                reporte["auth"] = {
                    "registrada": res_auth.get("registrada"),
                    "ya_existia": res_auth.get("ya_existia"),
                    "cuenta_creada": res_auth.get("cuenta_creada"),
                    "correo_validado": res_auth.get("correo_validado"),
                    "correo_usado": res_auth.get("correo_usado"),
                    "perfil_plataforma_completo": res_auth.get("perfil_plataforma_completo"),
                    "reutilizo_estado_guardado": res_auth.get("reutilizo_estado_guardado"),
                    "sesion_activa": res_auth.get("sesion_activa"),
                    "sesion_reutilizada": res_auth.get("sesion_reutilizada"),
                }
                for cap_auth in res_auth.get("capturas") or []:
                    if cap_auth not in reporte["capturas"]:
                        reporte["capturas"].append(cap_auth)
                if not res_auth.get("sesion_activa"):
                    if res_auth.get("estado") in ("captcha_registro_requerido", "cuenta_existente_requiere_clave", "acceso_403_headless"):
                        reporte["estado"] = res_auth["estado"]
                    if res_auth.get("errores"):
                        reporte["errores"].extend(res_auth["errores"])
                    elif res_auth.get("detalle"):
                        reporte["errores"].append(res_auth["detalle"])
                    return reporte

                # 3. Abrir ficha de la vacante
                status_vac = None
                if url_objetivo.rstrip("/") not in (page.url or "").rstrip("/"):
                    resp_vac = await page.goto(url_objetivo, wait_until="domcontentloaded", timeout=35000)
                    await page.wait_for_timeout(1500)
                    status_vac = getattr(resp_vac, "status", None) if resp_vac is not None else None
                    if status_vac == 403 or "403 forbidden" in _norm(await page.title()):
                        await pru._capturar(page, "computrabajo_403_vacante.png", reporte)
                        reporte["estado"] = "acceso_403_headless"
                        reporte["errores"].append("Computrabajo devolvió HTTP 403 Forbidden al abrir la oferta en modo headless.")
                        return reporte
                    if status_vac in (404, 410):
                        await pru._capturar(page, "computrabajo_vacante_detalle.png", reporte)
                        reporte["imposible"] = True
                        reporte["no_existe"] = True
                        reporte["motivo_imposible"] = f"La vacante ya no existe en Computrabajo (HTTP {status_vac})."
                        reporte["errores"].append(reporte["motivo_imposible"])
                        return reporte
                await pru._capturar(page, "computrabajo_vacante_detalle.png", reporte)

                h1 = page.locator("h1").first
                if await h1.count() > 0:
                    try:
                        t_dom = (await h1.inner_text()).strip()
                        if t_dom and not reporte["titulo"]:
                            reporte["titulo"] = t_dom
                    except Exception:
                        pass

                estado_oferta = await page.evaluate(
                    """() => {
                        const body = (document.body ? document.body.innerText : '');
                        const title = (document.title || '');
                        const appliedInfo = document.querySelector('[already-applied-box-info]:not(.hide)');
                        const appliedBtn = document.querySelector('[already-applied-btn]:not(.hide)');
                        const appliedOfferEl = document.querySelector('[offer-detail-applied]:not(.hide)');
                        return {
                            title,
                            bodyHead: body.slice(0, 1800),
                            yaAplicadaDom: Boolean(appliedInfo || appliedBtn || appliedOfferEl),
                        };
                    }"""
                )
                low_body = _norm(f"{estado_oferta.get('title')} {estado_oferta.get('bodyHead')}")
                if any(
                    k in low_body
                    for k in (
                        "404 pagina no encontrada",
                        "esta oferta ha expirado",
                        "oferta expirada",
                        "oferta finalizada",
                        "la oferta ya no esta disponible",
                        "aviso finalizado",
                        "oferta no encontrada",
                    )
                ):
                    reporte["imposible"] = True
                    reporte["no_existe"] = True
                    reporte["motivo_imposible"] = "La vacante expiró o ya no está disponible en Computrabajo."
                    reporte["errores"].append(reporte["motivo_imposible"])
                    return reporte

                if estado_oferta.get("yaAplicadaDom") or "ya aplicaste a esta oferta" in low_body:
                    reporte["ya_postulada"] = True
                    reporte["enviado"] = True
                    reporte["modo"] = "ya_postulada"
                    await _guardar_estado_sesion_computrabajo(context, state_path)
                    return reporte

                # 4. Localizar botón 'Postularme' (`[data-js-t-d][data-href-offer-apply]`)
                btn_postular = page.locator(
                    "a[data-js-t-d][data-href-offer-apply]:visible, a.b_primary:has-text('Postularme'):visible, button:has-text('Postularme'):visible"
                ).first
                if await btn_postular.count() == 0:
                    reporte["imposible"] = True
                    reporte["motivo_imposible"] = "La oferta en Computrabajo no muestra un botón activo de 'Postularme'."
                    reporte["errores"].append(reporte["motivo_imposible"])
                    return reporte

                href_match = await btn_postular.get_attribute("data-href-offer-apply") or await btn_postular.get_attribute("href") or ""
                if not enviar:
                    # En vista previa controlada (enviar=False), si solo tenemos acceso a /match/ o botón directo,
                    # inspeccionamos la transición previa SIN pulsar confirmación final.
                    await btn_postular.scroll_into_view_if_needed()
                    if href_match and href_match.startswith("http"):
                        await page.goto(href_match, wait_until="domcontentloaded", timeout=35000)
                        await page.wait_for_timeout(1600)
                else:
                    await btn_postular.scroll_into_view_if_needed()
                    await btn_postular.click()
                    await page.wait_for_timeout(2000)
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=15000)
                    except Exception:
                        pass

                cap_post = await _detectar_captcha_computrabajo(page)
                if cap_post:
                    await pru._capturar(page, "computrabajo_captcha_postular.png", reporte)
                    reporte["estado"] = "captcha_registro_requerido"
                    reporte["errores"].append(cap_post)
                    return reporte

                if "secure.computrabajo.com" in (page.url or "").lower():
                    reporte["errores"].append(
                        "Computrabajo redirigió nuevamente al acceso OIDC al abrir la postulación; se requiere reautenticación."
                    )
                    return reporte

                # Evaluar si tras abrir `/match/?oi=...` existen preguntas filtro o formulario previo al envío final
                preguntas_res = await _inspeccionar_y_responder_preguntas_computrabajo(
                    page,
                    perfil_cv=perfil,
                    puesto_objetivo=reporte["titulo"] or puesto_objetivo or "",
                    ruta_pdf_cv=ruta_pdf_usar,
                )
                reporte["preguntas_filtro"] = preguntas_res

                post_click_info = await page.evaluate(
                    """() => {
                        const bodyTxt = (document.body ? document.body.innerText : '').slice(0, 2200);
                        const appliedInfo = !!document.querySelector('[already-applied-box-info]:not(.hide), [already-applied-btn]:not(.hide)');
                        return { bodyTxt, appliedInfo, url: window.location.href || '' };
                    }"""
                )
                low_post_click = _norm(post_click_info.get("bodyTxt"))

                await pru._capturar(page, "computrabajo_pre_envio.png", reporte)

                if post_click_info.get("appliedInfo") or any(
                    k in low_post_click
                    for k in (
                        "ya aplicaste a esta oferta",
                        "postulacion enviada",
                        "tu postulacion ha sido enviada",
                        "aplicaste correctamente",
                        "has aplicado con exito",
                    )
                ):
                    reporte["enviado"] = True
                    reporte["modo"] = "enviado"
                    reporte["url_confirmacion"] = post_click_info.get("url") or page.url
                    await _guardar_estado_sesion_computrabajo(context, state_path)
                    return reporte

                if not enviar:
                    reporte["enviado"] = False
                    reporte["modo"] = "pre_envio"
                    reporte["motivo_pausa"] = (
                        "Prueba controlada en Computrabajo lista antes de enviar la postulación final (enviar=False)."
                    )
                    return reporte

                # Buscar botón de envío final dentro de /match/ o [form-apply-kq]
                submit_final = page.locator(
                    "[form-apply-kq] button[type='submit']:visible, "
                    "[form-apply-kq] a.b_primary:visible, "
                    "button[type='submit']:visible, "
                    "button:has-text('Confirmar'):visible, "
                    "button:has-text('Enviar mi CV'):visible, "
                    "button:has-text('Postular'):visible, "
                    "a.b_primary:has-text('Enviar'):visible, "
                    "a.b_primary:has-text('Confirmar'):visible, "
                    "a.b_primary:has-text('Postularme'):visible"
                ).first

                if await submit_final.count() == 0:
                    reporte["errores"].append(
                        "No se encontró el botón final de confirmación o envío de postulación en Computrabajo."
                    )
                    return reporte

                await submit_final.scroll_into_view_if_needed()
                await submit_final.click()
                await page.wait_for_timeout(2800)
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception:
                    pass

                await pru._capturar(page, "computrabajo_post_envio.png", reporte)

                final_info = await page.evaluate(
                    """() => {
                        const bodyTxt = (document.body ? document.body.innerText : '').slice(0, 2200);
                        const appliedInfo = !!document.querySelector('[already-applied-box-info]:not(.hide), [already-applied-btn]:not(.hide)');
                        const errParts = [];
                        document.querySelectorAll('.field-validation-error, .validation-summary-errors, .alert-danger').forEach(el => {
                            const t = (el.innerText || '').trim();
                            if (t) errParts.push(t);
                        });
                        return { bodyTxt, appliedInfo, errTxt: errParts.join(' | '), url: window.location.href || '' };
                    }"""
                )
                if final_info.get("errTxt"):
                    reporte["errores"].append(final_info["errTxt"])
                    return reporte

                low_final = _norm(final_info.get("bodyTxt"))
                if final_info.get("appliedInfo") or any(
                    k in low_final
                    for k in (
                        "ya aplicaste",
                        "postulado",
                        "postulacion enviada",
                        "tu postulacion ha sido enviada",
                        "has aplicado",
                        "aplicaste correctamente",
                        "gracias por postularte",
                    )
                ):
                    reporte["enviado"] = True
                    reporte["modo"] = "enviado"
                    reporte["url_confirmacion"] = final_info.get("url") or page.url
                    await _guardar_estado_sesion_computrabajo(context, state_path)
                    return reporte

                reporte["errores"].append("Computrabajo no mostró confirmación explícita tras enviar la postulación.")
            except PlaywrightTimeoutError as exc:
                reporte["errores"].append(f"Timeout automatizando Computrabajo: {exc}")
            except Exception as exc:
                reporte["errores"].append(f"Error automatizando Computrabajo: {exc}")
            finally:
                if reporte.get("auth", {}).get("sesion_activa") or reporte.get("enviado"):
                    try:
                        await _guardar_estado_sesion_computrabajo(context, state_path)
                    except Exception:
                        pass
                try:
                    await context.close()
                except Exception:
                    pass
    finally:
        _liberar_lock_perfil_computrabajo(lock_handle)

    return reporte
