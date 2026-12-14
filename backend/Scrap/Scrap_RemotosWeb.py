#!/usr/bin/env python3
"""
Scraper unificado para portales web remotos con `JobPosting` JSON-LD compatibles con RD:
- DailyRemote Worldwide (https://dailyremote.com/remote-worldwide-jobs)
- RemotoJob (https://remotojob.com/) filtrando estrictamente ofertas Worldwide/LATAM/RD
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

DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_remotos_web.json")


def _parsear_job_posting_web(
    html: str,
    url_oferta: str,
    portal_nombre: str,
    prefijo_id: str,
    es_worldwide_feed: bool = False,
) -> Optional[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    jps = extraer_json_ld_job_postings(html)
    if not jps:
        return None
    jp = jps[0]

    puesto = jp.get("title") or (soup.find("h1").get_text(" ", strip=True) if soup.find("h1") else "")
    if not puesto:
        return None

    org = jp.get("hiringOrganization")
    empresa = (org.get("name") if isinstance(org, dict) else str(org or "")).strip() or "Confidencial"
    desc = limpiar_html_texto(jp.get("description") or "")
    fecha_pub, dt_pub = parsear_fecha_iso(jp.get("datePosted"))
    fecha_exp, _ = parsear_fecha_iso(jp.get("validThrough")) if jp.get("validThrough") else ("", None)

    loc_reqs = jp.get("applicantLocationRequirements")
    if isinstance(loc_reqs, dict):
        loc_reqs = [loc_reqs]
    elif isinstance(loc_reqs, str):
        loc_reqs = [loc_reqs]
    elif not isinstance(loc_reqs, list):
        loc_reqs = []

    ubic_hint = "Worldwide" if es_worldwide_feed and not loc_reqs else ""
    elegible, ubicacion_et = es_elegible_para_rd_remoto(
        ubicaciones_texto=ubic_hint,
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
    m_id = re.search(r"-(\d+)(?:[/?#]|$)", url_oferta)
    id_of = generar_id_estable(prefijo_id, url_oferta, m_id.group(1) if m_id else None)

    return {
        "dt_pub": dt_pub,
        "vacante": construir_vacante_estandar(
            id_oferta=id_of,
            puesto=puesto,
            empresa=empresa,
            ubicacion=ubicacion_et,
            provincia="Remoto",
            ciudad="Worldwide" if "worldwide" in ubicacion_et.lower() else "LATAM / Internacional",
            pais="Remoto (Internacional / RD)",
            modalidad="Remoto",
            horario=horario,
            salario_mostrado=sal_mostrado,
            sueldo=sueldo_num,
            descripcion=desc,
            fecha_publicacion=fecha_pub,
            url_oferta=url_oferta,
            url_postular=url_oferta,
            portal=portal_nombre,
            fecha_expiracion=fecha_exp,
            etiquetas=["Remoto", "Worldwide", "USD"],
        ),
    }


def _recolectar_dailyremote(
    session,
    dias_max: int,
    max_paginas: int,
    cuota: int,
) -> List[Dict[str, Any]]:
    base = "https://dailyremote.com"
    items: List[Dict[str, Any]] = []
    vistos = set()

    for pag in range(1, max_paginas + 1):
        url_pag = f"{base}/remote-worldwide-jobs?page={pag}"
        html = fetch_text(session, url_pag)
        if not html:
            break
        soup = BeautifulSoup(html, "html.parser")
        enlaces = []
        for a in soup.find_all("a", href=True):
            href = str(a["href"]).split("?")[0].strip()
            if "/remote-job/" in href:
                full = urljoin(base, href)
                if full not in vistos:
                    vistos.add(full)
                    enlaces.append(full)
        if not enlaces:
            break

        for url_of in enlaces:
            h_det = fetch_text(session, url_of)
            if not h_det:
                continue
            parsed = _parsear_job_posting_web(
                h_det,
                url_of,
                portal_nombre="DailyRemote",
                prefijo_id="daily",
                es_worldwide_feed=True,
            )
            if not parsed or not es_fecha_en_rango(parsed["dt_pub"], dias_max):
                continue
            items.append(parsed["vacante"])
            print(f"  + [DailyRemote #{len(items)}] {parsed['vacante']['puesto']} | {parsed['vacante']['empresa']}")
            if cuota > 0 and len(items) >= cuota:
                return items
            time.sleep(0.18)
    return items


def _recolectar_remotojob(
    session,
    dias_max: int,
    max_paginas: int,
    cuota: int,
) -> List[Dict[str, Any]]:
    base = "https://remotojob.com"
    items: List[Dict[str, Any]] = []
    vistos = set()

    for pag in range(1, max_paginas + 1):
        url_pag = f"{base}/" if pag == 1 else f"{base}/page/{pag}/"
        html = fetch_text(session, url_pag)
        if not html:
            break
        soup = BeautifulSoup(html, "html.parser")
        enlaces = []
        for a in soup.find_all("a", href=True):
            href = str(a["href"]).split("?")[0].strip()
            if "/oferta/" in href:
                full = urljoin(base, href)
                if full not in vistos:
                    vistos.add(full)
                    enlaces.append(full)
        if not enlaces:
            break

        for url_of in enlaces:
            h_det = fetch_text(session, url_of)
            if not h_det:
                continue
            parsed = _parsear_job_posting_web(
                h_det,
                url_of,
                portal_nombre="RemotoJob",
                prefijo_id="remjob",
                es_worldwide_feed=False,
            )
            if not parsed or not es_fecha_en_rango(parsed["dt_pub"], dias_max):
                continue
            items.append(parsed["vacante"])
            print(f"  + [RemotoJob #{len(items)}] {parsed['vacante']['puesto']} | {parsed['vacante']['empresa']}")
            if cuota > 0 and len(items) >= cuota:
                return items
            time.sleep(0.18)
    return items


def ejecutar_scraping_remotos_web(
    dias_max: int = 30,
    max_paginas: int = 2,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    cuota = max(5, (limite + 1) // 2) if limite > 0 else 0

    print(f"[Remotos Web] Extrayendo DailyRemote Worldwide + RemotoJob (páginas={max_paginas}, límite={limite or 'sin límite'})...")
    vacantes: List[Dict[str, Any]] = []
    vacantes.extend(_recolectar_dailyremote(session, dias_max, max_paginas, cuota))
    restante = max(0, limite - len(vacantes)) if limite > 0 else 0
    if limite == 0 or restante > 0:
        vacantes.extend(_recolectar_remotojob(session, dias_max, max_paginas, restante))

    vacantes = [v for v in vacantes if coincide_provincia_filtro(v, provincia_filtro)]
    if limite > 0:
        vacantes = vacantes[:limite]

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para DailyRemote Worldwide + RemotoJob",
        output_default=DEFAULT_OUTPUT,
        paginas_default=2,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_remotos_web(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="Remotos Web (DailyRemote / RemotoJob)",
        url_origen="https://dailyremote.com/remote-worldwide-jobs",
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[Remotos Web] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()
