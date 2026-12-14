#!/usr/bin/env python3
"""
Scraper para Aworkado - República Dominicana (https://aworkado.co/remote/dominican-republic).
Listado SSR paginado (`?page=N`) con ~200 vacantes remotas abiertas explícitamente a personas
residentes en República Dominicana. Cada ficha `/job/<slug>-<id>` expone `JobPosting` JSON-LD
con salarios en USD, nivel de experiencia y requisitos de ubicación.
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
    extraer_json_ld_job_postings,
    fetch_text,
    generar_id_estable,
    guardar_vacantes_atomico,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

BASE_URL = "https://aworkado.co"
LISTADO_RD = f"{BASE_URL}/remote/dominican-republic"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_aworkado.json")

_RE_FICHA = re.compile(r"^/job/[a-z0-9-]+-\d+$")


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
    if sueldo_num == 0:
        m_sal = re.search(r"(US\$|\$)\s?([\d.,]+[kK]?(?:\s*(?:-|–|a|to|hasta)\s?(?:US\$|\$)?\s?[\d.,]+[kK]?)?(?:\s*/\s*(?:hour|hr|año|year|mes|month))?)", desc)
        if m_sal:
            sal_mostrado, sueldo_num = construir_salario_estandar(texto_raw=m_sal.group(0), currency="USD")

    employment = jp.get("employmentType")
    if isinstance(employment, list):
        employment = " ".join(str(x) for x in employment)
    horario = normalizar_horario_estandar(employment or "Tiempo Completo")

    experiencia = jp.get("experienceRequirements")
    exp_txt = ""
    if isinstance(experiencia, dict):
        exp_txt = str(experiencia.get("name") or experiencia.get("minWidth") or "")
    elif isinstance(experiencia, str):
        exp_txt = experiencia

    m_id = re.search(r"-(\d+)/?$", url_oferta)
    id_of = generar_id_estable("aworkado", url_oferta, m_id.group(1) if m_id else None)

    etiquetas = ["Remoto", "RD"]
    if exp_txt:
        etiquetas.append(exp_txt)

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
        url_postular=str(jp.get("url") or url_oferta),
        portal="Aworkado",
        email=extraer_email(desc),
        fecha_expiracion=fecha_exp,
        etiquetas=etiquetas,
    )
    return {"dt_pub": dt_pub, "vacante": vacante}


def ejecutar_scraping_aworkado(
    dias_max: int = 30,
    max_paginas: int = 5,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    vacantes: List[Dict[str, Any]] = []
    urls_vistas = set()

    print(f"[Aworkado RD] Iniciando extracción (páginas={max_paginas}, días={dias_max}, límite={limite or 'sin límite'})...")
    for pag in range(1, max_paginas + 1):
        url_pag = LISTADO_RD if pag == 1 else f"{LISTADO_RD}?page={pag}"
        html = fetch_text(session, url_pag)
        if not html:
            break
        fichas = _extraer_fichas(html)
        if not fichas:
            break

        for url_of in fichas:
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
            print(f"  + [{len(vacantes)}] {vac['puesto']} | {vac['empresa']} | {vac['formato_sueldo']}")
            if limite > 0 and len(vacantes) >= limite:
                return enriquecer_con_ia_si_aplica(vacantes, usar_ai)
            time.sleep(0.25)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para Aworkado - vacantes remotas abiertas a RD (aworkado.co)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=5,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_aworkado(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="Aworkado",
        url_origen=LISTADO_RD,
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[Aworkado RD] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()