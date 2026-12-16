"""
Árbol de Palabras Clave para Atributos Operativos y Ubicación de Vacantes
========================================================================
Detecta intenciones y atributos de búsqueda en lenguaje natural (tanto en el buscador
principal `/pruebas_frontend/` como en el Chat IA y `/prueba/`):

1. Rama `automatizables` (`solo_automatizables`):
   Vacantes que admiten postulación automática sin CAPTCHA/anti-bot/muro de pago
   (`es_oferta_automatizable`).
2. Rama `con_mapa` (`solo_con_mapa`):
   Vacantes con coordenadas geográficas reales verificadas (`latitud`/`longitud` no nulas
   y `ubicacion_exacta != False`), equivalentes al indicador 🗺️ de la UI.
3. Rama `ubicacion_metro` (`solo_con_metro` + `estacion_metro` opcional):
   Vacantes ubicadas a <= 800 metros de una estación del Metro de Santo Domingo
   (`ESTACIONES_METRO_RD`), equivalentes al indicador 🚇 de `Calcular_distancia_metro.jsx`.

Mantiene el `texto_residual` limpio para no contaminar el embedding vectorial cuando se
combina con puestos, áreas, ciudades, modalidad o salario, y no interfiere cuando
ninguna rama está presente.
"""

from __future__ import annotations

import math
import os
import re
import sys
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(BASE_DIR, "..", "..", ".."))
for _p in (BASE_DIR, ROOT_DIR):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from postulaciones_db import es_oferta_automatizable, resolver_nombre_portal_vacante

# Mismas 17 estaciones y radio (800 m) que `Calcular_distancia_metro.jsx` en frontend
RADIO_METRO_METROS = 800.0

ESTACIONES_METRO_RD: Tuple[Tuple[str, float, float, Tuple[str, ...]], ...] = (
    ("Mama Tingo", 18.546653693247656, -69.9012406728473, (r"mam[aá]\s+ting[oó]",)),
    ("Juan Pablo Duarte", 18.481672336845858, -69.91465895257345, (r"juan\s+pablo\s+duarte", r"\bduarte\s+con\s+kennedy\b")),
    ("Maria Montez", 18.47887637167451, -69.96830814754759, (r"mar[ií]a\s+m[oó]ntez",)),
    ("Centro de los Heroes", 18.45121384737986, -69.927740447548, (r"centro\s+de\s+los\s+h[eé]roes", r"\bla\s+feria\b")),
    ("Francisco Alberto Camaño", 18.45576084638658, -69.92400614567393, (r"francisco\s+alberto\s+caama[nñ]o", r"alberto\s+cama[nñ]o")),
    ("Amin Abel", 18.4594398190675, -69.91654160519663, (r"am[ií]n\s+abel",)),
    ("Joaquin Balaguer", 18.464716359775906, -69.90995404567386, (r"joaqu[ií]n\s+balaguer",)),
    ("Casandra Damiron", 18.4714276242592, -69.9119764014945, (r"casandra\s+damir[oó]n",)),
    ("Juan Bosch", 18.476943022498716, -69.91386477450956, (r"juan\s+bos(?:ch|h)",)),
    ("Manuel Arturo Peña Batlle", 18.486102533070724, -69.91438798985254, (r"(?:manuel\s+arturo\s+)?pe[nñ]a\s+bat(?:ll|tl)e",)),
    ("Pedro Livio Cedeño", 18.49357962891722, -69.9149108456732, (r"pedro\s+livio(?:\s+cede[nñ]o)?",)),
    ("Los Tainos", 18.49982927109022, -69.9154472186883, (r"los\s+ta[ií]nos",)),
    ("Maximo Gomez", 18.507693387773603, -69.9158964898523, (r"m[aá]ximo\s+g[oó]mez",)),
    ("Hermanas Mirabal", 18.518282229137203, -69.91519512053888, (r"hermanas?\s+mirabal",)),
    ("Jose Francisco Peña Gomez", 18.525652967466876, -69.91640130149337, (r"jos[eé]\s+francisco\s+pe[nñ]a\s+g[oó]mez", r"pe[nñ]a\s+g[oó]mez")),
    ("Gregorio Luperon", 18.530029770972618, -69.90861664567248, (r"gregorio\s+luper[oó]n",)),
    ("Freddy Beras Goico", 18.482820350979388, -69.93089568078703, (r"freddy\s+beras(?:\s+goico)?",)),
)

# ---------------------------------------------------------------------------
# Árbol declarativo de palabras clave (ramas -> subramas -> patrones)
# ---------------------------------------------------------------------------

ARBOL_ATRIBUTOS_BUSQUEDA: Dict[str, Dict[str, Any]] = {
    "automatizables": {
        "etiqueta": "automatizables",
        "negacion": re.compile(
            r"\b(?:no|sin|evita(?:r|ndo)?|exclui(?:r|yendo)?)\s+(?:ser\s+)?(?:automatizables?|autoaplicables?|auto[\s\-]?aplicaci[oó]n|automatizaci[oó]n)\b",
            re.IGNORECASE,
        ),
        "subramas": {
            "adjetivo_directo": (
                r"\b(?:auto[\s\-]?aplicables?|autoaplicables?|automatizables?|auto[\s\-]?postulables?|autopostulables?)\b",
            ),
            "accion_permitida": (
                r"\b(?:se\s+pued(?:a|an|e)\s+(?:automatizar|postular\s+autom[aá]ticamente|aplicar\s+autom[aá]ticamente)|"
                r"que\s+pued(?:a|an)\s+(?:automatizarse|postularse\s+autom[aá]ticamente)|"
                r"permit(?:a|an|e|en)\s+(?:automatizar|la\s+automatizaci[oó]n|postulaci[oó]n\s+autom[aá]tica)|"
                r"disponibles?\s+para\s+(?:automatizar|postulaci[oó]n\s+autom[aá]tica|autoaplicar)|"
                r"apt[ao]s?\s+para\s+automatizar|list[ao]s?\s+para\s+automatizar)\b",
            ),
            "modalidad_ia": (
                r"\b(?:con\s+(?:automatizaci[oó]n|auto[\s\-]?aplicaci[oó]n|postulaci[oó]n\s+autom[aá]tica|aplicaci[oó]n\s+autom[aá]tica|bot|ia)|"
                r"(?:de\s+)?(?:postulaci[oó]n|aplicaci[oó]n)\s+autom[aá]tica|"
                r"aplicar\s+con\s+(?:ia|bot|un\s+clic(?:k)?)|"
                r"postular(?:se)?\s+(?:autom[aá]ticamente|con\s+ia|en\s+un\s+clic(?:k)?)|"
                r"en\s+un\s+(?:solo\s+)?clic(?:k)?)\b",
            ),
        },
    },
    "con_mapa": {
        "etiqueta": "con mapa y coordenadas",
        "negacion": re.compile(
            r"\b(?:sin\s+(?:mapa|coordenadas|ubicaci[oó]n\s+exacta)|no\s+teng(?:a|an)\s+mapa)\b",
            re.IGNORECASE,
        ),
        "subramas": {
            "mapa_explicito": (
                r"\b(?:que\s+(?:teng(?:a|an)|incluy(?:a|an)|muestr(?:e|en)|cuent(?:e|en)\s+con)\s+(?:el\s+|un\s+)?mapa|"
                r"(?:con|en)\s+(?:el\s+|su\s+|un\s+)?mapa(?:\s+(?:disponible|activo|exacto))?|"
                r"ubicaci[oó]n\s+(?:en\s+(?:el\s+)?|de\s+|del\s+)?mapa|"
                r"ver\s+en\s+(?:el\s+)?mapa|mapa\s+disponible|"
                r"geolocalizad[ao]s?|con\s+geolocalizaci[oó]n|mapead[ao]s?)\b",
            ),
            "coordenadas_exactas": (
                r"\b(?:que\s+(?:teng(?:a|an)|incluy(?:a|an)|cuent(?:e|en)\s+con)\s+coordenadas|"
                r"(?:con|de)\s+coordenadas(?:\s+exactas)?|coordenadas\s+(?:exactas|disponibles|reales)|"
                r"(?:con\s+)?ubicaci[oó]n\s+exacta|direcci[oó]n\s+exacta|pin\s+en\s+(?:el\s+)?mapa|"
                r"marcador\s+en\s+(?:el\s+)?mapa|ubicaci[oó]n\s+f[ií]sica\s+exacta)\b",
            ),
            "mapa_suelto": (
                r"\bmapa(?!(?:\s+de\s+(?:procesos?|calor|riesgos?|ruta|estrategi\w*|mental(?:es)?|conceptual(?:es)?|curricular\w*)))\b",
            ),
        },
    },
    "ubicacion_metro": {
        "etiqueta": "cerca del Metro",
        "negacion": re.compile(
            r"\b(?:sin\s+metro|lejos\s+del\s+metro|no\s+(?:cerca|cercan[ao]s?)\s+(?:al|del)\s+metro)\b",
            re.IGNORECASE,
        ),
        "subramas": {
            "ubicacion_cercana_metro": (
                r"\b(?:ubicaci[oó]n\s+(?:de|del|cerca\s+(?:a|de|al|del)|junto\s+al)?\s*(?:estaci[oó]n\s+(?:de|del)\s+)?metro|"
                r"(?:cerca|cercan[ao]s?|pr[oó]xim[ao]s?|junto|al\s+lado|a\s+pasos|accesibles?)\s+(?:a|al|de|del)\s+(?:una?\s+)?(?:estaci[oó]n\s+(?:de|del)\s+|parada\s+(?:de|del)\s+)?metro|"
                r"(?:estaci[oó]n|parada|l[ií]nea(?:\s+[12])?)\s+(?:de|del)\s+metro|"
                r"(?:con|en|por)\s+(?:el\s+|la\s+)?(?:metro(?:\s+cercano)?|estaci[oó]n\s+(?:de|del)\s+metro)|"
                r"acceso\s+(?:al|a)\s+metro|metro\s+cercano|metro\s+cerca|en\s+metro)\b",
            ),
            "metro_singular": (
                r"\bmetro\b(?!\s*(?:cuadrad\w*|lineal\w*|c[uú]bic\w*|politano))",
            ),
        },
    },
}

_CONECTORES_LIMPIEZA = (
    r"\b(?:y|e|o|con|en|de|del|que\s+(?:teng(?:a|an)|cuent(?:e|en)\s+con|est[eé]n?|sean?|aparezcan?|tienen|incluy(?:a|an)))\b"
)


def _norm_txt(texto: Any) -> str:
    s = unicodedata.normalize("NFD", str(texto or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


def _haversine_metros(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def calcular_metro_cercano(
    lat: Any,
    lng: Any,
    umbral_metros: float = RADIO_METRO_METROS,
    estacion_objetivo: Optional[str] = None,
) -> Tuple[Optional[str], Optional[float]]:
    """
    Calcula si `(lat, lng)` cae dentro del radio de 800 m de alguna estación del Metro de Santo Domingo
    (idéntico criterio geográfico que `Calcular_distancia_metro.jsx`).
    Retorna `(nombre_estacion, distancia_metros)` o `(None, None)`.
    """
    if lat is None or lng is None:
        return None, None
    try:
        n_lat = float(lat)
        n_lng = float(lng)
    except (TypeError, ValueError):
        return None, None
    if n_lat == 0 or n_lng == 0 or math.isnan(n_lat) or math.isnan(n_lng):
        return None, None

    objetivo_norm = _norm_txt(estacion_objetivo) if estacion_objetivo else ""
    mejor_estacion: Optional[str] = None
    mejor_dist: Optional[float] = None

    for nombre, mlat, mlng, _ in ESTACIONES_METRO_RD:
        if objetivo_norm and _norm_txt(nombre) != objetivo_norm:
            continue
        dist = _haversine_metros(n_lat, n_lng, mlat, mlng)
        if dist <= umbral_metros and (mejor_dist is None or dist < mejor_dist):
            mejor_dist = dist
            mejor_estacion = nombre

    return mejor_estacion, (round(mejor_dist, 1) if mejor_dist is not None else None)


def _limpiar_conectores_residuales(texto: str) -> str:
    s = re.sub(r"[¿¡?!,;]+", " ", texto or "")
    s = re.sub(r"\s+", " ", s).strip()
    prev = None
    while prev != s:
        prev = s
        s = re.sub(rf"^(?:{_CONECTORES_LIMPIEZA})\s+", "", s, flags=re.IGNORECASE).strip()
        s = re.sub(rf"\s+(?:{_CONECTORES_LIMPIEZA})$", "", s, flags=re.IGNORECASE).strip()
        s = re.sub(rf"^(?:{_CONECTORES_LIMPIEZA})$", "", s, flags=re.IGNORECASE).strip()
    # Limpiar conectores duplicados en medio tras eliminar segmentos (ej. "desarrollador con y en")
    s = re.sub(r"\b(?:y|e|con)\s+(?:y|e|con)\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def extraer_arbol_atributos_busqueda(texto: str) -> Dict[str, Any]:
    """
    Analiza una consulta del buscador o chat recorriendo el árbol de palabras clave
    (`automatizables`, `con_mapa`, `ubicacion_metro`) y limpia las cláusulas detectadas
    para aislar el cargo/área/filtros reales sin interferir con búsquedas ordinarias.
    """
    raw = str(texto or "").strip()
    resultado: Dict[str, Any] = {
        "activos": False,
        "automatizables": False,
        "con_mapa": False,
        "con_metro": False,
        "estacion_metro": None,
        "ramas_activadas": [],
        "keywords_detectadas": [],
        "texto_residual": raw,
    }
    if not raw:
        return resultado

    texto_work = raw

    # 0. Detectar nombre explícito de estación de Metro de Santo Domingo (si se menciona)
    for est_nom, _, _, patrones_est in ESTACIONES_METRO_RD:
        for pat_est in patrones_est:
            # Solo activar estación si viene acompañada de "metro"/"estacion"/"parada" o si coincide explícitamente con estación única
            m_est = re.search(pat_est, texto_work, flags=re.IGNORECASE)
            if m_est:
                ctx_metro = bool(
                    re.search(r"\b(?:metro|estaci[oó]n|parada|l[ií]nea)\b", texto_work, re.IGNORECASE)
                    or est_nom in ("Mama Tingo", "Maria Montez", "Freddy Beras Goico", "Casandra Damiron", "Amin Abel", "Pedro Livio Cedeño", "Los Tainos", "Francisco Alberto Camaño")
                )
                if ctx_metro:
                    resultado["con_metro"] = True
                    resultado["estacion_metro"] = est_nom
                    resultado["keywords_detectadas"].append(m_est.group(0).strip())
                    texto_work = re.sub(pat_est, " ", texto_work, flags=re.IGNORECASE)
                    break
        if resultado["estacion_metro"]:
            break

    # 1. Recorrer cada rama del árbol y sus subramas
    flags_clave = {
        "automatizables": "automatizables",
        "con_mapa": "con_mapa",
        "ubicacion_metro": "con_metro",
    }

    for rama_key, cfg in ARBOL_ATRIBUTOS_BUSQUEDA.items():
        neg_pat = cfg.get("negacion")
        if neg_pat and neg_pat.search(raw):
            continue

        matched_branch = bool(resultado.get(flags_clave[rama_key]))
        for _subrama, patrones in cfg["subramas"].items():
            for pat_str in patrones:
                for m in re.finditer(pat_str, texto_work, flags=re.IGNORECASE):
                    frag = m.group(0).strip()
                    if frag and frag not in resultado["keywords_detectadas"]:
                        resultado["keywords_detectadas"].append(frag)
                    matched_branch = True
                texto_work = re.sub(pat_str, " ", texto_work, flags=re.IGNORECASE)

        if matched_branch:
            resultado[flags_clave[rama_key]] = True
            et = cfg["etiqueta"]
            if et not in resultado["ramas_activadas"]:
                resultado["ramas_activadas"].append(et)

    if resultado["estacion_metro"]:
        et_m = f"cerca del Metro ({resultado['estacion_metro']})"
        if "cerca del Metro" in resultado["ramas_activadas"]:
            resultado["ramas_activadas"] = [
                et_m if x == "cerca del Metro" else x for x in resultado["ramas_activadas"]
            ]
        elif et_m not in resultado["ramas_activadas"]:
            resultado["ramas_activadas"].append(et_m)

    resultado["activos"] = bool(
        resultado["automatizables"] or resultado["con_mapa"] or resultado["con_metro"]
    )
    resultado["texto_residual"] = (
        _limpiar_conectores_residuales(texto_work) if resultado["activos"] else raw
    )
    return resultado


def resolver_coordenadas_payload(payload: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
    """Valida coordenadas geográficas exactas equivalentes a `resolverCoordenadasVacante` en frontend."""
    if not isinstance(payload, dict):
        return None, None
    if payload.get("ubicacion_exacta") is False or payload.get("ubicacion_exacta_encontrada") is False:
        return None, None
    lat = payload.get("latitud") if payload.get("latitud") is not None else payload.get("lat")
    lng = payload.get("longitud")
    if lng is None:
        lng = payload.get("lng") if payload.get("lng") is not None else payload.get("lon")
    if lat is None or lng is None:
        return None, None
    try:
        n_lat = float(lat)
        n_lng = float(lng)
        if n_lat != 0 and n_lng != 0 and not math.isnan(n_lat) and not math.isnan(n_lng):
            return n_lat, n_lng
    except (TypeError, ValueError):
        pass
    return None, None


def evaluar_atributos_vacante(
    payload: Dict[str, Any],
    point_id: Any = None,
    match_json: Optional[Dict[str, Any]] = None,
    estacion_objetivo: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Evalúa en una sola pasada si una vacante de Qdrant cumple:
    - `automatizable`: vía catálogo JSON y `es_oferta_automatizable`
    - `con_mapa`: coordenadas exactas válidas
    - `con_metro`: dentro de <= 800 m de una estación del Metro de Santo Domingo
    """
    pl = payload or {}
    mj = match_json or {}
    url_of = str(pl.get("url_oferta") or pl.get("URL") or mj.get("url_oferta") or "").strip()
    url_post = str(
        pl.get("url_postular")
        or mj.get("url_postular")
        or (mj.get("detalles") or {}).get("url_postular_portal")
        or ""
    ).strip()
    portal_nom = str(pl.get("portal") or mj.get("portal") or resolver_nombre_portal_vacante(url_of, url_post, "")).strip()
    email_val = str(pl.get("email") or pl.get("Email") or mj.get("email") or "").strip()

    if isinstance(pl.get("disponible_automatizacion"), bool) and match_json is None and not url_post:
        es_auto = bool(pl["disponible_automatizacion"])
    else:
        es_auto, _ = es_oferta_automatizable(url_of, url_post, portal_nom, email_val)
        if not es_auto and mj:
            es_auto, _ = es_oferta_automatizable(
                str(mj.get("url_oferta") or url_of),
                str(mj.get("url_postular") or url_post),
                str(mj.get("portal") or portal_nom),
                str(mj.get("email") or email_val),
            )

    c_lat, c_lng = resolver_coordenadas_payload(pl)
    con_mapa = bool(c_lat is not None and c_lng is not None)
    est_metro, dist_metro = (
        calcular_metro_cercano(c_lat, c_lng, estacion_objetivo=estacion_objetivo)
        if con_mapa
        else (None, None)
    )
    est_any, dist_any = (
        (est_metro, dist_metro)
        if estacion_objetivo is None or est_metro is not None
        else calcular_metro_cercano(c_lat, c_lng)
    )

    return {
        "automatizable": bool(es_auto),
        "con_mapa": con_mapa,
        "latitud": c_lat,
        "longitud": c_lng,
        "con_metro": bool(est_metro is not None),
        "estacion_metro": est_any,
        "distancia_metro_m": dist_any,
    }


def cumple_atributos_busqueda(
    eval_vac: Dict[str, Any],
    atributos: Optional[Dict[str, Any]],
) -> bool:
    """Retorna True si la vacante satisface todos los atributos solicitados en la consulta."""
    if not atributos or not atributos.get("activos"):
        return True
    if atributos.get("automatizables") and not eval_vac.get("automatizable"):
        return False
    if atributos.get("con_mapa") and not eval_vac.get("con_mapa"):
        return False
    if atributos.get("con_metro") and not eval_vac.get("con_metro"):
        return False
    return True


def resumir_etiqueta_atributos(atributos: Optional[Dict[str, Any]]) -> str:
    """Devuelve texto legible con las ramas de atributos activadas para respuestas Markdown."""
    if not atributos or not atributos.get("activos"):
        return ""
    ramas = atributos.get("ramas_activadas") or []
    return ", ".join(ramas)
