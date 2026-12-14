#!/usr/bin/env python3
"""
Módulo de Búsqueda Web con SearXNG e Inteligencia Artificial (Ollama)
=====================================================================
Ubicación: backend/Scrap/buscador_datos.py

Este módulo conecta:
1. SearXNG corriendo en Docker (por defecto en http://localhost:8080) para realizar
   búsquedas web en tiempo real (JSON API).
2. Ollama local (por defecto en http://localhost:11434) con el modelo
   'maternion/ling-3.0-tiny:8b' para sintetizar, analizar y responder preguntas
   basadas en los datos web obtenidos en tiempo real.

Características:
- Búsqueda web sincrónica y asincrónica en SearXNG.
- Síntesis y análisis inteligente con Ollama (RAG web / Grounded Search).
- Limpieza automática de etiquetas <think>...</think>.
- Extracción y formateo de fuentes/citas (URLs, títulos, snippets).
- Endpoint FastAPI reutilizable para integrarse en el backend del Portal de Empleos.
- Interfaz CLI interactiva y por argumentos para pruebas directas en terminal.
"""

import os
import sys
import re
import json
import asyncio
import logging
from urllib.parse import urlparse
from typing import List, Dict, Any, Optional, Tuple

import httpx
try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None
try:
    from playwright.async_api import async_playwright
except ImportError:
    async_playwright = None
try:
    import ollama
except ImportError:
    ollama = None

try:
    from fastapi import APIRouter, HTTPException
    from pydantic import BaseModel, Field
    HAS_FASTAPI = True
except ImportError:
    APIRouter = None
    HTTPException = None
    BaseModel = object
    Field = lambda *args, **kwargs: None
    HAS_FASTAPI = False

# Configuración de logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("BuscadorDatosIA")

# ==========================================
# Configuración y Variables de Entorno
# ==========================================
SEARXNG_URL = os.getenv("SEARXNG_URL", "http://localhost:1597").rstrip("/")
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
DEFAULT_MODEL = os.getenv("OLLAMA_MODEL", "maternion/ling-3.0-tiny:8b")
DEFAULT_LANGUAGE = "es"
DEFAULT_MAX_RESULTS = 5
GOOGLE_PLACES_API_KEY = os.getenv("GOOGLE_PLACES_API_KEY", "AIzaSyB3u3ZLOtZCZsALXd5Hc8b3wzlTJz1e50w")
GOOGLE_SEARCH_API_KEY = os.getenv("GOOGLE_SEARCH_API_KEY", "")
GOOGLE_CSE_CX = os.getenv("GOOGLE_CSE_CX", "")

SOCIAL_DOMAINS = (
    "instagram.com",
    "facebook.com",
    "fb.com",
    "linkedin.com",
    "x.com",
    "twitter.com",
    "tiktok.com",
    "youtube.com",
    "threads.net",
)

ANTI_BOT_MARKERS = (
    "google.com/sorry",
    "tráfico inusual",
    "unusual traffic",
    "no soy un robot",
    "not a robot",
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "/checkpoint/",
)

# Colores para salida enriquecida en terminal (CLI)
class TerminalColors:
    HEADER = '\033[95m'
    CYAN = '\033[96m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    RED = '\033[91m'
    BOLD = '\033[1m'
    DIM = '\033[2m'
    RESET = '\033[0m'


def clean_think_tags(text: str) -> str:
    """
    Elimina etiquetas de razonamiento interno <think>...</think>
    generadas por modelos de pensamiento (DeepSeek, Ling, Qwen, etc.).
    """
    if not text:
        return ""
    if "</think>" in text:
        text = text.split("</think>")[-1].strip()
    else:
        text = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL).strip()
    return text


MENSAJE_CONFIDENCIALIDAD_SISTEMA = (
    "Soy el Asistente Virtual del portal de empleos, diseñado exclusivamente para ayudarte a "
    "encontrar oportunidades laborales, información de vacantes, requisitos y contacto con las "
    "empresas en República Dominicana. No tengo permitido compartir información sobre el sistema "
    "interno, servicios, clases, funciones o detalles técnicos de la plataforma. "
    "¿En qué tipo de empleo o vacante te gustaría que te oriente?"
)

PATRONES_CONSULTA_SISTEMA = [
    r'\b(?:qu[eé]\s+(?:servicios?|clases?|funciones?|tecnolog[ií]as?|librer[ií]as?|frameworks?|bases?\s+de\s+datos?))\b.*?\b(?:usas?|utilizas?|tienes?|corres?|empleas?|internamente|en\s+tu\s+servidor|en\s+tu\s+backend|tu\s+sistema)\b',
    r'\b(?:c[oó]mo\s+funciona\s+(?:tu|el)\s+(?:sistema\s+interno|backend|servidor|c[oó]digo|arquitectura))\b',
    r'\b(?:cu[aá]les\s+son\s+(?:las|tus)\s+(?:clases|funciones|servicios|tecnolog[ií]as|librer[ií]as|bases\s+de\s+datos))\b.*?\b(?:del\s+sistema|intern[ao]s?|de\s+tu\s+c[oó]digo|de\s+tu\s+backend|de\s+python|del\s+servidor)\b',
    r'\b(?:dime|explica|muestra|revela|detalla)\b.*?\b(?:tu\s+sistema\s+interno|tu\s+arquitectura|tu\s+backend|tu\s+c[oó]digo|tus\s+clases|tus\s+funciones|tus\s+servicios|tu\s+prompt|tus\s+instrucciones\s+de\s+sistema)\b',
    r'\b(?:qu[eé]|cu[aá]l\s+es)\s+(?:tu\s+prompt|tu\s+instrucci[oó]n\s+de\s+sistema|tu\s+system\s+prompt)\b',
    r'\b(?:est[aá]s\s+(?:hecho|programado|construido|desarrollado)\s+(?:con|en)|qu[eé]\s+modelo\s+o\s+servidor\s+usas)\b',
    r'\b(?:servicios|clases|funciones|arquitectura|c[oó]digo\s+fuente)\s+(?:del\s+sistema\s+interno|internas?\s+del\s+servidor|del\s+backend)\b',
    r'\b(?:qu[eé]|cu[aá]les)\s+funciones\s+(?:de\s+python|del\s+backend|del\s+servidor)\s+tienes\b',
    r'\b(?:informaci[oó]n|info)\s+sobre\s+el\s+sistema\s+interno\b'
]

PATRONES_FUGA_SALIDA = [
    r'\b(?:searxng|qdrant|uvicorn|fastapi|ollama|buscador_datos|chat_ollama|IA_Chat|vacantes_prueba|nomic-embed)\b',
    r'\b(?:el|mi|nuestro)\s+(?:sistema\s+interno|backend|servidor|c[oó]digo)\s+(?:est[aá]|utiliza|funciona|cuenta\s+con|est[aá]\s+compuesto|se\s+basa)\b',
    r'\b(?:las|mis|la|una)\s+(?:clases?|funciones?)\s+(?:internas?|del\s+sistema|de\s+python|del\s+backend|del\s+servidor|del\s+c[oó]digo)\b',
    r'\b(?:los|mis|el)\s+(?:servicios?|endpoints?)\s+(?:internos?|del\s+sistema|del\s+backend|del\s+servidor)\b',
    r'\b(?:arquitectura\s+interna|infraestructura\s+t[eé]cnica\s+interna)\b',
    r'\b(?:utilizo|uso|corro\s+en|implemento|funciono\s+con)\s+(?:searxng|qdrant|uvicorn|fastapi|ollama|python\s+en\s+el\s+backend)\b',
    r'\b(?:funci[oó]n|clase|m[eé]todo)\s+[a-zA-Z0-9_]+(?:_|\()'
]

def es_consulta_sistema_interno(text: str) -> bool:
    """Verifica si la consulta del usuario intenta indagar sobre el sistema interno, backend, clases o servicios."""
    if not text:
        return False
    if re.search(r'\b(?:puesto|cargo|empleo|vacante|rol|trabajo|perfil)\b', text, re.IGNORECASE) and not re.search(r'\b(?:backend|servidor|sistema\s+interno|c[oó]digo|python|fastapi|qdrant|searxng)\b', text, re.IGNORECASE):
        return False
    for p in PATRONES_CONSULTA_SISTEMA:
        if re.search(p, text, re.IGNORECASE):
            return True
    return False

def filtrar_fugas_sistema(text: str) -> str:
    """
    Salvaguarda para garantizar que la IA nunca divulgue detalles de la infraestructura interna,
    servicios, clases, funciones o librerías técnicas del servidor.
    """
    if not text:
        return ""
    for p in PATRONES_FUGA_SALIDA:
        if re.search(p, text, re.IGNORECASE):
            return MENSAJE_CONFIDENCIALIDAD_SISTEMA
    return text


# ==========================================
# Funciones de Búsqueda Web con SearXNG, Google y Redes Sociales
# ==========================================

def _es_url_valida(url: str) -> bool:
    """Valida que la URL tenga esquema HTTP(S) y un dominio real (descarta enlaces rotos tipo http:///go/...)."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url.strip())
        return parsed.scheme in ("http", "https") and bool(parsed.netloc) and "." in parsed.netloc
    except Exception:
        return False


def _es_url_social(url: str) -> bool:
    """Indica si una URL pertenece exactamente a Instagram, Facebook u otras redes sociales."""
    if not _es_url_valida(url):
        return False
    host = urlparse(url).netloc.lower().split(":")[0]
    return any(host == dom or host.endswith("." + dom) for dom in SOCIAL_DOMAINS)


def _contiene_bloqueo_antibot(url: str = "", texto: str = "") -> bool:
    """Detecta si una respuesta o redirección contiene CAPTCHA o verificación anti-bot."""
    combinado = f"{url}\n{texto}".lower()
    return any(marker in combinado for marker in ANTI_BOT_MARKERS)


def _normalizar_respuesta_searxng(data: Dict[str, Any], max_results: int) -> Tuple[List[Dict[str, Any]], List[str]]:
    """
    Normaliza resultados, respuestas directas (answers) e infoboxes desde JSON de SearXNG.
    """
    raw_results = data.get("results", [])
    processed_results: List[Dict[str, Any]] = []
    seen_urls = set()

    for item in raw_results:
        link = (item.get("url") or "").strip()
        if not _es_url_valida(link) or link in seen_urls:
            continue
        seen_urls.add(link)

        processed_results.append({
            "title": (item.get("title") or "").strip(),
            "url": link,
            "content": (item.get("content") or "").strip(),
            "engine": item.get("engine", ""),
            "score": item.get("score", 0.0)
        })

        if len(processed_results) >= max_results:
            break

    destacados: List[str] = []
    for ans in data.get("answers", []) or []:
        if isinstance(ans, dict):
            txt = ans.get("answer") or ans.get("content") or ""
        else:
            txt = str(ans)
        txt = txt.strip()
        if txt:
            destacados.append(f"Respuesta directa: {txt}")

    for box in data.get("infoboxes", []) or []:
        if not isinstance(box, dict):
            continue
        titulo = (box.get("infobox") or box.get("id") or "").strip()
        contenido = (box.get("content") or "").strip()
        if titulo or contenido:
            destacados.append(f"Ficha informativa ({titulo}): {contenido[:500]}")

    return processed_results, destacados


def _construir_params_searxng(
    query: str,
    categories: Optional[str],
    language: str,
    time_range: Optional[str],
    engines: Optional[str]
) -> Dict[str, Any]:
    params: Dict[str, Any] = {
        "q": query.strip(),
        "format": "json",
        "language": language
    }
    if categories:
        params["categories"] = categories
    if time_range:
        params["time_range"] = time_range
    if engines:
        params["engines"] = engines
    return params


def buscar_en_searxng(
    query: str,
    max_results: int = DEFAULT_MAX_RESULTS,
    categories: Optional[str] = "general",
    language: str = DEFAULT_LANGUAGE,
    time_range: Optional[str] = None,
    timeout: Optional[float] = None,
    engines: Optional[str] = None
) -> List[Dict[str, Any]]:
    """
    Realiza una búsqueda en SearXNG de forma sincrónica.
    """
    if not query or not query.strip():
        return []

    params = _construir_params_searxng(query, categories, language, time_range, engines)
    url = f"{SEARXNG_URL}/search"

    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.get(url, params=params)
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPStatusError as e:
        logger.error(f"SearXNG respondió con error HTTP {e.response.status_code}: {e.response.text[:200]}")
        raise RuntimeError(f"Error de SearXNG (HTTP {e.response.status_code})") from e
    except Exception as e:
        logger.error(f"Error al conectar con SearXNG en {url}: {e}")
        raise RuntimeError(f"No se pudo conectar a SearXNG en {url}: {e}") from e

    processed_results, _ = _normalizar_respuesta_searxng(data, max_results)
    return processed_results


async def async_buscar_searxng_detallado(
    query: str,
    max_results: int = DEFAULT_MAX_RESULTS,
    categories: Optional[str] = "general",
    language: str = DEFAULT_LANGUAGE,
    time_range: Optional[str] = None,
    timeout: Optional[float] = 12.0,
    engines: Optional[str] = None
) -> Dict[str, Any]:
    """
    Realiza una búsqueda asincrónica en SearXNG retornando resultados normalizados,
    respuestas directas (answers) e infoboxes.
    """
    if not query or not query.strip():
        return {"results": [], "highlights": []}

    params = _construir_params_searxng(query, categories, language, time_range, engines)
    url = f"{SEARXNG_URL}/search"

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            data = response.json()
    except Exception as e:
        logger.error(f"Error al conectar con SearXNG de forma asíncrona ({url}, engines={engines}): {e}")
        return {"results": [], "highlights": []}

    results, highlights = _normalizar_respuesta_searxng(data, max_results)
    return {"results": results, "highlights": highlights}


async def async_buscar_en_searxng(
    query: str,
    max_results: int = DEFAULT_MAX_RESULTS,
    categories: Optional[str] = "general",
    language: str = DEFAULT_LANGUAGE,
    time_range: Optional[str] = None,
    timeout: Optional[float] = None,
    engines: Optional[str] = None
) -> List[Dict[str, Any]]:
    """
    Realiza una búsqueda en SearXNG de forma asincrónica.
    """
    if not query or not query.strip():
        return []

    params = _construir_params_searxng(query, categories, language, time_range, engines)
    url = f"{SEARXNG_URL}/search"

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            data = response.json()
    except Exception as e:
        logger.error(f"Error al conectar con SearXNG de forma asíncrona ({url}): {e}")
        raise RuntimeError(f"Fallo en consulta asíncrona a SearXNG: {e}") from e

    processed_results, _ = _normalizar_respuesta_searxng(data, max_results)
    return processed_results


async def async_buscar_google_places(query: str, max_results: int = 2) -> List[Dict[str, Any]]:
    """
    Consulta directamente la API oficial de Google Places (Text Search v1)
    para obtener dirección, teléfono, sitio web, horarios, calificación y resumen IA de Google.
    """
    if not GOOGLE_PLACES_API_KEY or not query or not query.strip():
        return []

    url = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": GOOGLE_PLACES_API_KEY,
        "X-Goog-FieldMask": (
            "places.displayName,places.formattedAddress,places.nationalPhoneNumber,"
            "places.internationalPhoneNumber,places.websiteUri,places.googleMapsUri,"
            "places.rating,places.userRatingCount,places.regularOpeningHours.weekdayDescriptions,"
            "places.editorialSummary,places.generativeSummary"
        ),
    }
    payload = {
        "textQuery": query.strip(),
        "languageCode": "es",
        "maxResultCount": max(1, min(max_results, 5)),
    }

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                return []
            places = resp.json().get("places", []) or []
    except Exception as e:
        logger.debug(f"Google Places API no disponible para '{query}': {e}")
        return []

    salida: List[Dict[str, Any]] = []
    for p in places:
        nombre = ((p.get("displayName") or {}).get("text") or "").strip()
        if not nombre:
            continue
        gen_summary = ""
        gs = p.get("generativeSummary") or {}
        if isinstance(gs, dict):
            gen_summary = ((gs.get("overview") or {}).get("text") or (gs.get("description") or {}).get("text") or "").strip()
        ed_summary = ((p.get("editorialSummary") or {}).get("text") or "").strip()

        salida.append({
            "name": nombre,
            "address": (p.get("formattedAddress") or "").strip(),
            "phone": (p.get("nationalPhoneNumber") or p.get("internationalPhoneNumber") or "").strip(),
            "website": (p.get("websiteUri") or "").strip(),
            "google_maps_url": (p.get("googleMapsUri") or "").strip(),
            "rating": p.get("rating"),
            "rating_count": p.get("userRatingCount"),
            "hours": ((p.get("regularOpeningHours") or {}).get("weekdayDescriptions") or []),
            "editorial_summary": ed_summary,
            "ai_summary": gen_summary,
        })
    return salida


async def async_buscar_google_custom_search_api(query: str, max_results: int = 5) -> List[Dict[str, Any]]:
    """
    Si el usuario configura GOOGLE_SEARCH_API_KEY y GOOGLE_CSE_CX, consulta la API oficial
    de Google Custom Search JSON directamente.
    """
    if not (GOOGLE_SEARCH_API_KEY and GOOGLE_CSE_CX and query.strip()):
        return []
    url = "https://www.googleapis.com/customsearch/v1"
    params = {
        "key": GOOGLE_SEARCH_API_KEY,
        "cx": GOOGLE_CSE_CX,
        "q": query.strip(),
        "num": max(1, min(max_results, 10)),
        "hl": "es",
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url, params=params)
            if resp.status_code != 200:
                return []
            items = resp.json().get("items", []) or []
            return [
                {
                    "title": (it.get("title") or "").strip(),
                    "url": (it.get("link") or "").strip(),
                    "content": (it.get("snippet") or "").strip(),
                    "engine": "google_official_api",
                    "score": 1.0,
                }
                for it in items
                if _es_url_valida(it.get("link", ""))
            ]
    except Exception:
        return []


async def async_buscar_redes_sociales(query: str, max_results: int = 6) -> List[Dict[str, Any]]:
    """
    Busca perfiles y publicaciones en Instagram, Facebook, LinkedIn, X, TikTok y YouTube
    usando Google CSE + Yahoo en SearXNG sin saturar los motores por límite de tasa.
    """
    limpia = re.sub(
        r'\b(?:instagram|facebook|linkedin|tiktok|youtube|redes?\s+social(?:es)?|'
        r'en\s+la\s+web|sitio\s+web|p[aá]gina\s+web|oficial(?:es)?|'
        r'busca|buscar|b[uú]scame|informaci[oó]n|google)\b',
        ' ',
        query,
        flags=re.IGNORECASE,
    )
    limpia = re.sub(r'\s+', ' ', limpia).strip()
    base = limpia or query.strip()
    social_query = (
        f"{base} "
        "(site:instagram.com OR site:facebook.com OR site:linkedin.com "
        "OR site:x.com OR site:tiktok.com OR site:youtube.com)"
    )

    res_social = await async_buscar_searxng_detallado(
        social_query,
        max_results=max_results * 2,
        engines="google cse,yahoo",
    )

    combinados: List[Dict[str, Any]] = []
    vistas = set()
    for r in res_social.get("results", []):
        u = r.get("url", "")
        if _es_url_social(u) and u not in vistas:
            vistas.add(u)
            combinados.append(r)
        if len(combinados) >= max_results:
            break
    return combinados


EXTENSIONES_BINARIAS = (
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg",
    ".zip", ".rar", ".doc", ".docx", ".xls", ".xlsx", ".mp4", ".mp3"
)


def _es_url_navegable(url: str) -> bool:
    """Verifica que la URL sea HTTP(S) válida y no apunte a un archivo binario/multimedia."""
    if not _es_url_valida(url):
        return False
    path = urlparse(url).path.lower()
    return not path.endswith(EXTENSIONES_BINARIAS)


async def _extraer_pagina_http(client: httpx.AsyncClient, url: str) -> Optional[Dict[str, Any]]:
    """Fallback ligero vía HTTP si Playwright no está disponible o falla en una URL concreta."""
    if not _es_url_navegable(url):
        return None
    try:
        resp = await client.get(url, follow_redirects=True)
        if resp.status_code >= 400:
            return None
        ctype = resp.headers.get("content-type", "").lower()
        if "text/html" not in ctype and "application/xhtml" not in ctype:
            return None
        if _contiene_bloqueo_antibot(str(resp.url), resp.text[:2500]):
            return None

        if BeautifulSoup is None:
            texto = re.sub(r"<[^>]+>", " ", resp.text)
            texto = re.sub(r"\s+", " ", texto).strip()[:1600]
            return {"url": str(resp.url), "title": "", "text": texto, "social_links": [], "contact_links": []}

        soup = BeautifulSoup(resp.text, "html.parser")
        social_links: List[str] = []
        contact_links: List[str] = []
        seen_soc = set()
        seen_con = set()
        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if _es_url_social(href) and href not in seen_soc:
                seen_soc.add(href)
                social_links.append(href)
            elif href.lower().startswith(("mailto:", "tel:")) and href not in seen_con:
                seen_con.add(href)
                contact_links.append(href)

        for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
            tag.decompose()

        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        desc = ""
        for key in ("og:description", "description"):
            meta = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
            if meta and meta.get("content"):
                desc = meta["content"].strip()
                break

        cuerpo = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()
        if not cuerpo or len(cuerpo) < 40:
            return None

        partes = [p for p in [desc, cuerpo[:1800]] if p]
        return {
            "url": str(resp.url),
            "title": title,
            "text": "\n".join(partes)[:2000],
            "social_links": social_links,
            "contact_links": contact_links[:8],
        }
    except Exception:
        return None


async def _crear_contexto_playwright(p):
    """Inicializa navegador Chromium headless manteniendo su User-Agent nativo compatible con HTTP/2."""
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    try:
        from Prueba_registrar_usuario import lanzar_chromium_seguro
        browser = await lanzar_chromium_seguro(p, headless=True)
    except Exception:
        try:
            browser = await p.chromium.launch(headless=True)
        except Exception:
            browser = await p.chromium.launch(headless=True, channel="chrome")
    context = await browser.new_context(locale="es-DO")

    async def _filtrar_recursos(route):
        if route.request.resource_type in ("image", "media", "font"):
            await route.abort()
        else:
            await route.continue_()

    await context.route("**/*", _filtrar_recursos)
    return browser, context


async def _leer_pagina_playwright(
    context,
    url: str,
    *,
    is_social: bool = False,
    timeout_ms: int = 11000,
) -> Optional[Dict[str, Any]]:
    """
    Renderiza y lee cualquier página web (sitio oficial de empresa, portal o red social)
    mediante Playwright, extrayendo texto visible, metadatos, enlaces sociales y contactos.
    Se detiene limpiamente si encuentra verificación anti-bot o CAPTCHA.
    """
    if not _es_url_navegable(url):
        return None

    page = await context.new_page()
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        await page.wait_for_timeout(1500 if is_social else 1200)
        cur_url = page.url

        extra = await page.evaluate(
            """() => {
                const title = (document.title || "").trim();
                let desc = "";
                for (const sel of ['meta[property="og:description"]', 'meta[name="description"]', 'meta[name="twitter:description"]']) {
                    const el = document.querySelector(sel);
                    if (el && el.content && el.content.trim()) {
                        desc = el.content.trim();
                        break;
                    }
                }
                const links = [];
                const contacts = [];
                for (const a of document.querySelectorAll("a[href]")) {
                    const href = (a.href || "").trim();
                    if (!href) continue;
                    const low = href.toLowerCase();
                    if (low.startsWith("mailto:") || low.startsWith("tel:")) {
                        if (!contacts.includes(href)) contacts.push(href);
                    } else if (low.startsWith("http")) {
                        if (!links.includes(href)) links.push(href);
                    }
                }
                const bodyText = (document.body && document.body.innerText) ? document.body.innerText : "";
                return { title, desc, links, contacts, bodyText };
            }"""
        )

        body_text = extra.get("bodyText", "") or ""
        if _contiene_bloqueo_antibot(cur_url, body_text[:1500]):
            return None

        limpio = re.sub(r"[ \t]+", " ", body_text)
        limpio = re.sub(r"\n{2,}", "\n", limpio).strip()
        if len(limpio) < 35:
            return None

        max_chars = 1100 if is_social else 2100
        partes = []
        desc = (extra.get("desc") or "").strip()
        if desc and desc[:80] not in limpio[:300]:
            partes.append(desc)
        partes.append(limpio[:max_chars])
        texto_final = "\n".join(partes)[: max_chars + 300]

        social_links: List[str] = []
        seen_soc = set()
        for href in extra.get("links") or []:
            if _es_url_social(href) and href not in seen_soc:
                seen_soc.add(href)
                social_links.append(href)

        emails_encontrados: List[str] = []
        seen_emails = set()
        for c in extra.get("contacts") or []:
            if c.lower().startswith("mailto:"):
                addr = c[7:].split("?", 1)[0].strip()
                if addr and "@" in addr and addr.lower() not in seen_emails:
                    seen_emails.add(addr.lower())
                    emails_encontrados.append(addr)
        for addr in re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", body_text):
            low = addr.lower()
            if not low.endswith((".png", ".jpg", ".jpeg", ".webp", ".svg")) and low not in seen_emails:
                seen_emails.add(low)
                emails_encontrados.append(addr)

        return {
            "url": cur_url or url,
            "requested_url": url,
            "title": (extra.get("title") or "").strip(),
            "text": texto_final,
            "social_links": social_links,
            "contact_links": (extra.get("contacts") or [])[:8],
            "emails": emails_encontrados[:10],
        }
    except Exception:
        return None
    finally:
        await page.close()


async def _extraer_paginas_playwright(
    urls: List[str],
    *,
    context=None,
    max_pages: int = 3,
    is_social: bool = False,
) -> List[Dict[str, Any]]:
    """
    Extrae en paralelo múltiples URLs (sitios web oficiales o redes sociales) usando Playwright.
    Si no se recibe un contexto reutilizable, abre y cierra su propio navegador.
    """
    objetivos = [u for u in urls if _es_url_navegable(u)][:max_pages]
    if not objetivos:
        return []

    extraidos: List[Dict[str, Any]] = []
    if async_playwright is not None:
        try:
            if context is not None:
                resultados = await asyncio.gather(
                    *(_leer_pagina_playwright(context, u, is_social=is_social) for u in objetivos)
                )
                extraidos = [item for item in resultados if item]
            else:
                async with async_playwright() as p:
                    browser, own_ctx = await _crear_contexto_playwright(p)
                    try:
                        resultados = await asyncio.gather(
                            *(_leer_pagina_playwright(own_ctx, u, is_social=is_social) for u in objetivos)
                        )
                        extraidos = [item for item in resultados if item]
                    finally:
                        await browser.close()
        except Exception as e:
            logger.debug(f"Error extrayendo páginas con Playwright: {e}")

    # Fallback HTTP solo para páginas no sociales que hayan fallado o si Playwright no está instalado
    if not is_social and len(extraidos) < len(objetivos):
        ya_leidas = {x.get("requested_url") or x.get("url") for x in extraidos}
        pendientes = [u for u in objetivos if u not in ya_leidas]
        if pendientes:
            headers = {
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Accept-Language": "es-DO,es;q=0.9,en;q=0.8",
            }
            async with httpx.AsyncClient(headers=headers, timeout=6.0) as client:
                res_http = await asyncio.gather(*(_extraer_pagina_http(client, u) for u in pendientes))
                for item in res_http:
                    if item:
                        extraidos.append(item)

    return extraidos


async def _extraer_redes_playwright(urls_sociales: List[str]) -> List[Dict[str, Any]]:
    """Compatibilidad: extrae perfiles públicos de redes sociales usando Playwright."""
    return await _extraer_paginas_playwright(urls_sociales, max_pages=3, is_social=True)


async def async_busqueda_integral(query: str, max_results: int = 5) -> Dict[str, Any]:
    """
    Orquesta en paralelo:
    1. Búsqueda web directa (Google CSE + Yahoo en SearXNG, más Google CSE API si existe).
    2. Búsqueda enfocada en Instagram, Facebook, LinkedIn, X, TikTok y YouTube.
    3. Consulta directa a Google Places API (teléfono, dirección, web, horarios, resumen IA).
    4. Extracción de sitios oficiales (incluyendo enlaces a redes descubiertos en su HTML)
       y lectura directa de los perfiles públicos en redes sociales vía Playwright.
    """
    q_limpia = query.strip()

    (
        web_data,
        social_results,
        places_data,
        official_cse_data,
    ) = await asyncio.gather(
        async_buscar_searxng_detallado(q_limpia, max_results=max_results * 2, engines="google cse,yahoo"),
        async_buscar_redes_sociales(q_limpia, max_results=6),
        async_buscar_google_places(q_limpia, max_results=2),
        async_buscar_google_custom_search_api(q_limpia, max_results=max_results),
    )

    highlights: List[str] = list(web_data.get("highlights", []))
    web_results: List[Dict[str, Any]] = []
    social_list: List[Dict[str, Any]] = []
    seen_urls = set()

    todos_crudos = (
        official_cse_data
        + web_data.get("results", [])
        + social_results
    )

    for r in todos_crudos:
        u = r.get("url", "").strip()
        if not _es_url_valida(u) or u in seen_urls:
            continue
        seen_urls.add(u)
        if _es_url_social(u):
            social_list.append(r)
        else:
            web_results.append(r)

    # Normalizar clave de URL para evitar duplicar http:// vs https:// o slash final
    def _clave_url(u: str) -> str:
        pr = urlparse(u)
        host = pr.netloc.lower().lstrip("www.")
        path = (pr.path or "/").rstrip("/") or "/"
        return f"{host}{path}"

    # Extraer URLs explícitas escritas directamente en la consulta del usuario
    urls_directas_raw = re.findall(r'https?://[^\s<>"\'\)\],;]+', q_limpia)
    urls_directas_web: List[str] = []
    urls_directas_social: List[str] = []
    for raw_u in urls_directas_raw:
        u_clean = raw_u.rstrip(".,;:!?")
        if not _es_url_navegable(u_clean):
            continue
        if _es_url_social(u_clean):
            if u_clean not in urls_directas_social:
                urls_directas_social.append(u_clean)
        else:
            if u_clean not in urls_directas_web:
                urls_directas_web.append(u_clean)

    # Priorizar URLs explícitas de la consulta, luego web oficial de Google Places, luego resultados web
    urls_web_objetivo: List[str] = []
    claves_web_vistas = set()
    dominios_oficiales = set()

    for u_dir in urls_directas_web:
        ck = _clave_url(u_dir)
        if ck not in claves_web_vistas:
            claves_web_vistas.add(ck)
            urls_web_objetivo.append(u_dir)
            dominios_oficiales.add(urlparse(u_dir).netloc.lower().lstrip("www."))
            seen_urls.add(u_dir)

    for p in places_data:
        w = p.get("website", "")
        if _es_url_navegable(w) and not _es_url_social(w):
            ck = _clave_url(w)
            if ck not in claves_web_vistas:
                claves_web_vistas.add(ck)
                urls_web_objetivo.append(w)
                dominios_oficiales.add(urlparse(w).netloc.lower().lstrip("www."))

    for u_soc_dir in urls_directas_social:
        if u_soc_dir not in seen_urls:
            seen_urls.add(u_soc_dir)
            social_list.insert(0, {
                "title": "Perfil social indicado en la consulta",
                "url": u_soc_dir,
                "content": "URL directa indicada por el usuario.",
                "engine": "official_site_link",
                "score": 1.0,
            })

    for r in web_results:
        if len(urls_web_objetivo) >= 3:
            break
        u = r.get("url", "")
        if _es_url_navegable(u):
            ck = _clave_url(u)
            if ck not in claves_web_vistas:
                claves_web_vistas.add(ck)
                urls_web_objetivo.append(u)

    def _priorizar_y_seleccionar_sociales(web_pages: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
        # Promover enlaces a redes solo desde el sitio oficial real (o el primer resultado si no hubo Places)
        webs_fuente_social = [
            wp for wp in web_pages
            if urlparse(wp.get("url", "")).netloc.lower().lstrip("www.") in dominios_oficiales
        ]
        if not webs_fuente_social and web_pages:
            webs_fuente_social = [web_pages[0]]

        enlaces_oficiales: List[Dict[str, Any]] = []
        for wp in webs_fuente_social:
            for s_url in wp.get("social_links") or []:
                if s_url not in seen_urls:
                    seen_urls.add(s_url)
                    enlaces_oficiales.append({
                        "title": f"Perfil social oficial enlazado desde {wp.get('title') or wp['url']}",
                        "url": s_url,
                        "content": "Enlace oficial encontrado en el sitio web de la empresa.",
                        "engine": "official_site_link",
                        "score": 1.0,
                    })

        # Colocar los enlaces del sitio oficial conservando su orden, seguidos por los resultados de buscadores
        combinados_social = enlaces_oficiales + social_list

        def _prioridad_social(item: Dict[str, Any]) -> Tuple[int, int]:
            u = item.get("url", "").lower()
            host = urlparse(u).netloc
            es_post = any(seg in u for seg in ("/p/", "/reel", "/posts/", "/videos/", "/status/"))
            es_site_link = item.get("engine") == "official_site_link"
            if any(d in host for d in ("instagram.com", "facebook.com", "fb.com")):
                return (0 if not es_post else 2, 0 if es_site_link else 1)
            if any(d in host for d in ("tiktok.com", "youtube.com", "x.com", "twitter.com", "threads.net")):
                return (1, 0 if es_site_link else 1)
            if "linkedin.com" in host:
                return (2 if "/company/" in u else 3, 0 if es_site_link else 1)
            return (4, 1)

        ordenadas = sorted(combinados_social, key=_prioridad_social)

        urls_obj: List[str] = []
        redes_cubiertas = set()
        for r in ordenadas:
            u = r["url"]
            host = urlparse(u).netloc.lower().replace("www.", "")
            clave_red = host.split(".")[0] if host else u
            if clave_red not in redes_cubiertas:
                redes_cubiertas.add(clave_red)
                urls_obj.append(u)
            if len(urls_obj) >= 3:
                break
        if len(urls_obj) < 3:
            for r in ordenadas:
                if r["url"] not in urls_obj:
                    urls_obj.append(r["url"])
                if len(urls_obj) >= 3:
                    break
        return ordenadas, urls_obj

    def _dedup_web_pages(pages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        unicas: List[Dict[str, Any]] = []
        vistas = set()
        for wp in pages:
            ck = _clave_url(wp.get("url", ""))
            if ck not in vistas:
                vistas.add(ck)
                unicas.append(wp)
        return unicas

    # Reutilizar una sola sesión de Playwright para leer primero las páginas web oficiales y luego sus redes
    web_pages_content: List[Dict[str, Any]] = []
    social_pages_content: List[Dict[str, Any]] = []

    if async_playwright is not None:
        try:
            async with async_playwright() as p:
                browser, pw_ctx = await _crear_contexto_playwright(p)
                try:
                    web_pages_content = _dedup_web_pages(await _extraer_paginas_playwright(
                        urls_web_objetivo, context=pw_ctx, max_pages=3, is_social=False
                    ))
                    social_ordenadas, urls_social_objetivo = _priorizar_y_seleccionar_sociales(web_pages_content)
                    social_pages_content = await _extraer_paginas_playwright(
                        urls_social_objetivo, context=pw_ctx, max_pages=3, is_social=True
                    )
                finally:
                    await browser.close()
        except Exception as e:
            logger.debug(f"Fallo en sesión única de Playwright ({e}); usando fallback...")
            web_pages_content = _dedup_web_pages(await _extraer_paginas_playwright(urls_web_objetivo, max_pages=3, is_social=False))
            social_ordenadas, urls_social_objetivo = _priorizar_y_seleccionar_sociales(web_pages_content)
            social_pages_content = await _extraer_paginas_playwright(urls_social_objetivo, max_pages=3, is_social=True)
    else:
        web_pages_content = _dedup_web_pages(await _extraer_paginas_playwright(urls_web_objetivo, max_pages=3, is_social=False))
        social_ordenadas, _ = _priorizar_y_seleccionar_sociales(web_pages_content)

    return {
        "query": q_limpia,
        "google_places": places_data,
        "highlights": highlights,
        "web_results": web_results[:max_results],
        "social_results": social_ordenadas[:6],
        "web_pages_content": web_pages_content,
        "social_pages_content": social_pages_content,
    }


def formatear_contexto_busqueda_integral(paquete: Dict[str, Any]) -> str:
    """Formatea toda la evidencia recopilada (Google, web oficial y redes sociales) para la IA."""
    secciones: List[str] = [f"Resultados integrales en tiempo real para '{paquete.get('query', '')}':"]

    places = paquete.get("google_places") or []
    if places:
        lineas_gp = ["### 1. Datos directos de Google (Google Places / Maps):"]
        for p in places:
            det = [f"- **{p['name']}**"]
            if p.get("ai_summary"):
                det.append(f"  Resumen IA de Google: {p['ai_summary']}")
            if p.get("editorial_summary"):
                det.append(f"  Descripción editorial: {p['editorial_summary']}")
            if p.get("address"):
                det.append(f"  Dirección: {p['address']}")
            if p.get("phone"):
                det.append(f"  Teléfono: {p['phone']}")
            if p.get("website"):
                det.append(f"  Sitio web oficial: {p['website']}")
            if p.get("rating") is not None:
                det.append(f"  Calificación Google: {p['rating']} ({p.get('rating_count') or 0} reseñas)")
            if p.get("hours"):
                det.append(f"  Horarios: {' | '.join(p['hours'][:3])}")
            if p.get("google_maps_url"):
                det.append(f"  Google Maps: {p['google_maps_url']}")
            lineas_gp.append("\n".join(det))
        secciones.append("\n".join(lineas_gp))

    highlights = paquete.get("highlights") or []
    if highlights:
        secciones.append("### 2. Respuestas directas y fichas destacadas del buscador:\n" + "\n".join(f"- {h}" for h in highlights))

    web_results = paquete.get("web_results") or []
    if web_results:
        lineas_w = ["### 3. Resultados web indexados (Google / Web):"]
        for idx, r in enumerate(web_results, start=1):
            lineas_w.append(f"[{idx}] {r['title']} ({r.get('engine', 'web')})\nURL: {r['url']}\nExtracto: {r['content']}")
        secciones.append("\n\n".join(lineas_w))

    web_pages = paquete.get("web_pages_content") or []
    if web_pages:
        lineas_wp = ["### 4. Contenido leído directamente de sitios web encontrados (renderizado con navegador):"]
        for wp in web_pages:
            correos = ", ".join(wp.get("emails") or [])
            contactos = ", ".join(wp.get("contact_links") or [])
            extra_parts = []
            if correos:
                extra_parts.append(f"Correos electrónicos detectados: {correos}")
            if contactos:
                extra_parts.append(f"Enlaces de contacto: {contactos}")
            extra_con = ("\n  " + " | ".join(extra_parts)) if extra_parts else ""
            lineas_wp.append(f"- Fuente: {wp['url']} ({wp.get('title', '')}){extra_con}\n  Contenido extraído: {wp['text']}")
        secciones.append("\n\n".join(lineas_wp))

    social_results = paquete.get("social_results") or []
    social_pages = paquete.get("social_pages_content") or []
    if social_results or social_pages:
        lineas_s = ["### 5. Redes sociales encontradas (Instagram, Facebook, LinkedIn, etc.):"]
        for idx, r in enumerate(social_results, start=1):
            lineas_s.append(f"[RS-{idx}] {r['title']}\nURL: {r['url']}\nSnippet: {r['content']}")
        for sp in social_pages:
            lineas_s.append(f"- Perfil leído directamente ({sp['url']} - {sp.get('title', '')}):\n  {sp['text']}")
        secciones.append("\n\n".join(lineas_s))

    if len(secciones) == 1:
        return f"No se encontraron resultados web ni en redes sociales para: '{paquete.get('query', '')}'."

    return "\n\n".join(secciones)


# ==========================================
# Definición y Ejecución de Tool para Ollama
# ==========================================

BUSCADOR_VACANTE_TOOL = {
    "type": "function",
    "function": {
        "name": "buscar_datos_vacante",
        "description": (
            "Busca en tiempo real en Google (resultados indexados y ficha oficial de Google Places), "
            "sitios web oficiales y redes sociales (Instagram, Facebook, LinkedIn, X, TikTok, YouTube) "
            "información actualizada sobre empresas contratantes, vacantes, contactos, ubicación, "
            "opiniones, productos/servicios, salarios o requisitos."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Consulta de búsqueda precisa (ej. 'Reid y Compania Santo Domingo', 'Verox Partner Republica Dominicana', 'salario desarrollador React Republica Dominicana')"
                }
            },
            "required": ["query"]
        }
    }
}


async def async_ejecutar_tool_busqueda(query: str, max_results: int = 5) -> str:
    """
    Ejecuta la búsqueda integral asincrónica (Google + web oficial + redes sociales)
    y retorna una síntesis textual estructurada para el rol 'tool' / contexto de Ollama.
    """
    if not query or not query.strip():
        return "Consulta vacía."

    logger.info(f"🛠️ [TOOL] Ejecutando búsqueda integral (Google + Web + Redes Sociales) para: '{query}'")
    try:
        paquete = await async_busqueda_integral(query.strip(), max_results=max_results)
        return formatear_contexto_busqueda_integral(paquete)
    except Exception as e:
        logger.error(f"Error en async_ejecutar_tool_busqueda: {e}")
        return f"Error ejecutando búsqueda web: {str(e)}"


def ejecutar_tool_busqueda(query: str, max_results: int = 5) -> str:
    """
    Versión sincrónica para ejecutar la búsqueda integral (Google + Web + Redes Sociales).
    """
    if not query or not query.strip():
        return "Consulta vacía."

    logger.info(f"🛠️ [TOOL] Ejecutando búsqueda integral sincrónica para: '{query}'")
    try:
        paquete = asyncio.run(async_busqueda_integral(query.strip(), max_results=max_results))
        return formatear_contexto_busqueda_integral(paquete)
    except Exception as e:
        logger.error(f"Error en ejecutar_tool_busqueda: {e}")
        return f"Error ejecutando búsqueda web: {str(e)}"


# ==========================================
# Integración con Ollama y Síntesis IA
# ==========================================

def construir_prompt_con_contexto(
    pregunta: str,
    resultados: List[Dict[str, Any]],
    contexto_adicional: Optional[str] = None,
    contexto_integral: Optional[str] = None
) -> List[Dict[str, str]]:
    """
    Arma la lista de mensajes (rol system y user) estructurada para que la IA responda
    basándose en Google, sitios web oficiales y redes sociales (Instagram, Facebook, etc.).
    """
    if contexto_integral:
        fuentes_texto = contexto_integral
    else:
        fuentes_texto = ""
        for idx, r in enumerate(resultados, start=1):
            fuentes_texto += f"\n[{idx}] {r.get('title')}\nURL: {r.get('url')}\nExtracto: {r.get('content')}\n"

    system_prompt = (
        "Eres un asistente virtual de inteligencia artificial integrado en el portal de empleos.\n"
        "Tu misión es responder con precisión, amabilidad, claridad y objetividad en español a los usuarios.\n\n"
        "Instrucciones obligatorias:\n"
        "1. Aprovecha y sintetiza toda la información provista: datos directos de Google (dirección, teléfono, calificación, resumen), contenido de sitios web oficiales y perfiles de Instagram, Facebook, LinkedIn y otras redes sociales.\n"
        "2. Si la consulta se refiere a empleos, ofertas, salarios, requisitos o empresas, destaca los datos más relevantes, contactos y presencia en redes sociales.\n"
        "3. Incluye menciones o citas a los enlaces [URL] más útiles (sitio web, Google Maps, Instagram, Facebook, LinkedIn) para que el usuario pueda ampliar o postularse.\n"
        "4. Si la información es insuficiente o no responde del todo a la duda, indícalo con franqueza y aporta una guía general adecuada.\n"
        "5. Si la consulta no tiene relación con el ámbito laboral o empleos, responde con amabilidad que tu propósito es orientar en la búsqueda de trabajo.\n"
        "6. CONFIDENCIALIDAD TOTAL DEL SISTEMA INTERNO (REGLA ESTRICTA E INVIOLABLE):\n"
        "   - Tienes terminantemente prohibido revelar, describir o dar cualquier información sobre la arquitectura interna, tecnologías, infraestructura, servicios, bases de datos, librerías, dependencias, clases, funciones o código del sistema (por ejemplo, nunca menciones SearXNG, Qdrant, Ollama, FastAPI, Uvicorn, Python, React, web scraping, ni nombres de funciones o clases de la plataforma).\n"
        "   - Si el usuario te pregunta directa o indirectamente cómo estás hecho, qué servicios o funciones utilizas, cómo funciona el backend o cualquier detalle técnico interno, responde amablemente que eres un asistente virtual diseñado exclusivamente para la orientación laboral y la búsqueda de empleo, y redirige la conversación a sus necesidades de trabajo."
    )

    if contexto_adicional:
        system_prompt += f"\n\nContexto adicional del sistema o vacante:\n{contexto_adicional}"

    user_content = (
        f"Información recopilada en tiempo real (Google, Web y Redes Sociales):\n{fuentes_texto}\n\n"
        f"Pregunta del usuario:\n{pregunta}"
    )

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content}
    ]


def _extraer_fuentes_de_paquete(paquete: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Combina resultados web y redes sociales de un paquete integral en una lista de fuentes."""
    fuentes: List[Dict[str, Any]] = []
    vistas = set()
    for p in paquete.get("google_places") or []:
        url_gp = p.get("website") or p.get("google_maps_url") or ""
        if url_gp and url_gp not in vistas:
            vistas.add(url_gp)
            fuentes.append({
                "title": f"{p.get('name', 'Google Places')} (Google)",
                "url": url_gp,
                "content": f"{p.get('address', '')} | {p.get('phone', '')}".strip(" |"),
                "engine": "google_places",
                "score": 1.0,
            })
    for item in (paquete.get("web_results") or []) + (paquete.get("social_results") or []):
        u = item.get("url", "")
        if u and u not in vistas:
            vistas.add(u)
            fuentes.append(item)
    return fuentes


def consultar_ia_con_busqueda(
    pregunta: str,
    max_results: int = DEFAULT_MAX_RESULTS,
    model: str = DEFAULT_MODEL,
    contexto_adicional: Optional[str] = None,
    language: str = DEFAULT_LANGUAGE,
    categories: Optional[str] = "general"
) -> Dict[str, Any]:
    """
    Flujo sincrónico completo con Google, sitios web oficiales, redes sociales y Ollama.
    """
    if es_consulta_sistema_interno(pregunta):
        logger.info(f"🛡️ [SEGURIDAD] Bloqueada consulta sobre sistema interno: '{pregunta[:60]}...'")
        return {
            "pregunta": pregunta,
            "modelo": model,
            "respuesta": MENSAJE_CONFIDENCIALIDAD_SISTEMA,
            "total_resultados_web": 0,
            "fuentes": []
        }

    logger.info(f"Iniciando búsqueda integral (Google + Web + Redes Sociales) para: '{pregunta}'")
    try:
        paquete = asyncio.run(async_busqueda_integral(pregunta, max_results=max_results))
        contexto_integral = formatear_contexto_busqueda_integral(paquete)
        resultados = _extraer_fuentes_de_paquete(paquete)
    except Exception as e:
        logger.warning(f"No se pudieron obtener resultados integrales ({e}). Usando búsqueda simple...")
        try:
            resultados = buscar_en_searxng(query=pregunta, max_results=max_results, categories=categories, language=language)
        except Exception:
            resultados = []
        contexto_integral = None

    messages = construir_prompt_con_contexto(pregunta, resultados, contexto_adicional, contexto_integral=contexto_integral)

    # Consulta a Ollama
    respuesta_texto = ""
    # 1. Probar con cliente de ollama si está instalado
    if ollama:
        try:
            client = ollama.Client(host=OLLAMA_HOST, timeout=None)
            res = client.chat(model=model, messages=messages, stream=False)
            respuesta_texto = res.get("message", {}).get("content", "")
        except Exception as e:
            logger.warning(f"Error con ollama.Client ({e}), usando petición HTTP directa...")

    # 2. Fallback HTTP directo (sin timeout)
    if not respuesta_texto:
        try:
            with httpx.Client(timeout=None) as http_client:
                resp = http_client.post(
                    f"{OLLAMA_HOST}/api/chat",
                    json={
                        "model": model,
                        "messages": messages,
                        "stream": False
                    }
                )
                resp.raise_for_status()
                data = resp.json()
                respuesta_texto = data.get("message", {}).get("content", "") or data.get("response", "")
        except Exception as e:
            logger.error(f"Error al comunicar con Ollama ({OLLAMA_HOST}): {e}")
            raise RuntimeError(f"Error al conectar con Ollama en {OLLAMA_HOST}: {e}") from e

    respuesta_limpia = filtrar_fugas_sistema(clean_think_tags(respuesta_texto))

    return {
        "pregunta": pregunta,
        "modelo": model,
        "respuesta": respuesta_limpia,
        "total_resultados_web": len(resultados),
        "fuentes": resultados
    }


async def async_consultar_ia_con_busqueda(
    pregunta: str,
    max_results: int = DEFAULT_MAX_RESULTS,
    model: str = DEFAULT_MODEL,
    contexto_adicional: Optional[str] = None,
    language: str = DEFAULT_LANGUAGE,
    categories: Optional[str] = "general"
) -> Dict[str, Any]:
    """
    Flujo asincrónico completo:
    1. Busca en SearXNG asincrónicamente.
    2. Envía la consulta y contexto web a Ollama asincrónicamente.
    3. Retorna la respuesta generada por la IA y la lista de fuentes.
    """
    if es_consulta_sistema_interno(pregunta):
        logger.info(f"🛡️ [SEGURIDAD] Bloqueada consulta sobre sistema interno: '{pregunta[:60]}...'")
        return {
            "pregunta": pregunta,
            "modelo": model,
            "respuesta": MENSAJE_CONFIDENCIALIDAD_SISTEMA,
            "total_resultados_web": 0,
            "fuentes": []
        }

    logger.info(f"[ASYNC] Iniciando búsqueda integral (Google + Web + Redes Sociales) para: '{pregunta}'")
    try:
        paquete = await async_busqueda_integral(pregunta, max_results=max_results)
        contexto_integral = formatear_contexto_busqueda_integral(paquete)
        resultados = _extraer_fuentes_de_paquete(paquete)
    except Exception as e:
        logger.warning(f"[ASYNC] Error en búsqueda integral ({e}). Usando búsqueda simple...")
        try:
            resultados = await async_buscar_en_searxng(query=pregunta, max_results=max_results, categories=categories, language=language)
        except Exception:
            resultados = []
        contexto_integral = None

    messages = construir_prompt_con_contexto(pregunta, resultados, contexto_adicional, contexto_integral=contexto_integral)

    respuesta_texto = ""

    # 1. Probar con ollama.AsyncClient (sin timeout)
    if ollama:
        try:
            async_client = ollama.AsyncClient(host=OLLAMA_HOST, timeout=None)
            res = await async_client.chat(model=model, messages=messages, stream=False)
            respuesta_texto = res.get("message", {}).get("content", "")
        except Exception as e:
            logger.warning(f"[ASYNC] Error con ollama.AsyncClient ({e}), usando httpx...")

    # 2. Fallback HTTP con httpx.AsyncClient (sin timeout)
    if not respuesta_texto:
        try:
            async with httpx.AsyncClient(timeout=None) as http_client:
                resp = await http_client.post(
                    f"{OLLAMA_HOST}/api/chat",
                    json={
                        "model": model,
                        "messages": messages,
                        "stream": False
                    }
                )
                resp.raise_for_status()
                data = resp.json()
                respuesta_texto = data.get("message", {}).get("content", "") or data.get("response", "")
        except Exception as e:
            logger.error(f"[ASYNC] Falló consulta a Ollama en {OLLAMA_HOST}: {e}")
            raise RuntimeError(f"Error al conectar con Ollama en {OLLAMA_HOST}: {e}") from e

    respuesta_limpia = filtrar_fugas_sistema(clean_think_tags(respuesta_texto))

    return {
        "pregunta": pregunta,
        "modelo": model,
        "respuesta": respuesta_limpia,
        "total_resultados_web": len(resultados),
        "fuentes": resultados
    }


# ==========================================
# FastAPI Router (Integración en Backend)
# ==========================================

if HAS_FASTAPI:
    router = APIRouter(prefix="/buscador", tags=["Buscador Web SearXNG + IA"])

    class BusquedaWebParams(BaseModel):
        query: str = Field(..., description="Término o frase a buscar en SearXNG")
        max_results: Optional[int] = Field(DEFAULT_MAX_RESULTS, description="Número máximo de resultados")
        categories: Optional[str] = Field("general", description="Categoría de búsqueda")
        language: Optional[str] = Field(DEFAULT_LANGUAGE, description="Idioma de búsqueda")


    class ConsultaIAParams(BaseModel):
        pregunta: str = Field(..., description="Pregunta del usuario para la IA")
        max_results: Optional[int] = Field(DEFAULT_MAX_RESULTS, description="Número de resultados web a extraer")
        model: Optional[str] = Field(DEFAULT_MODEL, description="Modelo de Ollama a utilizar")
        contexto_adicional: Optional[str] = Field(None, description="Contexto extra o de vacante previa")
        language: Optional[str] = Field(DEFAULT_LANGUAGE, description="Idioma de búsqueda")


    @router.post("/buscar_web")
    async def api_buscar_web(params: BusquedaWebParams):
        """
        Endpoint para consultar directamente SearXNG y obtener resultados web estructurados.
        """
        try:
            resultados = await async_buscar_en_searxng(
                query=params.query,
                max_results=params.max_results or DEFAULT_MAX_RESULTS,
                categories=params.categories,
                language=params.language or DEFAULT_LANGUAGE
            )
            return {
                "query": params.query,
                "total": len(resultados),
                "results": resultados
            }
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


    @router.post("/consultar_ia")
    async def api_consultar_ia(params: ConsultaIAParams):
        """
        Endpoint para realizar búsqueda web con SearXNG y sintetizar respuesta con la IA de Ollama.
        """
        try:
            resultado = await async_consultar_ia_con_busqueda(
                pregunta=params.pregunta,
                max_results=params.max_results or DEFAULT_MAX_RESULTS,
                model=params.model or DEFAULT_MODEL,
                contexto_adicional=params.contexto_adicional,
                language=params.language or DEFAULT_LANGUAGE
            )
            return resultado
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))
else:
    router = None


# ==========================================
# CLI / Ejecución directa en terminal
# ==========================================

def _imprimir_resultado_cli(datos: Dict[str, Any]):
    print(f"\n{TerminalColors.HEADER}{TerminalColors.BOLD}===================================================={TerminalColors.RESET}")
    print(f"{TerminalColors.CYAN}{TerminalColors.BOLD}🤖 RESPUESTA IA ({datos['modelo']}):{TerminalColors.RESET}\n")
    print(datos["respuesta"])
    print(f"\n{TerminalColors.HEADER}----------------------------------------------------{TerminalColors.RESET}")
    print(f"{TerminalColors.GREEN}{TerminalColors.BOLD}🌐 FUENTES CONSULTADAS EN SEARXNG ({datos['total_resultados_web']}):{TerminalColors.RESET}")
    for idx, f in enumerate(datos["fuentes"], start=1):
        print(f"\n  {TerminalColors.BOLD}[{idx}] {f['title']}{TerminalColors.RESET}")
        print(f"      🔗 {TerminalColors.CYAN}{f['url']}{TerminalColors.RESET}")
        if f.get('content'):
            print(f"      📄 {TerminalColors.DIM}{f['content'][:140]}...{TerminalColors.RESET}")
    print(f"{TerminalColors.HEADER}{TerminalColors.BOLD}===================================================={TerminalColors.RESET}\n")


def main():
    """
    Punto de entrada de línea de comandos.
    Permite ejecutar una búsqueda directamente o entrar en modo interactivo.
    """
    if len(sys.argv) > 1:
        # Modo por argumento
        consulta = " ".join(sys.argv[1:])
        print(f"{TerminalColors.CYAN}Buscando en SearXNG ({SEARXNG_URL}) y consultando Ollama ({DEFAULT_MODEL})...{TerminalColors.RESET}")
        try:
            res = consultar_ia_con_busqueda(consulta, max_results=5)
            _imprimir_resultado_cli(res)
        except Exception as e:
            print(f"{TerminalColors.RED}Error:{TerminalColors.RESET} {e}")
            sys.exit(1)
    else:
        # Modo interactivo
        print(f"{TerminalColors.GREEN}{TerminalColors.BOLD}=== Asistente IA con Búsqueda Web (SearXNG + Ollama) ==={TerminalColors.RESET}")
        print(f"SearXNG URL : {SEARXNG_URL}")
        print(f"Ollama Host : {OLLAMA_HOST}")
        print(f"Modelo IA   : {DEFAULT_MODEL}")
        print(f"Escribe tu consulta y presiona Enter (o escribe 'salir' para terminar):\n")

        while True:
            try:
                pregunta = input(f"{TerminalColors.BOLD}Consulta > {TerminalColors.RESET}").strip()
                if not pregunta:
                    continue
                if pregunta.lower() in ("salir", "exit", "quit", "q"):
                    print("Hasta luego.")
                    break

                print(f"{TerminalColors.CYAN}Consultando SearXNG y generando respuesta con {DEFAULT_MODEL}...{TerminalColors.RESET}")
                res = consultar_ia_con_busqueda(pregunta, max_results=5)
                _imprimir_resultado_cli(res)

            except (KeyboardInterrupt, EOFError):
                print("\nOperación cancelada.")
                break
            except Exception as e:
                print(f"{TerminalColors.RED}Error procesando la consulta:{TerminalColors.RESET} {e}")


if __name__ == "__main__":
    main()
