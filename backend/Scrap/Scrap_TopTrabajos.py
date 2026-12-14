#!/usr/bin/env python3
"""
Scraper para TopTrabajos República Dominicana (https://www.toptrabajos.com/do/empleos).
Listado SSR paginado con `?pagina=N`; cada ficha `/do/empleos/<slug>-<id>` expone un bloque
`JobPosting` en JSON-LD con salario, beneficios, requisitos y ubicación. Se restringe a las
rutas `/do/` porque el portal mezcla vacantes de otros países latinoamericanos.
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

BASE_URL = "https://www.toptrabajos.com"
LISTADO_DO = f"{BASE_URL}/do/empleos"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_toptrabajos.json")

_RE_FICHA_DO = re.compile(r"^/do/empleos/[a-z0-9-]+-[A-Za-z0-9]{6,12}$")


def _extraer_fichas_do(html: str) -> List[str]:
    soup = BeautifulSoup(html, "html.parser")
    enlaces: List[str] = []
    vistos = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if _RE_FICHA_DO.match(href):
            full = urljoin(BASE_URL, href)
            if full not in vistos:
                vistos.add(full)
                enlaces.append(full)
    # Respaldo: ItemList JSON-LD del listado
    for jp_html in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            import json as _json
            datos = _json.loads(jp_html)
        except Exception:
            continue
        nodos = datos if isinstance(datos, list) else datos.get("@graph", [datos])
        for nodo in nodos:
            if not isinstance(nodo, dict):
                continue
            for el in nodo.get("itemListElement", []) or []:
                if not isinstance(el, dict):
                    continue
                item = el.get("item")
                url = ""
                if isinstance(item, dict):
                    url = str(item.get("url") or "")
                elif isinstance(el.get("url"), str):
                    url = el["url"]
                if f"{BASE_URL}/do/empleos/" in url:
                    path = url.replace(BASE_URL, "")
                    if _RE_FICHA_DO.match(path):
                        full = urljoin(BASE_URL, path)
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
        m_loc = re.search(r"(?:Ubicaci[oó]n|Lugar|Sector|Zona|Ciudad)\s*:\s*([^\n•]+)", desc, re.I)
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
    elif "híbrido" in desc_blob or "hibrido" in desc_blob or "hybrid" in desc_blob:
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
        m_sal = re.search(r"(US\$|RD\$|\$)\s?([\d.,]{3,12}k?(?:\s*(?:a|-|hasta|al?)\s?(?:US\$|RD\$|\$)?\s?[\d.,]{3,12}k?)?)", desc, re.I)
        if m_sal:
            cur = "USD" if "US" in m_sal.group(1).upper() else ("DOP" if "RD" in m_sal.group(1).upper() else "USD")
            sal_mostrado, sueldo_num = construir_salario_estandar(texto_raw=m_sal.group(0), currency=cur)

    telefono = extraer_telefono_o_wa(desc) or extraer_telefono_o_wa(str(jp.get("url") or ""))
    email = extraer_email(desc)

    beneficios = jp.get("jobBenefits")
    if isinstance(beneficios, list):
        beneficios = [str(b).strip() for b in beneficios if str(b).strip()]
    elif isinstance(beneficios, str) and beneficios.strip():
        beneficios = [beneficios.strip()]
    else:
        beneficios = []

    requisitos = jp.get("qualifications")
    if isinstance(requisitos, list):
        requisitos = [str(r).strip() for r in requisitos if str(r).strip()]
    elif isinstance(requisitos, str) and requisitos.strip():
        requisitos = [requisitos.strip()]
    else:
        requisitos = []

    skills = jp.get("skills")
    if isinstance(skills, list):
        requisitos += [str(s).strip() for s in skills if str(s).strip()][:4]

    industria = jp.get("industry")
    industria_txt = industria if isinstance(industria, str) else (industria[0] if isinstance(industria, list) and industria else "")

    ident = jp.get("identifier")
    id_nativo = None
    if isinstance(ident, dict):
        v = str(ident.get("value") or "")
        m = re.search(r"([A-Za-z0-9]{6,12})$", v)
        if m:
            id_nativo = m.group(1)
    if not id_nativo:
        m_url = re.search(r"-([A-Za-z0-9]{6,12})/?$", url_oferta)
        id_nativo = m_url.group(1) if m_url else None

    id_of = generar_id_estable("toptrabajos", url_oferta, id_nativo)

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
        url_postular=str(jp.get("url") or url_oferta),
        portal="TopTrabajos RD",
        telefono=telefono,
        email=email,
        requisitos=requisitos[:12],
        beneficios=beneficios[:10],
        fecha_expiracion=fecha_exp,
        industria=str(industria_txt or "General"),
        etiquetas=[modalidad, provincia] if provincia else [modalidad],
    )
    return {"dt_pub": dt_pub, "vacante": vacante}


def ejecutar_scraping_toptrabajos(
    dias_max: int = 30,
    max_paginas: int = 5,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    vacantes: List[Dict[str, Any]] = []
    urls_vistas = set()

    print(f"[TopTrabajos RD] Iniciando extracción (páginas={max_paginas}, días={dias_max}, límite={limite or 'sin límite'})...")
    for pag in range(1, max_paginas + 1):
        url_pag = LISTADO_DO if pag == 1 else f"{LISTADO_DO}?pagina={pag}"
        html = fetch_text(session, url_pag)
        if not html:
            break
        fichas = _extraer_fichas_do(html)
        nuevos = [u for u in fichas if u not in urls_vistas]
        if not nuevos and pag > 1:
            break

        for url_of in nuevos:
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
                return enriquecer_con_ia_si_aplica(vacantes, usar_ai)
            time.sleep(0.25)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para TopTrabajos RD (toptrabajos.com/do)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=5,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_toptrabajos(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="TopTrabajos RD",
        url_origen=LISTADO_DO,
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[TopTrabajos RD] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()