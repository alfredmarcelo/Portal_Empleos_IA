"""
Verificador en vivo de existencia/vigencia de vacantes en portales externos.

Características clave:
- Detecta ofertas eliminadas (HTTP 404/410), expiradas/caducadas, cerradas o
  inactivas en TrabajosDiarios, Empléate Ya, Aldaba, Chiripas, Computrabajo y Tu Empleo RD.
- Nunca marca falsos positivos ante desafíos anti-bot (Cloudflare/reCAPTCHA), HTTP 403/429
  o timeouts transitorios.
- Mantiene caché en memoria de vacantes activas para evitar repetir peticiones externas y
  respeta límite de frecuencia para Chiripas en verificaciones de lote pasivas.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import time
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import httpx

from postulaciones_db import (
    db_consultar_estado_vacante_usuario,
    db_registrar_vacante_no_existe,
    detectar_plataforma_url,
    extraer_id_numerico_vacante,
    resolver_nombre_portal_vacante,
    resolver_vacante_key,
)

TTL_ACTIVAS_SECONDS = 20 * 60
_CHIRIPAS_COOLDOWN_SECONDS = 2.5
_CACHE_ACTIVAS: Dict[str, float] = {}
_CACHE_ASHBY_BOARDS: Dict[str, Tuple[float, set]] = {}
_CACHE_ASHBY_TTL_SECONDS = 10 * 60
_ULTIMO_CHECK_CHIRIPAS: float = 0.0

_HEADERS_HTTP = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-DO,es;q=0.9,en;q=0.8",
}

_MARCADORES_CHALLENGE = (
    "just a moment",
    "un momento",
    "verify you are human",
    "verifica que eres humano",
    "challenges.cloudflare.com",
    "cf-turnstile",
    "attention required! | cloudflare",
    "checking your browser",
    "tu cuenta esta en pausa",
    "demasiadas paginas en muy poco tiempo",
)

_MARCADORES_INEXISTENTE_POR_PORTAL: Dict[str, Tuple[str, ...]] = {
    "trabajosdiarios": (
        "esta oferta ya no esta disponible",
        "la oferta ha expirado",
        "oferta cerrada",
        "vacante cerrada",
        "ya expiro",
        "ha finalizado el plazo",
        "oferta no encontrada",
        "oferta eliminada",
        "pagina no encontrada",
        "aviso finalizado",
        "ya no acepta aplicaciones",
    ),
    "aldaba": (
        "aldaba - error",
        "oferta caducada",
        "oferta expirada",
        "ha finalizado",
        "ya no esta disponible",
        "no se encontro la oferta",
        "oferta eliminada",
        "oferta cerrada",
        "vacante cerrada",
        "proceso cerrado",
        "plazo cerrado",
        "solicitudes cerradas",
        "se encuentra cerrada",
    ),
    "chiripas": (
        "esta oferta ha expirado",
        "oferta expirada",
        "empleo no encontrado",
        "pagina no encontrada",
        "oferta eliminada",
        "vacante cerrada",
        "esta vacante ha sido cerrada",
        "esta vacante ya cerro",
    ),
    "computrabajo": (
        "404 pagina no encontrada",
        "esta oferta ha expirado",
        "oferta expirada",
        "oferta finalizada",
        "la oferta ya no esta disponible",
        "aviso finalizado",
        "oferta no encontrada",
        "esta oferta ya no esta disponible",
    ),
    "tuempleord": (
        "esta oferta de empleo ha caducado",
        "este empleo ha caducado",
        "oferta ha expirado",
        "vacante ha expirado",
        "la oferta ya no esta disponible",
        "ya no acepta aplicaciones",
        "ya no acepta solicitudes",
        "pagina no encontrada",
        "no se encontro nada",
        "nothing found",
        "this job listing has expired",
    ),
    "buscojobs": (
        "esta oferta ya no esta activa",
        "la oferta ha caducado",
        "oferta no encontrada",
        "pagina no encontrada",
    ),
    "vacantesrd": (
        "vacante no encontrada",
        "oferta no encontrada",
        "pagina no encontrada",
        "esta vacante ha expirado",
    ),
    "corotos": (
        "este anuncio ya no esta disponible",
        "anuncio no encontrado",
        "pagina no encontrada",
    ),
    "remotejobslat": (
        "esta oferta ha expirado",
        "job offer not found",
        "this offer is no longer available",
        "pagina no encontrada",
    ),
    "weremoto": (
        "page not found",
        "job not found",
        "position filled",
        "no longer accepting applications",
    ),
    "remotojob": (
        "oferta no encontrada",
        "pagina no encontrada",
        "esta oferta ha caducado",
        "no longer accepting applications",
    ),
    "dailyremote": (
        "job expired",
        "position has been filled",
        "no longer available",
        "page not found",
    ),
    "remotejobify": (
        "this job has expired",
        "job not found",
        "no longer accepting applications",
        "position has been filled",
        "page not found",
    ),
    "empleosnet": (
        "oferta no encontrada",
        "ya no esta disponible",
        "puesto cerrado",
        "ha expirado",
    ),
    "enlacelaboral": (
        "vacante no encontrada",
        "oferta cerrada",
        "ya no esta disponible",
        "pagina no encontrada",
    ),
    "toptrabajos": (
        "esta oferta ya no esta disponible",
        "oferta expirada",
        "pagina no encontrada",
    ),
    "curriculumdo": (
        "oferta expirada",
        "oferta no encontrada",
        "pagina no encontrada",
        "ya no esta disponible",
    ),
    "breezy": (
        "position is no longer open",
        "no longer accepting applications",
        "job not found",
        "page not found",
    ),
    "teamtailor": (
        "this job is no longer available",
        "no longer accepting applications",
        "page not found",
    ),
    "ashby": (
        "job not found",
        "this job posting is no longer available",
        "no longer accepting applications",
        "page not found",
    ),
}


def _norm(texto: Any) -> str:
    s = unicodedata.normalize("NFD", str(texto or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


def _limpiar_html_a_texto(raw_html: str, plat: str = "") -> Tuple[str, str]:
    """Devuelve `(titulo_norm, body_norm)` sin scripts, estilos ni modales de reporte."""
    if not raw_html:
        return "", ""
    m_title = re.search(r"<title[^>]*>([\s\S]*?)</title>", raw_html, flags=re.IGNORECASE)
    title_norm = _norm(html.unescape(m_title.group(1))) if m_title else ""
    limpio = re.sub(
        r"<(script|style|noscript)[^>]*>[\s\S]*?</\1>",
        " ",
        raw_html,
        flags=re.IGNORECASE,
    )
    if plat == "chiripas":
        # El modal "Reportar vacante" (cp-er) está en todas las ofertas activas y contiene frases falsas como "La vacante ya no está disponible"
        limpio = re.sub(
            r"<div[^>]*class=\"[^\"]*cp-er[^\"]*\"[\s\S]*?</form>\s*</div>",
            " ",
            limpio,
            flags=re.IGNORECASE,
        )
    elif plat == "remotejobify":
        # El bloque "Report a mistake" (data-report) está en todas las ofertas activas y contiene "Closed, or the link is broken"
        limpio = re.sub(
            r"<details[^>]*data-report=[\s\S]*?</details>",
            " ",
            limpio,
            flags=re.IGNORECASE,
        )
    sin_tags = re.sub(r"<[^>]+>", " ", limpio)
    body_norm = _norm(html.unescape(sin_tags))
    return title_norm, body_norm


def _normalizar_url_objetivo(url_oferta: str = "", url_postular: str = "") -> str:
    cand = str(url_oferta or url_postular or "").strip()
    if cand.startswith("http://tuempleord.do"):
        cand = "https://" + cand[len("http://"):]
    return cand


def _parsear_fecha_iso_naive(valor: Any) -> Optional[datetime]:
    s = str(valor or "").strip()
    if not s:
        return None
    s = s.rstrip("Z")
    if "+" in s:
        s = s.split("+", 1)[0]
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


def _es_challenge_o_rate_limit(status_code: int, body_norm: str) -> bool:
    if status_code in (401, 403, 429, 500, 502, 503, 504):
        return True
    return any(m in body_norm for m in _MARCADORES_CHALLENGE)


async def _verificar_empleateya(
    client: httpx.AsyncClient,
    id_oferta: Any,
    url_oferta: str,
) -> Dict[str, Any]:
    ey_id = extraer_id_numerico_vacante(id_oferta=id_oferta, url_oferta=url_oferta)
    if not ey_id or not ey_id.isdigit():
        return {"determinado": False, "existe": True, "codigo_http": None, "motivo": ""}

    api_url = f"https://empleateya.mt.gob.do/api/puestos/{ey_id}"
    try:
        resp = await client.get(api_url)
    except Exception:
        return {"determinado": False, "existe": True, "codigo_http": None, "motivo": ""}

    status = resp.status_code
    if status in (404, 410):
        return {
            "determinado": True,
            "existe": False,
            "codigo_http": status,
            "motivo": f"Esta vacante ya no existe en Empléate Ya (HTTP {status}).",
        }
    if status != 200:
        return {"determinado": False, "existe": True, "codigo_http": status, "motivo": ""}

    try:
        data = resp.json()
    except Exception:
        return {"determinado": False, "existe": True, "codigo_http": status, "motivo": ""}

    if not isinstance(data, dict) or not data.get("id"):
        return {
            "determinado": True,
            "existe": False,
            "codigo_http": status,
            "motivo": "Esta vacante ya no existe en Empléate Ya.",
        }

    estado = data.get("estado")
    if estado is not None:
        try:
            if int(estado) != 341:
                mapa_estados = {345: "inactiva", 342: "suspendida", 296: "cerrada"}
                et = mapa_estados.get(int(estado), f"estado {estado}")
                return {
                    "determinado": True,
                    "existe": False,
                    "codigo_http": status,
                    "motivo": f"La vacante se encuentra {et} en Empléate Ya y ya no acepta postulaciones.",
                }
        except (ValueError, TypeError):
            pass

    cantidad = data.get("cantidad")
    try:
        if cantidad is not None and int(cantidad) <= 0:
            return {
                "determinado": True,
                "existe": False,
                "codigo_http": status,
                "motivo": "La vacante ya cubrió todas sus plazas disponibles en Empléate Ya.",
            }
    except (ValueError, TypeError):
        pass

    vence_dt = _parsear_fecha_iso_naive(data.get("fechaVencimiento"))
    if vence_dt is not None and vence_dt < datetime.now():
        try:
            filtro_q = quote(json.dumps({"id": int(ey_id)}))
            r_list = await client.get(
                f"https://empleateya.mt.gob.do/api/puestos/?pageIndex=0&pageSize=1&filters={filtro_q}"
            )
            if r_list.status_code == 200:
                rows_list = (r_list.json() or {}).get("data") or []
                if len(rows_list) > 0:
                    return {"determinado": True, "existe": True, "codigo_http": status, "motivo": ""}
                return {
                    "determinado": True,
                    "existe": False,
                    "codigo_http": status,
                    "motivo": f"La fecha límite de esta vacante venció en Empléate Ya ({vence_dt.strftime('%d/%m/%Y')}).",
                }
        except Exception:
            pass
        return {"determinado": False, "existe": True, "codigo_http": status, "motivo": ""}

    return {"determinado": True, "existe": True, "codigo_http": status, "motivo": ""}


async def _verificar_ashby(
    client: httpx.AsyncClient,
    url_oferta: str,
) -> Dict[str, Any]:
    """Verifica vigencia en la API pública de Ashby (`jobs.ashbyhq.com/{board}/{job_id}`)."""
    m = re.search(r"ashbyhq\.com/([^/]+)/([0-9a-f-]{8,}|[^/?#]+)", url_oferta or "", re.IGNORECASE)
    if not m:
        return {"determinado": False, "existe": True, "codigo_http": None, "motivo": ""}
    board, job_id = m.group(1), m.group(2).lower()
    if job_id == "application":
        return {"determinado": False, "existe": True, "codigo_http": None, "motivo": ""}

    ahora = time.monotonic()
    cached = _CACHE_ASHBY_BOARDS.get(board)
    ids_activos: Optional[set] = None
    if cached and (ahora - cached[0]) < _CACHE_ASHBY_TTL_SECONDS:
        ids_activos = cached[1]
    else:
        api_url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
        try:
            resp = await client.get(api_url)
        except Exception:
            return {"determinado": False, "existe": True, "codigo_http": None, "motivo": ""}
        if resp.status_code in (404, 410):
            return {
                "determinado": True,
                "existe": False,
                "codigo_http": resp.status_code,
                "motivo": f"Esta vacante ya no existe en Ashby (HTTP {resp.status_code}).",
            }
        if resp.status_code != 200:
            return {"determinado": False, "existe": True, "codigo_http": resp.status_code, "motivo": ""}
        try:
            data = resp.json()
            ids_activos = {
                str(j.get("id") or "").lower()
                for j in (data.get("jobs") or [])
                if isinstance(j, dict) and j.get("isListed") is not False and j.get("id")
            }
            _CACHE_ASHBY_BOARDS[board] = (ahora, ids_activos)
        except Exception:
            return {"determinado": False, "existe": True, "codigo_http": resp.status_code, "motivo": ""}

    if job_id in ids_activos:
        return {"determinado": True, "existe": True, "codigo_http": 200, "motivo": ""}
    return {
        "determinado": True,
        "existe": False,
        "codigo_http": 404,
        "motivo": "Esta vacante fue cerrada o retirada del tablero público de Ashby.",
    }


async def _verificar_portal_html(
    client: httpx.AsyncClient,
    plat: str,
    nombre_portal: str,
    url_objetivo: str,
    respect_cooldown: bool = True,
) -> Dict[str, Any]:
    global _ULTIMO_CHECK_CHIRIPAS

    if not url_objetivo or not url_objetivo.startswith(("http://", "https://")):
        return {"determinado": False, "existe": True, "codigo_http": None, "motivo": ""}

    if plat == "chiripas" and respect_cooldown:
        ahora = time.monotonic()
        if ahora - _ULTIMO_CHECK_CHIRIPAS < _CHIRIPAS_COOLDOWN_SECONDS:
            return {"determinado": False, "existe": True, "codigo_http": None, "motivo": ""}
        _ULTIMO_CHECK_CHIRIPAS = ahora

    try:
        resp = await client.get(url_objetivo, follow_redirects=True)
    except Exception:
        return {"determinado": False, "existe": True, "codigo_http": None, "motivo": ""}

    status = resp.status_code
    final_url = str(resp.url or url_objetivo)
    title_norm, body_norm = _limpiar_html_a_texto(resp.text[:160000] if resp.text else "", plat=plat)

    if _es_challenge_o_rate_limit(status, body_norm):
        return {
            "determinado": False,
            "existe": True,
            "codigo_http": status,
            "motivo": "",
            "rate_limited": status == 429 or "tu cuenta esta en pausa" in body_norm,
        }

    if status in (404, 410):
        return {
            "determinado": True,
            "existe": False,
            "codigo_http": status,
            "motivo": f"Esta vacante ya no existe en {nombre_portal} (HTTP {status}).",
        }

    orig_path = (urlparse(url_objetivo).path or "").lower()
    final_path = (urlparse(final_url).path or "").lower()

    if plat == "trabajosdiarios":
        if (
            "/trabajo/" in orig_path
            and "/trabajo/" not in final_path
            and "/postular" not in final_path
            and "/candidatos/" not in final_path
        ) or ("/ofertas-trabajo" in final_path and "/ofertas-trabajo" not in orig_path):
            return {
                "determinado": True,
                "existe": False,
                "codigo_http": status,
                "motivo": "La vacante ya cerró o fue eliminada en TrabajosDiarios.",
            }

    if plat == "chiripas":
        if "/empleo/" in orig_path and "/empleo/" not in final_path and "/empleos" in final_path:
            return {
                "determinado": True,
                "existe": False,
                "codigo_http": status,
                "motivo": "La vacante ya expiró o fue eliminada en Chiripas.",
            }

    if plat == "aldaba" and "aldaba - error" in title_norm:
        return {
            "determinado": True,
            "existe": False,
            "codigo_http": status,
            "motivo": "La oferta caducó o ya no existe en Aldaba.",
        }

    marcadores = _MARCADORES_INEXISTENTE_POR_PORTAL.get(plat, ())
    blob_check = f"{title_norm} {body_norm[:8000]}"
    for marcador in marcadores:
        if marcador in blob_check:
            return {
                "determinado": True,
                "existe": False,
                "codigo_http": status,
                "motivo": f"La oferta cerró, expiró o ya no está disponible en {nombre_portal}.",
            }

    return {"determinado": True, "existe": True, "codigo_http": status, "motivo": ""}


async def verificar_existencia_vacante_en_portal(
    id_oferta: Any = None,
    url_oferta: str = "",
    url_postular: str = "",
    puesto: str = "",
    empresa: str = "",
    nombre_portal: str = "",
    usuario_id: str = "default_user",
    forzar: bool = False,
    en_lote_pasivo: bool = False,
    purgar_inmediato: bool = True,
    client: Optional[httpx.AsyncClient] = None,
) -> Dict[str, Any]:
    """
    Verifica si una vacante continúa vigente en su portal origen.
    Si confirma que expiró/cerró/404/410, la bloquea globalmente en `Postulaciones_App.Vacantes_Inexistentes`.
    """
    url_obj = _normalizar_url_objetivo(url_oferta, url_postular)
    portal_nom = resolver_nombre_portal_vacante(url_obj, url_postular, nombre_portal)
    plat = detectar_plataforma_url(url_obj, url_postular, portal_nom)
    vac_key = resolver_vacante_key(
        id_oferta=id_oferta,
        url_oferta=url_obj,
        url_postular=url_postular,
        puesto=puesto,
        empresa=empresa,
        nombre_portal=portal_nom,
    )

    if not forzar:
        est_bd = db_consultar_estado_vacante_usuario(
            usuario_id=usuario_id or "default_user",
            id_oferta=id_oferta,
            url_oferta=url_obj,
            url_postular=url_postular,
            puesto=puesto,
            empresa=empresa,
            nombre_portal=portal_nom,
        )
        if est_bd.get("no_existe"):
            return {
                "ok": True,
                "existe": False,
                "no_existe": True,
                "bloqueada": True,
                "vacante_key": est_bd.get("vacante_key") or vac_key,
                "motivo": est_bd.get("mensaje") or "Esta vacante ya no existe en el portal.",
                "desde_cache_bd": True,
                "estado_vacante": est_bd,
            }
        ts_cache = _CACHE_ACTIVAS.get(vac_key)
        if ts_cache and (time.monotonic() - ts_cache) < TTL_ACTIVAS_SECONDS:
            return {
                "ok": True,
                "existe": True,
                "no_existe": False,
                "bloqueada": bool(est_bd.get("bloqueada")),
                "vacante_key": vac_key,
                "motivo": est_bd.get("mensaje") or "",
                "desde_cache_memoria": True,
                "estado_vacante": est_bd,
            }

    # En lotes pasivos de UI, evitar ráfagas hacia Chiripas para prevenir pausas de rate-limit
    if en_lote_pasivo and plat == "chiripas":
        return {
            "ok": True,
            "existe": True,
            "no_existe": False,
            "bloqueada": False,
            "vacante_key": vac_key,
            "omitida_por_rate_limit": True,
        }

    # Si no hay ID de Empléate Ya ni URL externa válida, no hacer check externo
    if plat != "empleateya" and not url_obj.startswith(("http://", "https://")):
        return {
            "ok": True,
            "existe": True,
            "no_existe": False,
            "bloqueada": False,
            "vacante_key": vac_key,
        }

    propio_client = client is None
    cli = client or httpx.AsyncClient(headers=_HEADERS_HTTP, timeout=7.5, follow_redirects=True)
    try:
        if plat == "empleateya":
            res = await _verificar_empleateya(cli, id_oferta=id_oferta, url_oferta=url_obj)
        elif plat == "ashby":
            res = await _verificar_ashby(cli, url_oferta=url_obj)
        else:
            res = await _verificar_portal_html(
                cli,
                plat=plat,
                nombre_portal=portal_nom,
                url_objetivo=url_obj,
                respect_cooldown=not forzar,
            )
    finally:
        if propio_client:
            await cli.aclose()

    if res.get("determinado") and not res.get("existe"):
        _CACHE_ACTIVAS.pop(vac_key, None)
        est_inex = db_registrar_vacante_no_existe(
            id_oferta=id_oferta,
            url_oferta=url_obj,
            url_postular=url_postular,
            puesto=puesto,
            empresa=empresa,
            nombre_portal=portal_nom,
            motivo=res.get("motivo") or f"La vacante ya no existe en {portal_nom}.",
            codigo_http=res.get("codigo_http"),
            origen="verificador_en_vivo",
        )
        purga_info = None
        if purgar_inmediato:
            try:
                from limpiar_vacantes_cerradas import purgar_vacante_de_qdrant_y_json

                purga_info = await asyncio.to_thread(
                    purgar_vacante_de_qdrant_y_json,
                    id_oferta=id_oferta,
                    url_oferta=url_obj,
                    url_postular=url_postular,
                    puesto=puesto,
                    empresa=empresa,
                    nombre_portal=portal_nom,
                )
            except Exception:
                purga_info = None
        return {
            "ok": True,
            "existe": False,
            "no_existe": True,
            "bloqueada": True,
            "eliminada": bool(purgar_inmediato),
            "purga": purga_info,
            "vacante_key": est_inex.get("vacante_key") or vac_key,
            "codigo_http": res.get("codigo_http"),
            "motivo": est_inex.get("mensaje"),
            "estado_vacante": est_inex,
        }

    if res.get("determinado") and res.get("existe"):
        _CACHE_ACTIVAS[vac_key] = time.monotonic()

    return {
        "ok": True,
        "existe": True,
        "no_existe": False,
        "bloqueada": False,
        "vacante_key": vac_key,
        "codigo_http": res.get("codigo_http"),
        "rate_limited": bool(res.get("rate_limited")),
        "motivo": "",
    }


async def verificar_lote_existencia_vacantes(
    vacantes: List[Dict[str, Any]],
    usuario_id: str = "default_user",
    solo_pasivos: bool = True,
    max_items: int = 20,
    concurrencia: int = 5,
) -> Dict[str, Any]:
    """Verifica en paralelo limitado un lote de vacantes visibles y devuelve las no existentes."""
    recortadas = list(vacantes or [])[: max(1, min(int(max_items or 20), 40))]
    if not recortadas:
        return {"ok": True, "verificadas": 0, "no_existentes": []}

    sem = asyncio.Semaphore(max(1, min(int(concurrencia or 5), 8)))
    no_existentes: List[Dict[str, Any]] = []

    async with httpx.AsyncClient(headers=_HEADERS_HTTP, timeout=7.5, follow_redirects=True) as client:
        async def _check_one(item: Dict[str, Any]) -> None:
            p = item.get("payload") if isinstance(item.get("payload"), dict) else item
            async with sem:
                res = await verificar_existencia_vacante_en_portal(
                    id_oferta=p.get("id_oferta_portal") or p.get("id_oferta") or item.get("id"),
                    url_oferta=p.get("url_oferta") or p.get("URL") or p.get("url") or item.get("url_oferta") or "",
                    url_postular=p.get("url_postular") or item.get("url_postular") or "",
                    puesto=p.get("Puesto") or p.get("puesto") or item.get("puesto") or "",
                    empresa=p.get("Nombre_Empresa") or p.get("empresa") or item.get("empresa") or "",
                    nombre_portal=p.get("portal") or item.get("portal") or "",
                    usuario_id=usuario_id,
                    forzar=False,
                    en_lote_pasivo=solo_pasivos,
                    purgar_inmediato=False,
                    client=client,
                )
            if res.get("no_existe"):
                no_existentes.append(res.get("estado_vacante") or {
                    "vacante_key": res.get("vacante_key"),
                    "bloqueada": True,
                    "no_existe": True,
                    "motivo_codigo": "no_existe",
                    "mensaje": res.get("motivo") or "Esta vacante ya no existe en el portal.",
                })

        await asyncio.gather(*(_check_one(v) for v in recortadas))

    if no_existentes:
        try:
            from limpiar_vacantes_cerradas import (
                _extraer_claves_descriptor,
                eliminar_vacantes_de_catalogos_json,
                eliminar_vacantes_de_qdrant,
            )

            claves_lote = set()
            for est in no_existentes:
                reg = est.get("registro") or {}
                claves_lote.update(
                    _extraer_claves_descriptor(
                        id_oferta=est.get("id_oferta"),
                        url_oferta=reg.get("url_oferta") or "",
                        url_postular=reg.get("url_postular") or "",
                        puesto=reg.get("puesto") or "",
                        empresa=reg.get("empresa") or "",
                        nombre_portal=est.get("nombre_portal") or "",
                    )
                )
                if est.get("vacante_key"):
                    claves_lote.add(est["vacante_key"])
            if claves_lote:
                await asyncio.to_thread(eliminar_vacantes_de_qdrant, claves_lote)
                await asyncio.to_thread(eliminar_vacantes_de_catalogos_json, claves_lote)
        except Exception:
            pass

    return {
        "ok": True,
        "verificadas": len(recortadas),
        "eliminadas": len(no_existentes),
        "no_existentes": no_existentes,
    }
