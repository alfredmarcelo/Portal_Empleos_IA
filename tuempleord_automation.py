"""
Automatización de postulación por correo electrónico (Gmail OAuth + CV PDF)
para vacantes de Tu Empleo RD (`https://tuempleord.do/`).
"""

from __future__ import annotations

import asyncio
import html
import os
import re
import sys
import uuid
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from playwright.async_api import async_playwright

import Prueba_registrar_usuario as pru

BASE_DIR = pru.BASE_DIR
QDRANT_DB_DIR = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
if QDRANT_DB_DIR not in sys.path:
    sys.path.insert(0, QDRANT_DB_DIR)

try:
    from usuarios_db import db_obtener_usuario_por_id  # type: ignore
except Exception:  # pragma: no cover
    db_obtener_usuario_por_id = None  # type: ignore

TUEMPLEORD_BASE = "https://tuempleord.do"

_DOMINIOS_CORREO_IGNORAR = (
    "tuempleord.do",
    "example.com",
    "ejemplo.com",
    "tudominio.com",
    "sentry.io",
    "wixpress.com",
    "wordpress.org",
    "w3.org",
)

_REGEX_EMAIL = re.compile(r"\b([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b")

_MARCADORES_EXPIRADA = (
    "esta oferta de empleo ha caducado",
    "este empleo ha caducado",
    "oferta ha expirado",
    "vacante ha expirado",
    "la oferta ya no está disponible",
    "la oferta ya no esta disponible",
    "ya no acepta aplicaciones",
    "ya no acepta solicitudes",
    "página no encontrada",
    "pagina no encontrada",
    "nothing found",
    "no se encontró nada",
    "this job listing has expired",
)

_MARCADORES_CAPTCHA = (
    "cf-turnstile",
    "challenges.cloudflare.com",
    "verify you are human",
    "verifica que eres humano",
    "just a moment",
    "un momento",
    "g-recaptcha",
    "h-captcha",
    "recaptcha",
)


def normalizar_url_tuempleord(url_vacante: Optional[str]) -> str:
    """Normaliza una URL de oferta de Tu Empleo RD."""
    raw = (url_vacante or "").strip()
    if not raw:
        return ""
    if raw.startswith("/"):
        raw = f"{TUEMPLEORD_BASE}{raw}"
    elif raw.startswith("http://tuempleord.do"):
        raw = "https://" + raw[len("http://"):]
    return raw.split("#", 1)[0].strip()


def extraer_slug_tuempleord(url_vacante: Optional[str]) -> str:
    """Extrae el slug de `/empleo/<slug>/`."""
    u = normalizar_url_tuempleord(url_vacante)
    m = re.search(r"/empleo/([^/?#]+)", u, flags=re.IGNORECASE)
    return (m.group(1) or "").strip() if m else ""


def decodificar_cf_email(hex_payload: str) -> str:
    """Decodifica cadenas XOR de Cloudflare Email Protection (`/cdn-cgi/l/email-protection#<HEX>`)."""
    raw = (hex_payload or "").strip()
    if "#" in raw:
        raw = raw.split("#", 1)[-1].strip()
    m = re.match(r"^([0-9a-fA-F]+)", raw)
    if not m:
        return ""
    hex_limpio = m.group(1)
    if len(hex_limpio) < 4 or len(hex_limpio) % 2 != 0:
        return ""
    try:
        clave = int(hex_limpio[:2], 16)
        chars = [
            chr(int(hex_limpio[i:i + 2], 16) ^ clave)
            for i in range(2, len(hex_limpio), 2)
        ]
        return urllib.parse.unquote(html.unescape("".join(chars))).strip()
    except Exception:
        return ""


_TLDS_COMUNES_PREFIJO = (
    "com.do", "org.do", "edu.do", "gob.do", "gov.do", "net.do",
    "com", "org", "net", "edu", "gob", "gov", "info", "biz", "do",
)

_TLDS_LARGO_VALIDOS = {
    "agency", "careers", "center", "cloud", "company", "consulting",
    "digital", "domains", "download", "email", "express", "finance", "global", "group",
    "health", "holding", "hotels", "international", "limited", "marketing",
    "media", "mobile", "network", "online", "partners", "services",
    "solutions", "studio", "support", "systems", "technology", "travel",
    "ventures",
}


def _sanitizar_email_extraido(candidato: str) -> str:
    """
    Limpia texto pegado tras el TLD cuando nodos HTML o anuncios quedan sin espacio
    (ej. `info@cooperativamontedeoro.comPlantillas` -> `info@cooperativamontedeoro.com`).
    """
    raw = (candidato or "").strip().strip(".,;:<>()[]\"'")
    if not raw or "@" not in raw:
        return ""
    local, dominio = raw.split("@", 1)
    if not local or "." not in dominio:
        return ""

    # 1) Corte limpio si tras un TLD minúsculo viene inmediatamente una letra mayúscula (camelCase HTML)
    m_camel = re.match(r"^([A-Za-z0-9.\-]+\.[a-z]{2,6})[A-Z].*$", dominio)
    if m_camel:
        dominio = m_camel.group(1)

    dom_low = dominio.lower()
    etiquetas = dom_low.split(".")
    tld = etiquetas[-1] if etiquetas else ""

    # 2) Si queda texto en minúsculas pegado al TLD (ej. `.complantillas`), recortar al TLD conocido
    if len(tld) > 6 and tld not in _TLDS_LARGO_VALIDOS:
        base_dom = ".".join(etiquetas[:-1])
        for tld_ok in sorted(_TLDS_COMUNES_PREFIJO, key=len, reverse=True):
            if "." not in tld_ok and tld.startswith(tld_ok):
                dom_low = f"{base_dom}.{tld_ok}"
                break

    return f"{local}@{dom_low}"


def _es_email_empleador_valido(correo: str) -> bool:
    c = _sanitizar_email_extraido(correo).lower()
    if not c or "@" not in c:
        return False
    dominio = c.split("@", 1)[-1]
    if any(dom in dominio for dom in _DOMINIOS_CORREO_IGNORAR):
        return False
    return not c.startswith(("noreply@", "no-reply@", "mailer-daemon@", "wordpress@"))


def _texto_html_con_espacios(fragmento_html: str) -> str:
    """Convierte etiquetas HTML en espacios para evitar concatenar correos con widgets/anuncios."""
    if not fragmento_html:
        return ""
    sin_scripts = re.sub(r"<(script|style)[^>]*>[\s\S]*?</\1>", " ", fragmento_html, flags=re.IGNORECASE)
    con_espacios = re.sub(r"<[^>]+>", " ", sin_scripts)
    return re.sub(r"\s+", " ", html.unescape(con_espacios)).strip()


def parsear_mailto_tuempleord(valor: str) -> Tuple[str, str]:
    """
    Extrae `(correo, subject)` desde un `mailto:`, URL Cloudflare `#HEX` o texto libre.
    """
    raw = (valor or "").strip()
    if not raw:
        return "", ""

    if "/cdn-cgi/l/email-protection#" in raw.lower():
        raw = decodificar_cf_email(raw)

    raw = html.unescape(urllib.parse.unquote(raw)).strip()
    if raw.lower().startswith("mailto:"):
        raw = raw[7:].strip()

    asunto = ""
    correo_parte = raw
    if "?" in raw:
        correo_parte, query_str = raw.split("?", 1)
        qs = urllib.parse.parse_qs(query_str, keep_blank_values=False)
        for key in ("subject", "Subject", "asunto"):
            if qs.get(key):
                asunto = str(qs[key][0] or "").strip()
                break

    m = _REGEX_EMAIL.search(correo_parte)
    correo = _sanitizar_email_extraido(m.group(1) if m else "")
    if not _es_email_empleador_valido(correo):
        return "", asunto
    return correo, asunto


def _extraer_primer_email_texto(texto: str) -> str:
    """Devuelve el primer correo válido de empleador encontrado en texto plano."""
    limpio = html.unescape(texto or "")
    for m in _REGEX_EMAIL.finditer(limpio):
        cand = _sanitizar_email_extraido(m.group(1) or "")
        if _es_email_empleador_valido(cand):
            return cand
    return ""


def _extraer_instruccion_asunto_texto(texto: str) -> str:
    """Detecta si la descripción pide explicitamente colocar un asunto concreto."""
    src = (texto or "").strip()
    if not src:
        return ""
    patrones = (
        r"(?:con\s+el\s+asunto|colocar\s+en\s+el\s+asunto|en\s+el\s+asunto|indicando\s+como\s+asunto|asunto)\s*[:\-]?\s*[\"“«']([^\"”»'\n]{3,110})[\"”»']",
        r"(?:asunto|ref\.?)\s*:\s*([^\n]{3,90})",
    )
    for pat in patrones:
        m = re.search(pat, src, flags=re.IGNORECASE)
        if m:
            candidato = re.sub(r"\s+", " ", (m.group(1) or "").strip()).strip(" .,:;")
            if candidato and "http" not in candidato.lower():
                return candidato
    return ""


def _es_asunto_generico_wpjm(asunto: str) -> bool:
    low = (asunto or "").strip().lower()
    return not low or "solicitud enviada a través de la oferta de trabajo" in low or "solicitud enviada a traves de la oferta de trabajo" in low


def _verificar_gmail_oauth_tuempleord(email_esperado: str) -> Tuple[Any, Any, str]:
    """Valida que exista y responda el token OAuth de Gmail para enviar la postulación."""
    try:
        oauth, gmail = pru._crear_cliente_gmail_oauth(email_esperado=email_esperado)
    except Exception as exc:
        return None, None, (
            f"No se pudo inicializar el cliente OAuth de Gmail para {email_esperado} ({exc}). "
            "Usa 'Reconectar Gmail OAuth' antes de postular en Tu Empleo RD."
        )
    if oauth is None or gmail is None:
        return None, None, (
            f"No hay una sesión OAuth de Gmail conectada para {email_esperado}. "
            "Usa 'Reconectar Gmail OAuth' para autorizar el envío de tu CV en Tu Empleo RD."
        )
    try:
        perfil = gmail.obtener_perfil()
        email_token = (perfil.get("emailAddress") or "").strip().lower()
        if email_esperado and email_token and email_token != email_esperado.strip().lower():
            return None, None, (
                f"El token OAuth conectado pertenece a {email_token}, pero la cuenta configurada usa {email_esperado}. "
                "Usa 'Reconectar Gmail OAuth' con tu correo de vacantes."
            )
    except Exception as exc:
        return None, None, (
            f"La autorización de Gmail OAuth expiró o fue revocada ({exc}). "
            "Pulsa 'Reconectar Gmail OAuth' para autorizar nuevamente."
        )
    return oauth, gmail, ""


def _redactar_correo_respaldo(
    cv: Dict[str, Any],
    puesto: str,
    empresa: str,
    asunto_objetivo: str,
) -> Tuple[str, str]:
    """Construye asunto y carta de presentación deterministas usando solo datos reales del CV."""
    nombre = (cv.get("nombre_completo") or "Candidato").strip()
    titulo_prof = (cv.get("titulo_profesional") or "").strip()
    telefono = (cv.get("telefono") or "").strip()
    correo = (cv.get("email") or "").strip()
    habs = [str(h).strip() for h in (cv.get("habilidades") or []) if str(h).strip()][:5]

    asunto = asunto_objetivo.strip() if asunto_objetivo.strip() else f"Postulación: {puesto or 'Vacante disponible'} - {nombre}"
    empresa_txt = f" en {empresa}" if empresa and empresa.lower() not in ("vacantes", "no especificado") else ""

    lineas = [
        "Estimado/a responsable de selección,",
        "",
        f"Me dirijo a usted con el fin de presentar mi postulación al puesto de {puesto or 'la vacante publicada'}{empresa_txt}.",
    ]
    if titulo_prof or habs:
        partes_perfil = []
        if titulo_prof:
            partes_perfil.append(f"mi formación y perfil como {titulo_prof}")
        if habs:
            partes_perfil.append(f"experiencia en {', '.join(habs)}")
        lineas.append(f"Cuento con {' y '.join(partes_perfil)}, por lo que considero que puedo aportar valor al equipo.")
    lineas.extend([
        "",
        "Adjunto mi currículum vitae en formato PDF para su evaluación y quedo a su disposición para ampliar cualquier información o coordinar una entrevista.",
        "",
        "Atentamente,",
        nombre,
    ])
    if telefono:
        lineas.append(f"Teléfono: {telefono}")
    if correo:
        lineas.append(f"Correo: {correo}")
    return asunto, "\n".join(lineas)


def redactar_correo_postulacion_ia(
    cv: Dict[str, Any],
    puesto: str,
    empresa: str,
    descripcion: str,
    detalle_solicitud: str = "",
    asunto_mailto: str = "",
) -> Dict[str, str]:
    """Redacta asunto y carta de presentación breve con DeepSeek basada estrictamente en el CV real."""
    from Pruebas_aplicar_vacantes import formatear_cv_para_ia, llamar_deepseek_json

    nombre = (cv.get("nombre_completo") or "Candidato").strip()
    instruccion_asunto = (
        _extraer_instruccion_asunto_texto(detalle_solicitud)
        or _extraer_instruccion_asunto_texto(descripcion)
    )
    asunto_fijo = ""
    if instruccion_asunto:
        asunto_fijo = instruccion_asunto
    elif asunto_mailto and not _es_asunto_generico_wpjm(asunto_mailto):
        asunto_fijo = asunto_mailto.strip()

    asunto_def, cuerpo_def = _redactar_correo_respaldo(cv, puesto, empresa, asunto_fijo)
    cv_texto = formatear_cv_para_ia(cv)

    sistema = (
        "Eres un asistente de carrera profesional que redacta correos cortos y formales de postulación "
        "en español de República Dominicana. Responde SOLO JSON válido con las claves exactas "
        "`asunto` y `cuerpo`. REGLA ESTRICTA DE VERACIDAD: describe ÚNICAMENTE cargos, empresas, "
        "estudios, habilidades y años que figuran literalmente en el CV entregado; NUNCA agregues "
        "herramientas (como CRM/ERP no mencionados en el CV), tareas ni experiencia que no aparezcan en el CV."
    )
    usuario = (
        f"Vacante objetivo: {puesto or 'No especificado'}\n"
        f"Empresa: {empresa or 'No especificado'}\n"
        f"Asunto base: {asunto_fijo or asunto_def}\n"
        "CV REAL DEL CANDIDATO (única fuente permitida para hablar de su perfil):\n"
        f"{cv_texto[:2400]}\n\n"
        "Instrucciones de redacción:\n"
        "- `asunto`: conciso y profesional (si hay Asunto base requerido o específico, respétalo).\n"
        "- `cuerpo`: máximo 2-3 párrafos cortos y formales expresando interés en la vacante, mencionando "
        "exclusivamente habilidades o experiencia real del CV que puedan aportar al puesto (sin inventar datos), "
        "indicando que se adjunta el CV en PDF y cerrando con nombre completo, teléfono y correo reales. "
        "No uses corchetes como [Empresa] o [Nombre]."
    )

    try:
        resp = llamar_deepseek_json(sistema, usuario, timeout=45.0)
        asunto_ia = str((resp or {}).get("asunto") or "").strip()
        cuerpo_ia = str((resp or {}).get("cuerpo") or "").strip()
        if asunto_fijo:
            asunto_final = asunto_fijo
        elif asunto_ia and len(asunto_ia) >= 6 and "[" not in asunto_ia:
            asunto_final = asunto_ia[:180]
        else:
            asunto_final = asunto_def

        cuerpo_invalido = (
            not cuerpo_ia
            or len(cuerpo_ia) < 90
            or re.search(r"\[(empresa|nombre|puesto|teléfono|telefono|correo|fecha)\]", cuerpo_ia, flags=re.IGNORECASE)
        )
        cuerpo_final = cuerpo_def if cuerpo_invalido else cuerpo_ia
        if nombre and nombre.split()[0].lower() not in cuerpo_final.lower():
            cuerpo_final = f"{cuerpo_final.rstrip()}\n\nAtentamente,\n{nombre}"
        modelo = str((resp or {}).get("_modelo_usado") or "respaldo_determinista")
        return {"asunto": asunto_final, "cuerpo": cuerpo_final, "modelo": modelo}
    except Exception:
        return {"asunto": asunto_def, "cuerpo": cuerpo_def, "modelo": "respaldo_determinista"}


async def _inspeccionar_oferta_tuempleord(page, url_objetivo: str, reporte: Dict[str, Any]) -> Dict[str, Any]:
    """Abre la vacante en Tu Empleo RD, hace clic en 'Solicitar el trabajo' y extrae el correo."""
    resp = await page.goto(url_objetivo, wait_until="domcontentloaded", timeout=35000)
    await page.wait_for_timeout(900)

    status_http = resp.status if resp else 0
    await pru._capturar(page, "tuempleord_vacante_detalle.png", reporte)

    estado_inicial = await page.evaluate(
        """() => {
            const txt = (document.body?.innerText || "").trim();
            const h1 = (document.querySelector("h1, .entry-title")?.innerText || "").trim();
            const comp = (document.querySelector(".company_name, .company strong, .job-company")?.innerText || "").trim();
            const loc = (document.querySelector(".location, .job-location")?.innerText || "").trim();
            const desc = (document.querySelector(".job_description, .single_job_listing, .entry-content")?.innerText || "").trim();
            const hasCaptcha = Boolean(
                document.querySelector("iframe[src*='challenges.cloudflare.com'], .cf-turnstile, .g-recaptcha, .h-captcha")
            );
            const hasBtn = Boolean(document.querySelector(".application_button, input.application_button, input[value*='Solicitar'], .job_application .button"));
            return {
                url: window.location.href,
                title: document.title || "",
                h1,
                company: comp,
                location: loc,
                description: desc.slice(0, 6000),
                bodyText: txt.slice(0, 5000),
                htmlRaw: (document.documentElement?.outerHTML || "").slice(0, 120000),
                hasCaptcha,
                hasBtn,
            };
        }"""
    )

    body_low = (estado_inicial.get("bodyText") or "").lower()
    html_low = (estado_inicial.get("htmlRaw") or "").lower()

    if estado_inicial.get("hasCaptcha") or any(k in body_low or k in html_low for k in _MARCADORES_CAPTCHA):
        return {
            "ok": False,
            "estado": "captcha_registro_requerido",
            "motivo": "Tu Empleo RD mostró una verificación anti-bot (Cloudflare/CAPTCHA) que requiere revisión manual.",
            "info": estado_inicial,
        }

    if status_http in (404, 410) or any(k in body_low for k in _MARCADORES_EXPIRADA):
        return {
            "ok": False,
            "imposible": True,
            "no_existe": True,
            "motivo": f"La oferta en Tu Empleo RD ya no está disponible o caducó (HTTP {status_http or 200}).",
            "info": estado_inicial,
        }

    # Hacer clic en 'Solicitar el trabajo' si el contenedor no está visible aún
    btn_solicitar = page.locator(".application_button, input.application_button, button:has-text('Solicitar el trabajo'), input[value*='Solicitar']").first
    det_locator = page.locator(".application_details").first
    if await btn_solicitar.count() > 0:
        try:
            ya_visible = await det_locator.count() > 0 and await det_locator.is_visible()
            if not ya_visible:
                await btn_solicitar.scroll_into_view_if_needed()
                await btn_solicitar.click(timeout=5000)
                await page.wait_for_timeout(600)
        except Exception:
            pass
    await pru._capturar(page, "tuempleord_solicitar_email.png", reporte)

    dom_app = await page.evaluate(
        """() => {
            const det = document.querySelector(".application_details");
            const detText = (det?.innerText || "").trim();
            const detHtml = det?.innerHTML || "";
            const mapAnchor = (a) => ({
                href: a.getAttribute("href") || "",
                cfemail: a.getAttribute("data-cfemail") || "",
                text: (a.innerText || "").trim(),
            });
            const detLinks = det ? Array.from(det.querySelectorAll("a")).map(mapAnchor) : [];
            const detCfNodes = det ? Array.from(det.querySelectorAll("[data-cfemail]")).map((el) => ({
                href: el.getAttribute("href") || "",
                cfemail: el.getAttribute("data-cfemail") || "",
                text: (el.innerText || "").trim(),
            })) : [];
            const descScope = document.querySelector(".job_description, .single_job_listing, .entry-content") || document.body;
            const descHtml = descScope?.innerHTML || "";
            const descLinks = Array.from(descScope.querySelectorAll("a[href^='mailto:'], a[href*='email-protection'], [data-cfemail]")).map(mapAnchor);
            return { detText, detHtml, descHtml, detLinks, detCfNodes, descLinks };
        }"""
    )

    email_destino = ""
    asunto_mailto = ""

    # 1) Prioridad: enlaces y nodos Cloudflare dentro de .application_details
    for item in (dom_app.get("detLinks") or []) + (dom_app.get("detCfNodes") or []):
        for fuente in (item.get("href"), item.get("cfemail"), item.get("text")):
            if not fuente:
                continue
            cand = decodificar_cf_email(fuente) if (item.get("cfemail") == fuente and "@" not in fuente) else fuente
            c_mail, c_subj = parsear_mailto_tuempleord(cand)
            if c_mail:
                email_destino = c_mail
                asunto_mailto = asunto_mailto or c_subj
                break
        if email_destino:
            break

    # 2) Texto/HTML con etiquetas separadas dentro de .application_details
    if not email_destino and dom_app.get("detHtml"):
        email_destino = _extraer_primer_email_texto(_texto_html_con_espacios(dom_app["detHtml"]))
    if not email_destino and dom_app.get("detText"):
        email_destino = _extraer_primer_email_texto(dom_app["detText"])

    # 3) Hrefs mailto / cfemail en la descripción de la vacante
    if not email_destino:
        for item in dom_app.get("descLinks") or []:
            for fuente in (item.get("href"), item.get("cfemail"), item.get("text")):
                if not fuente:
                    continue
                cand = decodificar_cf_email(fuente) if (item.get("cfemail") == fuente and "@" not in fuente) else fuente
                c_mail, c_subj = parsear_mailto_tuempleord(cand)
                if c_mail:
                    email_destino = c_mail
                    asunto_mailto = asunto_mailto or c_subj
                    break
            if email_destino:
                break

    # 4) HTML con separación por etiquetas en descripción, texto visible o Cloudflare XOR bruto
    if not email_destino and dom_app.get("descHtml"):
        email_destino = _extraer_primer_email_texto(_texto_html_con_espacios(dom_app["descHtml"]))
    if not email_destino:
        email_destino = _extraer_primer_email_texto(estado_inicial.get("description") or "")
    if not email_destino:
        for hx in re.findall(r"(?:email-protection#|data-cfemail=[\"'])([0-9a-fA-F]{8,})", estado_inicial.get("htmlRaw") or ""):
            c_mail, c_subj = parsear_mailto_tuempleord(decodificar_cf_email(hx))
            if c_mail:
                email_destino = c_mail
                asunto_mailto = asunto_mailto or c_subj
                break

    if not email_destino:
        enlaces_ext = [
            l.get("href")
            for l in (dom_app.get("detLinks") or [])
            if str(l.get("href") or "").startswith("http") and "tuempleord.do" not in str(l.get("href")).lower()
        ]
        det_txt = (dom_app.get("detText") or "").strip()
        if enlaces_ext:
            motivo = (
                f"Esta oferta de Tu Empleo RD redirige a un enlace externo ({enlaces_ext[0]}) "
                "y no provee correo electrónico para enviar el CV automáticamente."
            )
        elif det_txt or re.search(r"\b(809|829|849)[\s\-]?\d{3}[\s\-]?\d{4}\b", estado_inicial.get("bodyText") or ""):
            resumen_det = det_txt[:220] if det_txt else "postulación telefónica o presencial"
            motivo = (
                f"Esta oferta de Tu Empleo RD no incluye correo electrónico en 'Solicitar el trabajo' ({resumen_det})."
            )
        else:
            motivo = "No se encontró ningún correo electrónico de contacto en esta vacante de Tu Empleo RD."
        return {
            "ok": False,
            "imposible": True,
            "motivo": motivo,
            "info": estado_inicial,
            "detalle_solicitud": det_txt,
        }

    return {
        "ok": True,
        "email_destino": email_destino,
        "asunto_mailto": asunto_mailto,
        "detalle_solicitud": dom_app.get("detText") or "",
        "info": estado_inicial,
    }


async def _capturar_vista_previa_correo_tuempleord(
    context,
    reporte: Dict[str, Any],
    email_origen: str,
    correo_destino: str,
    asunto: str,
    cuerpo: str,
    ruta_pdf: str,
    tamano_pdf: int,
    puesto: str,
    empresa: str,
    url_objetivo: str,
    cv_nombre: str,
) -> str:
    """Renderiza en Chromium el borrador completo del correo y toma captura antes de enviarlo."""
    kb = max(1, round(tamano_pdf / 1024))
    emp_txt = html.escape(empresa) if empresa else "Empresa no especificada"
    doc_html = f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8" />
<title>Vista previa antes de enviar - Tu Empleo RD</title>
<style>
  * {{ box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
  body {{ margin: 0; padding: 28px; background: #f3f5f8; color: #16202a; }}
  .card {{ max-width: 980px; margin: 0 auto; background: #fff; border: 1px solid #d9e1ec; border-radius: 14px; overflow: hidden; box-shadow: 0 8px 24px rgba(15, 23, 42, .06); }}
  .topbar {{ display: flex; justify-content: space-between; align-items: center; padding: 16px 24px; background: #0f172a; color: #fff; }}
  .badge {{ background: #f59e0b; color: #111827; font-size: 12px; font-weight: 700; padding: 5px 12px; border-radius: 999px; }}
  .vac {{ padding: 12px 24px; background: #f8fafc; border-bottom: 1px solid #e5eaf1; font-size: 13px; color: #475569; }}
  .vac strong {{ color: #0f172a; }}
  .headers {{ padding: 16px 24px; border-bottom: 1px solid #e5eaf1; display: grid; gap: 8px; font-size: 14px; }}
  .row {{ display: grid; grid-template-columns: 95px 1fr; gap: 10px; align-items: center; }}
  .lbl {{ font-weight: 600; color: #64748b; }}
  .val {{ color: #0f172a; word-break: break-word; }}
  .chip {{ display: inline-block; background: #eef6ff; color: #1d4ed8; border: 1px solid #bfdbfe; border-radius: 8px; padding: 4px 10px; font-size: 13px; font-weight: 600; }}
  .body {{ padding: 22px 24px 28px; font-size: 14.5px; line-height: 1.65; color: #1e293b; white-space: pre-wrap; }}
</style>
</head>
<body>
  <div class="card">
    <div class="topbar">
      <div style="font-size:15px;font-weight:700;">Tu Empleo RD · Postulación por correo Gmail</div>
      <span class="badge">PRE-ENVÍO · CAPTURA ANTES DE ENVIAR</span>
    </div>
    <div class="vac">
      <strong>Vacante:</strong> {html.escape(puesto or "Vacante seleccionada")} &nbsp;|&nbsp;
      <strong>Empresa:</strong> {emp_txt} &nbsp;|&nbsp;
      <span>{html.escape(url_objetivo)}</span>
    </div>
    <div class="headers">
      <div class="row"><span class="lbl">De:</span><span class="val">{html.escape(email_origen)}</span></div>
      <div class="row"><span class="lbl">Para:</span><span class="val"><strong>{html.escape(correo_destino)}</strong></span></div>
      <div class="row"><span class="lbl">Asunto:</span><span class="val"><strong>{html.escape(asunto)}</strong></span></div>
      <div class="row"><span class="lbl">Adjunto CV:</span><span class="val"><span class="chip">{html.escape(os.path.basename(ruta_pdf))} ({kb} KB)</span>{f' &nbsp;<span style="color:#64748b;font-size:12.5px;">({html.escape(cv_nombre)})</span>' if cv_nombre else ''}</span></div>
    </div>
    <div class="body">{html.escape(cuerpo)}</div>
  </div>
</body>
</html>"""
    preview_page = await context.new_page()
    try:
        await preview_page.set_content(doc_html, wait_until="load")
        await preview_page.wait_for_timeout(200)
        return await pru._capturar(preview_page, "tuempleord_pre_envio.png", reporte)
    finally:
        await preview_page.close()


async def aplicar_vacante_tuempleord(
    usuario_id: str = "default_user",
    email: Optional[str] = None,
    id_oferta: Optional[str] = None,
    url_vacante: Optional[str] = None,
    puesto_objetivo: Optional[str] = None,
    empresa_objetivo: Optional[str] = None,
    enviar: bool = False,
    headless: bool = True,
    perfil_cv: Optional[Dict[str, Any]] = None,
    cv_id: Optional[str] = None,
    usuario_doc: Optional[Dict[str, Any]] = None,
    rapida: bool = False,
) -> Dict[str, Any]:
    """
    Postula a una vacante de Tu Empleo RD (`tuempleord.do`) extrayendo el correo desde
    'Solicitar el trabajo', exportando el CV del candidato a PDF y enviando (o previsualizando)
    un correo con carta de presentación por Gmail OAuth.
    """
    from Pruebas_aplicar_vacantes import exportar_cv_principal_app_pdf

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

    url_objetivo = normalizar_url_tuempleord(url_vacante)
    id_target = str(id_oferta or "").strip() or extraer_slug_tuempleord(url_objetivo)

    reporte: Dict[str, Any] = {
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "plataforma": "tuempleord",
        "usuario_id": uid,
        "email": email_objetivo,
        "vacante_id": id_target,
        "vacante_url": url_objetivo,
        "titulo": puesto_objetivo or "",
        "empresa": empresa_objetivo or "",
        "enviado": False,
        "ya_postulada": False,
        "imposible": False,
        "modo": "pre_envio" if not enviar else "pendiente",
        "motivo_pausa": "",
        "motivo_imposible": "",
        "correo_destino": "",
        "asunto_correo": "",
        "cuerpo_correo": "",
        "ruta_pdf_cv": "",
        "correo_preview": None,
        "auth": {
            "portal": "tuempleord",
            "correo_usado": email_objetivo,
            "metodo": "gmail_oauth",
            "registrada": True,
        },
        "capturas": [],
        "errores": [],
    }

    if not url_objetivo or "tuempleord.do" not in url_objetivo.lower():
        reporte["imposible"] = True
        reporte["estado"] = "imposible_postular"
        reporte["motivo_imposible"] = "URL de vacante inválida o no pertenece a tuempleord.do."
        reporte["errores"].append(reporte["motivo_imposible"])
        return reporte

    oauth, gmail, err_oauth = _verificar_gmail_oauth_tuempleord(email_objetivo)
    if err_oauth or oauth is None or gmail is None:
        reporte["estado"] = "pendiente_validacion_correo"
        reporte["errores"].append(err_oauth or "Se requiere conectar Gmail OAuth.")
        return reporte

    cv_actual = perfil_cv or pru.cargar_perfil_cv(
        email_objetivo,
        usuario_id=uid,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto_objetivo,
        cv_id=cv_id,
    )

    uid_slug = pru._slug_seguro(uid)
    carpeta_pdf = os.path.join(pru.SCREENSHOTS_DIR, f"tuempleord_{uid_slug}", f"run_{uuid.uuid4().hex[:8]}")
    os.makedirs(carpeta_pdf, exist_ok=True)
    nombre_slug = pru._slug_seguro(cv_actual.get("nombre_completo") or "Candidato")
    ruta_pdf = os.path.join(carpeta_pdf, f"CV_{nombre_slug}.pdf")

    async with async_playwright() as pw:
        browser = await pru.lanzar_chromium_seguro(pw, headless=headless)
        context = await browser.new_context(viewport={"width": 1280, "height": 900})
        page = await context.new_page()
        try:
            ins = await _inspeccionar_oferta_tuempleord(page, url_objetivo, reporte)
            info = ins.get("info") or {}
            if not reporte["titulo"] and info.get("h1"):
                reporte["titulo"] = str(info["h1"]).strip()
            if not reporte["empresa"] and info.get("company"):
                reporte["empresa"] = str(info["company"]).strip()

            if not ins.get("ok"):
                if ins.get("estado") == "captcha_registro_requerido":
                    reporte["estado"] = "captcha_registro_requerido"
                    reporte["errores"].append(ins.get("motivo") or "Verificación requerida en Tu Empleo RD.")
                    return reporte
                reporte["imposible"] = True
                reporte["no_existe"] = bool(ins.get("no_existe"))
                reporte["estado"] = "imposible_postular"
                reporte["motivo_imposible"] = ins.get("motivo") or "No se pudo extraer correo de contacto."
                reporte["errores"].append(reporte["motivo_imposible"])
                return reporte

            desc_live = str(info.get("description") or "").strip()
            if perfil_cv is None and not cv_id and desc_live:
                cv_actual = pru.cargar_perfil_cv(
                    email_objetivo,
                    usuario_id=uid,
                    usuario_doc=usuario_doc,
                    puesto_objetivo=reporte["titulo"] or puesto_objetivo,
                    descripcion_objetivo=desc_live,
                )
                nombre_slug = pru._slug_seguro(cv_actual.get("nombre_completo") or "Candidato")
                ruta_pdf = os.path.join(carpeta_pdf, f"CV_{nombre_slug}.pdf")

            await exportar_cv_principal_app_pdf(context, cv_actual, ruta_pdf, reporte, usuario_id=uid)
            if not os.path.isfile(ruta_pdf) or os.path.getsize(ruta_pdf) < 800:
                reporte["errores"].append("No se pudo generar el archivo PDF del currículum para adjuntarlo.")
                return reporte

            correo_destino = str(ins["email_destino"]).strip()
            redaccion = await asyncio.to_thread(
                redactar_correo_postulacion_ia,
                cv=cv_actual,
                puesto=reporte["titulo"],
                empresa=reporte["empresa"],
                descripcion=desc_live,
                detalle_solicitud=ins.get("detalle_solicitud") or "",
                asunto_mailto=ins.get("asunto_mailto") or "",
            )
            asunto = redaccion["asunto"]
            cuerpo = redaccion["cuerpo"]
            tamano_pdf = os.path.getsize(ruta_pdf)

            ruta_pre_envio = await _capturar_vista_previa_correo_tuempleord(
                context=context,
                reporte=reporte,
                email_origen=email_objetivo,
                correo_destino=correo_destino,
                asunto=asunto,
                cuerpo=cuerpo,
                ruta_pdf=ruta_pdf,
                tamano_pdf=tamano_pdf,
                puesto=reporte["titulo"],
                empresa=reporte["empresa"],
                url_objetivo=url_objetivo,
                cv_nombre=str(cv_actual.get("cv_nombre") or ""),
            )
            reporte["captura_pre_envio"] = ruta_pre_envio
        except Exception as exc:
            reporte["errores"].append(f"Error de navegador al procesar Tu Empleo RD: {exc}")
            return reporte
        finally:
            await browser.close()

    reporte["correo_destino"] = correo_destino
    reporte["asunto_correo"] = asunto
    reporte["cuerpo_correo"] = cuerpo
    reporte["ruta_pdf_cv"] = ruta_pdf
    reporte["cv_usado"] = {
        "cv_id": cv_actual.get("cv_id"),
        "cv_nombre": cv_actual.get("cv_nombre"),
        "cv_alternativo_seleccionado": bool(cv_actual.get("cv_alternativo_seleccionado")),
        "principal": bool(cv_actual.get("principal")),
    }
    reporte["correo_preview"] = {
        "de": email_objetivo,
        "para": correo_destino,
        "asunto": asunto,
        "cuerpo": cuerpo,
        "adjunto_pdf": os.path.basename(ruta_pdf),
        "adjunto_bytes": tamano_pdf,
        "modelo_ia": redaccion.get("modelo") or "",
        "captura_pre_envio": ruta_pre_envio,
        "enviado": False,
    }

    if not enviar:
        reporte["modo"] = "pre_envio"
        reporte["enviado"] = False
        reporte["motivo_pausa"] = (
            f"Correo listo para enviar a {correo_destino} desde {email_objetivo} "
            f"con el CV '{os.path.basename(ruta_pdf)}' ({tamano_pdf // 1024} KB). "
            "No enviado por modo de prueba (--enviar desactivado)."
        )
        return reporte

    try:
        res_envio = gmail.enviar_correo(
            destinatario=correo_destino,
            asunto=asunto,
            cuerpo=cuerpo,
            adjuntos=[ruta_pdf],
        )
    except Exception as exc:
        msg = f"Error al enviar la postulación por Gmail API a {correo_destino}: {exc}"
        reporte["errores"].append(msg)
        low_exc = str(exc).lower()
        if any(k in low_exc for k in ("401", "invalid_grant", "token", "unauthorized", "auth")):
            reporte["estado"] = "pendiente_validacion_correo"
        return reporte

    if not res_envio or not res_envio.get("enviado"):
        reporte["errores"].append("Gmail API no confirmó el envío del correo.")
        return reporte

    reporte["enviado"] = True
    reporte["modo"] = "enviado"
    reporte["url_confirmacion"] = f"gmail://message/{res_envio.get('id') or ''}"
    reporte["correo_preview"]["enviado"] = True
    reporte["correo_preview"]["message_id"] = res_envio.get("id") or ""
    reporte["correo_preview"]["thread_id"] = res_envio.get("thread_id") or ""
    reporte["motivo_pausa"] = (
        f"Postulación enviada por Gmail a {correo_destino} con el adjunto {os.path.basename(ruta_pdf)}."
    )
    return reporte
