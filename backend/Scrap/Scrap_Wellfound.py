#!/usr/bin/env python3
"""
Scraper para Wellfound (https://wellfound.com/jobs).
El portal no expone búsqueda pública sin login (GraphQL protegido), pero la página `/jobs`
llega server-rendered con el estado de Apollo (`__NEXT_DATA__`) que incluye ~50 vacantes
destacadas con empresa, salario, ubicación y modalidad. Cada ficha `/jobs/<id>-<slug>` también
llega SSR con `JobPosting` JSON-LD. Se filtran solo las ofertas remotas/elegibles desde
República Dominicana.
"""

from __future__ import annotations

import json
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
    extraer_email,
    extraer_json_ld_job_postings,
    fetch_text,
    generar_id_estable,
    guardar_vacantes_atomico,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

BASE_URL = "https://wellfound.com"
LISTADO = f"{BASE_URL}/jobs"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_wellfound.json")

_RE_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', re.S)


def _fetch_wellfound(session, url: str) -> Optional[str]:
    """Descarga una página SSR de Wellfound validando que traiga `__NEXT_DATA__` real.

    El portal embebe un script de Cloudflare Turnstile (para login) que dispara falsos
    positivos en el detector anti-bot compartido; aquí se verifica el contenido útil
    directamente sin evadir ningún reto: el servidor entrega la página completa.
    """
    try:
        resp = session.get(url, timeout=25)
        if resp.status_code != 200:
            print(f"  [!] Wellfound respondió HTTP {resp.status_code} en {url}.")
            return None
        if "__NEXT_DATA__" not in resp.text and "JobPosting" not in resp.text:
            print(f"  [!] Wellfound no devolvió contenido SSR en {url}.")
            return None
        return resp.text
    except Exception as exc:
        print(f"  [!] Error de red en Wellfound: {str(exc)[:120]}")
        return None


def _extraer_destacadas(html: str) -> List[Dict[str, Any]]:
    """Lee el apolloState del SSR y devuelve las JobListing destacadas con su empresa."""
    m = _RE_NEXT_DATA.search(html)
    if not m:
        return []
    try:
        datos = json.loads(m.group(1))
        apollo = datos["props"]["pageProps"]["apolloState"]["data"]
    except Exception:
        return []

    startups = {k: v for k, v in apollo.items() if k.startswith("Startup:")}
    resultados: List[Dict[str, Any]] = []
    for clave, job in apollo.items():
        if not clave.startswith("JobListing:") or not isinstance(job, dict):
            continue
        jid = str(job.get("id") or "")
        slug = str(job.get("slug") or "")
        titulo = str(job.get("title") or "").strip()
        if not jid or not slug or not titulo:
            continue
        startup_ref = (job.get("startup") or {}).get("__ref", "")
        empresa = startups.get(startup_ref, {}).get("name", "Confidencial") if startup_ref else "Confidencial"
        locs = [str(x) for x in (job.get("locationNames") or []) if str(x).strip()]
        locs_remotas = [str(x) for x in (job.get("acceptedRemoteLocationNames") or []) if str(x).strip()]
        resultados.append({
            "id": jid,
            "slug": slug,
            "titulo": titulo,
            "empresa": str(empresa).strip() or "Confidencial",
            "compensation": str(job.get("compensation") or ""),
            "locationNames": locs,
            "acceptedRemoteLocationNames": locs_remotas,
            "remote": bool(job.get("remote")),
            "liveStartAt": job.get("liveStartAt"),
            "rol": (job.get("primaryRole") or {}).get("slug", ""),
            "url": f"{BASE_URL}/jobs/{jid}-{slug}",
        })
    return resultados


def _convertir_jobposting(jp: Dict[str, Any], destacada: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    puesto = str(jp.get("title") or "").strip() or destacada.get("titulo", "")
    if len(puesto) < 4:
        return None

    org = jp.get("hiringOrganization")
    empresa = (org.get("name") if isinstance(org, dict) else str(org or "")).strip() or destacada.get("empresa", "Confidencial")

    desc = limpiar_html_texto(jp.get("description") or "")

    fecha_pub, dt_pub = parsear_fecha_iso(jp.get("datePosted") or destacada.get("liveStartAt"))
    fecha_exp, _ = parsear_fecha_iso(jp.get("validThrough")) if jp.get("validThrough") else ("", None)

    loc_reqs = jp.get("applicantLocationRequirements")
    if isinstance(loc_reqs, dict):
        loc_reqs = [loc_reqs]
    elif not isinstance(loc_reqs, list):
        loc_reqs = []
    loc_reqs = loc_reqs + [
        {"name": x} for x in (destacada.get("acceptedRemoteLocationNames") or [])
    ] + [{"name": x} for x in (destacada.get("locationNames") or [])]

    compensation = destacada.get("compensation") or ""
    elegible, ubicacion_et = es_elegible_para_rd_remoto(
        ubicaciones_texto=compensation,
        applicant_locations=loc_reqs,
        titulo=puesto,
        descripcion=desc or compensation,
    )
    if not elegible and not destacada.get("remote"):
        return None
    if not elegible:
        return None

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
    if sueldo_num == 0 and compensation:
        m_sal = re.search(r"\$\s?([\d.,]+)[kK]?(?:\s*(?:-|–|a|to|hasta)\s?\$?\s?([\d.,]+)[kK]?)?", compensation)
        if m_sal:
            min_v = float(m_sal.group(1)) * (1000 if "k" in compensation[m_sal.start():m_sal.end()].lower() else 1)
            max_v = float(m_sal.group(2)) * 1000 if m_sal.group(2) else None
            if "k" not in m_sal.group(0).lower() and min_v < 1000:
                min_v *= 1000
            sal_mostrado, sueldo_num = construir_salario_estandar(
                min_val=int(min_v), max_val=int(max_v) if max_v else None, currency="USD", unit="YEAR",
            )

    employment = jp.get("employmentType")
    if isinstance(employment, list):
        employment = " ".join(str(x) for x in employment)
    horario = normalizar_horario_estandar(employment or "Tiempo Completo")

    url_oferta = str(jp.get("url") or "").strip() or destacada.get("url", "")
    id_of = generar_id_estable("wellfound", url_oferta, destacada.get("id"))

    vacante = construir_vacante_estandar(
        id_oferta=id_of,
        puesto=puesto,
        empresa=empresa,
        ubicacion=ubicacion_et,
        provincia="Remoto",
        ciudad="República Dominicana" if "RD" in ubicacion_et else "LATAM/Worldwide",
        pais="Remoto (LATAM / Worldwide)",
        modalidad="Remoto",
        horario=horario,
        salario_mostrado=sal_mostrado,
        sueldo=sueldo_num,
        descripcion=desc or f"Oportunidad remota de {puesto} en {empresa}. Compensation: {compensation or 'no publicada'}.",
        fecha_publicacion=fecha_pub,
        url_oferta=url_oferta,
        url_postular=url_oferta,
        portal="Wellfound",
        email=extraer_email(desc),
        fecha_expiracion=fecha_exp,
        etiquetas=["Remoto", ubicacion_et],
    )
    return {"dt_pub": dt_pub, "vacante": vacante}


def ejecutar_scraping_wellfound(
    dias_max: int = 30,
    max_paginas: int = 1,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=25)
    vacantes: List[Dict[str, Any]] = []
    urls_vistas = set()

    print(f"[Wellfound] Iniciando extracción de destacadas SSR (días={dias_max}, límite={limite or 'sin límite'})...")
    html = _fetch_wellfound(session, LISTADO)
    if not html:
        print("  [!] No se pudo obtener el listado de Wellfound.")
        return []

    destacadas = _extraer_destacadas(html)
    print(f"  i {len(destacadas)} vacantes destacadas encontradas en el SSR público.")

    for dst in destacadas:
        url_of = dst["url"]
        if url_of in urls_vistas:
            continue
        urls_vistas.add(url_of)

        jp = {}
        h_det = _fetch_wellfound(session, url_of)
        if h_det:
            jps = extraer_json_ld_job_postings(h_det)
            if jps:
                jp = jps[0]

        parsed = _convertir_jobposting(jp, dst) if jp else None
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
            break
        time.sleep(0.3)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para Wellfound (vacantes destacadas de startups elegibles desde RD)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=1,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_wellfound(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="Wellfound",
        url_origen=LISTADO,
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[Wellfound] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()