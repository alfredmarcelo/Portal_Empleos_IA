#!/usr/bin/env python3
"""
Scraper para Enlace Laboral RD (https://enlacelaboralrd.com/vacantes).
El listado `/vacantes` es una SPA, pero el backend público de Supabase expone la tabla
`vacantes` vía REST con la publishable key embebida en el frontend. Los datos se obtienen
directamente de la API (3.000+ vacantes) y las etiquetas `m:*` aportan empresa, contacto y fuente.
"""

from __future__ import annotations

import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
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

BASE_URL = "https://enlacelaboralrd.com"
SUPABASE_URL = "https://rdsjrvryaoufnsxjnnow.supabase.co"
SUPABASE_KEY = "sb_publishable_nEbr1Ao31lHSJTCtoiQa8Q_bd-xl4qv"
API_VACANTES = f"{SUPABASE_URL}/rest/v1/vacantes"
COLUMNAS = (
    "id,titulo,provincia,modalidad,salario_min,salario_max,descripcion,requisitos,"
    "created_at,estado,etiquetas,experiencia,area,beneficios,empresa_id"
)
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_enlaceaboral.json")
PAGE_SIZE = 1000


def _parsear_etiquetas(etiquetas: Any) -> Dict[str, str]:
    """Convierte las etiquetas `m:clave:valor` de Supabase en un diccionario."""
    salida: Dict[str, str] = {}
    if not isinstance(etiquetas, list):
        return salida
    for et in etiquetas:
        s = str(et or "").strip()
        m = re.match(r"^m:([^:]+):(.*)$", s)
        if m:
            salida.setdefault(m.group(1).lower(), m.group(2).strip())
    return salida


def _convertir_fila(fila: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    vid = str(fila.get("id") or "").strip()
    puesto = str(fila.get("titulo") or "").strip()
    if not vid or not puesto:
        return None

    etiquetas = _parsear_etiquetas(fila.get("etiquetas"))
    empresa = etiquetas.get("empresa", "").strip() or "Confidencial"

    desc = limpiar_html_texto(fila.get("descripcion") or "")
    if not desc:
        desc = f"Oportunidad laboral para el puesto de {puesto} en {empresa}."

    requisitos = fila.get("requisitos") if isinstance(fila.get("requisitos"), list) else []
    beneficios = fila.get("beneficios") if isinstance(fila.get("beneficios"), list) else []

    provincia_db = str(fila.get("provincia") or "").strip()
    modalidad_db = str(fila.get("modalidad") or "").strip()
    es_remoto = "remoto" in (modalidad_db + " " + provincia_db).lower()
    if es_remoto or provincia_db.lower() == "remoto desde rd":
        provincia, ciudad = "Remoto", "Remoto desde RD"
        ubicacion = "Remoto desde República Dominicana"
    else:
        provincia, ciudad = inferir_provincia_ciudad_rd(provincia_db or "Santo Domingo")
        ubicacion = provincia_db or f"{ciudad}, {provincia}"

    fecha_pub, dt_pub = parsear_fecha_iso(fila.get("created_at"))
    experiencia = str(fila.get("experiencia") or "").strip()
    area = str(fila.get("area") or "").strip()

    sal_mostrado, sueldo_num = construir_salario_estandar(
        min_val=fila.get("salario_min"),
        max_val=fila.get("salario_max"),
        currency="DOP",
        unit="MONTH",
    )

    aplicar_txt = etiquetas.get("aplicar", "")
    telefono = extraer_telefono_o_wa(aplicar_txt) or extraer_telefono_o_wa(desc)
    email = extraer_email(aplicar_txt) or extraer_email(desc)

    horario = normalizar_horario_estandar("Tiempo Completo" if "medio" not in (experiencia or "").lower() else "Medio Tiempo")
    if "medio tiempo" in desc.lower():
        horario = "Medio Tiempo"

    url_oferta = f"{BASE_URL}/vacantes/{vid}"
    id_of = generar_id_estable("enlace", url_oferta, vid)

    etiquetas_out = ["Remoto" if es_remoto else "Presencial"]
    if provincia and provincia != "Remoto":
        etiquetas_out.append(provincia)
    if area:
        etiquetas_out.append(area)
    if experiencia and experiencia.lower() != "no indica":
        etiquetas_out.append(experiencia)

    vacante = construir_vacante_estandar(
        id_oferta=id_of,
        puesto=puesto,
        empresa=empresa,
        ubicacion=ubicacion,
        provincia=provincia,
        ciudad=ciudad,
        pais="República Dominicana",
        modalidad="Remoto" if es_remoto else "Presencial",
        horario=horario,
        salario_mostrado=sal_mostrado,
        sueldo=sueldo_num,
        descripcion=desc,
        fecha_publicacion=fecha_pub,
        url_oferta=url_oferta,
        url_postular=aplicar_txt or url_oferta,
        portal="Enlace Laboral RD",
        telefono=telefono,
        email=email,
        requisitos=[str(r).strip() for r in requisitos if str(r).strip()][:12],
        beneficios=[str(b).strip() for b in beneficios if str(b).strip()][:10],
        etiquetas=etiquetas_out,
        area=area or "General",
    )
    return {"dt_pub": dt_pub, "vacante": vacante}


def ejecutar_scraping_enlaceaboral(
    dias_max: int = 30,
    max_paginas: int = 4,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(
        timeout=25,
        headers_extra={"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}", "Accept": "application/json"},
    )
    vacantes: List[Dict[str, Any]] = []
    ids_vistos = set()
    corte = (datetime.now(timezone.utc) - timedelta(days=max(dias_max, 1))).strftime("%Y-%m-%dT%H:%M:%SZ")

    print(f"[Enlace Laboral RD] Iniciando extracción vía Supabase REST (páginas={max_paginas}, días={dias_max}, límite={limite or 'sin límite'})...")
    for pag in range(max_paginas):
        offset = pag * PAGE_SIZE
        url = (
            f"{API_VACANTES}?select={COLUMNAS}"
            f"&estado=eq.publicada&created_at=gte.{corte}"
            f"&order=created_at.desc&limit={PAGE_SIZE}&offset={offset}"
        )
        datos = fetch_json(session, url)
        if not isinstance(datos, list) or not datos:
            break

        pagina_nuevas = 0
        for fila in datos:
            vid = str(fila.get("id") or "")
            if not vid or vid in ids_vistos:
                continue
            ids_vistos.add(vid)
            parsed = _convertir_fila(fila)
            if not parsed:
                continue
            if not es_fecha_en_rango(parsed["dt_pub"], dias_max):
                continue
            vac = parsed["vacante"]
            if not coincide_provincia_filtro(vac, provincia_filtro):
                continue
            vacantes.append(vac)
            pagina_nuevas += 1
            print(f"  + [{len(vacantes)}] {vac['puesto']} | {vac['empresa']} | {vac['formato_sueldo']} ({vac['formato_ubicacion']})")
            if limite > 0 and len(vacantes) >= limite:
                return enriquecer_con_ia_si_aplica(vacantes, usar_ai)

        if pagina_nuevas == 0:
            break
        time.sleep(0.3)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para Enlace Laboral RD (enlacelaboralrd.com) vía Supabase REST",
        output_default=DEFAULT_OUTPUT,
        paginas_default=4,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_enlaceaboral(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="Enlace Laboral RD",
        url_origen=f"{BASE_URL}/vacantes",
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[Enlace Laboral RD] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()