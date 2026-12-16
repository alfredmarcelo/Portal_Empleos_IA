"""
Módulo de ampliación semántica inteligente con IA en árbol de contexto (`busqueda_semantica_ia.py`).

Propósito:
- Interpretar consultas exploratorias, abiertas o personalizadas (ej. "Sorpréndeme", "Impresióname",
  "Qué me recomiendas", "Algo para mí", "Sorpréndeme con algo remoto", "Qué opciones encajan con mis CVs")
  para buscar vacantes sorprendentes y altamente compatibles con el CV (o múltiples CVs) del usuario.
- Expandir cada currículum en un árbol semántico de posibilidades (perfil directo, roles adyacentes de
  crecimiento, oportunidades remotas/USD o locales destacadas) y combinar resultados equilibrando todos los CVs.
- NO interferir jamás con búsquedas específicas del usuario (ej. "Busco algo de 50k y que sea sobre desarrollo",
  "Auxiliar contable en Santiago", "Chofer con licencia").
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

import ollama
from qdrant_client.http.models import Filter, ScoredPoint

from Qdrant_search import (
    FieldCondition_Dinamico,
    cliente as qdrant_cliente,
    es_consulta_generica,
    extraer_filtros_desde_texto,
    generar_embedding_consulta,
    limpiar_frase_consulta,
    normalizar_texto,
)
from chat_automatizacion import (
    _HABILIDADES_SUAVES_NOISE,
    _construir_query_cv,
    _inferir_dominios_cv,
    _inferir_dominios_texto,
    _norm,
    _tokens_texto,
    evaluar_afinidad_cv_vacante,
)
from chat_ollama import OLLAMA_HOST, clean_think_tags

OLLAMA_LOCAL_MODEL = os.getenv("OLLAMA_MODEL", "maternion/ling-3.0-tiny:8b")
from curriculums_db import db_get_curriculum, db_list_curriculums
from postulaciones_db import (
    _normalizar_url,
    db_listar_mapa_vacantes_inexistentes,
    extraer_id_numerico_vacante,
    resolver_nombre_portal_vacante,
    resolver_vacante_key,
)

QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "vacantes_prueba")

# ---------------------------------------------------------------------------
# Árbol de detección de intención (patrones declarativos no intrusivos)
# ---------------------------------------------------------------------------

_PATRONES_SORPRESA = (
    r"\bsorpr[eé]nde(?:me|nos)?\b",
    r"\bdame\s+una\s+sorpresa\b",
    r"\bimpresi[oó]n(?:ame|anos)\b",
    r"\bas[oó]mbr(?:ame|anos)\b",
    r"\binsp[ií]r(?:ame|anos)\b",
    r"\b(?:haz|hace)\s+tu\s+magia\b",
    r"\b(?:elige|escoge)\s+(?:t[uú]|por\s+m[ií])\b",
    r"\ba\s+ver\s+qu[eé]\s+(?:tienes|hay|sale|aparece)\b",
    r"\bqu[eé]\s+(?:tienes|hay)\s+(?:de\s+bueno|interesante|nuevo|para\s+hoy|por\s+ah[ií])\b",
    r"\bqu[eé]\s+me\s+ofreces\b",
    r"\b(?:algo|ofertas?|vacantes?|oportunidades?)\s+(?:inesperad[ao]s?|sorprendentes?|genial(?:es)?|incre[ií]bles?|brutal(?:es)?|interesantes?|diferentes?|prometedor(?:a|es)?)\b",
    r"\b(?:mu[eé]strame|ens[eé][nñ]ame|dame|tr[aá]eme)\s+(?:lo\s+mejor(?:\s+que\s+tengas)?|algo\s+(?:bueno|interesante|nuevo|top|genial|para\s+m[ií]))\b",
    r"\bdestacad[ao]s\s+para\s+m[ií]\b",
)

_PATRONES_PERFIL_PERSONAL = (
    r"\b(?:acorde\s+a|seg[uú]n|adaptad[ao]s?\s+a|que\s+(?:se\s+)?adapt[ae]\w*\s+a|que\s+encaj\w*\s+(?:con|en)|ideal(?:es)?\s+para|pensad[ao]s?\s+para|recomendad[ao]s?\s+para)\s+(?:m[ií]|mis|mi\s+(?:perfil|cv|curr[ií]culum|experiencia|carrera|formaci[oó]n|habilidades?)|mis\s+(?:cvs?|curr[ií]culums?|perfiles|habilidades?))\b",
    r"\b(?:para\s+m[ií]|encaj[ae]\w*\s+conmigo|vaya\s+conmigo|va\s+conmigo|me\s+convien\w*|recomi[eé]ndame|sugi[eé]reme|qu[eé]\s+me\s+(?:recomiendas|sugieres|conviene)|d[oó]nde\s+encajo|mis\s+mejores\s+opciones|lo\s+que\s+mejor\s+se\s+adapte)\b",
    r"\b(?:mi\s+(?:cv|curr[ií]culum|perfil)|mis\s+(?:cvs?|curr[ií]culums?|perfiles))\b",
    r"\b(?:seg[uú]n\s+lo\s+que\s+(?:s[eé]|estudi[eé]|domino|manejo)|para\s+lo\s+que\s+s[eé]\s+hacer)\b",
)

_PATRONES_EXPLORACION_ABIERTA = (
    r"^(?:no\s+s[eé]\s+qu[eé]\s+buscar|cualquier\s+(?:cosa|empleo|trabajo|vacante|oferta|[aá]rea)|lo\s+que\s+(?:haya|sea|tengas)|quiero\s+ver\s+(?:opciones|oportunidades)|estoy\s+abiert[oa]\s+a\s+opciones|sin\s+preferencia|explorar(?:\s+vacantes|\s+empleos)?)\b",
    r"^(?:hola|buenas)?\s*(?:necesito|busco|quiero|dame)\s+(?:un|una|unos|unas|ver)?\s*(?:buen[ao]s?\s+)?(?:empleos?|trabajos?|vacantes?|ofertas?|oportunidades?)(?:\s+(?:disponibles?|urgentes?|estables?|hoy|por\s+favor))?$",
    r"^(?:qu[eé]\s+(?:puedo\s+conseguir|empleos?\s+hay|vacantes?\s+hay)|cualquier\s+[aá]rea\s+que\s+me\s+convenga)\b",
)

_PATRONES_ASPIRACIONAL = (
    r"\b(?:algo|oportunidades?|vacantes?|empleos?|trabajos?)\s+(?:que\s+pagu(?:e|en)\s+bien|bien\s+pagad[ao]s?|bien\s+remunerad[ao]s?|con\s+buen\s+sueldo|con\s+mejor\s+sueldo|en\s+d[oó]lares|en\s+usd)\b",
    r"\b(?:quiero\s+(?:crecer|mejorar\s+mi\s+sueldo|ganar\s+m[aá]s)|mejor\s+puesto\s+disponible)\b",
)

_PATRONES_EXPLORACION_SIN_ANCLA = (
    r"\b(?:no\s+s[eé]\s+qu[eé]\s+buscar|estoy\s+abiert[oa]\s+a\s+(?:opciones|lo\s+que\s+sea|cualquier\s+cosa|trabajar)|"
    r"sin\s+preferencia|cualquier\s+(?:cosa|empleo|trabajo|vacante|oferta|[aá]rea)|quiero\s+ver(?:\s+opciones|\s+oportunidades)?|"
    r"lo\s+que\s+(?:haya|sea|tengas?|ofrezcas?|puedas?))\b",
)

_PATRONES_REMOVER_INTENCION = (
    _PATRONES_SORPRESA
    + _PATRONES_PERFIL_PERSONAL
    + _PATRONES_EXPLORACION_SIN_ANCLA
    + (
        r"\b(?:en\s+d[oó]lares|en\s+usd|d[oó]lares|usd|us\$)\b",
        r"\b(?:que\s+pagu(?:e|en)\s+bien|bien\s+pagad[ao]s?|bien\s+remunerad[ao]s?|buen\s+sueldo|mejor\s+sueldo|competitiv[ao]s?|atractiv[ao]s?)\b",
        r"\b(?:lo\s+mejor|interesantes?|sorprendentes?|inesperad[ao]s?|genial(?:es)?|incre[ií]bles?|buen[ao]s?|top|disponibles?|nuev[ao]s?|prometedor(?:a|es)?|opciones|cosas?|oportunidades?)\b",
        r"\b(?:para\s+m[ií]|conmigo|para\s+hoy|hoy|ahora|aqu[ií]|por\s+favor|que\s+tengas?|que\s+haya|que\s+puedas?|tengas?|tienes?|ofreces?|abiert[oa]s?|estoy)\b",
    )
)

_CIUDADES_RD = (
    ("Santo Domingo", r"\b(?:santo\s+domingo(?:\s+(?:este|oeste|norte))?|distrito\s+nacional|sd|dn)\b"),
    ("Santiago", r"\b(?:santiago(?:\s+de\s+los\s+caballeros)?)\b"),
    ("La Altagracia", r"\b(?:punta\s+cana|b[aá]varo|hig[uü]ey|ver[oó]n)\b"),
    ("La Romana", r"\b(?:la\s+romana)\b"),
    ("Puerto Plata", r"\b(?:puerto\s+plata|sos[uú]a|cabarete)\b"),
    ("San Cristóbal", r"\b(?:san\s+crist[oó]bal|haina)\b"),
    ("Monseñor Nouel", r"\b(?:bonao)\b"),
    ("La Vega", r"\b(?:la\s+vega|jarabacoa)\b"),
    ("San Pedro de Macorís", r"\b(?:san\s+pedro(?:\s+de\s+macor[ií]s)?)\b"),
)

# Ramas de expansión semántica acorde al dominio del CV
_ARBOL_EXPANSION_DOMINIO: Dict[str, List[str]] = {
    "software_ti": [
        "software developer engineer full stack backend frontend remote",
        "devops automation qa cybersecurity cloud systems engineer",
        "desarrollador programador sistemas soporte tecnico ti",
    ],
    "hospitalidad_bar_cocina": [
        "bartender mixologo barman servicio alimentos bebidas hotel",
        "hospitalidad restaurante camarero barista jefe de barra",
        "cocteleria sommelier turismo resort eventos gastronomia",
    ],
    "contabilidad_finanzas": [
        "contador auditor analista financiero cuentas pagar cobrar",
        "bookkeeper accounting finance controller remote",
        "impuestos nomina tesoreria facturacion contabilidad",
    ],
    "ventas_comercial": [
        "ejecutivo ventas account executive business development remote",
        "asesor comercial customer success representante atencion cliente",
        "sales closer b2b comercial fidelizacion clientes",
    ],
    "diseno_marketing": [
        "disenador grafico ui ux branding multimedia creativo",
        "digital marketing strategist seo paid media content remote",
        "community manager social media growth marketing",
    ],
    "salud": [
        "medico enfermera farmaceutico clinica hospital salud",
        "especialista salud atencion medica terapeuta laboratorio",
    ],
    "logistica_transporte": [
        "coordinador logistica almacen inventario cadena suministro",
        "supervisor despacho operaciones flota transporte",
    ],
    "educacion": [
        "docente profesor instructor tutor capacitacion academica",
        "coordinador educativo formacion online bilingue",
    ],
    "rrhh_psicologia": [
        "recursos humanos talent acquisition recruiter people operations",
        "psicologo organizacional seleccion personal capacitacion",
    ],
    "construccion_mantenimiento": [
        "ingeniero civil supervisor obra mantenimiento industrial",
        "tecnico electromecanico refrigeracion instalaciones",
    ],
}


def _match_any(patrones: Tuple[str, ...], texto: str) -> bool:
    return any(re.search(p, texto, re.IGNORECASE) for p in patrones)


def _limpiar_residuo_exploratorio(texto: str) -> str:
    """Elimina frases de sorpresa/exploración y conectores para aislar si quedó un tema concreto."""
    s = str(texto or "")
    for pat in _PATRONES_REMOVER_INTENCION:
        s = re.sub(pat, " ", s, flags=re.IGNORECASE)
    s = re.sub(r"[¿¡?!.,;:\"'()\[\]]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = limpiar_frase_consulta(s)
    # Segunda pasada sobre residuos cortos ("lo que", "algo", "con algo", "que")
    prev = None
    while prev != s:
        prev = s
        s = re.sub(
            r"^(?:lo\s+que|con|sobre|acerca\s+de|en|de|para|por|y|o|u|que|sea|haya|tengas?|algo|bueno|mejor|todo)\s+",
            "",
            s,
            flags=re.IGNORECASE,
        ).strip()
        s = re.sub(
            r"\s+(?:con|sobre|en|de|para|por|y|o|u|que|algo|bueno|mejor|mi|mis)$",
            "",
            s,
            flags=re.IGNORECASE,
        ).strip()

    if not s or es_consulta_generica(s):
        return ""
    norm_s = normalizar_texto(s)
    if norm_s in ("mi", "mis", "ti", "su", "yo", "hoy", "ahora", "aqui", "sorpresa", "opciones", "todo"):
        return ""
    return s


def _clasificar_con_ollama_zona_gris(texto_usuario: str) -> Optional[Dict[str, Any]]:
    """
    Usa el LLM local únicamente cuando una consulta conversacional larga resulta ambigua
    (no coincide con una búsqueda directa clara ni con los patrones deterministas).
    """
    prompt_cls = (
        "Clasifica la intención de búsqueda de empleo en JSON estricto.\n"
        f"Consulta del usuario: {json.dumps(texto_usuario, ensure_ascii=False)}\n"
        'Responde SOLO JSON válido: {"modo": "exploratoria_cv" | "especifica", "subrama": "sorpresa" | "perfil_cv" | "aspiracional" | "especifica", "tema": ""}\n'
        "Reglas:\n"
        '- Usa "especifica" si pide un puesto, profesión, habilidad o industria concreta (aunque tenga errores ortográficos como "desarollo").\n'
        '- Usa "exploratoria_cv" solo si pide algo abierto/sorpresa/recomendado según su perfil sin nombrar un cargo fijo.'
    )
    model_cand = OLLAMA_LOCAL_MODEL
    try:
        client = ollama.Client(host=OLLAMA_HOST, timeout=4.0)
        try:
            tags = client.list()
            modelos = [str(m.get("model") or m.get("name") or "") for m in (tags.get("models") or [])]
            # Preferir modelo más veloz si ling está ausente o lfm3 está listo
            if not any(OLLAMA_LOCAL_MODEL in m for m in modelos):
                for m in modelos:
                    if "embed" not in m.lower() and m:
                        model_cand = m
                        break
        except Exception:
            pass

        resp = client.chat(
            model=model_cand,
            messages=[{"role": "user", "content": prompt_cls}],
            format="json",
            think=False,
            options={"temperature": 0.0, "num_predict": 80},
        )
        raw = clean_think_tags(str((resp.get("message") or {}).get("content") or ""))
        if not raw:
            return None
        m_json = re.search(r"\{.*\}", raw, re.DOTALL)
        parsed = json.loads(m_json.group(0) if m_json else raw)
        if isinstance(parsed, dict) and parsed.get("modo") in ("exploratoria_cv", "especifica"):
            return parsed
    except Exception:
        return None
    return None


def clasificar_intencion_busqueda(
    texto_usuario: str,
    permitir_llm_ambiguo: bool = True,
) -> Dict[str, Any]:
    """
    Árbol de decisión de contexto:
    1. Si la consulta especifica rol/área/filtros concretos SIN intención de sorpresa/exploración -> `modo='especifica'` (no interfiere).
    2. Si combina descubrimiento/sorpresa + tema concreto (ej. "Sorpréndeme con desarrollo") -> `modo='mixta_tema_cv'`.
    3. Si expresa sorpresa, afinidad personal o exploración abierta sin cargo fijo (ej. "Sorpréndeme", "Sorpréndeme con algo remoto",
       "Qué me recomiendas", "Algo bien pagado para mí") -> `modo='ampliada_cv'` con subrama contextual.
    """
    raw = str(texto_usuario or "").strip()
    if not raw:
        return {
            "modo": "especifica",
            "rama": "vacia",
            "subrama": "especifica",
            "filtros": {},
            "tema_especifico": "",
            "prefiere_usd": False,
            "prefiere_bien_pagado": False,
            "ubicacion_hint": "",
            "texto_original": raw,
        }

    from arbol_atributos_busqueda import extraer_arbol_atributos_busqueda

    atributos = extraer_arbol_atributos_busqueda(raw)
    texto_sin_atributos = atributos.get("texto_residual") if atributos.get("activos") else raw

    filtros, texto_sin_filtros = extraer_filtros_desde_texto(texto_sin_atributos, {})
    norm_raw = _norm(texto_sin_atributos)

    prefiere_usd = bool(re.search(r"\b(?:d[oó]lares|usd|us\$|en\s+ee\.?\s*uu|estados\s+unidos)\b", raw, re.IGNORECASE))
    prefiere_bien_pagado = bool(_match_any(_PATRONES_ASPIRACIONAL[:1], raw) or re.search(r"\b(?:bien\s+pagad\w*|alto\s+sueldo|buen\s+sueldo|mejor\s+sueldo|ganar\s+m[aá]s)\b", _norm(raw)))

    ubicacion_hint = ""
    for nom_ciudad, pat_c in _CIUDADES_RD:
        if re.search(pat_c, texto_sin_atributos, re.IGNORECASE):
            ubicacion_hint = nom_ciudad
            break

    tiene_sorpresa = _match_any(_PATRONES_SORPRESA, texto_sin_atributos)
    tiene_perfil = _match_any(_PATRONES_PERFIL_PERSONAL, texto_sin_atributos)
    tiene_exploracion = _match_any(_PATRONES_EXPLORACION_ABIERTA, texto_sin_atributos)
    tiene_aspiracional = _match_any(_PATRONES_ASPIRACIONAL, texto_sin_atributos)

    # Extraer posible tema ocupacional conservando el texto limpio tras quitar filtros
    tema_residual = _limpiar_residuo_exploratorio(texto_sin_filtros)
    # Evitar considerar nombres de ciudad ya capturados como único cargo profesional
    if ubicacion_hint and normalizar_texto(tema_residual) == normalizar_texto(ubicacion_hint):
        tema_residual = ""

    quiere_ampliacion = tiene_sorpresa or tiene_perfil or (tiene_exploracion and not atributos.get("activos"))

    # Rama Aspiracional sin rol concreto (ej. "Algo bien pagado en dólares" / "Quiero crecer")
    if not quiere_ampliacion and tiene_aspiracional and not tema_residual:
        quiere_ampliacion = True

    # Si NO activó ningún disparador y parece búsqueda específica -> salida rápida sin interferencia
    if not quiere_ampliacion:
        tokens_reales = [t for t in _tokens_texto(texto_sin_filtros, incluir_genericos=False) if len(t) >= 3]
        dominios_detectados = _inferir_dominios_texto(_norm(texto_sin_filtros))
        tiene_preposicion_rol = bool(re.search(r"\b(?:sobre|como|de)\s+[a-záéíóúñ]{4,}", raw, re.IGNORECASE))
        # Zona gris: frase larga (>= 5 palabras reales) sin dominio laboral claro ni filtro numérico ni atributos de árbol
        if (
            permitir_llm_ambiguo
            and not atributos.get("activos")
            and len(raw.split()) >= 5
            and not dominios_detectados
            and not tiene_preposicion_rol
            and not filtros
            and len(tokens_reales) >= 2
            and not es_consulta_generica(texto_sin_filtros)
        ):
            llm_cls = _clasificar_con_ollama_zona_gris(raw)
            if llm_cls and llm_cls.get("modo") == "exploratoria_cv":
                return {
                    "modo": "ampliada_cv",
                    "rama": "zona_gris_llm",
                    "subrama": llm_cls.get("subrama") or "sorpresa",
                    "filtros": filtros,
                    "atributos": atributos,
                    "tema_especifico": str(llm_cls.get("tema") or "").strip(),
                    "prefiere_usd": prefiere_usd,
                    "prefiere_bien_pagado": prefiere_bien_pagado,
                    "ubicacion_hint": ubicacion_hint,
                    "texto_original": raw,
                }

        return {
            "modo": "especifica",
            "rama": "especifica_directa",
            "subrama": "especifica",
            "filtros": filtros,
            "atributos": atributos,
            "tema_especifico": limpiar_frase_consulta(texto_sin_filtros) or ("" if atributos.get("activos") else raw),
            "prefiere_usd": prefiere_usd,
            "prefiere_bien_pagado": prefiere_bien_pagado,
            "ubicacion_hint": ubicacion_hint,
            "texto_original": raw,
        }

    # Determinar subrama contextual cuando SÍ hubo intención de sorpresa / descubrimiento / CV
    if tiene_sorpresa:
        subrama = "sorpresa"
    elif tiene_perfil:
        subrama = "perfil_cv"
    elif tiene_aspiracional or prefiere_usd or prefiere_bien_pagado or filtros.get("sueldo_min"):
        subrama = "aspiracional"
    else:
        subrama = "exploracion_abierta"

    # Rama Mixta: expresó sorpresa/recomendación PERO además indicó un área/tema específico
    if tema_residual:
        return {
            "modo": "mixta_tema_cv",
            "rama": "tema_con_afinidades_cv",
            "subrama": subrama,
            "filtros": filtros,
            "atributos": atributos,
            "tema_especifico": tema_residual,
            "prefiere_usd": prefiere_usd,
            "prefiere_bien_pagado": prefiere_bien_pagado,
            "ubicacion_hint": ubicacion_hint,
            "texto_original": raw,
        }

    return {
        "modo": "ampliada_cv",
        "rama": f"arbol_{subrama}",
        "subrama": subrama,
        "filtros": filtros,
        "atributos": atributos,
        "tema_especifico": "",
        "prefiere_usd": prefiere_usd,
        "prefiere_bien_pagado": prefiere_bien_pagado,
        "ubicacion_hint": ubicacion_hint,
        "texto_original": raw,
    }


def _extraer_habilidades_tecnicas(cv: Dict[str, Any], limite: int = 10) -> List[str]:
    datos = cv.get("datos") or {}
    habs: List[str] = []
    vistas = set()
    for raw_h in (datos.get("habilidades") or []):
        h = str(raw_h or "").strip()
        if not h:
            continue
        hn = _norm(h)
        if any(noise in hn for noise in _HABILIDADES_SUAVES_NOISE):
            continue
        if hn not in vistas:
            vistas.add(hn)
            habs.append(h)
            if len(habs) >= limite:
                break
    return habs


def expandir_arbol_busqueda_cv(
    cv: Dict[str, Any],
    *,
    subrama: str = "sorpresa",
    tema_extra: str = "",
    prefiere_usd: bool = False,
    ubicacion_hint: str = "",
) -> List[Tuple[str, str, float]]:
    """
    Expande un currículum en ramas semánticas complementarias:
    `(etiqueta_rama, query_semantica, factor_multiplicador_score)`.
    """
    ramas: List[Tuple[str, str, float]] = []
    vistas_q = set()

    def _agregar(etiqueta: str, q_txt: str, peso: float) -> None:
        q_clean = re.sub(r"\s+", " ", str(q_txt or "")).strip()
        q_norm = _norm(q_clean)
        if q_clean and q_norm not in vistas_q:
            vistas_q.add(q_norm)
            ramas.append((etiqueta, q_clean, peso))

    extra_geo = " ".join(p for p in [tema_extra, ubicacion_hint] if p).strip()

    # 1. Rama Directa del perfil (profesión + experiencia + educación + top habilidades)
    q_directa = _construir_query_cv(cv, tema_extra=extra_geo)
    _agregar("directa", q_directa, 1.0)

    datos = cv.get("datos") or {}
    profesion = str(cv.get("profesion") or datos.get("profesionTitulo") or "").strip()
    habs = _extraer_habilidades_tecnicas(cv, limite=8)
    dominios_set = set(_inferir_dominios_cv(cv))
    dominios = sorted(dominios_set)

    # 2. Rama Adyacente / Árbol de Posibilidades por dominio ocupacional
    if not tema_extra:
        for dom in dominios[:2]:
            for exp_dom in _ARBOL_EXPANSION_DOMINIO.get(dom, [])[:2]:
                q_adj = f"{exp_dom} {ubicacion_hint}".strip()
                _agregar(f"adyacente_{dom}", q_adj, 1.03 if subrama == "sorpresa" else 1.0)

        # Rama de habilidades puras + título académico (para roles transversales inesperados)
        if habs:
            q_habs = " ".join(habs[:6])
            if profesion:
                q_habs = f"{profesion} {q_habs}"
            if ubicacion_hint:
                q_habs = f"{q_habs} {ubicacion_hint}"
            _agregar("habilidades", q_habs, 1.01)

    # 3. Rama de Oportunidad Remota / USD cuando el contexto o el perfil es compatible
    es_perfil_remoto_compatible = bool(
        dominios_set & {"software_ti", "contabilidad_finanzas", "ventas_comercial", "diseno_marketing", "rrhh_psicologia", "educacion"}
    )
    if (prefiere_usd or (subrama in ("sorpresa", "aspiracional") and es_perfil_remoto_compatible)) and not ubicacion_hint:
        base_remoto = f"{profesion or 'remote'} {' '.join(habs[:4])} remote USD LATAM".strip()
        _agregar("oportunidad_remota", base_remoto, 1.04)

    return ramas[:4]


def _construir_filter_qdrant(filtros: Dict[str, Any]) -> Optional[Filter]:
    if not filtros:
        return None
    # Limitar filtro de modalidad si está presente; mantener rango salarial
    filtros_q = {k: v for k, v in filtros.items() if not str(k).startswith("_")}
    conds = FieldCondition_Dinamico(filtros_q)
    return Filter(must=conds) if conds else None


def _calcular_factor_sorpresa(
    payload: Dict[str, Any],
    *,
    rama_cv: str,
    decision: Dict[str, Any],
) -> Tuple[float, List[str]]:
    """Calcula un impulso transparente y acotado para resaltar oportunidades valiosas y variadas."""
    boost = 0.0
    etiquetas_motivo: List[str] = []

    sueldo_num = int(payload.get("Sueldo") or 0)
    sueldo_txt = str(payload.get("Sueldo_Texto") or payload.get("salario_mostrado") or "")
    modalidad = str(payload.get("Modalidad") or payload.get("modalidad") or "")
    ubicacion = str(payload.get("Ubicacion") or payload.get("ubicacion") or "")

    es_usd = bool(re.search(r"(us\$|\busd\b)", sueldo_txt, re.IGNORECASE))
    if es_usd:
        boost += 0.06 if decision.get("prefiere_usd") else 0.04
        etiquetas_motivo.append("Compensación en US$")
    elif sueldo_num >= 45000:
        boost += 0.04 if decision.get("prefiere_bien_pagado") else 0.03
        etiquetas_motivo.append("Sueldo competitivo")

    if "remoto" in modalidad.lower() or "remoto" in ubicacion.lower():
        boost += 0.03
        etiquetas_motivo.append("Modalidad remota")

    if rama_cv.startswith("adyacente_"):
        boost += 0.025
        etiquetas_motivo.append("Oportunidad afín ampliada")

    ubic_hint = str(decision.get("ubicacion_hint") or "").strip().lower()
    if ubic_hint and ubic_hint in ubicacion.lower():
        boost += 0.18
        etiquetas_motivo.append(f"Ubicación en {decision['ubicacion_hint']}")

    return round(min(boost, 0.24), 4), etiquetas_motivo


def _resolver_cvs_objetivo(usuario_id: str, cv_id: Optional[str], raw_prompt: str) -> List[Dict[str, Any]]:
    uid = str(usuario_id or "").strip()
    if not uid or uid == "default_user":
        return []
    cvs = db_list_curriculums(uid) or []
    if not cvs:
        return []

    pide_todos_explicito = bool(re.search(r"\b(?:todos\s+mis\s+cvs?|mis\s+(?:cvs?|curr[ií]culums?|perfiles))\b", raw_prompt, re.IGNORECASE))
    cv_id_str = str(cv_id or "").strip()
    if not pide_todos_explicito and cv_id_str and cv_id_str.lower() not in ("automatico", "auto"):
        cv_sel = db_get_curriculum(cv_id_str, uid)
        if cv_sel:
            return [cv_sel]
    return cvs


def _buscar_exploratorio_sin_cv(decision: Dict[str, Any], limite: int = 30) -> List[ScoredPoint]:
    """
    Respaldo cuando el usuario dice 'Sorpréndeme' sin sesión o sin CVs guardados:
    combina áreas diversas (tecnología/remoto USD + RD comercial/administración/servicios)
    respetando filtros de modalidad/salario y atributos operativos/geográficos solicitados.
    """
    from arbol_atributos_busqueda import evaluar_atributos_vacante, cumple_atributos_busqueda

    atributos = decision.get("atributos") or {}
    q_filter = _construir_filter_qdrant(decision.get("filtros") or {})
    consultas_diversas = [
        "desarrollador software soporte tecnico remoto dolares",
        "asistente administrativo contabilidad finanzas ventas",
        "servicio al cliente marketing diseno operaciones",
        "chofer logistica almacen hospitalidad restaurante",
    ]
    if decision.get("ubicacion_hint"):
        consultas_diversas = [f"{q} {decision['ubicacion_hint']}" for q in consultas_diversas]

    por_rama: List[List[ScoredPoint]] = []
    for q in consultas_diversas:
        try:
            vec = generar_embedding_consulta(q)
            res = qdrant_cliente.query_points(
                collection_name=QDRANT_COLLECTION,
                query=vec,
                query_filter=q_filter,
                with_payload=True,
                score_threshold=0.14 if atributos.get("activos") else 0.22,
                limit=80 if atributos.get("activos") else 15,
            )
            pts_raw = list(getattr(res, "points", []) or [])
            pts = []
            for pt in pts_raw:
                if atributos.get("activos"):
                    pl_p = dict(getattr(pt, "payload", {}) or {})
                    ev_p = evaluar_atributos_vacante(
                        pl_p,
                        point_id=getattr(pt, "id", None),
                        estacion_objetivo=atributos.get("estacion_metro"),
                    )
                    if not cumple_atributos_busqueda(ev_p, atributos):
                        continue
                    if ev_p.get("estacion_metro") and not pl_p.get("estacion_metro_cercana"):
                        pl_p["estacion_metro_cercana"] = ev_p["estacion_metro"]
                        pl_p["distancia_metro_m"] = ev_p["distancia_metro_m"]
                    pt.payload = pl_p
                pts.append(pt)
            if pts:
                por_rama.append(pts)
        except Exception:
            continue

    # Intercalar resultados de distintas áreas para dar variedad real
    vistos = set()
    combinados: List[ScoredPoint] = []
    max_len = max((len(lst) for lst in por_rama), default=0)
    for idx in range(max_len):
        for lst in por_rama:
            if idx >= len(lst):
                continue
            pt = lst[idx]
            if pt.id in vistos:
                continue
            vistos.add(pt.id)
            combinados.append(pt)
            if len(combinados) >= limite:
                return combinados

    # Respaldo por scroll cuando los atributos estrictos (ej. metro/mapa) tienen pocas coincidencias vectoriales
    if atributos.get("activos") and len(combinados) < limite:
        try:
            next_offset = None
            while len(combinados) < limite:
                lote, next_offset = qdrant_cliente.scroll(
                    collection_name=QDRANT_COLLECTION,
                    scroll_filter=q_filter,
                    with_payload=True,
                    limit=1000,
                    offset=next_offset,
                )
                if not lote:
                    break
                for pt in lote:
                    if pt.id in vistos:
                        continue
                    pl_p = dict(getattr(pt, "payload", {}) or {})
                    ev_p = evaluar_atributos_vacante(
                        pl_p,
                        point_id=getattr(pt, "id", None),
                        estacion_objetivo=atributos.get("estacion_metro"),
                    )
                    if not cumple_atributos_busqueda(ev_p, atributos):
                        continue
                    if ev_p.get("estacion_metro") and not pl_p.get("estacion_metro_cercana"):
                        pl_p["estacion_metro_cercana"] = ev_p["estacion_metro"]
                        pl_p["distancia_metro_m"] = ev_p["distancia_metro_m"]
                    vistos.add(pt.id)
                    combinados.append(
                        ScoredPoint(id=pt.id, version=1, score=0.5, payload=pl_p, vector=None)
                    )
                    if len(combinados) >= limite:
                        break
                if not next_offset:
                    break
        except Exception:
            pass

    return combinados


def _ejecutar_arbol_multi_cv(
    cvs: List[Dict[str, Any]],
    decision: Dict[str, Any],
    *,
    tema_extra: str = "",
    mapa_inexistentes: Optional[Dict[str, Any]] = None,
    limite: int = 35,
) -> Tuple[List[Dict[str, Any]], List[str], Dict[str, List[str]]]:
    """
    Consulta Qdrant siguiendo el árbol semántico de cada CV, filtra ruido e inexistentes
    y mezcla equilibradamente los mejores hallazgos de todos los CVs.
    """
    from arbol_atributos_busqueda import (
        evaluar_atributos_vacante,
        cumple_atributos_busqueda,
        resumir_etiqueta_atributos,
    )

    atributos = decision.get("atributos") or {}
    filtros = dict(decision.get("filtros") or {})
    q_filter = _construir_filter_qdrant(filtros)
    subrama = decision.get("subrama") or "sorpresa"
    inexistentes = mapa_inexistentes or {}

    candidatos_por_cv: List[List[Dict[str, Any]]] = []
    nombres_cv: List[str] = []
    expansiones_por_cv: Dict[str, List[str]] = {}
    cvs_evaluados: List[Tuple[Dict[str, Any], str]] = []

    toks_tema_global = _tokens_texto(tema_extra, incluir_genericos=False) if tema_extra else set()
    doms_tema_global = _inferir_dominios_texto(_norm(tema_extra)) if tema_extra else set()

    for cv in cvs[:5]:
        # En modo mixto ("Sorpréndeme con [tema]"), solo usar CVs realmente afines a ese tema
        if tema_extra:
            doms_este_cv = _inferir_dominios_cv(cv)
            if doms_tema_global and doms_este_cv and not (doms_este_cv & doms_tema_global):
                continue
            if not doms_tema_global and toks_tema_global:
                _, toks_cv_all, _ = (
                    _tokens_texto(_construir_query_cv(cv), incluir_genericos=False),
                    _tokens_texto(
                        f"{_construir_query_cv(cv)} {(cv.get('datos') or {}).get('resumen') or ''}",
                        incluir_genericos=False,
                    ),
                    set(),
                )
                if not (toks_tema_global & toks_cv_all):
                    continue

        cv_nom = str(cv.get("nombre") or cv.get("profesion") or "Tu CV").strip()
        nombres_cv.append(cv_nom)
        cvs_evaluados.append((cv, cv_nom))
        ramas = expandir_arbol_busqueda_cv(
            cv,
            subrama=subrama,
            tema_extra=tema_extra,
            prefiere_usd=bool(decision.get("prefiere_usd")),
            ubicacion_hint=str(decision.get("ubicacion_hint") or ""),
        )
        expansiones_por_cv[cv_nom] = [et for et, _, _ in ramas]

        mejores_cv: Dict[Any, Dict[str, Any]] = {}
        for et_rama, query_txt, peso_rama in ramas:
            try:
                vec = generar_embedding_consulta(query_txt)
                res = qdrant_cliente.query_points(
                    collection_name=QDRANT_COLLECTION,
                    query=vec,
                    query_filter=q_filter,
                    with_payload=True,
                    score_threshold=0.15 if (q_filter or atributos.get("activos")) else 0.28,
                    limit=220 if atributos.get("activos") else 65,
                )
                puntos = list(getattr(res, "points", []) or [])
            except Exception:
                puntos = []

            for pt in puntos:
                pl = dict(getattr(pt, "payload", {}) or {})
                if atributos.get("activos"):
                    ev_atr = evaluar_atributos_vacante(
                        pl,
                        point_id=pt.id,
                        estacion_objetivo=atributos.get("estacion_metro"),
                    )
                    if not cumple_atributos_busqueda(ev_atr, atributos):
                        continue
                    if ev_atr.get("estacion_metro") and not pl.get("estacion_metro_cercana"):
                        pl["estacion_metro_cercana"] = ev_atr["estacion_metro"]
                        pl["distancia_metro_m"] = ev_atr["distancia_metro_m"]

                url_of = str(pl.get("url_oferta") or pl.get("URL") or "").strip()
                url_post = str(pl.get("url_postular") or "").strip()
                portal_nom = str(pl.get("portal") or resolver_nombre_portal_vacante(url_of, url_post, "")).strip()
                id_of = extraer_id_numerico_vacante(
                    id_oferta=pl.get("id_oferta") or pt.id,
                    url_oferta=url_of,
                    url_postular=url_post,
                )
                vkey = resolver_vacante_key(
                    id_oferta=id_of or pl.get("id_oferta") or pt.id,
                    url_oferta=url_of,
                    url_postular=url_post,
                    puesto=pl.get("Puesto") or "",
                    empresa=pl.get("Nombre_Empresa") or "",
                    nombre_portal=portal_nom,
                )
                url_norm = _normalizar_url(url_of).lower()
                if inexistentes and (
                    vkey in inexistentes
                    or (id_of and f"id:{id_of}" in inexistentes)
                    or (url_norm and f"url:{url_norm}" in inexistentes)
                ):
                    continue

                ev = evaluar_afinidad_cv_vacante(
                    float(getattr(pt, "score", 0.0) or 0.0),
                    cv,
                    pl,
                    tema_extra=tema_extra,
                )
                if not ev["compatible"]:
                    continue

                if tema_extra:
                    puesto_n_t = _norm(pl.get("Puesto") or pl.get("puesto") or "")
                    desc_n_t = _norm(pl.get("Descripcion") or pl.get("descripcion") or "")
                    toks_tema = _tokens_texto(tema_extra, incluir_genericos=False)
                    doms_tema = _inferir_dominios_texto(_norm(tema_extra))
                    doms_vac_t = _inferir_dominios_texto(f"{puesto_n_t} {desc_n_t[:900]}")
                    hits_tema_t = len(toks_tema & (_tokens_texto(puesto_n_t, incluir_genericos=False) | _tokens_texto(desc_n_t[:900], incluir_genericos=False)))
                    if doms_tema:
                        if not (doms_vac_t & doms_tema) and hits_tema_t == 0:
                            continue
                    elif toks_tema and hits_tema_t == 0:
                        continue

                boost_sorp, notas_sorp = _calcular_factor_sorpresa(pl, rama_cv=et_rama, decision=decision)
                score_comp = round(min(0.99, ev["score"] * peso_rama + boost_sorp), 4)
                afinidad_pct = min(99, max(int(ev.get("afinidad_pct") or 0), round(score_comp * 100)))
                motivo_full = ev["motivo"] + (f" · {' · '.join(notas_sorp[:2])}" if notas_sorp else "")

                prev = mejores_cv.get(pt.id)
                if prev is None or score_comp > prev["score_sort"]:
                    mejores_cv[pt.id] = {
                        "point": ScoredPoint(
                            id=pt.id,
                            version=getattr(pt, "version", 1),
                            score=score_comp,
                            payload=pl,
                            vector=None,
                        ),
                        "score_sort": score_comp,
                        "cv_nombre": cv_nom,
                        "afinidad_pct": afinidad_pct,
                        "motivo_ia": motivo_full,
                        "rama_cv": et_rama,
                    }

        lista_ord = sorted(mejores_cv.values(), key=lambda x: x["score_sort"], reverse=True)
        if lista_ord:
            candidatos_por_cv.append(lista_ord)

    if not candidatos_por_cv and atributos.get("activos"):
        try:
            pts_atr: List[Any] = []
            next_off = None
            while True:
                lote_a, next_off = qdrant_cliente.scroll(
                    collection_name=QDRANT_COLLECTION,
                    scroll_filter=q_filter,
                    with_payload=True,
                    limit=1000,
                    offset=next_off,
                )
                if not lote_a:
                    break
                for pt_a in lote_a:
                    pl_a = dict(getattr(pt_a, "payload", {}) or {})
                    ev_a = evaluar_atributos_vacante(
                        pl_a,
                        point_id=pt_a.id,
                        estacion_objetivo=atributos.get("estacion_metro"),
                    )
                    if not cumple_atributos_busqueda(ev_a, atributos):
                        continue
                    if ev_a.get("estacion_metro") and not pl_a.get("estacion_metro_cercana"):
                        pl_a["estacion_metro_cercana"] = ev_a["estacion_metro"]
                        pl_a["distancia_metro_m"] = ev_a["distancia_metro_m"]
                    pt_a.payload = pl_a
                    pts_atr.append(pt_a)
                if not next_off or len(pts_atr) >= 1500:
                    break

            for cv_f, cv_nom_f in cvs_evaluados:
                lista_fb: List[Dict[str, Any]] = []
                for pt_a in pts_atr:
                    pl_a = dict(pt_a.payload or {})
                    url_of = str(pl_a.get("url_oferta") or pl_a.get("URL") or "").strip()
                    url_post = str(pl_a.get("url_postular") or "").strip()
                    portal_nom = str(pl_a.get("portal") or resolver_nombre_portal_vacante(url_of, url_post, "")).strip()
                    id_of = extraer_id_numerico_vacante(
                        id_oferta=pl_a.get("id_oferta") or pt_a.id,
                        url_oferta=url_of,
                        url_postular=url_post,
                    )
                    vkey = resolver_vacante_key(
                        id_oferta=id_of or pl_a.get("id_oferta") or pt_a.id,
                        url_oferta=url_of,
                        url_postular=url_post,
                        puesto=pl_a.get("Puesto") or "",
                        empresa=pl_a.get("Nombre_Empresa") or "",
                        nombre_portal=portal_nom,
                    )
                    url_norm = _normalizar_url(url_of).lower()
                    if inexistentes and (
                        vkey in inexistentes
                        or (id_of and f"id:{id_of}" in inexistentes)
                        or (url_norm and f"url:{url_norm}" in inexistentes)
                    ):
                        continue
                    ev = evaluar_afinidad_cv_vacante(0.45, cv_f, pl_a, tema_extra=tema_extra)
                    if not ev["compatible"]:
                        continue
                    boost_s, notas_s = _calcular_factor_sorpresa(pl_a, rama_cv="atributos", decision=decision)
                    sc_fb = round(min(0.99, ev["score"] + boost_s), 4)
                    et_atr = resumir_etiqueta_atributos(atributos)
                    mot_fb = ev["motivo"] + (f" · {et_atr}" if et_atr else "") + (f" · {' · '.join(notas_s[:2])}" if notas_s else "")
                    lista_fb.append(
                        {
                            "point": ScoredPoint(id=pt_a.id, version=1, score=sc_fb, payload=pl_a, vector=None),
                            "score_sort": sc_fb,
                            "cv_nombre": cv_nom_f,
                            "afinidad_pct": min(99, max(int(ev.get("afinidad_pct") or 0), round(sc_fb * 100))),
                            "motivo_ia": mot_fb,
                            "rama_cv": "atributos",
                        }
                    )
                if lista_fb:
                    lista_fb.sort(key=lambda x: x["score_sort"], reverse=True)
                    candidatos_por_cv.append(lista_fb)
        except Exception:
            pass

    if not candidatos_por_cv:
        return [], nombres_cv, expansiones_por_cv

    # Mezcla round-robin equilibrada para mostrar hallazgos de TODOS los CVs desde el inicio
    combinados: List[Dict[str, Any]] = []
    vistos_id = set()
    por_clave_titulo = set()
    max_items_cv = max(len(l) for l in candidatos_por_cv)
    for idx in range(max_items_cv):
        for lst in candidatos_por_cv:
            if idx >= len(lst):
                continue
            item = lst[idx]
            pt = item["point"]
            pl = pt.payload or {}
            t_key = f"{_norm(pl.get('Puesto') or '')}|{_norm(pl.get('Nombre_Empresa') or '')}"
            if pt.id in vistos_id or (t_key != "|" and t_key in por_clave_titulo):
                continue
            vistos_id.add(pt.id)
            por_clave_titulo.add(t_key)
            combinados.append(item)
            if len(combinados) >= limite:
                return combinados, nombres_cv, expansiones_por_cv

    return combinados, nombres_cv, expansiones_por_cv


def construir_resumen_markdown_ampliado(
    decision: Dict[str, Any],
    items_enriquecidos: List[Dict[str, Any]],
    cvs_usados: List[str],
    sin_cv: bool = False,
) -> str:
    """Genera un resumen claro en Markdown explicando las ramas aplicadas y los hallazgos."""
    total = len(items_enriquecidos)
    if total == 0:
        return (
            "No encontré vacantes activas que coincidan exactamente con esa combinación en este momento. "
            "Prueba quitando algún filtro estricto o dime qué puesto te interesa explorar."
        )

    top_lines: List[str] = []
    for i, it in enumerate(items_enriquecidos[:5], 1):
        pl = it.get("payload") or {}
        puesto = pl.get("Puesto") or "Puesto disponible"
        empresa = pl.get("Nombre_Empresa") or "Confidencial"
        mod = pl.get("Modalidad") or "Presencial"
        ubic = pl.get("Ubicacion") or "República Dominicana"
        sueldo = pl.get("Sueldo_Texto") or pl.get("Sueldo") or "A convenir"
        sueldo_str = f" · {sueldo}" if sueldo and sueldo != "A convenir" else ""
        cv_tag = f" *(Match {it['afinidad_pct']}% · {it['cv_nombre']})*" if it.get("cv_nombre") and it.get("afinidad_pct") else ""
        top_lines.append(f"{i}. **{puesto}** — {empresa} ({mod}, {ubic}{sueldo_str}){cv_tag}")

    from arbol_atributos_busqueda import resumir_etiqueta_atributos

    et_atr = resumir_etiqueta_atributos(decision.get("atributos"))
    sufijo_atr = f" (con filtros: **{et_atr}**)" if et_atr else ""

    if sin_cv:
        encabezado = (
            f"### Selección Exploratoria IA ✨\n\n"
            f"Exploré **{total} oportunidades variadas**{sufijo_atr} (incluyendo opciones remotas y locales vigentes).\n\n"
            + "\n".join(top_lines)
            + "\n\n💡 *Tip: Inicia sesión y guarda tus currículums en **Curriculum** para que \"Sorpréndeme\" cruce automáticamente tus perfiles y habilidades.*"
        )
        return encabezado

    et_cvs = ", ".join(f"**{n}**" for n in cvs_usados) if cvs_usados else "**tu perfil**"
    subrama = decision.get("subrama") or "sorpresa"
    if decision.get("modo") == "mixta_tema_cv":
        intro = f"Crucé el área **\"{decision.get('tema_especifico')}\"**{sufijo_atr} con {et_cvs} para priorizar tus mejores oportunidades:"
    elif len(cvs_usados) > 1:
        intro = f"Analicé tus **{len(cvs_usados)} currículums** ({et_cvs}){sufijo_atr} y expandí ramas afines y de crecimiento para sorprenderte con **{total} vacantes** compatibles:"
    elif subrama == "sorpresa":
        intro = f"Expandí el perfil de {et_cvs}{sufijo_atr} hacia puestos directos, roles adyacentes y oportunidades destacadas; encontré **{total} vacantes** para ti:"
    else:
        intro = f"Seleccioné **{total} vacantes** altamente compatibles con {et_cvs}{sufijo_atr}:"

    return (
        f"### Recomendaciones Inteligentes IA 🎯\n\n"
        f"{intro}\n\n"
        + "\n".join(top_lines)
        + "\n\n💡 *Haz clic en cualquier vacante de la lista para ver detalles, mapa o aplicar automáticamente.*"
    )


def ejecutar_busqueda_semantica_inteligente(
    texto_usuario: str,
    *,
    usuario_id: str = "",
    cv_id: Optional[str] = "automatico",
    fallback_especifica_fn: Optional[Callable[[str], List[Any]]] = None,
    enriquecer_fn: Optional[Callable[[Any, Optional[float]], Optional[Dict[str, Any]]]] = None,
    permitir_llm_ambiguo: bool = True,
) -> Dict[str, Any]:
    """
    Punto de entrada unificado para `/pruebas_frontend/` y Chat IA (`chat_busqueda.py`):
    - Búsquedas específicas -> intactas, delegadas a `fallback_especifica_fn`.
    - Búsquedas exploratorias / "Sorpréndeme" / personalizadas -> árbol semántico sobre uno o múltiples CVs.
    """
    decision = clasificar_intencion_busqueda(texto_usuario, permitir_llm_ambiguo=permitir_llm_ambiguo)
    modo = decision.get("modo")

    # 1. Cero interferencia cuando la búsqueda del usuario es específica
    if modo == "especifica":
        pts = fallback_especifica_fn(texto_usuario) if fallback_especifica_fn else []
        return {
            "decision": decision,
            "uso_expansion_ia": False,
            "puntos_anotados": [{"point": p, "cv_nombre": "", "afinidad_pct": None, "motivo_ia": ""} for p in pts],
            "cvs_usados": [],
            "sin_cv": False,
        }

    try:
        _, mapa_inexistentes = db_listar_mapa_vacantes_inexistentes()
    except Exception:
        mapa_inexistentes = {}

    cvs = _resolver_cvs_objetivo(usuario_id, cv_id, texto_usuario)

    # 2. Usuario sin sesión o sin CVs guardados
    if not cvs:
        if modo == "mixta_tema_cv" and decision.get("tema_especifico"):
            tema_q = decision["tema_especifico"]
            atributos_m = decision.get("atributos") or {}
            if atributos_m.get("activos") and atributos_m.get("keywords_detectadas"):
                tema_q = f"{tema_q} {' '.join(atributos_m['keywords_detectadas'])}".strip()
            pts = fallback_especifica_fn(tema_q) if fallback_especifica_fn else []
            return {
                "decision": decision,
                "uso_expansion_ia": False,
                "puntos_anotados": [{"point": p, "cv_nombre": "", "afinidad_pct": None, "motivo_ia": ""} for p in pts],
                "cvs_usados": [],
                "sin_cv": True,
            }

        pts_expl = _buscar_exploratorio_sin_cv(decision, limite=30)
        return {
            "decision": decision,
            "uso_expansion_ia": True,
            "puntos_anotados": [
                {
                    "point": p,
                    "cv_nombre": "",
                    "afinidad_pct": None,
                    "motivo_ia": "Selección exploratoria destacada",
                }
                for p in pts_expl
            ],
            "cvs_usados": [],
            "sin_cv": True,
        }

    # 3. Búsqueda en árbol sobre todos los CVs elegidos (o el específico si seleccionó uno)
    tema_extra = decision.get("tema_especifico") if modo == "mixta_tema_cv" else ""
    combinados, nombres_cv, _expansiones = _ejecutar_arbol_multi_cv(
        cvs,
        decision,
        tema_extra=tema_extra or "",
        mapa_inexistentes=mapa_inexistentes,
        limite=35,
    )

    # Si pidió "Sorpréndeme con [tema específico]" y ninguno de sus CVs es de ese tema,
    # respetar explícitamente el tema solicitado en lugar de ocultar resultados.
    if modo == "mixta_tema_cv" and not combinados and tema_extra and fallback_especifica_fn:
        pts_tema = fallback_especifica_fn(tema_extra)
        return {
            "decision": decision,
            "uso_expansion_ia": False,
            "puntos_anotados": [{"point": p, "cv_nombre": "", "afinidad_pct": None, "motivo_ia": ""} for p in pts_tema],
            "cvs_usados": [],
            "sin_cv": False,
        }

    return {
        "decision": decision,
        "uso_expansion_ia": True,
        "puntos_anotados": combinados,
        "cvs_usados": nombres_cv,
        "sin_cv": False,
    }
