#!/usr/bin/env python3
"""
Scraper para Los Clasificados RD (https://losclasificadosrd.com/buscar-empleo/).
WordPress con plugin de bolsa de trabajo: el listado se obtiene de la REST API pública
`/wp/v2/job-listings` (300+ vacantes activas) y cada ficha `/trabajo/<slug>/` expone un
bloque `JobPosting` en JSON-LD con título, empresa, ubicación, salario y vigencia.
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
    es_fecha_en_rango,
    extraer_email,
    extraer_telefono_o_wa,
    extraer_json_ld_job_postings,
    fetch_json,
    fetch_text,
    generar_id_estable,
    guardar_vacantes_atomico,
    inferir_provincia_ciudad_rd,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

BASE_URL = "https://losclasificadosrd.com"
API_LISTINGS = f"{BASE_URL}/wp-json/wp/v2/job-listings"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_losclasificadosrd.json")
PAGE_SIZE = 100


def _convertir_jobposting(jp: Dict[str, Any], url_oferta: str) -> Optional[Dict[str, Any]]:
    puesto = str(jp.get("title") or "").strip()
    if len(puesto) < 4:
        return None

    org = jp.get("hiringOrganization")
    empresa = (org.get("name") if isinstance(org, dict) else str(org or "")).strip() or "Confidencial"

    desc = limpiar_html_texto(jp.get("description") or "")
    if not desc:
        desc = f"Oportunidad laboral para el puesto de {puesto} en {empresa}."

    fecha_pub, dt_pub = parsear_fecha_iso(jp.get("datePosted"))
    fecha_exp, _ = parsear_fecha_iso(jp.get("validThrough")) if jp.get("validThrough") else ("", None)

    loc_raw = ""
    jl = jp.get("jobLocation")
    if isinstance(jl, list) and jl:
        jl = jl[0]
    if isinstance(jl, dict):
        addr = jl.get("address")
        if isinstance(addr, dict):
            loc_raw = ", ".join(p for p in [addr.get("addressLocality"), addr.get("addressRegion")] if p)
        elif isinstance(addr, str):
            loc_raw = addr
    if not loc_raw:
        m_loc = re.search(r"(?:Ubicaci[oó]n|Lugar|Sector|Zona)\s*:\s*([^\n•]+)", desc, re.I)
        if m_loc:
            loc_raw = m_loc.group(1).strip().rstrip(".")
    provincia, ciudad = inferir_provincia_ciudad_rd(loc_raw or "Santo Domingo")

    employment = jp.get("employmentType")
    if isinstance(employment, list):
        employment = " ".join(str(x) for x in employment)
    horario = normalizar_horario_estandar(employment or "Tiempo Completo")

    desc_blob = f"{desc} {str(jp.get('jobLocationType') or '')}".lower()
    modalidad = "Remoto" if ("telecommute" in desc_blob or "remoto" in desc_blob or "home office" in desc_blob) else "Presencial"

    sal_mostrado, sueldo_num = ("A convenir", 0)
    bs = jp.get("baseSalary")
    if isinstance(bs, dict):
        val = bs.get("value") if isinstance(bs.get("value"), dict) else bs
        if isinstance(val, dict):
            sal_mostrado, sueldo_num = construir_salario_estandar(
                min_val=val.get("minValue") or val.get("value"),
                max_val=val.get("maxValue"),
                currency=bs.get("currency") or "DOP",
                unit=val.get("unitText") or "",
            )
    if sueldo_num == 0:
        m_sal = re.search(r"((?:RD|US)?\$\s?[\d.,]{4,12}(?:\s*(?:a|-|hasta|al?)\s*(?:RD|US)?\$?\s?[\d.,]{4,12})?)", desc, re.I)
        if m_sal:
            sal_mostrado, sueldo_num = construir_salario_estandar(
                texto_raw=m_sal.group(1),
                currency="DOP" if "US" not in m_sal.group(1).upper() else "USD",
            )

    telefono = extraer_telefono_o_wa(desc)
    email = extraer_email(desc)

    ident = jp.get("identifier")
    id_nativo = None
    if isinstance(ident, dict):
        m_pid = re.search(r"p=(\d+)", str(ident.get("value") or ""))
        if m_pid:
            id_nativo = m_pid.group(1)
    if not id_nativo:
        m_url = re.search(r"/trabajo/([a-z0-9-]+)", url_oferta)
        id_nativo = m_url.group(1)[:60] if m_url else None

    id_of = generar_id_estable("losclasificadosrd", url_oferta, id_nativo)

    requisitos = []
    m_req = re.search(r"(?:Requisitos|Perfil|Se requiere|Buscamos)[^\n]*\n((?:[•\-–]\s?[^\n]+\n?){1,10})", desc, re.I)
    if m_req:
        for ln in m_req.group(1).splitlines():
            s = ln.strip("•-– ").strip()
            if len(s) >= 8:
                requisitos.append(s)

    vacante = construir_vacante_estandar(
        id_oferta=id_of,
        puesto=puesto,
        empresa=empresa,
        ubicacion=loc_raw or f"{ciudad}, {provincia}",
        provincia=provincia,
        ciudad=ciudad,
        pais="República Dominicana",
        modalidad=modalidad,
        horario=horario,
        salario_mostrado=sal_mostrado,
        sueldo=sueldo_num,
        descripcion=desc,
        fecha_publicacion=fecha_pub,
        url_oferta=url_oferta,
        url_postular=url_oferta,
        portal="Los Clasificados RD",
        telefono=telefono,
        email=email,
        requisitos=requisitos[:12],
        fecha_expiracion=fecha_exp,
        etiquetas=[modalidad, provincia] if provincia else [modalidad],
    )
    return {"dt_pub": dt_pub, "vacante": vacante}


def ejecutar_scraping_losclasificadosrd(
    dias_max: int = 30,
    max_paginas: int = 4,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    vacantes: List[Dict[str, Any]] = []
    ids_vistos = set()

    print(f"[Los Clasificados RD] Iniciando extracción vía REST WP (páginas={max_paginas}, días={dias_max}, límite={limite or 'sin límite'})...")
    for pag in range(1, max_paginas + 1):
        url = f"{API_LISTINGS}?per_page={PAGE_SIZE}&page={pag}&orderby=date&order=desc&_fields=id,slug,link,date"
        datos = fetch_json(session, url)
        if not isinstance(datos, list) or not datos:
            break

        for item in datos:
            jid = str(item.get("id") or "")
            link = str(item.get("link") or "").strip()
            if not jid or not link or jid in ids_vistos:
                continue
            ids_vistos.add(jid)

            url_of = urljoin(BASE_URL, link)
            h_det = fetch_text(session, url_of)
            if not h_det:
                continue
            jps = extraer_json_ld_job_postings(h_det)
            if not jps:
                continue
            parsed = _convertir_jobposting(jps[0], url_of)
            if not parsed:
                continue
            if not es_fecha_en_rango(parsed["dt_pub"], dias_max):
                continue
            vac = parsed["vacante"]
            if not coincide_provincia_filtro(vac, provincia_filtro):
                continue
            vacantes.append(vac)
            print(f"  + [{len(vacantes)}] {vac['puesto']} | {vac['empresa']} | {vac['formato_sueldo']} ({vac['formato_ubicacion']})")
            if limite > 0 and len(vacantes) >= limite:
                return enriquecer_con_ia_si_aplica(vacantes, usar_ai)
            time.sleep(0.25)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para Los Clasificados RD (losclasificadosrd.com)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=4,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_losclasificadosrd(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="Los Clasificados RD",
        url_origen=f"{BASE_URL}/buscar-empleo/",
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[Los Clasificados RD] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()