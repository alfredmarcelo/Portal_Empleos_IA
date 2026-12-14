#!/usr/bin/env python3
"""
Scraper para TalentosRD (https://talentosrd.com/jobs).
La plataforma es una SPA React con una API REST pública en `/api` (parámetros: page, limit,
search, category, modality, job_type, province, city, is_featured). Las vacantes se obtienen
de `/api/jobs` y cada ficha se enriquece desde `/api/jobs/<id>` con respaldo en el listado.
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Dict, List, Optional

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
    fetch_json,
    generar_id_estable,
    guardar_vacantes_atomico,
    inferir_provincia_ciudad_rd,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

BASE_URL = "https://talentosrd.com"
API_JOBS = f"{BASE_URL}/api/jobs"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_talentosrd.json")
PAGE_SIZE = 50


def _texto(valor: Any) -> str:
    if valor is None:
        return ""
    if isinstance(valor, (list, tuple)):
        return ", ".join(str(v).strip() for v in valor if str(v).strip())
    return str(valor).strip()


def _convertir_job(job: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    jid = _texto(job.get("id"))
    puesto = _texto(job.get("title") or job.get("titulo"))
    if not jid or not puesto:
        return None

    empresa = _texto(job.get("company_name") or job.get("empresa")) or "Confidencial"
    desc = limpiar_html_texto(_texto(job.get("description") or job.get("descripcion")))
    if not desc:
        desc = f"Oportunidad laboral para el puesto de {puesto} en {empresa}."

    ciudad = _texto(job.get("city") or job.get("ciudad"))
    provincia_txt = _texto(job.get("province") or job.get("provincia"))
    if not ciudad and not provincia_txt:
        provincia, ciudad = "Santo Domingo", "Santo Domingo"
    else:
        provincia, ciudad = inferir_provincia_ciudad_rd(f"{ciudad}, {provincia_txt}" or "Santo Domingo")

    modality = _texto(job.get("modality") or job.get("modalidad")).lower()
    if "remot" in modality:
        modalidad = "Remoto"
        ubicacion = "Remoto (República Dominicana)"
        provincia, ciudad = "Remoto", "Remoto"
    elif "híbrid" in modality or "híbrid" in modality or "hibrid" in modality:
        modalidad = "Híbrido"
        ubicacion = f"{ciudad}, {provincia}"
    else:
        modalidad = "Presencial"
        ubicacion = f"{ciudad}, {provincia}"

    horario = normalizar_horario_estandar(_texto(job.get("job_type") or job.get("tipo_trabajo")) or "Tiempo Completo")

    sal_min = job.get("salary_min") or job.get("salario_min")
    sal_max = job.get("salary_max") or job.get("salario_max")
    currency = _texto(job.get("salary_currency") or job.get("moneda")) or "DOP"
    period = _texto(job.get("salary_period") or job.get("periodo"))
    visible = job.get("salary_visible", True)
    if visible in (False, "false", 0, "0") and not sal_min and not sal_max:
        sal_mostrado, sueldo_num = "A convenir", 0
    else:
        sal_mostrado, sueldo_num = construir_salario_estandar(
            min_val=sal_min, max_val=sal_max, currency=currency, unit=period or "MONTH",
        )

    requisitos = job.get("requirements") or job.get("requisitos") or []
    if isinstance(requisitos, str):
        requisitos = [ln.strip() for ln in requisitos.splitlines() if ln.strip()]
    beneficios = job.get("benefits") or job.get("beneficios") or []
    if isinstance(beneficios, str):
        beneficios = [ln.strip() for ln in beneficios.splitlines() if ln.strip()]

    fecha_pub, dt_pub = parsear_fecha_iso(job.get("created_at") or job.get("fecha_publicacion"))
    fecha_exp, _ = parsear_fecha_iso(job.get("expires_at")) if job.get("expires_at") else ("", None)

    categoria = _texto(job.get("category_name") or job.get("categoria") or job.get("category"))
    experiencia = _texto(job.get("experience_level") or job.get("experiencia"))

    url_oferta = f"{BASE_URL}/jobs/{jid}"
    id_of = generar_id_estable("talentosrd", url_oferta, jid)

    etiquetas_out = [modalidad]
    if provincia and provincia != "Remoto":
        etiquetas_out.append(provincia)
    if categoria:
        etiquetas_out.append(categoria)
    if experiencia:
        etiquetas_out.append(experiencia)

    vacante = construir_vacante_estandar(
        id_oferta=id_of,
        puesto=puesto,
        empresa=empresa,
        ubicacion=ubicacion,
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
        portal="TalentosRD",
        telefono=extraer_telefono_o_wa(desc),
        email=extraer_email(desc),
        requisitos=[_texto(r) for r in requisitos if _texto(r)][:12],
        beneficios=[_texto(b) for b in beneficios if _texto(b)][:10],
        etiquetas=etiquetas_out,
        area=categoria or "General",
        fecha_expiracion=fecha_exp,
    )
    return {"dt_pub": dt_pub, "vacante": vacante}


def ejecutar_scraping_talentosrd(
    dias_max: int = 30,
    max_paginas: int = 5,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    vacantes: List[Dict[str, Any]] = []
    ids_vistos = set()

    print(f"[TalentosRD] Iniciando extracción vía API REST (páginas={max_paginas}, días={dias_max}, límite={limite or 'sin límite'})...")
    for pag in range(1, max_paginas + 1):
        url = f"{API_JOBS}?page={pag}&limit={PAGE_SIZE}"
        datos = fetch_json(session, url)
        if not isinstance(datos, dict):
            break
        jobs = datos.get("jobs") or []
        if not jobs:
            break

        for job in jobs:
            jid = _texto(job.get("id"))
            if not jid or jid in ids_vistos:
                continue
            ids_vistos.add(jid)

            # Enriquecer desde la ficha individual cuando exista
            detalle = fetch_json(session, f"{API_JOBS}/{jid}")
            if isinstance(detalle, dict) and (detalle.get("id") or detalle.get("job")):
                base = detalle.get("job") if isinstance(detalle.get("job"), dict) else detalle
                if isinstance(base, dict) and base.get("id"):
                    job = {**job, **{k: v for k, v in base.items() if v not in (None, "", [])}}

            parsed = _convertir_job(job)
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
            time.sleep(0.2)

        if pag >= int(datos.get("pages") or 1):
            break
        time.sleep(0.3)

    if not vacantes:
        print("  [!] TalentosRD no devolvió vacantes públicas (la plataforma puede estar sin publicaciones activas).")
    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para TalentosRD (talentosrd.com) vía API REST pública",
        output_default=DEFAULT_OUTPUT,
        paginas_default=5,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_talentosrd(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="TalentosRD",
        url_origen=f"{BASE_URL}/jobs",
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[TalentosRD] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()