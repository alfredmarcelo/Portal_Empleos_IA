import os
import re
import sys
import json
import uuid
import time
import asyncio
import logging
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from playwright.async_api import async_playwright

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../.."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

try:
    import correos_pruebas as cp  # noqa: E402
except Exception:
    cp = None

try:
    from Prueba_registrar_usuario import lanzar_chromium_seguro  # noqa: E402
except Exception:
    lanzar_chromium_seguro = None

logger = logging.getLogger("CorreoVerificacionAPI")

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
DEFAULT_OLLAMA_MODEL = os.getenv("OLLAMA_EMAIL_MODEL", "maternion/ling-3.0-tiny:8b")

router = APIRouter(prefix="/api/correo_vacantes", tags=["Verificación Correo Vacantes"])

try:
    from oauth_correo import oauth_router  # noqa: E402
    router.include_router(oauth_router)
except Exception as _oauth_err:
    logger.warning("No se pudo montar oauth_router: %s", _oauth_err)

_JOBS_CORREO: Dict[str, Dict[str, Any]] = {}
_JOB_TTL_SECONDS = 1800

PROVEEDORES_WEBMAIL: Dict[str, Tuple[str, str]] = {
    "gmail.com": (
        "Gmail",
        "https://accounts.google.com/ServiceLogin?service=mail&continue=https://mail.google.com/mail/",
    ),
    "googlemail.com": (
        "Gmail",
        "https://accounts.google.com/ServiceLogin?service=mail&continue=https://mail.google.com/mail/",
    ),
    "outlook.com": ("Outlook", "https://login.live.com/"),
    "hotmail.com": ("Outlook", "https://login.live.com/"),
    "live.com": ("Outlook", "https://login.live.com/"),
    "msn.com": ("Outlook", "https://login.live.com/"),
    "outlook.es": ("Outlook", "https://login.live.com/"),
    "yahoo.com": ("Yahoo", "https://login.yahoo.com/"),
    "yahoo.es": ("Yahoo", "https://login.yahoo.com/"),
    "ymail.com": ("Yahoo", "https://login.yahoo.com/"),
    "proton.me": ("Proton Mail", "https://account.proton.me/login"),
    "protonmail.com": ("Proton Mail", "https://account.proton.me/login"),
    "icloud.com": ("iCloud Mail", "https://www.icloud.com/mail"),
    "me.com": ("iCloud Mail", "https://www.icloud.com/mail"),
}

PATRONES_BLOQUEO_VERIFICACION = (
    "verify you are human",
    "no soy un robot",
    "tráfico inusual",
    "unusual traffic",
    "captcha",
    "verify it's you",
    "verify it’s you",
    "verifica que eres tú",
    "verifica tu identidad",
    "confirm it's you",
    "confirma que eres tú",
    "2-step verification",
    "verificación en dos pasos",
    "two-factor",
    "autenticación en dos factores",
    "check your phone",
    "revisa tu teléfono",
    "google prompt",
    "this browser or app may not be secure",
    "es posible que este navegador o aplicación no sea seguro",
    "couldn't sign you in",
    "no hemos podido iniciar sesión",
    "approve sign in",
    "aprueba el inicio de sesión",
    "solo un paso más para comprobar que es usted",
    "comprobar que es usted",
    "código de verificación",
    "código de un solo uso",
    "one-time code",
    "code sent to",
    "autenticación multifactor",
    "multi-factor authentication",
)

PATRONES_CREDENCIALES_INVALIDAS = (
    "couldn't find your google account",
    "no pudimos encontrar tu cuenta de google",
    "no se encontró tu cuenta",
    "wrong password",
    "contraseña incorrecta",
    "try again or click forgot password",
    "vuelve a intentarlo o haz clic en ¿has olvidado",
    "that microsoft account doesn't exist",
    "esa cuenta de microsoft no existe",
    "your account or password is incorrect",
    "tu cuenta o contraseña es incorrecta",
    "incorrect password",
    "invalid password",
    "sorry, we don't recognize this email",
    "invalid username or password",
    "correo o contraseña incorrectos",
    "your account has been disabled",
    "tu cuenta ha sido inhabilitada",
    "introduce una contraseña válida",
    "enter a valid email",
    "no pudimos encontrar una cuenta de microsoft",
    "intente volver a escribir los detalles",
)


class VerificarCorreoRequest(BaseModel):
    correo: str
    password: str
    headless: bool = True


def _limpiar_jobs_expirados():
    ahora = time.time()
    expirados = [
        jid for jid, info in _JOBS_CORREO.items()
        if ahora - float(info.get("created_at") or ahora) > _JOB_TTL_SECONDS
    ]
    for jid in expirados:
        _JOBS_CORREO.pop(jid, None)


def _enmascarar_correo(correo: str) -> str:
    partes = (correo or "").strip().split("@")
    if len(partes) != 2:
        return "***"
    local, dom = partes
    pref = local[:2] if len(local) >= 2 else local[:1]
    return f"{pref}***@{dom}"


def _resolver_proveedor_webmail(correo: str) -> Tuple[str, List[str]]:
    dominio = (correo or "").strip().split("@")[-1].lower()
    if dominio in PROVEEDORES_WEBMAIL:
        nombre, url = PROVEEDORES_WEBMAIL[dominio]
        return nombre, [url]
    # Dominio corporativo o webmail genérico: probar URLs estándar + Google Workspace
    candidatas = [
        f"https://mail.{dominio}",
        f"https://webmail.{dominio}",
        "https://accounts.google.com/ServiceLogin?service=mail&continue=https://mail.google.com/mail/",
    ]
    return f"Webmail ({dominio})", candidatas


def _extraer_json_texto(texto: str) -> Dict[str, Any]:
    raw = (texto or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", raw)
    if m:
        try:
            parsed = json.loads(m.group(0))
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


async def _inspeccionar_pagina_correo(page) -> Dict[str, Any]:
    """Extrae metadatos DOM visibles sin exponer nunca valores de contraseñas."""
    return await page.evaluate(
        """() => {
            const tieneCaptchaEl = Boolean(
                document.querySelector(".g-recaptcha, .cf-turnstile, .h-captcha, [data-sitekey], #captchaimg, input[name='ca']")
            );
            const iframes = Array.from(document.querySelectorAll("iframe")).map(i => (i.src || "").toLowerCase());
            const tieneIframeCaptcha = iframes.some(src =>
                src.includes("recaptcha") || src.includes("turnstile") || src.includes("hcaptcha") || src.includes("challenge")
            );

            const alertas = Array.from(
                document.querySelectorAll("[role='alert'], .alert, .invalid-feedback, .text-danger, .error, [aria-live='assertive'], #passwordError, #usernameError, .error-msg, .Ekjuhf")
            )
                .map(el => (el.innerText || "").trim())
                .filter(Boolean)
                .slice(0, 8);

            const isVisible = (el) => {
                if (!el || el.disabled) return false;
                const style = window.getComputedStyle(el);
                if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") return false;
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
            };

            const campos = [];
            for (const el of document.querySelectorAll("input, textarea")) {
                const type = (el.type || el.tagName).toLowerCase();
                if (["hidden", "submit", "button", "checkbox", "radio"].includes(type)) continue;
                if (!isVisible(el)) continue;

                let selector = "";
                if (el.id) selector = `#${CSS.escape(el.id)}`;
                else if (el.name) selector = `${el.tagName.toLowerCase()}[name="${el.name}"]`;
                else if (type) selector = `input[type="${type}"]`;
                else continue;

                campos.push({
                    selector,
                    type,
                    id: el.id || "",
                    name: el.name || "",
                    autocomplete: el.autocomplete || "",
                    placeholder: (el.placeholder || "").slice(0, 80),
                    ariaLabel: (el.getAttribute("aria-label") || "").slice(0, 80),
                    hasValue: Boolean((el.value || "").trim()),
                });
            }

            const botones = [];
            for (const el of document.querySelectorAll("button, input[type='submit'], [role='button']")) {
                if (!isVisible(el)) continue;
                const text = (el.innerText || el.value || el.getAttribute("aria-label") || "").trim();
                if (!text && !el.id) continue;
                let selector = "";
                if (el.id) selector = `#${CSS.escape(el.id)}`;
                else if (el.name) selector = `${el.tagName.toLowerCase()}[name="${el.name}"]`;
                else if (el.type === "submit") selector = `${el.tagName.toLowerCase()}[type="submit"]`;
                else if (text) selector = `${el.tagName.toLowerCase()}:has-text("${text.replace(/"/g, " ")}")`;
                else selector = el.tagName.toLowerCase();
                botones.push({
                    selector,
                    id: el.id || "",
                    type: el.type || "",
                    text: text.slice(0, 80),
                });
            }

            const texto = (document.body && document.body.innerText ? document.body.innerText : "").slice(0, 2200);
            const hasInboxSignals = Boolean(
                document.querySelector("[gh='tl'], [data-testid='message-list'], [aria-label*='Recibidos' i], [aria-label*='Inbox' i], [aria-label*='Redactar' i], [aria-label*='Compose' i], [aria-label*='Nuevo correo' i], [aria-label*='New mail' i]")
            );

            return {
                url: window.location.href,
                title: document.title || "",
                tieneCaptchaEl,
                tieneIframeCaptcha,
                hasInboxSignals,
                alertas,
                campos: campos.slice(0, 12),
                botones: botones.slice(0, 16),
                texto,
            };
        }"""
    )


def _es_bandeja_entrada_confirmada(snap: Dict[str, Any], proveedor: str) -> bool:
    """Verifica estrictamente si el navegador ya autenticó dentro de la bandeja real del correo."""
    url = (snap.get("url") or "").lower()
    texto = (snap.get("texto") or "").lower()
    campos = snap.get("campos") or []

    # Si sigue pidiendo contraseña o email de acceso, nunca dar por exitoso
    tiene_input_auth = any(
        c.get("type") == "password"
        or (c.get("id") or "").lower() in ("identifierid", "i0116", "login-username")
        or (c.get("name") or "").lower() in ("identifier", "loginfmt", "passwd", "password")
        for c in campos
    )
    if tiene_input_auth:
        return False

    en_url_login = any(
        k in url
        for k in (
            "accounts.google.com/",
            "gds.google.com/",
            "login.live.com",
            "login.microsoftonline.com",
            "login.yahoo.com",
            "account.proton.me/login",
            "/signin",
            "/servicelogin",
            "/challenge/",
        )
    )
    if en_url_login:
        return False

    if "mail.google.com/mail" in url and "accounts.google.com" not in url:
        return True
    if "outlook.live.com/mail" in url or "outlook.office.com/mail" in url:
        return True
    if "mail.yahoo.com" in url and "/d/" in url:
        return True
    if "mail.proton.me" in url and "/inbox" in url:
        return True
    if "icloud.com/mail" in url and snap.get("hasInboxSignals"):
        return True

    if snap.get("hasInboxSignals"):
        return True

    indicadores_texto = ("bandeja de entrada", "recibidos", "elementos enviados", "redactar", "inbox", "sent items", "compose")
    coincidencias = sum(1 for k in indicadores_texto if k in texto)
    return coincidencias >= 2


def _detectar_estado_explicito(snap: Dict[str, Any], proveedor: str) -> Optional[Tuple[bool, str, str]]:
    """Retorna (ok, estado, motivo) cuando hay señal inequívoca de éxito, bloqueo o error."""
    if _es_bandeja_entrada_confirmada(snap, proveedor):
        return (
            True,
            "acceso_confirmado",
            f"La IA accedió correctamente a la bandeja de {proveedor}.",
        )

    texto_total = " ".join([
        snap.get("title") or "",
        " | ".join(snap.get("alertas") or []),
        snap.get("texto") or "",
    ]).lower()

    # Detección de error explícito de credenciales
    for patron in PATRONES_CREDENCIALES_INVALIDAS:
        if patron in texto_total:
            alerta = (snap.get("alertas") or [""])[0]
            return (
                False,
                "credenciales_invalidas",
                alerta or "El proveedor rechazó el correo o la contraseña ingresada.",
            )

    # Detección estricta de CAPTCHA / 2FA / verificación humana (sin intentar evadir)
    if snap.get("tieneCaptchaEl") or snap.get("tieneIframeCaptcha"):
        return (
            False,
            "bloqueado_verificacion",
            f"{proveedor} solicitó verificación CAPTCHA/anti-bot. Por seguridad no se automatiza la resolución.",
        )

    for patron in PATRONES_BLOQUEO_VERIFICACION:
        if patron in texto_total:
            return (
                False,
                "bloqueado_verificacion",
                f"{proveedor} solicitó verificación adicional, 2FA o bloqueó el navegador automatizado.",
            )

    return None


async def _seleccionar_modelo_ia_async(client: httpx.AsyncClient) -> str:
    """Detecta de forma asíncrona el modelo Ollama activo o disponible."""
    try:
        ps = await client.get(f"{OLLAMA_URL}/api/ps", timeout=2.0)
        if ps.status_code == 200:
            cargados = [
                m.get("name") for m in ps.json().get("models", [])
                if "embed" not in (m.get("name") or "").lower()
            ]
            if DEFAULT_OLLAMA_MODEL in cargados:
                return DEFAULT_OLLAMA_MODEL
            if cargados:
                return cargados[0]

        tags = await client.get(f"{OLLAMA_URL}/api/tags", timeout=2.0)
        if tags.status_code == 200:
            disp = [
                m.get("name") for m in tags.json().get("models", [])
                if "embed" not in (m.get("name") or "").lower()
            ]
            if DEFAULT_OLLAMA_MODEL in disp:
                return DEFAULT_OLLAMA_MODEL
            if disp:
                return disp[0]
    except Exception:
        pass
    return DEFAULT_OLLAMA_MODEL


async def _consultar_ia_navegacion(
    snap: Dict[str, Any],
    proveedor: str,
    paso: int,
    correo_ingresado: bool,
    password_ingresada: bool,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Pide a Ollama (sin enviar nunca ninguna contraseña) qué acción tomar sobre el DOM actual.
    Retorna (decision_dict, modelo_usado).
    """
    resumen_dom = {
        "paso": paso,
        "proveedor": proveedor,
        "url": (snap.get("url") or "").split("?")[0],
        "title": snap.get("title") or "",
        "alertas": snap.get("alertas") or [],
        "campos_visibles": snap.get("campos") or [],
        "botones_visibles": (snap.get("botones") or [])[:10],
        "extracto_texto": (snap.get("texto") or "")[:900],
        "correo_ya_ingresado": correo_ingresado,
        "password_ya_ingresada": password_ingresada,
    }

    prompt_sistema = (
        "Eres un agente de automatización web con Playwright.\n"
        "Tu tarea es analizar el estado del formulario de inicio de sesión de un webmail y elegir la siguiente acción segura en JSON.\n"
        "Reglas estrictas:\n"
        "- NUNCA intentes evadir ni resolver CAPTCHAs o verificaciones humanas.\n"
        "- Si la página muestra solo un aviso como '¿Mantener la sesión iniciada?', usa clic_boton en el botón de aceptar.\n"
        "- Responde SOLO con un objeto JSON válido con estas claves:\n"
        '  {"accion": "ingresar_correo" | "ingresar_password" | "clic_boton" | "esperar" | "error_credenciales" | "requiere_verificacion" | "fallo",\n'
        '   "selector_input": "<selector CSS exacto de campos_visibles o vacío>",\n'
        '   "selector_boton": "<selector CSS exacto de botones_visibles o vacío>",\n'
        '   "motivo": "<explicación breve en español>"}\n'
    )
    prompt_usuario = f"Estado DOM actual:\n{json.dumps(resumen_dom, ensure_ascii=False)}"

    try:
        async with httpx.AsyncClient(timeout=28.0) as client:
            modelo = await _seleccionar_modelo_ia_async(client)
            resp = await client.post(
                f"{OLLAMA_URL}/api/chat",
                json={
                    "model": modelo,
                    "messages": [
                        {"role": "system", "content": prompt_sistema},
                        {"role": "user", "content": prompt_usuario},
                    ],
                    "stream": False,
                    "think": False,
                    "format": "json",
                    "options": {"temperature": 0.0},
                },
            )
            resp.raise_for_status()
            data = resp.json()
            contenido = ((data.get("message") or {}).get("content") or "").strip()
            decision = _extraer_json_texto(contenido)
            if decision:
                return decision, modelo
    except Exception as exc:
        logger.debug("Ollama no disponible o sin respuesta JSON válida (%s); usando heurística.", exc)

    return None, None


def _seleccionar_paso_heuristico(
    snap: Dict[str, Any],
    correo_ingresado: bool,
    password_ingresada: bool,
) -> Dict[str, Any]:
    """Respaldo determinístico si Ollama no está disponible o devuelve selector vacío."""
    campos = snap.get("campos") or []
    botones = snap.get("botones") or []

    campo_password = next((c for c in campos if c.get("type") == "password"), None)
    campo_email = next(
        (
            c for c in campos
            if c.get("type") in ("email", "text")
            and any(
                k in f"{c.get('id')} {c.get('name')} {c.get('autocomplete')} {c.get('placeholder')}".lower()
                for k in ("email", "identifier", "loginfmt", "user", "correo", "account")
            )
        ),
        None,
    )
    if not campo_email and not campo_password:
        campo_email = next((c for c in campos if c.get("type") in ("email", "text")), None)

    boton_enviar = next(
        (
            b for b in botones
            if (b.get("id") or "") in ("identifierNext", "passwordNext", "idSIButton9", "login-signin")
            or (b.get("type") or "") == "submit"
            or any(
                k in (b.get("text") or "").lower()
                for k in ("siguiente", "next", "iniciar", "sign in", "entrar", "continuar", "acceder")
            )
        ),
        botones[0] if botones else None,
    )
    selector_btn = (boton_enviar or {}).get("selector") or ""

    if campo_password and not password_ingresada:
        return {
            "accion": "ingresar_password",
            "selector_input": campo_password["selector"],
            "selector_boton": selector_btn,
            "motivo": "Formulario solicitando contraseña del correo.",
        }

    if campo_email and not correo_ingresado:
        return {
            "accion": "ingresar_correo",
            "selector_input": campo_email["selector"],
            "selector_boton": selector_btn,
            "motivo": "Formulario solicitando dirección de correo.",
        }

    if selector_btn:
        return {
            "accion": "clic_boton",
            "selector_input": "",
            "selector_boton": selector_btn,
            "motivo": "Avanzando al siguiente paso del inicio de sesión.",
        }

    return {
        "accion": "esperar",
        "selector_input": "",
        "selector_boton": "",
        "motivo": "Esperando respuesta de redirección del proveedor.",
    }


async def _llenar_campo_visible(page, selector: str, valor: str) -> bool:
    """Llena únicamente un campo visible coincidente con `selector`."""
    try:
        loc = page.locator(selector).locator("visible=true").first
        if await loc.count() > 0:
            await loc.fill(valor, timeout=5000)
            return True
    except Exception:
        pass
    try:
        loc = page.locator(selector).first
        if await loc.count() > 0 and await loc.is_visible():
            await loc.fill(valor, timeout=5000)
            return True
    except Exception:
        pass
    return False


async def _pulsar_boton_seguro(page, selector_boton: str, campo_selector: str = "") -> bool:
    """Intenta enviar el formulario con el botón indicado o presionando Enter en el campo."""
    selectores_extra = []
    if selector_boton and (selector_boton or "").strip() not in ("button", "div", "span"):
        selectores_extra.append(selector_boton)
    elif selector_boton:
        # Selector de tag desnudo: ambiguo. Probar submit/texto antes del tag genérico.
        selectores_extra.extend([
            "button[type='submit']",
            "button:has-text('siguiente')",
            "button:has-text('next')",
            "button:has-text('continuar')",
            "button:has-text('iniciar sesión')",
            "button:has-text('acceder')",
            "button",
        ])
    selectores_extra.extend([
        "#passwordNext button",
        "#passwordNext",
        "#identifierNext button",
        "#identifierNext",
        "#idSIButton9",
        "button[type='submit']",
        "input[type='submit']",
    ])

    for sel in selectores_extra:
        try:
            loc = page.locator(sel).locator("visible=true").first
            if await loc.count() > 0:
                await loc.click(timeout=5000)
                return True
        except Exception:
            continue

    if campo_selector:
        try:
            await page.locator(campo_selector).locator("visible=true").first.press("Enter")
            return True
        except Exception:
            pass
    return False


async def _verificar_acceso_correo_playwright(
    correo: str,
    password: str,
    headless: bool = True,
    on_stage=None,
) -> Dict[str, Any]:
    """
    Intenta autenticar en el webmail usando Playwright + análisis IA (Ollama).
    Nunca registra contraseñas ni intenta evadir CAPTCHAs / 2FA.
    """
    proveedor, urls_inicio = _resolver_proveedor_webmail(correo)
    modelo_usado: Optional[str] = None
    pasos_log: List[str] = []

    def _emit_stage(texto: str):
        if on_stage:
            on_stage(texto)

    _emit_stage(f"Iniciando Playwright para conectar con {proveedor}...")

    async with async_playwright() as p:
        launch_args = ["--no-sandbox", "--disable-dev-shm-usage"]
        if lanzar_chromium_seguro is not None:
            browser = await lanzar_chromium_seguro(p, headless=headless, args=launch_args)
        else:
            try:
                browser = await p.chromium.launch(headless=headless, args=launch_args)
            except Exception:
                browser = await p.chromium.launch(headless=headless, channel="chrome", args=launch_args)
        context = await browser.new_context(
            locale="es-DO",
            viewport={"width": 1280, "height": 800},
        )
        page = await context.new_page()

        try:
            pagina_cargada = False
            url_inicial_usada = urls_inicio[0]
            for url_cand in urls_inicio:
                try:
                    _emit_stage(f"Abriendo portal de acceso de {proveedor}...")
                    await page.goto(url_cand, wait_until="domcontentloaded", timeout=20000)
                    await page.wait_for_timeout(1500)
                    pagina_cargada = True
                    url_inicial_usada = url_cand
                    break
                except Exception as nav_err:
                    pasos_log.append(f"No respondió {url_cand}: {type(nav_err).__name__}")

            if not pagina_cargada:
                return {
                    "ok": False,
                    "estado": "error_conexion",
                    "proveedor": proveedor,
                    "motivo": f"No se pudo abrir la página de acceso para {proveedor}.",
                    "modelo_ia": modelo_usado,
                    "url_final": url_inicial_usada,
                    "pasos": pasos_log,
                }

            correo_ingresado = False
            password_ingresada = False

            for paso in range(1, 7):
                snap = await _inspeccionar_pagina_correo(page)
                pasos_log.append(f"Paso {paso}: {(snap.get('url') or '').split('?')[0]}")

                estado_fijo = _detectar_estado_explicito(snap, proveedor)
                if estado_fijo is not None:
                    ok_flag, estado_cod, motivo = estado_fijo
                    return {
                        "ok": ok_flag,
                        "estado": estado_cod,
                        "proveedor": proveedor,
                        "motivo": motivo,
                        "modelo_ia": modelo_usado,
                        "url_final": (snap.get("url") or "").split("?")[0],
                        "pasos": pasos_log,
                    }

                # Si el proveedor ofrece alternar a "usar contraseña" (p. ej. Outlook pide
                # primero verificar el correo con código), tomar esa vía determinísticamente.
                boton_alt = next(
                    (
                        b for b in (snap.get("botones") or [])
                        if any(
                            k in (b.get("text") or "").lower()
                            for k in ("usar la contraseña", "usar contraseña", "use a password", "use your password")
                        )
                    ),
                    None,
                )
                if boton_alt:
                    _emit_stage(f"{proveedor} ofrece continuar con contraseña; seleccionando esa vía...")
                    alt_txt = (boton_alt.get("text") or "").strip()
                    alt_click_ok = False
                    try:
                        # Prefiere ARIA role button (los enlaces tipo <span role=button> no
                        # responden bien a :has-text cuando hay spans anidados).
                        rb = page.get_by_role("button", name=re.compile(re.escape(alt_txt), re.I)).first
                        if await rb.count() > 0:
                            await rb.click(timeout=5000)
                            alt_click_ok = True
                    except Exception:
                        pass
                    if not alt_click_ok:
                        try:
                            alt_loc = page.locator(boton_alt.get("selector") or "").locator("visible=true").last
                            if await alt_loc.count() > 0:
                                await alt_loc.click(timeout=5000)
                                alt_click_ok = True
                        except Exception:
                            pass
                    if alt_click_ok:
                        pasos_log.append(f"Paso {paso}: clic en '{alt_txt}'")
                        await page.wait_for_timeout(2800)
                        continue

                _emit_stage(f"La IA está analizando el acceso en {proveedor} (paso {paso})...")
                decision_ia, modelo_step = await _consultar_ia_navegacion(
                    snap,
                    proveedor=proveedor,
                    paso=paso,
                    correo_ingresado=correo_ingresado,
                    password_ingresada=password_ingresada,
                )
                if modelo_step:
                    modelo_usado = modelo_step

                decision = decision_ia or _seleccionar_paso_heuristico(
                    snap,
                    correo_ingresado=correo_ingresado,
                    password_ingresada=password_ingresada,
                )
                accion = (decision.get("accion") or "").strip().lower()

                if accion == "error_credenciales":
                    return {
                        "ok": False,
                        "estado": "credenciales_invalidas",
                        "proveedor": proveedor,
                        "motivo": decision.get("motivo") or "Credenciales inválidas o cuenta inexistente.",
                        "modelo_ia": modelo_usado,
                        "url_final": (snap.get("url") or "").split("?")[0],
                        "pasos": pasos_log,
                    }

                if accion == "requiere_verificacion":
                    return {
                        "ok": False,
                        "estado": "bloqueado_verificacion",
                        "proveedor": proveedor,
                        "motivo": decision.get("motivo") or f"{proveedor} requiere verificación adicional.",
                        "modelo_ia": modelo_usado,
                        "url_final": (snap.get("url") or "").split("?")[0],
                        "pasos": pasos_log,
                    }

                # Completar heurísticamente si la IA devolvió una acción vaga sin selector válido
                heur = _seleccionar_paso_heuristico(
                    snap,
                    correo_ingresado=correo_ingresado,
                    password_ingresada=password_ingresada,
                )
                campos_set = {c["selector"] for c in (snap.get("campos") or [])}

                if accion == "ingresar_correo":
                    sel_in = decision.get("selector_input") or ""
                    if sel_in not in campos_set:
                        sel_in = heur.get("selector_input") or ""
                    sel_btn = decision.get("selector_boton") or heur.get("selector_boton") or ""
                    if sel_in and not correo_ingresado:
                        _emit_stage(f"Ingresando correo para vacantes en {proveedor}...")
                        if await _llenar_campo_visible(page, sel_in, correo):
                            correo_ingresado = True
                            await _pulsar_boton_seguro(page, sel_btn, sel_in)
                            pasos_log.append(f"Paso {paso}: correo ingresado en {sel_in}, clic {sel_btn or 'enter'}")
                            await page.wait_for_timeout(2600)
                            continue

                if accion == "ingresar_password":
                    sel_in = decision.get("selector_input") or ""
                    if sel_in not in campos_set:
                        sel_in = heur.get("selector_input") or ""
                    sel_btn = decision.get("selector_boton") or heur.get("selector_boton") or ""
                    if sel_in and not password_ingresada:
                        _emit_stage(f"Validando contraseña en {proveedor}...")
                        if await _llenar_campo_visible(page, sel_in, password):
                            password_ingresada = True
                            await _pulsar_boton_seguro(page, sel_btn, sel_in)
                            pasos_log.append(f"Paso {paso}: contraseña ingresada en {sel_in}, clic {sel_btn or 'enter'}")
                            await page.wait_for_timeout(3200)
                            continue

                if accion == "clic_boton":
                    sel_btn = decision.get("selector_boton") or heur.get("selector_boton") or ""
                    if sel_btn:
                        await _pulsar_boton_seguro(page, sel_btn)
                        pasos_log.append(f"Paso {paso}: clic en {sel_btn}")
                        await page.wait_for_timeout(2400)
                        continue

                # Si la IA sugirió "esperar" o quedó un campo pendiente según heurística, aplicarla
                if heur["accion"] in ("ingresar_correo", "ingresar_password", "clic_boton"):
                    if heur["accion"] == "ingresar_correo" and heur["selector_input"]:
                        _emit_stage(f"Ingresando correo para vacantes en {proveedor}...")
                        if await _llenar_campo_visible(page, heur["selector_input"], correo):
                            correo_ingresado = True
                            await _pulsar_boton_seguro(page, heur["selector_boton"], heur["selector_input"])
                            pasos_log.append(f"Paso {paso}: [heur] correo ingresado en {heur['selector_input']}")
                            await page.wait_for_timeout(2600)
                            continue
                    if heur["accion"] == "ingresar_password" and heur["selector_input"]:
                        _emit_stage(f"Validando contraseña en {proveedor}...")
                        if await _llenar_campo_visible(page, heur["selector_input"], password):
                            password_ingresada = True
                            await _pulsar_boton_seguro(page, heur["selector_boton"], heur["selector_input"])
                            pasos_log.append(f"Paso {paso}: [heur] contraseña ingresada en {heur['selector_input']}")
                            await page.wait_for_timeout(3200)
                            continue
                    if heur["accion"] == "clic_boton" and heur["selector_boton"]:
                        await _pulsar_boton_seguro(page, heur["selector_boton"])
                        pasos_log.append(f"Paso {paso}: [heur] clic en {heur['selector_boton']}")
                        await page.wait_for_timeout(2400)
                        continue

                pasos_log.append(f"Paso {paso}: sin acción (IA='{accion or 'n/d'}', heur='{heur['accion']}')")
                await page.wait_for_timeout(1800)

            snap_final = await _inspeccionar_pagina_correo(page)
            estado_final = _detectar_estado_explicito(snap_final, proveedor)
            if estado_final is not None:
                ok_flag, estado_cod, motivo = estado_final
                return {
                    "ok": ok_flag,
                    "estado": estado_cod,
                    "proveedor": proveedor,
                    "motivo": motivo,
                    "modelo_ia": modelo_usado,
                    "url_final": (snap_final.get("url") or "").split("?")[0],
                    "pasos": pasos_log,
                }

            return {
                "ok": False,
                "estado": "no_confirmado",
                "proveedor": proveedor,
                "motivo": f"No se logró confirmar el ingreso a la bandeja de {proveedor} (credenciales no aceptadas o paso adicional requerido).",
                "modelo_ia": modelo_usado,
                "url_final": (snap_final.get("url") or "").split("?")[0],
                "pasos": pasos_log,
            }
        finally:
            await context.close()
            await browser.close()


async def _ejecutar_job_verificacion(job_id: str, correo: str, password: str, headless: bool):
    job = _JOBS_CORREO[job_id]
    job["status"] = "running"

    def _update_stage(msg: str):
        job["etapa"] = msg

    try:
        res = await asyncio.wait_for(
            _verificar_acceso_correo_playwright(
                correo=correo,
                password=password,
                headless=headless,
                on_stage=_update_stage,
            ),
            timeout=150.0,
        )
        job["status"] = "done"
        job["ok"] = bool(res.get("ok"))
        job["estado"] = res.get("estado") or ("acceso_confirmado" if job["ok"] else "error")
        job["proveedor"] = res.get("proveedor") or ""
        job["motivo"] = res.get("motivo") or ""
        job["modelo_ia"] = res.get("modelo_ia")
        job["url_final"] = res.get("url_final") or ""
        job["pasos"] = res.get("pasos") or []
        job["etapa"] = job["motivo"]
    except asyncio.TimeoutError:
        job["status"] = "done"
        job["ok"] = False
        job["estado"] = "timeout"
        job["motivo"] = "Tiempo de espera agotado intentando acceder al correo con Playwright."
        job["etapa"] = job["motivo"]
    except Exception as exc:
        logger.warning("Fallo verificando correo %s: %s", _enmascarar_correo(correo), exc)
        job["status"] = "done"
        job["ok"] = False
        job["estado"] = "error"
        job["motivo"] = f"Error técnico al intentar acceder al correo: {type(exc).__name__}"
        job["etapa"] = job["motivo"]


@router.post("/verificar/start")
async def iniciar_verificacion_correo(req: VerificarCorreoRequest):
    """Inicia la verificación Playwright + IA de acceso al correo en segundo plano."""
    correo = (req.correo or "").strip()
    password = req.password or ""

    if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", correo):
        raise HTTPException(status_code=400, detail="Ingresa un correo electrónico válido.")
    if not password.strip():
        raise HTTPException(status_code=400, detail="Ingresa la contraseña del correo.")

    _limpiar_jobs_expirados()

    job_id = str(uuid.uuid4())
    _JOBS_CORREO[job_id] = {
        "job_id": job_id,
        "status": "queued",
        "ok": None,
        "estado": "en_cola",
        "proveedor": _resolver_proveedor_webmail(correo)[0],
        "etapa": "Iniciando agente IA y Playwright...",
        "motivo": "",
        "modelo_ia": None,
        "url_final": "",
        "pasos": [],
        "created_at": time.time(),
    }

    asyncio.create_task(_ejecutar_job_verificacion(job_id, correo, password, req.headless))
    return _JOBS_CORREO[job_id]


@router.get("/verificar/status/{job_id}")
def estado_verificacion_correo(job_id: str):
    """Retorna el estado actual del intento de acceso al correo con Playwright."""
    job = _JOBS_CORREO.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Trabajo de verificación no encontrado.")
    return {
        **job,
        "elapsed_sec": round(time.time() - job["created_at"], 1),
    }
