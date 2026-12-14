#!/usr/bin/env python3
"""
Scraper para WeRemoto (https://www.weremoto.com).
Extrae ofertas remotas de empresas de EE. UU. y globales para LATAM mediante JSON-LD.
"""

from __future__ import annotations

import os
import re
import sys
import time
from typing import Any, Dict, List, Optional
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
    es_elegible_para_rd_remoto,
    es_fecha_en_rango,
    extraer_json_ld_job_postings,
    fetch_text,
    generar_id_estable,
    guardar_vacantes_atomico,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

BASE_URL = "https://www.weremoto.com"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_weremoto.json")


def _extraer_enlaces_weremoto(html: str) -> List[str]:
    soup = BeautifulSoup(html, "html.parser")
    enlaces: List[str] = []
    vistos = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).split("?")[0].strip()
        if "/job-posts/" in href:
            full = urljoin(BASE_URL, href.rstrip("/"))
            if full not in vistos:
                vistos.add(full)
                enlaces.append(full)
    return enlaces


def _parsear_detalle_weremoto(html: str, url_oferta: str) -> Optional[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    jps = extraer_json_ld_job_postings(html)
    jp = jps[0] if jps else {}

    h1 = soup.find("h1")
    puesto = jp.get("title") or (h1.get_text(" ", strip=True) if h1 else "")
    if not puesto:
        return None

    org = jp.get("hiringOrganization")
    empresa = (org.get("name") if isinstance(org, dict) else str(org or "")).strip() or "Confidencial"
    desc = limpiar_html_texto(jp.get("description") or (soup.find("main").get_text("\n", strip=True) if soup.find("main") else ""))

    fecha_pub, dt_pub = parsear_fecha_iso(jp.get("datePosted"))
    fecha_exp, _ = parsear_fecha_iso(jp.get("validThrough")) if jp.get("validThrough") else ("", None)

    loc_reqs = jp.get("applicantLocationRequirements")
    if isinstance(loc_reqs, dict):
        loc_reqs = [loc_reqs]
    elif isinstance(loc_reqs, str):
        loc_reqs = [loc_reqs]
    elif not isinstance(loc_reqs, list):
        loc_reqs = []

    elegible, ubicacion_et = es_elegible_para_rd_remoto(
        ubicaciones_texto="Remote LATAM",
        applicant_locations=loc_reqs,
        titulo=puesto,
        descripcion=desc,
    )
    if not elegible:
        return None

    sal_mostrado, sueldo_num = ("A convenir", 0)
    bs = jp.get("baseSalary")
    if isinstance(bs, dict):
        val = bs.get("value") if isinstance(bs.get("value"), dict) else bs
        sal_mostrado, sueldo_num = construir_salario_estandar(
            min_val=val.get("minValue") or val.get("value"),
            max_val=val.get("maxValue"),
            currency=bs.get("currency") or "USD",
            unit=val.get("unitText") or "",
        )
    elif re.search(r"(\$\s*[\d,]{3,}|[\d,]+\s*usd)", desc, re.I):
        m_sal = re.search(r"((?:US)?\$\s*[\d,]{3,}(?:k)?(?:\s*(?:-|to|–|a)\s*(?:US)?\$?\s*[\d,]{3,}(?:k)?)?(?:\s*(?:USD|/|per\s+month|monthly|hr|hour))?)", desc, re.I)
        if m_sal:
            sal_mostrado, sueldo_num = construir_salario_estandar(texto_raw=m_sal.group(1), currency="USD")

    horario = normalizar_horario_estandar(jp.get("employmentType") or "Tiempo Completo")
    id_of = generar_id_estable("weremoto", url_oferta)

    return {
        "dt_pub": dt_pub,
        "vacante": construir_vacante_estandar(
            id_oferta=id_of,
            puesto=puesto,
            empresa=empresa,
            ubicacion=ubicacion_et,
            provincia="Remoto",
            ciudad="LATAM / EE. UU.",
            pais="Remoto (EE. UU. / LATAM)",
            modalidad="Remoto",
            horario=horario,
            salario_mostrado=sal_mostrado,
            sueldo=sueldo_num,
            descripcion=desc,
            fecha_publicacion=fecha_pub,
            url_oferta=url_oferta,
            url_postular=url_oferta,
            portal="WeRemoto",
            fecha_expiracion=fecha_exp,
            etiquetas=["Remoto", "LATAM", "USD"],
        ),
    }


def ejecutar_scraping_weremoto(
    dias_max: int = 30,
    max_paginas: int = 3,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    vacantes: List[Dict[str, Any]] = []
    urls_vistas = set()

    print(f"[WeRemoto] Iniciando extracción (páginas={max_paginas}, días={dias_max}, límite={limite or 'sin límite'})...")
    for pag in range(1, max_paginas + 1):
        url_pag = f"{BASE_URL}/" if pag == 1 else f"{BASE_URL}/?page={pag}"
        html = fetch_text(session, url_pag)
        if not html:
            break
        enlaces = _extraer_enlaces_weremoto(html)
        nuevos = [u for u in enlaces if u not in urls_vistas]
        if not nuevos:
            break

        for url_of in nuevos:
            urls_vistas.add(url_of)
            h_det = fetch_text(session, url_of)
            if not h_det:
                continue
            parsed = _parsear_detalle_weremoto(h_det, url_of)
            if not parsed:
                continue
            if not es_fecha_en_rango(parsed["dt_pub"], dias_max):
                continue

            vac = parsed["vacante"]
            if not coincide_provincia_filtro(vac, provincia_filtro):
                continue

            vacantes.append(vac)
            print(f"  + [{len(vacantes)}] {vac['puesto']} | {vac['empresa']} ({vac['formato_sueldo']})")
            if limite > 0 and len(vacantes) >= limite:
                return enriquecer_con_ia_si_aplica(vacantes, usar_ai)
            time.sleep(0.18)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para WeRemoto (weremoto.com)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=3,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_weremoto(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="WeRemoto",
        url_origen=f"{BASE_URL}/",
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[WeRemoto] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()
