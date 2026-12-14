#!/usr/bin/env python3
"""
Scraper para RemoteJobs.lat (https://remotejobs.lat).
Combina ofertas específicas para República Dominicana y el listado general LATAM con salarios en USD.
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

BASE_URL = "https://remotejobs.lat"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_remotejobslat.json")


def _extraer_enlaces_remotejobslat(html: str) -> List[str]:
    soup = BeautifulSoup(html, "html.parser")
    enlaces: List[str] = []
    vistos = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).split("?")[0].strip()
        if "/es/job-offers/" in href:
            full = urljoin(BASE_URL, href.rstrip("/"))
            if full not in vistos:
                vistos.add(full)
                enlaces.append(full)
    return enlaces


def _parsear_detalle_remotejobslat(
    html: str,
    url_oferta: str,
    forzar_elegible_rd: bool = False,
) -> Optional[Dict[str, Any]]:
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
    elif not isinstance(loc_reqs, list):
        loc_reqs = []

    if forzar_elegible_rd:
        ubicacion_et = "Remoto (RD / LATAM)"
    else:
        elegible, ubicacion_et = es_elegible_para_rd_remoto(
            ubicaciones_texto="LATAM",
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

    horario = normalizar_horario_estandar(jp.get("employmentType") or "Tiempo Completo")
    m_id = re.search(r"/job-offers/(\d+)", url_oferta)
    id_of = generar_id_estable("rjl", url_oferta, m_id.group(1) if m_id else None)

    return {
        "dt_pub": dt_pub,
        "vacante": construir_vacante_estandar(
            id_oferta=id_of,
            puesto=puesto,
            empresa=empresa,
            ubicacion=ubicacion_et,
            provincia="Remoto",
            ciudad="República Dominicana" if forzar_elegible_rd else "LATAM",
            pais="Remoto (EE. UU. / LATAM)",
            modalidad="Remoto",
            horario=horario,
            salario_mostrado=sal_mostrado,
            sueldo=sueldo_num,
            descripcion=desc,
            fecha_publicacion=fecha_pub,
            url_oferta=url_oferta,
            url_postular=url_oferta,
            portal="RemoteJobs.lat",
            fecha_expiracion=fecha_exp,
            etiquetas=["Remoto", "LATAM", "USD"],
        ),
    }


def ejecutar_scraping_remotejobslat(
    dias_max: int = 30,
    max_paginas: int = 3,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    vacantes: List[Dict[str, Any]] = []
    urls_vistas = set()

    # Lista priorizada: ofertas explícitas para República Dominicana + páginas generales LATAM
    paginas_fuente: List[Tuple[str, bool]] = [(f"{BASE_URL}/es/country/republica-dominicana", True)]
    for p in range(1, max_paginas + 1):
        paginas_fuente.append((f"{BASE_URL}/es?page={p}", False))

    print(f"[RemoteJobs.lat] Iniciando extracción (páginas={max_paginas}, días={dias_max}, límite={limite or 'sin límite'})...")
    for url_pag, es_rd in paginas_fuente:
        html = fetch_text(session, url_pag)
        if not html:
            continue
        enlaces = _extraer_enlaces_remotejobslat(html)
        for url_of in enlaces:
            if url_of in urls_vistas:
                continue
            urls_vistas.add(url_of)

            h_det = fetch_text(session, url_of)
            if not h_det:
                continue
            parsed = _parsear_detalle_remotejobslat(h_det, url_of, forzar_elegible_rd=es_rd)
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
            time.sleep(0.18)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para RemoteJobs.lat (remotos RD y LATAM)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=3,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_remotejobslat(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="RemoteJobs.lat",
        url_origen=f"{BASE_URL}/es/country/republica-dominicana",
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[RemoteJobs.lat] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()
