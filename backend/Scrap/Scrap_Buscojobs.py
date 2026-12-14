#!/usr/bin/env python3
"""
Scraper para Buscojobs República Dominicana (https://www.buscojobs.com.do/ofertas).
Extrae las ofertas desde `__NEXT_DATA__` y enriquece cada ficha desde su `JobPosting` JSON-LD.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from typing import Any, Dict, List, Optional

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
    guardar_vacantes_atomico,
    inferir_provincia_ciudad_rd,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

BASE_URL = "https://www.buscojobs.com.do"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_buscojobs.json")


def _extraer_next_data_ofertas(html: str) -> List[Dict[str, Any]]:
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
        return data.get("props", {}).get("pageProps", {}).get("resultadosIniciales", {}).get("ofertas", []) or []
    except Exception:
        return []


def _construir_slug_buscojobs(cargo: str) -> str:
    txt = unicodedata.normalize("NFD", str(cargo or "oferta")).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", "-", txt.lower()).strip("-")
    return s[:70] or "oferta"


def _obtener_detalle_buscojobs(session, id_oferta: Any, cargo: str = "") -> Dict[str, Any]:
    slug = _construir_slug_buscojobs(cargo)
    url_fallback = f"{BASE_URL}/{slug}-ID-{id_oferta}"
    html = fetch_text(session, url_fallback, reintentos=1)
    if not html:
        return {"url_canon": url_fallback}

    soup = BeautifulSoup(html, "html.parser")
    canon_tag = soup.find("link", rel="canonical")
    url_canon = canon_tag.get("href").strip() if canon_tag and canon_tag.get("href") else url_fallback

    jps = extraer_json_ld_job_postings(html)
    jp = jps[0] if jps else {}
    return {"url_canon": url_canon, "jp": jp}


def _mapear_oferta_buscojobs(item: Dict[str, Any], det: Dict[str, Any]) -> Dict[str, Any]:
    id_oferta = item.get("IdOferta")
    jp = det.get("jp") or {}

    puesto = jp.get("title") or item.get("CargoVacante") or "Puesto de empleo"
    empresa_jp = (jp.get("hiringOrganization") or {}).get("name") if isinstance(jp.get("hiringOrganization"), dict) else ""
    empresa = item.get("NombreEmpresa") or empresa_jp or ("Confidencial" if item.get("Confidencial") else "Confidencial")

    depto = ((item.get("Departamento") or {}).get("Nombre") or "").strip()
    ciudad_raw = ((item.get("Ciudad") or {}).get("Nombre") or "").strip()
    ubic_raw = ", ".join(p for p in dict.fromkeys([ciudad_raw, depto]) if p) or "Santo Domingo"
    provincia, ciudad = inferir_provincia_ciudad_rd(ubic_raw)
    if depto and depto not in ("República Dominicana", ""):
        provincia = depto

    es_remoto = bool(item.get("PermiteTeletrabajo"))
    es_hibrido = bool(item.get("PermiteTrabajoHibrido"))
    modalidad = "Remoto" if es_remoto else ("Híbrido" if es_hibrido else "Presencial")

    desc_raw = jp.get("description") or item.get("Descripcion") or ""
    horario_raw = jp.get("workHours") or jp.get("employmentType") or (
        "Horario Flexible" if item.get("PermiteHorarioFlexible") else "Tiempo Completo"
    )
    horario = normalizar_horario_estandar(horario_raw)

    fecha_pub, _ = parsear_fecha_iso(jp.get("datePosted") or item.get("FechaInicio"))
    fecha_exp, _ = parsear_fecha_iso(jp.get("validThrough")) if jp.get("validThrough") else ("", None)

    skills_raw = jp.get("skills")
    requisitos: List[str] = []
    if isinstance(skills_raw, list):
        requisitos = [str(s).strip() for s in skills_raw if str(s).strip()]
    elif isinstance(skills_raw, str) and skills_raw.strip():
        requisitos = [s.strip() for s in skills_raw.split(",") if s.strip()]

    edu = jp.get("educationRequirements")
    req_edu = edu.get("credentialCategory", "") if isinstance(edu, dict) else str(edu or "")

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

    url_final = det.get("url_canon") or f"{BASE_URL}/oferta-ID-{id_oferta}"
    return construir_vacante_estandar(
        id_oferta=f"busco_{id_oferta}",
        puesto=puesto,
        empresa=empresa,
        ubicacion=f"{ciudad}, {provincia}" if ciudad != provincia else provincia,
        provincia=provincia,
        ciudad=ciudad,
        pais="República Dominicana",
        modalidad=modalidad,
        horario=horario,
        salario_mostrado=sal_mostrado,
        sueldo=sueldo_num,
        descripcion=limpiar_html_texto(desc_raw),
        fecha_publicacion=fecha_pub,
        url_oferta=url_final,
        url_postular=url_final,
        portal="Buscojobs RD",
        requisitos=requisitos,
        etiquetas=requisitos[:6] + ([modalidad] if modalidad != "Presencial" else []),
        fecha_expiracion=fecha_exp,
        requisitos_educativos=req_edu,
    )


def ejecutar_scraping_buscojobs(
    dias_max: int = 30,
    max_paginas: int = 5,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    vacantes: List[Dict[str, Any]] = []
    vistos = set()

    print(f"[Buscojobs RD] Iniciando extracción (páginas={max_paginas}, días={dias_max}, límite={limite or 'sin límite'})...")
    for pag in range(1, max_paginas + 1):
        url_pag = f"{BASE_URL}/ofertas" if pag == 1 else f"{BASE_URL}/ofertas/{pag}"
        html = fetch_text(session, url_pag)
        if not html:
            break
        ofertas = _extraer_next_data_ofertas(html)
        if not ofertas:
            break

        for it in ofertas:
            id_of = it.get("IdOferta")
            if not id_of or id_of in vistos:
                continue
            vistos.add(id_of)

            _, dt_pub = parsear_fecha_iso(it.get("FechaInicio"))
            if not es_fecha_en_rango(dt_pub, dias_max):
                continue

            det = _obtener_detalle_buscojobs(session, id_of, cargo=it.get("CargoVacante") or "")
            vac = _mapear_oferta_buscojobs(it, det)

            if not coincide_provincia_filtro(vac, provincia_filtro):
                continue

            vacantes.append(vac)
            print(f"  + [{len(vacantes)}] {vac['puesto']} | {vac['empresa']} ({vac['formato_ubicacion']})")
            if limite > 0 and len(vacantes) >= limite:
                return enriquecer_con_ia_si_aplica(vacantes, usar_ai)
            time.sleep(0.18)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para Buscojobs RD (buscojobs.com.do)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=5,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_buscojobs(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="Buscojobs RD",
        url_origen=f"{BASE_URL}/ofertas",
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[Buscojobs RD] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()
