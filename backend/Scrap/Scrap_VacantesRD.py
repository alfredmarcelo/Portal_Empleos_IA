#!/usr/bin/env python3
"""
Scraper para Vacantes RD (https://www.vacantesrd.com/vacantes).
Extrae el listado paginado y cada ficha completa mediante `JobPosting` JSON-LD + respaldo HTML.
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
    extraer_json_ld_job_postings,
    fetch_text,
    generar_id_estable,
    guardar_vacantes_atomico,
    inferir_provincia_ciudad_rd,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

BASE_URL = "https://www.vacantesrd.com"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_vacantesrd.json")


def _extraer_enlaces_pagina(html: str) -> List[str]:
    soup = BeautifulSoup(html, "html.parser")
    enlaces: List[str] = []
    vistos = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if re.match(r"^(?:https?://(?:www\.)?vacantesrd\.com)?/vacantes/[a-z0-9\-]+$", href, re.I):
            full = urljoin(BASE_URL, href.split("?")[0].rstrip("/"))
            if full not in vistos:
                vistos.add(full)
                enlaces.append(full)
    return enlaces


def _parsear_detalle_vacantesrd(html: str, url_oferta: str) -> Optional[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    jps = extraer_json_ld_job_postings(html)
    jp = jps[0] if jps else {}

    h1 = soup.find("h1")
    puesto = jp.get("title") or (h1.get_text(" ", strip=True) if h1 else "")
    if not puesto:
        return None

    org = jp.get("hiringOrganization")
    empresa = (org.get("name") if isinstance(org, dict) else str(org or "")).strip() or "Confidencial"

    desc_raw = jp.get("description") or ""
    if not desc_raw:
        main_el = soup.find("main") or soup.body
        desc_raw = main_el.get_text("\n", strip=True) if main_el else ""
    desc = limpiar_html_texto(desc_raw)

    fecha_pub, dt_pub = parsear_fecha_iso(jp.get("datePosted"))
    fecha_exp, _ = parsear_fecha_iso(jp.get("validThrough")) if jp.get("validThrough") else ("", None)

    loc_raw = ""
    jl = jp.get("jobLocation")
    if isinstance(jl, list) and jl:
        jl = jl[0]
    if isinstance(jl, dict):
        addr = jl.get("address") or {}
        if isinstance(addr, dict):
            loc_raw = ", ".join(p for p in [addr.get("addressLocality"), addr.get("addressRegion")] if p)
    if not loc_raw:
        m_loc = re.search(r"(?:Ubicaci[oó]n|Lugar|Ciudad)\s*:\s*([^\n•]+)", desc, re.I)
        if m_loc:
            loc_raw = m_loc.group(1).strip().rstrip(".")
    provincia, ciudad = inferir_provincia_ciudad_rd(loc_raw or "Santo Domingo")

    modalidad_txt = f"{jp.get('jobLocationType', '')} {desc[:400]}".lower()
    modalidad = "Remoto" if ("telecommute" in modalidad_txt or "remoto" in modalidad_txt) else ("Híbrido" if "híbrido" in modalidad_txt or "hibrido" in modalidad_txt else "Presencial")
    horario = normalizar_horario_estandar(jp.get("employmentType") or "Tiempo Completo")

    sal_mostrado, sueldo_num = ("A convenir", 0)
    bs = jp.get("baseSalary")
    if isinstance(bs, dict):
        val = bs.get("value") if isinstance(bs.get("value"), dict) else bs
        sal_mostrado, sueldo_num = construir_salario_estandar(
            min_val=val.get("minValue") or val.get("value"),
            max_val=val.get("maxValue"),
            currency=bs.get("currency") or "DOP",
            unit=val.get("unitText") or "",
        )
    elif re.search(r"(RD\$|US\$|\$\s?[\d,]{4,})", desc):
        m_sal = re.search(r"((?:RD|US)?\$\s*[\d,]{3,}(?:\s*(?:a|-|hasta)\s*(?:RD|US)?\$?\s*[\d,]{3,})?)", desc, re.I)
        if m_sal:
            sal_mostrado, sueldo_num = construir_salario_estandar(texto_raw=m_sal.group(1), currency="DOP")

    m_slug_id = re.search(r"-([a-z0-9]{4,10})$", url_oferta.rstrip("/"), re.I)
    id_of = generar_id_estable("vrd", url_oferta, m_slug_id.group(1) if m_slug_id else None)

    return {
        "dt_pub": dt_pub,
        "vacante": construir_vacante_estandar(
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
            portal="VacantesRD",
            fecha_expiracion=fecha_exp,
            etiquetas=[modalidad, provincia] if provincia else [modalidad],
        ),
    }


def ejecutar_scraping_vacantesrd(
    dias_max: int = 30,
    max_paginas: int = 6,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    vacantes: List[Dict[str, Any]] = []
    urls_vistas = set()

    print(f"[VacantesRD] Iniciando extracción (páginas={max_paginas}, días={dias_max}, límite={limite or 'sin límite'})...")
    for pag in range(1, max_paginas + 1):
        url_pag = f"{BASE_URL}/vacantes?page={pag}"
        html = fetch_text(session, url_pag)
        if not html:
            break
        enlaces = _extraer_enlaces_pagina(html)
        nuevos = [u for u in enlaces if u not in urls_vistas]
        if not nuevos:
            break

        for url_of in nuevos:
            urls_vistas.add(url_of)
            h_det = fetch_text(session, url_of)
            if not h_det:
                continue
            parsed = _parsear_detalle_vacantesrd(h_det, url_of)
            if not parsed:
                continue
            if not es_fecha_en_rango(parsed["dt_pub"], dias_max):
                continue

            vac = parsed["vacante"]
            if not coincide_provincia_filtro(vac, provincia_filtro):
                continue

            vacantes.append(vac)
            print(f"  + [{len(vacantes)}] {vac['puesto']} | {vac['empresa']} ({vac['formato_ubicacion']})")
            if limite > 0 and len(vacantes) >= limite:
                return enriquecer_con_ia_si_aplica(vacantes, usar_ai)
            time.sleep(0.2)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para VacantesRD (vacantesrd.com)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=6,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_vacantesrd(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="VacantesRD",
        url_origen=f"{BASE_URL}/vacantes",
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[VacantesRD] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()
