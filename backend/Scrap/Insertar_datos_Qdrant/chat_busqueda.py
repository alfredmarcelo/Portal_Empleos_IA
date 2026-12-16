"""
Búsqueda conversacional de vacantes desde el Chat IA.

Responsabilidades:
- Compartir la búsqueda y enriquecimiento de Qdrant (`buscar_vacantes_catalogo`) con `/pruebas_frontend/`
  excluyendo vacantes cerradas/inexistentes y añadiendo coordenadas/enlaces de portal.
- Detectar preguntas o solicitudes de búsqueda de vacantes dirigidas al chat IA sin interferir con:
  1) Automatización en lote (`chat_automatizacion.py`), ni
  2) Consultas web/Google o preguntas puntuales sobre la vacante ya seleccionada.
- Ejecutar búsquedas por tema, filtros naturales (salario, modalidad, ubicación) o afinidad con los CVs
  del usuario, devolviendo texto Markdown claro y datos listos para cargar en la UI.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import Pruebas_aplicar_vacantes as pav
from Qdrant_search import buscar as buscar_qdrant
from busqueda_semantica_ia import (
    QDRANT_COLLECTION,
    clasificar_intencion_busqueda,
    construir_resumen_markdown_ampliado,
    ejecutar_busqueda_semantica_inteligente,
    qdrant_cliente,
)
from chat_automatizacion import (
    _construir_query_cv,
    _norm as _norm_txt,
    buscar_qdrant_para_cv,
    detectar_intencion_automatizacion_chat,
    evaluar_afinidad_cv_vacante,
)
from curriculums_db import db_get_curriculum, db_list_curriculums
from postulaciones_db import (
    _normalizar_url,
    PORTALES_CON_PREFIJO_ID,
    db_consultar_estado_vacante_usuario,
    db_listar_mapa_vacantes_inexistentes,
    detectar_plataforma_url,
    es_oferta_automatizable,
    extraer_id_numerico_vacante,
    resolver_nombre_portal_vacante,
    resolver_vacante_key,
)

MAX_VACANTES_PANEL_CHAT = 30
MAX_VACANTES_TARJETA_CHAT = 5

_PATRON_WEB_EXTERNA = re.compile(
    r"(?:https?://\S+|\b(?:en\s+google|google|instagram|facebook|linkedin|tiktok|youtube|"
    r"redes?\s+social(?:es)?|sitio\s+web|p[aá]gina\s+web|rese[nñ]as?|reputaci[oó]n|"
    r"investiga(?:me)?\s+(?:sobre\s+|a\s+)?(?:la\s+|esta\s+)?empresa)\b)",
    re.IGNORECASE,
)

_PATRON_PREGUNTA_VACANTE_ACTUAL = re.compile(
    r"\b(?:esta\s+(?:vacante|oferta|empresa|posici[oó]n)|este\s+(?:empleo|puesto|trabajo)|"
    r"esa\s+(?:vacante|oferta|empresa)|ese\s+(?:empleo|puesto|trabajo)|"
    r"vacante\s+seleccionada|puesto\s+actual|oferta\s+actual)\b",
    re.IGNORECASE,
)

_PATRON_DETALLE_PUNTUAL = re.compile(
    r"\b(?:tel[eé]fono|whatsapp|correo|email|direcci[oó]n|ubicaci[oó]n|mapa|c[oó]mo\s+(?:llego|llegar|aplicar|postular)|"
    r"horario|requisitos|beneficios|funciones|descripci[oó]n|entrevista|consejos?\s+para|carta\s+de\s+presentaci[oó]n)\b",
    re.IGNORECASE,
)

_PATRON_SUSTANTIVO_EMPLEO = re.compile(
    r"\b(?:vacantes?|empleos?|trabajos?|ofertas?(?:\s+(?:laboral(?:es)?|de\s+empleo))?|puestos?|"
    r"oportunidad(?:es)?(?:\s+laboral(?:es)?)?|posici[oó]n(?:es)?)\b",
    re.IGNORECASE,
)

_PATRON_DISPARADOR_BUSQUEDA = re.compile(
    r"\b(?:b[uú]sc(?:a|ame|ar|ando)?|encu[eé]ntra(?:me)?|encontrar|cons[ií]gue(?:me)?|conseguir|"
    r"mu[eé]stra(?:me)?|mostrar|ens[eé][nñ]a(?:me)?|l[ií]sta(?:me)?|sugi[eé]re(?:me)?|recomi[eé]nda(?:me)?|"
    r"quiero\s+(?:ver|encontrar|buscar)|necesito(?:\s+(?:ver|encontrar|buscar))?|"
    r"dame|hay|tienes?|tienen|existen?|aparecen?|salen|"
    r"qu[eé]\s+(?:vacantes?|empleos?|trabajos?|ofertas?|puestos?|oportunidad(?:es)?)|"
    r"cu[aá]l(?:es)?\s+(?:vacantes?|empleos?|trabajos?|ofertas?|puestos?|oportunidad(?:es)?)|"
    r"algun[ao]s?\s+(?:vacantes?|empleos?|trabajos?|ofertas?|puestos?))\b",
    re.IGNORECASE,
)

_PATRON_SOLO_MI_PERFIL = re.compile(
    r"\b(?:mi\s+(?:cv|curr[ií]culum|perfil)|mis\s+(?:cv|cvs|curr[ií]culums?|perfiles)|"
    r"para\s+m[ií]|seg[uú]n\s+(?:mi|mis)|acorde\s+a\s+(?:mi|mis)|encaj[ae]\w*\s+(?:con\s+)?(?:mi|mis)|"
    r"se\s+adapt[ae]\w*\s+a\s+(?:mi|mis))\b",
    re.IGNORECASE,
)

_PREFIJOS_CONVERSACIONALES = [
    r"^(?:hola|buenas(?:\s+(?:tardes|noches|dias))?|hey|oye|por\s+favor|disculpa|asistente)\b[\s,!.:;-]*",
    r"^(?:me\s+(?:puedes|podr[ií]as|ayudas\s+a)|puedes|podr[ií]as|quiero\s+que|necesito\s+que|ser[ií]a\s+posible\s+que)\s+",
    r"^(?:por\s+favor\s+)?(?:b[uú]scame|buscarme|busca|buscar|encu[eé]ntrame|encontrarme|encontrar|cons[ií]gueme|conseguir|mu[eé]strame|mostrar|ens[eé][nñ]ame|dame|sug[ií][eé]reme|recomi[eé]ndame)\s+",
    r"^(?:qu[eé]|cu[aá]l(?:es)?)\s+(?:son\s+las\s+|son\s+los\s+)?",
    r"^(?:hay|tienes|tienen|existen|quiero\s+ver|necesito\s+ver|estoy\s+buscando)\s+",
    r"^(?:disponibles?\s+|publicad[ao]s?\s+|actuales?\s+)+",
    r"^(?:algun[ao]s?|un[ao]s?|unos|unas|las|los|el|la)?\s*(?:vacantes?|empleos?|trabajos?|ofertas?(?:\s+(?:laboral(?:es)?|de\s+empleo))?|puestos?|oportunidad(?:es)?(?:\s+laboral(?:es)?)?)\s*",
    r"^(?:disponibles?\s+|publicad[ao]s?\s+|actuales?\s+)+",
    r"^(?:de|del|sobre|como|en\s+el\s+[aá]rea\s+de|[aá]rea\s+de|relacionad[ao]s?\s+(?:a|con)|sobre\s+el\s+puesto\s+de)\s+",
]


def _construir_item_catalogo(
    raw_payload: Dict[str, Any],
    point_id: Any,
    mapa_inexistentes: Dict[str, Any],
    score: Optional[float] = None,
    incluir_meta: bool = True,
) -> Optional[Dict[str, Any]]:
    """Normaliza coordenadas, portal/automatización y excluye vacantes marcadas como inexistentes."""
    from arbol_atributos_busqueda import calcular_metro_cercano

    payload = dict(raw_payload or {})
    c_lat, c_lng = resolver_coordenadas(payload)
    payload["latitud"] = c_lat
    payload["longitud"] = c_lng
    payload["ubicacion_exacta"] = bool(c_lat is not None and c_lng is not None)
    if c_lat is None or c_lng is None:
        payload["info_ubicacion"] = "No se encontraron coordenadas del sitio"
    elif not payload.get("estacion_metro_cercana"):
        est_m, dist_m = calcular_metro_cercano(c_lat, c_lng)
        if est_m is not None:
            payload["estacion_metro_cercana"] = est_m
            payload["distancia_metro_m"] = dist_m

    match_json = pav.resolver_vacante_desde_json(
        id_oferta=payload.get("id_oferta") or point_id,
        url_vacante=payload.get("URL") or payload.get("url_oferta"),
        puesto=payload.get("Puesto"),
        empresa=payload.get("Nombre_Empresa"),
        plataforma=payload.get("portal"),
    )
    url_eval = payload.get("url_oferta") or payload.get("URL") or payload.get("url_postular") or ""
    url_post_eval = payload.get("url_postular") or (match_json or {}).get("url_postular") or ""
    portal_eval = payload.get("portal") or (match_json or {}).get("portal") or ""
    email_eval = str(payload.get("email") or payload.get("Email") or (match_json or {}).get("email") or "").strip()
    es_auto, _ = es_oferta_automatizable(url_eval, url_post_eval, portal_eval, email_eval)
    payload["disponible_automatizacion"] = bool(es_auto and (match_json or es_auto))

    if match_json:
        if not payload.get("id_oferta") and match_json.get("id_oferta"):
            payload["id_oferta"] = str(match_json["id_oferta"])
        if not payload.get("URL"):
            payload["URL"] = match_json.get("url_oferta") or ""
        if not payload.get("url_oferta"):
            payload["url_oferta"] = match_json.get("url_oferta") or ""
        if not payload.get("url_postular"):
            payload["url_postular"] = match_json.get("url_postular") or ""
        if not payload.get("portal") and match_json.get("portal"):
            payload["portal"] = match_json.get("portal") or ""

    url_eval = payload.get("url_oferta") or payload.get("URL") or payload.get("url_postular") or ""
    portal_eval = payload.get("portal") or (match_json or {}).get("portal") or ""
    plat_payload = pav.detectar_plataforma_vacante(
        url_vacante=url_eval,
        plataforma=portal_eval,
    )
    payload["requiere_cedula"] = bool(plat_payload in ("empleateya", "empleosnet"))

    id_norm_p = extraer_id_numerico_vacante(
        id_oferta=payload.get("id_oferta") or point_id,
        url_oferta=url_eval,
        url_postular=payload.get("url_postular") or "",
    )
    url_norm_p = _normalizar_url(url_eval).lower()
    vkey_p = resolver_vacante_key(
        id_oferta=id_norm_p or payload.get("id_oferta") or point_id,
        url_oferta=url_eval,
        url_postular=payload.get("url_postular") or "",
        puesto=payload.get("Puesto") or "",
        empresa=payload.get("Nombre_Empresa") or "",
        nombre_portal=portal_eval,
    )
    plat_slug_p = detectar_plataforma_url(url_eval, payload.get("url_postular") or "", portal_eval)
    clave_id_p = (
        f"{plat_slug_p}:id:{id_norm_p}"
        if plat_slug_p in PORTALES_CON_PREFIJO_ID and id_norm_p
        else (f"id:{id_norm_p}" if id_norm_p else "")
    )
    info_inex = (
        mapa_inexistentes.get(vkey_p)
        or (mapa_inexistentes.get(clave_id_p) if clave_id_p else None)
        or (mapa_inexistentes.get(f"url:{url_norm_p}") if url_norm_p else None)
    )
    if info_inex:
        return None

    payload.pop("no_existe", None)
    payload.pop("bloqueada", None)
    payload.pop("motivo_no_existe", None)

    item: Dict[str, Any] = {
        "id": point_id,
        "payload": payload,
    }
    if incluir_meta:
        item["_vacante_key"] = vkey_p
        if score is not None:
            item["_score"] = float(score)
    return item


def resolver_coordenadas(payload: dict) -> tuple:
    """
    Retorna `(latitud, longitud)` solo si existen coordenadas numéricas exactas no nulas.
    """
    lat = payload.get("latitud")
    lng = payload.get("longitud")
    if lat is not None and lng is not None:
        try:
            n_lat = float(lat)
            n_lng = float(lng)
            if n_lat != 0 and n_lng != 0:
                return n_lat, n_lng
        except (ValueError, TypeError):
            pass
    return None, None


    if isinstance(item, dict) and item.get("_cv_nombre"):
        item["cv_nombre"] = item["_cv_nombre"]
    if isinstance(item, dict) and item.get("_afinidad_pct") is not None:
        item["afinidad_pct"] = item["_afinidad_pct"]
    return item


def buscar_vacantes_catalogo(
    texto_consulta: str,
    incluir_meta: bool = True,
    usuario_id: str = "",
    cv_id: Optional[str] = "automatico",
    retornar_detalle_ia: bool = False,
) -> Any:
    """
    Ejecuta búsqueda semántica en Qdrant (con ampliación IA en árbol para consultas exploratorias/"Sorpréndeme"
    y sin interferencia en consultas específicas), excluye inexistentes y enriquece cada resultado.
    """
    res_ia = ejecutar_busqueda_semantica_inteligente(
        texto_consulta,
        usuario_id=usuario_id,
        cv_id=cv_id,
        fallback_especifica_fn=lambda q: list(getattr(buscar_qdrant({"payloads": {}, "texto": q}), "points", []) or []),
    )
    entradas = res_ia.get("puntos_anotados") or []

    try:
        _, mapa_inexistentes = db_listar_mapa_vacantes_inexistentes()
    except Exception:
        mapa_inexistentes = {}

    vacantes_list: List[Dict[str, Any]] = []
    for ent in entradas:
        p = ent.get("point") if isinstance(ent, dict) else ent
        if p is None:
            continue
        item = _construir_item_catalogo(
            getattr(p, "payload", {}) or {},
            point_id=getattr(p, "id", None),
            mapa_inexistentes=mapa_inexistentes,
            score=getattr(p, "score", 0.0) or 0.0,
            incluir_meta=incluir_meta,
        )
        if item is None:
            continue
        if isinstance(ent, dict):
            if ent.get("cv_nombre"):
                item["cv_nombre"] = ent["cv_nombre"]
                item["payload"]["cv_nombre"] = ent["cv_nombre"]
                if incluir_meta:
                    item["_cv_nombre"] = ent["cv_nombre"]
            if ent.get("afinidad_pct") is not None:
                item["afinidad_pct"] = ent["afinidad_pct"]
                item["payload"]["afinidad_pct"] = ent["afinidad_pct"]
                if incluir_meta:
                    item["_afinidad_pct"] = ent["afinidad_pct"]
            if ent.get("motivo_ia"):
                item["payload"]["motivo_ia"] = ent["motivo_ia"]
        vacantes_list.append(item)

    if retornar_detalle_ia:
        return vacantes_list, res_ia
    return vacantes_list


_PATRON_TODAS_VACANTES = re.compile(
    r"^(?:(?:ver|explorar|mostrar|listar|buscar)\s+)?todas(?:\s+las)?\s+(?:vacantes|ofertas|oportunidades)$|"
    r"^(?:(?:ver|explorar|mostrar|listar|buscar)\s+)?todos\s+los\s+(?:empleos|puestos|trabajos)$",
    re.IGNORECASE,
)

_PATRON_MEJORES_PAGADAS = re.compile(
    r"^(?:(?:ver|explorar|mostrar|listar|buscar)\s+)?(?:las?\s+)?(?:vacantes\s+|empleos\s+|ofertas\s+|puestos\s+)?"
    r"(?:mejor(?:es)?\s+pagad[ao]s?|mejor(?:es)?\s+sueldos?|mejor(?:es)?\s+salarios?|mejor(?:es)?\s+compensaciones?|mayor\s+sueldo|mayor\s+salario)$",
    re.IGNORECASE,
)

_CATALOGO_SNAPSHOT_CACHE: Dict[str, Dict[str, Any]] = {}
_CATALOGO_CACHE_TTL_SEG = 60.0


def detectar_modo_busqueda_rapida(texto: str) -> Optional[str]:
    """Detecta las consultas de Búsqueda Rápida ('Todas las vacantes' y 'Mejores pagadas')."""
    txt = _norm_txt(texto)
    if not txt:
        return None
    if _PATRON_TODAS_VACANTES.match(txt):
        return "todas"
    if _PATRON_MEJORES_PAGADAS.match(txt):
        return "mejores_pagadas"
    return None


def calcular_equivalente_salario_dop(payload: Dict[str, Any]) -> float:
    """
    Estima la compensación mensual equivalente en RD$ (DOP) a partir de `Sueldo` y `Sueldo_Texto`
    para ordenar correctamente vacantes locales (RD$) y remotas (US$/USD/EUR, mensuales o anuales).
    Devuelve 0.0 si no hay monto numérico explícito (p. ej. 'A convenir').
    """
    if not isinstance(payload, dict):
        return 0.0

    sueldo_txt = str(payload.get("Sueldo_Texto") or payload.get("salario_mostrado") or "").strip()
    sueldo_txt_low = sueldo_txt.lower()
    raw_num = payload.get("Sueldo") if payload.get("Sueldo") is not None else payload.get("sueldo")

    val_num = 0.0
    if isinstance(raw_num, (int, float)):
        val_num = float(raw_num)
    elif isinstance(raw_num, str):
        digits = re.findall(r"\d[\d.,]*", raw_num)
        if digits:
            try:
                val_num = float(digits[-1].replace(",", ""))
            except ValueError:
                val_num = 0.0

    if val_num <= 0 and sueldo_txt:
        if any(k in sueldo_txt_low for k in ("convenir", "negociable", "no especificad", "competitivo")):
            return 0.0
        nums_txt: List[float] = []
        for raw_m in re.findall(r"\d[\d.,]*", sueldo_txt):
            limpio = raw_m.replace(",", "")
            if limpio.count(".") > 1:
                limpio = limpio.replace(".", "")
            elif "." in limpio and len(limpio.split(".")[-1]) == 3:
                limpio = limpio.replace(".", "")
            try:
                f_val = float(limpio)
                if f_val > 0:
                    nums_txt.append(f_val)
            except ValueError:
                pass
        if nums_txt:
            val_num = sum(nums_txt) / len(nums_txt) if len(nums_txt) >= 2 else nums_txt[0]

    if val_num <= 0:
        return 0.0

    es_usd = bool(
        re.search(r"\b(?:usd|d[oó]lares?|dollars?)\b|us\$|\$(?!\s*rd)", sueldo_txt_low)
        and "rd$" not in sueldo_txt_low
        and "dop" not in sueldo_txt_low
    )
    es_eur = bool(re.search(r"\b(?:eur|euros?)\b|€", sueldo_txt_low))
    por_hora = bool(re.search(r"(?:/\s*h(?:r|ora)?\b|\bpor\s+hora\b|\bper\s+hour\b|\bhourly\b)", sueldo_txt_low))
    es_anual = bool(re.search(r"(?:\banual(?:es)?\b|/\s*(?:yr|year|a[nñ]o)\b|\bannual\b|\byearly\b)", sueldo_txt_low))
    es_quincenal = bool(re.search(r"\bquincenal(?:es)?\b", sueldo_txt_low))
    es_semanal = bool(re.search(r"\bsemanal(?:es)?\b", sueldo_txt_low))

    mensual = val_num
    if por_hora:
        mensual = val_num * 160.0
    elif es_anual or (es_usd and val_num >= 20000.0):
        mensual = val_num / 12.0
    elif es_quincenal:
        mensual = val_num * 2.0
    elif es_semanal:
        mensual = val_num * 4.33

    if es_usd:
        return round(mensual * 60.0, 2)
    if es_eur:
        return round(mensual * 65.0, 2)
    return round(mensual, 2)


def _es_inexistente_rapido(
    payload: Dict[str, Any],
    point_id: Any,
    mapa_inexistentes: Dict[str, Any],
) -> bool:
    if not mapa_inexistentes:
        return False
    url_of = str(payload.get("url_oferta") or payload.get("URL") or "").strip()
    url_post = str(payload.get("url_postular") or "").strip()
    portal_nom = str(payload.get("portal") or "").strip()
    id_of = extraer_id_numerico_vacante(
        id_oferta=payload.get("id_oferta") or point_id,
        url_oferta=url_of,
        url_postular=url_post,
    )
    plat_slug = detectar_plataforma_url(url_of, url_post, portal_nom)
    clave_id = (
        f"{plat_slug}:id:{id_of}"
        if plat_slug in PORTALES_CON_PREFIJO_ID and id_of
        else (f"id:{id_of}" if id_of else "")
    )
    if clave_id and clave_id in mapa_inexistentes:
        return True
    url_norm = _normalizar_url(url_of).lower()
    if url_norm and f"url:{url_norm}" in mapa_inexistentes:
        return True
    vkey = resolver_vacante_key(
        id_oferta=id_of or payload.get("id_oferta") or point_id,
        url_oferta=url_of,
        url_postular=url_post,
        puesto=payload.get("Puesto") or "",
        empresa=payload.get("Nombre_Empresa") or "",
        nombre_portal=portal_nom,
    )
    return bool(vkey and vkey in mapa_inexistentes)


def _fecha_orden_vacante(payload: Dict[str, Any]) -> str:
    raw = str(payload.get("Fecha_Publicacion") or payload.get("fecha_publicacion") or payload.get("Fecha") or "").strip()
    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if m_iso:
        return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
    m_lat = re.search(r"(\d{2})/(\d{2})/(\d{4})", raw)
    if m_lat:
        return f"{m_lat.group(3)}-{m_lat.group(2)}-{m_lat.group(1)}"
    return ""


def _obtener_catalogo_ordenado(
    modo_catalogo: str,
    mapa_inexistentes: Dict[str, Any],
    forzar_refresco: bool = False,
) -> List[Tuple[Any, Dict[str, Any]]]:
    ahora = time.time()
    inex_len = len(mapa_inexistentes)
    cached = _CATALOGO_SNAPSHOT_CACHE.get(modo_catalogo)
    if (
        not forzar_refresco
        and cached
        and cached.get("inex_len") == inex_len
        and (ahora - float(cached.get("ts") or 0.0)) < _CATALOGO_CACHE_TTL_SEG
    ):
        return cached["entries"]

    entries: List[Tuple[float, str, str, Any, Dict[str, Any]]] = []
    next_offset = None
    while True:
        lote, next_offset = qdrant_cliente.scroll(
            collection_name=QDRANT_COLLECTION,
            with_payload=True,
            with_vectors=False,
            limit=1000,
            offset=next_offset,
        )
        if not lote:
            break
        for pt in lote:
            pl = dict(getattr(pt, "payload", {}) or {})
            if _es_inexistente_rapido(pl, pt.id, mapa_inexistentes):
                continue
            sal_dop = calcular_equivalente_salario_dop(pl)
            if modo_catalogo == "mejores_pagadas" and sal_dop <= 0.0:
                continue
            entries.append((
                sal_dop,
                _fecha_orden_vacante(pl),
                str(pt.id),
                pt.id,
                pl,
            ))
        if not next_offset:
            break

    if modo_catalogo == "mejores_pagadas":
        entries.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    else:
        entries.sort(key=lambda x: (x[1], x[2]), reverse=True)

    ordered = [(pt_id, pl) for _, _, _, pt_id, pl in entries]
    _CATALOGO_SNAPSHOT_CACHE[modo_catalogo] = {
        "ts": ahora,
        "inex_len": inex_len,
        "entries": ordered,
    }
    return ordered


def buscar_catalogo_paginado(
    modo_catalogo: str,
    *,
    offset: int = 0,
    limit: int = 30,
) -> Dict[str, Any]:
    """
    Devuelve una página del catálogo Qdrant (`todas` con lazy load o `mejores_pagadas`
    ordenadas de mayor a menor sueldo equivalente en DOP), enriquecida solo para la página pedida.
    """
    modo = "mejores_pagadas" if modo_catalogo == "mejores_pagadas" else "todas"
    off = max(0, int(offset or 0))
    lim = max(1, min(60, int(limit or 30)))

    try:
        _, mapa_inexistentes = db_listar_mapa_vacantes_inexistentes()
    except Exception:
        mapa_inexistentes = {}

    ordenados = _obtener_catalogo_ordenado(
        modo,
        mapa_inexistentes,
        forzar_refresco=(off == 0),
    )
    total = len(ordenados)
    items: List[Dict[str, Any]] = []
    cursor = off

    while cursor < total and len(items) < lim:
        pt_id, pl = ordenados[cursor]
        cursor += 1
        item = _construir_item_catalogo(
            pl,
            point_id=pt_id,
            mapa_inexistentes=mapa_inexistentes,
            score=1.0,
            incluir_meta=False,
        )
        if item is not None:
            items.append(item)

    has_more = cursor < total
    return {
        "vacantes": items,
        "total": total,
        "offset": off,
        "limit": lim,
        "next_offset": cursor if has_more else None,
        "has_more": has_more,
        "modo_rapido": modo,
    }


def detectar_intencion_busqueda_vacantes_chat(
    texto_usuario: str,
    accion_chat: Optional[str] = None,
    messages: Optional[List[Dict[str, Any]]] = None,
) -> bool:
    """
    Determina si el usuario pide al chat IA buscar/mostrar vacantes disponibles en el portal.
    Nunca intercepta consultas de automatización ni preguntas puntuales sobre la vacante abierta o web.
    """
    if accion_chat == "buscar_vacantes":
        return True

    txt = (texto_usuario or "").strip()
    if not txt:
        return False

    txt_norm = _norm_txt(txt)

    # Si es comando de automatización o respuesta de alcance multi-CV, ceder al planificador de automatización
    if detectar_intencion_automatizacion_chat(txt, messages=messages, accion_chat=accion_chat):
        return False

    from arbol_atributos_busqueda import extraer_arbol_atributos_busqueda
    atributos_busq = extraer_arbol_atributos_busqueda(txt)

    # No interceptar búsquedas web explícitas ni enlaces externos
    if "http://" in txt_norm or "https://" in txt_norm or _PATRON_WEB_EXTERNA.search(txt_norm):
        return False

    # Si pregunta explícitamente sobre la vacante/empresa actualmente seleccionada
    if _PATRON_PREGUNTA_VACANTE_ACTUAL.search(txt_norm):
        return False

    # Preguntas de orientación general ("¿Cómo conseguir empleo?", "consejos de entrevista")
    if re.match(r"^(?:como|por\s+que)\b", txt_norm) and "vacante" not in txt_norm:
        return False

    tiene_sustantivo_empleo = bool(_PATRON_SUSTANTIVO_EMPLEO.search(txt_norm))
    es_pregunta_puntual_sobre_puesto = bool(
        re.search(
            r"\b(?:c[oó]mo\s+(?:llego|llegar|aplicar|postular)|(?:de|en)\s+est[ae]\s+(?:vacante|empleo|oferta|puesto)|cual\s+es\s+(?:el|la)\s+(?:ubicaci[oó]n|mapa|direcci[oó]n))\b",
            txt_norm,
        )
    )
    if not tiene_sustantivo_empleo:
        # Búsquedas directas por atributos del árbol ("automatizables", "con mapa", "ubicacion de metro", "cerca del metro")
        if (
            atributos_busq.get("activos")
            and not es_pregunta_puntual_sobre_puesto
            and not re.match(r"^(?:como|por\s+que|que\s+(?:es|son|significa))\b", txt_norm)
        ):
            return True
        # Detectar frases abiertas/sorpresa/recomendación personal también dentro del Chat IA
        decision_ia = clasificar_intencion_busqueda(txt, permitir_llm_ambiguo=False)
        if decision_ia.get("modo") in ("ampliada_cv", "mixta_tema_cv") and not _PATRON_DETALLE_PUNTUAL.search(txt_norm):
            return True
        # Seguimiento corto directo tras una búsqueda previa en el chat ("¿Y en Santiago?", "¿Y de contabilidad?")
        if messages and re.match(r"^[¿\s]*y\s+(?:de|en)\s+[a-z0-9\s]{3,35}[?\s]*$", txt_norm):
            ult_asist = next((str(m.get("content") or "") for m in reversed(messages) if m.get("role") == "assistant"), "")
            if "vacante" in ult_asist.lower() and not _PATRON_DETALLE_PUNTUAL.search(txt_norm):
                return True
        return False

    # Si solo pregunta por detalles puntuales sin verbo de búsqueda ("¿Cuál es el sueldo o requisitos?")
    if (
        _PATRON_DETALLE_PUNTUAL.search(txt_norm)
        and not atributos_busq.get("activos")
        and not re.search(
            r"\b(?:busca(?:me|r)?|encuentra(?:me)?|muestra(?:me)?|ensena(?:me)?|hay|tienes?|tienen|dame|recomienda(?:me)?)\b",
            txt_norm,
            re.IGNORECASE,
        )
    ):
        return False

    if atributos_busq.get("activos"):
        return True

    if _PATRON_DISPARADOR_BUSQUEDA.search(txt_norm):
        return True

    # Frases directas tipo "Vacantes de contabilidad", "Empleos remotos en Santiago"
    if re.match(
        r"^(?:vacantes?|empleos?|trabajos?|ofertas?|puestos?|oportunidades?)\s+(?:de|en|para|con|remotos?|presenciales?|hibrid[ao]s?|mejor)\b",
        txt_norm,
    ):
        return True

    return False


def extraer_consulta_busqueda_chat(texto_usuario: str) -> Tuple[str, bool]:
    """
    Limpia envoltorios conversacionales conservando puesto, área, ciudad, modalidad y sueldo.
    Retorna `(query_limpia, pide_por_perfil_cv)`.
    """
    raw = (texto_usuario or "").strip()
    pide_cv = bool(_PATRON_SOLO_MI_PERFIL.search(raw))

    s = re.sub(r"[¿¡?!]+", " ", raw)
    s = re.sub(r"^(?:y|ahora|mejor)\s+(?=(?:de|en)\s+)", "", s.strip(), flags=re.IGNORECASE)
    s = re.sub(
        r"\b(?:seg[uú]n|acorde\s+a|adaptad[ao]s?\s+a|que\s+(?:se\s+)?adapt[ae]\w*\s+a|que\s+encaj\w*\s+(?:con|en)|para)\s+"
        r"(?:m[ií]|mis|este|ese|nuestro)?\s*(?:perfil(?:es)?|curr[ií]culums?|cvs?|hoja\s+de\s+vida)\b",
        " ",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r"\b(?:por\s+favor|para\s+m[ií])\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(?:tengas?|haya|hay|existen?|disponibles?|publicad[ao]s?|en\s+(?:la\s+)?plataforma|aqu[ií]|en\s+el\s+portal)\b", " ", s, flags=re.IGNORECASE)

    prev = None
    while prev != s:
        prev = s
        s = s.strip(" ,.;:-")
        for pat in _PREFIJOS_CONVERSACIONALES:
            s = re.sub(pat, "", s, flags=re.IGNORECASE).strip()

    s = re.sub(r"\s+(?:de|en|para|con|y)$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip(" ,.;:-")
    # Descartar restos mínimos sin significado real
    if _norm_txt(s) in ("", "aqui", "ahora", "hoy", "ya", "mi", "mis", "perfil", "mi perfil", "mi cv", "cv", "curriculum"):
        s = ""

    return s, pide_cv


def _limpiar_item_para_respuesta(item: Dict[str, Any], usuario_id: str = "") -> Dict[str, Any]:
    """Prepara una copia limpia del resultado `{id, payload}` y consulta si ya fue postulada."""
    pl = dict(item.get("payload") or {})
    url_of = pl.get("url_oferta") or pl.get("URL") or ""
    url_post = pl.get("url_postular") or ""
    portal_nom = pl.get("portal") or resolver_nombre_portal_vacante(url_of, url_post, "")
    pl["portal"] = portal_nom

    postulada = False
    bloqueada = False
    if usuario_id and usuario_id != "default_user":
        try:
            est = db_consultar_estado_vacante_usuario(
                usuario_id=usuario_id,
                id_oferta=pl.get("id_oferta") or item.get("id"),
                url_oferta=url_of,
                url_postular=url_post,
                puesto=pl.get("Puesto") or "",
                empresa=pl.get("Nombre_Empresa") or "",
                nombre_portal=portal_nom,
            )
            if est:
                postulada = bool(est.get("postulada"))
                bloqueada = bool(est.get("bloqueada"))
        except Exception:
            pass

    if postulada:
        pl["postulada"] = True
    if bloqueada:
        pl["bloqueada"] = True

    res_obj: Dict[str, Any] = {
        "id": item.get("id"),
        "payload": pl,
    }
    if item.get("_cv_nombre"):
        res_obj["cv_nombre"] = item["_cv_nombre"]
    if item.get("_afinidad_pct") is not None:
        res_obj["afinidad_pct"] = item["_afinidad_pct"]
    return res_obj


def _construir_resumen_tarjeta(item: Dict[str, Any]) -> Dict[str, Any]:
    """Extrae metadatos compactos para renderizar la tarjeta interactiva dentro del chat."""
    pl = item.get("payload") or {}
    return {
        "id": item.get("id"),
        "id_oferta": str(pl.get("id_oferta") or item.get("id") or ""),
        "puesto": pl.get("Puesto") or "Puesto disponible",
        "empresa": pl.get("Nombre_Empresa") or "Confidencial",
        "modalidad": pl.get("Modalidad") or "Presencial",
        "ubicacion": pl.get("Ubicacion") or "República Dominicana",
        "sueldo": pl.get("Sueldo_Texto") or pl.get("Sueldo") or "A convenir",
        "portal": pl.get("portal") or "",
        "url_oferta": pl.get("url_oferta") or pl.get("URL") or "",
        "disponible_automatizacion": bool(pl.get("disponible_automatizacion")),
        "postulada": bool(pl.get("postulada")),
        "cv_nombre": item.get("cv_nombre") or "",
        "afinidad_pct": item.get("afinidad_pct"),
        "vacante_obj": {"id": item.get("id"), "payload": pl},
    }


def _buscar_por_curriculums(
    usuario_id: str,
    cv_id: Optional[str],
    tema_extra: str = "",
) -> Tuple[List[Dict[str, Any]], str, str]:
    """
    Busca y ordena vacantes según el currículum seleccionado o todos los CVs en modo automático.
    Retorna `(resultados, etiqueta_query, cv_usado_texto)`.
    """
    cvs = db_list_curriculums(usuario_id) or [] if (usuario_id and usuario_id != "default_user") else []
    if not cvs:
        return [], tema_extra, ""

    cv_id_str = str(cv_id or "").strip()
    target_cvs = cvs
    if cv_id_str and cv_id_str.lower() not in ("automatico", "auto"):
        cv_sel = db_get_curriculum(cv_id_str, usuario_id)
        if cv_sel:
            target_cvs = [cv_sel]

    acumulados: Dict[str, Dict[str, Any]] = {}
    nombres_cv: List[str] = []
    try:
        _, mapa_inexistentes = db_listar_mapa_vacantes_inexistentes()
    except Exception:
        mapa_inexistentes = {}

    for cv in target_cvs[:4]:
        cv_nom = str(cv.get("nombre") or cv.get("profesion") or "Tu CV")
        nombres_cv.append(cv_nom)
        puntos_cv = buscar_qdrant_para_cv(cv, tema_extra=tema_extra, limite=80)
        for pt in puntos_cv:
            it = _construir_item_catalogo(
                getattr(pt, "payload", {}) or {},
                point_id=getattr(pt, "id", None),
                mapa_inexistentes=mapa_inexistentes,
                score=getattr(pt, "score", 0.0) or 0.0,
                incluir_meta=True,
            )
            if not it:
                continue
            pl = it["payload"]
            ev = evaluar_afinidad_cv_vacante(
                it.get("_score", 0.0),
                cv,
                pl,
                tema_extra=tema_extra,
            )
            if not ev["compatible"]:
                continue
            afinidad = ev["score"]
            vk = it.get("_vacante_key") or str(it.get("id") or id(it))
            if vk not in acumulados or afinidad > acumulados[vk].get("_score", 0.0):
                copia = dict(it)
                copia["_score"] = afinidad
                copia["_cv_nombre"] = cv_nom
                copia["_afinidad_pct"] = ev["afinidad_pct"]
                acumulados[vk] = copia

    ordenados = sorted(acumulados.values(), key=lambda x: x.get("_score", 0.0), reverse=True)
    etiqueta_cv = nombres_cv[0] if len(nombres_cv) == 1 else f"{len(nombres_cv)} CVs"
    etiqueta_q = tema_extra or f"Perfil ({etiqueta_cv})"
    return ordenados, etiqueta_q, etiqueta_cv


def _ejecutar_busqueda_sync(
    texto_usuario: str,
    usuario_id: str = "",
    cv_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Ejecuta la lógica síncrona de búsqueda en Qdrant y construcción del payload de chat."""
    from arbol_atributos_busqueda import (
        evaluar_atributos_vacante,
        cumple_atributos_busqueda,
        resumir_etiqueta_atributos,
    )

    decision_chat = clasificar_intencion_busqueda(texto_usuario, permitir_llm_ambiguo=True)
    atributos_chat = decision_chat.get("atributos") or {}

    if decision_chat.get("modo") in ("ampliada_cv", "mixta_tema_cv"):
        resultados_ia, res_meta_ia = buscar_vacantes_catalogo(
            texto_usuario,
            incluir_meta=True,
            usuario_id=usuario_id,
            cv_id=cv_id,
            retornar_detalle_ia=True,
        )
        if resultados_ia or atributos_chat.get("activos"):
            limpias_ia = [_limpiar_item_para_respuesta(it, usuario_id=usuario_id) for it in resultados_ia[:MAX_VACANTES_PANEL_CHAT]]
            destacadas_ia = [_construir_resumen_tarjeta(it) for it in limpias_ia[:MAX_VACANTES_TARJETA_CHAT]]
            cvs_usados_ia = res_meta_ia.get("cvs_usados") or []
            cv_et_ia = (
                cvs_usados_ia[0]
                if len(cvs_usados_ia) == 1
                else (f"{len(cvs_usados_ia)} CVs" if cvs_usados_ia else "")
            )
            msg_ia_ok = construir_resumen_markdown_ampliado(
                res_meta_ia.get("decision") or decision_chat,
                resultados_ia,
                cvs_usados_ia,
                sin_cv=bool(res_meta_ia.get("sin_cv")),
            )
            return {
                "tipo": "resultados_busqueda",
                "mensaje": msg_ia_ok,
                "query": decision_chat.get("tema_especifico") or texto_usuario,
                "total": len(resultados_ia),
                "cv_usado": cv_et_ia,
                "vacantes_panel": [{"id": x["id"], "payload": x["payload"]} for x in limpias_ia],
                "vacantes_destacadas": destacadas_ia,
            }

    query_limpia, pide_cv = extraer_consulta_busqueda_chat(texto_usuario)

    # Si solo escribió atributos del árbol (ej. "con ubicacion de metro") asegurar query no vacía
    if not query_limpia and atributos_chat.get("activos"):
        query_limpia = " ".join(atributos_chat.get("keywords_detectadas") or []).strip() or texto_usuario

    # Si no especificó un tema concreto y tampoco hay sesión/CV, pedir precisión al usuario
    if not query_limpia and (not usuario_id or usuario_id == "default_user"):
        msg_pedir = (
            "Con gusto busco vacantes para ti. Indícame qué puesto, área, ciudad o rango salarial te interesa "
            "(por ejemplo: *\"Búscame vacantes de soporte técnico en Santo Domingo\"*)."
        )
        return {
            "tipo": "pedir_criterio",
            "mensaje": msg_pedir,
            "query": "",
            "vacantes_panel": [],
            "vacantes_destacadas": [],
        }

    cv_usado = ""
    resultados: List[Dict[str, Any]] = []
    etiqueta_query = query_limpia

    if query_limpia and pide_cv and usuario_id and usuario_id != "default_user":
        tema_cv_busq = str(atributos_chat.get("texto_residual") or query_limpia).strip()
        resultados, etiqueta_query, cv_usado = _buscar_por_curriculums(usuario_id, cv_id, tema_extra=tema_cv_busq)
        if atributos_chat.get("activos") and resultados:
            resultados = [
                it for it in resultados
                if cumple_atributos_busqueda(
                    evaluar_atributos_vacante(
                        it.get("payload") or {},
                        point_id=it.get("id"),
                        estacion_objetivo=atributos_chat.get("estacion_metro"),
                    ),
                    atributos_chat,
                )
            ]
        if not resultados:
            etiqueta_query = query_limpia
            resultados = buscar_vacantes_catalogo(query_limpia)
    elif query_limpia:
        resultados = buscar_vacantes_catalogo(query_limpia)
    else:
        resultados, etiqueta_query, cv_usado = _buscar_por_curriculums(usuario_id, cv_id, tema_extra="")
        if not resultados and usuario_id and usuario_id != "default_user":
            cvs_chk = db_list_curriculums(usuario_id) or []
            if not cvs_chk:
                return {
                    "tipo": "pedir_criterio",
                    "mensaje": (
                        "Aún no tienes un currículum guardado para buscar por perfil. "
                        "Puedes subir o crear uno en la pestaña **Curriculum**, o decirme directamente qué puesto deseas buscar "
                        "(ejemplo: *\"Búscame vacantes de auxiliar contable\"*)."
                    ),
                    "query": "",
                    "vacantes_panel": [],
                    "vacantes_destacadas": [],
                }

    if not resultados:
        criterio_txt = f" para **\"{etiqueta_query}\"**" if etiqueta_query else ""
        msg_vacio = (
            f"No encontré vacantes activas que coincidan{criterio_txt} en este momento. "
            "Puedes intentar con un cargo más amplio, otra ubicación o ajustar el rango salarial."
        )
        return {
            "tipo": "sin_resultados",
            "mensaje": msg_vacio,
            "query": etiqueta_query,
            "cv_usado": cv_usado,
            "vacantes_panel": [],
            "vacantes_destacadas": [],
        }

    limpias = [_limpiar_item_para_respuesta(it, usuario_id=usuario_id) for it in resultados[:MAX_VACANTES_PANEL_CHAT]]
    destacadas = [_construir_resumen_tarjeta(it) for it in limpias[:MAX_VACANTES_TARJETA_CHAT]]

    total = len(resultados)
    mostradas = len(limpias)
    scope_txt = (
        f" según **{cv_usado}**"
        if cv_usado and not query_limpia
        else f" para **\"{etiqueta_query}\"**"
    )
    lineas_top = []
    for i, d in enumerate(destacadas, 1):
        sueldo_info = f" · {d['sueldo']}" if d["sueldo"] and d["sueldo"] != "A convenir" else ""
        portal_info = f" · {d['portal']}" if d["portal"] else ""
        lineas_top.append(
            f"{i}. **{d['puesto']}** — {d['empresa']} ({d['modalidad']}, {d['ubicacion']}{sueldo_info}{portal_info})"
        )

    extra_lista = (
        f"Cargué las **{mostradas}** vacantes encontradas en tu panel y mapa para que puedas revisarlas o postularte."
        if total <= mostradas
        else f"Cargué las **{mostradas}** mejores coincidencias (de {total}) en tu panel y mapa."
    )
    msg_ok = (
        f"Encontré **{total} vacante{'s' if total != 1 else ''}** activa{'s' if total != 1 else ''}{scope_txt}:\n\n"
        + "\n".join(lineas_top)
        + f"\n\n{extra_lista} Haz clic en cualquiera de abajo para ver sus detalles."
    )

    return {
        "tipo": "resultados_busqueda",
        "mensaje": msg_ok,
        "query": etiqueta_query,
        "total": total,
        "cv_usado": cv_usado,
        "vacantes_panel": [{"id": x["id"], "payload": x["payload"]} for x in limpias],
        "vacantes_destacadas": destacadas,
    }


async def ejecutar_busqueda_vacantes_chat(
    texto_usuario: str,
    usuario_id: str = "",
    cv_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Versión asíncrona no bloqueante de la búsqueda de vacantes desde el Chat IA."""
    res = await asyncio.to_thread(
        _ejecutar_busqueda_sync,
        texto_usuario=texto_usuario,
        usuario_id=usuario_id,
        cv_id=cv_id,
    )
    msg = res.get("mensaje") or "No se pudieron consultar vacantes en este momento."
    return {
        "output": msg,
        "response": msg,
        "IA_text": msg,
        "message": {"role": "assistant", "content": msg},
        "search_action": {
            "tipo": res.get("tipo"),
            "query": res.get("query") or "",
            "total": int(res.get("total") or 0),
            "cv_usado": res.get("cv_usado") or "",
            "vacantes_panel": res.get("vacantes_panel") or [],
            "vacantes_destacadas": res.get("vacantes_destacadas") or [],
        },
    }
