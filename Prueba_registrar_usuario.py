#!/usr/bin/env python3
"""
Prueba de registro e inicio de sesión de candidato en TrabajosDiarios.com con Playwright.

Flujo:
1. Carga datos reales del currículum almacenado en MongoDB (si está disponible).
2. Intenta registrar al usuario en `https://do.trabajosdiarios.com/candidatos/registro`.
3. Si el usuario ya existe, inicia sesión en `https://do.trabajosdiarios.com/candidatos`.
4. Si el portal solicita validar el correo electrónico, consulta automáticamente el Gmail
   conectado por OAuth 2.0 (usando `correos_pruebas.py`), extrae el enlace de activación
   de `trabajosdiarios.com` y lo abre en el navegador aislado de Playwright.
5. Guarda la sesión autenticada (`storage_state`) para que `Pruebas_aplicar_vacantes.py`
   pueda postularse de inmediato, y toma capturas de pantalla en `screenshots_pruebas/`.
"""

import os
import re
import sys
import html
import json
import time
import base64
import asyncio
import argparse
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

DEFAULT_EMAIL = os.getenv("TD_EMAIL", "quind12345@gmail.com")
DEFAULT_PASSWORD = os.getenv("TD_PASSWORD", "Quind12345@")
TRABAJOSDIARIOS_BASE = "https://do.trabajosdiarios.com"

OAUTH_CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".config", "autoempleo_gmail_oauth")
STORAGE_STATE_PATH = os.path.join(OAUTH_CONFIG_DIR, "trabajosdiarios_state.json")
SCREENSHOTS_DIR = os.path.join(BASE_DIR, "screenshots_pruebas")


def cargar_perfil_cv(email: str = DEFAULT_EMAIL) -> Dict[str, Any]:
    """Carga el currículum principal desde MongoDB para alimentar formularios reales."""
    perfil: Dict[str, Any] = {
        "nombre_completo": "Alfred Marcelo Varela Ruiz",
        "nombres": "Alfred Marcelo",
        "apellidos": "Varela Ruiz",
        "email": email,
        "telefono": "+1 849 282 2458",
        "ubicacion": "Santo Domingo, República Dominicana",
        "titulo_profesional": "Desarrollador Full-Stack y Administrador de Sistemas y Redes",
        "resumen": (
            "Desarrollador Full-Stack y Administrador de Sistemas y Redes con más de 5 años de experiencia "
            "en aplicaciones web, automatización de procesos y soporte de TI."
        ),
        "habilidades": ["Python", "JavaScript", "FastAPI", "React", "PostgreSQL", "Linux"],
        "experiencia": [],
        "educacion": [],
        "certificaciones": [],
        "idiomas": [],
        "proyectos": [],
        "enlaces": {},
    }

    qdrant_dir = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
    if os.path.isdir(qdrant_dir) and qdrant_dir not in sys.path:
        sys.path.insert(0, qdrant_dir)

    try:
        from curriculums_db import db_list_curriculums
        cvs = db_list_curriculums()
        if cvs:
            cv_principal = next((c for c in cvs if c.get("principal") is True), None)
            if cv_principal is None:
                print("⚠ Ningún CV en MongoDB tiene `principal=True` (estrellita); usando el primero disponible.")
                cv_principal = cvs[0]
            else:
                print(
                    f"⭐ CV principal (estrellita) de MongoDB: "
                    f"{cv_principal.get('nombre')} | id={cv_principal.get('id')} | formato={cv_principal.get('formato', 'harvard')}"
                )

            datos = cv_principal.get("datos") or {}
            perfil["cv_id"] = cv_principal.get("id")
            perfil["cv_mongo_id"] = cv_principal.get("_id")
            perfil["cv_nombre"] = cv_principal.get("nombre")
            perfil["principal"] = bool(cv_principal.get("principal", False))
            perfil["formato"] = cv_principal.get("formato") or "harvard"

            nombre_comp = (datos.get("nombreCompleto") or "").strip()
            if nombre_comp:
                perfil["nombre_completo"] = nombre_comp
                partes = nombre_comp.split()
                if len(partes) >= 4:
                    perfil["nombres"] = " ".join(partes[:2])
                    perfil["apellidos"] = " ".join(partes[2:])
                elif len(partes) >= 2:
                    perfil["nombres"] = partes[0]
                    perfil["apellidos"] = " ".join(partes[1:])
                else:
                    perfil["nombres"] = nombre_comp
                    perfil["apellidos"] = "Candidato"

            perfil["telefono"] = datos.get("telefono") or perfil["telefono"]
            perfil["ubicacion"] = datos.get("ubicacion") or perfil["ubicacion"]
            perfil["titulo_profesional"] = (
                datos.get("profesionTitulo")
                or cv_principal.get("profesion")
                or perfil["titulo_profesional"]
            )
            perfil["resumen"] = datos.get("resumen") or perfil["resumen"]
            perfil["habilidades"] = datos.get("habilidades") or perfil["habilidades"]
            perfil["experiencia"] = datos.get("experiencia") or []
            perfil["educacion"] = datos.get("educacion") or []
            perfil["certificaciones"] = datos.get("certificaciones") or []
            perfil["idiomas"] = datos.get("idiomas") or []
            perfil["proyectos"] = datos.get("proyectos") or []
            perfil["enlaces"] = datos.get("enlaces") or {}
    except Exception as e:
        print(f"ℹ Aviso leyendo CV desde MongoDB ({e}); usando perfil base.")

    return perfil


async def detectar_bloqueo_antibot(page) -> Optional[str]:
    """Detecta CAPTCHA o verificación humana sin intentar evadirla."""
    info = await page.evaluate(
        """() => {
            const captchaEl = document.querySelector(".g-recaptcha, .cf-turnstile, .h-captcha, [data-sitekey]");
            const iframes = Array.from(document.querySelectorAll("iframe")).map(i => (i.src || "").toLowerCase());
            const tieneIframeCaptcha = iframes.some(src =>
                src.includes("recaptcha") || src.includes("turnstile") || src.includes("hcaptcha")
            );
            const texto = (document.body && document.body.innerText) ? document.body.innerText.toLowerCase() : "";
            const textoGate = texto.includes("verify you are human") || texto.includes("no soy un robot") || texto.includes("tráfico inusual");
            return { captchaEl: !!captchaEl, tieneIframeCaptcha, textoGate };
        }"""
    )
    if info["captchaEl"] or info["tieneIframeCaptcha"] or info["textoGate"]:
        return "Se detectó verificación anti-bot/CAPTCHA en la página; se detiene el flujo por seguridad."
    return None


async def inspeccionar_dom_pagina(page) -> Dict[str, Any]:
    """Extrae texto, alertas, campos visibles y botones de la página actual."""
    return await page.evaluate(
        """() => {
            const alertas = Array.from(
                document.querySelectorAll(".alert, .invalid-feedback, .text-danger, .error, [role='alert']")
            ).map(a => (a.innerText || "").trim()).filter(Boolean);

            const campos = [];
            for (const el of document.querySelectorAll("form input, form select, form textarea")) {
                const type = (el.type || el.tagName).toLowerCase();
                if (type === "hidden" || el.disabled) continue;
                const r = el.getBoundingClientRect();
                if (r.width === 0 && r.height === 0) continue;
                if (el.id === "key" || el.name === "key") continue;
                let selector = "";
                if (el.id) selector = `#${CSS.escape(el.id)}`;
                else if (el.name) selector = `${el.tagName.toLowerCase()}[name="${el.name}"]`;
                else continue;

                let label = "";
                if (el.id) {
                    const lbl = document.querySelector(`label[for="${el.id}"]`);
                    if (lbl) label = lbl.innerText.trim();
                }
                if (!label) {
                    const wrap = el.closest(".form-group, .mb-3, .col-12, .col-md-6, div");
                    const l = wrap ? wrap.querySelector("label") : null;
                    if (l) label = l.innerText.trim();
                }
                campos.push({
                    selector,
                    tag: el.tagName.toLowerCase(),
                    type,
                    name: el.name || "",
                    label: (label || el.placeholder || el.name || el.id || "").slice(0, 120),
                    placeholder: el.placeholder || "",
                    value: type === "password" ? "" : (el.value || ""),
                    required: !!el.required,
                });
            }

            return {
                url: window.location.href,
                title: document.title,
                alertas,
                campos,
                texto: (document.body?.innerText || "").slice(0, 1800),
            };
        }"""
    )


def _extraer_enlace_validacion_td(
    cuerpo: str,
    claves_requeridas: Optional[tuple] = None,
) -> Optional[str]:
    """Extrae el enlace de verificación o creación/recuperación de contraseña de TrabajosDiarios."""
    texto = html.unescape(cuerpo or "")
    hrefs = re.findall(r"""href=["'](https?://[^"']+)["']""", texto, flags=re.IGNORECASE)
    sueltas = re.findall(r"https?://[^\s\"'<>()]+", texto)
    urls = hrefs + sueltas

    prioritarias: List[str] = []
    ignorar = (
        ".png", ".jpg", ".jpeg", ".gif", ".css", ".js", ".svg",
        "unsubscribe", "desuscribir", "privacidad", "terminos", "empleos-diarios", "alerta",
    )
    claves_alta = claves_requeridas or (
        "recuperar", "restablecer", "reset", "contrasena", "password",
        "confirm", "verif", "valid", "activ", "token",
    )

    for u in urls:
        u_clean = u.rstrip(".,;:!?")
        low = u_clean.lower()
        if "trabajosdiarios.com" not in low or any(ext in low for ext in ignorar):
            continue
        if low.rstrip("/") in (f"{TRABAJOSDIARIOS_BASE}", f"{TRABAJOSDIARIOS_BASE}/candidatos"):
            continue
        if any(k in low for k in claves_alta):
            prioritarias.append(u_clean)

    return prioritarias[0] if prioritarias else None


def _extraer_html_gmail_raw(gmail, message_id: str) -> str:
    """Obtiene el contenido HTML/texto crudo de Gmail para conservar los atributos href."""
    raw = gmail._request("GET", f"/messages/{message_id}", params={"format": "full"})
    partes: List[str] = []

    def _walk(node: Dict[str, Any]):
        mime = (node.get("mimeType") or "").lower()
        data = (node.get("body") or {}).get("data")
        if data and mime in ("text/html", "text/plain"):
            pad = "=" * (-len(data) % 4)
            try:
                partes.append(base64.urlsafe_b64decode(data + pad).decode("utf-8", errors="ignore"))
            except Exception:
                pass
        for sub in node.get("parts") or []:
            _walk(sub)

    _walk(raw.get("payload") or {})
    return "\n".join(partes)


def buscar_enlace_validacion_gmail_oauth(
    email_esperado: str,
    intentos: int = 8,
    espera_seg: int = 5,
    ids_previos: Optional[set] = None,
    claves_requeridas: Optional[tuple] = None,
) -> Optional[str]:
    """
    Consulta Gmail vía OAuth 2.0 (`correos_pruebas.py`, incluyendo Spam vía `in:anywhere`)
    buscando el enlace de validación o restablecimiento enviado por `trabajosdiarios.com`.
    """
    try:
        import correos_pruebas as cp
    except Exception as e:
        print(f"⚠ No se pudo importar correos_pruebas.py ({e}).")
        return None

    try:
        oauth = cp.GmailOAuthClient()
        if not oauth.tiene_token_guardado():
            print("⚠ No hay token OAuth guardado; ejecuta `correos_pruebas.py --accion auth`.")
            return None

        politica = cp.PoliticaAccesoCorreos(
            remitentes_lectura_permitidos=["trabajosdiarios.com"],
            destinatarios_envio_permitidos=[],
        )
        gmail = cp.GmailAPIClient(oauth, politica=politica)
        perfil = gmail.obtener_perfil()
        correo_oauth = (perfil.get("emailAddress") or "").strip().lower()
        if correo_oauth and correo_oauth != email_esperado.strip().lower():
            print(f"ℹ Aviso: Gmail OAuth conectado es {correo_oauth}, distinto a {email_esperado}.")
            return None

        vistos = set(ids_previos or set())
        for intento in range(1, intentos + 1):
            print(f"📧 Consultando Gmail OAuth ({intento}/{intentos}) para enlace de TrabajosDiarios...")
            mensajes = gmail.listar_correos(query="in:anywhere trabajosdiarios", limite=8)
            for m in mensajes:
                mid = m.get("id")
                if not mid or mid in vistos:
                    continue
                try:
                    completo = gmail.leer_correo(mid)
                except Exception as err_pol:
                    # Respetar política de acceso si un mensaje no corresponde al remitente autorizado
                    vistos.add(mid)
                    print(f"ℹ Mensaje {mid} omitido por política de seguridad: {err_pol}")
                    continue

                enlace = _extraer_enlace_validacion_gmail_msg(completo, claves_requeridas=claves_requeridas)
                if not enlace:
                    html_raw = _extraer_html_gmail_raw(gmail, mid)
                    enlace = _extraer_enlace_validacion_td(html_raw, claves_requeridas=claves_requeridas)
                if enlace:
                    return enlace
                vistos.add(mid)
            if intento < intentos:
                time.sleep(espera_seg)
    except Exception as e:
        print(f"⚠ Error consultando Gmail OAuth para validar correo: {e}")
    return None


def _extraer_enlace_validacion_gmail_msg(
    msg: Dict[str, Any],
    claves_requeridas: Optional[tuple] = None,
) -> Optional[str]:
    cuerpo = msg.get("cuerpo") or ""
    return _extraer_enlace_validacion_td(cuerpo, claves_requeridas=claves_requeridas)


def obtener_ids_previos_td_oauth(email_esperado: str) -> set:
    """Captura IDs actuales de correos de TrabajosDiarios (incluyendo Spam) para distinguir el recién enviado."""
    try:
        import correos_pruebas as cp
        oauth = cp.GmailOAuthClient()
        if not oauth.tiene_token_guardado():
            return set()
        gmail = cp.GmailAPIClient(
            oauth,
            politica=cp.PoliticaAccesoCorreos(remitentes_lectura_permitidos=["trabajosdiarios.com"]),
        )
        perfil = gmail.obtener_perfil()
        if (perfil.get("emailAddress") or "").strip().lower() != email_esperado.strip().lower():
            return set()
        return {m["id"] for m in gmail.listar_correos(query="in:anywhere trabajosdiarios", limite=8) if m.get("id")}
    except Exception:
        return set()


async def _capturar(page, nombre_archivo: str, reporte: Dict[str, Any]) -> str:
    os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
    ruta = os.path.join(SCREENSHOTS_DIR, nombre_archivo)
    await page.screenshot(path=ruta, full_page=False)
    reporte["capturas"].append(ruta)
    return ruta


async def _guardar_storage_state(context, storage_state_path: str):
    os.makedirs(os.path.dirname(os.path.abspath(storage_state_path)), exist_ok=True)
    await context.storage_state(path=storage_state_path)
    try:
        os.chmod(storage_state_path, 0o600)
    except Exception:
        pass


async def registrar_o_autenticar_usuario(
    email: str = DEFAULT_EMAIL,
    password: str = DEFAULT_PASSWORD,
    headless: bool = False,
    storage_state_path: str = STORAGE_STATE_PATH,
) -> Dict[str, Any]:
    """
    Registra al usuario en TrabajosDiarios.com. Si ya estaba registrado, inicia sesión
    y verifica el estado de validación de correo (autovalidando vía Gmail OAuth si aplica).
    """
    from playwright.async_api import async_playwright

    perfil = cargar_perfil_cv(email)
    ids_previos_mail = obtener_ids_previos_td_oauth(email)

    reporte: Dict[str, Any] = {
        "email": email,
        "candidato": perfil["nombre_completo"],
        "estado": "iniciando",
        "ya_registrado": False,
        "correo_validado": False,
        "url_final": None,
        "storage_state": storage_state_path,
        "capturas": [],
        "pasos": [],
    }

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context = await browser.new_context(locale="es-DO", viewport={"width": 1280, "height": 900})
        page = await context.new_page()

        try:
            url_reg = f"{TRABAJOSDIARIOS_BASE}/candidatos/registro"
            print(f"🌐 Abriendo registro en {url_reg}...")
            await page.goto(url_reg, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(1200)

            bloqueo = await detectar_bloqueo_antibot(page)
            if bloqueo:
                reporte["estado"] = "bloqueado_antibot"
                reporte["detalle"] = bloqueo
                await _capturar(page, "01_reg_bloqueo.png", reporte)
                return reporte

            await page.locator("#nombres").fill(perfil["nombres"])
            await page.locator("#apellidos").fill(perfil["apellidos"])
            await page.locator("#email").fill(email)
            await page.locator("#password").fill(password)

            await _capturar(page, "01_reg_formulario_lleno.png", reporte)

            await page.locator("form button[type='submit']:visible").first.click()
            await page.wait_for_timeout(2500)

            snap_post = await inspeccionar_dom_pagina(page)
            alertas_txt = " | ".join(snap_post.get("alertas", []))
            texto_post_low = f"{alertas_txt} {snap_post.get('texto', '')}".lower()

            ya_registrado = any(
                k in texto_post_low
                for k in ("ya existe un cuenta", "ya existe una cuenta", "ya está registrado", "ya se encuentra", "already been taken")
            )
            reporte["ya_registrado"] = ya_registrado
            reporte["pasos"].append(f"Post-registro -> {page.url}")
            print(f"📍 Post-registro -> {page.url} | Ya registrado: {ya_registrado}")

            if ya_registrado or ("/candidatos/registro" in page.url and "/confirmar" not in page.url):
                await _capturar(page, "02_reg_usuario_ya_existe.png", reporte)
                print("ℹ Cuenta ya registrada; iniciando sesión en /candidatos...")
                await page.goto(f"{TRABAJOSDIARIOS_BASE}/candidatos", wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(1200)

                bloqueo = await detectar_bloqueo_antibot(page)
                if bloqueo:
                    reporte["estado"] = "bloqueado_antibot"
                    reporte["detalle"] = bloqueo
                    return reporte

                if await page.locator("#email:visible").count() > 0:
                    await page.locator("#email:visible").fill(email)
                    await page.locator("#password:visible").fill(password)
                    if await page.locator("#recordar").count() > 0:
                        await page.locator("#recordar").check()
                    await _capturar(page, "02b_login_candidato.png", reporte)
                    await page.locator("form button[type='submit']:visible").first.click()
                    await page.wait_for_timeout(2500)
            else:
                await _capturar(page, "02_reg_enviado.png", reporte)

            snap_auth = await inspeccionar_dom_pagina(page)
            alertas_auth = " | ".join(snap_auth.get("alertas", []))
            texto_auth_low = f"{alertas_auth} {snap_auth.get('texto', '')}".lower()

            # Caso Google OAuth sin contraseña local: ejecutar "Crear una Contraseña" via /candidatos/recuperar-contrasena
            necesita_crear_contrasena = any(
                k in texto_auth_low
                for k in (
                    "crear una contraseña",
                    "crear una contrasena",
                    "ingresar desde la autenticación con google",
                    "autenticación con google o crear",
                )
            )
            if necesita_crear_contrasena:
                print("🔑 Cuenta creada originalmente con Google; ejecutando flujo 'Crear una Contraseña' vía Gmail OAuth...")
                await _capturar(page, "03_reg_necesita_crear_contrasena.png", reporte)
                reporte["pasos"].append("Cuenta requiere Crear una Contraseña (Google OAuth)")

                ids_ahora = obtener_ids_previos_td_oauth(email)
                await page.goto(f"{TRABAJOSDIARIOS_BASE}/candidatos/recuperar-contrasena", wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(1200)

                bloqueo = await detectar_bloqueo_antibot(page)
                if bloqueo:
                    reporte["estado"] = "bloqueado_antibot"
                    reporte["detalle"] = bloqueo
                    return reporte

                if await page.locator("#email:visible").count() > 0:
                    await page.locator("#email:visible").fill(email)
                    await page.locator("form button[type='submit']:visible").first.click()
                    await page.wait_for_timeout(2500)
                    await _capturar(page, "03b_reg_recuperacion_enviada.png", reporte)
                    reporte["pasos"].append(f"Solicitud de creación/recuperación enviada -> {page.url}")

                    enlace_pw = buscar_enlace_validacion_gmail_oauth(
                        email_esperado=email,
                        intentos=8,
                        espera_seg=5,
                        ids_previos=ids_ahora,
                        claves_requeridas=("restablecer-contrasena", "recuperar", "reset"),
                    )
                    if not enlace_pw:
                        # Respaldo por si TrabajosDiarios limitó el reenvío inmediato tras el correo previo
                        enlace_pw = buscar_enlace_validacion_gmail_oauth(
                            email_esperado=email,
                            intentos=1,
                            espera_seg=1,
                            ids_previos=set(),
                            claves_requeridas=("restablecer-contrasena", "recuperar", "reset"),
                        )
                    if enlace_pw:
                        print(f"🔗 Abriendo enlace de creación de contraseña OAuth: {enlace_pw}")
                        await page.goto(enlace_pw, wait_until="domcontentloaded", timeout=25000)
                        await page.wait_for_timeout(1500)

                        bloqueo = await detectar_bloqueo_antibot(page)
                        if bloqueo:
                            reporte["estado"] = "bloqueado_antibot"
                            reporte["detalle"] = bloqueo
                            return reporte

                        # Completar correo si aparece editable/vacío y los campos visibles de contraseña
                        email_rec = page.locator("input[name='email']:visible, #email:visible")
                        if await email_rec.count() > 0:
                            val_actual = (await email_rec.first.input_value()).strip()
                            if not val_actual:
                                await email_rec.first.fill(email)

                        pass_inputs = page.locator("input[type='password']:visible")
                        num_pw = await pass_inputs.count()
                        for i in range(num_pw):
                            await pass_inputs.nth(i).fill(password)

                        await _capturar(page, "04_reg_crear_contrasena_form.png", reporte)
                        if num_pw > 0:
                            await page.locator("form button[type='submit']:visible").first.click()
                            await page.wait_for_timeout(2500)
                            await _capturar(page, "04b_reg_contrasena_creada.png", reporte)
                            reporte["pasos"].append(f"Contraseña establecida -> {page.url}")
                    else:
                        print("⚠ No llegó el correo de creación de contraseña dentro del tiempo de espera.")
                        reporte["pasos"].append("No se encontró enlace de creación/recuperación en Gmail OAuth.")

                snap_auth = await inspeccionar_dom_pagina(page)
                alertas_auth = " | ".join(snap_auth.get("alertas", []))
                texto_auth_low = f"{alertas_auth} {snap_auth.get('texto', '')}".lower()

            # Verificar si solicita validar el correo electrónico
            necesita_validar = any(
                k in texto_auth_low
                for k in (
                    "debes validar tu correo",
                    "validar tu dirección de correo",
                    "verifica tu correo",
                    "solicitar un nuevo correo de verificación",
                )
            )

            if necesita_validar:
                print("📧 TrabajosDiarios solicita validar el correo electrónico...")
                await _capturar(page, "03_reg_pendiente_validacion.png", reporte)

                # Intentar localizar enlace en Gmail OAuth (también buscando en todos los mensajes si ya existía uno)
                enlace = buscar_enlace_validacion_gmail_oauth(
                    email_esperado=email,
                    intentos=6 if not ya_registrado else 2,
                    espera_seg=5,
                    ids_previos=ids_previos_mail if not ya_registrado else set(),
                )

                # Si ya estaba registrado y no había correo reciente, solicitar reenvío de verificación en el portal
                if not enlace and await page.locator("button:has-text('Solicitar un nuevo correo'), a:has-text('Solicitar un nuevo correo')").count() > 0:
                    print("🔄 Solicitando un nuevo correo de verificación en TrabajosDiarios...")
                    ids_ahora = obtener_ids_previos_td_oauth(email)
                    await page.locator("button:has-text('Solicitar un nuevo correo'), a:has-text('Solicitar un nuevo correo')").first.click()
                    await page.wait_for_timeout(2500)
                    enlace = buscar_enlace_validacion_gmail_oauth(
                        email_esperado=email,
                        intentos=8,
                        espera_seg=5,
                        ids_previos=ids_ahora,
                    )

                if enlace:
                    print(f"🔗 Abriendo enlace de validación obtenido por OAuth: {enlace}")
                    await page.goto(enlace, wait_until="domcontentloaded", timeout=25000)
                    await page.wait_for_timeout(2500)
                    snap_auth = await inspeccionar_dom_pagina(page)
                    alertas_auth = " | ".join(snap_auth.get("alertas", []))
                    texto_auth_low = f"{alertas_auth} {snap_auth.get('texto', '')}".lower()
                    necesita_validar = any(
                        k in texto_auth_low
                        for k in ("debes validar tu correo", "necesario validar tu dirección de correo")
                    )
                    reporte["pasos"].append(f"Enlace OAuth abierto -> {page.url}")
                    await _capturar(page, "04_reg_validacion_oauth.png", reporte)
                else:
                    reporte["pasos"].append("No se encontró enlace automático en Gmail OAuth.")

            # Revisar estado final tras posible validación / creación de contraseña
            if not necesita_validar:
                # Si estamos aún fuera del panel o en login tras crear contraseña, iniciar sesión
                if await page.locator("#email:visible").count() > 0 and await page.locator("#password:visible").count() > 0:
                    await page.locator("#email:visible").fill(email)
                    await page.locator("#password:visible").fill(password)
                    if await page.locator("#recordar").count() > 0:
                        await page.locator("#recordar").check()
                    await page.locator("form button[type='submit']:visible").first.click()
                    await page.wait_for_timeout(2500)
                    snap_auth = await inspeccionar_dom_pagina(page)
                    alertas_auth = " | ".join(snap_auth.get("alertas", []))
                    texto_auth_low = f"{alertas_auth} {snap_auth.get('texto', '')}".lower()

                en_formulario_login = await page.locator("#password:visible").count() > 0
                hay_error_login = any(
                    k in texto_auth_low
                    for k in (
                        "debes ingresar desde la autenticación con google",
                        "crear una contraseña",
                        "credenciales",
                        "incorrecta",
                        "inválid",
                        "no coincide",
                        "no hemos podido",
                    )
                )

                if not en_formulario_login and not hay_error_login and "/recuperar-contrasena" not in page.url:
                    reporte["correo_validado"] = True
                    reporte["estado"] = "ya_registrado_y_autenticado" if ya_registrado else "registrado_y_verificado"
                    await _capturar(page, "05_reg_panel_autenticado.png", reporte)
                else:
                    reporte["correo_validado"] = False
                    reporte["estado"] = "login_fallido"
                    reporte["detalle"] = alertas_auth or "El formulario de acceso sigue visible sin autenticar."
                    await _capturar(page, "05_reg_error_autenticacion.png", reporte)
            else:
                reporte["correo_validado"] = False
                reporte["estado"] = "pendiente_validacion_correo"

            await _guardar_storage_state(context, storage_state_path)
            reporte["url_final"] = page.url
            reporte["campos_visibles_actuales"] = snap_auth.get("campos", [])
            return reporte

        finally:
            await context.close()
            await browser.close()


def main():
    parser = argparse.ArgumentParser(description="Registro/autenticación Playwright en TrabajosDiarios.com")
    parser.add_argument("--email", type=str, default=DEFAULT_EMAIL)
    parser.add_argument("--password", type=str, default=DEFAULT_PASSWORD)
    parser.add_argument("--headless", action="store_true", help="Ejecutar Chromium sin ventana visible")
    parser.add_argument("--storage-state", type=str, default=STORAGE_STATE_PATH)
    args = parser.parse_args()

    res = asyncio.run(
        registrar_o_autenticar_usuario(
            email=args.email,
            password=args.password,
            headless=args.headless,
            storage_state_path=args.storage_state,
        )
    )
    print("\n=== RESULTADO REGISTRO / AUTENTICACIÓN ===")
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
