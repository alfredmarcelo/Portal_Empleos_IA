#!/usr/bin/env python3
"""
Scraper para RemoteJobify (https://remotejobify.app/remote-jobs/dominican-republic/).
Extrae empleos remotos (y remotos/híbridos) elegibles explícitamente desde República Dominicana,
combinando las rutas canónicas por categoría/rol permitidas en `robots.txt` y el JSON-LD
`schema.org/JobPosting` (con respaldo HTML) de cada oferta.
"""

from __future__ import annotations

import os
import re
import sys
import time
from datetime import datetime, timedelta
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
    es_elegible_para_rd_remoto,
    es_fecha_en_rango,
    extraer_json_ld_job_postings,
    fetch_text,
    generar_id_estable,
    guardar_vacantes_atomico,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

BASE_URL = "https://remotejobify.app"
START_URL = f"{BASE_URL}/remote-jobs/dominican-republic/"
DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_remotejobify.json")

# Rutas canónicas para República Dominicana (respetan robots.txt evitando `/*?*page=`)
DR_FEED_PATHS: Tuple[str, ...] = (
    "",
    "?hybrid=1",
    "engineering/",
    "marketing/",
    "sales/",
    "operations/",
    "data/",
    "customer-support/",
    "finance-legal/",
    "design/",
    "people/",
    "product/",
    "devops/",
    "security/",
    "qa-testing/",
    "contract/",
    "part-time/",
    "entry-level/",
    "for-accountants/",
    "for-call-centre-agents/",
    "for-fresh-graduates/",
    "for-graphic-designers/",
    "for-it-support/",
    "for-marketers/",
    "for-nurses/",
    "for-recruiters/",
    "for-salespeople/",
    "for-teachers/",
    "for-virtual-assistants/",
    "for-writers/",
)

_MESES_EN = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_HORARIO_TOKENS = {
    "full-time", "part-time", "contract", "contractor",
    "freelance", "internship", "temporary", "full time", "part time",
}

_SENIORITY_TOKENS = {
    "entry-level", "junior", "mid-level", "mid", "senior",
    "lead", "manager", "director or above", "executive",
}


def _parsear_fecha_remotejobify(raw: Any) -> Tuple[str, Optional[datetime]]:
    """Convierte fechas de RemoteJobify (`11 Dec`, `9 December 2026`, `2026-12-11`, relativas) a `('YYYY-MM-DD', dt)`."""
    if not raw:
        return datetime.now().strftime("%Y-%m-%d"), None

    txt = re.sub(r"^(?:posted|published)\s+", "", str(raw).strip(), flags=re.IGNORECASE).strip()
    m_en = re.match(r"^(\d{1,2})\s+([A-Za-z]+)(?:\s+(\d{4}))?$", txt)
    if m_en:
        dia = int(m_en.group(1))
        mes = _MESES_EN.get(m_en.group(2).lower())
        anio_raw = m_en.group(3)
        if mes and 1 <= dia <= 31:
            ahora = datetime.now()
            anio = int(anio_raw) if anio_raw else ahora.year
            try:
                dt = datetime(anio, mes, dia)
                if not anio_raw and dt > ahora + timedelta(days=2):
                    dt = datetime(anio - 1, mes, dia)
                return dt.strftime("%Y-%m-%d"), dt
            except ValueError:
                pass

    return parsear_fecha_iso(txt)


def _extraer_cards_listado(html: str) -> List[Dict[str, Any]]:
    """Extrae metadatos limpios de cada tarjeta de vacante válida en una página de listado."""
    soup = BeautifulSoup(html, "html.parser")
    cards: List[Dict[str, Any]] = []

    for li in soup.select("li.rounded-xl"):
        a_job = li.find("a", href=lambda h: bool(h and "/jobs/" in h))
        if not a_job:
            continue

        href = str(a_job["href"]).split("?")[0].strip()
        url_oferta = urljoin(BASE_URL, href.rstrip("/") + "/")
        m_uuid = re.search(r"/jobs/([0-9a-fA-F-]{32,36})", url_oferta)
        uuid_job = m_uuid.group(1) if m_uuid else ""

        btn_save = li.find("button", attrs={"data-save": True})
        a_apply = li.find("a", attrs={"data-apply-link": True})
        url_postular = (
            (btn_save.get("data-apply") if btn_save else None)
            or (a_apply.get("href") if a_apply else None)
            or url_oferta
        )
        puesto = (
            (btn_save.get("data-title") if btn_save else None)
            or a_job.get_text(" ", strip=True)
        )
        empresa = (
            (btn_save.get("data-company") if btn_save else None)
            or (li.find("a", href=lambda h: bool(h and "/companies/" in h)).get_text(" ", strip=True)
                if li.find("a", href=lambda h: bool(h and "/companies/" in h)) else "")
            or "Confidencial"
        )

        badge_el = li.select_one("span.rounded-md")
        badge = badge_el.get_text(" ", strip=True) if badge_el else ""

        salary_card = ""
        posted_raw = ""
        loc_span = ""
        for p_el in li.find_all("p"):
            sr = p_el.find("span", class_="sr-only")
            if sr and "salary" in sr.get_text(strip=True).lower():
                salary_card = re.sub(r"^\s*Salary:\s*", "", p_el.get_text(" ", strip=True), flags=re.I).strip()
            comp_link = p_el.find("a", href=lambda h: bool(h and "/companies/" in h))
            if comp_link:
                sp_loc = p_el.find("span")
                if sp_loc:
                    loc_span = sp_loc.get_text(" ", strip=True)
            txt_p = p_el.get_text(" ", strip=True)
            m_post = re.search(r"Posted\s+([^·]+)", txt_p, flags=re.IGNORECASE)
            if m_post and not posted_raw:
                posted_raw = m_post.group(1).strip()

        tags = [
            tag_li.get_text(" ", strip=True)
            for tag_li in li.select('ul[aria-label="About the job"] li')
            if tag_li.get_text(" ", strip=True)
        ]
        proof_el = li.select_one("mark.proof")
        proof_quote = proof_el.get_text(" ", strip=True) if proof_el else ""

        cards.append(
            {
                "uuid": uuid_job or (btn_save.get("data-save") if btn_save else ""),
                "url_oferta": url_oferta,
                "url_postular": str(url_postular).strip() or url_oferta,
                "puesto": str(puesto).strip(),
                "empresa": str(empresa).strip(),
                "badge": badge,
                "salary_card": salary_card,
                "loc_span": loc_span,
                "tags": tags,
                "proof_quote": proof_quote,
                "posted_raw": posted_raw,
            }
        )

    return cards


def _extraer_desc_html_fallback(soup: BeautifulSoup) -> str:
    """Extrae la descripción completa desde el bloque HTML `<section>` cuando falta JSON-LD `JobPosting`."""
    for h in soup.find_all(["h2", "h3"]):
        if "job description" in h.get_text(" ", strip=True).lower():
            sec = h.find_parent(["section", "div", "article"])
            if not sec:
                continue
            clon = BeautifulSoup(str(sec), "html.parser")
            for el in clon.find_all(["h2", "h3", "button"]):
                if "job description" in el.get_text(" ", strip=True).lower() or "read the full description" in el.get_text(" ", strip=True).lower():
                    el.decompose()
            texto = limpiar_html_texto(str(clon))
            texto = re.sub(r"^From\s+.*?’s job post, as they wrote it\.\s*", "", texto, flags=re.IGNORECASE).strip()
            texto = re.sub(r"\n?Read the full description\n?", "\n", texto, flags=re.IGNORECASE).strip()
            if texto:
                return texto
    main = soup.find("main")
    return limpiar_html_texto(str(main)) if main else ""


def _extraer_fecha_detalle_html(soup: BeautifulSoup) -> str:
    for dt_el in soup.find_all("dt"):
        if dt_el.get_text(" ", strip=True).lower() == "posted":
            dd_el = dt_el.find_next_sibling("dd")
            if dd_el:
                return dd_el.get_text(" ", strip=True)
    return ""


def _resolver_alcance_ubicacion(
    badge: str,
    loc_reqs: List[Any],
    loc_span: str,
    es_feed_hybrid: bool,
    titulo: str,
    descripcion: str,
) -> Tuple[str, str, str, str, str]:
    """Determina `(ubicacion, provincia, ciudad, pais, modalidad)` conservando elegibilidad RD."""
    badge_low = (badge or "").lower()
    loc_low = (loc_span or "").lower()
    es_hybrid_rd = (
        es_feed_hybrid
        or "hybrid" in loc_low
    ) and any(k in f"{loc_low} {titulo.lower()}" for k in ("dominican republic", "santo domingo", "santiago"))

    if es_hybrid_rd:
        ciudad_rd = "Santo Domingo" if "santo domingo" in loc_low else ("Santiago" if "santiago" in loc_low else "República Dominicana")
        return f"Híbrido ({ciudad_rd}, RD)", ciudad_rd, ciudad_rd, "República Dominicana", "Híbrido"

    if "dominican republic" in badge_low:
        return "Remoto (RD)", "Remoto", "República Dominicana", "República Dominicana", "Remoto"
    if "latin america" in badge_low:
        return "Remoto (LATAM)", "Remoto", "LATAM", "Remoto (EE. UU. / LATAM)", "Remoto"
    if "americas" in badge_low:
        return "Remoto (EE. UU. / LATAM)", "Remoto", "Américas / EE. UU.", "Remoto (EE. UU. / LATAM)", "Remoto"
    if "worldwide" in badge_low:
        return "Remoto (Worldwide)", "Remoto", "Worldwide", "Remoto (Internacional / RD)", "Remoto"

    elegible, ubic_et = es_elegible_para_rd_remoto(
        ubicaciones_texto=badge or loc_span or "Dominican Republic",
        applicant_locations=loc_reqs,
        titulo=titulo,
        descripcion=descripcion,
    )
    ubicacion_final = ubic_et if elegible else "Remoto (RD)"
    ciudad_final = (
        "Worldwide"
        if "worldwide" in ubicacion_final.lower()
        else ("LATAM" if "latam" in ubicacion_final.lower() else "República Dominicana")
    )
    return ubicacion_final, "Remoto", ciudad_final, "Remoto (Internacional / RD)", "Remoto"


def _parsear_detalle_remotejobify(
    html_det: str,
    card: Dict[str, Any],
    es_feed_hybrid: bool = False,
) -> Optional[Dict[str, Any]]:
    """Combina JSON-LD `JobPosting` (si existe) con el respaldo HTML y metadatos de tarjeta."""
    soup = BeautifulSoup(html_det, "html.parser")
    jps = extraer_json_ld_job_postings(html_det)
    jp = jps[0] if jps else {}

    h1 = soup.find("h1")
    puesto = (jp.get("title") or card.get("puesto") or (h1.get_text(" ", strip=True) if h1 else "")).strip()
    if not puesto:
        return None

    org = jp.get("hiringOrganization")
    empresa = (
        (org.get("name") if isinstance(org, dict) else str(org or "")).strip()
        or card.get("empresa")
        or "Confidencial"
    )

    desc = limpiar_html_texto(jp.get("description") or "")
    if not desc:
        desc = _extraer_desc_html_fallback(soup)

    proof_quote = (card.get("proof_quote") or "").strip()
    if proof_quote and proof_quote.strip("“”\"") not in desc:
        desc = f"{desc}\n\nElegibilidad verificada: {proof_quote}".strip() if desc else proof_quote

    fecha_raw = jp.get("datePosted") or _extraer_fecha_detalle_html(soup) or card.get("posted_raw")
    fecha_pub, dt_pub = _parsear_fecha_remotejobify(fecha_raw)
    fecha_exp, _ = _parsear_fecha_remotejobify(jp.get("validThrough")) if jp.get("validThrough") else ("", None)

    loc_reqs = jp.get("applicantLocationRequirements")
    if isinstance(loc_reqs, dict):
        loc_reqs = [loc_reqs]
    elif isinstance(loc_reqs, str):
        loc_reqs = [loc_reqs]
    elif not isinstance(loc_reqs, list):
        loc_reqs = []

    ubicacion, provincia, ciudad, pais, modalidad = _resolver_alcance_ubicacion(
        badge=card.get("badge", ""),
        loc_reqs=loc_reqs,
        loc_span=card.get("loc_span", ""),
        es_feed_hybrid=es_feed_hybrid,
        titulo=puesto,
        descripcion=desc,
    )

    sal_mostrado, sueldo_num = ("A convenir", 0)
    bs = jp.get("baseSalary")
    if isinstance(bs, dict):
        val = bs.get("value") if isinstance(bs.get("value"), dict) else bs
        sal_mostrado, sueldo_num = construir_salario_estandar(
            min_val=val.get("minValue") or val.get("value"),
            max_val=val.get("maxValue"),
            currency=bs.get("currency") or "USD",
            unit=val.get("unitText") or "",
            texto_raw=card.get("salary_card", ""),
        )
    elif card.get("salary_card"):
        sal_mostrado, sueldo_num = construir_salario_estandar(
            currency="USD",
            texto_raw=card["salary_card"],
        )

    tags_card = list(card.get("tags") or [])
    area = next(
        (t for t in tags_card if t.lower() not in _HORARIO_TOKENS and t.lower() not in _SENIORITY_TOKENS),
        "General",
    )
    horario_raw = jp.get("employmentType") or next(
        (t for t in tags_card if t.lower() in _HORARIO_TOKENS),
        "Tiempo Completo",
    )
    horario = normalizar_horario_estandar(horario_raw)

    id_nativo = (
        (jp.get("identifier") or {}).get("value")
        if isinstance(jp.get("identifier"), dict)
        else card.get("uuid")
    ) or card.get("uuid")
    url_oferta = card["url_oferta"]
    id_of = generar_id_estable("rjf", url_oferta, id_nativo)

    etiquetas = [modalidad, "USD", "RD Elegible"] + [t for t in tags_card if t][:4]

    return {
        "dt_pub": dt_pub,
        "vacante": construir_vacante_estandar(
            id_oferta=id_of,
            puesto=puesto,
            empresa=empresa,
            ubicacion=ubicacion,
            provincia=provincia,
            ciudad=ciudad,
            pais=pais,
            modalidad=modalidad,
            horario=horario,
            salario_mostrado=sal_mostrado,
            sueldo=sueldo_num,
            descripcion=desc,
            fecha_publicacion=fecha_pub,
            url_oferta=url_oferta,
            url_postular=card.get("url_postular") or url_oferta,
            portal="RemoteJobify",
            fecha_expiracion=fecha_exp,
            area=area,
            etiquetas=etiquetas,
        ),
    }


def ejecutar_scraping_remotejobify(
    dias_max: int = 30,
    max_paginas: int = len(DR_FEED_PATHS),
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
) -> List[Dict[str, Any]]:
    """Extrae y normaliza empleos remotos para RD desde `remotejobify.app` respetando `robots.txt`."""
    session = crear_sesion(timeout=20)
    rutas = DR_FEED_PATHS[: max(1, min(max_paginas, len(DR_FEED_PATHS)))]
    vacantes: List[Dict[str, Any]] = []
    urls_vistas = set()

    print(
        f"[RemoteJobify] Extrayendo ofertas abiertas a RD "
        f"(rutas={len(rutas)}, días={dias_max}, límite={limite or 'sin límite'})..."
    )

    for subruta in rutas:
        url_feed = f"{START_URL}{subruta}"
        es_hybrid = "hybrid=1" in subruta
        html_feed = fetch_text(session, url_feed)
        if not html_feed:
            continue

        cards = _extraer_cards_listado(html_feed)
        for card in cards:
            u_of = card["url_oferta"]
            if u_of in urls_vistas:
                continue
            urls_vistas.add(u_of)

            # Descarte temprano usando la fecha visible en tarjeta antes de pedir el detalle
            if card.get("posted_raw") and dias_max > 0:
                _, dt_card = _parsear_fecha_remotejobify(card["posted_raw"])
                if dt_card is not None and not es_fecha_en_rango(dt_card, dias_max):
                    continue

            html_det = fetch_text(session, u_of)
            if not html_det:
                continue

            parsed = _parsear_detalle_remotejobify(html_det, card, es_feed_hybrid=es_hybrid)
            if not parsed or not es_fecha_en_rango(parsed["dt_pub"], dias_max):
                continue

            vac = parsed["vacante"]
            if not coincide_provincia_filtro(vac, provincia_filtro):
                continue

            vacantes.append(vac)
            print(f"  + [RemoteJobify #{len(vacantes)}] {vac['puesto']} | {vac['empresa']} | {vac['formato_sueldo']}")

            if limite > 0 and len(vacantes) >= limite:
                return enriquecer_con_ia_si_aplica(vacantes, usar_ai)

            time.sleep(0.15)

        time.sleep(0.15)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper para RemoteJobify (https://remotejobify.app/remote-jobs/dominican-republic/)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=len(DR_FEED_PATHS),
    )
    args = parser.parse_args()
    vacantes = ejecutar_scraping_remotejobify(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="RemoteJobify",
        url_origen=START_URL,
        filtros_extra={
            "dias_max": args.dias,
            "max_paginas": args.paginas,
            "provincia": args.provincia,
        },
    )
    print(f"[RemoteJobify] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()
