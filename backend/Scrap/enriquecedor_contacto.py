#!/usr/bin/env python3
"""
Módulo de Extracción y Búsqueda Web de Contactos (Correo y Teléfono)
====================================================================
Ubicación: backend/Scrap/enriquecedor_contacto.py

Complementa los scrapers de vacantes extrayendo teléfonos y correos reales:
1. Desde la propia página/HTML de la vacante (enlaces mailto:, tel:, WhatsApp wa.me/, texto).
2. Buscando en la web cuando faltan y la empresa no es confidencial:
   - Google Places API (teléfono oficial y sitio web)
   - Sitio web oficial de la empresa + páginas internas de contacto (/contacto, /contact, /about)
     renderizadas con Playwright (Chromium headless)
   - Perfiles públicos en redes sociales (Instagram, Facebook) cuando es necesario.
"""

import os
import re
import json
import time
import asyncio
import argparse
from urllib.parse import urljoin, urlparse
from typing import Any, Dict, List, Optional, Tuple

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

try:
    from playwright.async_api import async_playwright
except ImportError:
    async_playwright = None

try:
    from localizador_ubicacion import LocalizadorUbicacionIA
    from normalizador_ia import extraer_telefonos_rd, normalizar_telefono_resumido
    from buscador_datos import (
        async_buscar_google_places,
        async_buscar_searxng_detallado,
        async_buscar_redes_sociales,
        _crear_contexto_playwright,
        _leer_pagina_playwright,
        _es_url_navegable,
        _es_url_social,
    )
except ImportError:
    from Scrap.localizador_ubicacion import LocalizadorUbicacionIA
    from Scrap.normalizador_ia import extraer_telefonos_rd, normalizar_telefono_resumido
    from Scrap.buscador_datos import (
        async_buscar_google_places,
        async_buscar_searxng_detallado,
        async_buscar_redes_sociales,
        _crear_contexto_playwright,
        _leer_pagina_playwright,
        _es_url_navegable,
        _es_url_social,
    )


PORTALES_Y_DOMINIOS_IGNORADOS_EMAIL = {
    "chiripas.com",
    "trabajosdiarios.com",
    "do.trabajosdiarios.com",
    "tuempleord.com",
    "empleateya.mt.gob.do",
    "mt.gob.do",
    "ubicalord.com",
    "computrabajo.com",
    "do.computrabajo.com",
    "computrabajo.com.do",
    "aldaba.com",
    "www.aldaba.com",
    "indeed.com",
    "glassdoor.com",
    "linkedin.com",
    "supercarros.com",
    "sentry.io",
    "w3.org",
    "schema.org",
    "wordpress.org",
    "wordpress.com",
    "remotejobify.app",
    "wixpress.com",
    "example.com",
    "ejemplo.com",
    "email.com",
    "correo.com",
    "test.com",
    "googleusercontent.com",
    "1411.com.do",
    "infoguia.com",
    "infopaginas.com",
    "paginasamarillas.com.do",
    "findglocal.com",
    "corotos.com.do",
    "corotos.com",
    "mercadolibre.com.do",
    "emarket.do",
}

DIRECTORIOS_LOCALES_SOLO_TEL = {
    "1411.com.do",
    "ubicalord.com",
    "paginasamarillas.com.do",
    "findglocal.com",
    "infoguia.com",
    "infopaginas.com",
    "corotos.com.do",
    "corotos.com",
    "mercadolibre.com.do",
    "emarket.do",
}

DOMINIOS_NO_OFICIALES_EMPRESA = PORTALES_Y_DOMINIOS_IGNORADOS_EMAIL | DIRECTORIOS_LOCALES_SOLO_TEL | {
    "facebook.com",
    "instagram.com",
    "x.com",
    "twitter.com",
    "tiktok.com",
    "youtube.com",
    "dnb.com",
    "zoominfo.com",
    "rocketreach.co",
    "opencorporates.com",
}

DOMINIOS_CORREO_GRATUITO = {
    "gmail.com",
    "hotmail.com",
    "outlook.com",
    "yahoo.com",
    "yahoo.es",
    "live.com",
    "icloud.com",
    "aol.com",
    "protonmail.com",
    "proton.me",
}

TELEFONOS_PLACEHOLDER = {
    "809-555-1234",
    "809-777-3211",
    "809-000-0000",
    "809-123-4567",
    "829-000-0000",
    "849-000-0000",
    "000-000-0000",
}

EMAIL_VALORES_VACIOS = {
    "",
    "no especificado",
    "no especificada",
    "desconocido",
    "desconocida",
    "none",
    "null",
    "n/a",
    "sin email",
    "sin correo",
    "no especificado (aplicación en portal)",
    "no especificado (aplicacion en portal)",
}

TELEFONO_VALORES_VACIOS = {
    "",
    "sin teléfono",
    "sin telefono",
    "no especificado",
    "no especificada",
    "desconocido",
    "desconocida",
    "none",
    "null",
    "n/a",
}

REGEX_EMAIL = re.compile(r"\b([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+)\b")
REGEX_WA_TEL = re.compile(r"(?:wa\.me/|api\.whatsapp\.com/send\?phone=|whatsapp\.com/send\?phone=|\btel:)\+?1?(8[024]9\d{7})\b", re.IGNORECASE)
REGEX_TEL_HREF = re.compile(r"^tel:\+?([\d\s().-]{8,20})$", re.IGNORECASE)


def es_email_faltante(valor: Any) -> bool:
    s = str(valor or "").strip().lower()
    return (not s) or (s in EMAIL_VALORES_VACIOS) or ("@" not in s)


def es_telefono_faltante(valor: Any) -> bool:
    s = str(valor or "").strip().lower()
    return (not s) or (s in TELEFONO_VALORES_VACIOS)


def _es_email_valido(correo: str, dominios_extra_descartar: Optional[set] = None) -> bool:
    if not correo or "@" not in correo:
        return False
    low = correo.strip().lower().rstrip(".,;:)")
    if len(low) > 120 or ".." in low:
        return False
    local, _, dom = low.partition("@")
    if not local or not dom or "." not in dom:
        return False
    if dom.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js")):
        return False
    descartar = set(PORTALES_Y_DOMINIOS_IGNORADOS_EMAIL)
    if dominios_extra_descartar:
        descartar.update(d.lower() for d in dominios_extra_descartar)
    if any(dom == d or dom.endswith("." + d) for d in descartar):
        return False
    if any(p in local for p in ("noreply", "no-reply", "donotreply", "sentry", "example")):
        return False
    return True


def extraer_emails_validos(
    texto: Optional[str] = "",
    soup: Optional[Any] = None,
    dominios_extra_descartar: Optional[set] = None,
) -> List[str]:
    """
    Extrae correos electrónicos válidos desde etiquetas mailto: del HTML y del texto plano,
    filtrando dominios de portales, rastreadores e imágenes.
    """
    candidatos: List[str] = []
    vistos = set()

    def _agregar(raw: str):
        limpio = (raw or "").strip().rstrip(".,;:)>]")
        if _es_email_valido(limpio, dominios_extra_descartar):
            low = limpio.lower()
            if low not in vistos:
                vistos.add(low)
                candidatos.append(limpio)

    if soup is not None:
        try:
            for a in soup.find_all("a", href=True):
                href = (a.get("href") or "").strip()
                if href.lower().startswith("mailto:"):
                    _agregar(href[7:].split("?", 1)[0])
        except Exception:
            pass

    if texto:
        for m in REGEX_EMAIL.finditer(texto):
            _agregar(m.group(1))

    return candidatos


def extraer_telefonos_validos(
    texto: Optional[str] = "",
    soup: Optional[Any] = None,
    permitir_internacional: bool = False,
) -> List[str]:
    """
    Extrae números de teléfono y WhatsApp válidos (priorizando 809/829/849 en RD).
    Si permitir_internacional=True y no hay números RD, acepta enlaces tel: válidos (10+ dígitos).
    """
    encontrados: List[str] = []
    vistos = set()

    def _agregar(num: str):
        n = num.strip()
        if n and n not in TELEFONOS_PLACEHOLDER and n not in vistos:
            vistos.add(n)
            encontrados.append(n)

    if soup is not None:
        try:
            for a in soup.find_all("a", href=True):
                href = (a.get("href") or "").strip()
                m_wa = REGEX_WA_TEL.search(href)
                if m_wa:
                    d = m_wa.group(1)
                    _agregar(f"{d[:3]}-{d[3:6]}-{d[6:]}")
                    continue
                if href.lower().startswith("tel:"):
                    for rd in extraer_telefonos_rd(href):
                        _agregar(rd)
                    if not encontrados and permitir_internacional:
                        raw_num = href[4:].strip()
                        digitos = re.sub(r"\D", "", raw_num)
                        if 10 <= len(digitos) <= 15:
                            _agregar(raw_num)
        except Exception:
            pass

    if texto:
        for m_wa in REGEX_WA_TEL.finditer(texto):
            d = m_wa.group(1)
            _agregar(f"{d[:3]}-{d[3:6]}-{d[6:]}")
        for rd in extraer_telefonos_rd(texto):
            _agregar(rd)

    if not encontrados and permitir_internacional and texto:
        for m in re.finditer(r"(?:\+\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b", texto):
            cand = m.group(0).strip()
            digitos = re.sub(r"\D", "", cand)
            if 10 <= len(digitos) <= 15:
                _agregar(cand)

    return encontrados


def _priorizar_email_empresa(emails: List[str], dominio_oficial: str = "") -> Optional[str]:
    """Elige el mejor correo: primero dominio oficial, luego rrhh/empleo/contacto/info, luego cualquiera válido."""
    if not emails:
        return None

    dom_base = dominio_oficial.lower().lstrip("www.")
    palabras_clave = ("rrhh", "reclut", "talento", "empleo", "jobs", "career", "vacante", "human", "contact", "info", "hola")

    def _score(em: str) -> Tuple[int, int, int]:
        low = em.lower()
        local, _, dom = low.partition("@")
        en_dom_oficial = 0 if (dom_base and (dom == dom_base or dom.endswith("." + dom_base))) else 1
        es_corp = 0 if dom not in DOMINIOS_CORREO_GRATUITO else 1
        es_clave = 0 if any(k in local for k in palabras_clave) else 1
        return (en_dom_oficial, es_clave, es_corp)

    return sorted(emails, key=_score)[0]


def _extraer_dominio_de_email_corporativo(email: str) -> Optional[str]:
    if not _es_email_valido(email):
        return None
    dom = email.strip().lower().split("@", 1)[1]
    if dom in DOMINIOS_CORREO_GRATUITO:
        return None
    return dom


def _es_sitio_oficial_candidato(url: str) -> bool:
    """Comprueba que una URL pueda ser sitio oficial (excluye portales de empleo, redes y directorios)."""
    if not _es_url_navegable(url) or _es_url_social(url):
        return False
    host = urlparse(url).netloc.lower().lstrip("www.")
    if any(host == d or host.endswith("." + d) for d in DOMINIOS_NO_OFICIALES_EMPRESA):
        return False
    return True


def _es_directorio_local(url: str) -> bool:
    if not _es_url_navegable(url):
        return False
    host = urlparse(url).netloc.lower().lstrip("www.")
    return any(host == d or host.endswith("." + d) for d in DIRECTORIOS_LOCALES_SOLO_TEL)


def _tokens_identidad_empresa(empresa: str) -> List[str]:
    """Extrae tokens distintivos del nombre de empresa (quitando palabras genéricas y geográficas)."""
    norm, tokens = LocalizadorUbicacionIA._normalizar_nombre_negocio(empresa)
    genericas = {
        "grupo", "group", "empresa", "comercial", "servicios", "soluciones",
        "solutions", "consulting", "consultores", "inversiones", "centro",
        "tienda", "plaza", "banco", "hotel", "restaurant", "restaurante",
        "industria", "industrial", "constructora", "construction", "tecnologia", "technology",
        "santo", "domingo", "santiago", "punta", "cana", "bavaro", "veron", "higuey",
        "abogados", "legales", "hospitality", "solution", "importadora", "reposteria",
        "bpo", "administracion", "remesas", "republica", "dominicana"
    }
    especificos = [t for t in norm.split() if t not in genericas]
    return especificos if especificos else sorted(tokens)


def _es_relevante_para_empresa(empresa: str, url: str = "", title: str = "", content: str = "") -> bool:
    """
    Valida estrictamente que un resultado web o red social pertenezca realmente a la empresa buscada,
    evitando falsos positivos como '3G Administración -> Grupo Rica' o 'CGM Industrial -> CMA CGM'.
    """
    especificos = _tokens_identidad_empresa(empresa)
    if not especificos:
        return False

    host_clean = urlparse(url).netloc.lower().lstrip("www.") if url else ""
    host_slug = re.sub(r"[^a-z0-9]", "", host_clean.split(".")[0]) if host_clean else ""
    texto_norm, _ = LocalizadorUbicacionIA._normalizar_nombre_negocio(f"{title} {urlparse(url).path if url else ''}")

    # Si tiene 1 único token corto/acrónimo (ej. '3g', 'jhs', 'cgm', 'csi', 'rpm'), verificar rubro y descartar homónimos ('CMA CGM')
    if len(especificos) == 1:
        tok = especificos[0]
        if "cma" in f"{texto_norm} {host_slug}" and "cma" not in empresa.lower():
            return False
        en_texto = bool(re.search(rf"\b{re.escape(tok)}\b", texto_norm))
        en_host = (tok in host_slug) if len(tok) >= 3 else (host_slug == tok or host_slug.startswith(tok))
        if not (en_texto or en_host):
            return False
        _, tokens_full = LocalizadorUbicacionIA._normalizar_nombre_negocio(empresa)
        otros = [t for t in tokens_full if t != tok]
        if len(tok) <= 3 and otros:
            en_otro = any(re.search(rf"\b{re.escape(o)}\b", f"{texto_norm} {content.lower()}") for o in otros)
            slug_match = host_slug.startswith(tok) and any(o[:4] in host_slug for o in otros)
            if not (en_otro or slug_match):
                return False
        return True

    # Si Google Places o el título pasan la coincidencia estricta del localizador, aceptar
    if title and LocalizadorUbicacionIA._puntuar_coincidencia_lugar(empresa, title) >= 0.7:
        return True

    # Verificar que todos los tokens distintivos aparezcan como palabras/slug en dominio o título
    coincidencias = 0
    for tok in especificos:
        en_texto = bool(re.search(rf"\b{re.escape(tok)}\b", texto_norm))
        en_host = (tok in host_slug) if len(tok) >= 3 else (host_slug == tok or host_slug.startswith(tok))
        if en_texto or en_host:
            coincidencias += 1

    return coincidencias >= len(especificos)


def _normalizar_zona_cache(ubicacion: str) -> str:
    u = (ubicacion or "").strip().lower()
    if not u or any(z in u for z in ("santo domingo", "distrito nacional", "república dominicana", "republica dominicana")):
        return "santo_domingo_rd"
    return u


def _es_link_contacto(url: str, anchor_text: str, dominio_objetivo: str) -> bool:
    if not _es_url_navegable(url):
        return False
    host = urlparse(url).netloc.lower().lstrip("www.")
    if dominio_objetivo and dominio_objetivo not in host:
        return False
    objetivo = f"{urlparse(url).path} {anchor_text}".lower()
    return any(k in objetivo for k in ("contact", "contacto", "contactenos", "contáctenos", "nosotros", "about", "quienes-somos", "empleo", "trabaja", "career"))


class EnriquecedorContactoWeb:
    """
    Busca en la web (Google Places, sitios oficiales con Playwright y redes sociales)
    correo electrónico y número de teléfono reales para vacantes que no los incluyeron.
    """

    def __init__(self):
        self.cache_empresa: Dict[str, Dict[str, Optional[str]]] = {}

    async def _buscar_contactos_empresa_web(
        self,
        empresa: str,
        ubicacion: str,
        website_conocido: str = "",
        email_conocido: str = "",
        pw_context=None,
    ) -> Dict[str, Optional[str]]:
        """Busca teléfono y correo reales de una empresa consultando Google Places, su web oficial y redes."""
        cache_key = f"{empresa.strip().lower()}|{_normalizar_zona_cache(ubicacion)}"
        if cache_key in self.cache_empresa:
            return self.cache_empresa[cache_key]

        telefono_encontrado: Optional[str] = None
        email_encontrado: Optional[str] = None
        sitio_oficial = website_conocido if (_es_sitio_oficial_candidato(website_conocido) and _es_relevante_para_empresa(empresa, url=website_conocido, title=empresa)) else ""

        # 1. Google Places API (teléfono oficial y websiteUri)
        q_places = f"{empresa}, {ubicacion}, República Dominicana" if ubicacion and "república" not in ubicacion.lower() else f"{empresa}, República Dominicana"
        places_res = await async_buscar_google_places(q_places, max_results=3)

        mejor_place = None
        for p in places_res:
            score = LocalizadorUbicacionIA._puntuar_coincidencia_lugar(empresa, p.get("name", ""))
            if score >= 0.7 and _es_relevante_para_empresa(empresa, url=p.get("website", ""), title=p.get("name", "")):
                mejor_place = p
                break

        if mejor_place:
            if mejor_place.get("phone"):
                tels = extraer_telefonos_validos(mejor_place["phone"], permitir_internacional=True)
                if tels:
                    telefono_encontrado = normalizar_telefono_resumido(tels[0])
            if not sitio_oficial and mejor_place.get("website") and _es_sitio_oficial_candidato(mejor_place["website"]):
                sitio_oficial = mejor_place["website"]

        # Si ya tenía email corporativo previo en la vacante y falta web oficial, deducirla del dominio
        if not sitio_oficial and not es_email_faltante(email_conocido):
            dom_mail = _extraer_dominio_de_email_corporativo(email_conocido)
            if dom_mail:
                sitio_oficial = f"https://{dom_mail}/"

        # 2. Si aún falta sitio oficial, correo o teléfono, buscar en SearXNG (Google CSE / Yahoo)
        urls_web_extra: List[str] = []
        urls_directorios_tel: List[str] = []
        urls_social_cand: List[str] = []

        if (not sitio_oficial) or (not email_encontrado) or (not telefono_encontrado):
            q_busq = f'"{empresa}" Republica Dominicana contacto correo telefono'
            web_task = async_buscar_searxng_detallado(q_busq, max_results=7, engines="google cse,yahoo")
            soc_task = async_buscar_redes_sociales(f"{empresa} Republica Dominicana", max_results=4)
            web_res, soc_res = await asyncio.gather(web_task, soc_task)

            for item in (web_res.get("results") or []):
                u = item.get("url", "")
                title_it = item.get("title", "")
                content_it = item.get("content", "")
                if not _es_relevante_para_empresa(empresa, url=u, title=title_it, content=content_it):
                    continue
                if _es_sitio_oficial_candidato(u):
                    if not sitio_oficial:
                        sitio_oficial = u
                    if u not in urls_web_extra:
                        urls_web_extra.append(u)
                    if not email_encontrado:
                        ems = extraer_emails_validos(f"{title_it} {content_it}")
                        if ems:
                            email_encontrado = _priorizar_email_empresa(ems, dominio_oficial=urlparse(u).netloc)
                elif _es_directorio_local(u):
                    if u not in urls_directorios_tel:
                        urls_directorios_tel.append(u)
                    if not telefono_encontrado:
                        tels = extraer_telefonos_validos(f"{title_it} {content_it}")
                        if tels:
                            telefono_encontrado = normalizar_telefono_resumido(tels[0])

            for item in (soc_res or []):
                u = item.get("url", "")
                title_s = item.get("title", "")
                content_s = item.get("content", "")
                if not _es_relevante_para_empresa(empresa, url=u, title=title_s, content=content_s):
                    continue
                if _es_url_social(u) and u not in urls_social_cand:
                    urls_social_cand.append(u)
                if not email_encontrado:
                    ems = extraer_emails_validos(f"{title_s} {content_s}")
                    if ems:
                        email_encontrado = _priorizar_email_empresa(ems)
                if not telefono_encontrado:
                    tels = extraer_telefonos_validos(f"{title_s} {content_s}")
                    if tels:
                        telefono_encontrado = normalizar_telefono_resumido(tels[0])

        # 3. Usar Playwright sobre el sitio oficial (+ página de contacto) y redes sociales
        dominio_oficial = urlparse(sitio_oficial).netloc.lower().lstrip("www.") if sitio_oficial else ""
        objetivos_web: List[str] = []
        if sitio_oficial:
            objetivos_web.append(sitio_oficial)
        for u in urls_web_extra:
            if dominio_oficial and dominio_oficial in urlparse(u).netloc.lower().lstrip("www.") and u not in objetivos_web:
                objetivos_web.append(u)
        if not objetivos_web and urls_web_extra:
            objetivos_web.extend(urls_web_extra[:1])

        async def _inspeccionar_con_pw(ctx):
            nonlocal telefono_encontrado, email_encontrado
            emails_colectados: List[str] = []
            tels_colectados: List[str] = []
            social_desde_web: List[str] = []

            for url_w in objetivos_web[:2]:
                data_w = await _leer_pagina_playwright(ctx, url_w, is_social=False, timeout_ms=10000)
                if not data_w:
                    continue

                for em in (data_w.get("emails") or []):
                    if _es_email_valido(em) and em not in emails_colectados:
                        emails_colectados.append(em)
                for c_link in (data_w.get("contact_links") or []):
                    if c_link.lower().startswith("tel:"):
                        tels_colectados.extend(extraer_telefonos_validos(c_link, permitir_internacional=True))
                tels_colectados.extend(extraer_telefonos_validos(data_w.get("text", "")))
                for s_link in (data_w.get("social_links") or []):
                    if s_link not in social_desde_web:
                        social_desde_web.append(s_link)

                # Si aún falta correo o teléfono en el home oficial, probar rutas típicas (/contacto, /contact)
                if (not emails_colectados or not tels_colectados) and dominio_oficial:
                    base_root = f"{urlparse(data_w['url']).scheme}://{urlparse(data_w['url']).netloc}"
                    rutas_candidatas = [
                        urljoin(base_root, path)
                        for path in ("/contacto", "/contact", "/contact-us", "/contactenos")
                        if urljoin(base_root, path) != data_w["url"]
                    ]
                    for ruta_c in rutas_candidatas[:2]:
                        if emails_colectados and (telefono_encontrado or tels_colectados):
                            break
                        data_c = await _leer_pagina_playwright(ctx, ruta_c, is_social=False, timeout_ms=8000)
                        if not data_c:
                            continue
                        for em in (data_c.get("emails") or []):
                            if _es_email_valido(em) and em not in emails_colectados:
                                emails_colectados.append(em)
                        for c_link in (data_c.get("contact_links") or []):
                            if c_link.lower().startswith("tel:"):
                                tels_colectados.extend(extraer_telefonos_validos(c_link, permitir_internacional=True))
                        tels_colectados.extend(extraer_telefonos_validos(data_c.get("text", "")))

            # Consultar redes sociales si aún falta email o teléfono
            todas_sociales = [u for u in (social_desde_web + urls_social_cand) if _es_url_social(u)]
            redes_prioritarias = sorted(
                list(dict.fromkeys(todas_sociales)),
                key=lambda u: 0 if any(d in u.lower() for d in ("facebook.com", "instagram.com")) else 1,
            )
            if (not email_encontrado and not emails_colectados) or (not telefono_encontrado and not tels_colectados):
                for s_url in redes_prioritarias[:2]:
                    data_s = await _leer_pagina_playwright(ctx, s_url, is_social=True, timeout_ms=9000)
                    if not data_s:
                        continue
                    if s_url not in social_desde_web and not _es_relevante_para_empresa(
                        empresa,
                        url=s_url,
                        title=data_s.get("title", ""),
                        content=data_s.get("text", "")[:250],
                    ):
                        continue
                    for em in (data_s.get("emails") or []):
                        if _es_email_valido(em) and em not in emails_colectados:
                            emails_colectados.append(em)
                    tels_colectados.extend(extraer_telefonos_validos(data_s.get("text", "")))
                    if emails_colectados and (telefono_encontrado or tels_colectados):
                        break

            if not email_encontrado and emails_colectados:
                email_encontrado = _priorizar_email_empresa(emails_colectados, dominio_oficial=dominio_oficial)
            if not telefono_encontrado and tels_colectados:
                limpios = list(dict.fromkeys(t for t in tels_colectados if t not in TELEFONOS_PLACEHOLDER))
                if limpios:
                    telefono_encontrado = normalizar_telefono_resumido(" / ".join(limpios[:2]))

            # Si falta solo teléfono y hay un directorio local coincidente (ej. 1411.com.do), leer solo teléfono
            if not telefono_encontrado and urls_directorios_tel:
                data_dir = await _leer_pagina_playwright(ctx, urls_directorios_tel[0], is_social=False, timeout_ms=8000)
                if data_dir and _es_relevante_para_empresa(empresa, url=data_dir["url"], title=data_dir.get("title", "")):
                    tels_dir = extraer_telefonos_validos(data_dir.get("text", ""))
                    if tels_dir:
                        telefono_encontrado = normalizar_telefono_resumido(" / ".join(tels_dir[:2]))

        if (not email_encontrado or not telefono_encontrado) and (objetivos_web or urls_social_cand or urls_directorios_tel) and async_playwright is not None:
            try:
                if pw_context is not None:
                    await _inspeccionar_con_pw(pw_context)
                else:
                    async with async_playwright() as p:
                        browser, own_ctx = await _crear_contexto_playwright(p)
                        try:
                            await _inspeccionar_con_pw(own_ctx)
                        finally:
                            await browser.close()
            except Exception:
                pass

        res = {
            "email": email_encontrado,
            "telefono": telefono_encontrado if (telefono_encontrado and not es_telefono_faltante(telefono_encontrado)) else None,
            "website_empresa": sitio_oficial or None,
        }
        self.cache_empresa[cache_key] = res
        return res

    async def _enriquecer_lote_async(
        self,
        vacantes: List[Dict[str, Any]],
        max_items: Optional[int] = None,
        archivo_salida: Optional[str] = None,
        datos_archivo: Optional[Dict[str, Any]] = None,
        intervalo_guardado: int = 15,
    ) -> List[Dict[str, Any]]:
        total = len(vacantes) if max_items is None else min(len(vacantes), max_items)
        if total == 0:
            return vacantes

        print("\n📞 ENRIQUECIMIENTO DE CORREOS Y TELÉFONOS DESDE LA WEB (Google + Playwright + Redes)...")

        # Primero garantizar extracción local desde descripción/detalles ya presentes en cada vacante
        for v in vacantes[:total]:
            detalles = v.get("detalles") or {}
            texto_local = " ".join(
                str(x or "") for x in (
                    v.get("descripcion"),
                    detalles.get("descripcion_completa"),
                    v.get("resumen_corto"),
                    detalles.get("email_contacto"),
                    detalles.get("telefono_contacto"),
                )
            )
            if es_email_faltante(v.get("email")):
                ems = extraer_emails_validos(texto_local)
                if ems:
                    v["email"] = ems[0]
                    v["Email"] = ems[0]
            if es_telefono_faltante(v.get("telefono")):
                tels = extraer_telefonos_validos(texto_local)
                if tels:
                    t_norm = normalizar_telefono_resumido(" / ".join(tels[:2]))
                    v["telefono"] = t_norm
                    v["Telefono"] = t_norm
                    v["Numero_Telefono"] = t_norm
                    v["formato_telefono"] = t_norm

        # Identificar vacantes que aún requieren búsqueda web (empresa real + falta email o teléfono)
        indices_pendientes: List[int] = []
        for idx, v in enumerate(vacantes[:total]):
            empresa = (v.get("empresa") or v.get("Nombre_Empresa") or "Confidencial").strip()
            puesto = (v.get("puesto") or v.get("Puesto") or "").strip()
            if LocalizadorUbicacionIA._es_empresa_sin_nombre_o_confidencial(empresa, puesto):
                continue
            if es_email_faltante(v.get("email")) or es_telefono_faltante(v.get("telefono")):
                indices_pendientes.append(idx)

        if not indices_pendientes:
            print("✔ No hay vacantes de empresas identificadas pendientes de correo o teléfono.")
            return vacantes

        print(f"ℹ Consultando web para {len(indices_pendientes)} vacante(s) con datos de contacto incompletos...")
        completados_email = 0
        completados_tel = 0

        async def _procesar_con_contexto(pw_ctx):
            nonlocal completados_email, completados_tel
            for step_i, idx in enumerate(indices_pendientes, start=1):
                v = vacantes[idx]
                empresa = (v.get("empresa") or v.get("Nombre_Empresa") or "").strip()
                ubicacion = (v.get("ubicacion") or v.get("Ubicacion") or v.get("ciudad") or "República Dominicana").strip()
                website_prev = (v.get("website_empresa") or "").strip()
                email_prev = (v.get("email") or v.get("Email") or "").strip()

                datos_web = await self._buscar_contactos_empresa_web(
                    empresa=empresa,
                    ubicacion=ubicacion,
                    website_conocido=website_prev,
                    email_conocido=email_prev,
                    pw_context=pw_ctx,
                )

                if datos_web.get("website_empresa") and not v.get("website_empresa"):
                    v["website_empresa"] = datos_web["website_empresa"]

                if es_email_faltante(v.get("email")) and datos_web.get("email"):
                    v["email"] = datos_web["email"]
                    v["Email"] = datos_web["email"]
                    completados_email += 1

                if es_telefono_faltante(v.get("telefono")) and datos_web.get("telefono"):
                    v["telefono"] = datos_web["telefono"]
                    v["Telefono"] = datos_web["telefono"]
                    v["Numero_Telefono"] = datos_web["telefono"]
                    v["formato_telefono"] = datos_web["telefono"]
                    completados_tel += 1

                if archivo_salida and (step_i % intervalo_guardado == 0 or step_i == len(indices_pendientes)):
                    try:
                        self._guardar_archivo(archivo_salida, vacantes, datos_archivo)
                    except Exception:
                        pass

        if async_playwright is not None:
            async with async_playwright() as p:
                browser, pw_ctx = await _crear_contexto_playwright(p)
                try:
                    await _procesar_con_contexto(pw_ctx)
                finally:
                    await browser.close()
        else:
            await _procesar_con_contexto(None)

        if archivo_salida:
            try:
                self._guardar_archivo(archivo_salida, vacantes, datos_archivo)
            except Exception:
                pass

        print(f"✔ Enriquecimiento web finalizado: +{completados_email} correos y +{completados_tel} teléfonos encontrados.")
        return vacantes

    def enriquecer_lote(
        self,
        vacantes: List[Dict[str, Any]],
        max_items: Optional[int] = None,
        archivo_salida: Optional[str] = None,
        datos_archivo: Optional[Dict[str, Any]] = None,
        intervalo_guardado: int = 15,
    ) -> List[Dict[str, Any]]:
        """Versión sincrónica para enriquecer correos y teléfonos de una lista de vacantes."""
        return asyncio.run(
            self._enriquecer_lote_async(
                vacantes=vacantes,
                max_items=max_items,
                archivo_salida=archivo_salida,
                datos_archivo=datos_archivo,
                intervalo_guardado=intervalo_guardado,
            )
        )

    def _guardar_archivo(self, ruta: str, vacantes: List[Dict[str, Any]], datos_archivo: Optional[Dict[str, Any]] = None):
        if isinstance(datos_archivo, dict) and "vacantes" in datos_archivo:
            datos_archivo["vacantes"] = vacantes
            meta = datos_archivo.setdefault("metadata", {})
            meta["contactos_enriquecidos_web"] = True
            meta["fecha_enriquecimiento_contactos"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            meta["vacantes_con_email"] = sum(1 for v in vacantes if not es_email_faltante(v.get("email") or v.get("Email")))
            meta["vacantes_con_telefono"] = sum(1 for v in vacantes if not es_telefono_faltante(v.get("telefono") or v.get("Telefono")))
            a_guardar = datos_archivo
        else:
            a_guardar = vacantes

        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(a_guardar, f, ensure_ascii=False, indent=2)


def enriquecer_archivos_json(archivos: List[str], limite: Optional[int] = None):
    """Enriquece correos y teléfonos en múltiples archivos JSON compartiendo caché por empresa."""
    enriquecedor = EnriquecedorContactoWeb()
    for ruta in archivos:
        if not os.path.exists(ruta):
            continue
        with open(ruta, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict) and "vacantes" in raw:
            vacs = raw["vacantes"]
            datos_archivo = raw
        elif isinstance(raw, list):
            vacs = raw
            datos_archivo = None
        else:
            continue

        print(f"\n📂 Procesando contactos web en: {ruta} ({len(vacs)} vacantes)")
        enriquecedor.enriquecer_lote(
            vacs,
            max_items=limite,
            archivo_salida=ruta,
            datos_archivo=datos_archivo,
        )


ARCHIVOS_POR_DEFECTO = [
    "backend/Scrap/vacantes_aldaba.json",
    "backend/Scrap/vacantes_computrabajo.json",
    "backend/Scrap/vacantes_chiripas.json",
    "backend/Scrap/vacantes_tuempleord.json",
    "backend/Scrap/vacantes_empleateya.json",
    "backend/Scrap/vacantes_trabajosdiarios.json",
]


def main():
    parser = argparse.ArgumentParser(description="Enriquecedor web de correos y teléfonos para vacantes extraídas")
    parser.add_argument("archivos", nargs="*", default=[], help="Archivos JSON de vacantes a enriquecer")
    parser.add_argument("-l", "--limite", type=int, default=None, help="Máximo de vacantes a procesar por archivo")
    args = parser.parse_args()

    objetivos = args.archivos if args.archivos else [p for p in ARCHIVOS_POR_DEFECTO if os.path.exists(p)]
    if not objetivos:
        print("No se encontraron archivos JSON de vacantes.")
        return

    enriquecer_archivos_json(objetivos, limite=args.limite)


if __name__ == "__main__":
    main()
