#!/usr/bin/env python3
"""
Conector unificado de APIs y feeds RSS públicos (sin autenticación) para empleos remotos
en EE. UU., LATAM y Worldwide elegibles desde República Dominicana:
- Himalayas API (`himalayas.app/jobs/api`)
- GetOnBrd API (`getonbrd.com/api/v0`)
- Jobicy API (`jobicy.com/api/v2/remote-jobs` geo=latam y usa filtrados)
- WeWorkRemotely RSS (`weworkremotely.com/remote-jobs.rss`)
- Working Nomads API (`workingnomads.com/api/exposed_jobs/`)
- Remotive API (`remotive.com/api/remote-jobs`)
- RemoteOK API (`remoteok.com/api`)
- Greenhouse & Ashby ATS públicos (GitLab, Canonical, Linear)
"""

from __future__ import annotations

import os
import re
import sys
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional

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
    fetch_json,
    fetch_text,
    generar_id_estable,
    guardar_vacantes_atomico,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_remotos_api.json")


def _normalizar_tz_himalayas(tz_list: Any) -> str:
    if not isinstance(tz_list, list):
        return ""
    partes = [str(z) for z in tz_list]
    if "-4" in partes or "-5" in partes or any("america" in p.lower() for p in partes):
        return "UTC-4 Americas " + " ".join(partes)
    return " ".join(partes)


def _fetch_himalayas(session, dias_max: int, max_paginas: int, cuota: int) -> List[Dict[str, Any]]:
    res: List[Dict[str, Any]] = []
    for pag in range(max_paginas):
        offset = pag * 50
        data = fetch_json(session, f"https://himalayas.app/jobs/api?limit=50&offset={offset}")
        jobs = (data or {}).get("jobs") or []
        if not jobs:
            break
        for j in jobs:
            titulo = j.get("title") or ""
            empresa = j.get("companyName") or "Confidencial"
            desc = limpiar_html_texto(j.get("description") or j.get("excerpt") or "")
            locs = j.get("locationRestrictions") or []
            tz_txt = _normalizar_tz_himalayas(j.get("timezoneRestrictions"))
            ubic_txt = ", ".join(str(x) for x in locs) if locs else ("Worldwide" if not tz_txt else tz_txt)

            elegible, ubic_et = es_elegible_para_rd_remoto(
                ubicaciones_texto=ubic_txt,
                applicant_locations=locs,
                timezone_text=tz_txt,
                titulo=titulo,
                descripcion=desc,
            )
            if not elegible:
                continue

            fecha_pub, dt_pub = parsear_fecha_iso(j.get("pubDate"))
            if not es_fecha_en_rango(dt_pub, dias_max):
                continue

            sal_m, sueldo_n = construir_salario_estandar(
                min_val=j.get("minSalary"),
                max_val=j.get("maxSalary"),
                currency=j.get("currency") or "USD",
            )
            url_of = j.get("applicationLink") or j.get("guid") or ""
            if not url_of:
                continue
            res.append(
                construir_vacante_estandar(
                    id_oferta=generar_id_estable("him", url_of, j.get("guid")),
                    puesto=titulo,
                    empresa=empresa,
                    ubicacion=ubic_et,
                    provincia="Remoto",
                    ciudad="EE. UU. / Worldwide",
                    pais="Remoto (EE. UU. / Worldwide)",
                    modalidad="Remoto",
                    horario=normalizar_horario_estandar(j.get("employmentType") or "Full Time"),
                    salario_mostrado=sal_m,
                    sueldo=sueldo_n,
                    descripcion=desc,
                    fecha_publicacion=fecha_pub,
                    url_oferta=url_of,
                    url_postular=j.get("applicationLink") or url_of,
                    portal="Himalayas",
                    etiquetas=["Remoto", "USD"] + list(j.get("categories") or [])[:4],
                )
            )
            if cuota > 0 and len(res) >= cuota:
                return res
    return res


def _fetch_getonbrd(session, dias_max: int, max_paginas: int, cuota: int) -> List[Dict[str, Any]]:
    cats_data = fetch_json(session, "https://www.getonbrd.com/api/v0/categories")
    cats = [c.get("id") for c in (cats_data or {}).get("data", []) if c.get("id")]
    if not cats:
        cats = ["programming", "design", "data-science", "devops", "customer-support", "sales"]

    res: List[Dict[str, Any]] = []
    vistos = set()
    max_cats = max(4, min(len(cats), max_paginas * 5))
    for cat in cats[:max_cats]:
        data = fetch_json(session, f"https://www.getonbrd.com/api/v0/categories/{cat}/jobs?per_page=40&page=1")
        for row in (data or {}).get("data", []):
            jid = row.get("id")
            if not jid or jid in vistos:
                continue
            vistos.add(jid)
            attr = row.get("attributes") or {}
            if not attr.get("remote"):
                continue

            titulo = attr.get("title") or ""
            desc = limpiar_html_texto(f"{attr.get('description', '')}\n{attr.get('functions', '')}")
            countries = attr.get("countries") or []
            remote_zone = attr.get("remote_zone") or ""
            elegible, ubic_et = es_elegible_para_rd_remoto(
                ubicaciones_texto=f"{remote_zone} {' '.join(countries)}",
                applicant_locations=countries,
                titulo=titulo,
                descripcion=desc,
            )
            if not elegible:
                continue

            fecha_pub, dt_pub = parsear_fecha_iso(attr.get("published_at"))
            if not es_fecha_en_rango(dt_pub, dias_max):
                continue

            sal_m, sueldo_n = construir_salario_estandar(
                min_val=attr.get("min_salary"),
                max_val=attr.get("max_salary"),
                currency="USD",
            )
            url_of = (row.get("links") or {}).get("public_url") or f"https://www.getonbrd.com/jobs/{jid}"
            comp = ((attr.get("company") or {}).get("data") or {}).get("attributes") or {}
            empresa = comp.get("name") or "Confidencial"

            res.append(
                construir_vacante_estandar(
                    id_oferta=generar_id_estable("gob", url_of, jid),
                    puesto=titulo,
                    empresa=empresa,
                    ubicacion=ubic_et,
                    provincia="Remoto",
                    ciudad="LATAM",
                    pais="Remoto (LATAM / EE. UU.)",
                    modalidad="Remoto",
                    horario=normalizar_horario_estandar(attr.get("modality", "Full Time")),
                    salario_mostrado=sal_m,
                    sueldo=sueldo_n,
                    descripcion=desc,
                    fecha_publicacion=fecha_pub,
                    url_oferta=url_of,
                    url_postular=url_of,
                    portal="GetOnBrd",
                    area=cat,
                    etiquetas=["Remoto", "LATAM", "USD", cat],
                )
            )
            if cuota > 0 and len(res) >= cuota:
                return res
    return res


def _fetch_jobicy(session, dias_max: int, _max_paginas: int, cuota: int) -> List[Dict[str, Any]]:
    res: List[Dict[str, Any]] = []
    vistos = set()
    for geo in ("latam", "usa"):
        data = fetch_json(session, f"https://jobicy.com/api/v2/remote-jobs?count=50&geo={geo}")
        for j in (data or {}).get("jobs", []):
            url_of = j.get("url") or ""
            if not url_of or url_of in vistos:
                continue
            vistos.add(url_of)

            titulo = j.get("jobTitle") or ""
            desc = limpiar_html_texto(j.get("jobDescription") or j.get("jobExcerpt") or "")
            geo_txt = j.get("jobGeo") or ("LATAM" if geo == "latam" else "")
            elegible, ubic_et = es_elegible_para_rd_remoto(
                ubicaciones_texto=geo_txt,
                titulo=titulo,
                descripcion=desc,
            )
            if not elegible:
                continue

            fecha_pub, dt_pub = parsear_fecha_iso(j.get("pubDate"))
            if not es_fecha_en_rango(dt_pub, dias_max):
                continue

            sal_m, sueldo_n = construir_salario_estandar(
                min_val=j.get("annualSalaryMin"),
                max_val=j.get("annualSalaryMax"),
                currency=j.get("salaryCurrency") or "USD",
            )
            res.append(
                construir_vacante_estandar(
                    id_oferta=generar_id_estable("jobicy", url_of, j.get("id")),
                    puesto=titulo,
                    empresa=j.get("companyName") or "Confidencial",
                    ubicacion=ubic_et,
                    provincia="Remoto",
                    ciudad="EE. UU. / LATAM",
                    pais="Remoto (EE. UU. / LATAM)",
                    modalidad="Remoto",
                    horario=normalizar_horario_estandar(j.get("jobType")),
                    salario_mostrado=sal_m,
                    sueldo=sueldo_n,
                    descripcion=desc,
                    fecha_publicacion=fecha_pub,
                    url_oferta=url_of,
                    url_postular=url_of,
                    portal="Jobicy",
                    industria=", ".join(j.get("jobIndustry") or []) if isinstance(j.get("jobIndustry"), list) else str(j.get("jobIndustry") or ""),
                    etiquetas=["Remoto", "USD"],
                )
            )
            if cuota > 0 and len(res) >= cuota:
                return res
    return res


def _fetch_weworkremotely(session, dias_max: int, _max_paginas: int, cuota: int) -> List[Dict[str, Any]]:
    xml_txt = fetch_text(session, "https://weworkremotely.com/remote-jobs.rss")
    if not xml_txt:
        return []
    res: List[Dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_txt)
    except ET.ParseError:
        return []

    for item in root.findall("./channel/item"):
        raw_title = (item.findtext("title") or "").strip()
        if ":" in raw_title:
            empresa, titulo = [p.strip() for p in raw_title.split(":", 1)]
        else:
            empresa, titulo = ("Confidencial", raw_title)

        url_of = (item.findtext("link") or "").strip()
        region = (item.findtext("region") or "").strip()
        cat = (item.findtext("category") or "").strip()
        desc = limpiar_html_texto(item.findtext("description") or "")

        elegible, ubic_et = es_elegible_para_rd_remoto(
            ubicaciones_texto=region,
            titulo=titulo,
            descripcion=desc,
        )
        if not elegible or not url_of:
            continue

        fecha_pub, dt_pub = parsear_fecha_iso(item.findtext("pubDate"))
        if not es_fecha_en_rango(dt_pub, dias_max):
            continue

        res.append(
            construir_vacante_estandar(
                id_oferta=generar_id_estable("wwr", url_of),
                puesto=titulo,
                empresa=empresa,
                ubicacion=ubic_et,
                provincia="Remoto",
                ciudad="Worldwide / Americas",
                pais="Remoto (EE. UU. / Worldwide)",
                modalidad="Remoto",
                horario="Tiempo Completo",
                salario_mostrado="A convenir",
                sueldo=0,
                descripcion=desc,
                fecha_publicacion=fecha_pub,
                url_oferta=url_of,
                url_postular=url_of,
                portal="WeWorkRemotely",
                area=cat or "General",
                etiquetas=["Remoto", cat] if cat else ["Remoto"],
            )
        )
        if cuota > 0 and len(res) >= cuota:
            break
    return res


def _fetch_workingnomads(session, dias_max: int, _max_paginas: int, cuota: int) -> List[Dict[str, Any]]:
    data = fetch_json(session, "https://www.workingnomads.com/api/exposed_jobs/")
    if not isinstance(data, list):
        return []
    res: List[Dict[str, Any]] = []
    for j in data:
        titulo = j.get("title") or ""
        desc = limpiar_html_texto(j.get("description") or "")
        loc = j.get("location") or ""
        elegible, ubic_et = es_elegible_para_rd_remoto(
            ubicaciones_texto=loc,
            titulo=titulo,
            descripcion=desc,
        )
        if not elegible:
            continue

        fecha_pub, dt_pub = parsear_fecha_iso(j.get("pub_date"))
        if not es_fecha_en_rango(dt_pub, dias_max):
            continue

        url_of = j.get("url") or ""
        if not url_of:
            continue
        res.append(
            construir_vacante_estandar(
                id_oferta=generar_id_estable("wn", url_of),
                puesto=titulo,
                empresa=j.get("company_name") or "Confidencial",
                ubicacion=ubic_et,
                provincia="Remoto",
                ciudad="Worldwide",
                pais="Remoto (Worldwide)",
                modalidad="Remoto",
                horario="Tiempo Completo",
                salario_mostrado="A convenir",
                sueldo=0,
                descripcion=desc,
                fecha_publicacion=fecha_pub,
                url_oferta=url_of,
                url_postular=url_of,
                portal="WorkingNomads",
                area=j.get("category_name") or "General",
                etiquetas=["Remoto", j.get("category_name", "General")],
            )
        )
        if cuota > 0 and len(res) >= cuota:
            break
    return res


def _fetch_remotive(session, dias_max: int, _max_paginas: int, cuota: int) -> List[Dict[str, Any]]:
    data = fetch_json(session, "https://remotive.com/api/remote-jobs?limit=80")
    res: List[Dict[str, Any]] = []
    for j in (data or {}).get("jobs", []):
        titulo = j.get("title") or ""
        desc = limpiar_html_texto(j.get("description") or "")
        loc = j.get("candidate_required_location") or ""
        elegible, ubic_et = es_elegible_para_rd_remoto(
            ubicaciones_texto=loc,
            titulo=titulo,
            descripcion=desc,
        )
        if not elegible:
            continue

        fecha_pub, dt_pub = parsear_fecha_iso(j.get("publication_date"))
        if not es_fecha_en_rango(dt_pub, dias_max):
            continue

        sal_m, sueldo_n = construir_salario_estandar(texto_raw=j.get("salary") or "", currency="USD")
        url_of = j.get("url") or ""
        if not url_of:
            continue
        res.append(
            construir_vacante_estandar(
                id_oferta=generar_id_estable("remotive", url_of, j.get("id")),
                puesto=titulo,
                empresa=j.get("company_name") or "Confidencial",
                ubicacion=ubic_et,
                provincia="Remoto",
                ciudad="Worldwide / Americas",
                pais="Remoto (Internacional)",
                modalidad="Remoto",
                horario=normalizar_horario_estandar(j.get("job_type")),
                salario_mostrado=sal_m,
                sueldo=sueldo_n,
                descripcion=desc,
                fecha_publicacion=fecha_pub,
                url_oferta=url_of,
                url_postular=url_of,
                portal="Remotive",
                area=j.get("category") or "General",
                etiquetas=["Remoto", j.get("category", "General")],
            )
        )
        if cuota > 0 and len(res) >= cuota:
            break
    return res


def _fetch_remoteok(session, dias_max: int, _max_paginas: int, cuota: int) -> List[Dict[str, Any]]:
    data = fetch_json(session, "https://remoteok.com/api")
    if not isinstance(data, list):
        return []
    res: List[Dict[str, Any]] = []
    for j in data[1:]:
        if not isinstance(j, dict) or not j.get("position"):
            continue
        titulo = j.get("position") or ""
        desc = limpiar_html_texto(j.get("description") or "")
        loc = j.get("location") or "Worldwide"
        elegible, ubic_et = es_elegible_para_rd_remoto(
            ubicaciones_texto=loc,
            titulo=titulo,
            descripcion=desc,
        )
        if not elegible:
            continue

        fecha_pub, dt_pub = parsear_fecha_iso(j.get("date"))
        if not es_fecha_en_rango(dt_pub, dias_max):
            continue

        sal_m, sueldo_n = construir_salario_estandar(
            min_val=j.get("salary_min"),
            max_val=j.get("salary_max"),
            currency="USD",
        )
        url_of = j.get("url") or ""
        if not url_of:
            continue
        res.append(
            construir_vacante_estandar(
                id_oferta=generar_id_estable("rok", url_of, j.get("id")),
                puesto=titulo,
                empresa=j.get("company") or "Confidencial",
                ubicacion=ubic_et,
                provincia="Remoto",
                ciudad="Worldwide",
                pais="Remoto (Worldwide)",
                modalidad="Remoto",
                horario="Tiempo Completo",
                salario_mostrado=sal_m,
                sueldo=sueldo_n,
                descripcion=desc,
                fecha_publicacion=fecha_pub,
                url_oferta=url_of,
                url_postular=j.get("apply_url") or url_of,
                portal="RemoteOK",
                etiquetas=["Remoto", "USD"] + [str(t) for t in (j.get("tags") or [])[:4]],
            )
        )
        if cuota > 0 and len(res) >= cuota:
            break
    return res


def _fetch_ats_publicos(session, dias_max: int, _max_paginas: int, cuota: int) -> List[Dict[str, Any]]:
    res: List[Dict[str, Any]] = []

    # Greenhouse: empresas remotas globales de EE. UU. / Internacionales
    for slug, empresa_nom in (("gitlab", "GitLab"), ("canonical", "Canonical")):
        data = fetch_json(session, f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
        for j in (data or {}).get("jobs", []):
            titulo = j.get("title") or ""
            loc = ((j.get("location") or {}).get("name") or "").strip()
            desc = limpiar_html_texto(j.get("content") or "")
            elegible, ubic_et = es_elegible_para_rd_remoto(
                ubicaciones_texto=loc,
                titulo=titulo,
                descripcion=desc,
            )
            if not elegible:
                continue

            fecha_pub, dt_pub = parsear_fecha_iso(j.get("updated_at") or j.get("first_published"))
            if not es_fecha_en_rango(dt_pub, dias_max):
                continue

            url_of = j.get("absolute_url") or ""
            if not url_of:
                continue
            res.append(
                construir_vacante_estandar(
                    id_oferta=generar_id_estable(f"gh_{slug}", url_of, j.get("id")),
                    puesto=titulo,
                    empresa=empresa_nom,
                    ubicacion=ubic_et,
                    provincia="Remoto",
                    ciudad="Americas / Global",
                    pais="Remoto (EE. UU. / Global)",
                    modalidad="Remoto",
                    horario="Tiempo Completo",
                    salario_mostrado="A convenir",
                    sueldo=0,
                    descripcion=desc,
                    fecha_publicacion=fecha_pub,
                    url_oferta=url_of,
                    url_postular=url_of,
                    portal=f"Greenhouse ({empresa_nom})",
                    etiquetas=["Remoto", empresa_nom, "Tech"],
                )
            )
            if cuota > 0 and len(res) >= cuota:
                return res

    # Ashby: Linear
    data_ash = fetch_json(session, "https://api.ashbyhq.com/posting-api/job-board/linear?includeCompensation=true")
    for j in (data_ash or {}).get("jobs", []):
        if not j.get("isRemote"):
            continue
        titulo = j.get("title") or ""
        loc = j.get("location") or ""
        desc = limpiar_html_texto(j.get("descriptionPlain") or j.get("descriptionHtml") or "")
        elegible, ubic_et = es_elegible_para_rd_remoto(
            ubicaciones_texto=loc,
            titulo=titulo,
            descripcion=desc,
        )
        if not elegible:
            continue

        fecha_pub, dt_pub = parsear_fecha_iso(j.get("publishedAt"))
        if not es_fecha_en_rango(dt_pub, dias_max):
            continue

        url_of = j.get("jobUrl") or ""
        if not url_of:
            continue
        comp_txt = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        sal_m, sueldo_n = construir_salario_estandar(texto_raw=comp_txt, currency="USD")
        res.append(
            construir_vacante_estandar(
                id_oferta=generar_id_estable("ash_linear", url_of, j.get("id")),
                puesto=titulo,
                empresa="Linear",
                ubicacion=ubic_et,
                provincia="Remoto",
                ciudad="Americas / Global",
                pais="Remoto (EE. UU. / Global)",
                modalidad="Remoto",
                horario=normalizar_horario_estandar(j.get("employmentType")),
                salario_mostrado=sal_m,
                sueldo=sueldo_n,
                descripcion=desc,
                fecha_publicacion=fecha_pub,
                url_oferta=url_of,
                url_postular=j.get("applyUrl") or url_of,
                portal="Ashby (Linear)",
                area=j.get("department") or "General",
                etiquetas=["Remoto", "Linear", "USD"],
            )
        )
        if cuota > 0 and len(res) >= cuota:
            break
    return res


def ejecutar_scraping_remotos_api(
    dias_max: int = 30,
    max_paginas: int = 2,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=22)
    recolectores: List[tuple[str, Callable[..., List[Dict[str, Any]]]]] = [
        ("Himalayas", _fetch_himalayas),
        ("GetOnBrd", _fetch_getonbrd),
        ("Jobicy", _fetch_jobicy),
        ("WeWorkRemotely", _fetch_weworkremotely),
        ("WorkingNomads", _fetch_workingnomads),
        ("Remotive", _fetch_remotive),
        ("RemoteOK", _fetch_remoteok),
        ("ATS Públicos (GitLab/Canonical/Linear)", _fetch_ats_publicos),
    ]

    # Cuando se especifica `-l`, reparte cuota equitativa entre las 8 APIs para conservar diversidad
    cuota_fuente = max(4, (limite + len(recolectores) - 1) // len(recolectores)) if limite > 0 else 0
    vacantes: List[Dict[str, Any]] = []

    print(f"[Remotos API] Consultando {len(recolectores)} fuentes abiertas (días={dias_max}, límite={limite or 'sin límite'})...")
    for nombre, fn in recolectores:
        try:
            lote = fn(session, dias_max, max_paginas, cuota_fuente)
            print(f"  -> {nombre}: {len(lote)} elegibles para RD")
            vacantes.extend(lote)
        except Exception as exc:
            print(f"  [!] Error en fuente {nombre}: {exc}")

    vacantes = [v for v in vacantes if coincide_provincia_filtro(v, provincia_filtro)]
    if limite > 0:
        vacantes = vacantes[:limite]

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Conector unificado de APIs/RSS remotas (US/LATAM/Worldwide) para RD",
        output_default=DEFAULT_OUTPUT,
        paginas_default=2,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_remotos_api(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="Remotos API (Himalayas / GetOnBrd / Jobicy / WWR / Remotive / RemoteOK)",
        url_origen="https://himalayas.app/jobs/api",
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[Remotos API] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()
