"""
Planificador inteligente para automatización de vacantes desde el Chat IA:
- Detecta intención de automatizar postulaciones desde el chat.
- Aplica la regla multi-CV cuando `#IA-chat-cv-select` está en 'automatico' y hay >1 CVs.
- Busca vacantes compatibles en Qdrant + catálogos locales y filtra por disponibilidad/estado en BD.
- Reparte hasta 5 vacantes proporcionalmente según afinidad entre los CVs seleccionados.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import unicodedata
from typing import Any, Dict, List, Optional, Set, Tuple

import ollama
import Pruebas_aplicar_vacantes as pav
from Qdrant_search import (
    FieldCondition_Dinamico,
    cliente as qdrant_cliente,
    extraer_filtros_desde_texto,
    generar_embedding_consulta,
)
from chat_ollama import DEFAULT_MODEL, OLLAMA_HOST, clean_think_tags
from curriculums_db import db_get_curriculum, db_list_curriculums
from postulaciones_db import (
    db_consultar_estado_vacante_usuario,
    db_obtener_cuota_chat_usuario,
    detectar_plataforma_url,
    es_oferta_automatizable,
    resolver_nombre_portal_vacante,
    resolver_vacante_key,
)
from usuarios_db import db_obtener_usuario_por_id
from verificador_vacantes import verificar_existencia_vacante_en_portal

MAX_VACANTES_LOTE_CHAT = 5

_MARCADOR_PREGUNTA_ALCANCE = "¿Prefieres buscar y automatizar para **todos tus currículums**"

_STOPWORDS_CV = {
    "para", "santo", "domingo", "distrito", "nacional", "santiago", "trabajo", "trabajar",
    "area", "área", "areas", "puesto", "empresa", "compania", "confidencial",
    "republica", "dominicana", "experiencia", "anos", "años", "manejo", "nivel",
    "basico", "básico", "intermedio", "avanzado", "sobre", "desde", "entre",
    "hasta", "como", "esta", "este", "estos", "estas", "unas", "unos", "todo",
    "toda", "todos", "todas", "solo", "solamente", "principal", "automatico",
    "automático", "curriculum", "currículum", "curriculums", "currículums",
    "vacante", "vacantes", "empleo", "empleos", "oferta", "ofertas", "buscar",
    "automatizar", "automatiza", "postular", "aplicar", "enviar", "favor",
    "las", "los", "una", "uno", "con", "por", "sin", "mas", "del", "que",
    "mejor", "mejores", "pueda", "puedas", "tengo", "tienes", "mismo", "misma",
    "ahora", "aqui", "dime", "busca", "buscame", "mandar", "segun", "perfil",
    "perfiles", "forma", "simultanea", "simultaneo", "limite", "acorde",
    "modo", "prueba", "vista", "previa", "pre", "envio", "mis", "tus", "sus",
    # Ruido corporativo frecuente que produce falsos positivos entre sectores distintos
    "alta", "base", "bases", "datos", "herramientas", "procesos", "calidad",
    "gestion", "control", "proyectos", "informacion", "implementacion",
    "soluciones", "empresariales", "equipos", "equipo", "servicio", "servicios",
    "cliente", "clientes", "atencion", "mantenimiento", "desarrollo", "diseno",
    "inventarios", "stock", "planta", "sucursal", "apoyo", "apoyar", "bajo",
    "presion", "entornos", "dinamicos", "dinamica", "dinamico", "creacion",
    "elaboracion", "personalizados", "garantizando", "garantizar", "turnos",
    "rotativo", "noche", "dia", "tiempo", "completo", "funciones", "requisitos",
    "objetivo", "ofrecemos", "salario", "sueldo", "responsable", "proactiva",
    "proactivo", "organizada", "organizado", "orientada", "orientado",
    "resultados", "excelente", "actitud", "buena", "bueno", "buscamos",
    "incorporar", "jornada", "beneficios", "oportunidad", "oportunidades",
    "capacidad", "habilidad", "habilidades", "conocimientos", "conocimiento",
    "comprobables", "demostrable", "indispensable", "disponibilidad", "inmediata",
    "modalidad", "presencial", "remoto", "hibrido", "sector", "actividades",
    "operaciones", "diarias", "personal", "solida", "internos", "uso",
    "excel", "word", "powerpoint", "office", "paquete", "aplicacion", "aplicaciones",
    "utilizando", "utilizar", "solicitudes", "seguimiento", "disposicion", "aprender",
    "financiera", "comerciales", "corporativos", "operativo", "operativa",
    "preparacion", "preparar", "fabricacion", "produccion", "acabados",
}

_PREFIJOS_CARGO_GENERICOS = {
    "tecnico", "tecnica", "tecnicos", "tecnicas", "auxiliar", "asistente",
    "ayudante", "encargado", "encargada", "coordinador", "coordinadora",
    "analista", "jefe", "jefa", "gerente", "director", "directora",
    "supervisor", "supervisora", "especialista", "representante", "operador",
    "operadora", "oficial", "agente", "asesor", "asesora", "consultor",
    "consultora", "lider", "junior", "senior", "full", "trainee", "pasante",
    "pasantia", "intern", "internship", "ingeniero", "ingenieria", "licenciado",
    "licenciada", "licenciatura", "profesional", "ejecutivo", "ejecutiva",
    "maestro", "aprendiz", "practicante",
}

# Sustantivos polisémicos (p. ej. "redes" -> "redes sociales" vs "redes TI", "soporte" -> "soporte a gerencia")
_AMBIGUOS_SIN_CONTEXTO = {
    "soporte", "sistemas", "sistema", "red", "redes", "seguridad",
    "administrativo", "administrativa", "digital", "comercial", "industrial",
    "general", "comunicacion", "investigacion", "protocolo",
}

_HABILIDADES_SUAVES_NOISE = (
    "atencion al cliente",
    "servicio al cliente",
    "trabajo en equipo",
    "gestion de inventarios",
    "control de inventarios",
    "control de stock",
    "liderazgo",
    "proactividad",
    "comunicacion asertiva",
    "comunicacion efectiva",
    "resolucion de problemas",
    "orientacion a resultados",
    "trabajo bajo presion",
    "manejo de equipos y herramientas",
)

_DOMINIOS_OCUPACIONALES: Dict[str, re.Pattern] = {
    "software_ti": re.compile(
        r"\b(?:desarrollador\w*|programador\w*|full[\s\-]*stack|front[\s\-]*end|back[\s\-]*end|"
        r"devops|developer|python|javascript|typescript|react(?:\.js)?|node\.js|fastapi|django|laravel|"
        r"postgresql|mysql|mongodb|qdrant|linux|ubuntu|ciberseguridad|computaci[oó]n|"
        r"sistemas\s+computacionales|tecnolog[ií]as?\s+de\s+la\s+informaci[oó]n|"
        r"(?:desarroll\w*|ingenier\w*|arquitect\w*|herramientas|calidad|qa|programaci[oó]n)\s+de\s+software|"
        r"software\s+(?:developer|engineer|empresarial|web)|"
        r"soporte\s+(?:t[eé]cnico|ti|it|inform[aá]tico)|auxiliar\s+de\s+ti|analista\s+(?:de\s+)?(?:sistemas|ti|tic)|"
        r"servicios?\s+tic|help\s*desk|mesa\s+de\s+ayuda|administrador\s+de\s+(?:red(?:es)?|sistemas)|"
        r"redes\s+inform[aá]ticas?|infraestructura\s+ti|operaciones\s+ti|desarrollo\s+web|"
        r"sistema\s+de\s+inform[aá]tica|inform[aá]tica\s*/\s*tecnolog[ií]a|departamento\s+de\s+(?:ti|inform[aá]tica|sistemas))\b",
        re.IGNORECASE,
    ),
    "hospitalidad_bar_cocina": re.compile(
        r"\b(?:bartender|barman|barmaid|barista|mix[oó]log[oa]|mixolog[ií]a|sommelier|c[oó]ctel(?:es)?|"
        r"cocteler[ií]a|cantiner[ao]|barra\s+de\s+bebidas|camarer[ao]s?|camarer[ií]a|meser[ao]s?|"
        r"anfitri[oó]n(?:a)?\s+de\s+restaurante|cocin(?:a|er[ao]s?)|chef|parriller[ao]|reposter[ií]a|"
        r"panader[ií]a|gastronom[ií]a|restaurante|comida\s+r[aá]pida|alimentos\s+y\s+bebidas)\b",
        re.IGNORECASE,
    ),
    "contabilidad_finanzas": re.compile(
        r"\b(?:contabilidad|contador(?:a)?|contable|bookkeeper|accounting|auditor[ií]a|n[oó]mina|"
        r"tesorer[ií]a|impuestos|dgii|cuentas\s+por\s+(?:cobrar|pagar)|conciliaci[oó]n\s+bancaria|"
        r"planeaci[oó]n\s+financiera|finanzas|facturaci[oó]n|cobr(?:os|anza))\b",
        re.IGNORECASE,
    ),
    "compras_abastecimiento": re.compile(
        r"\b(?:compras|comprador(?:a)?|abastecimiento|adquisiciones|procura|suplidores)\b",
        re.IGNORECASE,
    ),
    "ventas_comercial": re.compile(
        r"\b(?:ejecutiv[ao]\s+(?:de\s+)?vent[ao]s|ejecutiv[ao]\s+comercial|asesor(?:a)?\s+(?:de\s+)?vent[ao]s|"
        r"asesor(?:a)?\s+comercial|consultor\s+de\s+ventas|vendedor(?:a)?|telemarketing|telemercadeo|"
        r"representante\s+(?:de\s+)?vent[ao]s|representante\s+comercial|bienes\s+ra[ií]ces|"
        r"inmobiliari[ao]|b2b|cuentas\s+claves|cartera\s+de\s+clientes|promotor\s+de\s+vent[ao]s)\b",
        re.IGNORECASE,
    ),
    "servicio_cliente": re.compile(
        r"\b(?:call\s*center|bpo|service\s+representative|atenci[oó]n\s+al\s+cliente|"
        r"servicio\s+al\s+cliente|calidad\s+de\s+servicio|recepcionista)\b",
        re.IGNORECASE,
    ),
    "rrhh": re.compile(
        r"\b(?:recursos\s+humanos|gesti[oó]n\s+humana|talento\s+humano|reclutamiento|"
        r"selecci[oó]n\s+de\s+personal|psicolog[ií]a\s+(?:laboral|organizacional|industrial)|rrhh)\b",
        re.IGNORECASE,
    ),
    "mecanica_automotriz": re.compile(
        r"\b(?:mec[aá]nic[ao]\s*(?:automotriz|diesel|de\s+veh[ií]culos?)?|reparaci[oó]n\s+de\s+veh[ií]culos?|"
        r"automotriz|flotillas?|repuestos\s+y\s+taller|taller\s+mec[aá]nico|motores?\s+diesel)\b",
        re.IGNORECASE,
    ),
    "construccion_obra_civil": re.compile(
        r"\b(?:ingenier[oa]\s+(?:civil|hidrosanitari[oa]|de\s+terminaciones)|hidrosanitari[oa]|"
        r"arquitect(?:o|a|ura)|dibujante\s+t[eé]cnic[oa]|autocad|modelado\s+3d|planos\s+constructivos|"
        r"obra\s+civil|maestro\s+constructor|topograf[ií]a|terminaci[oó]n|terminaciones|"
        r"m[aá]rmol|granito|cuarzo|acabados\s+para\s+la\s+construcci[oó]n)\b",
        re.IGNORECASE,
    ),
    "calidad_manufactura": re.compile(
        r"\b(?:inspector\s+de\s+calidad|control\s+de\s+calidad|aseguramiento\s+de\s+calidad|"
        r"manufactura|operario\s+de\s+producci[oó]n|operad(?:or|ora)\s+(?:junior|de\s+planta|maestro))\b",
        re.IGNORECASE,
    ),
    "industria_mantenimiento_tecnico": re.compile(
        r"\b(?:electricidad\s+industrial|aire\s+comprimido|soldadur[ao]|plomer[ií]a|"
        r"reparaci[oó]n\s+de\s+celulares?|t[eé]cnico\s+industrial|baldosas|adoquines|"
        r"tintas\s+flexogr[aá]ficas|refrigeraci[oó]n|hvac|telecomunicaciones|fibra\s+[oó]ptica|"
        r"instalador\s+de\s+(?:cables|equipos)|trabajando\s+en\s+alturas)\b",
        re.IGNORECASE,
    ),
    "logistica_almacen": re.compile(
        r"\b(?:almac[eé]n|almacenista|inventario|bodega|montacargas?|montaguista|"
        r"picking|armado\s+de\s+pedidos|despacho|log[ií]stica|ch[oó]fer|repartidor|mensajero|delivery)\b",
        re.IGNORECASE,
    ),
    "marketing_diseno": re.compile(
        r"\b(?:social\s+media|community\s+manager|redes\s+sociales|marketing\s+digital|"
        r"dise[nñ]o\s+gr[aá]fico|dise[nñ]ador(?:a)?|content\s+creator|creador\s+de\s+contenido|"
        r"publicidad|edici[oó]n\s+de\s+video)\b",
        re.IGNORECASE,
    ),
    "salud": re.compile(
        r"\b(?:m[eé]dic[ao]|medicina|enfermer[oa]|enfermer[ií]a|farmac[eé]utic[ao]|farmacia|"
        r"odont[oó]log[oa]|cosmiatra|cl[ií]nica|nutrici[oó]n)\b",
        re.IGNORECASE,
    ),
    "administracion_oficina": re.compile(
        r"\b(?:asistente\s+administrativ[ao]|secretari[ao]|auxiliar\s+administrativ[ao]|"
        r"activos\s+fijos|gesti[oó]n\s+documental|archivo\s+y\s+digitaci[oó]n|"
        r"gerente\s+de\s+(?:sucursal|tienda)|encargad[oa]\s+de\s+tienda|coordinador\s+(?:corporativo|operativo))\b",
        re.IGNORECASE,
    ),
    "educacion_academico": re.compile(
        r"\b(?:docente|profesor(?:a)?|maestr[oa]\s+de\s+escuela|registro\s+acad[eé]mico|"
        r"gesti[oó]n\s+estudiantil|pedagog[ií]a)\b",
        re.IGNORECASE,
    ),
    "seguridad_vigilancia": re.compile(
        r"\b(?:seguridad\s+(?:privada|de\s+tienda|nocturno|f[ií]sica|industrial|patrimonial)|vigilante|sereno|guardia)\b",
        re.IGNORECASE,
    ),
    "legal": re.compile(
        r"\b(?:abogad[ao]|derecho|jur[ií]dic[ao]|notar[ií]a|paralegal)\b",
        re.IGNORECASE,
    ),
}

_PATRON_TITULO_TI = re.compile(r"\b(?:ti|tic|software|inform[aá]tic[ao])\b", re.IGNORECASE)

_PROVINCIAS_INTERIOR_RD = (
    "nagua", "punta cana", "bavaro", "bávaro", "higuey", "higüey", "samana", "samaná",
    "barahona", "puerto plata", "la romana", "pedernales", "montecristi", "dajabon", "dajabón",
    "azua", "san juan", "elias pina", "elías piña", "constanza", "jarabacoa", "las terrenas",
)

_PATRON_PREGUNTA_INFORMATIVA = re.compile(
    r"^[¿¡\s]*(?:c[oó]mo|d[oó]nde|cu[aá]ndo|por\s+qu[eé]|qu[eé]|cu[aá]l(?:es)?|puedo|debo|ser[aá]|vale\s+la\s+pena|requisitos\s+para)\b",
    re.IGNORECASE,
)

_PATRON_ACCION_AUTO = re.compile(
    r"\b(?:automat[ií]z(?:ar(?:me|te|se|los?|las?)?|ame|ate|alos|alas|ando|a|o|e|es|en)|mand(?:a|e|ar|ame)\s+a\s+automatizar|"
    r"post[uú]l(?:a|ame|ate|ar|arte|arse|arme|e|es|en)|"
    r"apl[ií]c(?:a|ame|ar|arse|arme|arte|ate)|apliqu[eé](?:s|n)?|"
    r"env[ií](?:a|ame|ar)\s+(?:mi\s+|los\s+)?(?:cv|curr[ií]culum\w*|postulaci[oó]n\w*))\b",
    re.IGNORECASE,
)

_PATRON_OBJETO_LOTE = re.compile(
    r"\b(?:vacantes?|empleos?|ofertas?|trabajos?|puestos?|las\s+mejores|mejores\s+opciones|"
    r"por\s+m[ií]|autom[aá]ticamente|autom[aá]tico|mis\s+(?:cv|cvs|curr[ií]culum\w*)|curr[ií]culum\w*|cvs?|"
    r"en\s+lote|simult[aá]ne\w*|todas)\b",
    re.IGNORECASE,
)

_PATRON_ALCANCE_TODOS = re.compile(
    r"\b(?:para\s+todos|todos\s+(?:los\s+|mis\s+)?(?:cv|cvs|curr[ií]culum\w*)|todos|ambos|cualquiera\s+de\s+los|en\s+conjunto|repart[aei]\w*)\b",
    re.IGNORECASE,
)

_PATRON_ALCANCE_UNO = re.compile(
    r"\b(?:para\s+uno|uno\s+solo|solo\s+uno|un\s+solo|solamente\s+uno|[uú]nico|solo\s+(?:con\s+)?el|solo\s+para)\b",
    re.IGNORECASE,
)

_PATRON_MODO_PRUEBA = re.compile(
    r"\b(?:modo\s+prueba|sin\s+enviar|pre[\s\-]?env[ií]o|solo\s+vista\s+previa|dry[\s\-]?run|no\s+env[ií]es)\b",
    re.IGNORECASE,
)


def _norm(texto: Any) -> str:
    s = unicodedata.normalize("NFD", str(texto or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


def _limpiar_html(texto: Any) -> str:
    s = re.sub(r"<[^>]+>", " ", str(texto or ""))
    return re.sub(r"\s+", " ", s).strip()


def _tokens_texto(texto: Any, incluir_genericos: bool = False) -> Set[str]:
    excluidos = _STOPWORDS_CV if incluir_genericos else (_STOPWORDS_CV | _PREFIJOS_CARGO_GENERICOS | _AMBIGUOS_SIN_CONTEXTO)
    return {
        t
        for t in re.findall(r"[a-z0-9]{3,}", _norm(texto))
        if t not in excluidos and not t.isdigit()
    }


def _extraer_frases_cargo(texto: Any) -> Set[str]:
    """Extrae bigramas significativos de cargos/títulos para evitar falsos positivos por palabras sueltas."""
    txt = _norm(texto)
    tokens = [
        t for t in re.findall(r"[a-z0-9]{2,}", txt)
        if t not in {"de", "del", "en", "la", "el", "los", "las", "para", "con", "por", "una", "uno", "y", "o", "en"}
    ]
    frases: Set[str] = set()
    for i in range(len(tokens) - 1):
        a, b = tokens[i], tokens[i + 1]
        if len(a) >= 2 and len(b) >= 2 and (a not in _STOPWORDS_CV or b not in _STOPWORDS_CV):
            frases.add(f"{a} {b}")
    return frases


def _inferir_dominios_texto(texto_norm: str, es_titulo: bool = False) -> Set[str]:
    if not texto_norm:
        return set()
    doms = {dom for dom, pat in _DOMINIOS_OCUPACIONALES.items() if pat.search(texto_norm)}
    if es_titulo and _PATRON_TITULO_TI.search(texto_norm):
        doms.add("software_ti")
    return doms


def _inferir_dominios_cv(cv: Dict[str, Any]) -> Set[str]:
    """Determina las áreas ocupacionales del CV priorizando profesión, experiencia y estudios sobre habilidades blandas."""
    datos = cv.get("datos") or {}
    core_txt = " ".join([
        str(cv.get("profesion") or datos.get("profesionTitulo") or ""),
        " ".join(str(ex.get("puesto") if isinstance(ex, dict) else ex) for ex in (datos.get("experiencia") or [])[:4]),
        " ".join(str(ed.get("titulo") if isinstance(ed, dict) else ed) for ed in (datos.get("educacion") or [])[:3]),
    ])
    dominios = _inferir_dominios_texto(_norm(core_txt), es_titulo=True)
    # Incorporar habilidades puramente técnicas sin dejar que habilidades blandas cambien el rubro
    habs_txt = _norm(" ".join(str(h) for h in (datos.get("habilidades") or [])[:20]))
    if habs_txt:
        dominios_habs = _inferir_dominios_texto(habs_txt) - {"servicio_cliente", "ventas_comercial", "logistica_almacen", "administracion_oficina", "compras_abastecimiento"}
        dominios |= dominios_habs
    return dominios


def _inferir_dominios_vacante(puesto_norm: str, desc_norm: str) -> Set[str]:
    """Infiere el dominio real de la vacante dando prioridad estricta al título del puesto."""
    doms_puesto = _inferir_dominios_texto(puesto_norm, es_titulo=True)
    if doms_puesto:
        return doms_puesto
    return _inferir_dominios_texto(desc_norm[:280])


def historial_espera_respuesta_alcance_cv(messages: Optional[List[Dict[str, Any]]]) -> bool:
    """Indica si el último mensaje del asistente preguntó por alcance multi-CV."""
    if not messages:
        return False
    for msg in reversed(messages):
        if msg.get("role") == "assistant":
            cont = str(msg.get("content") or "")
            return (
                _MARCADOR_PREGUNTA_ALCANCE in cont
                or ("todos tus currículums" in cont.lower() and "uno solo" in cont.lower())
            )
    return False


def detectar_intencion_automatizacion_chat(
    texto_usuario: str,
    messages: Optional[List[Dict[str, Any]]] = None,
    accion_chat: Optional[str] = None,
) -> bool:
    """Determina si el turno actual corresponde a automatizar vacantes o responder su alcance."""
    if accion_chat in ("ejecutar_automatizacion", "confirmar_alcance_cv"):
        return True

    txt = (texto_usuario or "").strip()
    if not txt:
        return False

    if historial_espera_respuesta_alcance_cv(messages):
        if re.match(r"^(?:no\b|cancel\w*|olvid\w*|dejal[oa]|ningun\w*)", _norm(txt)):
            return False
        if _PATRON_ALCANCE_TODOS.search(txt) or _PATRON_ALCANCE_UNO.search(txt):
            return True
        if len(txt.split()) <= 8 and not txt.endswith("?"):
            return True

    if _PATRON_PREGUNTA_INFORMATIVA.search(txt) and not re.search(r"\bautomat[ií]z(?:a|ame|ar)\b", _norm(txt)):
        return False

    # Consultas de filtrado por atributos ("vacantes automatizables", "que se puedan automatizar") son BÚSQUEDAS, no órdenes de postular
    low = _norm(txt)
    if re.search(
        r"\b(?:automatizables?|auto[\s\-]?aplicables?|auto[\s\-]?postulables?|"
        r"(?:que\s+)?(?:se\s+)?pued(?:a|an|e|en)\s+automatizar(?:se)?|"
        r"permit(?:a|an|e|en)\s+(?:automatizar|la\s+automatizacion)|"
        r"disponibles?\s+para\s+automatizar|apt[ao]s?\s+para\s+automatizar|list[ao]s?\s+para\s+automatizar)\b",
        low,
    ) and not re.search(
        r"\b(?:automat[ií]z(?:ame|ate|a|o|e|es|en|alos|alas)\b|mand(?:a|e|ar|ame)\s+a\s+automatizar|"
        r"postul(?:a|ame|ate|ar|arme|arte|e|es|en)|aplic(?:a|ame|ar|arme|arte|ate)|aplique(?:s|n)?|"
        r"envia(?:me|r)?\s+(?:mi|los)\s+(?:cv|curriculum))\b",
        low,
    ):
        return False

    tiene_accion = bool(_PATRON_ACCION_AUTO.search(txt))
    if not tiene_accion:
        return False

    # Evitar capturar preguntas puntuales sobre una vacante abierta sin alcance multi-vacante ni verbo explícito de automatizar
    if "automatiz" in low or "en lote" in low or "simultane" in low:
        return True
    if _PATRON_OBJETO_LOTE.search(txt):
        return True
    if re.search(r"\b(?:1|2|3|4|5|6|7|8|9|10|varias|mejores)\b", low):
        return True
    return False


def extraer_cantidad_solicitada(texto: str) -> Tuple[int, bool]:
    """Extrae cuántas vacantes pidió el usuario y si excedía el límite máximo de 5."""
    txt = _norm(texto)
    m = re.search(r"\b(\d{1,2})\s*(?:vacantes?|empleos?|ofertas?|puestos?|trabajos?|postulacion\w*)?\b", txt)
    if m:
        num = int(m.group(1))
        if num <= 0:
            return MAX_VACANTES_LOTE_CHAT, False
        if num > MAX_VACANTES_LOTE_CHAT:
            return MAX_VACANTES_LOTE_CHAT, True
        return num, False
    return MAX_VACANTES_LOTE_CHAT, False


def _extraer_tema_busqueda(texto: str) -> str:
    """Extrae palabras de área/ciudad opcionales dadas por el usuario fuera de verbos de comando."""
    limpio = _norm(texto)
    quitar = (
        r"\b(?:por favor|quiero que|puedes|podrias|necesito que|ayudame a|busca y|buscar y|"
        r"automatiz[aeo]\w*|postul[aeo]\w*|aplic[aeo]\w*|manda\w*|envi[aeo]\w*|vacantes?|empleos?|"
        r"ofertas?|trabajos?|puestos?|mejores?|adapt\w*|encaj\w*|afines?|automatic\w*|por si mismo|"
        r"simultane\w*|limite|maximo|para todos|todos los|todos mis|uno solo|solo uno|curriculums?|cvs?|"
        r"modo\s+prueba|sin\s+enviar|pre[\s\-]?env[ií]o|solo\s+vista\s+previa|\d+)\b"
    )
    limpio = re.sub(quitar, " ", limpio)
    tokens = [t for t in limpio.split() if len(t) >= 3 and t not in _STOPWORDS_CV]
    return " ".join(tokens[:6]).strip()


def _detectar_cv_nombrado(texto: str, cvs: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Identifica si el usuario nombró explícitamente uno de sus CVs en el mensaje."""
    txt_norm = _norm(texto)
    if not txt_norm or not cvs:
        return None
    if re.search(r"\b(?:el\s+)?principal\b", txt_norm):
        return next((c for c in cvs if c.get("principal") is True), None) or cvs[0]

    mejor_cv = None
    mejor_hits = 0
    for cv in cvs:
        datos = cv.get("datos") or {}
        etiquetas = " ".join([
            str(cv.get("nombre") or ""),
            str(cv.get("profesion") or datos.get("profesionTitulo") or ""),
        ])
        tokens_cv = {t for t in _tokens_texto(etiquetas) if len(t) >= 4}
        hits = sum(1 for t in tokens_cv if t in txt_norm)
        if hits > mejor_hits:
            mejor_hits = hits
            mejor_cv = cv
    return mejor_cv if mejor_hits > 0 else None


def _resolver_alcance_multi_cv(
    texto_usuario: str,
    cvs: List[Dict[str, Any]],
    cv_id_selector: Optional[str],
    alcance_cv_param: Optional[str],
    cv_objetivo_id_param: Optional[str],
    messages: Optional[List[Dict[str, Any]]],
) -> Tuple[str, List[Dict[str, Any]], str]:
    """
    Resuelve `(estado_alcance, target_cvs, nombre_modo)`:
    - `'ok'` -> listo para buscar y automatizar.
    - `'preguntar_todos_o_uno'` -> se debe preguntar al usuario antes de automatizar.
    - `'preguntar_cual_cv'` -> el usuario dijo 'uno solo' con varios CVs sin especificar cuál.
    """
    cv_sel_limpio = str(cv_id_selector or "").strip()
    cv_obj_limpio = str(cv_objetivo_id_param or "").strip()

    # 1. Selección explícita vía parámetro UI o selector `#IA-chat-cv-select`
    if cv_obj_limpio and cv_obj_limpio.lower() not in ("automatico", "auto"):
        cv_match = next((c for c in cvs if str(c.get("id")) == cv_obj_limpio), None)
        if cv_match:
            return "ok", [cv_match], "cv_especifico"

    if alcance_cv_param == "todos":
        return "ok", cvs, "todos_los_cvs"

    if cv_sel_limpio and cv_sel_limpio.lower() not in ("automatico", "auto"):
        cv_match = next((c for c in cvs if str(c.get("id")) == cv_sel_limpio), None)
        if cv_match:
            return "ok", [cv_match], "cv_especifico"

    # 2. Un único CV guardado
    if len(cvs) == 1:
        return "ok", cvs, "cv_unico"

    # 3. Opción 'Automático' con múltiples CVs: revisar si el usuario ya respondió en este turno o en el prompt
    ctx_texto = texto_usuario
    if _PATRON_ALCANCE_TODOS.search(ctx_texto):
        return "ok", cvs, "todos_los_cvs"

    cv_nombrado = _detectar_cv_nombrado(ctx_texto, cvs)
    if cv_nombrado and (_PATRON_ALCANCE_UNO.search(ctx_texto) or historial_espera_respuesta_alcance_cv(messages) or "solo" in _norm(ctx_texto)):
        return "ok", [cv_nombrado], "cv_especifico"

    if _PATRON_ALCANCE_UNO.search(ctx_texto):
        return "preguntar_cual_cv", cvs, "esperando_cv"

    return "preguntar_todos_o_uno", cvs, "esperando_alcance"


def _construir_query_cv(cv: Dict[str, Any], tema_extra: str = "") -> str:
    """Construye consulta semántica compacta centrada en el rol, experiencia, educación y habilidades técnicas del CV."""
    datos = cv.get("datos") or {}
    habs_filtradas: List[str] = []
    for h in (datos.get("habilidades") or [])[:12]:
        hs = str(h or "").strip()
        if not hs:
            continue
        hn = _norm(hs)
        if any(noise in hn for noise in _HABILIDADES_SUAVES_NOISE):
            continue
        habs_filtradas.append(hs)

    partes = [
        str(cv.get("profesion") or datos.get("profesionTitulo") or "").strip(),
        " ".join(str(ex.get("puesto") if isinstance(ex, dict) else ex).strip() for ex in (datos.get("experiencia") or [])[:3]),
        " ".join(str(ed.get("titulo") if isinstance(ed, dict) else ed).strip() for ed in (datos.get("educacion") or [])[:2]),
        " ".join(habs_filtradas[:6]),
        tema_extra,
    ]
    limpio = re.sub(r"[•|/]+", " ", " ".join(p for p in partes if p))
    return re.sub(r"\s+", " ", limpio).strip() or str(cv.get("nombre") or "empleo")


def _extraer_tokens_cv(cv: Dict[str, Any]) -> Tuple[Set[str], Set[str], Set[str]]:
    """Retorna `(tokens_core, tokens_todos, frases_core)` con señales ocupacionales específicas del CV."""
    datos = cv.get("datos") or {}
    core_txt = " ".join([
        str(cv.get("profesion") or datos.get("profesionTitulo") or ""),
        " ".join(str(ex.get("puesto") if isinstance(ex, dict) else ex) for ex in (datos.get("experiencia") or [])[:3]),
        " ".join(str(ed.get("titulo") if isinstance(ed, dict) else ed) for ed in (datos.get("educacion") or [])[:3]),
    ])
    habs_validas = [
        str(h) for h in (datos.get("habilidades") or [])[:25]
        if not any(noise in _norm(h) for noise in _HABILIDADES_SUAVES_NOISE)
    ]
    exp_desc = " ".join(
        str(ex.get("descripcion") or "")[:300]
        for ex in (datos.get("experiencia") or [])[:3]
        if isinstance(ex, dict)
    )
    tokens_core = _tokens_texto(core_txt, incluir_genericos=False)
    tokens_todos = tokens_core | _tokens_texto(f"{' '.join(habs_validas)} {datos.get('resumen') or ''} {exp_desc}", incluir_genericos=False)
    frases_core = _extraer_frases_cargo(core_txt)
    return tokens_core, tokens_todos, frases_core


def _normalizar_payload_vacante(
    raw_payload: Dict[str, Any],
    point_id: Any = None,
    match_json: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Construye estructura `{id, payload}` compatible con el frontend (`Vacantes_screen` / `Map`)."""
    p = dict(raw_payload or {})
    mj = match_json or {}
    id_of = str(p.get("id_oferta") or mj.get("id_oferta") or point_id or "").strip()
    url_of = str(p.get("url_oferta") or p.get("URL") or mj.get("url_oferta") or "").strip()
    url_post = str(p.get("url_postular") or mj.get("url_postular") or (mj.get("detalles") or {}).get("url_postular_portal") or "").strip()
    puesto = str(p.get("Puesto") or p.get("puesto") or mj.get("puesto") or "Puesto disponible").strip()
    empresa = str(p.get("Nombre_Empresa") or p.get("nombre_empresa") or p.get("empresa") or mj.get("empresa") or "Empresa Confidencial").strip()
    portal_nom = resolver_nombre_portal_vacante(url_of, url_post, str(p.get("portal") or mj.get("portal") or ""))

    payload_norm = {
        **p,
        "id_oferta": id_of,
        "Puesto": puesto,
        "Nombre_Empresa": empresa,
        "Modalidad": p.get("Modalidad") or p.get("modalidad") or mj.get("modalidad") or "Presencial",
        "Ubicacion": p.get("Ubicacion") or p.get("ubicacion") or mj.get("ubicacion") or "República Dominicana",
        "Sueldo": p.get("Sueldo_Texto") or p.get("Sueldo") or mj.get("formato_sueldo") or "A convenir",
        "Sueldo_Texto": p.get("Sueldo_Texto") or p.get("Sueldo") or mj.get("formato_sueldo") or "A convenir",
        "Horario": p.get("Horario") or p.get("horario") or mj.get("formato_horario") or "Tiempo Completo",
        "Descripcion": p.get("Descripcion") or p.get("descripcion") or mj.get("descripcion") or "",
        "URL": url_of,
        "url_oferta": url_of,
        "url_postular": url_post,
        "portal": portal_nom,
        "disponible_automatizacion": True,
        "requiere_cedula": detectar_plataforma_url(url_of, url_post, portal_nom) in ("empleateya", "empleosnet"),
    }
    return {"id": id_of or point_id or puesto, "payload": payload_norm}


def _match_automatizable(payload: Dict[str, Any], point_id: Any = None) -> Optional[Dict[str, Any]]:
    """Valida si la vacante pertenece a un portal o canal con automatización segura habilitada."""
    url_of = str(payload.get("url_oferta") or payload.get("URL") or "").strip()
    url_post = str(payload.get("url_postular") or "").strip()
    portal = str(payload.get("portal") or "").strip()
    email_pl = str(payload.get("email") or "").strip()
    puesto = str(payload.get("Puesto") or payload.get("puesto") or "").strip()
    empresa = str(payload.get("Nombre_Empresa") or payload.get("empresa") or "").strip()

    match_json = pav.resolver_vacante_desde_json(
        id_oferta=payload.get("id_oferta") or point_id,
        url_vacante=url_of or url_post,
        puesto=puesto,
        empresa=empresa,
        plataforma=portal,
    )
    if match_json:
        u_m = str(match_json.get("url_oferta") or url_of).strip()
        up_m = str(match_json.get("url_postular") or ((match_json.get("detalles") or {}).get("url_postular_portal")) or url_post).strip()
        em_m = str(match_json.get("email") or email_pl).strip()
        ok_m, _ = es_oferta_automatizable(u_m, up_m, str(match_json.get("portal") or portal), em_m)
        return match_json if ok_m else None

    ok_pl, _ = es_oferta_automatizable(url_of, url_post, portal, email_pl)
    if ok_pl and (url_of or url_post).startswith(("http://", "https://")):
        return {
            "id_oferta": payload.get("id_oferta") or "",
            "puesto": puesto,
            "empresa": empresa,
            "url_oferta": url_of or url_post,
            "url_postular": url_post or url_of,
            "portal": resolver_nombre_portal_vacante(url_of, url_post, portal),
        }
    return None


def evaluar_afinidad_cv_vacante(
    score_qdrant: float,
    cv: Dict[str, Any],
    payload: Dict[str, Any],
    tema_extra: str = "",
) -> Dict[str, Any]:
    """
    Evalúa compatibilidad real entre un CV y una vacante combinando dominio ocupacional,
    frases exactas de cargo, habilidades técnicas específicas y similitud semántica vectorial.
    """
    tokens_core, tokens_todos, frases_core = _extraer_tokens_cv(cv)
    puesto_raw = str(payload.get("Puesto") or payload.get("puesto") or "")
    req_raw = payload.get("Requisitos") or payload.get("requisitos") or ""
    req_txt = " ".join(str(r) for r in req_raw[:10]) if isinstance(req_raw, list) else str(req_raw)
    desc_raw = _limpiar_html(payload.get("Descripcion") or payload.get("descripcion") or "")
    desc_full = f"{desc_raw} {_limpiar_html(req_txt)}".strip()

    puesto_n = _norm(puesto_raw)
    desc_n = _norm(desc_full)

    puesto_tok = _tokens_texto(puesto_raw, incluir_genericos=False)
    desc_tok = _tokens_texto(desc_full, incluir_genericos=False)
    frases_puesto = _extraer_frases_cargo(puesto_raw)
    frases_desc = _extraer_frases_cargo(desc_full[:900])

    doms_cv = _inferir_dominios_cv(cv)
    doms_tema = _inferir_dominios_texto(_norm(tema_extra)) if tema_extra else set()
    doms_permitidos = doms_cv | doms_tema
    doms_vac = _inferir_dominios_vacante(puesto_n, desc_n)

    mismo_dominio = bool(doms_permitidos and doms_vac and (doms_permitidos & doms_vac))
    conflicto_dominio = bool(doms_permitidos and doms_vac and not mismo_dominio)

    hits_frases_puesto = len(frases_core & frases_puesto)
    hits_frases_desc = len(frases_core & frases_desc)
    hits_core_puesto = len(tokens_core & puesto_tok)
    hits_todos_puesto = len(tokens_todos & puesto_tok)
    hits_desc = len(tokens_todos & desc_tok)
    hits_especificos = hits_frases_puesto + hits_core_puesto + hits_todos_puesto + hits_desc

    hits_tema = len(_tokens_texto(tema_extra, incluir_genericos=False) & (puesto_tok | desc_tok)) if tema_extra else 0

    base_vec = float(score_qdrant or 0.0)
    boost_dominio = 0.22 if mismo_dominio else 0.0
    boost_titulo = min(0.30, hits_frases_puesto * 0.16 + hits_core_puesto * 0.13 + max(0, hits_todos_puesto - hits_core_puesto) * 0.07)
    boost_desc = min(0.16, hits_frases_desc * 0.06 + hits_desc * 0.03)
    boost_tema = 0.10 if hits_tema > 0 else 0.0

    score_total = round(max(0.0, min(0.99, base_vec + boost_dominio + boost_titulo + boost_desc + boost_tema)), 4)

    # Regla estricta de compatibilidad: descarta rubros incompatibles y ruido vectorial sin respaldo
    if conflicto_dominio:
        compatible = False
    elif mismo_dominio:
        compatible = base_vec >= 0.30 or hits_frases_puesto >= 1 or (hits_core_puesto + hits_todos_puesto) >= 1
    else:
        compatible = (
            (hits_frases_puesto >= 1 and base_vec >= 0.30)
            or (hits_core_puesto >= 1 and base_vec >= 0.36)
            or (hits_especificos >= 2 and base_vec >= 0.38)
            or (base_vec >= 0.50 and hits_especificos >= 1)
        )
        if tema_extra and hits_tema >= 1 and base_vec >= 0.34:
            compatible = True

    coincidencias = sorted((tokens_todos & (puesto_tok | desc_tok)))[:4]
    if coincidencias:
        motivo = f"Afinidad directa en {', '.join(coincidencias)}"
    elif mismo_dominio:
        motivo = f"Misma área profesional que {cv.get('profesion') or cv.get('nombre') or 'tu CV'}"
    else:
        motivo = f"Afinidad semántica con {cv.get('profesion') or cv.get('nombre') or 'tu CV'}"

    return {
        "score": score_total,
        "afinidad_pct": min(99, max(0, round(score_total * 100))),
        "compatible": compatible,
        "mismo_dominio": mismo_dominio,
        "conflicto_dominio": conflicto_dominio,
        "hits_especificos": hits_especificos,
        "base_vec": base_vec,
        "motivo": motivo,
    }


def _calcular_afinidad_cv_vacante(
    score_qdrant: float,
    cv: Dict[str, Any],
    payload: Dict[str, Any],
    tema_extra: str = "",
) -> Tuple[float, str]:
    """Combina similitud semántica + coincidencia real de cargo/habilidades (compatible con chat_busqueda)."""
    ev = evaluar_afinidad_cv_vacante(score_qdrant, cv, payload, tema_extra=tema_extra)
    return ev["score"], ev["motivo"]


def buscar_qdrant_para_cv(
    cv: Dict[str, Any],
    tema_extra: str = "",
    limite: int = 90,
) -> List[Any]:
    """
    Consulta Qdrant usando el embedding limpio del perfil profesional del CV sin
    activar expansiones de palabras blandas ('atención al cliente' -> 'ventas').
    """
    from qdrant_client.http.models import Filter

    query_cv = _construir_query_cv(cv, tema_extra=tema_extra)
    query_filter = None
    if tema_extra:
        filtros, _ = extraer_filtros_desde_texto(tema_extra, {})
        conds = FieldCondition_Dinamico(filtros)
        if conds:
            query_filter = Filter(must=conds)

    try:
        vec = generar_embedding_consulta(query_cv)
        res = qdrant_cliente.query_points(
            collection_name="vacantes_prueba",
            query=vec,
            query_filter=query_filter,
            with_payload=True,
            score_threshold=0.28,
            limit=limite,
        )
        return list(getattr(res, "points", []) or [])
    except Exception:
        return []


def _cumple_restricciones_usuario(
    usuario_doc: Optional[Dict[str, Any]],
    payload: Dict[str, Any],
    tema_extra: str = "",
) -> Tuple[bool, str]:
    """Verifica requisitos duros del perfil del usuario antes de intentar postular."""
    if not usuario_doc:
        return True, ""

    req_raw = payload.get("Requisitos") or payload.get("requisitos") or ""
    req_txt = " ".join(str(r) for r in req_raw) if isinstance(req_raw, list) else str(req_raw)
    desc_txt = _limpiar_html(payload.get("Descripcion") or payload.get("descripcion") or "")
    puesto_txt = str(payload.get("Puesto") or payload.get("puesto") or "")
    ubic_txt = str(payload.get("Ubicacion") or payload.get("ubicacion") or "")
    mod_txt = _norm(payload.get("Modalidad") or payload.get("modalidad") or "")

    blob_n = _norm(f"{puesto_txt} {req_txt} {desc_txt}")
    tema_n = _norm(tema_extra)

    lic_usr = _norm(usuario_doc.get("licencia_conducir") or "")
    sin_licencia = (not lic_usr) or lic_usr in ("no", "ninguna", "no tengo", "n/a")
    m_lic = re.search(
        r"\b(?:licencia\s+de\s+conducir(?:\s+(?:al\s+d[ií]a|vigente|requerida|indispensable|cat\w*))?|"
        r"poseer\s+licencia\s+de\s+conducir)\b",
        blob_n,
    )
    if sin_licencia and m_lic:
        contexto_prev = blob_n[max(0, m_lic.start() - 35):m_lic.start()]
        if not re.search(r"\b(?:deseable|preferible|opcional|plus|se\s+valora|valoramos)\b", contexto_prev):
            return False, "requiere licencia de conducir"

    if usuario_doc.get("vehiculo_propio") is False and re.search(
        r"\b(?:veh[ií]culo\s+propio\s+(?:requerido|indispensable)|motor\s+propio|poseer\s+motor)\b",
        blob_n,
    ):
        return False, "requiere vehículo propio"

    if usuario_doc.get("puede_viajar_interior") is False and "remoto" not in mod_txt:
        if re.search(r"\bdisponibilidad\s+para\s+viajar\s+al\s+interior\b", blob_n):
            return False, "requiere viajar al interior"
        prov_usr = _norm(f"{usuario_doc.get('provincia') or ''} {usuario_doc.get('ciudad') or ''}")
        en_santo_domingo = ("santo domingo" in prov_usr) or ("distrito nacional" in prov_usr)
        if en_santo_domingo:
            titulo_ubic_n = _norm(f"{puesto_txt} {ubic_txt}")
            for prov in _PROVINCIAS_INTERIOR_RD:
                prov_n = _norm(prov)
                if re.search(rf"\b{re.escape(prov_n)}\b", titulo_ubic_n) and prov_n not in tema_n:
                    return False, f"ubicación presencial en {prov}"

    return True, ""


def buscar_candidatas_para_cv(
    cv: Dict[str, Any],
    usuario_id: str,
    usuario_doc: Optional[Dict[str, Any]],
    active_keys: Set[str],
    tema_extra: str = "",
    limite_pool: int = 18,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """
    Busca en Qdrant (y respaldo JSON verificado) vacantes automatizables genuinamente compatibles
    con el currículum, descartando rubros ajenos y requisitos que el usuario no cumple.
    """
    conteo_omitidas = {
        "ya_postuladas_o_bloqueadas": 0,
        "ya_no_existen": 0,
        "en_curso": 0,
        "falta_cedula_empleateya": 0,
        "requisitos_no_cumplidos": 0,
        "incompatibles": 0,
    }
    puntos = buscar_qdrant_para_cv(cv, tema_extra=tema_extra, limite=90)

    usr = usuario_doc or {}
    tiene_doc = bool(usr.get("tiene_numero_documento"))
    ya_ey = bool(
        (usr.get("plataformas_registradas") or {}).get("empleateya")
        or ((usr.get("plataformas_cuentas") or {}).get("empleateya") or {}).get("registrada")
    )
    ya_ct = bool(
        (usr.get("plataformas_registradas") or {}).get("computrabajo")
        or ((usr.get("plataformas_cuentas") or {}).get("computrabajo") or {}).get("registrada")
    )

    candidatas: List[Dict[str, Any]] = []
    vistas_keys: Set[str] = set()

    def _evaluar_punto(payload_in: Dict[str, Any], point_id: Any, base_score: float):
        match_json = _match_automatizable(payload_in, point_id=point_id)
        if not match_json:
            return
        vac_norm = _normalizar_payload_vacante(payload_in, point_id=point_id, match_json=match_json)
        pl = vac_norm["payload"]

        # Primero validar afinidad y dominio real antes de contabilizar omitidas
        ev = evaluar_afinidad_cv_vacante(base_score, cv, pl, tema_extra=tema_extra)
        if not ev["compatible"]:
            conteo_omitidas["incompatibles"] += 1
            return

        url_of = pl["url_oferta"]
        url_post = pl["url_postular"]
        portal_nom = pl["portal"]
        plat = detectar_plataforma_url(url_of, url_post, portal_nom)

        vac_key = resolver_vacante_key(
            id_oferta=pl["id_oferta"],
            url_oferta=url_of,
            url_postular=url_post,
            puesto=pl["Puesto"],
            empresa=pl["Nombre_Empresa"],
            nombre_portal=portal_nom,
        )
        if vac_key in vistas_keys:
            return

        if plat == "empleateya" and not ya_ey and not tiene_doc:
            conteo_omitidas["falta_cedula_empleateya"] += 1
            vistas_keys.add(vac_key)
            return

        cumple_req, _ = _cumple_restricciones_usuario(usuario_doc, pl, tema_extra=tema_extra)
        if not cumple_req:
            conteo_omitidas["requisitos_no_cumplidos"] += 1
            vistas_keys.add(vac_key)
            return

        if vac_key in active_keys:
            conteo_omitidas["en_curso"] += 1
            vistas_keys.add(vac_key)
            return

        est_bd = db_consultar_estado_vacante_usuario(
            usuario_id=usuario_id,
            id_oferta=pl["id_oferta"],
            url_oferta=url_of,
            url_postular=url_post,
            puesto=pl["Puesto"],
            empresa=pl["Nombre_Empresa"],
            nombre_portal=portal_nom,
        )
        if est_bd.get("bloqueada"):
            if est_bd.get("no_existe"):
                conteo_omitidas["ya_no_existen"] += 1
            else:
                conteo_omitidas["ya_postuladas_o_bloqueadas"] += 1
            vistas_keys.add(vac_key)
            return

        vistas_keys.add(vac_key)
        score_total = ev["score"]
        # Priorizar portales sin bloqueo reCAPTCHA inicial cuando Computrabajo aún no está activado
        if plat == "computrabajo" and not ya_ct:
            score_total = max(0.05, score_total - 0.18)

        candidatas.append({
            "vacante_key": vac_key,
            "id_oferta": pl["id_oferta"],
            "puesto": pl["Puesto"],
            "empresa": pl["Nombre_Empresa"],
            "url_oferta": url_of,
            "url_postular": url_post,
            "plataforma": plat,
            "nombre_portal": portal_nom,
            "cv_id": str(cv.get("id") or ""),
            "cv_nombre": str(cv.get("nombre") or cv.get("profesion") or "Currículum"),
            "score": score_total,
            "det_score": score_total,
            "mismo_dominio": ev["mismo_dominio"],
            "hits_especificos": ev["hits_especificos"],
            "afinidad_pct": min(99, max(0, round(score_total * 100))),
            "motivo": ev["motivo"],
            "vacante_obj": vac_norm,
        })

    for p in puntos[:75]:
        _evaluar_punto(getattr(p, "payload", {}) or {}, getattr(p, "id", None), float(getattr(p, "score", 0.0) or 0.0))

    # Respaldo sobre catálogos locales únicamente cuando cumplan coincidencia real con el cargo/área del CV
    if len(candidatas) < 6:
        tokens_core, _, frases_core = _extraer_tokens_cv(cv)
        doms_cv = _inferir_dominios_cv(cv)
        for ruta_cat in pav.CATALOGOS_VACANTES_DEFAULT:
            if not os.path.exists(ruta_cat):
                continue
            for item in pav.cargar_vacantes_json(ruta_cat):
                puesto_it = str(item.get("puesto") or "")
                desc_it = _limpiar_html(item.get("resumen_corto") or item.get("descripcion") or "")
                tok_puesto = _tokens_texto(puesto_it, incluir_genericos=False)
                hits_tok = len(tokens_core & tok_puesto)
                hits_frase = len(frases_core & _extraer_frases_cargo(puesto_it))
                dom_hit = bool(doms_cv & _inferir_dominios_vacante(_norm(puesto_it), _norm(desc_it)))
                if hits_frase > 0 or hits_tok > 0 or dom_hit:
                    base_j = min(0.55, 0.34 + hits_frase * 0.12 + hits_tok * 0.08)
                    _evaluar_punto(item, item.get("id_oferta"), base_j)
                if len(candidatas) >= limite_pool * 2:
                    break

    candidatas.sort(key=lambda x: x["score"], reverse=True)
    return candidatas[:limite_pool], conteo_omitidas


async def _validar_candidatas_con_llm(
    cv: Dict[str, Any],
    candidatas: List[Dict[str, Any]],
    tema_extra: str = "",
) -> List[Dict[str, Any]]:
    """
    Usa el LLM local para auditar el lote de candidatas preseleccionadas y aprobar solo vacantes
    genuinamente compatibles con el perfil del CV. Si el LLM falla, aplica un filtro estricto.
    """
    if not candidatas:
        return []

    evaluar = candidatas[:12]
    datos = cv.get("datos") or {}
    profesion = str(cv.get("profesion") or datos.get("profesionTitulo") or cv.get("nombre") or "General")
    exp_txt = "; ".join(
        f"{ex.get('puesto', '')}" + (f" en {ex.get('empresa', '')}" if isinstance(ex, dict) and ex.get("empresa") else "")
        if isinstance(ex, dict) else str(ex)
        for ex in (datos.get("experiencia") or [])[:3]
        if ex
    )
    edu_txt = "; ".join(
        str(ed.get("titulo") if isinstance(ed, dict) else ed)
        for ed in (datos.get("educacion") or [])[:2]
        if ed
    )
    habs_txt = ", ".join(str(h) for h in (datos.get("habilidades") or [])[:12] if str(h).strip())

    lineas_vac = []
    for idx, cand in enumerate(evaluar):
        pl = (cand.get("vacante_obj") or {}).get("payload") or {}
        req_raw = pl.get("Requisitos") or pl.get("requisitos") or ""
        req_str = ", ".join(str(r) for r in req_raw[:5]) if isinstance(req_raw, list) else str(req_raw)
        desc_str = _limpiar_html(pl.get("Descripcion") or "")[:360]
        ubic_str = pl.get("Ubicacion") or ""
        lineas_vac.append(
            f"{idx}: {cand.get('puesto')} | {cand.get('empresa')} | {ubic_str} | "
            f"Desc: {desc_str}" + (f" | Req: {req_str[:140]}" if req_str else "")
        )

    nota_tema = f"\nPreferencia indicada por el usuario en el chat: {tema_extra}" if tema_extra else ""
    prompt_eval = (
        "Actúa como reclutador técnico estricto y evalúa si cada vacante es realmente compatible con el currículum del candidato para enviar una postulación.\n"
        "REGLAS OBLIGATORIAS:\n"
        "- Responde ÚNICAMENTE un arreglo JSON válido: [{\"i\": 0, \"compatible\": true/false, \"score\": 0-100, \"razon\": \"max 12 palabras\"}].\n"
        "- Basa tu evaluación EXCLUSIVAMENTE en los datos dentro de <CANDIDATO_CV>. NUNCA atribuyas al candidato estudios, carreras o requisitos leídos en la vacante.\n"
        "- SÍ aprueba (compatible=true, score>=75) cargos equivalentes o afines dentro de la misma profesión y habilidades (ejemplo: 'Desarrollador Full-Stack / Soporte TI / Sistemas' SÍ encaja con 'Analista de Servicios TIC', 'Auxiliar de TI', 'Soporte Técnico', 'Programador'; 'Bartender' SÍ encaja con 'Camarería y Bartender' o 'Mixólogo').\n"
        "- Rechaza (compatible=false, score<=25) cualquier puesto de un sector u oficio distinto al CV, aunque comparta palabras sueltas (ejemplo: mecánico automotriz vs soporte TI; compras/almacén/calidad/seguridad vs TI/Bartender; dibujante CAD vs programación; instalador de cables/antenas en campo vs programador; ventas inmobiliarias vs bartender).\n"
        f"{nota_tema}\n\n"
        f"<CANDIDATO_CV nombre=\"{cv.get('nombre') or profesion}\">\n"
        f"- Profesión: {profesion}\n"
        f"- Experiencia: {exp_txt or 'No especificada'}\n"
        f"- Educación: {edu_txt or 'No especificada'}\n"
        f"- Habilidades principales: {habs_txt or 'No especificadas'}\n"
        "</CANDIDATO_CV>\n\n"
        "<VACANTES>\n"
        + "\n".join(lineas_vac)
        + "\n</VACANTES>"
    )

    try:
        client = ollama.AsyncClient(host=OLLAMA_HOST, timeout=25.0)
        res = await client.chat(
            model=DEFAULT_MODEL,
            messages=[{"role": "user", "content": prompt_eval}],
            think=False,
            options={"temperature": 0.0},
            stream=False,
        )
        msg = res.get("message", {}) if isinstance(res, dict) else getattr(res, "message", {})
        raw = getattr(msg, "content", None) or (msg.get("content") if isinstance(msg, dict) else "") or ""
        limpio = clean_think_tags(raw)
        limpio = re.sub(r"^```(?:json)?\s*|\s*```$", "", limpio.strip(), flags=re.IGNORECASE | re.DOTALL)
        m_arr = re.search(r"\[[\s\S]*\]", limpio)
        parsed = json.loads(m_arr.group(0) if m_arr else limpio)
        if not isinstance(parsed, list):
            raise ValueError("Respuesta JSON de compatibilidad no es lista")

        mapa_veredictos: Dict[int, Dict[str, Any]] = {}
        for item in parsed:
            if isinstance(item, dict) and "i" in item:
                mapa_veredictos[int(item["i"])] = item

        aprobadas: List[Dict[str, Any]] = []
        for idx, cand in enumerate(evaluar):
            ver = mapa_veredictos.get(idx)
            if not ver:
                continue
            llm_ok = bool(ver.get("compatible"))
            try:
                llm_score = float(ver.get("score") or 0)
            except (TypeError, ValueError):
                llm_score = 0.0
            if not llm_ok or llm_score < 60.0:
                continue
            det_s = float(cand.get("det_score") or cand.get("score") or 0.0)
            blended = round(min(0.99, 0.40 * det_s + 0.60 * (llm_score / 100.0)), 4)
            actualizada = dict(cand)
            actualizada["score"] = blended
            actualizada["afinidad_pct"] = min(99, max(60, round(blended * 100)))
            razon = str(ver.get("razon") or "").strip()
            if razon:
                actualizada["motivo"] = razon
            aprobadas.append(actualizada)

        aprobadas.sort(key=lambda x: x["score"], reverse=True)
        return aprobadas
    except Exception:
        # Respaldo determinista estricto si el modelo local no está disponible
        return [
            c for c in evaluar
            if (c.get("mismo_dominio") or int(c.get("hits_especificos") or 0) >= 2)
            and float(c.get("score") or 0.0) >= 0.52
        ]


def repartir_vacantes_por_curriculums(
    cvs: List[Dict[str, Any]],
    candidatas_por_cv: Dict[str, List[Dict[str, Any]]],
    limite: int = MAX_VACANTES_LOTE_CHAT,
) -> List[Dict[str, Any]]:
    """
    Distribuye hasta `limite` (máx. 5) vacantes únicas entre los CVs participantes:
    - Si hay 1 CV, toma sus mejores `limite` vacantes.
    - Si hay varios CVs, garantiza 1 mejor vacante por CV participante (en orden de afinidad)
      y reparte los cupos restantes según las vacantes de mayor puntaje entre todos los CVs.
    """
    cap = max(1, min(int(limite or MAX_VACANTES_LOTE_CHAT), MAX_VACANTES_LOTE_CHAT))
    if not cvs:
        return []

    if len(cvs) == 1:
        cid = str(cvs[0].get("id") or "")
        return list((candidatas_por_cv.get(cid) or [])[:cap])

    listas_limpias: Dict[str, List[Dict[str, Any]]] = {
        str(cv.get("id") or ""): list(candidatas_por_cv.get(str(cv.get("id") or "")) or [])
        for cv in cvs
    }

    seleccionadas: List[Dict[str, Any]] = []
    usadas_keys: Set[str] = set()
    por_cv: Dict[str, int] = {cid: 0 for cid in listas_limpias}

    # Ordenar CVs por la mejor afinidad encontrada para priorizar cobertura si hay > 5 CVs
    cvs_ordenados = sorted(
        list(listas_limpias.keys()),
        key=lambda cid: listas_limpias[cid][0]["score"] if listas_limpias[cid] else -1.0,
        reverse=True,
    )

    # Ronda 1: asignar al menos 1 vacante fuerte a cada CV con resultados relevantes
    for cid in cvs_ordenados:
        if len(seleccionadas) >= cap:
            break
        for cand in listas_limpias[cid]:
            if cand["vacante_key"] not in usadas_keys:
                usadas_keys.add(cand["vacante_key"])
                seleccionadas.append(cand)
                por_cv[cid] += 1
                break

    # Ronda 2: repartir los cupos restantes hasta `cap` favoreciendo las mejores vacantes globales
    while len(seleccionadas) < cap:
        mejor_cand = None
        mejor_cid = ""
        mejor_puntaje = -999.0

        for cid, lista in listas_limpias.items():
            for cand in lista:
                if cand["vacante_key"] in usadas_keys:
                    continue
                # Leve balanceo para evitar monopolio absoluto si otro CV también tiene vacantes fuertes
                puntaje_bal = cand["score"] - (0.05 * por_cv.get(cid, 0))
                if puntaje_bal > mejor_puntaje:
                    mejor_puntaje = puntaje_bal
                    mejor_cand = cand
                    mejor_cid = cid
                break  # Solo evaluamos el siguiente mejor candidato aún libre de este CV

        if not mejor_cand:
            break
        usadas_keys.add(mejor_cand["vacante_key"])
        seleccionadas.append(mejor_cand)
        por_cv[mejor_cid] = por_cv.get(mejor_cid, 0) + 1

    return seleccionadas


def formatear_resumen_distribucion(seleccionadas: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Agrupa conteos `{cv_id, cv_nombre, cantidad}` manteniendo orden de aparición."""
    conteo: Dict[str, Dict[str, Any]] = {}
    for item in seleccionadas:
        cid = str(item.get("cv_id") or "")
        if cid not in conteo:
            conteo[cid] = {
                "cv_id": cid,
                "cv_nombre": item.get("cv_nombre") or "Currículum",
                "cantidad": 0,
            }
        conteo[cid]["cantidad"] += 1
    return list(conteo.values())


async def planificar_automatizacion_chat(
    usuario_id: Optional[str],
    texto_usuario: str,
    cv_id: Optional[str] = None,
    alcance_cv: Optional[str] = None,
    cv_objetivo_id: Optional[str] = None,
    messages: Optional[List[Dict[str, Any]]] = None,
    active_keys: Optional[Set[str]] = None,
    cantidad_forzada: Optional[int] = None,
    jobs_memoria_dict: Optional[Dict[str, Any]] = None,
    usar_llm: bool = True,
) -> Dict[str, Any]:
    """
    Prepara la respuesta o el plan de lote (máx. 5 vacantes) desde el Chat IA.
    """
    uid = str(usuario_id or "").strip()
    if not uid or uid == "default_user":
        return {
            "status": "requiere_login",
            "mensaje": "Para buscar vacantes según tu currículum y automatizar postulaciones, primero debes iniciar sesión o registrarte en la plataforma.",
            "auto_apply_action": {"tipo": "requiere_login"},
        }

    usuario_doc = db_obtener_usuario_por_id(uid)
    if not usuario_doc:
        return {
            "status": "requiere_login",
            "mensaje": "No encontré tu perfil de usuario activo. Por favor vuelve a iniciar sesión e inténtalo nuevamente.",
            "auto_apply_action": {"tipo": "requiere_login"},
        }

    correo_vac = (usuario_doc.get("correo_vacantes") or "").strip().lower()
    if not correo_vac:
        return {
            "status": "requiere_correo",
            "mensaje": "Antes de automatizar postulaciones desde el chat, debes conectar tu **correo para vacantes** en la sección **Permisos / Correo**.",
            "auto_apply_action": {"tipo": "requiere_correo"},
        }

    cvs = db_list_curriculums(uid) or []
    if not cvs:
        return {
            "status": "sin_curriculums",
            "mensaje": "Aún no tienes currículums guardados. Crea o sube al menos un currículum en la sección **Curriculum** para que pueda elegir las mejores vacantes para ti.",
            "auto_apply_action": {"tipo": "sin_curriculums"},
        }

    estado_alcance, target_cvs, _ = _resolver_alcance_multi_cv(
        texto_usuario=texto_usuario,
        cvs=cvs,
        cv_id_selector=cv_id,
        alcance_cv_param=alcance_cv,
        cv_objetivo_id_param=cv_objetivo_id,
        messages=messages,
    )

    cvs_resumen = [
        {
            "id": str(c.get("id") or ""),
            "nombre": str(c.get("nombre") or c.get("profesion") or f"Currículum {i + 1}"),
            "profesion": str(c.get("profesion") or (c.get("datos") or {}).get("profesionTitulo") or ""),
            "principal": bool(c.get("principal")),
        }
        for i, c in enumerate(cvs)
    ]

    if estado_alcance == "preguntar_todos_o_uno":
        lista_txt = "\n".join(
            f"- **{c['nombre']}**" + (f" ({c['profesion']})" if c["profesion"] else "") + (" ★" if c["principal"] else "")
            for c in cvs_resumen
        )
        mensaje = (
            f"Tienes **{len(cvs_resumen)} currículums** guardados y el selector está en **Automático**:\n\n"
            f"{lista_txt}\n\n"
            "¿Prefieres buscar y automatizar para **todos tus currículums** (repartiendo hasta 5 vacantes según cuáles encajen mejor) o prefieres hacerlo para **uno solo**?"
        )
        return {
            "status": "preguntar_alcance_cv",
            "mensaje": mensaje,
            "auto_apply_action": {
                "tipo": "preguntar_alcance_cv",
                "cvs": cvs_resumen,
                "consulta_original": texto_usuario,
            },
        }

    if estado_alcance == "preguntar_cual_cv":
        lista_txt = "\n".join(f"- **{c['nombre']}**" for c in cvs_resumen)
        mensaje = (
            "¿Con cuál de tus currículums quieres que busque y automatice las vacantes (hasta 5)?\n\n"
            f"{lista_txt}"
        )
        return {
            "status": "preguntar_alcance_cv",
            "mensaje": mensaje,
            "auto_apply_action": {
                "tipo": "preguntar_alcance_cv",
                "solo_elegir_uno": True,
                "cvs": cvs_resumen,
                "consulta_original": texto_usuario,
            },
        }

    cuota_actual = db_obtener_cuota_chat_usuario(
        uid,
        jobs_memoria_dict=jobs_memoria_dict,
        limite=MAX_VACANTES_LOTE_CHAT,
    )
    restantes = int(cuota_actual.get("restantes", MAX_VACANTES_LOTE_CHAT))
    if restantes <= 0:
        err_txt = (
            f" ({cuota_actual.get('errores')} intento(s) con error no consumieron cupo)"
            if cuota_actual.get("errores")
            else ""
        )
        return {
            "status": "limite_alcanzado",
            "mensaje": (
                f"Ya alcanzaste el límite de **{cuota_actual.get('usadas')}/{MAX_VACANTES_LOTE_CHAT}** vacantes "
                f"para automatizar desde el chat de IA{err_txt}. Espera a que terminen o vuelve mañana para reiniciar el cupo."
            ),
            "auto_apply_action": {"tipo": "limite_alcanzado", "cuota": cuota_actual},
        }

    limite_solicitado, recortado = (
        (max(1, min(int(cantidad_forzada), MAX_VACANTES_LOTE_CHAT)), int(cantidad_forzada) > MAX_VACANTES_LOTE_CHAT)
        if cantidad_forzada is not None
        else extraer_cantidad_solicitada(texto_usuario)
    )
    recortado_por_cuota = limite_solicitado > restantes
    limite = min(limite_solicitado, restantes)
    tema_extra = _extraer_tema_busqueda(texto_usuario)
    modo_prueba = bool(_PATRON_MODO_PRUEBA.search(texto_usuario or ""))
    keys_activas = set(active_keys or set())

    busquedas = await asyncio.gather(
        *(
            asyncio.to_thread(
                buscar_candidatas_para_cv,
                cv=cv,
                usuario_id=uid,
                usuario_doc=usuario_doc,
                active_keys=keys_activas,
                tema_extra=tema_extra,
            )
            for cv in target_cvs
        )
    )
    candidatas_por_cv: Dict[str, List[Dict[str, Any]]] = {}
    omitidas_totales = {
        "ya_postuladas_o_bloqueadas": 0,
        "ya_no_existen": 0,
        "en_curso": 0,
        "falta_cedula_empleateya": 0,
        "requisitos_no_cumplidos": 0,
        "incompatibles": 0,
    }
    for cv, (cands, omitidas) in zip(target_cvs, busquedas):
        cid = str(cv.get("id") or "")
        candidatas_por_cv[cid] = cands
        for k, v in omitidas.items():
            omitidas_totales[k] = omitidas_totales.get(k, 0) + int(v)

    # Auditoría semántica con LLM local para asegurar afinidad real entre el CV y cada vacante candidata
    if usar_llm:
        cids_con_cands = [cv for cv in target_cvs if candidatas_por_cv.get(str(cv.get("id") or ""))]
        if cids_con_cands:
            auditadas = await asyncio.gather(
                *(
                    _validar_candidatas_con_llm(
                        cv=cv,
                        candidatas=candidatas_por_cv[str(cv.get("id") or "")],
                        tema_extra=tema_extra,
                    )
                    for cv in cids_con_cands
                )
            )
            for cv, cands_ok in zip(cids_con_cands, auditadas):
                cid = str(cv.get("id") or "")
                descartadas_llm = max(0, len(candidatas_por_cv[cid]) - len(cands_ok))
                omitidas_totales["incompatibles"] += descartadas_llm
                candidatas_por_cv[cid] = cands_ok

    # Verificar en vivo (con caché y sin saturar Chiripas) las candidatas mejor rankeadas antes de repartir cupos
    top_por_validar: Dict[str, Dict[str, Any]] = {}
    for cands in candidatas_por_cv.values():
        for cand in cands[:8]:
            vkey_c = cand.get("vacante_key") or ""
            if vkey_c and vkey_c not in top_por_validar:
                top_por_validar[vkey_c] = cand

    if top_por_validar:
        sem_val = asyncio.Semaphore(5)

        async def _check_cand(cand_item: Dict[str, Any]) -> Tuple[str, bool]:
            async with sem_val:
                res_v = await verificar_existencia_vacante_en_portal(
                    id_oferta=cand_item.get("id_oferta"),
                    url_oferta=cand_item.get("url_oferta") or "",
                    url_postular=cand_item.get("url_postular") or "",
                    puesto=cand_item.get("puesto") or "",
                    empresa=cand_item.get("empresa") or "",
                    nombre_portal=cand_item.get("nombre_portal") or "",
                    usuario_id=uid,
                    forzar=False,
                    en_lote_pasivo=True,
                )
            return str(cand_item.get("vacante_key") or ""), bool(res_v.get("no_existe"))

        checks_v = await asyncio.gather(*(_check_cand(c) for c in top_por_validar.values()))
        keys_inexistentes = {k for k, dead in checks_v if dead and k}
        if keys_inexistentes:
            omitidas_totales["ya_no_existen"] += len(keys_inexistentes)
            for cid, lista_c in list(candidatas_por_cv.items()):
                candidatas_por_cv[cid] = [c for c in lista_c if c.get("vacante_key") not in keys_inexistentes]

    seleccionadas = repartir_vacantes_por_curriculums(target_cvs, candidatas_por_cv, limite=limite)
    if not seleccionadas:
        partes_aviso = []
        if omitidas_totales["ya_no_existen"]:
            partes_aviso.append(f"{omitidas_totales['ya_no_existen']} ya no existen en su portal")
        if omitidas_totales["ya_postuladas_o_bloqueadas"]:
            partes_aviso.append(f"{omitidas_totales['ya_postuladas_o_bloqueadas']} ya postulada(s) o bloqueada(s)")
        if omitidas_totales["en_curso"]:
            partes_aviso.append(f"{omitidas_totales['en_curso']} ya automatizándose ahora mismo")
        if omitidas_totales["falta_cedula_empleateya"]:
            partes_aviso.append("algunas requieren completar tu cédula en Empléate Ya")
        if omitidas_totales["requisitos_no_cumplidos"]:
            partes_aviso.append(f"{omitidas_totales['requisitos_no_cumplidos']} exigen requisitos no cumplidos en tu perfil (ej. licencia o viaje al interior)")
        if omitidas_totales["incompatibles"]:
            partes_aviso.append("se descartaron vacantes de otras áreas sin relación real con tu currículum")
        extra_msg = f" ({', '.join(partes_aviso)})" if partes_aviso else ""
        return {
            "status": "sin_vacantes",
            "mensaje": f"No encontré nuevas vacantes automatizables realmente compatibles con tu currículum en este momento{extra_msg}.",
            "auto_apply_action": {"tipo": "sin_vacantes", "omitidas": omitidas_totales},
        }

    return {
        "status": "listo",
        "usuario_id": uid,
        "correo_vacantes": correo_vac,
        "enviar": not modo_prueba,
        "limite": limite,
        "recortado_por_limite": recortado,
        "recortado_por_cuota": recortado_por_cuota,
        "cuota_previa": cuota_actual,
        "alcance": "todos" if len(target_cvs) > 1 else "uno",
        "distribucion": formatear_resumen_distribucion(seleccionadas),
        "seleccionadas": seleccionadas,
    }
