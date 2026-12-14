#!/usr/bin/env python3
"""
Automatización con Playwright e IA local (Ollama) para Aldaba RD (`https://www.aldaba.com/`).

Soporta:
1. Perfil Chromium persistente por usuario (`launch_persistent_context`) + respaldo `storage_state`
   (`aldaba_<uid>_chrome_profile` / `aldaba_<uid>_state.json`) para mantener sesión y `localStorage`.
2. Persistencia en MongoDB (`plataformas_registradas.aldaba` y `plataformas_cuentas.aldaba`) para recordar
   si el usuario ya cuenta con registro previo e ir directo a inicio de sesión en `/login_menu.php?lang=es`.
3. Registro inicial en `/agregar_cvitae_aviso.php?lang=es` -> `/agregar_cvitae_check.php` con lectura
   automática del PIN de 6 dígitos vía Gmail OAuth cuando está autorizado y activo, y mapeo completo del CV
   (con IA local + catálogo oficial de sectores de Aldaba).
4. Detección estricta de imágenes CAPTCHA (`captcha.php` / `input[name='captcha']`) o retos antibot sin
   resolverlos ni evadirlos automáticamente: detiene con `captcha_registro_requerido` y permite al usuario
   completar el acceso en una ventana de Chrome aislada (`abrir_ventana_acceso_manual_aldaba`).
5. Postulación en `/detalle_of.php?oferta=<ID>&lang=es` -> `/enviar_cv_login.php?oferta=<ID>&f=1&lang=es`,
   detectando vacantes cerradas, ya aplicadas, requisitos no cumplidos (`no_cumple_requisitos`) y
   respondiendo preguntas filtro con IA local estrictamente basada en el currículum real de MongoDB.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import re
import secrets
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


ALDABA_WEB = "https://www.aldaba.com"
ALDABA_HOME_RD_URL = f"{ALDABA_WEB}/index.php?lang=es&newg=Rep%FAblica%20Dominicana"
ALDABA_LOGIN_URL = f"{ALDABA_WEB}/login_menu.php?lang=es"
ALDABA_REG_MENU_URL = f"{ALDABA_WEB}/login_reg.php?lang=es"
ALDABA_REG_AVISO_URL = f"{ALDABA_WEB}/agregar_cvitae_aviso.php?lang=es"
ALDABA_REG_FULL_URL = f"{ALDABA_WEB}/agregar_cvitae.php?f=1&lang=es"

# Catálogo oficial de `<select name="profesion">` extraído del DOM real de Aldaba
ALDABA_PROFESIONES: Tuple[str, ...] = (
    "Administración",
    "Aeronáutica",
    "Agrimensura",
    "Agronomía, Agricultura",
    "Arquitectura, Construcción",
    "Artes escénicas y música",
    "Atención al Cliente",
    "Banca, Servicios Financieros",
    "Belleza y estética",
    "Biblioteconomía, Documentación",
    "Blockchain y Finanzas Digitales",
    "Ciberseguridad",
    "Ciencias Económicas",
    "Ciencias Empresariales",
    "Ciencias Sociales",
    "Comercio Exterior, Aduanas",
    "Compras",
    "Comunicación, Publicidad, Medios",
    "Consultoría, Análisis",
    "Contabilidad",
    "Creatividad, Diseño, Multimedia",
    "Cuidado de Animales",
    "Cuidado de Mayores y Dependientes",
    "Cuidado de Niños",
    "Deporte y actividades físicas",
    "Derecho",
    "Desarrollo de Negocios",
    "Desarrollo Sostenible",
    "Diseño de Moda",
    "Diseño Industrial",
    "Electricidad, Electrónica",
    "Energías Renovables",
    "Farmacia",
    "Finanzas",
    "Física",
    "Formación, Docencia",
    "Gastronomía, Cocina",
    "Gestión cultural",
    "Gestión de Datos",
    "Gestión de Impacto Social",
    "Gestión, Alta Dirección",
    "Impuestos",
    "Industria, Producción, Calidad",
    "Informática, Sistemas, Internet",
    "Ingeniería",
    "Ingeniería Ambiental",
    "Ingeniería Civil, Estructural",
    "Ingeniería Eléctrica",
    "Ingeniería Electromecánica",
    "Ingeniería Electrónica",
    "Ingeniería Industrial",
    "Ingeniería Mecánica",
    "Ingeniería Mecatrónica",
    "Ingeniería Montes, Caminos",
    "Ingeniería Naval",
    "Ingeniería Química",
    "Ingeniería Sanitaria",
    "Ingeniería Sistemas",
    "Ingeniería Telecomunicaciones",
    "Ingeniería Textil",
    "Inteligencia Artificial",
    "Investigación de Mercado",
    "Investigación y Desarrollo",
    "Letras, Humanidades, Filosofía",
    "Limpieza y mantenimiento",
    "Logística, Distribución",
    "Marketing",
    "Mecánica",
    "Medio Ambiente",
    "Ocio y recreación",
    "Oficios diversos",
    "Prevención de Riesgos",
    "Producción Audiovisual",
    "Protección Animal",
    "Psicología",
    "Psicología Industrial",
    "Química, Biología",
    "Recepción, Centralita",
    "Recursos Humanos",
    "Relaciones Internacionales",
    "Salud, Medicina",
    "Secretariado",
    "Seguridad y Salud Ocupacional",
    "Seguros",
    "Servicio Doméstico",
    "Servicio/Soporte Técnico",
    "Sin clasificar",
    "Sostenibilidad y Economía Circular",
    "Telecomunicaciones",
    "Telemarketing, Help Desk",
    "Teletrabajo",
    "Trabajo Social",
    "Traducción, Interpretación, Idiomas",
    "Transporte",
    "Transporte aéreo y marítimo",
    "Turismo, Hostelería",
    "Ventas",
    "Ventas en Exteriores",
    "Ventas en Tienda",
    "Ventas Institucionales",
    "Ventas Mayoristas",
    "Ventas Telefónicas y Online",
    "Veterinaria, Ganadería",
    "Videojuegos y Desarrollo Multimedia",
    "Voluntariado",
)

ALDABA_NIVELES_MAP: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("doctorado", "phd", "postdoctorado"), "5"),
    (("master", "maestria", "especializacion", "postgrado", "posgrado"), "4"),
    (("licenciatura", "ingenieria", "titulo universitario", "titulacion universitaria", "universitario completo", "grado", "arquitect"), "3"),
    (("universitario en curso", "estudiante universitario", "termino"), "2"),
    (("tecnico", "tecnologo", "infotep", "itla", "fp"), "11"),
    (("bachiller", "secundaria", "preparatoria"), "1"),
    (("primaria",), "-1"),
)

_ALDABA_PROFILE_ASYNC_LOCKS: Dict[str, asyncio.Lock] = {}
_ALDABA_DISK_CACHE_BYTES = 104857600  # 100 MB máx. de caché de disco


def _norm(texto: Any) -> str:
    nfkd = unicodedata.normalize("NFKD", str(texto or ""))
    sin_ac = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", sin_ac.lower()).strip()


def extraer_id_aldaba_url(url: Optional[str]) -> str:
    """Extrae el ID numérico de oferta desde URLs de `aldaba.com` (`oferta=<ID>`)."""
    if not url:
        return ""
    s = str(url).strip()
    m = re.search(r"[?&#]oferta=(\d+)", s, re.IGNORECASE)
    if m:
        return m.group(1)
    m2 = re.search(r"/(\d{5,12})(?:[/?#]|$)", s)
    return m2.group(1) if m2 else ""


def normalizar_url_detalle_aldaba(url_o_id: Optional[str]) -> str:
    """Normaliza una referencia de oferta de Aldaba hacia `detalle_of.php?oferta=<ID>&lang=es`."""
    raw = str(url_o_id or "").strip()
    if not raw:
        return ""
    if re.fullmatch(r"\d+", raw):
        return f"{ALDABA_WEB}/detalle_of.php?oferta={raw}&lang=es"
    if not raw.startswith("http"):
        raw = urljoin(ALDABA_WEB, raw)
    oid = extraer_id_aldaba_url(raw)
    if oid:
        return f"{ALDABA_WEB}/detalle_of.php?oferta={oid}&lang=es"
    return raw


def obtener_profile_dir_aldaba(usuario_id: str = "default_user", state_path: Optional[str] = None) -> str:
    """Devuelve el directorio aislado de perfil Chromium persistente para Aldaba."""
    uid = (usuario_id or "default_user").strip() or "default_user"
    base_state = state_path or pru.obtener_paths_plataforma_usuario(uid, plataforma="aldaba")[0]
    stem = os.path.splitext(base_state)[0]
    if stem.endswith("_state"):
        stem = stem[:-6]
    return f"{stem}_chrome_profile"


def _obtener_pid_lock_perfil(profile_dir: str) -> Optional[int]:
    """Devuelve el PID del proceso Chrome activo dueño de `SingletonLock`, ignorando zombis/muertos."""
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
                if rpar != -1 and len(stat_txt) > rpar + 2 and stat_txt[rpar + 2] in ("Z", "X", "x"):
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
    """Indica si el perfil Chrome persistente de Aldaba está abierto actualmente."""
    profile_dir = obtener_profile_dir_aldaba(usuario_id, state_path=state_path)
    pid = _obtener_pid_lock_perfil(profile_dir)
    return (pid is not None), pid


def _buscar_binario_chrome_usuario() -> Optional[str]:
    """Localiza Chrome o Chromium instalado en el sistema para acceso manual."""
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


def abrir_ventana_acceso_manual_aldaba(
    usuario_id: str = "default_user",
    url: Optional[str] = None,
    usuario_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Abre una ventana normal de Google Chrome con el perfil persistente `aldaba_<uid>_chrome_profile`
    para que el usuario complete manualmente el PIN de correo o el código de validación de 3 letras,
    cierre la ventana y la automatización reutilice la sesión autenticada.
    """
    uid = (usuario_id or "default_user").strip() or "default_user"
    if usuario_doc is None and uid != "default_user" and db_obtener_usuario_por_id is not None:
        try:
            usuario_doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True)
        except Exception:
            usuario_doc = None

    ya_reg = _usuario_ya_registrado_aldaba(usuario_doc)
    default_url = ALDABA_LOGIN_URL if ya_reg else ALDABA_REG_AVISO_URL
    target_url = (url or default_url).strip() or default_url

    state_path, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma="aldaba")
    profile_dir = obtener_profile_dir_aldaba(uid, state_path=state_path)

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
                f"Ya hay una ventana manual de Chrome abierta para Aldaba (PID {pid_activo}). "
                "Completa la verificación allí y ciérrala cuando termines."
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
        f"--disk-cache-size={_ALDABA_DISK_CACHE_BYTES}",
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
    threading.Thread(target=proc.wait, daemon=True).start()
    return {
        "ok": True,
        "abierto": True,
        "ya_abierto": False,
        "pid": proc.pid,
        "profile_dir": profile_dir,
        "url": target_url,
        "mensaje": (
            "Se abrió una ventana de Google Chrome en Aldaba. Completa el PIN / código de validación "
            "o tu inicio de sesión, cierra esa ventana al terminar y luego pulsa 'Ya activé mi cuenta / Reintentar'."
        ),
    }


def _limpiar_singleton_lock_huerfano(profile_dir: str) -> None:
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


async def _adquirir_lock_perfil_aldaba(profile_dir: str, timeout_seg: float = 45.0) -> Tuple[asyncio.Lock, Any]:
    """Serializa el acceso al `user_data_dir` de Aldaba entre corrutinas y procesos Python."""
    real_dir = os.path.realpath(profile_dir)
    os.makedirs(os.path.dirname(real_dir), exist_ok=True)
    async_lock = _ALDABA_PROFILE_ASYNC_LOCKS.setdefault(real_dir, asyncio.Lock())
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
                        "Ya hay otra automatización de Aldaba usando el perfil del navegador para este usuario."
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


def _liberar_lock_perfil_aldaba(lock_handle: Optional[Tuple[asyncio.Lock, Any]]) -> None:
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


def _preparar_storage_state_aldaba(state_path: Optional[str]) -> Optional[Dict[str, Any]]:
    if not state_path or not os.path.exists(state_path):
        return None
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and (data.get("cookies") or data.get("origins")):
            return data
    except Exception:
        pass
    return None


async def _guardar_estado_sesion_aldaba(context, state_path: Optional[str]) -> None:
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


async def _lanzar_chromium_aldaba(pw_ctx, headless: bool = True):
    """Lanza Chromium intentando primero el binario Playwright y cayendo a Chrome del sistema."""
    try:
        return await pw_ctx.chromium.launch(headless=headless)
    except Exception:
        for extra in ({"channel": "chrome"}, {"channel": "chromium"}, {"executable_path": "/usr/bin/google-chrome"}):
            try:
                return await pw_ctx.chromium.launch(headless=headless, **extra)
            except Exception:
                continue
        raise


async def _abrir_contexto_persistente_aldaba(
    pw_ctx,
    profile_dir: str,
    headless: bool = True,
    seed_state: Optional[Dict[str, Any]] = None,
):
    """Abre un contexto Chromium persistente aislado para `aldaba.com`."""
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
        "args": [f"--disk-cache-size={_ALDABA_DISK_CACHE_BYTES}"],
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


def _instalar_manejador_dialogs(page, dialogs_out: List[str]) -> None:
    """Captura y acepta automáticamente alertas JS nativas (`Validar()`, `#rememberMe`) para no bloquear."""
    if getattr(page, "_aldaba_dialog_hooked", False):
        return

    async def _on_dialog(dialog):
        try:
            dialogs_out.append(str(dialog.message or "").strip())
            await dialog.accept()
        except Exception:
            pass

    page.on("dialog", lambda d: asyncio.create_task(_on_dialog(d)))
    setattr(page, "_aldaba_dialog_hooked", True)


def _usuario_ya_registrado_aldaba(usuario_doc: Optional[Dict[str, Any]], email_objetivo: str = "") -> bool:
    """Lee el booleano persistido en MongoDB verificando coincidencia del correo en Aldaba."""
    if not isinstance(usuario_doc, dict):
        return False
    plat_cuentas = ((usuario_doc.get("plataformas_cuentas") or {}).get("aldaba") or {})
    if email_objetivo and isinstance(plat_cuentas, dict):
        correo_guardado = (plat_cuentas.get("correo_usado") or "").strip().lower()
        if correo_guardado and correo_guardado != email_objetivo.strip().lower():
            return False
    plat_regs = usuario_doc.get("plataformas_registradas") or {}
    if "aldaba" in plat_regs:
        return bool(plat_regs.get("aldaba"))
    if isinstance(plat_cuentas, dict):
        return bool(plat_cuentas.get("registrada"))
    return False


async def _detectar_captcha_aldaba(page) -> Optional[str]:
    """Detecta estrictamente CAPTCHA de imagen (`captcha.php`) o widgets antibot sin resolverlos."""
    antibot = await pru.detectar_bloqueo_antibot(page)
    if antibot:
        return antibot
    try:
        info = await page.evaluate(
            """() => {
                const capImg = !!document.querySelector('img[src*="captcha.php" i], img#captcha');
                const capInput = Array.from(document.querySelectorAll('input[name="captcha" i], input#captcha')).some(
                    el => el.offsetParent !== null || el.getClientRects().length > 0
                );
                const bodyTxt = (document.body ? document.body.innerText : '').toLowerCase();
                const mentions = bodyTxt.includes('copie estas 3 letras') || bodyTxt.includes('escriba estas 3 letras') || bodyTxt.includes('codigo de validacion');
                return { capImg, capInput, mentions };
            }"""
        )
        if (info.get("capImg") and info.get("capInput")) or info.get("mentions"):
            return (
                "Aldaba solicita completar manualmente un código de validación visual (3 letras de imagen CAPTCHA). "
                "Ábrelo en la ventana de Chrome del portal para completarlo de forma directa."
            )
    except Exception:
        pass
    return None


def _diagnosticar_oauth_correo(email_objetivo: str) -> str:
    token_path = pru.resolver_token_oauth_correo(email_objetivo)
    if not token_path or not os.path.exists(token_path):
        return "no_token"
    try:
        import correos_pruebas as cp
        oauth = cp.GmailOAuthClient(token_path=token_path)
        oauth.obtener_access_token()
        return "ok"
    except Exception as exc:
        low = str(exc).lower()
        if "invalid_grant" in low or "expired" in low or "revoked" in low:
            return "expired"
        return "error"


def _mensaje_pendiente_pin_aldaba(email_objetivo: str) -> str:
    st = _diagnosticar_oauth_correo(email_objetivo)
    if st == "expired":
        return (
            f"Aldaba envió un PIN de verificación a {email_objetivo}, pero el token Gmail OAuth expiró "
            f"('invalid_grant'). Reconecta tu correo en la app o completa el PIN manualmente abriendo Chrome en Aldaba."
        )
    if st == "no_token":
        return (
            f"Aldaba envió un PIN de verificación a {email_objetivo}, pero no hay token OAuth autorizado "
            f"para leer ese buzón. Autoriza Gmail OAuth o introduce el PIN manualmente en Chrome."
        )
    return (
        f"Aldaba requiere el PIN de 6 dígitos enviado a {email_objetivo}. "
        "Revisa el buzón (incluyendo Spam) o completa el paso manualmente en Chrome."
    )


def _extraer_pin_de_texto(texto: str) -> Optional[str]:
    """Extrae el PIN numérico de 6 dígitos de correos de verificación de Aldaba."""
    if not texto:
        return None
    limpio = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", str(texto), flags=re.DOTALL | re.IGNORECASE)
    limpio = re.sub(r"<[^>]+>", " ", limpio)
    limpio = re.sub(r"\s+", " ", limpio)
    patrones = (
        r"(?:pin|c[oó]digo|clave)[^:\n]{0,90}?[:\-]?\s*\b(\d{6})\b",
        r"\b(\d{6})\b",
    )
    for pat in patrones:
        m = re.search(pat, limpio, re.IGNORECASE)
        if m:
            return m.group(1)
    return None


def _extraer_pin_aldaba_gmail_oauth(
    email_objetivo: str,
    intentos: int = 8,
    espera_seg: int = 5,
    ids_previos: Optional[set] = None,
) -> Optional[str]:
    """Consulta Gmail vía OAuth (`in:anywhere aldaba`) para recuperar el PIN de 6 dígitos."""
    try:
        _, gmail = pru._crear_cliente_gmail_oauth(
            email_objetivo,
            remitentes_permitidos=("aldaba.com",),
        )
        if not gmail:
            return None

        vistos = set(ids_previos or set())
        for intento in range(1, intentos + 1):
            print(f"📧 Consultando Gmail OAuth ({intento}/{intentos}) por PIN de Aldaba...")
            mensajes = gmail.listar_correos(query="in:anywhere aldaba", limite=8)
            for m in mensajes:
                mid = m.get("id")
                if not mid or mid in vistos:
                    continue
                try:
                    completo = gmail.leer_correo(mid)
                except Exception:
                    vistos.add(mid)
                    continue

                cuerpo = f"{completo.get('asunto') or ''} {completo.get('cuerpo') or ''}"
                pin = _extraer_pin_de_texto(cuerpo)
                if not pin:
                    html_raw = pru._extraer_html_gmail_raw(gmail, mid)
                    pin = _extraer_pin_de_texto(html_raw)
                if pin:
                    return pin
                vistos.add(mid)
            if intento < intentos:
                time.sleep(espera_seg)
    except Exception as exc:
        print(f"⚠ Error consultando Gmail OAuth para PIN de Aldaba: {exc}")
    return None


def _mapear_nacionalidad_aldaba(nacionalidad: Any) -> str:
    low = _norm(nacionalidad)
    if not low or "dominic" in low:
        return "República Dominicana"
    return str(nacionalidad).strip()


def _mapear_nivel_educativo_aldaba(perfil: Dict[str, Any]) -> Tuple[str, str]:
    edus = perfil.get("educacion") or []
    partes = [
        str(perfil.get("titulo_profesional") or ""),
        " ".join(f"{e.get('titulo') or ''} {e.get('institucion') or ''}" for e in edus if isinstance(e, dict)),
    ]
    combinado = _norm(" ".join(partes))
    titulacion = ""
    if edus and isinstance(edus[0], dict):
        titulacion = str(edus[0].get("titulo") or "").strip()
    if not titulacion:
        titulacion = str(perfil.get("titulo_profesional") or "").strip()

    for claves, code in ALDABA_NIVELES_MAP:
        if any(k in combinado for k in claves):
            return code, titulacion[:120]
    return "3" if titulacion else "1", titulacion[:120]


def _mapear_anios_experiencia_aldaba(perfil: Dict[str, Any]) -> str:
    exps = perfil.get("experiencia") or []
    resumen = _norm(perfil.get("resumen") or "")
    m = re.search(r"(\d+)\s*\+?\s*anos?", resumen)
    anios = int(m.group(1)) if m else len(exps) * 2
    if anios <= 0 and not exps:
        return "0"
    if anios >= 10:
        return "10"
    if anios >= 5:
        return "5"
    if anios >= 2:
        return "2"
    return "1"


def _resolver_profesion_e_isco_aldaba(
    perfil: Dict[str, Any],
    puesto_objetivo: str = "",
) -> Tuple[str, str]:
    """Elige el sector (`profesion`) oficial de Aldaba y categoría ISCO acorde al CV usando reglas e IA."""
    texto_cv = _norm(
        " ".join([
            puesto_objetivo or "",
            str(perfil.get("titulo_profesional") or ""),
            str(perfil.get("resumen") or "")[:400],
            " ".join(str(h) for h in (perfil.get("habilidades") or [])[:15]),
        ])
    )
    reglas: Tuple[Tuple[Tuple[str, ...], str, str], ...] = (
        (("psicolog", "reclut", "seleccion"), "Psicología Industrial", "2"),
        (("recursos humanos", "gestion humana", "talento humano", "rrhh"), "Recursos Humanos", "2"),
        (("ciberseguridad", "seguridad informatica", "pentest", "soc"), "Ciberseguridad", "2"),
        (("inteligencia artificial", "machine learning", "llm", "nlp", "data science"), "Inteligencia Artificial", "2"),
        (("software", "desarrollador", "programador", "python", "react", "javascript", "full stack", "sistemas", "web", "backend", "frontend"), "Informática, Sistemas, Internet", "2"),
        (("soporte", "mesa de ayuda", "help desk", "redes", "ti ", "it "), "Servicio/Soporte Técnico", "3"),
        (("contab", "auditor", "cpa"), "Contabilidad", "2"),
        (("finanz", "tesorer"), "Finanzas", "2"),
        (("admin", "oficina", "asistente administrativo"), "Administración", "4"),
        (("venta", "comercial", "ejecutivo de cuentas"), "Ventas", "5"),
        (("atencion al cliente", "servicio al cliente", "call center"), "Atención al Cliente", "5"),
        (("marketing", "mercadeo", "redes sociales", "community"), "Marketing", "2"),
        (("logistic", "almacen", "inventario", "distribucion"), "Logística, Distribución", "4"),
        (("electric", "plc", "electronica"), "Electricidad, Electrónica", "7"),
        (("ingenier",), "Ingeniería", "2"),
        (("derecho", "abogad", "legal"), "Derecho", "2"),
        (("salud", "medic", "enfermer"), "Salud, Medicina", "2"),
    )
    prof_det = ""
    isco_det = "2"
    for kws, sector, isco in reglas:
        if any(k in texto_cv for k in kws):
            prof_det, isco_det = sector, isco
            break

    # Confirmar o refinar con Ollama si está disponible y no hubo match unívoco
    if not prof_det:
        try:
            import Pruebas_aplicar_vacantes as pav
            resp = pav.llamar_ollama_json(
                "Elige el sector exacto de la lista ALDABA_PROFESIONES y el código ISCO (1-9) que mejor describe al candidato.\n"
                "Responde SOLO JSON: {\"profesion\": \"<exacta de la lista>\", \"isco\": \"<1-9>\"}.",
                json.dumps({
                    "titulo": perfil.get("titulo_profesional") or puesto_objetivo,
                    "habilidades": (perfil.get("habilidades") or [])[:12],
                    "sectores_validos": list(ALDABA_PROFESIONES),
                }, ensure_ascii=False),
                timeout=18.0,
            )
            cand_p = str((resp or {}).get("profesion") or "").strip()
            cand_i = str((resp or {}).get("isco") or "").strip()
            if cand_p in ALDABA_PROFESIONES:
                prof_det = cand_p
            if cand_i in tuple(str(i) for i in range(10)):
                isco_det = cand_i
        except Exception:
            pass

    return prof_det or "Sin clasificar", isco_det


def preparar_datos_registro_aldaba(
    perfil: Dict[str, Any],
    email_objetivo: str = "",
    usuario_doc: Optional[Dict[str, Any]] = None,
    puesto_objetivo: str = "",
) -> Dict[str, Any]:
    """Prepara el payload estructurado para registro y CV de Aldaba desde MongoDB."""
    u = usuario_doc or {}
    nombre = (perfil.get("nombres") or u.get("nombres") or "Candidato").strip()
    apellidos = (perfil.get("apellidos") or u.get("apellidos") or "Usuario").strip()
    if " " not in f"{nombre} {apellidos}".strip():
        apellidos = apellidos or "RD"

    gen_low = _norm(u.get("genero") or perfil.get("genero") or "Masculino")
    sexo_val = "a" if gen_low.startswith(("f", "mujer")) else "o"

    dia, mes, anio = pru._parsear_fecha_nacimiento_portal(u.get("fecha_nacimiento") or perfil.get("fecha_nacimiento"))
    telefono = str(u.get("telefono_whatsapp") or perfil.get("telefono") or "").strip()
    tel_digits = re.sub(r"[^\d+ \-()]", "", telefono)[:25]

    ciudad_raw = (
        u.get("ciudad")
        or u.get("provincia")
        or str(perfil.get("ubicacion") or "").split(",")[0]
        or "Santo Domingo"
    ).strip()
    nivel_code, titulacion = _mapear_nivel_educativo_aldaba(perfil)
    profesion, isco = _resolver_profesion_e_isco_aldaba(perfil, puesto_objetivo=puesto_objetivo)
    ejercicio = _mapear_anios_experiencia_aldaba(perfil)

    formacion_lineas = []
    for ed in (perfil.get("educacion") or []):
        if not isinstance(ed, dict):
            continue
        base_ed = " - ".join(x for x in (str(ed.get("titulo") or "").strip(), str(ed.get("institucion") or "").strip()) if x)
        per_ed = str(ed.get("periodo") or "").strip()
        if base_ed and per_ed:
            formacion_lineas.append(f"{base_ed} ({per_ed})")
        elif base_ed or per_ed:
            formacion_lineas.append(base_ed or per_ed)
    exp_lineas = [
        f"{e.get('puesto') or ''} en {e.get('empresa') or ''} ({e.get('periodo') or ''}): {str(e.get('descripcion') or '').strip()[:260]}"
        for e in (perfil.get("experiencia") or [])
        if isinstance(e, dict)
    ]
    idiomas_list = perfil.get("idiomas") or []
    idiomas_partes = [
        (
            f"{i.get('idioma') or ''} ({i.get('nivel') or ''})".strip(" ()")
            if isinstance(i, dict)
            else str(i or "").strip()
        )
        for i in idiomas_list
    ]
    idiomas_txt = ", ".join(x for x in idiomas_partes if x)
    ingles_val = "1"
    id_low = _norm(idiomas_txt)
    if "ingles" in id_low or "english" in id_low:
        if any(w in id_low for w in ("avanzad", "fluid", "nativo", "c1", "c2", "b2")):
            ingles_val = "3"
        elif any(w in id_low for w in ("intermed", "b1", "conversa")):
            ingles_val = "2"

    cursos_partes = [
        (
            str(c.get("nombre") or c.get("titulo") or c.get("certificacion") or "").strip()
            if isinstance(c, dict)
            else str(c or "").strip()
        )
        for c in (perfil.get("certificaciones") or [])[:10]
    ]

    dni_val = str(u.get("numero_documento") or u.get("cedula") or "").strip()[:30]
    fecha_iso = (
        f"{int(anio):04d}-{int(mes):02d}-{int(dia):02d}"
        if (dia and mes and anio)
        else ""
    )

    return {
        "email": (email_objetivo or perfil.get("email") or "").strip().lower(),
        "nombre": nombre[:60],
        "apellidos": apellidos[:80],
        "sexo": sexo_val,
        "dni_num": dni_val,
        "dni_tipo": str(u.get("tipo_documento") or "Cédula").strip()[:30] or "Cédula",
        "telefonos": tel_digits,
        "movil": tel_digits,
        "direccion": str(perfil.get("ubicacion") or ciudad_raw or "Santo Domingo")[:200],
        "ciudad": ciudad_raw or "Santo Domingo",
        "pais": "República Dominicana",
        "nacionalidad": _mapear_nacionalidad_aldaba(u.get("nacionalidad")),
        "fecha_nacimiento_iso": fecha_iso,
        "d1": dia,
        "m1": mes,
        "a1": anio,
        "nivel": nivel_code,
        "titulacion": titulacion,
        "isco": isco,
        "profesion": profesion,
        "ejercicio": ejercicio,
        "formacion": "\n".join(x for x in formacion_lineas if x)[:2000],
        "experiencia": "\n\n".join(x for x in exp_lineas if x)[:3500],
        "informatica": ", ".join(str(h).strip() for h in (perfil.get("habilidades") or [])[:25] if h),
        "cursos": ", ".join(x for x in cursos_partes if x),
        "idiomas": idiomas_txt[:500] or "Español (Nativo)",
        "ingles": ingles_val,
        "carta": str(perfil.get("resumen") or "")[:1500],
        "li": str((perfil.get("enlaces") or {}).get("linkedin") or u.get("url_linkedin") or "").strip(),
    }


def _generar_password_aldaba(anterior: str = "") -> str:
    """Genera una contraseña segura compatible con Aldaba (sin `-` ni `#`)."""
    alfabeto = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    for _ in range(8):
        cuerpo = "".join(secrets.choice(alfabeto) for _ in range(9))
        cand = f"Ae!{cuerpo}9a"
        if cand != (anterior or "").strip():
            return cand
    return f"Ae!Aldaba{secrets.randbelow(900000) + 100000}x"


async def verificar_sesion_activa_aldaba(page, esperar_ms: int = 800) -> bool:
    """Comprueba si el navegador actual posee sesión autenticada activa en `www.aldaba.com`."""
    try:
        if esperar_ms > 0:
            await page.wait_for_timeout(esperar_ms)
        url_actual = (page.url or "").lower()
        if any(p in url_actual for p in ("login_reg.php", "login_req.php", "timeout.php", "modificar_pwd.php")):
            return False

        estado = await page.evaluate(
            """() => {
                const isVis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
                const title = (document.title || '').toLowerCase();
                const bodyTxt = (document.body ? document.body.innerText : '').toLowerCase();

                const loginFormVisible = Array.from(
                    document.querySelectorAll('form[name="data"] input#password, form[name="data"] input[name="empresa"], form[action*="login_menu" i] input[type="password"]')
                ).some(isVis);
                const pwdRenewVisible = !!document.querySelector('form[action*="modificar_pwd" i]');
                const loginReq = bodyTxt.includes('identificación requerida') || bodyTxt.includes('identificacion requerida')
                    || bodyTxt.includes('su sesión ha caducado') || bodyTxt.includes('su sesion ha caducado')
                    || pwdRenewVisible;

                const authLinks = Array.from(document.querySelectorAll('a[href], button[onclick], input[onclick]')).some(el => {
                    const h = ((el.getAttribute('href') || '') + ' ' + (el.getAttribute('onclick') || '')).toLowerCase();
                    const t = (el.innerText || el.value || '').toLowerCase();
                    return h.includes('modificar_cv') || h.includes('corregir_cv')
                        || h.includes('desactivar_cv') || h.includes('detalle_cv')
                        || h.includes('ver_envios') || h.includes('agregar_vida')
                        || h.includes('salir.php')
                        || t.includes('cerrar sesion') || t.includes('cerrar sesión')
                        || t.includes('modificar curr') || t.includes('corregir curr');
                });
                const panelTitle = title.includes('panel de control') || title.includes('control panel')
                    || title.includes('configuración candidatos') || title.includes('registro de cv')
                    || title.includes('aldaba - carpetas');
                const guestRegVisible = Array.from(
                    document.querySelectorAll('a[href*="login_reg.php"], a[href*="agregar_cvitae_aviso.php"]')
                ).some(isVis);
                const sendFormVisible = !!(
                    (window.location.href || '').toLowerCase().includes('enviar_cv_login.php')
                    && document.querySelector('form[action*="enviar_cv" i]')
                    && !loginReq
                );
                return { loginFormVisible, pwdRenewVisible, loginReq, authLinks, panelTitle, guestRegVisible, sendFormVisible };
            }"""
        )
        if estado.get("loginFormVisible") or estado.get("pwdRenewVisible") or estado.get("loginReq"):
            return False
        if estado.get("authLinks") or estado.get("panelTitle") or estado.get("sendFormVisible"):
            return True
        if "login_menu.php" in url_actual:
            return not estado.get("guestRegVisible")
        if ("detalle_of.php" in url_actual or "ver_ofertas.php" in url_actual) and not estado.get("guestRegVisible"):
            return True
        return False
    except Exception:
        return False


async def _renovar_password_obligatoria_aldaba(
    page,
    email_objetivo: str,
    password_actual: str,
    usuario_id: str,
    reporte: Dict[str, Any],
    state_path: Optional[str] = None,
) -> Tuple[bool, str]:
    """Completa la renovación obligatoria de contraseña (`modificar_pwd.php`) y persiste la nueva clave."""
    nueva_pwd = _generar_password_aldaba(password_actual)
    pwd_inputs = page.locator("form[action*='modificar_pwd' i] input[type='password']:visible")
    total_pwds = await pwd_inputs.count()
    if total_pwds == 0:
        pwd_inputs = page.locator("input#password1:visible, input#password2:visible, input[name*='password' i]:visible")
        total_pwds = await pwd_inputs.count()
    if total_pwds == 0:
        return False, password_actual

    for idx in range(total_pwds):
        inp = pwd_inputs.nth(idx)
        name_attr = ((await inp.get_attribute("name")) or "").lower()
        id_attr = ((await inp.get_attribute("id")) or "").lower()
        if any(k in name_attr or k in id_attr for k in ("old", "actual", "ant", "prev")):
            await inp.fill(password_actual)
        else:
            await inp.fill(nueva_pwd)

    await pru._capturar(page, "aldaba_renovar_password.png", reporte)
    btn_upd = page.locator(
        "form[action*='modificar_pwd' i] input[name='button']:visible, "
        "form[action*='modificar_pwd' i] input[value*='Actualizar' i]:visible, "
        "form[action*='modificar_pwd' i] input[type='submit']:visible, "
        "form[action*='modificar_pwd' i] button[type='submit']:visible"
    ).first
    if await btn_upd.count() > 0:
        await btn_upd.click()
    else:
        await pwd_inputs.last.press("Enter")

    await page.wait_for_timeout(2500)
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass
    await pru._capturar(page, "aldaba_post_renovar_password.png", reporte)

    if await verificar_sesion_activa_aldaba(page, esperar_ms=600):
        reporte["_password_actualizado"] = nueva_pwd
        sp = state_path or pru.obtener_paths_plataforma_usuario(usuario_id, plataforma="aldaba")[0]
        try:
            pru._guardar_estado_plataforma_mongodb(
                usuario_id,
                "aldaba",
                {**reporte, "registrada": True, "sesion_activa": True, "correo_validado": True, "validada_correo": True},
                email_objetivo,
                ALDABA_WEB,
                sp,
                clave_usada=nueva_pwd,
                nombre_portal="Aldaba",
            )
        except Exception:
            pass
        return True, nueva_pwd

    return False, password_actual


async def _intentar_login_aldaba(
    page,
    email_objetivo: str,
    password_final: str,
    reporte: Dict[str, Any],
    dialogs: List[str],
    usuario_id: str = "default_user",
    state_path: Optional[str] = None,
) -> Tuple[bool, str, str]:
    """Autentica en `login_menu.php?lang=es` seleccionando rol Candidato (`empresa='0'`)."""
    await page.goto(ALDABA_LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
    await page.wait_for_timeout(1000)

    if await verificar_sesion_activa_aldaba(page, esperar_ms=500):
        return True, "", "ya_activa"

    if await page.locator("form[action*='modificar_pwd' i]").count() > 0:
        ok_pwd, _ = await _renovar_password_obligatoria_aldaba(
            page, email_objetivo, password_final, usuario_id, reporte, state_path=state_path
        )
        if ok_pwd:
            return True, "", "ok"

    cap_login = await _detectar_captcha_aldaba(page)
    if cap_login:
        await pru._capturar(page, "aldaba_captcha_login.png", reporte)
        return False, cap_login, "captcha_registro_requerido"

    email_inp = page.locator("form[name='data'] input[name='email']:visible, input[type='email']:visible").first
    pass_inp = page.locator("form[name='data'] input#password:visible, input[name='password']:visible").first
    if await email_inp.count() == 0 or await pass_inp.count() == 0:
        return False, "No se encontró el formulario de acceso en Aldaba.", "form_no_encontrado"

    await email_inp.fill(email_objetivo)
    await pass_inp.fill(password_final)

    radio_cand = page.locator("input#tipo0, input[type='radio'][name='empresa'][value='0']").first
    if await radio_cand.count() > 0:
        await radio_cand.check()

    dialogs_antes = len(dialogs)
    await pru._capturar(page, "aldaba_login_form.png", reporte)

    btn_submit = page.locator("#boton-enviar, form[name='data'] button[type='submit'], form[name='data'] input[type='submit']").first
    if await btn_submit.count() > 0:
        await btn_submit.click()
    else:
        await pass_inp.press("Enter")

    await page.wait_for_timeout(3000)
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass

    await pru._capturar(page, "aldaba_post_login.png", reporte)

    if await page.locator("form[action*='modificar_pwd' i]").count() > 0:
        ok_pwd, nueva_pwd = await _renovar_password_obligatoria_aldaba(
            page, email_objetivo, password_final, usuario_id, reporte, state_path=state_path
        )
        if ok_pwd:
            password_final = nueva_pwd
            return True, "", "ok"

    if await verificar_sesion_activa_aldaba(page, esperar_ms=600):
        return True, "", "ok"

    body_txt = await page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 2200)")
    low_body = _norm(f"{' | '.join(dialogs[dialogs_antes:])} {body_txt}")

    pin_login_vis = await page.locator("input#pin:visible, input[name='pin']:visible").count() > 0
    if pin_login_vis or any(
        k in low_body
        for k in (
            "introduzca el pin",
            "verificacion en dos pasos",
            "codigo enviado a su correo",
            "autenticacion en dos pasos",
        )
    ):
        return False, "Aldaba solicitó un código PIN de verificación en dos pasos al iniciar sesión.", "pendiente_validacion_correo"

    if any(
        k in low_body
        for k in (
            "no aparece registrado a nombre de ningun candidato",
            "no aparece registrado",
            "correo es incorrecto",
            "no existe",
            "no se encuentra registrad",
            "not registered",
            "no esta registrado",
        )
    ):
        return False, "El correo aún no tiene cuenta registrada en Aldaba.", "cuenta_no_existe"

    if any(k in low_body for k in ("incorrecta", "incorrecto", "error", "invalido", "invalid", "no coincide", "datos incorrectos")):
        return (
            False,
            f"No se pudo autenticar en Aldaba con ese correo/contraseña ({email_objetivo}).",
            "credenciales_invalidas",
        )

    return False, "No se confirmó sesión activa tras enviar el formulario de inicio de sesión en Aldaba.", "login_no_confirmado"


async def _seleccionar_opcion_segura(page, selector: str, objetivos: Tuple[str, ...]) -> bool:
    """Selecciona en `<select>` por value o texto normalizado evitando fallos si no existe la opción."""
    try:
        loc = page.locator(selector).first
        if await loc.count() == 0:
            return False
        elegido = await loc.evaluate(
            """(sel, cands) => {
                const norm = (s) => (s || '').normalize('NFD').replace(/[\\u0300-\\u036f]/g, '').toLowerCase().trim();
                const opts = Array.from(sel.options || [])
                    .filter(o => !o.disabled)
                    .map(o => ({
                        v: o.value,
                        t: (o.textContent || '').trim(),
                        vn: norm(o.value),
                        tn: norm(o.textContent)
                    }));
                for (const rawC of cands) {
                    const cn = norm(rawC);
                    if (!cn) continue;
                    const exact = opts.find(o => o.vn === cn || o.tn === cn);
                    if (exact) return exact.v;
                }
                for (const rawC of cands) {
                    const cn = norm(rawC);
                    if (!cn) continue;
                    const partial = opts.find(o => (o.vn && o.vn.includes(cn)) || (o.tn && o.tn.includes(cn)));
                    if (partial) return partial.v;
                }
                const firstNonEmpty = opts.find(o => o.v && o.v !== '0' && o.v !== 'none');
                return firstNonEmpty ? firstNonEmpty.v : null;
            }""",
            list(objetivos),
        )
        if elegido is not None:
            await loc.select_option(value=str(elegido))
            return True
    except Exception:
        pass
    return False


async def _rellenar_formulario_cv_aldaba(
    page,
    datos_reg: Dict[str, Any],
    password_final: str,
) -> Dict[str, Any]:
    """Completa dinámicamente los campos visibles de creación o modificación de cuenta/CV en Aldaba."""
    completados: List[str] = []

    # 1) Seleccionar País PRIMERO: en `agregar_cvitae_pre.php` cambiar `pais` envía y recarga la página
    try:
        pais_sel = page.locator("form[name='CV'] select[name='pais']:visible, select[name='pais']:visible").first
        if await pais_sel.count() > 0:
            cur_pais = (await pais_sel.input_value() or "").strip()
            had_reload_handler = bool(await pais_sel.get_attribute("onchange"))
            if cur_pais in ("", "0") or _norm(cur_pais) != _norm(datos_reg["pais"]):
                if await _seleccionar_opcion_segura(page, "select[name='pais']", (datos_reg["pais"], "República Dominicana")):
                    completados.append("pais")
                    if had_reload_handler:
                        await page.wait_for_timeout(2500)
                        try:
                            await page.wait_for_load_state("domcontentloaded", timeout=15000)
                        except Exception:
                            pass
                    else:
                        await page.wait_for_timeout(400)
            else:
                completados.append("pais")
    except Exception:
        pass

    async def _fill_if_visible(sel: str, val: str, name: str):
        if not val:
            return
        try:
            loc = page.locator(sel).first
            if await loc.count() > 0 and await loc.is_visible():
                cur = (await loc.input_value() or "").strip()
                if not cur or name in ("email", "email_c", "password", "password_dup"):
                    await loc.fill(val)
                    completados.append(name)
        except Exception:
            pass

    pw_segura = re.sub(r"[\-#]+", "A", str(password_final or ""))
    await _fill_if_visible("input[name='email']", datos_reg["email"], "email")
    await _fill_if_visible("input[name='email_c'], input[name='email2']", datos_reg["email"], "email_c")
    await _fill_if_visible("input[name='password']", pw_segura, "password")
    await _fill_if_visible(
        "input[name='password_dup'], input[name='password2'], input[name='password_c'], input[name='repassword']",
        pw_segura,
        "password_dup",
    )
    await _fill_if_visible("input[name='nombre']", datos_reg["nombre"], "nombre")
    await _fill_if_visible("input[name='apellidos']", datos_reg["apellidos"], "apellidos")

    # Sexo ('o'=Hombre, 'a'=Mujer, 'n'=No contesta)
    try:
        r_sex = page.locator(f"input[type='radio'][name='sexo'][value='{datos_reg['sexo']}']").first
        if await r_sex.count() > 0 and await r_sex.is_visible():
            await r_sex.check()
            completados.append("sexo")
    except Exception:
        pass

    if datos_reg.get("dni_num"):
        await _fill_if_visible("input[name='dni_num']", datos_reg["dni_num"], "dni_num")
        sel_dni = page.locator("select[name='dni_tipo']:visible").first
        if await sel_dni.count() > 0:
            if await _seleccionar_opcion_segura(page, "select[name='dni_tipo']", (datos_reg["dni_tipo"], "Cédula", "Pasaporte", "Otro")):
                completados.append("dni_tipo")
        else:
            await _fill_if_visible("input[name='dni_tipo']", datos_reg["dni_tipo"], "dni_tipo")

    await _fill_if_visible("input[name='telefonos']", datos_reg["telefonos"], "telefonos")
    await _fill_if_visible("input[name='movil']", datos_reg["movil"], "movil")
    await _fill_if_visible("textarea[name='direccion']", datos_reg["direccion"], "direccion")

    # Ciudad y Nacionalidad (tras recargar país)
    ciudades_cands = (
        ("Distrito Nacional", "Santo Domingo Este", "Santo Domingo Oeste", "Santo Domingo Norte", "Otra ciudad")
        if _norm(datos_reg["ciudad"]) == "santo domingo"
        else (datos_reg["ciudad"], "Distrito Nacional", "Santo Domingo Este", "Otra ciudad")
    )
    if await _seleccionar_opcion_segura(page, "select[name='ciudad']", ciudades_cands):
        completados.append("ciudad")
    if await _seleccionar_opcion_segura(page, "select[name='nacionalidad']", (datos_reg["nacionalidad"], "República Dominicana")):
        completados.append("nacionalidad")

    # Fecha de nacimiento (`input[type='date'][name='nacimiento']` o `d1/m1/a1` o `v_edad_nc`)
    nac_inp = page.locator("input[name='nacimiento']:visible").first
    if await nac_inp.count() > 0:
        if datos_reg.get("fecha_nacimiento_iso"):
            await nac_inp.fill(datos_reg["fecha_nacimiento_iso"])
            completados.append("nacimiento")
        else:
            chk_nc = page.locator("#v_edad_nc:visible, input[name='v_edad_nc']:visible").first
            if await chk_nc.count() > 0 and not await chk_nc.is_checked():
                await chk_nc.check()
                completados.append("v_edad_nc")
    else:
        if datos_reg["d1"]:
            await _seleccionar_opcion_segura(page, "select[name='d1']", (datos_reg["d1"],))
        if datos_reg["m1"]:
            await _seleccionar_opcion_segura(page, "select[name='m1']", (datos_reg["m1"],))
        if datos_reg["a1"]:
            await _seleccionar_opcion_segura(page, "select[name='a1']", (datos_reg["a1"],))

    # Nivel educativo, ISCO, área profesional, años de ejercicio
    if await _seleccionar_opcion_segura(page, "select[name='nivel']", (datos_reg["nivel"],)):
        completados.append("nivel")
    await _fill_if_visible("input[name='titulacion']", datos_reg["titulacion"], "titulacion")
    if await _seleccionar_opcion_segura(page, "select[name='isco']", (datos_reg["isco"],)):
        completados.append("isco")
    if await _seleccionar_opcion_segura(page, "select[name='profesion']", (datos_reg["profesion"], "Sin clasificar")):
        completados.append("profesion")
    if await _seleccionar_opcion_segura(page, "select[name='ejercicio']", (datos_reg["ejercicio"], "1", "0")):
        completados.append("ejercicio")

    # Textos del CV (sin inventar cifras salariales: s_actual/s_deseado quedan vacíos)
    await _fill_if_visible("textarea[name='formacion']", datos_reg["formacion"], "formacion")
    await _fill_if_visible("textarea[name='experiencia']", datos_reg["experiencia"], "experiencia")
    await _fill_if_visible("textarea[name='informatica']", datos_reg["informatica"], "informatica")
    await _fill_if_visible("textarea[name='cursos']", datos_reg["cursos"], "cursos")
    await _fill_if_visible("textarea[name='idiomas']", datos_reg["idiomas"], "idiomas")
    await _fill_if_visible("textarea[name='carta']", datos_reg["carta"], "carta")
    await _fill_if_visible("input[name='li']", datos_reg["li"], "li")

    try:
        r_ing = page.locator(f"input[type='radio'][name='ingles'][value='{datos_reg['ingles']}']").first
        if await r_ing.count() > 0 and await r_ing.is_visible():
            await r_ing.check()
            completados.append("ingles")
    except Exception:
        pass

    try:
        c_ind = page.locator("input[type='checkbox'][name='contrato[]'][value='0']").first
        if await c_ind.count() > 0 and await c_ind.is_visible() and not await c_ind.is_checked():
            await c_ind.check()
    except Exception:
        pass

    try:
        chk_pol = page.locator("input[type='checkbox'][name='politica'], input#pd").first
        if await chk_pol.count() > 0 and await chk_pol.is_visible() and not await chk_pol.is_checked():
            await chk_pol.check()
            completados.append("politica")
    except Exception:
        pass

    return {"campos_rellenados": completados}


async def asegurar_cuenta_y_sesion_aldaba(
    email: Optional[str] = None,
    password: Optional[str] = None,
    headless: bool = True,
    storage_state_path: Optional[str] = None,
    usuario_id: str = "default_user",
    usuario_doc: Optional[Dict[str, Any]] = None,
    solo_validar_formulario: bool = False,
    puesto_objetivo: Optional[str] = None,
    cv_id: Optional[str] = None,
    perfil_cv: Optional[Dict[str, Any]] = None,
    context_externo: Any = None,
    page_externa: Any = None,
    url_verificacion_sesion: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Reutiliza sesión persistente de Aldaba, inicia sesión directa en `/login_menu.php?lang=es`
    cuando `plataformas_registradas.aldaba` es True en MongoDB, o inicia el registro con PIN
    vía `/agregar_cvitae_aviso.php?lang=es` leyendo el PIN desde Gmail OAuth si está activo.
    """
    uid = (usuario_id or "default_user").strip() or "default_user"
    if usuario_doc is None and uid != "default_user" and db_obtener_usuario_por_id is not None:
        try:
            usuario_doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True)
        except Exception:
            usuario_doc = None

    email_objetivo = (
        email
        or (usuario_doc or {}).get("correo_vacantes")
        or (usuario_doc or {}).get("email")
        or pru.DEFAULT_EMAIL
    ).strip().lower()

    default_state_path, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma="aldaba")
    state_path_final = storage_state_path or default_state_path
    os.makedirs(os.path.dirname(state_path_final), exist_ok=True)
    profile_dir_final = obtener_profile_dir_aldaba(uid, state_path=state_path_final)

    password_final = pru.obtener_o_crear_credencial_plataforma(
        uid,
        email_objetivo,
        password_explicita=password,
        plataforma="aldaba",
        usuario_doc=usuario_doc,
    )

    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get("aldaba") or {}
    correo_guardado = (plat_guardada.get("correo_usado") or "").strip().lower()
    mismo_correo = (not correo_guardado) or (correo_guardado == email_objetivo)
    cuenta_en_bd = _usuario_ya_registrado_aldaba(usuario_doc, email_objetivo=email_objetivo)

    reporte: Dict[str, Any] = {
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "plataforma": "aldaba",
        "base_url": ALDABA_WEB,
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

    perfil = perfil_cv or pru.cargar_perfil_cv(
        email=email_objetivo,
        usuario_id=uid,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto_objetivo,
        cv_id=cv_id,
    )
    datos_reg = preparar_datos_registro_aldaba(
        perfil,
        email_objetivo=email_objetivo,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto_objetivo or "",
    )
    reporte["candidato"] = f"{datos_reg['nombre']} {datos_reg['apellidos']}".strip()

    if solo_validar_formulario:
        reporte["estado"] = "solo_validacion_formulario"
        reporte["datos_preparados"] = {
            k: v for k, v in datos_reg.items() if k not in ("password",)
        }
        reporte["detalle"] = "Datos de registro y CV de Aldaba preparados sin enviar formularios."
        return reporte

    state_limpio = _preparar_storage_state_aldaba(state_path_final) if mismo_correo else None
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
    dialogs: List[str] = []

    try:
        if context is None:
            en_uso, pid_uso = perfil_chrome_en_uso(uid, state_path=state_path_final)
            if en_uso:
                msg_uso = (
                    f"La ventana manual de Chrome para Aldaba sigue abierta (PID {pid_uso}). "
                    "Termina allí tu registro o verificación, cierra esa ventana y vuelve a intentar."
                )
                reporte["estado"] = "perfil_en_uso"
                reporte["detalle"] = msg_uso
                reporte["errores"].append(msg_uso)
                return reporte
            pw_ctx = await async_playwright().start()
            lock_handle = await _adquirir_lock_perfil_aldaba(profile_dir_final)
            context = await _abrir_contexto_persistente_aldaba(
                pw_ctx,
                profile_dir=profile_dir_final,
                headless=headless,
                seed_state=state_limpio,
            )
            page = context.pages[0] if context.pages else await context.new_page()
        elif page is None:
            page = context.pages[0] if context.pages else await context.new_page()

        _instalar_manejador_dialogs(page, dialogs)

        # Fase 1: Reutilizar sesión persistente guardada en Chrome o storage_state
        if perfil_persistente_existia or state_limpio is not None:
            try:
                url_probe = url_verificacion_sesion or ALDABA_HOME_RD_URL
                await page.goto(url_probe, wait_until="domcontentloaded", timeout=30000)
                if await verificar_sesion_activa_aldaba(page, esperar_ms=800):
                    reporte["sesion_activa"] = True
                    reporte["sesion_reutilizada"] = True
                    reporte["reutilizo_estado_guardado"] = True
                    reporte["registrada"] = True
                    reporte["ya_existia"] = True
                    reporte["ya_registrado"] = True
                    reporte["correo_validado"] = True
                    reporte["validada_correo"] = True
                    reporte["perfil_plataforma_completo"] = True
                    reporte["estado"] = "cuenta_existente_reutilizada"
                    reporte["detalle"] = f"Se reutilizó la sesión guardada en Aldaba para {email_objetivo}."
                    await _guardar_estado_sesion_aldaba(context, state_path_final)
                    pru._guardar_estado_plataforma_mongodb(
                        uid, "aldaba", reporte, email_objetivo, ALDABA_WEB, state_path_final,
                        clave_usada=password_final, nombre_portal="Aldaba",
                    )
                    return reporte
            except Exception:
                pass

        # Fase 2: Si ya estaba registrada en MongoDB (o tiene credencial guardada), ir directo al login
        if cuenta_en_bd:
            ok_login, err_login, cod_login = await _intentar_login_aldaba(
                page, email_objetivo, password_final, reporte, dialogs
            )
            if ok_login:
                reporte["sesion_activa"] = True
                reporte["registrada"] = True
                reporte["ya_existia"] = True
                reporte["ya_registrado"] = True
                reporte["correo_validado"] = True
                reporte["validada_correo"] = True
                reporte["perfil_plataforma_completo"] = True
                reporte["estado"] = "cuenta_existente_autenticada"
                reporte["detalle"] = f"Sesión iniciada en Aldaba para {email_objetivo}."
                await _guardar_estado_sesion_aldaba(context, state_path_final)
                pru._guardar_estado_plataforma_mongodb(
                    uid, "aldaba", reporte, email_objetivo, ALDABA_WEB, state_path_final,
                    clave_usada=password_final, nombre_portal="Aldaba",
                )
                return reporte

            if cod_login != "cuenta_no_existe":
                if cod_login in ("captcha_registro_requerido", "pendiente_validacion_correo"):
                    reporte["estado"] = cod_login
                elif cod_login == "credenciales_invalidas":
                    reporte["estado"] = "cuenta_existente_requiere_clave"
                else:
                    reporte["estado"] = "error_autenticacion"
                reporte["detalle"] = err_login
                reporte["errores"].append(err_login)
                pru._guardar_estado_plataforma_mongodb(
                    uid, "aldaba", reporte, email_objetivo, ALDABA_WEB, state_path_final,
                    clave_usada=None, nombre_portal="Aldaba",
                )
                return reporte

        # Fase 3: Registro oficial con verificación por PIN (`/agregar_cvitae_aviso.php?lang=es`)
        ids_previos = pru.obtener_ids_previos_td_oauth(
            email_objetivo,
            remitentes_permitidos=("aldaba.com",),
            query_gmail="in:anywhere aldaba",
        )
        await page.goto(ALDABA_HOME_RD_URL, wait_until="domcontentloaded", timeout=25000)
        await page.goto(ALDABA_REG_AVISO_URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(1000)

        cap_aviso = await _detectar_captcha_aldaba(page)
        if cap_aviso:
            await pru._capturar(page, "aldaba_captcha_aviso.png", reporte)
            reporte["estado"] = "captcha_registro_requerido"
            reporte["detalle"] = cap_aviso
            reporte["errores"].append(cap_aviso)
            return reporte

        await page.locator("#pd, input[name='pd']").first.check()
        await page.locator("input[name='email']").first.fill(email_objetivo)
        await page.locator("input[name='email2']").first.fill(email_objetivo)
        await pru._capturar(page, "aldaba_registro_aviso.png", reporte)
        await page.locator("input[value='Continuar'], input[name='Button']").first.click()
        await page.wait_for_timeout(3000)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=15000)
        except Exception:
            pass
        await pru._capturar(page, "aldaba_registro_pin.png", reporte)

        txt_post_aviso = _norm(await page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 2000)"))
        if any(k in txt_post_aviso for k in ("ya esta registrado", "ya se encuentra registrado", "already registered", "correo ya existe")):
            reporte["ya_existia"] = True
            reporte["ya_registrado"] = True
            ok_l, err_l, cod_l = await _intentar_login_aldaba(page, email_objetivo, password_final, reporte, dialogs)
            if ok_l:
                reporte["sesion_activa"] = True
                reporte["registrada"] = True
                reporte["correo_validado"] = True
                reporte["validada_correo"] = True
                reporte["estado"] = "cuenta_existente_autenticada"
                await _guardar_estado_sesion_aldaba(context, state_path_final)
                pru._guardar_estado_plataforma_mongodb(
                    uid, "aldaba", reporte, email_objetivo, ALDABA_WEB, state_path_final,
                    clave_usada=password_final, nombre_portal="Aldaba",
                )
                return reporte
            reporte["estado"] = "cuenta_existente_requiere_clave" if cod_l == "credenciales_invalidas" else cod_l
            reporte["detalle"] = err_l
            reporte["errores"].append(err_l)
            return reporte

        # Pantalla de introducción de PIN de 6 dígitos (`agregar_cvitae_check.php`)
        pin_input = page.locator("input#pin:visible, input[name='pin']:visible").first
        if await pin_input.count() > 0:
            pin_val = _extraer_pin_aldaba_gmail_oauth(
                email_objetivo,
                intentos=6,
                espera_seg=5,
                ids_previos=ids_previos,
            ) or _extraer_pin_aldaba_gmail_oauth(
                email_objetivo,
                intentos=1,
                espera_seg=1,
                ids_previos=set(),
            )
            if not pin_val:
                msg_pin = _mensaje_pendiente_pin_aldaba(email_objetivo)
                reporte["estado"] = "pendiente_validacion_correo"
                reporte["detalle"] = msg_pin
                reporte["errores"].append(msg_pin)
                return reporte

            await pin_input.fill(pin_val)
            btn_pin = page.locator("form[name='data'] input[name='Button']:visible, input[value='Continuar']:visible, button:has-text('Continuar'):visible, input[type='submit']:visible").first
            if await btn_pin.count() > 0:
                await btn_pin.click()
            else:
                await pin_input.press("Enter")
            await page.wait_for_timeout(3000)
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=15000)
            except Exception:
                pass
            await pru._capturar(page, "aldaba_registro_post_pin.png", reporte)

        # Si el formulario requiere documento obligatorio (`dni_num`) y el usuario no lo registró aún, solicitarlo cleanly
        if await page.locator("form[name='CV'] input[name='dni_num']:visible").count() > 0 and not datos_reg.get("dni_num"):
            await pru._capturar(page, "aldaba_registro_datos_cv.png", reporte)
            reporte["estado"] = "perfil_plataforma_pendiente"
            reporte["faltantes"] = ["tipo_documento", "numero_documento", "nacionalidad"]
            reporte["detalle"] = (
                "Aldaba exige un documento de identidad (Cédula/Pasaporte) para crear tu cuenta. "
                "Completa tu número de documento y nacionalidad para continuar."
            )
            return reporte

        # Comprobar si la pantalla posterior al PIN trae código CAPTCHA visual antes de enviar
        cap_post_pin = await _detectar_captcha_aldaba(page)
        await _rellenar_formulario_cv_aldaba(page, datos_reg, password_final)
        await pru._capturar(page, "aldaba_registro_datos_cv.png", reporte)

        if cap_post_pin:
            reporte["estado"] = "captcha_registro_requerido"
            reporte["detalle"] = (
                f"{cap_post_pin} Los campos de tu cuenta y currículum se prepararon automáticamente."
            )
            reporte["errores"].append(reporte["detalle"])
            return reporte

        # Enviar formulario final de registro (`form[name='CV'] input[name='boton']`)
        btn_reg_final = page.locator(
            "form[name='CV'] input[name='boton']:visible, form[name='CV'] input[value*='Registrar' i]:visible, form[name='CV'] input[type='submit']:visible, form[name='CV'] button[type='submit']:visible"
        ).first
        dialogs_reg_antes = len(dialogs)
        if await btn_reg_final.count() > 0:
            try:
                async with page.expect_navigation(wait_until="domcontentloaded", timeout=15000):
                    await btn_reg_final.click()
            except Exception:
                pass
            await page.wait_for_timeout(2000)
            await pru._capturar(page, "aldaba_registro_finalizado.png", reporte)
        if len(dialogs) > dialogs_reg_antes:
            reporte["errores"].extend(dialogs[dialogs_reg_antes:])

        if await verificar_sesion_activa_aldaba(page, esperar_ms=800):
            res_cv2 = await _completar_perfil_cv_aldaba(
                page, datos_reg, reporte, dialogs, perfil_cv=perfil, usuario_doc=usuario_doc
            )
            if res_cv2.get("ok") and not res_cv2.get("incompleto"):
                _guardar_cv_sync_aldaba(state_path_final, uid, _cv_sync_signature_aldaba(perfil, usuario_doc, datos_reg))
            reporte["sesion_activa"] = True
            reporte["registrada"] = True
            reporte["cuenta_creada"] = True
            reporte["correo_validado"] = True
            reporte["validada_correo"] = True
            reporte["perfil_plataforma_completo"] = bool(res_cv2.get("ok") and not res_cv2.get("incompleto"))
            reporte["estado"] = "cuenta_creada_y_verificada"
            reporte["detalle"] = f"Cuenta y currículum registrados en Aldaba para {email_objetivo}."
            await _guardar_estado_sesion_aldaba(context, state_path_final)
            pru._guardar_estado_plataforma_mongodb(
                uid, "aldaba", reporte, email_objetivo, ALDABA_WEB, state_path_final,
                clave_usada=password_final, nombre_portal="Aldaba",
            )
            return reporte

        reporte["estado"] = "pendiente_validacion_correo"
        reporte["detalle"] = (
            f"No se pudo completar automáticamente el registro en Aldaba para {email_objetivo}. "
            "Verifica el PIN o completa el paso en una ventana de Chrome."
        )
        reporte["errores"].append(reporte["detalle"])
        return reporte

    except PlaywrightTimeoutError as exc:
        reporte["estado"] = "error_red"
        reporte["detalle"] = f"Timeout conectando a Aldaba: {exc}"
        reporte["errores"].append(reporte["detalle"])
        return reporte
    except Exception as exc:
        reporte["estado"] = "error"
        reporte["detalle"] = f"Error autenticando en Aldaba: {exc}"
        reporte["errores"].append(reporte["detalle"])
        return reporte
    finally:
        if context_externo is None:
            if reporte.get("sesion_activa"):
                try:
                    await _guardar_estado_sesion_aldaba(context, state_path_final)
                except Exception:
                    pass
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
            _liberar_lock_perfil_aldaba(lock_handle)
            if pw_ctx is not None:
                try:
                    await pw_ctx.stop()
                except Exception:
                    pass


_MESES_ES_ALDABA = {
    "ene": "1", "enero": "1",
    "feb": "2", "febrero": "2",
    "mar": "3", "marzo": "3",
    "abr": "4", "abril": "4",
    "may": "5", "mayo": "5",
    "jun": "6", "junio": "6",
    "jul": "7", "julio": "7",
    "ago": "8", "agosto": "8",
    "sep": "9", "sept": "9", "septiembre": "9",
    "oct": "10", "octubre": "10",
    "nov": "11", "noviembre": "11",
    "dic": "12", "diciembre": "12",
}


def _parsear_fecha_token_aldaba(token: str) -> Tuple[str, str]:
    """Extrae `(mes_1_12, anio_YYYY)` desde fragmentos como `09/2021`, `Ene 2025` o `2022`."""
    t = _norm(token)
    if not t or any(k in t for k in ("actual", "presente", "curso", "hoy", "current")):
        return "", ""
    m = re.search(r"(\d{1,2})\s*[/\-]\s*(\d{4})", t)
    if m:
        mes_n = int(m.group(1))
        anio = m.group(2)
        return (str(mes_n) if 1 <= mes_n <= 12 else ""), anio
    anio_m = re.search(r"\b(19\d{2}|20\d{2})\b", t)
    anio = anio_m.group(1) if anio_m else ""
    mes = ""
    for palabra, num in _MESES_ES_ALDABA.items():
        if re.search(rf"\b{palabra}\b", t):
            mes = num
            break
    return mes, anio


def _parsear_periodo_aldaba(periodo: Any) -> Tuple[str, str, str, str, bool]:
    """Convierte un rango de fechas en `(mes_ini, anio_ini, mes_fin, anio_fin, finalizado)`."""
    txt = str(periodo or "").strip()
    if not txt:
        return "", "", "", "", False
    partes = re.split(r"\s*(?:–|—|-|\ba\b|\bhasta\b)\s*", txt, maxsplit=1)
    mes_i, anio_i = _parsear_fecha_token_aldaba(partes[0])
    if len(partes) > 1:
        part_fin = _norm(partes[1])
        en_curso = any(k in part_fin for k in ("actual", "presente", "curso", "hoy", "current"))
        mes_f, anio_f = ("", "") if en_curso else _parsear_fecha_token_aldaba(partes[1])
        finalizado = bool(anio_f) and not en_curso
    else:
        mes_f, anio_f, finalizado = "", "", bool(anio_i and int(anio_i) < datetime.now().year)
    return mes_i, anio_i, mes_f, anio_f, finalizado


def _extraer_salarios_cv(
    perfil_cv: Optional[Dict[str, Any]],
    usuario_doc: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str, str]:
    """
    Lee cifras salariales reales solo si el usuario las guardó en su perfil o MongoDB.
    Nunca inventa montos; devuelve enteros sin puntuación y moneda (`RD$`, `US$`, `EUR`).
    """
    fuentes = [d for d in (perfil_cv, usuario_doc) if isinstance(d, dict)]
    s_actual = ""
    s_deseado = ""
    s_moneda = ""
    for d in fuentes:
        if not s_actual:
            for k in ("salario_actual", "sueldo_actual", "ultimo_salario", "s_actual"):
                raw = str(d.get(k) or "").strip()
                dig = re.sub(r"[^\d]", "", raw.split(".")[0].split(",")[0] if "." in raw else raw)
                if dig and int(dig) > 0:
                    s_actual = dig
                    break
        if not s_deseado:
            for k in ("salario_deseado", "sueldo_deseado", "expectativa_salarial", "salario_esperado", "s_deseado"):
                raw = str(d.get(k) or "").strip()
                dig = re.sub(r"[^\d]", "", raw.split(".")[0].split(",")[0] if "." in raw else raw)
                if dig and int(dig) > 0:
                    s_deseado = dig
                    break
        if not s_moneda:
            mon_raw = _norm(d.get("moneda_salario") or d.get("s_moneda") or "")
            if "us" in mon_raw or "dolar" in mon_raw:
                s_moneda = "US$"
            elif "eur" in mon_raw:
                s_moneda = "EUR"
            elif "rd" in mon_raw or "peso" in mon_raw or "dop" in mon_raw:
                s_moneda = "RD$"
    if (s_actual or s_deseado) and not s_moneda:
        s_moneda = "RD$"
    return s_actual, s_deseado, s_moneda


def _cv_sync_signature_aldaba(
    perfil_cv: Dict[str, Any],
    usuario_doc: Optional[Dict[str, Any]],
    datos_reg: Dict[str, Any],
) -> str:
    """Firma estable del CV para sincronizar Etapa 2 y carpetas solo cuando cambian datos."""
    s_act, s_des, s_mon = _extraer_salarios_cv(perfil_cv, usuario_doc)
    payload = {
        "v": 2,
        "cv_id": str(perfil_cv.get("cv_id") or perfil_cv.get("cv_mongo_id") or ""),
        "nivel": datos_reg.get("nivel") or "",
        "titulacion": datos_reg.get("titulacion") or "",
        "profesion": datos_reg.get("profesion") or "",
        "isco": datos_reg.get("isco") or "",
        "ejercicio": datos_reg.get("ejercicio") or "",
        "exp": [(e.get("empresa"), e.get("puesto"), e.get("periodo")) for e in (perfil_cv.get("experiencia") or []) if isinstance(e, dict)],
        "edu": [(e.get("institucion"), e.get("titulo"), e.get("periodo")) for e in (perfil_cv.get("educacion") or []) if isinstance(e, dict)],
        "skills": list(perfil_cv.get("habilidades") or [])[:25],
        "enlaces": perfil_cv.get("enlaces") or {},
        "sal": [s_act, s_des, s_mon],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _cv_sync_cache_path(state_path: str, uid: str) -> str:
    return os.path.join(os.path.dirname(state_path), f"aldaba_{pru._slug_seguro(uid)}_cv_sync.json")


def _necesita_sync_cv_aldaba(state_path: str, uid: str, sig: str) -> bool:
    ruta = _cv_sync_cache_path(state_path, uid)
    if not os.path.exists(ruta):
        return True
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            data = json.load(f)
        return str(data.get("sig") or "") != sig
    except Exception:
        return True


def _guardar_cv_sync_aldaba(state_path: str, uid: str, sig: str) -> None:
    ruta = _cv_sync_cache_path(state_path, uid)
    try:
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump({"sig": sig, "updated_utc": datetime.now(timezone.utc).isoformat()}, f)
    except Exception:
        pass


async def _sincronizar_carpetas_aldaba(
    page,
    modo: str,
    items: List[Dict[str, Any]],
    datos_reg: Dict[str, Any],
    reporte: Dict[str, Any],
    dialogs: List[str],
) -> int:
    """
    Registra entradas estructuradas en `agregar_vidalaboral.php` (`modo='laboral'`) o
    `agregar_vidaacademica.php` (`modo='academica'`) de forma idempotente sin duplicar filas.
    """
    if not items:
        return 0
    if modo == "laboral":
        url_carp = f"{ALDABA_WEB}/agregar_vidalaboral.php?lang=es"
        rol_name = "puesto"
        desc_name = "funciones"
    else:
        url_carp = f"{ALDABA_WEB}/agregar_vidaacademica.php?lang=es"
        rol_name = "titulo"
        desc_name = "descripcion"

    agregadas = 0
    await page.goto(url_carp, wait_until="domcontentloaded", timeout=30000)
    await page.wait_for_timeout(800)
    txt_existente = _norm(await page.evaluate("() => (document.body ? document.body.innerText : '')"))

    for it in items[:8]:
        if not isinstance(it, dict):
            continue
        org = str(it.get("empresa" if modo == "laboral" else "institucion") or "").strip()
        rol = str(it.get(rol_name) or "").strip()
        if not org or not rol:
            continue
        if _norm(org) in txt_existente and _norm(rol) in txt_existente:
            continue

        mes_i, anio_i, mes_f, anio_f, finalizado = _parsear_periodo_aldaba(it.get("periodo"))
        pais_val = str(it.get("pais") or datos_reg.get("pais") or "República Dominicana").strip()
        ciudad_val = str(it.get("ciudad") or datos_reg.get("ciudad") or "Distrito Nacional").strip()
        desc_val = str(it.get("descripcion") or "").strip()[:2000]

        try:
            # 1. Seleccionar país PRIMERO (`select[name='pais']` dispara `onchange="submit()"` y recarga el formulario)
            sel_pais = page.locator("form[name='data'] select[name='pais']").first
            if await sel_pais.count() > 0:
                cur_pais = ""
                try:
                    cur_pais = await sel_pais.input_value()
                except Exception:
                    pass
                if _norm(cur_pais) != _norm(pais_val):
                    try:
                        async with page.expect_navigation(wait_until="domcontentloaded", timeout=15000):
                            await _seleccionar_opcion_segura(page, "form[name='data'] select[name='pais']", (pais_val, "República Dominicana"))
                    except Exception:
                        pass
                    await page.wait_for_timeout(900)

            # 2. Completar fechas de inicio y término antes de texto
            for sel_name, sel_val in (
                ("mes_ini", mes_i),
                ("fecha_ini", anio_i),
                ("mes_fin", mes_f),
                ("fecha_fin", anio_f),
            ):
                if sel_val:
                    try:
                        loc = page.locator(f"form[name='data'] select[name='{sel_name}']").first
                        if await loc.count() > 0:
                            await loc.select_option(value=sel_val)
                    except Exception:
                        pass

            # 3. Completar centro/empresa, ciudad, puesto/título y funciones/descripción
            await _seleccionar_opcion_segura(page, "form[name='data'] select[name='ciudad']", (ciudad_val, "Distrito Nacional", "Santo Domingo"))
            await page.locator("form[name='data'] input[name='empresa']").first.fill(org[:120])
            await page.locator(f"form[name='data'] textarea[name='{rol_name}']").first.fill(rol[:200])
            if desc_val:
                desc_loc = page.locator(f"form[name='data'] textarea[name='{desc_name}']").first
                if await desc_loc.count() > 0:
                    await desc_loc.fill(desc_val)
            if modo == "academica" and finalizado:
                fin_chk = page.locator("form[name='data'] input[name='finalizado']").first
                if await fin_chk.count() > 0 and not await fin_chk.is_checked():
                    await fin_chk.check()

            btn_plus = page.locator(
                "form[name='data'] div[onclick*='Validar' i]:visible, "
                "form[name='data'] button[onclick*='Validar' i]:visible, "
                "form[name='data'] input[onclick*='Validar' i]:visible, "
                "div.btn[onclick*='Validar' i]:visible"
            ).first
            if await btn_plus.count() > 0:
                dialogs_antes = len(dialogs)
                try:
                    async with page.expect_navigation(wait_until="domcontentloaded", timeout=15000):
                        await btn_plus.click()
                except Exception:
                    pass
                await page.wait_for_timeout(1200)
                if len(dialogs) == dialogs_antes:
                    txt_existente = _norm(await page.evaluate("() => (document.body ? document.body.innerText : '')"))
                    if _norm(org) in txt_existente:
                        agregadas += 1
        except Exception:
            continue

    return agregadas


async def _completar_perfil_cv_aldaba(
    page,
    datos_reg: Dict[str, Any],
    reporte: Dict[str, Any],
    dialogs: List[str],
    perfil_cv: Optional[Dict[str, Any]] = None,
    usuario_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Completa la Etapa 2 y carpetas completas del CV en Aldaba:
    `mod=area`, `mod=formacion`, `Vida Laboral` (experiencias en empresas),
    `Vida Académica` (estudios), `mod=carta`, `mod=contrato`, `mod=redes`,
    `mod=sueldo` (solo si el usuario proveyó montos reales), `mod=aptitudes`,
    `mod=competencias` y confirmación de privacidad en `modificar_cv_defaults.php`.
    """
    res: Dict[str, Any] = {
        "ok": False,
        "etapas": [],
        "incompleto": False,
        "privacidad_pendiente": False,
    }
    perfil_ref = perfil_cv if isinstance(perfil_cv, dict) else {}

    async def _fill_visible(selector: str, valor: Any) -> None:
        txt = str(valor or "").strip()
        if not txt:
            return
        try:
            loc = page.locator(selector).first
            if await loc.count() > 0 and await loc.is_visible():
                await loc.fill(txt)
        except Exception:
            pass

    async def _enviar_form_cv() -> None:
        dialogs_antes = len(dialogs)
        btn = page.locator(
            "form[name='CV'] input[name='button']:visible, "
            "form[name='CV'] input[value*='Actualizar' i]:visible, "
            "form[name='CV'] input[type='submit']:visible, "
            "form[name='CV'] button[type='submit']:visible"
        ).first
        if await btn.count() > 0:
            try:
                async with page.expect_navigation(wait_until="domcontentloaded", timeout=15000):
                    await btn.click()
            except Exception:
                pass
            await page.wait_for_timeout(1800)
        if len(dialogs) > dialogs_antes:
            reporte.setdefault("errores_stage2_dialogs", []).extend(dialogs[dialogs_antes:])

    try:
        # 1. Datos Profesionales (`mod=area`)
        await page.goto(f"{ALDABA_WEB}/modificar_cv.php?mod=area&lang=es", wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(900)
        if await page.locator("form[name='CV']").count() > 0:
            nivel_val = str(datos_reg.get("nivel") or "3").strip() or "3"
            sel_nivel = page.locator("form[name='CV'] select[name='nivel']").first
            if await sel_nivel.count() > 0:
                try:
                    await sel_nivel.select_option(value=nivel_val)
                except Exception:
                    await _seleccionar_opcion_segura(page, "form[name='CV'] select[name='nivel']", ("Titulación Universitaria", "Estudios Universitarios", "Técnico"))

            await _fill_visible("form[name='CV'] input[name='titulacion']", str(datos_reg.get("titulacion") or "")[:120])

            isco_val = str(datos_reg.get("isco") or "").strip()
            if not isco_val or isco_val == "0":
                isco_val = "2"
            sel_isco = page.locator("form[name='CV'] select[name='isco']").first
            if await sel_isco.count() > 0:
                try:
                    await sel_isco.select_option(value=isco_val)
                except Exception:
                    await _seleccionar_opcion_segura(page, "form[name='CV'] select[name='isco']", ("2 ", "3 ", "4 "))

            prof_val = str(datos_reg.get("profesion") or "").strip()
            await _seleccionar_opcion_segura(
                page,
                "form[name='CV'] select[name='profesion']",
                (prof_val, "Informática, Sistemas, Internet", "Tecnologías de la Información", "Administración"),
            )

            sit_radio = page.locator("form[name='CV'] input[type='radio'][name='situacion'][value='0']").first
            if await sit_radio.count() > 0 and not await sit_radio.is_checked():
                await sit_radio.check()

            await _enviar_form_cv()
            res["etapas"].append("mod_area")

        # 2. Formación y Experiencia (`mod=formacion`)
        await page.goto(f"{ALDABA_WEB}/modificar_cv.php?mod=formacion&lang=es", wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(900)
        if await page.locator("form[name='CV']").count() > 0:
            formacion_txt = str(datos_reg.get("formacion") or datos_reg.get("titulacion") or "").strip()
            experiencia_txt = str(datos_reg.get("experiencia") or "").strip()
            await _fill_visible("form[name='CV'] textarea[name='formacion']", formacion_txt[:3500])
            await _fill_visible("form[name='CV'] textarea[name='experiencia']", experiencia_txt[:3500])

            ej_val = str(datos_reg.get("ejercicio") or "0").strip()
            if ej_val not in ("0", "1", "2", "5", "10"):
                ej_val = "1"
            sel_ej = page.locator("form[name='CV'] select[name='ejercicio']").first
            if await sel_ej.count() > 0:
                try:
                    await sel_ej.select_option(value=ej_val)
                except Exception:
                    pass

            await _fill_visible("form[name='CV'] textarea[name='informatica']", str(datos_reg.get("informatica") or "")[:2000])
            await _fill_visible("form[name='CV'] textarea[name='cursos']", str(datos_reg.get("cursos") or "")[:2000])
            await _fill_visible("form[name='CV'] textarea[name='idiomas']", str(datos_reg.get("idiomas") or "")[:1000])
            await _fill_visible("form[name='CV'] textarea[name='comentarios']", str(datos_reg.get("carta") or "")[:2000])

            ing_val = str(datos_reg.get("ingles") or "0").strip()
            if ing_val not in ("0", "1", "2", "3"):
                ing_val = "0"
            ing_rad = page.locator(f"form[name='CV'] input[type='radio'][name='ingles'][value='{ing_val}']").first
            if await ing_rad.count() > 0:
                await ing_rad.check()

            await _enviar_form_cv()
            res["etapas"].append("mod_formacion")

        # 3. Vida Laboral y Vida Académica estructuradas (`agregar_vidalaboral.php` / `agregar_vidaacademica.php`)
        exp_items = [e for e in (perfil_ref.get("experiencia") or []) if isinstance(e, dict)]
        if exp_items:
            ag_lab = await _sincronizar_carpetas_aldaba(page, "laboral", exp_items, datos_reg, reporte, dialogs)
            res["etapas"].append(f"vida_laboral:{ag_lab}")

        edu_items = [e for e in (perfil_ref.get("educacion") or []) if isinstance(e, dict)]
        if edu_items:
            ag_aca = await _sincronizar_carpetas_aldaba(page, "academica", edu_items, datos_reg, reporte, dialogs)
            res["etapas"].append(f"vida_academica:{ag_aca}")

        # 4. Carta de presentación predeterminada (`mod=carta`)
        carta_txt = str(datos_reg.get("carta") or perfil_ref.get("resumen") or "").strip()
        if carta_txt:
            await page.goto(f"{ALDABA_WEB}/modificar_cv.php?mod=carta&lang=es", wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(700)
            if await page.locator("form[name='CV'] textarea[name='carta']").count() > 0:
                await _fill_visible("form[name='CV'] textarea[name='carta']", carta_txt[:2500])
                await _enviar_form_cv()
                res["etapas"].append("mod_carta")

        # 5. Redes sociales desde enlaces del CV (`mod=redes`)
        enlaces = perfil_ref.get("enlaces") if isinstance(perfil_ref.get("enlaces"), dict) else {}
        li_url = str(enlaces.get("linkedin") or datos_reg.get("li") or "").strip()
        otra_url = str(enlaces.get("github") or enlaces.get("portafolio") or "").strip()
        if li_url or otra_url:
            await page.goto(f"{ALDABA_WEB}/modificar_cv.php?mod=redes&lang=es", wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(700)
            if await page.locator("form[name='CV']").count() > 0:
                if li_url:
                    await _fill_visible("form[name='CV'] input[name='li']", li_url[:240])
                if otra_url:
                    await _fill_visible("form[name='CV'] input[name='gg']", otra_url[:240])
                await _enviar_form_cv()
                res["etapas"].append("mod_redes")

        # 7. Expectativas salariales solo si existen montos reales guardados por el usuario (`mod=sueldo`)
        s_act, s_des, s_mon = _extraer_salarios_cv(perfil_ref, usuario_doc)
        if s_act or s_des:
            await page.goto(f"{ALDABA_WEB}/modificar_cv.php?mod=sueldo&lang=es", wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(700)
            if await page.locator("form[name='CV'] input[name='s_deseado']").count() > 0:
                if s_act:
                    await _fill_visible("form[name='CV'] input[name='s_actual']", s_act)
                if s_des:
                    await _fill_visible("form[name='CV'] input[name='s_deseado']", s_des)
                if s_mon:
                    try:
                        await page.locator("form[name='CV'] select[name='s_moneda']").first.select_option(value=s_mon)
                    except Exception:
                        pass
                await _enviar_form_cv()
                res["etapas"].append("mod_sueldo")

        # 8. Selección de aptitudes hard skills reales (`mod=aptitudes`)
        hab_cv = [_norm(h) for h in (perfil_ref.get("habilidades") or []) if str(h).strip()]
        if hab_cv or perfil_ref.get("resumen"):
            await page.goto(f"{ALDABA_WEB}/modificar_cv.php?mod=aptitudes&lang=es", wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(800)
            apt_lista = await page.evaluate(
                """() => Array.from(document.querySelectorAll('form[name="CV"] input[name="aptitudes[]"]')).map(el => ({
                    value: el.value,
                    checked: !!el.checked
                }))"""
            )
            if apt_lista:
                cv_full_norm = _norm(
                    " ".join(
                        [
                            str(perfil_ref.get("titulo_profesional") or ""),
                            str(perfil_ref.get("resumen") or ""),
                            " ".join(str(x) for x in (perfil_ref.get("habilidades") or [])),
                            str(datos_reg.get("informatica") or ""),
                            str(datos_reg.get("experiencia") or ""),
                        ]
                    )
                )
                marcadas_now = 0
                stopwords_apt = {"digital", "gestion", "desarrollo", "manejo", "sistemas", "analisis", "web", "soporte", "control"}
                for apt in apt_lista:
                    val = str(apt.get("value") or "").strip()
                    low_val = _norm(val)
                    if not low_val:
                        continue
                    coincide = bool(re.search(rf"(?<!\w){re.escape(low_val)}(?!\w)", cv_full_norm))
                    if not coincide:
                        toks_signif = [
                            tok for tok in re.split(r"[\s/,.-]+", low_val)
                            if len(tok) >= 5 and tok not in stopwords_apt
                        ]
                        if len(toks_signif) >= 2:
                            coincide = sum(
                                1 for tok in toks_signif if re.search(rf"(?<!\w){re.escape(tok)}(?!\w)", cv_full_norm)
                            ) >= 2
                        elif len(toks_signif) == 1 and len(toks_signif[0]) >= 6:
                            coincide = bool(re.search(rf"(?<!\w){re.escape(toks_signif[0])}(?!\w)", cv_full_norm))
                    if coincide and marcadas_now < 14:
                        try:
                            loc_apt = page.locator(f"form[name='CV'] input[name='aptitudes[]'][value=\"{val}\"]").first
                            if not apt.get("checked"):
                                await loc_apt.check()
                            marcadas_now += 1
                        except Exception:
                            pass
                    elif not coincide and apt.get("checked"):
                        try:
                            await page.locator(f"form[name='CV'] input[name='aptitudes[]'][value=\"{val}\"]").first.uncheck()
                        except Exception:
                            pass
                if marcadas_now > 0:
                    await _enviar_form_cv()
                    res["etapas"].append(f"mod_aptitudes:{marcadas_now}")

        # 9. Evaluación de competencias (`mod=competencias`, sin marcar 5 en todas)
        await page.goto(f"{ALDABA_WEB}/modificar_cv.php?mod=competencias&lang=es", wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(800)
        comps_dom = await page.evaluate(
            """() => Array.from(document.querySelectorAll('textarea[id^="ccmp"]')).slice(0, 6).map((t, idx) => {
                const m = t.id.match(/ccmp(\\d+)/);
                const i = m ? m[1] : String(idx);
                const tr = t.closest('table')?.closest('tr') || t.closest('tr');
                const lbl = (tr && tr.cells && tr.cells[0] ? tr.cells[0].innerText : '').replace(/\\s+/g, ' ').trim();
                const anyChecked = [1, 2, 3, 4, 5].some(n => !!document.getElementById(`cmp${i}_${n}`)?.checked);
                return { idx: i, ccmpId: t.id, val: (t.value || '').trim(), anyChecked, label: lbl };
            })"""
        )
        pendientes_comp = [c for c in (comps_dom or []) if not c.get("anyChecked") and not c.get("val")]
        if pendientes_comp and len(pendientes_comp) == len(comps_dom or []):
            try:
                import Pruebas_aplicar_vacantes as pav
                cv_txt_cmp = pav.formatear_cv_para_ia(perfil_ref)
                ia_cmp = pav.llamar_ollama_json(
                    "Evalúa brevemente estas competencias según el CV real (escala 2 a 4, sin exagerar).\n"
                    "Para cada competencia devuelve nivel entero (2, 3 o 4) y comentario de 6 a 12 palabras basado en el CV real.\n"
                    "Devuelve SOLO JSON: {\"items\": [{\"id\": \"ccmp0\", \"nivel\": 4, \"comentario\": \"...\"}, ...]}.",
                    json.dumps({"competencias": pendientes_comp, "cv": cv_txt_cmp}, ensure_ascii=False),
                    timeout=35.0,
                )
                mapa_cmp = {
                    str(it.get("id") or ""): it
                    for it in ((ia_cmp or {}).get("items") or [])
                    if isinstance(it, dict)
                }
            except Exception:
                mapa_cmp = {}

            comp_marcadas = 0
            for c_pos, comp in enumerate(pendientes_comp):
                cid = comp["ccmpId"]
                cidx = comp["idx"]
                info_ia = mapa_cmp.get(cid) or {}
                try:
                    lvl = int(info_ia.get("nivel") or 4)
                except Exception:
                    lvl = 4
                lvl = max(2, min(4 if c_pos == len(pendientes_comp) - 1 else 5, lvl))
                if all(int((mapa_cmp.get(x["ccmpId"]) or {}).get("nivel") or 4) == 5 for x in pendientes_comp):
                    lvl = 4
                com_txt = str(info_ia.get("comentario") or "").strip()
                if len(com_txt.split()) < 4:
                    com_txt = f"Experiencia demostrada aplicando {comp.get('label', 'esta competencia')} en proyectos y soporte diario."
                try:
                    rad = page.locator(f"#cmp{cidx}_{lvl}").first
                    txt_box = page.locator(f"#{cid}").first
                    if await rad.count() > 0 and await txt_box.count() > 0:
                        await rad.check()
                        await txt_box.fill(com_txt[:350])
                        comp_marcadas += 1
                except Exception:
                    pass
            if comp_marcadas > 0:
                await _enviar_form_cv()
                res["etapas"].append(f"mod_competencias:{comp_marcadas}")

        # 9b. Tipos de contrato deseados (`mod=contrato` ejecutado tras aptitudes/competencias porque `agregar_cv.php` reinicia contratos en otros módulos)
        await page.goto(f"{ALDABA_WEB}/modificar_cv.php?mod=contrato&lang=es", wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(700)
        if await page.locator("form[name='CV'] input[name='contrato[]']").count() > 0:
            contratos_obj = ["0", "2"]
            cv_blob = _norm(f"{perfil_ref.get('titulo_profesional', '')} {perfil_ref.get('resumen', '')}")
            if any(k in cv_blob for k in ("full-stack", "remoto", "desarrollador", "software", "sistemas", "python", "react")):
                contratos_obj.append("7")
            for c_val in contratos_obj:
                chk_c = page.locator(f"form[name='CV'] input[name='contrato[]'][value='{c_val}']").first
                if await chk_c.count() > 0 and not await chk_c.is_checked():
                    await chk_c.check()
            await _enviar_form_cv()
            res["etapas"].append("mod_contrato")

        # 10. Privacidad y preferencias (`modificar_cv_defaults.php`)
        await page.goto(f"{ALDABA_WEB}/modificar_cv_defaults.php?lang=es", wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(900)
        if await page.locator("form[name='OF']").count() > 0:
            for css_chk in (
                "form[name='OF'] input[name='DP_envios[]'][value='nom']",
                "form[name='OF'] input[name='DP_envios[]'][value='eml']",
                "form[name='OF'] input[name='DP_envios[]'][value='mov']",
                "form[name='OF'] input[name='DP_busquedas[]'][value='nom']",
            ):
                chk = page.locator(css_chk).first
                try:
                    if await chk.count() > 0 and not await chk.is_checked():
                        await chk.check()
                except Exception:
                    pass

            btn_of = page.locator(
                "form[name='OF'] input[name='button'][value*='Actualizar' i]:visible, "
                "form[name='OF'] input[onclick*='Validar' i]:visible, "
                "form[name='OF'] input[type='submit']:visible"
            ).first
            if await btn_of.count() > 0:
                try:
                    async with page.expect_navigation(wait_until="domcontentloaded", timeout=15000):
                        await btn_of.click()
                except Exception:
                    pass
                await page.wait_for_timeout(1600)
            res["etapas"].append("privacidad")

        # 11. Verificar Panel de Control tras actualizar Etapa 2
        await page.goto(f"{ALDABA_WEB}/login_menu.php?lang=es", wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(1000)
        await pru._capturar(page, "aldaba_cv_etapa2_panel.png", reporte)
        panel_txt = _norm(await page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 2600)"))
        res["incompleto"] = "no tiene suficiente contenido" in panel_txt or "cv con errores" in panel_txt
        res["privacidad_pendiente"] = "debe verificar su perfil de privacidad" in panel_txt
        res["ok"] = bool(res["etapas"]) and not res["incompleto"]
    except Exception as exc:
        res["error"] = str(exc)
    return res


async def _responder_formulario_envio_aldaba(
    page,
    perfil_cv: Dict[str, Any],
    puesto_objetivo: str,
    preguntas_contexto: Optional[List[str]] = None,
    usuario_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Detecta preguntas filtro (`pregunta[]`), pre-entrevista (`entrevista[]`),
    palabras clave obligatorias (`textarea#clave`), evaluación de competencias
    (`cmp*_1..5` + `#ccmp*`), checklist de habilidades (`#tag-container .tag` +
    `textarea[name='habilidades']`), expectativas salariales y carta de presentación
    dentro de `enviar_cv_login.php` o pantallas posteriores, respondiendo con Ollama
    local estrictamente según el CV real sin tocar `captcha`, `geo` ni `lang`.
    """
    resumen: Dict[str, Any] = {
        "campos_detectados": 0,
        "campos_respondidos": [],
        "habilidades_marcadas": [],
        "secciones_detectadas": [],
        "requiere_expectativa_salarial": False,
    }

    info_dom = await page.evaluate(
        """() => {
            const form = document.querySelector('form[action*="enviar_cv" i], form[name="CV"], form[name="envio"]')
                || document.querySelector('form:not([name="_query"]):not([name="data"])');
            if (!form) return { campos: [], tags: [] };
            const isVis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
            const out = [];
            const seenRadios = new Set();

            form.querySelectorAll('input, textarea, select').forEach((el, idx) => {
                const tag = el.tagName.toLowerCase();
                const type = (el.getAttribute('type') || (tag === 'select' ? 'select' : tag)).toLowerCase();
                const name = el.getAttribute('name') || '';
                const lowName = name.toLowerCase();
                const id = el.getAttribute('id') || '';
                const valRaw = (el.value || '').toLowerCase();
                if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type)) return;
                if (['captcha', 'geo', 'lang', 'bbdd', 'q'].includes(lowName) || id.toLowerCase() === 'captcha') return;
                if (lowName === 'dp_envios[]' || lowName === 'rgpd_default' || lowName === 'rgpdia') return;
                if (valRaw.includes('cv con errores')) return;
                if (!isVis(el)) return;

                let tr = el.closest('tr');
                let labelTxt = '';
                while (tr && !labelTxt) {
                    if (tr.cells && tr.cells.length >= 2) {
                        const otherCells = Array.from(tr.cells)
                            .filter(td => !td.contains(el))
                            .map(td => (td.innerText || '').replace(/\\s+/g, ' ').trim())
                            .filter(txt => txt && txt !== '\\u00a0' && !/^\\d{1,2}$/.test(txt));
                        if (otherCells.length > 0) {
                            labelTxt = otherCells.join(' ');
                            break;
                        }
                    }
                    tr = tr.parentElement ? tr.parentElement.closest('tr') : null;
                }
                if (!labelTxt) {
                    const cont = el.closest('div, li, p, td');
                    const prev = cont?.previousElementSibling;
                    const ownLbl = el.closest('label')?.innerText || cont?.querySelector('label, b, strong')?.innerText || '';
                    labelTxt = (
                        ownLbl
                        || (prev && !prev.querySelector('input, textarea, select') ? prev.innerText : '')
                        || el.getAttribute('placeholder')
                        || name
                        || `campo_${idx}`
                    );
                }
                labelTxt = String(labelTxt || '').replace(/\\s+/g, ' ').trim().slice(0, 320);

                if (type === 'radio') {
                    const key = name || `r_${idx}`;
                    if (seenRadios.has(key)) return;
                    seenRadios.add(key);
                    const radios = Array.from(form.querySelectorAll(`input[type="radio"][name="${CSS.escape(name)}"]`));
                    const opts = radios.map(r => ({
                        id: r.id || '',
                        value: r.value,
                        texto: (r.closest('label, td, li')?.innerText || r.value || '').trim().slice(0, 120),
                        checked: r.checked
                    }));
                    out.push({ key: key, kind: 'radio', tag, name, id, label: labelTxt, options: opts });
                    return;
                }

                const key = id || (name ? `${name}__${idx}` : `campo_${idx}`);
                out.push({
                    key,
                    kind: type,
                    tag,
                    name,
                    id,
                    label: labelTxt,
                    value: type === 'checkbox' ? Boolean(el.checked) : (el.value || ''),
                    valor_inicial: type === 'checkbox' ? '' : (el.value || ''),
                    options: tag === 'select'
                        ? Array.from(el.options).map(o => ({ value: o.value, texto: (o.textContent || '').trim() }))
                        : []
                });
            });

            const tags = Array.from(document.querySelectorAll('#tag-container .tag'))
                .filter(isVis)
                .map(b => (b.innerText || b.textContent || '').replace(/\\s+/g, ' ').trim())
                .filter(Boolean);

            return { campos: out, tags };
        }"""
    )
    campos = (info_dom or {}).get("campos") or []
    tags = (info_dom or {}).get("tags") or []
    resumen["campos_detectados"] = len(campos) + (1 if tags else 0)
    if not campos and not tags:
        return resumen

    secciones = set()
    for c in campos:
        nm = str(c.get("name") or "").lower()
        cid = str(c.get("id") or "").lower()
        if nm == "pregunta[]":
            secciones.add("preguntas")
        elif nm == "entrevista[]":
            secciones.add("pre_entrevista")
        elif nm.startswith("competencias["):
            secciones.add("competencias")
        elif cid == "clave" or nm == "clave":
            secciones.add("palabra_clave")
        elif nm == "habilidades":
            secciones.add("habilidades")
        elif nm == "carta":
            secciones.add("carta_presentacion")
    if tags:
        secciones.add("checklist_habilidades")
    resumen["secciones_detectadas"] = sorted(secciones)

    try:
        import Pruebas_aplicar_vacantes as pav
        cv_txt = pav.formatear_cv_para_ia(perfil_cv)
    except Exception:
        pav = None
        cv_txt = json.dumps(perfil_cv, ensure_ascii=False)[:2500]

    s_act, s_des, s_mon = _extraer_salarios_cv(perfil_cv, usuario_doc)
    salarios_ctx = {
        "salario_actual": f"{s_mon} {s_act}".strip() if s_act else "",
        "salario_deseado": f"{s_mon} {s_des}".strip() if s_des else "",
    }

    # Seleccionar hasta 3 habilidades destacadas en #tag-container si existen
    if tags:
        tags_elegidos: List[str] = []
        if pav is not None:
            try:
                ia_tags = pav.llamar_ollama_json(
                    "Selecciona HASTA 3 habilidades de la lista que coincidan mejor con el CV real del candidato.\n"
                    "Devuelve SOLO JSON: {\"tags\": [\"...\"]}. Usa exactamente el texto de cada opción.",
                    json.dumps({"puesto": puesto_objetivo, "opciones": tags, "cv": cv_txt}, ensure_ascii=False),
                    timeout=25.0,
                )
                for t in (ia_tags or {}).get("tags") or []:
                    if t in tags and t not in tags_elegidos:
                        tags_elegidos.append(t)
                        if len(tags_elegidos) >= 3:
                            break
            except Exception:
                pass
        if not tags_elegidos:
            low_cv = _norm(cv_txt)
            for t in tags:
                base_t = _norm(re.sub(r"\d+/\d+$", "", t)).strip()
                if any(w in low_cv for w in base_t.split() if len(w) > 3):
                    tags_elegidos.append(t)
                    if len(tags_elegidos) >= 3:
                        break
            if not tags_elegidos:
                tags_elegidos = tags[:3]
        for t in tags_elegidos[:3]:
            try:
                btn_tag = page.locator("#tag-container .tag").filter(has_text=t).first
                if await btn_tag.count() > 0:
                    await btn_tag.click()
                    resumen["habilidades_marcadas"].append(t)
            except Exception:
                pass

    # Preparar campos de texto / textarea en lote para responder rápido y sin inventar salarios
    text_campos: List[Dict[str, Any]] = []
    entrevista_count = 0
    clave_prefijos: Dict[str, str] = {}
    for c in campos:
        label = c.get("label") or ""
        low_lbl = _norm(label)
        nm = str(c.get("name") or "")
        cid = str(c.get("id") or "")
        val_actual = str(c.get("value") or "").strip()
        if c.get("kind") in ("radio", "checkbox", "select"):
            continue
        is_clave_prefill = (cid == "clave" or nm == "clave") and (
            not val_actual
            or "puedo indicar lo siguiente" in _norm(val_actual)
            or val_actual.endswith(":")
        )
        if val_actual and not is_clave_prefill:
            continue
        if is_clave_prefill and val_actual:
            clave_prefijos[c["key"]] = val_actual
        if nm == "entrevista[]":
            entrevista_count += 1
            if entrevista_count > 6:
                continue  # Aldaba exige al menos 5 respuestas en entrevista[]
        if nm.startswith("competencias["):
            c["label"] = f"Competencia '{label}' (escribe comentario de al menos 5 palabras basado en tu CV real)"
        elif is_clave_prefill:
            kw_raw = re.sub(r"^En relación a\s+|,?\s*puedo indicar lo siguiente:?.*$", "", val_actual, flags=re.IGNORECASE).strip()
            kw_limpia = re.sub(r"\s*,\s*", " ", kw_raw).strip()
            clave_prefijos[c["key"]] = kw_limpia or kw_raw
            c["label"] = f"{label} — Palabra clave obligatoria que DEBE aparecer literal: '{kw_limpia or kw_raw}'"
        text_campos.append(c)

    batch_respuestas: Dict[str, str] = {}
    if text_campos and pav is not None:
        lote_items = [
            {"key": c["key"], "campo": c.get("name") or c["key"], "pregunta": c.get("label") or ""}
            for c in text_campos
        ]
        try:
            ia_batch = pav.llamar_ollama_json(
                "Eres el asistente oficial de postulación en Aldaba.\n"
                "Responde cada pregunta específica de forma breve, directa y profesional (1-3 oraciones) usando ÚNICAMENTE los hechos del CV real.\n"
                "REGLAS ESTRICTAS:\n"
                "- Contesta directamente a lo que pregunta `pregunta` para el campo dado.\n"
                "- NUNCA inventes ni afirmes experiencia, años, cargos, títulos o estudios en áreas que NO existan en el CV (por ejemplo, si el CV es de TI/Sistemas y preguntan por experiencia en Gestión Humana, Contabilidad o Seguridad Física, indica honestamente que no cuentas con experiencia directa en esa área y destaca competencias reales transferibles del CV).\n"
                "- Tampoco inventes cifras salariales: si `pregunta` trata sobre salario, paquete salarial o expectativa salarial y `salarios_usuario.salario_deseado` tiene valor úsalo tal cual; si está vacío responde 'A convenir según escala salarial del puesto'.\n"
                "- Si el campo `pregunta` indica una palabra clave obligatoria (`id='clave'`), redacta una respuesta honesta que INCLUYA literalmente esa palabra clave sin afirmar experiencia falsa.\n"
                "- Si `campo` inicia con 'competencias[', escribe una justificación honesta de 5 a 12 palabras basada en el CV.\n"
                "- Si `campo` es 'carta', redacta una breve presentación honesta orientada exactamente al puesto `puesto` basado en el CV real (sin inventar otro nombre de puesto).\n"
                "- Si `campo` es 'habilidades', menciona brevemente tus competencias reales relacionadas con `habilidades_marcadas`.\n"
                "Devuelve SOLO JSON: {\"respuestas\": {\"<key>\": \"<texto>\", ...}}.",
                json.dumps(
                    {
                        "puesto": puesto_objetivo,
                        "campos": lote_items,
                        "salarios_usuario": salarios_ctx,
                        "habilidades_marcadas": resumen["habilidades_marcadas"],
                        "preguntas_aviso": preguntas_contexto or [],
                        "cv": cv_txt,
                    },
                    ensure_ascii=False,
                ),
                timeout=45.0,
            )
            if isinstance((ia_batch or {}).get("respuestas"), dict):
                batch_respuestas = {str(k): str(v or "").strip() for k, v in ia_batch["respuestas"].items()}
        except Exception:
            batch_respuestas = {}

    # Seleccionar radios (evaluando competencias sin asignar nivel 5 a todas para pasar Validar())
    comp_radios_picks: List[Tuple[Dict[str, Any], str]] = []
    for c in campos:
        if c.get("kind") != "radio":
            continue
        label = c.get("label") or ""
        opts = c.get("options") or []
        if not opts or any(o.get("checked") for o in opts):
            continue
        is_comp_radio = str(c.get("name") or "").startswith("competencias[")
        elegida = opts[min(3, len(opts) - 1)]["value"] if is_comp_radio else opts[0]["value"]
        if pav is not None:
            try:
                prompt_rad = (
                    "Evalúa tu nivel real en esta competencia de 1 a 4 (usa 2, 3 o 4 según el CV real, evita marcar 5 en todas). "
                    "Responde SOLO JSON: {\"value\": \"...\"}."
                    if is_comp_radio
                    else "Eres el asistente de postulación en Aldaba. Elige la opción más fiel al CV real. Responde SOLO JSON: {\"value\": \"...\"}."
                )
                ia = pav.llamar_ollama_json(
                    prompt_rad,
                    json.dumps({"puesto": puesto_objetivo, "pregunta": label, "opciones": opts, "cv": cv_txt}, ensure_ascii=False),
                    timeout=25.0,
                )
                cand = str((ia or {}).get("value") or "").strip()
                if any(str(o.get("value")) == cand for o in opts):
                    elegida = cand
            except Exception:
                pass
        if is_comp_radio:
            comp_radios_picks.append((c, elegida))
        else:
            try:
                loc = page.locator(f"input[type='radio'][name='{c['name']}'][value='{elegida}']").first
                if await loc.count() > 0:
                    await loc.check()
                    resumen["campos_respondidos"].append({"key": c["key"], "label": label, "valor": elegida})
            except Exception:
                pass

    if comp_radios_picks:
        if all(str(val).split(";")[1:2] == ["5"] for _, val in comp_radios_picks):
            last_c, _ = comp_radios_picks[-1]
            opts_last = last_c.get("options") or []
            opt4 = next((o["value"] for o in opts_last if ";4;" in str(o.get("value"))), None)
            if opt4:
                comp_radios_picks[-1] = (last_c, opt4)
        for comp_c, elegida in comp_radios_picks:
            try:
                loc = page.locator(f"input[type='radio'][name='{comp_c['name']}'][value='{elegida}']").first
                if await loc.count() > 0:
                    await loc.check()
                    resumen["campos_respondidos"].append({"key": comp_c["key"], "label": comp_c.get("label") or "", "valor": elegida})
            except Exception:
                pass

    for c in campos:
        label = c.get("label") or ""
        low_lbl = _norm(label)
        if c.get("kind") == "radio":
            continue

        if c.get("kind") == "checkbox":
            if any(k in low_lbl for k in ("acepto", "confirmo", "politica", "privacidad", "declar")):
                try:
                    sel = f"#{c['id']}" if c.get("id") else f"input[name='{c['name']}']"
                    loc = page.locator(sel).first
                    if await loc.count() > 0 and not await loc.is_checked():
                        await loc.check()
                        resumen["campos_respondidos"].append({"key": c["key"], "label": label, "valor": True})
                except Exception:
                    pass
            continue

        if c.get("kind") == "select" and c.get("options"):
            if str(c.get("value") or "").strip():
                continue
            valid_opts = [o for o in c["options"] if str(o.get("value") or "").strip() not in ("", "0")]
            if not valid_opts:
                continue
            eleg = valid_opts[0]["value"]
            if pav is not None:
                try:
                    ia = pav.llamar_ollama_json(
                        "Elige la opción más veraz según el CV real. Responde SOLO JSON: {\"value\": \"...\"}.",
                        json.dumps({"puesto": puesto_objetivo, "campo": label, "opciones": valid_opts, "cv": cv_txt}, ensure_ascii=False),
                        timeout=25.0,
                    )
                    cand = str((ia or {}).get("value") or "").strip()
                    if any(str(o.get("value")) == cand for o in valid_opts):
                        eleg = cand
                except Exception:
                    pass
            try:
                sel_css = f"select#{c['id']}" if c.get("id") else f"select[name='{c['name']}']"
                await page.locator(sel_css).first.select_option(value=eleg)
                resumen["campos_respondidos"].append({"key": c["key"], "label": label, "valor": eleg})
            except Exception:
                pass
        elif any(tc["key"] == c["key"] for tc in text_campos):
            nm = str(c.get("name") or "")
            cid = str(c.get("id") or "")
            if c.get("tag") == "input" and any(k in _norm(nm + " " + label) for k in ("salario", "sueldo", "aspiracion")) and not s_des and not s_act:
                resumen["requiere_expectativa_salarial"] = True
                continue
            resp_txt = (batch_respuestas.get(c["key"]) or "").strip()
            if c["key"] in clave_prefijos:
                kw_clean = clave_prefijos[c["key"]]
                if not resp_txt or resp_txt == c.get("valor_inicial"):
                    resp_txt = (
                        f"En relación a {kw_clean}: cuento con formación y experiencia práctica descrita en mi CV "
                        f"({str(perfil_cv.get('titulo_profesional') or 'perfil técnico')}), adaptable a los objetivos del puesto."
                    )
                elif kw_clean and _norm(kw_clean) not in _norm(resp_txt):
                    resp_txt = f"En relación a {kw_clean}: {resp_txt}"
            elif nm.startswith("competencias["):
                if len(resp_txt.split()) < 3:
                    resp_txt = "Experiencia práctica aplicando esta competencia en proyectos y soporte diario según mi CV."
            elif nm == "habilidades" and not resp_txt:
                if resumen["habilidades_marcadas"]:
                    lista_h = ", ".join(resumen["habilidades_marcadas"])
                    resp_txt = f"Cuento con experiencia comprobable aplicando {lista_h} en proyectos reales reflejados en mi CV."
                elif perfil_cv.get("resumen"):
                    resp_txt = str(perfil_cv.get("resumen"))[:280]
            elif nm == "carta" and not resp_txt and perfil_cv.get("resumen"):
                resp_txt = f"Presento mi candidatura para {puesto_objetivo}. {str(perfil_cv.get('resumen'))[:350]}"
            elif not resp_txt and nm in ("pregunta[]", "entrevista[]"):
                if any(k in low_lbl for k in ("salario", "sueldo", "paquete salarial", "remuneracion", "aspiracion")):
                    resp_txt = salarios_ctx["salario_deseado"] or "A convenir según escala salarial del puesto."
                elif perfil_cv.get("resumen"):
                    resp_txt = str(perfil_cv.get("resumen"))[:260]
                else:
                    resp_txt = "Disponible para conversar los detalles en entrevista conforme a la experiencia indicada en mi CV."

            if resp_txt:
                try:
                    if cid:
                        loc = page.locator(f"#{cid}").first
                    elif nm:
                        loc = page.locator(f"{c['tag']}[name='{nm}']").first
                    else:
                        loc = None
                    if loc is not None and await loc.count() > 0:
                        await loc.fill(resp_txt)
                        resumen["campos_respondidos"].append({"key": c["key"], "label": label, "valor": resp_txt})
                except Exception:
                    pass

    return resumen


async def aplicar_vacante_aldaba(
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
    cv_id: Optional[str] = None,
    usuario_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Flujo completo de postulación a una vacante de Aldaba RD (`www.aldaba.com`):
    1. Garantiza sesión autenticada (reutilizando perfil persistente, iniciando sesión o registrando).
    2. Abre la ficha `detalle_of.php?oferta=<ID>&lang=es` y verifica si sigue activa o ya aplicada.
    3. Navega al formulario de envío (`Enviar currículum` / `enviar_cv_login.php?oferta=<ID>&f=1&lang=es`),
       detectando restricciones de filtros (`no_cumple_requisitos`) y respondiendo preguntas con Ollama + CV.
    4. Respeta CAPTCHAs visuales (`captcha.php` / `input[name='captcha']`) deteniéndose sin evadirlos
       con `estado='captcha_registro_requerido'` para que el usuario complete el envío en Chrome.
    """
    uid = (usuario_id or "default_user").strip() or "default_user"
    if usuario_doc is None and uid != "default_user" and db_obtener_usuario_por_id is not None:
        try:
            usuario_doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True)
        except Exception:
            usuario_doc = None

    email_objetivo = (
        email
        or (usuario_doc or {}).get("correo_vacantes")
        or (usuario_doc or {}).get("email")
        or pru.DEFAULT_EMAIL
    ).strip().lower()

    id_target = str(id_oferta or "").strip() or extraer_id_aldaba_url(url_vacante)
    url_objetivo = normalizar_url_detalle_aldaba(url_vacante or id_target)
    if not id_target:
        id_target = extraer_id_aldaba_url(url_objetivo)

    state_path, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma="aldaba")
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    profile_dir = obtener_profile_dir_aldaba(uid, state_path=state_path)
    password_final = pru.obtener_o_crear_credencial_plataforma(
        uid,
        email_objetivo,
        password_explicita=password,
        plataforma="aldaba",
        usuario_doc=usuario_doc,
    )

    reporte: Dict[str, Any] = {
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "plataforma": "aldaba",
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
        "no_cumple_requisitos": False,
        "requisitos_faltantes": [],
        "modo": "pre_envio" if not enviar else "pendiente",
        "motivo_pausa": "",
        "motivo_imposible": "",
        "capturas": [],
        "errores": [],
    }

    if not url_objetivo or "aldaba.com" not in url_objetivo.lower():
        reporte["errores"].append("URL o ID de vacante de Aldaba inválido o faltante.")
        return reporte

    perfil = perfil_cv or pru.cargar_perfil_cv(
        email=email_objetivo,
        usuario_id=uid,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto_objetivo,
        cv_id=cv_id,
    )

    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get("aldaba") or {}
    correo_guardado = (plat_guardada.get("correo_usado") or "").strip().lower()
    mismo_correo = (not correo_guardado) or (correo_guardado == email_objetivo)
    state_limpio = _preparar_storage_state_aldaba(state_path) if mismo_correo else None
    if not mismo_correo and os.path.isdir(profile_dir):
        try:
            shutil.rmtree(profile_dir, ignore_errors=True)
        except Exception:
            pass

    en_uso, pid_uso = perfil_chrome_en_uso(uid, state_path=state_path)
    if en_uso:
        msg_uso = (
            f"La ventana manual de Chrome para Aldaba sigue abierta (PID {pid_uso}). "
            "Termina tu verificación o postulación allí, ciérrala y vuelve a intentar."
        )
        reporte["estado"] = "perfil_en_uso"
        reporte["errores"].append(msg_uso)
        return reporte

    dialogs: List[str] = []
    lock_handle = await _adquirir_lock_perfil_aldaba(profile_dir)
    try:
        async with async_playwright() as p:
            context = await _abrir_contexto_persistente_aldaba(
                p, profile_dir=profile_dir, headless=headless, seed_state=state_limpio
            )
            page = context.pages[0] if context.pages else await context.new_page()
            _instalar_manejador_dialogs(page, dialogs)

            try:
                res_auth = await asegurar_cuenta_y_sesion_aldaba(
                    email=email_objetivo,
                    password=password_final,
                    headless=headless,
                    storage_state_path=state_path,
                    usuario_id=uid,
                    usuario_doc=usuario_doc,
                    puesto_objetivo=puesto_objetivo,
                    cv_id=cv_id,
                    perfil_cv=perfil,
                    context_externo=context,
                    page_externa=page,
                    url_verificacion_sesion=url_objetivo,
                )
                reporte["auth"] = {
                    k: res_auth.get(k)
                    for k in (
                        "registrada",
                        "ya_existia",
                        "cuenta_creada",
                        "correo_validado",
                        "correo_usado",
                        "perfil_plataforma_completo",
                        "reutilizo_estado_guardado",
                        "sesion_activa",
                        "sesion_reutilizada",
                    )
                }
                for cap in res_auth.get("capturas") or []:
                    if cap not in reporte["capturas"]:
                        reporte["capturas"].append(cap)

                if not res_auth.get("sesion_activa"):
                    if res_auth.get("estado") in (
                        "captcha_registro_requerido",
                        "pendiente_validacion_correo",
                        "cuenta_existente_requiere_clave",
                        "perfil_en_uso",
                        "perfil_plataforma_pendiente",
                    ):
                        reporte["estado"] = res_auth["estado"]
                        if res_auth.get("faltantes"):
                            reporte["faltantes"] = res_auth["faltantes"]
                    if res_auth.get("errores"):
                        reporte["errores"].extend(res_auth["errores"])
                    elif res_auth.get("detalle"):
                        reporte["errores"].append(res_auth["detalle"])
                    return reporte

                if reporte.get("_password_actualizado"):
                    password_final = reporte["_password_actualizado"]

                datos_reg_cv = preparar_datos_registro_aldaba(
                    perfil=perfil,
                    email_objetivo=email_objetivo,
                    usuario_doc=usuario_doc,
                    puesto_objetivo="",
                )
                sig_cv = _cv_sync_signature_aldaba(perfil, usuario_doc, datos_reg_cv)
                necesita_sync = (
                    (not plat_guardada.get("perfil_plataforma_completo") and not res_auth.get("perfil_plataforma_completo"))
                    or _necesita_sync_cv_aldaba(state_path, uid, sig_cv)
                )
                if necesita_sync:
                    res_cv2 = await _completar_perfil_cv_aldaba(
                        page, datos_reg_cv, reporte, dialogs, perfil_cv=perfil, usuario_doc=usuario_doc
                    )
                    reporte["perfil_etapa2"] = res_cv2
                    if res_cv2.get("ok") and not res_cv2.get("incompleto"):
                        _guardar_cv_sync_aldaba(state_path, uid, sig_cv)
                        reporte["auth"]["perfil_plataforma_completo"] = True
                        try:
                            pru._guardar_estado_plataforma_mongodb(
                                uid,
                                "aldaba",
                                {**reporte.get("auth", {}), "registrada": True, "correo_validado": True, "validada_correo": True, "perfil_plataforma_completo": True},
                                email_objetivo,
                                ALDABA_WEB,
                                state_path,
                                clave_usada=password_final,
                                nombre_portal="Aldaba",
                            )
                        except Exception:
                            pass

                # Abrir ficha de la vacante en español
                resp_al_vac = None
                if (id_target or "") not in (page.url or "") or "detalle_of.php" not in (page.url or "").lower():
                    resp_al_vac = await page.goto(url_objetivo, wait_until="domcontentloaded", timeout=30000)
                    await page.wait_for_timeout(1200)
                await pru._capturar(page, "aldaba_vacante_detalle.png", reporte)

                if resp_al_vac is not None and getattr(resp_al_vac, "status", None) in (404, 410):
                    reporte["imposible"] = True
                    reporte["no_existe"] = True
                    reporte["motivo_imposible"] = f"La oferta ya no existe en Aldaba (HTTP {resp_al_vac.status})."
                    reporte["errores"].append(reporte["motivo_imposible"])
                    return reporte

                ficha = await page.evaluate(
                    """() => {
                        const body = (document.body ? document.body.innerText : '');
                        const title = (document.title || '');
                        const h1 = (document.querySelector('h1, h2')?.innerText || '').trim();
                        return { body: body.slice(0, 3000), title, h1 };
                    }"""
                )
                if not reporte["titulo"] and ficha.get("h1"):
                    reporte["titulo"] = ficha["h1"]
                low_ficha = _norm(f"{ficha.get('title')} {ficha.get('body')}")

                if any(
                    k in low_ficha
                    for k in (
                        "aldaba - error",
                        "oferta caducada",
                        "oferta expirada",
                        "ha finalizado",
                        "ya no esta disponible",
                        "no se encontro la oferta",
                        "oferta eliminada",
                        "oferta cerrada",
                        "vacante cerrada",
                        "proceso cerrado",
                        "plazo cerrado",
                        "solicitudes cerradas",
                        "se encuentra cerrada",
                    )
                ):
                    reporte["imposible"] = True
                    reporte["no_existe"] = True
                    reporte["motivo_imposible"] = "La oferta caducó o ya no está disponible en Aldaba."
                    reporte["errores"].append(reporte["motivo_imposible"])
                    return reporte

                if any(
                    k in low_ficha
                    for k in (
                        "ya has enviado tu curriculum",
                        "ya enviaste tu curriculum",
                        "ya ha enviado su curriculum",
                        "solicitud admitida anteriormente",
                    )
                ):
                    reporte["ya_postulada"] = True
                    reporte["enviado"] = True
                    reporte["modo"] = "ya_postulada"
                    await _guardar_estado_sesion_aldaba(context, state_path)
                    return reporte

                # Navegar al formulario de envío (`enviar_cv_login.php?oferta=<ID>&f=1&lang=es`)
                url_envio = f"{ALDABA_WEB}/enviar_cv_login.php?oferta={id_target}&f=1&lang=es" if id_target else ""
                btn_enviar_cv = page.locator(
                    "input[value*='Enviar curr' i]:visible, a[href*='enviar_cv_login.php']:visible"
                ).first
                if await btn_enviar_cv.count() > 0:
                    onclick_attr = (await btn_enviar_cv.get_attribute("onclick") or "").lower()
                    if "login_req.php" in onclick_attr:
                        ok_r, err_r, cod_r = await _intentar_login_aldaba(
                            page, email_objetivo, password_final, reporte, dialogs,
                            usuario_id=uid, state_path=state_path,
                        )
                        if not ok_r:
                            reporte["estado"] = cod_r if cod_r in ("captcha_registro_requerido", "pendiente_validacion_correo") else "error_autenticacion"
                            reporte["errores"].append(err_r)
                            return reporte
                        if reporte.get("_password_actualizado"):
                            password_final = reporte["_password_actualizado"]
                        if url_envio:
                            await page.goto(url_envio, wait_until="domcontentloaded", timeout=30000)
                    else:
                        await btn_enviar_cv.click()
                        await page.wait_for_timeout(1800)
                elif url_envio:
                    await page.goto(url_envio, wait_until="domcontentloaded", timeout=30000)
                else:
                    reporte["imposible"] = True
                    reporte["motivo_imposible"] = "No se encontró el botón ni el enlace para enviar currículum en Aldaba."
                    reporte["errores"].append(reporte["motivo_imposible"])
                    return reporte

                await page.wait_for_timeout(1200)
                if "login_req.php" in (page.url or "").lower() or "identificacion requerida" in _norm(
                    await page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 600)")
                ):
                    ok_r, err_r, cod_r = await _intentar_login_aldaba(
                        page, email_objetivo, password_final, reporte, dialogs,
                        usuario_id=uid, state_path=state_path,
                    )
                    if not ok_r:
                        reporte["estado"] = cod_r if cod_r in ("captcha_registro_requerido", "pendiente_validacion_correo") else "error_autenticacion"
                        reporte["errores"].append(err_r)
                        return reporte
                    if reporte.get("_password_actualizado"):
                        password_final = reporte["_password_actualizado"]
                    if url_envio:
                        await page.goto(url_envio, wait_until="domcontentloaded", timeout=30000)
                        await page.wait_for_timeout(1200)

                body_envio = await page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 2600)")
                low_envio = _norm(body_envio)
                tiene_cv_incompleto = (
                    await page.locator("input[value*='CV con errores' i]").count() > 0
                    or any(
                        k in low_envio
                        for k in (
                            "muy poca informacion",
                            "cv con errores",
                            "al menos la parte de formacion",
                            "debe modificarlo",
                        )
                    )
                )
                if tiene_cv_incompleto:
                    res_cv2 = await _completar_perfil_cv_aldaba(
                        page, datos_reg_cv, reporte, dialogs, perfil_cv=perfil, usuario_doc=usuario_doc
                    )
                    reporte["perfil_etapa2"] = res_cv2
                    if res_cv2.get("ok") and not res_cv2.get("incompleto"):
                        _guardar_cv_sync_aldaba(state_path, uid, sig_cv)
                        reporte["auth"]["perfil_plataforma_completo"] = True
                        try:
                            pru._guardar_estado_plataforma_mongodb(
                                uid,
                                "aldaba",
                                {**reporte.get("auth", {}), "registrada": True, "correo_validado": True, "validada_correo": True, "perfil_plataforma_completo": True},
                                email_objetivo,
                                ALDABA_WEB,
                                state_path,
                                clave_usada=password_final,
                                nombre_portal="Aldaba",
                            )
                        except Exception:
                            pass
                    if url_envio:
                        await page.goto(url_envio, wait_until="domcontentloaded", timeout=30000)
                        await page.wait_for_timeout(1200)
                        body_envio = await page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 2600)")
                        low_envio = _norm(body_envio)

                # Detectar si Aldaba bloqueó el envío (ausencia de botón Enviar o rechazo excluyente real)
                diag_envio = await page.evaluate(
                    """() => {
                        const form = document.querySelector('form[action*="enviar_cv" i]');
                        const hasSubmitBtn = !!(form && form.querySelector('#boton-enviar, button[type="submit"], input[type="submit"]'));
                        const bodyTxt = (document.body ? document.body.innerText : '');
                        const banner = bodyTxt.split(/Preguntas|Entrevista|Habilidades|Carta de presentaci|Protecci/i)[0] || '';
                        return { hasSubmitBtn, banner: banner.slice(0, 1200) };
                    }"""
                )
                low_banner = _norm((diag_envio or {}).get("banner") or "")
                has_submit_btn = bool((diag_envio or {}).get("hasSubmitBtn"))

                if not has_submit_btn or any(
                    k in low_banner
                    for k in (
                        "no puede enviar su cv",
                        "no puede enviar su curriculum",
                        "no es posible enviar su curriculum",
                        "solicitud rechazada",
                        "excluyente",
                    )
                ):
                    if not has_submit_btn or "no excluyente" not in low_banner:
                        banner_txt = (diag_envio or {}).get("banner") or body_envio
                        reqs_falt = [
                            ln.strip()
                            for ln in banner_txt.splitlines()
                            if ln.strip() and any(x in _norm(ln) for x in ("requiere", "requisito", "provincia", "area", "estudio", "experiencia", "foto", "no "))
                        ][:6]
                        reporte["no_cumple_requisitos"] = True
                        reporte["requisitos_faltantes"] = reqs_falt
                        reporte["estado"] = "no_cumple_requisitos"
                        reporte["motivo_imposible"] = (
                            "Aldaba indica que tu currículum actual no cumple un requisito o ubicación de este puesto."
                        )
                        reporte["errores"].append(reporte["motivo_imposible"])
                        await pru._capturar(page, "aldaba_no_cumple_requisitos.png", reporte)
                        return reporte

                if "solicitudes revisables" in low_banner or "este puesto requiere" in low_banner:
                    banner_txt = (diag_envio or {}).get("banner") or ""
                    avisos = [
                        ln.strip()
                        for ln in banner_txt.splitlines()
                        if ln.strip() and any(x in _norm(ln) for x in ("requiere", "indica que", "foto", "area", "solicitudes revisables"))
                    ][:4]
                    reporte["solicitud_revisable"] = True
                    reporte["advertencia_requisitos"] = " | ".join(avisos)

                # Rellenar preguntas adicionales, palabra clave, competencias, habilidades y carta
                preguntas_res = await _responder_formulario_envio_aldaba(
                    page,
                    perfil_cv=perfil,
                    puesto_objetivo=reporte["titulo"] or puesto_objetivo or "",
                    usuario_doc=usuario_doc,
                )
                reporte["preguntas_filtro"] = preguntas_res
                reporte["pasos_extra_aplicacion"] = preguntas_res.get("secciones_detectadas") or []
                await page.evaluate("() => window.scrollTo(0, 0)")
                await pru._capturar(page, "aldaba_pre_envio.png", reporte)

                if not enviar:
                    reporte["enviado"] = False
                    reporte["modo"] = "pre_envio"
                    reporte["motivo_pausa"] = (
                        "Prueba controlada en Aldaba lista antes del envío final (enviar=False)."
                    )
                    return reporte

                if preguntas_res.get("requiere_expectativa_salarial"):
                    reporte["estado"] = "perfil_plataforma_pendiente"
                    reporte["faltantes"] = ["expectativa_salarial"]
                    reporte["errores"].append(
                        "Esta vacante solicita una cifra numérica de expectativa salarial y no hay salario guardado en tu perfil."
                    )
                    return reporte

                # Envío multi-paso seguro: soporta confirmación directa, pasos intermedios y validación JS
                confirm_keywords = (
                    "curriculum enviado",
                    "currículum enviado",
                    "enviado correctamente",
                    "comprobante de envio",
                    "ha sido enviado",
                    "solicitud recibida",
                    "solicitud admitida",
                    "gracias",
                )
                for paso_idx in range(1, 4):
                    cap_envio = await _detectar_captcha_aldaba(page)
                    if cap_envio:
                        await pru._capturar(page, "aldaba_captcha_postular.png", reporte)
                        reporte["estado"] = "captcha_registro_requerido"
                        reporte["errores"].append(
                            f"{cap_envio} Tus respuestas fueron preparadas; ábrelo en Chrome, introduce las 3 letras y confirma."
                        )
                        return reporte

                    btn_conf = page.locator(
                        "form[action*='enviar_cv' i] #boton-enviar:visible, "
                        "form[action*='enviar_cv' i] input[type='submit']:visible, "
                        "form[action*='enviar_cv' i] button[type='submit']:visible, "
                        "input[value*='Continuar' i]:visible, button:has-text('Continuar'):visible, "
                        "input[value*='Siguiente' i]:visible, button:has-text('Siguiente'):visible, "
                        "input[value*='Confirmar' i]:visible, button:has-text('Confirmar'):visible, "
                        "input[value*='Enviar' i]:visible, button:has-text('Enviar'):visible"
                    ).first
                    if await btn_conf.count() == 0:
                        if paso_idx == 1:
                            reporte["errores"].append("No se encontró el botón de envío final en Aldaba.")
                            return reporte
                        break

                    dialogs_antes = len(dialogs)
                    await btn_conf.click()
                    await page.wait_for_timeout(3000)
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=15000)
                    except Exception:
                        pass
                    await pru._capturar(page, "aldaba_post_envio.png" if paso_idx == 1 else f"aldaba_paso_extra_{paso_idx}.png", reporte)

                    body_fin = _norm(await page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 2400)"))
                    if any(k in body_fin for k in confirm_keywords):
                        reporte["enviado"] = True
                        reporte["modo"] = "enviado"
                        reporte["url_confirmacion"] = page.url
                        await _guardar_estado_sesion_aldaba(context, state_path)
                        return reporte

                    if len(dialogs) > dialogs_antes:
                        reporte.setdefault("dialogs_validacion", []).extend(dialogs[dialogs_antes:])

                    # Si hay otro formulario activo o faltó responder algún campo tras alerta de Validar()
                    hay_form_extra = await page.locator("form[action*='enviar_cv' i], form[name='data'] textarea:visible, form[name='data'] input[type='radio']:visible").count() > 0
                    if hay_form_extra and paso_idx < 3:
                        res_extra = await _responder_formulario_envio_aldaba(
                            page,
                            perfil_cv=perfil,
                            puesto_objetivo=reporte["titulo"] or puesto_objetivo or "",
                            usuario_doc=usuario_doc,
                        )
                        if res_extra.get("campos_respondidos"):
                            reporte.setdefault("preguntas_pasos_extra", []).append(res_extra)
                        continue
                    break

                reporte["errores"].append("Aldaba no mostró confirmación explícita tras enviar el currículum.")
            except PlaywrightTimeoutError as exc:
                reporte["errores"].append(f"Timeout automatizando Aldaba: {exc}")
            except Exception as exc:
                reporte["errores"].append(f"Error automatizando Aldaba: {exc}")
            finally:
                if reporte.get("auth", {}).get("sesion_activa") or reporte.get("enviado"):
                    try:
                        await _guardar_estado_sesion_aldaba(context, state_path)
                    except Exception:
                        pass
                try:
                    await context.close()
                except Exception:
                    pass
    finally:
        _liberar_lock_perfil_aldaba(lock_handle)

    return reporte
