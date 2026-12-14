#!/usr/bin/env python3
"""
Scraper para ReLomote - República Dominicana (https://relomote.com/remote-jobs/dominican-republic).
El portal está detrás de un reto anti-bot de Cloudflare ("Just a moment..."). Se intenta con
`curl_cffi` (impersonación TLS, misma librería que `normalizador_ia.py`) y, si persiste el
bloqueo, con Playwright (Chromium del sistema) esperando a que el reto se resuelva solo.
Si tras ambos intentos el sitio sigue bloqueado se registra el aviso y se termina sin error
(no se evaden protecciones de forma agresiva, coherente con `scrap_comun.fetch_text`).
"""

from __future__ import annotations

import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from bs4 import BeautifulSoup

SCRAP_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRAP_DIR not in sys.path:
    sys.path.insert(0, SCRAP_DIR)

from scrap_comun import (
    coincide_provincia_filtro,
    construir_salario_estandar,
    construir_vacante_estandar,
    crear_parser_scraper,
    crear_sesion,
    ejecutar_qdrant_si_aplica,
    enriquecer_con_ia_si_aplica,
    es_fecha_en_rango,
    extraer_email,
    extraer_json_ld_job_postings,
    fetch_text,
    generar_id_estable,
    guardar_vacantes_atomico,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

BASE_URL = "https://relomote.com"
LISTADO_RD = f"{BASE_URL}/remote-jobs/dominican-republic"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_relomote.json")

_MARCADORES_BLOQUEO = ("just a moment", "un momento", "verifica que eres humano", "cf-challenge", "attention required")

_RE_FICHA = re.compile(r"^/remote-jobs/[a-z0-9-]+(?:/\d+)?/?$")


def _esta_bloqueado(html: str, status: int = 200) -> bool:
    if status in (403, 503):
        return True
    low = (html or "")[:6000].lower()
    return any(m in low for m in _MARCADORES_BLOQUEO)


def _fetch_curl_cffi(url: str) -> Optional[str]:
    """Intento 1: curl_cffi con impersonación de navegador (Chrome/Safari/Edge)."""
    try:
        from curl_cffi import requests as cc_requests
    except ImportError:
        return None
    for impersonate in ("chrome", "safari", "edge101"):
        try:
            r = cc_requests.get(
                url,
                impersonate=impersonate,
                timeout=25,
                headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "es-DO,es;q=0.9,en;q=0.8",
                },
            )
            if r.status_code == 200 and not _esta_bloqueado(r.text, r.status_code):
                print(f"  i curl_cffi ({impersonate}) obtuvo contenido sin bloqueo.")
                return r.text
        except Exception:
            continue
    return None


def _fetch_playwright(url: str, espera_seg: int = 30) -> Optional[str]:
    """Intento 2: Chromium del sistema vía Playwright esperando a que Cloudflare resuelva."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None

    ejecutables = [
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ]
    chrome_path = next((p for p in ejecutables if os.path.exists(p)), None)

    try:
        with sync_playwright() as p:
            kwargs: Dict[str, Any] = {"headless": True, "args": ["--disable-blink-features=AutomationControlled", "--no-sandbox"]}
            if chrome_path:
                kwargs["executable_path"] = chrome_path
            browser = p.chromium.launch(**kwargs)
            ctx = browser.new_context(locale="es-DO", user_agent="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
            page = ctx.new_page()
            try:
                page.goto(url, timeout=45000, wait_until="domcontentloaded")
                limite = time.time() + espera_seg
                html = ""
                while time.time() < limite:
                    html = page.content()
                    if not _esta_bloqueado(html):
                        break
                    page.wait_for_timeout(2500)
                if html and not _esta_bloqueado(html):
                    print("  i Playwright superó el reto de Cloudflare.")
                    return html
                print("  [!] Playwright no logró superar el reto de Cloudflare en el tiempo esperado.")
                return None
            finally:
                browser.close()
    except Exception as exc:
        print(f"  [!] Playwright no disponible o falló: {str(exc)[:120]}")
        return None


def _obtener_html(url: str) -> Optional[str]:
    html = _fetch_curl_cffi(url)
    if html:
        return html
    return _fetch_playwright(url)


def _extraer_fichas(html: str) -> List[str]:
    soup = BeautifulSoup(html, "html.parser")
    enlaces: List[str] = []
    vistos = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if _RE_FICHA.match(href) or "/remote-jobs/" in href:
            path = href.split("?")[0]
            if not _RE_FICHA.match(path):
                continue
            full = urljoin(BASE_URL, path)
            if full.rstrip("/") not in vistos:
                vistos.add(full.rstrip("/"))
                enlaces.append(full)
    return enlaces


def _convertir_jobposting(jp: Dict[str, Any], url_oferta: str) -> Optional[Dict[str, Any]]:
    puesto = str(jp.get("title") or "").strip()
    if len(puesto) < 4:
        return None

    org = jp.get("hiringOrganization")
    empresa = (org.get("name") if isinstance(org, dict) else str(org or "")).strip() or "Confidencial"

    desc = limpiar_html_texto(jp.get("description") or "")
    if not desc:
        desc = f"Oportunidad remota para el puesto de {puesto} en {empresa}."

    fecha_pub, dt_pub = parsear_fecha_iso(jp.get("datePosted"))
    fecha_exp, _ = parsear_fecha_iso(jp.get("validThrough")) if jp.get("validThrough") else ("", None)

    sal_mostrado, sueldo_num = ("A convenir", 0)
    bs = jp.get("baseSalary")
    if isinstance(bs, dict):
        val = bs.get("value") if isinstance(bs.get("value"), dict) else bs
        if isinstance(val, dict):
            sal_mostrado, sueldo_num = construir_salario_estandar(
                min_val=val.get("minValue") or val.get("value"),
                max_val=val.get("maxValue"),
                currency=bs.get("currency") or "USD",
                unit=val.get("unitText") or "",
            )

    employment = jp.get("employmentType")
    if isinstance(employment, list):
        employment = " ".join(str(x) for x in employment)
    horario = normalizar_horario_estandar(employment or "Tiempo Completo")

    m_id = re.search(r"/(\d+)/?$", url_oferta) or re.search(r"-([a-z0-9]{5,12})/?$", url_oferta)
    id_of = generar_id_estable("relomote", url_oferta, m_id.group(1) if m_id else None)

    vacante = construir_vacante_estandar(
        id_oferta=id_of,
        puesto=puesto,
        empresa=empresa,
        ubicacion="Remoto (RD)",
        provincia="Remoto",
        ciudad="República Dominicana",
        pais="Remoto (RD)",
        modalidad="Remoto",
        horario=horario,
        salario_mostrado=sal_mostrado,
        sueldo=sueldo_num,
        descripcion=desc,
        fecha_publicacion=fecha_pub,
        url_oferta=url_oferta,
        url_postular=url_oferta,
        portal="ReLomote",
        email=extraer_email(desc),
        fecha_expiracion=fecha_exp,
        etiquetas=["Remoto", "RD"],
    )
    return {"dt_pub": dt_pub, "vacante": vacante}


def ejecutar_scraping_relomote(
    dias_max: int = 30,
    max_paginas: int = 2,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    vacantes: List[Dict[str, Any]] = []
    urls_vistas = set()

    print(f"[ReLomote] Iniciando extracción (días={dias_max}, límite={limite or 'sin límite'})...")
    html_listado = _obtener_html(LISTADO_RD)
    if not html_listado:
        print("  [!] ReLomote sigue bloqueado por Cloudflare; se omite sin error (reto anti-bot no evadido).")
        return []

    for pag in range(1, max_paginas + 1):
        if pag > 1:
            html_pag = _obtener_html(f"{LISTADO_RD}?page={pag}")
            if not html_pag:
                break
        else:
            html_pag = html_listado

        fichas = _extraer_fichas(html_pag)
        if not fichas:
            break

        for url_of in fichas:
            if url_of in urls_vistas:
                continue
            urls_vistas.add(url_of)

            h_det = _obtener_html(url_of)
            jp = {}
            if h_det:
                jps = extraer_json_ld_job_postings(h_det)
                if jps:
                    jp = jps[0]
            if not jp:
                # Respaldo sin ficha: construir vacío mínimo no aplica; se omite
                continue

            parsed = _convertir_jobposting(jp, url_of)
            if not parsed:
                continue
            if not es_fecha_en_rango(parsed["dt_pub"], dias_max):
                continue
            vac = parsed["vacante"]
            if not coincide_provincia_filtro(vac, provincia_filtro):
                continue
            vacantes.append(vac)
            print(f"  + [{len(vacantes)}] {vac['puesto']} | {vac['empresa']} | {vac['formato_sueldo']}")
            if limite > 0 and len(vacantes) >= limite:
                return enriquecer_con_ia_si_aplica(vacantes, usar_ai)
            time.sleep(0.4)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para ReLomote RD (relomote.com, tras reto Cloudflare)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=2,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_relomote(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="ReLomote",
        url_origen=LISTADO_RD,
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[ReLomote] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()