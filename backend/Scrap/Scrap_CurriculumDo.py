#!/usr/bin/env python3
"""
Scraper para Curriculum.do Empleos (https://www.curriculum.do/empleos).
Listado SSR con las vacantes directas de empleadores dominicanos (el bloque agregador de
Careerjet carga por JavaScript y se omite). Cada ficha `/empleos/<slug>-<hash>` expone un
bloque `JobPosting` en JSON-LD con salario, modalidad, jornada y nivel.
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
    fetch_text,
    generar_id_estable,
    guardar_vacantes_atomico,
    inferir_provincia_ciudad_rd,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

BASE_URL = "https://www.curriculum.do"
LISTADO = f"{BASE_URL}/empleos"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_curriculumdo.json")

_RE_FICHA = re.compile(r"^/empleos/[a-z0-9-]+-[a-f0-9]{6}$")


def _extraer_fichas(html: str) -> List[str]:
    soup = BeautifulSoup(html, "html.parser")
    enlaces: List[str] = []
    vistos = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if _RE_FICHA.match(href):
            full = urljoin(BASE_URL, href)
            if full not in vistos:
                vistos.add(full)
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
        m_loc = re.search(r"(?:Ubicaci[oó]n|Lugar|Ciudad)\s*:\s*([^\n•]+)", desc, re.I)
        if m_loc:
            loc_raw = m_loc.group(1).strip().rstrip(".")
    provincia, ciudad = inferir_provincia_ciudad_rd(loc_raw or "Santo Domingo")

    employment = jp.get("employmentType")
    if isinstance(employment, list):
        employment = " ".join(str(x) for x in employment)
    horario = normalizar_horario_estandar(employment or "Tiempo Completo")

    desc_blob = f"{desc} {str(jp.get('jobLocationType') or '')}".lower()
    if "telecommute" in desc_blob or "remoto" in desc_blob:
        modalidad = "Remoto"
    elif "híbrido" in desc_blob or "hibrido" in desc_blob:
        modalidad = "Híbrido"
    else:
        modalidad = "Presencial"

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
        m_sal = re.search(r"(RD\$|US\$|\$)\s?([\d.,]{3,10}k?(?:\s*(?:–|-|a|hasta)\s?(?:RD\$|US\$|\$)?\s?[\d.,]{3,10}k?)?(?:\s*/\s*mes)?)", desc, re.I)
        if m_sal:
            cur = "USD" if "US" in m_sal.group(1).upper() else "DOP"
            sal_mostrado, sueldo_num = construir_salario_estandar(texto_raw=m_sal.group(0), currency=cur)

    telefono = extraer_telefono_o_wa(desc)
    email = extraer_email(desc)

    m_id = re.search(r"-([a-f0-9]{6})/?$", url_oferta)
    id_of = generar_id_estable("curriculumdo", url_oferta, m_id.group(1) if m_id else None)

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
        portal="Curriculum.do",
        telefono=telefono,
        email=email,
        fecha_expiracion=fecha_exp,
        etiquetas=[modalidad, provincia] if provincia else [modalidad],
    )
    return {"dt_pub": dt_pub, "vacante": vacante}


def ejecutar_scraping_curriculumdo(
    dias_max: int = 90,
    max_paginas: int = 1,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    vacantes: List[Dict[str, Any]] = []
    urls_vistas = set()

    print(f"[Curriculum.do] Iniciando extracción (días={dias_max}, límite={limite or 'sin límite'})...")
    html = fetch_text(session, LISTADO)
    if not html:
        return []

    for url_of in _extraer_fichas(html):
        if url_of in urls_vistas:
            continue
        urls_vistas.add(url_of)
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
            break
        time.sleep(0.25)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para Curriculum.do Empleos RD (curriculum.do/empleos)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=1,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_curriculumdo(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="Curriculum.do",
        url_origen=LISTADO,
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[Curriculum.do] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()