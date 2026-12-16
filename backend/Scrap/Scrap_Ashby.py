#!/usr/bin/env python3
"""
Scraper para la API pública de tableros de empleo de AshbyHQ:
  https://api.ashbyhq.com/posting-api/job-board/{empresa}?includeCompensation=true

Consulta múltiples empresas verificadas (RD directo, LATAM, Américas / AMER y
remoto Worldwide/Global), filtra vacantes activas (`isListed != False`) elegibles
para candidatos en República Dominicana, normaliza compensación (`summaryComponents`)
y genera `backend/Scrap/vacantes_ashby.json`.
"""

from __future__ import annotations

import concurrent.futures
import os
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRAP_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRAP_DIR not in sys.path:
    sys.path.insert(0, SCRAP_DIR)

from scrap_comun import (
    coincide_provincia_filtro,
    construir_salario_estandar,
    construir_vacante_estandar,
    crear_parser_scraper,
    crear_sesion,
    enriquecer_con_ia_si_aplica,
    ejecutar_qdrant_si_aplica,
    es_elegible_para_rd_remoto,
    es_fecha_en_rango,
    fetch_json,
    generar_id_estable,
    guardar_vacantes_atomico,
    limpiar_html_texto,
    normalizar_horario_estandar,
    parsear_fecha_iso,
)

DEFAULT_OUTPUT = os.path.join(SCRAP_DIR, "vacantes_ashby.json")
ASHBY_API_TEMPLATE = "https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"

# Empresas verificadas con tableros activos en `api.ashbyhq.com/posting-api/job-board/{slug}`
# Formato: (slug_tablero, nombre_empresa, enfoque_regional)
ASHBY_BOARDS: List[Tuple[str, str, str]] = [
    # Directo RD / LATAM Nearshore & Remoto
    ("hirehangar", "Hire Hangar", "RD / LATAM / Global"),
    ("truelogic", "Truelogic Software", "LATAM"),
    ("whippy", "Whippy", "LATAM / Worldwide"),
    ("hauler-hero", "Hauler Hero", "LATAM"),
    ("the-global-talent-co", "The Global Talent Co.", "LATAM / Global"),
    ("singular", "Singular", "LATAM"),
    ("addi", "Addi", "LATAM"),
    ("breakmark", "Breakmark", "LATAM"),
    ("winona", "Winona", "LATAM"),
    ("wagmo", "Wagmo", "LATAM"),
    ("pragmatike", "Pragmatike", "RD / LATAM"),
    ("latamcent", "LatamCent", "LATAM"),
    ("owner", "Owner.com", "LATAM"),
    ("optery", "Optery", "LATAM"),
    ("simetrik", "Simetrik", "LATAM"),
    ("silver", "Silver", "LATAM"),
    ("kueski", "Kueski", "LATAM"),
    ("belvo", "Belvo", "LATAM"),
    ("nubank", "Nubank", "LATAM"),
    # Américas / AMER / Zona horaria compatible (UTC-4 / UTC-5)
    ("supabase", "Supabase", "Global / AMER"),
    ("clickhouse", "ClickHouse", "AMER / LATAM"),
    ("revenuecat", "RevenueCat", "Americas / Global"),
    ("resend", "Resend", "Americas"),
    ("oyster", "Oyster", "Americas / Global"),
    ("percona", "Percona", "Americas / Global"),
    ("river", "River", "Americas"),
    ("testgorilla", "TestGorilla", "Americas / Global"),
    ("asymmetric.re", "Asymmetric Research", "AMER"),
    ("checkly", "Checkly", "Eastern Time / Americas"),
    ("posthog", "PostHog", "Americas / Global"),
    ("circle", "Circle", "Americas / Worldwide"),
    ("attio", "Attio", "Global / Americas"),
    ("linear", "Linear", "Americas / Remote"),
    ("livekit", "LiveKit", "Americas / Global"),
    ("webflow", "Webflow", "Americas / Global"),
    # Worldwide / Global Remote-First (AI, Cloud, SaaS, Web3)
    ("rwazi", "Rwazi", "Worldwide"),
    ("aptura", "Aptura", "Global"),
    ("skelar", "Skelar", "Global"),
    ("tentens-tech", "Tentens Tech", "Global"),
    ("railway", "Railway", "Global"),
    ("trust-wallet", "Trust Wallet", "Global"),
    ("centreforeffectivealtruism", "Centre for Effective Altruism", "Global"),
    ("fal-ai", "fal.ai", "Global"),
    ("flipper", "Flipper", "Global"),
    ("jiga", "Jiga", "Worldwide"),
    ("heymilo", "HeyMilo", "Global"),
    ("rime", "Rime", "Global"),
    ("nethermind", "Nethermind", "Worldwide"),
    ("helius", "Helius", "Global / Remote"),
    ("squads", "Squads", "Global / Remote"),
    ("phantom", "Phantom", "Global / Remote"),
    ("alchemy", "Alchemy", "Global / Remote"),
    ("uniswap", "Uniswap", "Global / Remote"),
    ("quicknode", "QuickNode", "Global / Remote"),
    ("consensys", "Consensys", "Global / Remote"),
    ("magiceden", "Magic Eden", "Global / Remote"),
    ("opensea", "OpenSea", "Global / Remote"),
    ("elevenlabs", "ElevenLabs", "Global / Remote"),
    ("notion", "Notion", "Global / Americas"),
    ("openai", "OpenAI", "Global / Americas"),
    ("ramp", "Ramp", "Global / Americas"),
    ("far.ai", "FAR AI", "Global / Remote"),
    ("fireworks", "Fireworks AI", "Global / Remote"),
    ("polar", "Polar", "Global / Americas"),
    ("clerk", "Clerk", "Global / Remote"),
    ("lightdash", "Lightdash", "Global / Remote"),
]

_NOMBRE_POR_SLUG = {sl: nom for sl, nom, _ in ASHBY_BOARDS}


def _extraer_ubicaciones_ashby(job: Dict[str, Any]) -> Tuple[str, List[str], bool]:
    """Combina ubicación principal, ubicaciones secundarias y flags remotos de Ashby."""
    partes: List[str] = []
    locs_lista: List[str] = []

    def _agregar(valor: Any) -> None:
        s = str(valor or "").strip()
        if s and s not in partes:
            partes.append(s)
        if s and s not in locs_lista:
            locs_lista.append(s)

    _agregar(job.get("location"))

    addr_main = (job.get("address") or {}).get("postalAddress") or {}
    if isinstance(addr_main, dict) and addr_main.get("addressCountry"):
        _agregar(addr_main.get("addressCountry"))

    for sec in job.get("secondaryLocations") or []:
        if not isinstance(sec, dict):
            continue
        _agregar(sec.get("location"))
        addr_sec = (sec.get("address") or {}).get("postalAddress") or {}
        if isinstance(addr_sec, dict) and addr_sec.get("addressCountry"):
            _agregar(addr_sec.get("addressCountry"))

    wtype = str(job.get("workplaceType") or "").strip().lower()
    blob_low = " ".join(partes).lower()
    es_remoto_o_rd = bool(
        job.get("isRemote")
        or wtype == "remote"
        or "remote" in blob_low
        or "remoto" in blob_low
        or "dominican republic" in blob_low
        or "república dominicana" in blob_low
        or "santo domingo" in blob_low
    )
    return ", ".join(partes), locs_lista, es_remoto_o_rd


def _extraer_compensacion_ashby(comp: Any) -> Tuple[str, int]:
    """Extrae compensación estructurada desde `summaryComponents`, `compensationTiers` o resumen textual."""
    if not isinstance(comp, dict):
        return "A convenir", 0

    tier_summary = str(comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary") or "").strip()
    summary = [c for c in (comp.get("summaryComponents") or []) if isinstance(c, dict)]

    # Priorizar componentes salariales (evitar confundir acciones/equity con sueldo)
    salariales = [
        c for c in summary
        if str(c.get("compensationType") or "").lower() in ("salary", "base", "hourly", "")
        and (c.get("minValue") or c.get("maxValue"))
    ]
    elegido = salariales[0] if salariales else None

    if elegido is None:
        for tier in comp.get("compensationTiers") or []:
            if not isinstance(tier, dict):
                continue
            for c in tier.get("components") or []:
                if isinstance(c, dict) and str(c.get("compensationType") or "").lower() in ("salary", "base", "hourly", "") and (c.get("minValue") or c.get("maxValue")):
                    elegido = c
                    break
            if elegido is not None:
                break

    if elegido is not None:
        raw_interval = str(elegido.get("interval") or "").upper()
        unit = "hour" if "HOUR" in raw_interval else ("year" if "YEAR" in raw_interval else ("month" if "MONTH" in raw_interval else ""))
        currency = str(elegido.get("currencyCode") or "USD").upper()
        # Ignorar divisas no soportadas directamente sin tasa confiable salvo USD/EUR/DOP
        if currency in ("USD", "DOP", "EUR"):
            sal_m, sueldo_n = construir_salario_estandar(
                min_val=elegido.get("minValue"),
                max_val=elegido.get("maxValue"),
                currency=currency,
                unit=unit,
                texto_raw=tier_summary,
            )
            if sueldo_n > 0:
                return sal_m, sueldo_n

    if tier_summary:
        # Evitar falsos montos cuando solo describe equidad/acciones sin salario
        low_sum = tier_summary.lower()
        cur_txt = "EUR" if ("€" in tier_summary or "eur" in low_sum) else "USD"
        if re.search(r"[\$€]|usd|eur", low_sum):
            return construir_salario_estandar(currency=cur_txt, texto_raw=tier_summary)

    return "A convenir", 0


def _mapear_destino_geografico(ubic_etiqueta: str, workplace_type: str = "") -> Tuple[str, str, str, str]:
    """Convierte la etiqueta de elegibilidad RD en `(provincia, ciudad, pais, modalidad)`."""
    low = (ubic_etiqueta or "").lower()
    modalidad = "Híbrido" if workplace_type.lower() == "hybrid" and "rd" in low else "Remoto"
    if "(rd)" in low:
        return "Remoto", "República Dominicana", "República Dominicana", modalidad
    if "ee. uu." in low:
        return "Remoto", "Américas / EE. UU.", "Remoto (EE. UU. / LATAM)", modalidad
    if "latam" in low:
        return "Remoto", "LATAM", "Remoto (EE. UU. / LATAM)", modalidad
    if "worldwide" in low:
        return "Remoto", "Worldwide", "Remoto (Worldwide / RD)", modalidad
    return "Remoto", "Internacional", "Remoto (Internacional)", modalidad


def _normalizar_empresa_slug(slug: str) -> str:
    if slug in _NOMBRE_POR_SLUG:
        return _NOMBRE_POR_SLUG[slug]
    partes = [p for p in re.split(r"[-_.]+", slug) if p]
    return " ".join(p.capitalize() for p in partes) or slug


def _consultar_tablero_ashby(
    slug: str,
    empresa_nombre: str,
    dias_max: int = 30,
    timeout: int = 16,
) -> List[Dict[str, Any]]:
    """Consulta el endpoint público de Ashby para una empresa y normaliza sus ofertas elegibles RD."""
    session = crear_sesion(timeout=timeout)
    data = fetch_json(session, ASHBY_API_TEMPLATE.format(slug=slug), timeout=timeout, reintentos=1)
    if not isinstance(data, dict):
        return []

    slug_id = re.sub(r"[^a-z0-9]+", "_", slug.lower()).strip("_") or "empresa"
    resultados: List[Dict[str, Any]] = []

    for j in data.get("jobs") or []:
        if not isinstance(j, dict) or j.get("isListed") is False:
            continue

        titulo = (j.get("title") or "").strip()
        url_of = (j.get("jobUrl") or "").strip()
        if not titulo or not url_of:
            continue

        ubic_txt, locs_lista, es_remoto_o_rd = _extraer_ubicaciones_ashby(j)
        if not es_remoto_o_rd:
            continue

        desc = limpiar_html_texto(j.get("descriptionPlain") or j.get("descriptionHtml") or "")
        elegible, ubic_et = es_elegible_para_rd_remoto(
            ubicaciones_texto=ubic_txt,
            applicant_locations=locs_lista,
            titulo=titulo,
            descripcion=desc,
        )
        if not elegible:
            continue

        fecha_pub, dt_pub = parsear_fecha_iso(j.get("publishedAt"))
        if not es_fecha_en_rango(dt_pub, dias_max):
            continue

        sal_m, sueldo_n = _extraer_compensacion_ashby(j.get("compensation"))
        prov, ciudad, pais, modalidad = _mapear_destino_geografico(
            ubic_et, workplace_type=str(j.get("workplaceType") or "")
        )
        dept = str(j.get("department") or "").strip()
        team = str(j.get("team") or "").strip()
        area = dept or team or "General"
        emp_type = j.get("employmentType") or "FullTime"

        etiquetas = [modalidad, empresa_nombre, "Ashby"]
        if sueldo_n > 0:
            etiquetas.append("USD")
        if dept:
            etiquetas.append(dept)
        if team and team != dept:
            etiquetas.append(team)

        resultados.append(
            construir_vacante_estandar(
                id_oferta=generar_id_estable(f"ash_{slug_id}", url_of, j.get("id")),
                puesto=titulo,
                empresa=empresa_nombre,
                ubicacion=ubic_et,
                provincia=prov,
                ciudad=ciudad,
                pais=pais,
                modalidad=modalidad,
                horario=normalizar_horario_estandar(emp_type),
                salario_mostrado=sal_m,
                sueldo=sueldo_n,
                descripcion=desc,
                fecha_publicacion=fecha_pub,
                url_oferta=url_of,
                url_postular=(j.get("applyUrl") or url_of).strip(),
                portal=f"Ashby ({empresa_nombre})",
                industria=team or "Tecnología / SaaS",
                area=area,
                contrato=normalizar_horario_estandar(emp_type),
                etiquetas=etiquetas,
            )
        )
    return resultados


def _intercalar_por_empresa(lotes: List[List[Dict[str, Any]]], limite: int) -> List[Dict[str, Any]]:
    """Intercala resultados entre empresas cuando existe `-l/--limite` para preservar diversidad."""
    salida: List[Dict[str, Any]] = []
    if limite <= 0:
        for lote in lotes:
            salida.extend(lote)
        return salida

    idx = 0
    while len(salida) < limite:
        progreso = False
        for lote in lotes:
            if idx < len(lote):
                salida.append(lote[idx])
                progreso = True
                if len(salida) >= limite:
                    break
        if not progreso:
            break
        idx += 1
    return salida


def ejecutar_scraping_ashby(
    dias_max: int = 30,
    max_paginas: int = 0,
    limite: int = 0,
    provincia_filtro: Optional[str] = None,
    usar_ai: bool = False,
    empresas_extra: Optional[Sequence[str]] = None,
    workers: int = 8,
) -> List[Dict[str, Any]]:
    """
    Consulta de forma concurrente los tableros públicos de AshbyHQ en `ASHBY_BOARDS`
    (más slugs adicionales vía `--empresas`), filtrando vacantes remotas elegibles RD.
    """
    objetivos: List[Tuple[str, str]] = [(sl, nom) for sl, nom, _ in ASHBY_BOARDS]
    vistos = {sl.lower() for sl, _ in objetivos}

    if empresas_extra:
        for raw_sl in empresas_extra:
            sl = str(raw_sl or "").strip().strip("/").lower()
            if sl and sl not in vistos:
                vistos.add(sl)
                objetivos.insert(0, (sl, _normalizar_empresa_slug(sl)))

    if max_paginas and max_paginas > 0 and max_paginas < len(objetivos):
        objetivos = objetivos[:max_paginas]

    print(
        f"[AshbyHQ] Consultando {len(objetivos)} tableros públicos vía API "
        f"(días={dias_max or 'sin límite'}, límite={limite or 'sin límite'})..."
    )

    lotes_ordenados: List[List[Dict[str, Any]]] = [[] for _ in objetivos]
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(workers, len(objetivos) or 1))) as pool:
        fut_idx = {
            pool.submit(_consultar_tablero_ashby, slug, nombre, dias_max): i
            for i, (slug, nombre) in enumerate(objetivos)
        }
        for fut in concurrent.futures.as_completed(fut_idx):
            idx = fut_idx[fut]
            slug, nombre = objetivos[idx]
            try:
                lote = fut.result()
                if lote:
                    print(f"  -> {nombre} ({slug}): {len(lote)} elegibles RD")
                lotes_ordenados[idx] = lote
            except Exception as exc:
                print(f"  [!] Error consultando {slug}: {exc}")

    vacantes = _intercalar_por_empresa(lotes_ordenados, limite=0)
    vacantes = [v for v in vacantes if coincide_provincia_filtro(v, provincia_filtro)]
    if limite > 0:
        # Si fue filtrado por provincia, re-aplicar límite tras filtrar
        lotes_filtrados = [
            [v for v in lote if coincide_provincia_filtro(v, provincia_filtro)]
            for lote in lotes_ordenados
        ]
        vacantes = _intercalar_por_empresa(lotes_filtrados, limite=limite)

    return enriquecer_con_ia_si_aplica(vacantes, usar_ai)


def main() -> None:
    parser = crear_parser_scraper(
        descripcion="Scraper API público de empresas en AshbyHQ (RD / LATAM / Américas / Global)",
        output_default=DEFAULT_OUTPUT,
        paginas_default=len(ASHBY_BOARDS),
    )
    parser.add_argument(
        "--empresas",
        nargs="+",
        default=None,
        help="Slugs extra de empresas en Ashby (ej: --empresas supabase hirehangar truelogic)",
    )
    args = parser.parse_args()

    vacantes = ejecutar_scraping_ashby(
        dias_max=args.dias,
        max_paginas=args.paginas,
        limite=args.limite,
        provincia_filtro=args.provincia,
        usar_ai=args.ai,
        empresas_extra=args.empresas,
    )
    guardar_vacantes_atomico(
        args.output,
        vacantes,
        portal_nombre="AshbyHQ (API Pública Multi-Empresa)",
        url_origen="https://api.ashbyhq.com/posting-api/job-board/",
        filtros_extra={
            "dias_max": args.dias,
            "empresas_consultadas": len(ASHBY_BOARDS),
            "provincia": args.provincia,
        },
    )
    print(f"[AshbyHQ] Guardadas {len(vacantes)} vacantes en {args.output}")
    ejecutar_qdrant_si_aplica(args.output, args.qdrant)


if __name__ == "__main__":
    main()
