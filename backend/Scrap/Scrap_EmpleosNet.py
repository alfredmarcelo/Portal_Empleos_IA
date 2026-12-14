#!/usr/bin/env python3
"""
Scraper para Empleos.Net - República Dominicana (https://empleos.net).
Portal SSR clásico (charset iso-8859-1). Recorre las 16 páginas de áreas filtradas por
`pais/republica_dominicana` más el listado general `/vacantes`, y enriquece cada ficha desde
`/puesto/<id>` validando que la ubicación pertenezca a República Dominicana vía `og:title`.
"""

from __future__ import annotations

import os
import re
import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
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
    fetch_text,
    generar_id_estable,
    guardar_vacantes_atomico,
    inferir_provincia_ciudad_rd,
    limpiar_html_texto,
    normalizar_horario_estandar,
)

BASE_URL = "https://empleos.net"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_empleosnet.json")

AREAS_RD = [
    "administracion", "aduanas", "comercial", "compras", "contabilidad", "docencia",
    "finanzas", "ingenieria", "logistica", "mantenimiento", "recursos_humanos",
    "restaurante", "salud_ocupacional", "servicio_al_cliente", "turismo", "ventas",
]

_SECCIONES_DESC = {
    "acerca de la vacante", "funciones del puesto", "experiencia deseada",
    "habilidades deseadas", "habilidades técnicas", "habilidades blandas", "otros detalles",
}


def _parsear_fecha_es(raw: str) -> Tuple[str, Optional[datetime]]:
    """Convierte fechas `dd-mm-yyyy` del portal a ('YYYY-MM-DD', dt)."""
    s = str(raw or "").strip()
    m = re.search(r"(\d{1,2})-(\d{1,2})-(\d{4})", s)
    if m:
        try:
            dt = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            return dt.strftime("%Y-%m-%d"), dt
        except ValueError:
            pass
    hoy = datetime.now()
    return hoy.strftime("%Y-%m-%d"), None


def _es_rd(og_title: str, ubicacion: str) -> bool:
    blob = f"{og_title} {ubicacion}".lower()
    if "rep. dominicana" in blob or "republica dominicana" in blob or "república dominicana" in blob:
        return True
    marcadores_rd = ("santo domingo", "santiago", "la romana", "puerto plata", "san pedro",
                     "la vega", "san cristóbal", "san cristobal", "duarte", "la altagracia",
                     "punta cana", "higüey", "higuey", "salcedo", "bonao", "moca", "azua", "barahona")
    return any(m in blob for m in marcadores_rd) and not any(
        x in blob for x in ("costa rica", "panamá", "panama", "guatemala", "honduras", "el salvador",
                            "nicaragua", "méxico", "mexico", "colombia", "perú", "peru", "españa", "chile", "argentina")
    )


def _secciones_por_h4(soup: BeautifulSoup) -> Dict[str, str]:
    """Agrupa el contenido de la ficha bajo el último <h4> que lo precede."""
    secciones: Dict[str, str] = {}
    clave_actual = ""
    acumulados: List[str] = []
    for el in soup.find_all(["h4", "p", "ul"]):
        if el.name == "h4":
            if clave_actual:
                secciones[clave_actual] = "\n".join(acumulados).strip()
            clave_actual = el.get_text(" ", strip=True).lower()
            acumulados = []
        elif clave_actual:
            txt = el.get_text(" ", strip=True)
            if txt and txt not in acumulados[-3:]:
                acumulados.append(txt)
    if clave_actual:
        secciones[clave_actual] = "\n".join(acumulados).strip()
    return secciones


def _parsear_detalle(html: str, url_oferta: str) -> Optional[Dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")

    og_title = ""
    meta_og = soup.find("meta", attrs={"property": "og:title"})
    if meta_og and meta_og.get("content"):
        og_title = str(meta_og["content"]).strip()
    m_pais = re.search(r"\(([^()]{3,40})\)\s*$", og_title)
    pais_og = m_pais.group(1).strip() if m_pais else ""
    puesto = og_title[: m_pais.start()].strip() if m_pais else og_title
    if not puesto:
        h1 = soup.find("h1")
        puesto = h1.get_text(" ", strip=True) if h1 else ""
    if len(puesto) < 4:
        return None

    secciones = _secciones_por_h4(soup)

    empresa = ""
    h4s = soup.find_all("h4")
    if h4s:
        empresa = h4s[0].get_text(" ", strip=True)
    if not empresa or empresa.lower() in ("acerca de la vacante",):
        empresa = "Confidencial"

    fecha_pub, dt_pub = ("", None)
    m_fecha = re.search(r"Publicado el:\s*(\d{1,2}-\d{1,2}-\d{4})", soup.get_text(" ", strip=True))
    if m_fecha:
        fecha_pub, dt_pub = _parsear_fecha_es(m_fecha.group(1))
    if not dt_pub:
        fecha_pub, dt_pub = _parsear_fecha_es("")

    ubicacion = secciones.get("ubicación del puesto", "") or secciones.get("ubicacion del puesto", "")
    if not _es_rd(pais_og or puesto, ubicacion):
        return None

    provincia, ciudad = inferir_provincia_ciudad_rd(ubicacion or "Santo Domingo")

    partes_desc = []
    acerca = secciones.get("acerca de la vacante", "")
    funciones = secciones.get("funciones del puesto", "")
    experiencia = secciones.get("experiencia deseada", "")
    habilidades = secciones.get("habilidades deseadas", "")
    if acerca:
        partes_desc.append(f"Acerca de la vacante:\n{acerca}")
    if funciones:
        partes_desc.append(f"Funciones del puesto:\n{funciones}")
    if experiencia:
        partes_desc.append(f"Experiencia deseada:\n{experiencia}")
    if habilidades:
        partes_desc.append(f"Habilidades:\n{habilidades}")
    desc = limpiar_html_texto("\n\n".join(partes_desc))
    if not desc:
        desc = f"Oportunidad laboral para el puesto de {puesto} en {empresa}."

    requisitos_txt = secciones.get("requisitos del puesto", "")
    nivel = secciones.get("nivel académico", "") or secciones.get("nivel academico", "")
    requisitos: List[str] = []
    for ln in requisitos_txt.splitlines():
        s = ln.strip("-• ").strip()
        if len(s) >= 8:
            requisitos.append(s)
    if nivel:
        requisitos.append(f"Nivel académico: {nivel}")

    salario_txt = secciones.get("salario", "")
    sal_mostrado, sueldo_num = construir_salario_estandar(texto_raw=salario_txt, currency="DOP") if salario_txt else ("A convenir", 0)

    area = secciones.get("area del puesto", "") or secciones.get("área del puesto", "")
    horario = normalizar_horario_estandar("Tiempo Completo")

    m_id = re.search(r"/puesto/(\d+)", url_oferta)
    id_of = generar_id_estable("empleosnet", url_oferta, m_id.group(1) if m_id else None)

    telefono = extraer_telefono_o_wa(html)
    email = extraer_email(html)

    vacante = construir_vacante_estandar(
        id_oferta=id_of,
        puesto=puesto,
        empresa=empresa,
        ubicacion=ubicacion or f"{ciudad}, {provincia}",
        provincia=provincia,
        ciudad=ciudad,
        pais="República Dominicana",
        modalidad="Presencial",
        horario=horario,
        salario_mostrado=sal_mostrado,
        sueldo=sueldo_num,
        descripcion=desc,
        fecha_publicacion=fecha_pub,
        url_oferta=url_oferta,
        url_postular=url_oferta,
        portal="Empleos.Net RD",
        telefono=telefono,
        email=email,
        requisitos=requisitos[:12],
        etiquetas=["Presencial", provincia] if provincia != "N/A" else ["Presencial"],
        area=area or "General",
        requisitos_educativos=nivel or "No especificado",
    )
    return {"dt_pub": dt_pub, "vacante": vacante}


def _enlaces_puesto(html: str) -> List[str]:
    soup = BeautifulSoup(html, "html.parser")
    enlaces: List[str] = []
    vistos = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if href.startswith("/puesto/") or "empleos.net/puesto/" in href:
            full = urljoin(BASE_URL, href.split("&")[0].split("?")[0])
            if re.search(r"/puesto/\d+", full) and full not in vistos:
                vistos.add(full)
                enlaces.append(full)
    return enlaces


def ejecutar_scraping_empleosnet(
    dias_max: int = 30,
    max_paginas: int = 1,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    session = crear_sesion(timeout=20)
    vacantes: List[Dict[str, Any]] = []
    urls_vistas = set()

    paginas_fuente = [f"{BASE_URL}/vacantes"]
    paginas_fuente += [f"{BASE_URL}/area/{a}/pais/republica_dominicana" for a in AREAS_RD]

    print(f"[Empleos.Net RD] Iniciando extracción ({len(paginas_fuente)} listados, días={dias_max}, límite={limite or 'sin límite'})...")
    for url_pag in paginas_fuente:
        html = fetch_text(session, url_pag)
        if not html:
            continue
        for url_of in _enlaces_puesto(html):
            if url_of in urls_vistas:
                continue
            urls_vistas.add(url_of)
            h_det = fetch_text(session, url_of)
            if not h_det:
                continue
            parsed = _parsear_detalle(h_det, url_of)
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
        descripcion="Scraper para Empleos.Net - filtro República Dominicana (empleos.net)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=1,
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_empleosnet(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="Empleos.Net RD",
        url_origen=f"{BASE_URL}/area/ventas/pais/republica_dominicana",
        filtros_extra={"dias_max": args.dias, "max_paginas": args.paginas, "provincia": args.provincia},
    )
    print(f"[Empleos.Net RD] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()