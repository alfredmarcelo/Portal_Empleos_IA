import os
import re
import logging
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from pymongo import ASCENDING, DESCENDING, ReturnDocument

from curriculums_db import get_mongo_client
from usuarios_db import db_registrar_vacante_aplicada

logger = logging.getLogger("PostulacionesDB")

POSTULACIONES_DB_NAME = os.getenv("MONGO_POSTULACIONES_DB_NAME", "Postulaciones_App")
POSTULADAS_COLLECTION_NAME = "Vacantes_Postuladas"
BLOQUEADAS_COLLECTION_NAME = "Vacantes_Bloqueadas"
INEXISTENTES_COLLECTION_NAME = "Vacantes_Inexistentes"
CHAT_CUOTA_COLLECTION_NAME = "Chat_Automatizacion_Cuota"
_INEXISTENTES_INDEX_LISTO = False
_CHAT_CUOTA_INDEX_LISTO = False
MAX_VACANTES_CHAT_LIMITE = 5
MAX_INTENTOS_FALLIDOS = 2
# Desactivado temporalmente para permitir reintentar vacantes fallidas o imposibles
# sin borrar su historial en MongoDB (cambiar default a "true" o definir env var para reactivar).
BLOQUEAR_FALLOS_E_IMPOSIBLES = os.getenv("BLOQUEAR_FALLOS_E_IMPOSIBLES", "false").strip().lower() in (
    "1",
    "true",
    "yes",
    "si",
    "on",
)

router = APIRouter(prefix="/api/postulaciones", tags=["Postulaciones MongoDB"])


def get_postulaciones_db():
    """Retorna la base de datos de postulaciones y bloqueos en MongoDB (`Postulaciones_App`)."""
    client = get_mongo_client()
    return client[POSTULACIONES_DB_NAME]


def init_postulaciones_db():
    """Inicializa las colecciones `Vacantes_Postuladas` y `Vacantes_Bloqueadas` con sus índices."""
    db = get_postulaciones_db()
    coll_post = db[POSTULADAS_COLLECTION_NAME]
    coll_bloq = db[BLOQUEADAS_COLLECTION_NAME]

    coll_post.create_index([("usuario_id", ASCENDING), ("vacante_key", ASCENDING)], unique=True)
    coll_post.create_index([("usuario_id", ASCENDING), ("updated_at", DESCENDING)])

    coll_bloq.create_index([("usuario_id", ASCENDING), ("vacante_key", ASCENDING)], unique=True)
    coll_bloq.create_index([("usuario_id", ASCENDING), ("updated_at", DESCENDING)])
    return coll_post, coll_bloq


_PORTALES_INFO = (
    ("empleateya", "Empléate Ya", ("empleate", "mt.gob.do", "rdtrabaja", "/#/empleo/")),
    ("chiripas", "Chiripas", ("chiripas.com", "chiripas")),
    ("computrabajo", "Computrabajo", ("computrabajo.com", "computrabajo")),
    ("aldaba", "Aldaba", ("aldaba.com", "aldaba")),
    ("tuempleord", "Tu Empleo RD", ("tuempleord.do", "tuempleord", "tu empleo")),
    ("empleosnet", "Empleos.Net RD", ("empleos.net", "empleosnet")),
    ("enlacelaboral", "Enlace Laboral RD", ("enlacelaboralrd.com", "enlace laboral", "enlacelaboral")),
    ("toptrabajos", "TopTrabajos RD", ("toptrabajos.com", "toptrabajos")),
    ("curriculumdo", "Curriculum.do", ("curriculum.do", "curriculumdo")),
    ("losclasificadosrd", "Los Clasificados RD", ("losclasificadosrd.com", "los clasificados rd", "losclasificadosrd")),
    ("talentosrd", "TalentosRD", ("talentosrd.com", "talentosrd")),
    ("relomote", "ReLomote", ("relomote.com", "relomote")),
    ("aworkado", "Aworkado", ("aworkado.co", "aworkado")),
    ("kickstartremote", "Kickstart Remote", ("kickstartremote.com", "kickstart remote", "kickstartremote")),
    ("wellfound", "Wellfound", ("wellfound.com", "wellfound")),
    ("buscojobs", "Buscojobs RD", ("buscojobs.com.do", "buscojobs")),
    ("vacantesrd", "VacantesRD", ("vacantesrd.com", "vacantesrd")),
    ("corotos", "Corotos", ("corotos.com.do", "corotos")),
    ("remotejobslat", "RemoteJobs.lat", ("remotejobs.lat", "remotejobslat")),
    ("remotejobify", "RemoteJobify", ("remotejobify.app", "remotejobify")),
    ("weremoto", "WeRemoto", ("weremoto.com", "weremoto")),
    ("remotojob", "RemotoJob", ("remotojob.com", "remotojob")),
    ("dailyremote", "DailyRemote", ("dailyremote.com", "dailyremote")),
    ("himalayas", "Himalayas", ("himalayas.app", "himalayas")),
    ("getonbrd", "GetOnBrd", ("getonbrd.com", "getonbrd")),
    ("jobicy", "Jobicy", ("jobicy.com", "jobicy")),
    ("weworkremotely", "WeWorkRemotely", ("weworkremotely.com", "weworkremotely")),
    ("workingnomads", "WorkingNomads", ("workingnomads.com", "workingnomads")),
    ("remotive", "Remotive", ("remotive.com", "remotive")),
    ("remoteok", "RemoteOK", ("remoteok.com", "remoteok")),
    ("breezy", "BreezyHR", ("breezy.hr", "breezyhr")),
    ("teamtailor", "Teamtailor", ("teamtailor.com", "teamtailor")),
    ("greenhouse", "Greenhouse", ("greenhouse.io", "greenhouse")),
    ("ashby", "Ashby", ("ashbyhq.com", "ashby")),
)
_PORTAL_DISPLAY_MAP = {slug: nom for slug, nom, _ in _PORTALES_INFO}
PORTALES_CON_PREFIJO_ID = frozenset({
    "empleateya", "chiripas", "computrabajo", "aldaba", "tuempleord",
    "empleosnet", "enlacelaboral", "toptrabajos", "curriculumdo",
    "losclasificadosrd", "aworkado", "kickstartremote", "wellfound",
    "breezy", "teamtailor", "ashby",
})
PORTALES_SIEMPRE_AUTOMATIZABLES = frozenset({
    "trabajosdiarios", "empleateya", "chiripas", "computrabajo", "aldaba",
    "tuempleord", "empleosnet", "enlacelaboral", "toptrabajos", "curriculumdo",
    "breezy", "teamtailor",
})
PORTALES_BLOQUEADOS_CAPTCHA_O_PAGO = frozenset({
    "buscojobs", "corotos", "relomote", "remotojob", "vacantesrd", "talentosrd",
    "greenhouse", "ashby", "getonbrd",
})


def es_oferta_automatizable(
    url_oferta: str = "",
    url_postular: str = "",
    nombre_portal: str = "",
    email: str = "",
) -> Tuple[bool, str]:
    """
    Fuente única de verdad sobre si una vacante es automatizable sin evadir CAPTCHA, WAF o pago.
    Retorna `(True, canal_slug)` o `(False, motivo_slug)`.
    """
    u_of = str(url_oferta or "").strip()
    u_post = str(url_postular or "").strip()
    blob_urls = f"{u_of} {u_post}".lower()

    # Destinos ATS directos sin CAPTCHA tienen prioridad sobre agregadores (RemoteJobify, Aworkado, etc.)
    if "breezy.hr" in blob_urls:
        return True, "breezy"
    if "teamtailor.com" in blob_urls:
        return True, "teamtailor"

    # Destino directo por correo electrónico válido
    em = str(email or "").strip()
    if "mailto:" in u_post.lower() or ("@" in em and "no especificado" not in em.lower()):
        return True, "correo_directo"
    if "@" in u_post and " " not in u_post and "." in u_post.split("@", 1)[-1]:
        return True, "correo_directo"

    plat = detectar_plataforma_url(u_of, u_post, nombre_portal)
    if plat == "tuempleord" and "tuempleord.do" in blob_urls:
        return True, "tuempleord"
    if plat in PORTALES_SIEMPRE_AUTOMATIZABLES:
        return True, plat
    return False, plat or "no_soportado"


def detectar_plataforma_url(url_oferta: str = "", url_postular: str = "", nombre_portal: str = "") -> str:
    """Identifica el slug canónico del portal origen sin colisionar entre plataformas RD o remotas."""
    portal_raw = (nombre_portal or "").strip().lower()
    for slug, _nom, tokens in _PORTALES_INFO:
        if any(t in portal_raw for t in tokens):
            return slug
    for u in (url_oferta or "", url_postular or ""):
        low = str(u or "").strip().lower()
        for slug, _nom, tokens in _PORTALES_INFO:
            if any(t in low for t in tokens):
                return slug
        if "trabajosdiarios.com" in low:
            return "trabajosdiarios"
    return "trabajosdiarios"


def resolver_nombre_portal_vacante(
    url_oferta: str = "",
    url_postular: str = "",
    nombre_portal: str = "",
) -> str:
    plat = detectar_plataforma_url(url_oferta, url_postular, nombre_portal)
    if plat in _PORTAL_DISPLAY_MAP:
        return _PORTAL_DISPLAY_MAP[plat]
    return (nombre_portal or "").strip() or "TrabajosDiarios"


def extraer_id_numerico_vacante(
    id_oferta: Any = None,
    url_oferta: str = "",
    url_postular: str = "",
) -> str:
    """Extrae el ID de la vacante desde ID o URLs de TrabajosDiarios, Empléate Ya, Chiripas, Computrabajo o Aldaba."""
    for u in (url_oferta or "", url_postular or ""):
        s = str(u or "")
        s_low = s.lower()
        m_ey = re.search(r"[?&#]id=(\d+)", s)
        if m_ey and ("empleateya" in s_low or "mt.gob.do" in s_low or "#/empleo" in s_low):
            return m_ey.group(1)
        m_ch = re.search(r"/empleo/[^?#]+/(\d+)(?:[/?#]|$)", s)
        if m_ch and "chiripas.com" in s_low:
            return m_ch.group(1)
        if "computrabajo.com" in s_low:
            m_ct_oi = re.search(r"[?&#]oi=([A-Fa-f0-9]{16,40})\b", s)
            if m_ct_oi:
                return m_ct_oi.group(1).upper()
            m_ct_slug = re.search(r"-([A-Fa-f0-9]{20,40})(?:[?#]|$)", s)
            if m_ct_slug:
                return m_ct_slug.group(1).upper()
        m_al = re.search(r"[?&#]oferta=(\d+)", s, re.IGNORECASE)
        if m_al and "aldaba.com" in s_low:
            return m_al.group(1)
        m_bj = re.search(r"-ID-(\d+)(?:[/?#]|$)", s, re.IGNORECASE)
        if m_bj and "buscojobs.com" in s_low:
            return m_bj.group(1)
        m_rjl = re.search(r"/job-offers/(\d+)(?:-|[/?#]|$)", s)
        if m_rjl and "remotejobs.lat" in s_low:
            return m_rjl.group(1)
        m_cor = re.search(r"/anuncio/[^?#]+-([a-z0-9]{5,12})(?:[?#]|$)", s_low)
        if m_cor and "corotos.com" in s_low:
            return m_cor.group(1)
        m_vrd = re.search(r"/vacantes/[^?#]+-([a-z0-9]{4,10})(?:[/?#]|$)", s_low)
        if m_vrd and "vacantesrd.com" in s_low:
            return m_vrd.group(1)
        m_dr = re.search(r"/remote-job/[^?#]+-(\d+)(?:[/?#]|$)", s_low)
        if m_dr and "dailyremote.com" in s_low:
            return m_dr.group(1)
        m_rjf = re.search(r"/jobs/([0-9a-fA-F-]{32,36})(?:[/?#]|$)", s_low)
        if m_rjf and "remotejobify.app" in s_low:
            return m_rjf.group(1)
        m_en = re.search(r"(?:/puesto/|IdNumPuesto=)(\d+)", s, re.IGNORECASE)
        if m_en and "empleos.net" in s_low:
            return m_en.group(1)
        m_el = re.search(r"/vacantes/([0-9a-fA-F-]{32,36})(?:[/?#]|$)", s)
        if m_el and "enlacelaboralrd.com" in s_low:
            return m_el.group(1)
        m_tt = re.search(r"/do/empleos/[^?#]+-([A-Za-z0-9]{6,16})(?:[/?#]|$)", s)
        if m_tt and "toptrabajos.com" in s_low:
            return m_tt.group(1)
        m_cur = re.search(r"/empleos/[^?#]+-([A-Za-z0-9]{5,12})(?:[/?#]|$)", s)
        if m_cur and "curriculum.do" in s_low:
            return m_cur.group(1)
        m_bz = re.search(r"/p/([A-Za-z0-9]{8,20})(?:-|/|#|\?|$)", s)
        if m_bz and "breezy.hr" in s_low:
            return m_bz.group(1)
        m_tm = re.search(r"/jobs/(\d+)(?:-|/|#|\?|$)", s)
        if m_tm and "teamtailor.com" in s_low:
            return m_tm.group(1)
        m = re.search(r"/(?:trabajo|candidatos)(?:/postular)?/(\d+)", s)
        if m:
            return m.group(1)
    id_str = str(id_oferta or "").strip()
    if id_str and id_str.lower() not in ("none", "null", "undefined"):
        return id_str
    return ""


def _normalizar_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    if "#/" in raw or "/#/" in raw:
        return raw.rstrip("/")
    return raw.split("#", 1)[0].rstrip("/")


def resolver_vacante_key(
    id_oferta: Any = None,
    url_oferta: str = "",
    url_postular: str = "",
    puesto: str = "",
    empresa: str = "",
    nombre_portal: str = "",
) -> str:
    """Construye una clave canónica y estable por vacante para deduplicación."""
    plat = detectar_plataforma_url(url_oferta, url_postular, nombre_portal)
    pref = f"{plat}:" if plat != "trabajosdiarios" else ""
    id_norm = extraer_id_numerico_vacante(id_oferta=id_oferta, url_oferta=url_oferta, url_postular=url_postular)
    if id_norm:
        if ":" in id_norm:
            p_tag, p_id = id_norm.split(":", 1)
            return f"{p_tag}:id:{p_id}"
        return f"{pref}id:{id_norm}"

    url_norm = _normalizar_url(url_oferta or url_postular)
    if url_norm:
        return f"url:{url_norm.lower()}"

    texto = f"{puesto or ''}_{empresa or ''}".strip().lower()
    slug = re.sub(r"[^a-z0-9_-]+", "_", texto).strip("_") or "sin_id"
    return f"{pref}titulo:{slug[:120]}"


def _serializar_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    res = dict(doc)
    if "_id" in res:
        res["_id"] = str(res["_id"])
    return res


def _normalizar_estado_seguimiento(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if val in ("aprobada", "aprobado", "con_respuesta", "aceptada", "aceptado"):
        return "aprobada"
    if val in ("rechazada", "rechazado", "descartada", "descartado", "retirada", "retirado"):
        return "rechazada"
    return "sin_respuesta"


def _norm_txt(texto: Any) -> str:
    s = unicodedata.normalize("NFD", str(texto or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


_MARCADORES_TEXTO_NO_EXISTE = (
    "ya cerro",
    "ya no existe",
    "ya no esta disponible",
    "ya no acepta aplicaciones",
    "ya no acepta solicitudes",
    "ha expirado",
    "oferta expirada",
    "vacante expirada",
    "expiro",
    "ha caducado",
    "oferta caducada",
    "oferta cerrada",
    "vacante cerrada",
    "proceso cerrado",
    "plazo cerrado",
    "solicitudes cerradas",
    "se encuentra cerrada",
    "oferta finalizada",
    "aviso finalizado",
    "empleo finalizado",
    "fue eliminada",
    "oferta eliminada",
    "empleo no encontrado",
    "oferta no encontrada",
    "no se encontro la oferta",
    "pagina no encontrada",
    "404 pagina no encontrada",
    "http 404",
    "http 410",
    "redirigio a https://do.trabajosdiarios.com/ofertas-trabajo",
    "inactiva en empleate ya",
    "vencio en empleate ya",
    "cubrio todas sus plazas",
)


def db_es_texto_vacante_inexistente(texto: Any) -> bool:
    """Detecta mensajes inequívocos de vacante eliminada, cerrada o expirada en su portal."""
    low = _norm_txt(texto)
    if not low:
        return False
    return any(m in low for m in _MARCADORES_TEXTO_NO_EXISTE)


def get_inexistentes_collection():
    """Retorna la colección global `Vacantes_Inexistentes` e inicializa sus índices una sola vez."""
    global _INEXISTENTES_INDEX_LISTO
    db = get_postulaciones_db()
    coll_inex = db[INEXISTENTES_COLLECTION_NAME]
    if not _INEXISTENTES_INDEX_LISTO:
        coll_inex.create_index([("vacante_key", ASCENDING)], unique=True)
        coll_inex.create_index([("updated_at", DESCENDING)])
        coll_inex.create_index([("nombre_portal", ASCENDING), ("id_oferta", ASCENDING)])
        _INEXISTENTES_INDEX_LISTO = True
        try:
            coll_bloq = db[BLOQUEADAS_COLLECTION_NAME]
            for b in coll_bloq.find({"imposible": True}):
                err_b = str(b.get("ultimo_error") or b.get("motivo_bloqueo") or "")
                if db_es_texto_vacante_inexistente(err_b):
                    vkey = b.get("vacante_key") or ""
                    if not vkey:
                        continue
                    ahora_mig = datetime.now(timezone.utc).isoformat()
                    coll_inex.update_one(
                        {"vacante_key": vkey},
                        {
                            "$set": {
                                "vacante_key": vkey,
                                "id_oferta": b.get("id_oferta") or "",
                                "url_oferta": b.get("url_oferta") or "",
                                "url_postular": b.get("url_postular") or "",
                                "puesto": b.get("puesto") or "",
                                "empresa": b.get("empresa") or "",
                                "nombre_portal": b.get("nombre_portal") or "TrabajosDiarios",
                                "motivo": err_b[:400],
                                "origen": "migracion_bloqueadas",
                                "activa": True,
                                "updated_at": b.get("updated_at") or ahora_mig,
                            },
                            "$setOnInsert": {"created_at": b.get("created_at") or ahora_mig},
                        },
                        upsert=True,
                    )
        except Exception as exc:
            logger.debug("Migración inicial de vacantes inexistentes omitida: %s", exc)
    return coll_inex


def _construir_criterios_vacante(
    vacante_key: str,
    id_oferta: str,
    url_norm: str,
    nombre_portal: str = "",
) -> List[Dict[str, Any]]:
    plat = detectar_plataforma_url(url_norm, "", nombre_portal)
    criterios: List[Dict[str, Any]] = [{"vacante_key": vacante_key}]
    if id_oferta and plat in PORTALES_CON_PREFIJO_ID and plat in _PORTAL_DISPLAY_MAP:
        criterios.append({"id_oferta": id_oferta, "nombre_portal": _PORTAL_DISPLAY_MAP[plat]})
    elif id_oferta:
        criterios.append({"id_oferta": id_oferta, "nombre_portal": {"$nin": [_PORTAL_DISPLAY_MAP[p] for p in PORTALES_CON_PREFIJO_ID if p in _PORTAL_DISPLAY_MAP]}})
    if url_norm:
        criterios.append({"url_oferta": url_norm})
    return criterios


def _buscar_doc_vacante(
    coll,
    usuario_id: str,
    vacante_key: str,
    id_oferta: str,
    url_norm: str,
    nombre_portal: str = "",
) -> Optional[Dict[str, Any]]:
    criterios = _construir_criterios_vacante(vacante_key, id_oferta, url_norm, nombre_portal)
    return coll.find_one({"usuario_id": usuario_id, "$or": criterios})


def _buscar_doc_inexistente(
    coll_inex,
    vacante_key: str,
    id_oferta: str,
    url_norm: str,
    nombre_portal: str = "",
) -> Optional[Dict[str, Any]]:
    criterios = _construir_criterios_vacante(vacante_key, id_oferta, url_norm, nombre_portal)
    return coll_inex.find_one({"activa": {"$ne": False}, "$or": criterios})


def _construir_estado_no_existe(
    inexistente_doc: Dict[str, Any],
    vacante_key_fallback: str = "",
) -> Dict[str, Any]:
    return {
        "vacante_key": inexistente_doc.get("vacante_key") or vacante_key_fallback,
        "id_oferta": inexistente_doc.get("id_oferta") or "",
        "bloqueada": True,
        "postulada": False,
        "imposible": True,
        "no_existe": True,
        "intentos_fallidos": 0,
        "max_intentos": MAX_INTENTOS_FALLIDOS,
        "motivo_codigo": "no_existe",
        "mensaje": inexistente_doc.get("motivo") or "Esta vacante ya no existe o cerró en el portal.",
        "nombre_portal": inexistente_doc.get("nombre_portal") or "TrabajosDiarios",
        "codigo_http": inexistente_doc.get("codigo_http"),
        "fecha": inexistente_doc.get("updated_at") or inexistente_doc.get("created_at") or "",
        "registro": _serializar_doc(inexistente_doc),
    }


def _construir_estado_vacante(
    vacante_key: str,
    postulada_doc: Optional[Dict[str, Any]] = None,
    bloqueada_doc: Optional[Dict[str, Any]] = None,
    inexistente_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if postulada_doc:
        est_reg = _serializar_doc(postulada_doc) or {}
        seg = _normalizar_estado_seguimiento(est_reg.get("estado_seguimiento") or est_reg.get("seguimiento"))
        est_reg["estado_seguimiento"] = seg
        return {
            "vacante_key": postulada_doc.get("vacante_key") or vacante_key,
            "id_oferta": postulada_doc.get("id_oferta") or "",
            "bloqueada": True,
            "postulada": True,
            "imposible": False,
            "no_existe": False,
            "intentos_fallidos": 0,
            "max_intentos": MAX_INTENTOS_FALLIDOS,
            "motivo_codigo": "ya_postulada",
            "mensaje": "Ya te postulaste con éxito a esta vacante.",
            "nombre_portal": postulada_doc.get("nombre_portal") or "TrabajosDiarios",
            "estado_seguimiento": seg,
            "fecha": postulada_doc.get("updated_at") or postulada_doc.get("created_at") or "",
            "registro": est_reg,
        }

    if inexistente_doc and inexistente_doc.get("activa", True) is not False:
        return _construir_estado_no_existe(inexistente_doc, vacante_key_fallback=vacante_key)

    if bloqueada_doc:
        imposible_reg = bool(bloqueada_doc.get("imposible"))
        intentos = int(bloqueada_doc.get("intentos_fallidos") or 0)
        bloqueo_activo = bool(BLOQUEAR_FALLOS_E_IMPOSIBLES)
        if bloqueo_activo:
            bloqueada = bool(bloqueada_doc.get("bloqueada") or imposible_reg or intentos >= MAX_INTENTOS_FALLIDOS)
            imposible = imposible_reg
            motivo_codigo = ("imposible" if imposible_reg else "intentos_fallidos") if bloqueada else "reintento_pendiente"
            mensaje = bloqueada_doc.get("motivo_bloqueo") or bloqueada_doc.get("ultimo_error") or ""
        else:
            bloqueada = False
            imposible = False
            motivo_codigo = "bloqueo_fallos_desactivado"
            mensaje = ""
        return {
            "vacante_key": bloqueada_doc.get("vacante_key") or vacante_key,
            "id_oferta": bloqueada_doc.get("id_oferta") or "",
            "bloqueada": bloqueada,
            "postulada": False,
            "imposible": imposible,
            "no_existe": False,
            "imposible_registrado": imposible_reg,
            "bloqueo_fallos_activo": bloqueo_activo,
            "intentos_fallidos": intentos,
            "max_intentos": MAX_INTENTOS_FALLIDOS,
            "motivo_codigo": motivo_codigo,
            "mensaje": mensaje,
            "nombre_portal": bloqueada_doc.get("nombre_portal") or "TrabajosDiarios",
            "fecha": bloqueada_doc.get("updated_at") or bloqueada_doc.get("created_at") or "",
            "registro": _serializar_doc(bloqueada_doc),
        }

    return {
        "vacante_key": vacante_key,
        "id_oferta": "",
        "bloqueada": False,
        "postulada": False,
        "imposible": False,
        "no_existe": False,
        "intentos_fallidos": 0,
        "max_intentos": MAX_INTENTOS_FALLIDOS,
        "motivo_codigo": None,
        "mensaje": "",
        "nombre_portal": "TrabajosDiarios",
        "fecha": "",
        "registro": None,
    }


def db_registrar_vacante_no_existe(
    id_oferta: Any = None,
    url_oferta: str = "",
    url_postular: str = "",
    puesto: str = "",
    empresa: str = "",
    nombre_portal: str = "",
    motivo: str = "",
    codigo_http: Optional[int] = None,
    origen: str = "verificacion",
) -> Dict[str, Any]:
    """Registra globalmente una vacante cerrada, expirada o eliminada en `Vacantes_Inexistentes`."""
    coll_inex = get_inexistentes_collection()
    portal_nombre = resolver_nombre_portal_vacante(url_oferta, url_postular, nombre_portal)
    id_norm = extraer_id_numerico_vacante(id_oferta=id_oferta, url_oferta=url_oferta, url_postular=url_postular)
    url_norm = _normalizar_url(url_oferta or url_postular)
    key = resolver_vacante_key(
        id_oferta=id_norm or id_oferta,
        url_oferta=url_norm,
        url_postular=url_postular,
        puesto=puesto,
        empresa=empresa,
        nombre_portal=portal_nombre,
    )
    existente = _buscar_doc_inexistente(coll_inex, key, id_norm, url_norm, portal_nombre)
    target_key = (existente or {}).get("vacante_key") or key
    ahora = datetime.now(timezone.utc).isoformat()
    motivo_final = (motivo or "").strip()[:400] or f"Esta vacante ya no existe o cerró en {portal_nombre}."

    set_fields: Dict[str, Any] = {
        "vacante_key": target_key,
        "id_oferta": id_norm or str(id_oferta or ""),
        "url_oferta": url_norm or url_oferta or "",
        "url_postular": _normalizar_url(url_postular) or url_postular or "",
        "puesto": (puesto or "").strip(),
        "empresa": (empresa or "").strip(),
        "nombre_portal": portal_nombre,
        "motivo": motivo_final,
        "origen": (origen or "verificacion").strip(),
        "activa": True,
        "updated_at": ahora,
    }
    if codigo_http is not None:
        set_fields["codigo_http"] = int(codigo_http)

    doc = coll_inex.find_one_and_update(
        {"vacante_key": target_key},
        {
            "$set": set_fields,
            "$setOnInsert": {"created_at": ahora},
        },
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return _construir_estado_no_existe(doc or set_fields, vacante_key_fallback=target_key)


def db_listar_mapa_vacantes_inexistentes() -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Devuelve `(lista_estados, mapa_estados)` con todas las vacantes inexistentes indexadas por clave, ID y URL."""
    coll_inex = get_inexistentes_collection()
    docs = list(coll_inex.find({"activa": {"$ne": False}}).sort("updated_at", DESCENDING))
    lista: List[Dict[str, Any]] = []
    mapa: Dict[str, Dict[str, Any]] = {}

    for d in docs:
        est = _construir_estado_no_existe(d)
        lista.append(est)
        vkey = est["vacante_key"]
        if vkey:
            mapa[vkey] = est
        if est.get("id_oferta"):
            plat = detectar_plataforma_url(
                d.get("url_oferta") or "",
                d.get("url_postular") or "",
                est.get("nombre_portal") or "",
            )
            clave_id = (
                f"{plat}:id:{est['id_oferta']}"
                if plat in PORTALES_CON_PREFIJO_ID
                else f"id:{est['id_oferta']}"
            )
            mapa[clave_id] = est
        url_reg = _normalizar_url(d.get("url_oferta") or d.get("url_postular") or "").lower()
        if url_reg:
            mapa[f"url:{url_reg}"] = est

    return lista, mapa


def db_consultar_estado_vacante_usuario(
    usuario_id: str,
    id_oferta: Any = None,
    url_oferta: str = "",
    url_postular: str = "",
    puesto: str = "",
    empresa: str = "",
    nombre_portal: str = "",
) -> Dict[str, Any]:
    """Consulta si una vacante ya fue postulada, ya no existe en su portal, es imposible o alcanzó fallos."""
    uid = (usuario_id or "").strip()
    portal_nombre = resolver_nombre_portal_vacante(url_oferta, url_postular, nombre_portal)
    id_norm = extraer_id_numerico_vacante(id_oferta=id_oferta, url_oferta=url_oferta, url_postular=url_postular)
    url_norm = _normalizar_url(url_oferta or url_postular)
    key = resolver_vacante_key(
        id_oferta=id_norm or id_oferta,
        url_oferta=url_norm,
        url_postular=url_postular,
        puesto=puesto,
        empresa=empresa,
        nombre_portal=portal_nombre,
    )

    coll_inex = get_inexistentes_collection()
    if uid and uid != "default_user":
        coll_post, coll_bloq = init_postulaciones_db()
        post_doc = _buscar_doc_vacante(coll_post, uid, key, id_norm, url_norm, portal_nombre)
        if post_doc:
            return _construir_estado_vacante(key, postulada_doc=post_doc)

    inex_doc = _buscar_doc_inexistente(coll_inex, key, id_norm, url_norm, portal_nombre)
    if inex_doc:
        return _construir_estado_no_existe(inex_doc, vacante_key_fallback=key)

    if not uid or uid == "default_user":
        est_vacio = _construir_estado_vacante(key)
        est_vacio["nombre_portal"] = portal_nombre
        return est_vacio

    coll_post, coll_bloq = init_postulaciones_db()
    bloq_doc = _buscar_doc_vacante(coll_bloq, uid, key, id_norm, url_norm, portal_nombre)
    est_res = _construir_estado_vacante(key, bloqueada_doc=bloq_doc)
    if not bloq_doc and portal_nombre:
        est_res["nombre_portal"] = portal_nombre
    return est_res


def db_registrar_vacante_postulada_exito(
    usuario_id: str,
    id_oferta: Any = None,
    url_oferta: str = "",
    url_postular: str = "",
    puesto: str = "",
    empresa: str = "",
    nombre_portal: str = "",
    correo_usado: str = "",
    modo: str = "",
    url_confirmacion: str = "",
    cv_id: str = "",
    cv_nombre: str = "",
    ubicacion: str = "",
    modalidad: str = "",
    sueldo: str = "",
) -> Optional[Dict[str, Any]]:
    """Guarda la vacante en `Postulaciones_App.Vacantes_Postuladas` y la sincroniza en el usuario."""
    uid = (usuario_id or "").strip()
    if not uid or uid == "default_user":
        return None

    coll_post, coll_bloq = init_postulaciones_db()
    portal_nombre = resolver_nombre_portal_vacante(url_oferta, url_postular, nombre_portal)
    plat = detectar_plataforma_url(url_oferta, url_postular, portal_nombre)
    id_norm = extraer_id_numerico_vacante(id_oferta=id_oferta, url_oferta=url_oferta, url_postular=url_postular)
    url_norm = _normalizar_url(url_oferta)
    key = resolver_vacante_key(
        id_oferta=id_norm or id_oferta,
        url_oferta=url_norm,
        url_postular=url_postular,
        puesto=puesto,
        empresa=empresa,
        nombre_portal=portal_nombre,
    )
    ahora = datetime.now(timezone.utc).isoformat()

    filtro_existente = _buscar_doc_vacante(coll_post, uid, key, id_norm, url_norm, portal_nombre)
    target_key = (filtro_existente or {}).get("vacante_key") or key

    set_doc: Dict[str, Any] = {
        "usuario_id": uid,
        "vacante_key": target_key,
        "id_oferta": id_norm or str(id_oferta or ""),
        "url_oferta": url_norm or url_oferta or "",
        "url_postular": _normalizar_url(url_postular) or url_postular or "",
        "puesto": (puesto or "").strip(),
        "empresa": (empresa or "").strip(),
        "nombre_portal": portal_nombre,
        "correo_usado": (correo_usado or "").strip().lower(),
        "modo": (modo or "").strip(),
        "url_confirmacion": (url_confirmacion or "").strip(),
        "enviado": True,
        "estado": "postulada",
        "updated_at": ahora,
    }
    if str(cv_id or "").strip():
        set_doc["cv_id"] = str(cv_id).strip()
    if str(cv_nombre or "").strip():
        set_doc["cv_nombre"] = str(cv_nombre).strip()
    if str(ubicacion or "").strip():
        set_doc["ubicacion"] = str(ubicacion).strip()
    if str(modalidad or "").strip():
        set_doc["modalidad"] = str(modalidad).strip()
    if str(sueldo or "").strip():
        set_doc["sueldo"] = str(sueldo).strip()

    doc = coll_post.find_one_and_update(
        {"usuario_id": uid, "vacante_key": target_key},
        {
            "$set": set_doc,
            "$setOnInsert": {"created_at": ahora, "estado_seguimiento": "sin_respuesta"},
        },
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )

    # Limpiar posible intento previo fallido si finalmente se postuló con éxito
    coll_bloq.delete_many({"usuario_id": uid, "$or": [{"vacante_key": target_key}, {"vacante_key": key}]})
    if plat in PORTALES_CON_PREFIJO_ID and id_norm:
        db_registrar_vacante_aplicada(uid, f"{plat}:{id_norm}")
    elif id_norm or key:
        db_registrar_vacante_aplicada(uid, id_norm or key)

    return _construir_estado_vacante(target_key, postulada_doc=doc)


def db_registrar_fallo_o_imposible_vacante(
    usuario_id: str,
    id_oferta: Any = None,
    url_oferta: str = "",
    url_postular: str = "",
    puesto: str = "",
    empresa: str = "",
    nombre_portal: str = "",
    imposible: bool = False,
    error: str = "",
    correo_usado: str = "",
    no_existe: bool = False,
    codigo_http: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """
    Registra un fallo o imposibilidad de postulación en `Postulaciones_App.Vacantes_Bloqueadas`.
    Si la vacante ya no existe (`no_existe=True` o error explícito de expiración/cierre/404/410),
    la bloquea de inmediato globalmente en `Vacantes_Inexistentes`.
    """
    es_inexistente = bool(no_existe or (imposible and db_es_texto_vacante_inexistente(error)))
    if es_inexistente:
        est_inex = db_registrar_vacante_no_existe(
            id_oferta=id_oferta,
            url_oferta=url_oferta,
            url_postular=url_postular,
            puesto=puesto,
            empresa=empresa,
            nombre_portal=nombre_portal,
            motivo=error or "Esta vacante ya no existe, cerró o expiró en el portal.",
            codigo_http=codigo_http,
            origen="automatizacion",
        )
        try:
            from limpiar_vacantes_cerradas import purgar_vacante_de_qdrant_y_json

            purgar_vacante_de_qdrant_y_json(
                id_oferta=id_oferta,
                url_oferta=url_oferta,
                url_postular=url_postular,
                puesto=puesto,
                empresa=empresa,
                nombre_portal=nombre_portal,
            )
        except Exception:
            pass
        return est_inex

    uid = (usuario_id or "").strip()
    if not uid or uid == "default_user":
        return None

    coll_post, coll_bloq = init_postulaciones_db()
    portal_nombre = resolver_nombre_portal_vacante(url_oferta, url_postular, nombre_portal)
    id_norm = extraer_id_numerico_vacante(id_oferta=id_oferta, url_oferta=url_oferta, url_postular=url_postular)
    url_norm = _normalizar_url(url_oferta)
    key = resolver_vacante_key(
        id_oferta=id_norm or id_oferta,
        url_oferta=url_norm,
        url_postular=url_postular,
        puesto=puesto,
        empresa=empresa,
        nombre_portal=portal_nombre,
    )

    post_doc = _buscar_doc_vacante(coll_post, uid, key, id_norm, url_norm, portal_nombre)
    if post_doc:
        return _construir_estado_vacante(key, postulada_doc=post_doc)

    existente = _buscar_doc_vacante(coll_bloq, uid, key, id_norm, url_norm, portal_nombre)
    target_key = (existente or {}).get("vacante_key") or key
    ahora = datetime.now(timezone.utc).isoformat()
    detalle_err = (error or "").strip()[:400]

    # Incrementar contador atómicamente y luego consolidar estado de bloqueo
    doc_inc = coll_bloq.find_one_and_update(
        {"usuario_id": uid, "vacante_key": target_key},
        {
            "$inc": {"intentos_fallidos": 1},
            "$set": {
                "usuario_id": uid,
                "vacante_key": target_key,
                "id_oferta": id_norm or str(id_oferta or ""),
                "url_oferta": url_norm or url_oferta or "",
                "url_postular": _normalizar_url(url_postular) or url_postular or "",
                "puesto": (puesto or "").strip(),
                "empresa": (empresa or "").strip(),
                "nombre_portal": portal_nombre,
                "correo_usado": (correo_usado or "").strip().lower(),
                "ultimo_error": detalle_err,
                "updated_at": ahora,
            },
            "$setOnInsert": {"created_at": ahora},
        },
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )

    intentos = int(doc_inc.get("intentos_fallidos") or 1)
    imposible_final = bool(imposible or doc_inc.get("imposible"))
    bloqueada_final = bool(imposible_final or intentos >= MAX_INTENTOS_FALLIDOS)

    if imposible_final:
        motivo = (
            f"Vacante imposible de postularse automáticamente"
            + (f": {detalle_err}" if detalle_err else ".")
        )
    elif bloqueada_final:
        motivo = (
            f"Postulación bloqueada tras {intentos} intentos fallidos"
            + (f" ({detalle_err})." if detalle_err else ".")
        )
    else:
        motivo = (
            f"Intento {intentos} de {MAX_INTENTOS_FALLIDOS} fallido"
            + (f": {detalle_err}" if detalle_err else "")
            + ". Queda 1 intento disponible."
        )

    doc_final = coll_bloq.find_one_and_update(
        {"_id": doc_inc["_id"]},
        {
            "$set": {
                "imposible": imposible_final,
                "bloqueada": bloqueada_final,
                "motivo_bloqueo": motivo,
                "updated_at": ahora,
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    return _construir_estado_vacante(target_key, bloqueada_doc=doc_final or doc_inc)


def _enriquecer_postulada_para_ui(
    est: Dict[str, Any],
    mapa_cuota_cv: Optional[Dict[str, str]] = None,
    con_resp_set: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """Adjunta datos del catálogo de vacantes y seguimiento normalizado a una postulación."""
    reg = dict(est.get("registro") or {})
    id_of = str(est.get("id_oferta") or reg.get("id_oferta") or "").strip()
    url_of = str(reg.get("url_oferta") or "").strip()
    portal_nom = str(est.get("nombre_portal") or reg.get("nombre_portal") or "").strip()

    match = None
    try:
        import Pruebas_aplicar_vacantes as pav

        match = pav.resolver_vacante_desde_json(
            id_oferta=id_of or None,
            url_vacante=url_of or None,
            puesto=reg.get("puesto") or None,
            empresa=reg.get("empresa") or None,
            plataforma=portal_nom or None,
        )
    except Exception:
        match = None

    det = (match or {}).get("detalles") or {}
    payload_vac = {
        "id_oferta": id_of or str((match or {}).get("id_oferta") or ""),
        "Puesto": reg.get("puesto") or (match or {}).get("puesto") or "Puesto postulado",
        "Nombre_Empresa": reg.get("empresa") or (match or {}).get("empresa") or "Empresa Confidencial",
        "Modalidad": reg.get("modalidad") or (match or {}).get("modalidad") or det.get("modalidad") or "Presencial",
        "Ubicacion": reg.get("ubicacion") or (match or {}).get("ubicacion") or det.get("ubicacion") or "República Dominicana",
        "Sueldo": reg.get("sueldo") or (match or {}).get("formato_sueldo") or (match or {}).get("sueldo") or "A convenir",
        "Horario": (match or {}).get("formato_horario") or (match or {}).get("horario") or det.get("horario") or "",
        "Descripcion": (match or {}).get("descripcion") or (match or {}).get("resumen_corto") or "",
        "Requisitos": (match or {}).get("requisitos") or det.get("requisitos_educativos") or [],
        "Beneficios": (match or {}).get("beneficios") or [],
        "URL": url_of or (match or {}).get("url_oferta") or "",
        "url_oferta": url_of or (match or {}).get("url_oferta") or "",
        "url_postular": reg.get("url_postular") or (match or {}).get("url_postular") or det.get("url_postular_portal") or "",
        "portal": portal_nom or (match or {}).get("portal") or "TrabajosDiarios",
        "fecha_publicacion": (match or {}).get("fecha_publicacion") or (est.get("fecha") or "")[:10],
        "latitud": (match or {}).get("latitud"),
        "longitud": (match or {}).get("longitud"),
    }

    seg = _normalizar_estado_seguimiento(reg.get("estado_seguimiento") or est.get("estado_seguimiento"))
    if seg == "sin_respuesta" and con_resp_set and id_of and id_of in con_resp_set:
        seg = "aprobada"

    vkey = est.get("vacante_key") or ""
    if not reg.get("cv_nombre") and mapa_cuota_cv and vkey in mapa_cuota_cv:
        reg["cv_nombre"] = mapa_cuota_cv[vkey]

    reg["estado_seguimiento"] = seg
    est["estado_seguimiento"] = seg
    est["registro"] = reg
    est["vacante"] = payload_vac
    return est


def db_listar_estado_vacantes_usuario(usuario_id: str) -> Dict[str, Any]:
    """Devuelve todas las vacantes postuladas, bloqueadas y globalmente inexistentes para caché del frontend."""
    uid = (usuario_id or "").strip()
    no_existentes, mapa_inex = db_listar_mapa_vacantes_inexistentes()
    if not uid or uid == "default_user":
        return {
            "ok": True,
            "usuario_id": uid,
            "postuladas": [],
            "bloqueadas": [],
            "no_existentes": no_existentes,
            "mapa_estados": mapa_inex,
        }

    coll_post, coll_bloq = init_postulaciones_db()
    post_docs = list(coll_post.find({"usuario_id": uid}).sort("updated_at", DESCENDING))
    bloq_docs = list(coll_bloq.find({"usuario_id": uid}).sort("updated_at", DESCENDING))

    # Mapear posibles CVs asociados desde cuota chat y consultar IDs aplicados heredados del usuario
    mapa_cuota_cv: Dict[str, str] = {}
    try:
        for qd in get_chat_cuota_collection().find({"usuario_id": uid, "ok": True}):
            if qd.get("vacante_key") and qd.get("cv_nombre"):
                mapa_cuota_cv[str(qd["vacante_key"])] = str(qd["cv_nombre"])
    except Exception:
        pass

    aplicadas_legacy: List[str] = []
    con_resp_set: Set[str] = set()
    try:
        from usuarios_db import db_obtener_usuario_por_id

        usr_doc = db_obtener_usuario_por_id(uid) or {}
        aplicadas_legacy = [str(x).strip() for x in (usr_doc.get("vacantes_aplicadas_ids") or []) if str(x).strip()]
        con_resp_set = {str(x).strip() for x in (usr_doc.get("vacantes_con_respuesta_ids") or []) if str(x).strip()}
    except Exception:
        pass

    mapa: Dict[str, Dict[str, Any]] = {}
    postuladas = []
    bloqueadas = []

    for p in post_docs:
        est = _enriquecer_postulada_para_ui(
            _construir_estado_vacante(p.get("vacante_key") or "", postulada_doc=p),
            mapa_cuota_cv=mapa_cuota_cv,
            con_resp_set=con_resp_set,
        )
        postuladas.append(est)
        mapa[est["vacante_key"]] = est
        if est.get("id_oferta"):
            plat_p = detectar_plataforma_url(p.get("url_oferta") or "", p.get("url_postular") or "", est.get("nombre_portal") or "")
            clave_id = (
                f"{plat_p}:id:{est['id_oferta']}"
                if plat_p in PORTALES_CON_PREFIJO_ID
                else f"id:{est['id_oferta']}"
            )
            mapa[clave_id] = est
            mapa[f"id:{est['id_oferta']}"] = mapa.get(f"id:{est['id_oferta']}") or est

    # Respaldo: asegurar que cualquier ID en vacantes_aplicadas_ids del usuario que falte en Vacantes_Postuladas también aparezca
    for legacy_raw in aplicadas_legacy:
        partes = legacy_raw.split(":", 1)
        id_cand = partes[1] if len(partes) == 2 and partes[0] in PORTALES_CON_PREFIJO_ID else legacy_raw
        plat_hint = partes[0] if len(partes) == 2 else ""
        key_pref = f"{plat_hint}:id:{id_cand}" if plat_hint else f"id:{id_cand}"
        if key_pref in mapa or f"id:{id_cand}" in mapa:
            continue
        reg_leg = {
            "usuario_id": uid,
            "vacante_key": key_pref,
            "id_oferta": id_cand,
            "puesto": "",
            "empresa": "",
            "nombre_portal": plat_hint or "",
            "enviado": True,
            "estado": "postulada",
            "estado_seguimiento": "aprobada" if legacy_raw in con_resp_set or id_cand in con_resp_set else "sin_respuesta",
        }
        est_leg = _enriquecer_postulada_para_ui(
            _construir_estado_vacante(key_pref, postulada_doc=reg_leg),
            mapa_cuota_cv=mapa_cuota_cv,
            con_resp_set=con_resp_set,
        )
        postuladas.append(est_leg)
        mapa[key_pref] = est_leg
        mapa[f"id:{id_cand}"] = est_leg

    # Combinar vacantes globalmente inexistentes antes que bloqueos individuales (sin pisar ya postuladas)
    for k_inex, v_inex in mapa_inex.items():
        if k_inex not in mapa:
            mapa[k_inex] = v_inex

    for b in bloq_docs:
        est = _construir_estado_vacante(b.get("vacante_key") or "", bloqueada_doc=b)
        bloqueadas.append(est)
        if est["vacante_key"] not in mapa:
            mapa[est["vacante_key"]] = est
        if est.get("id_oferta"):
            plat_b = detectar_plataforma_url(b.get("url_oferta") or "", b.get("url_postular") or "", est.get("nombre_portal") or "")
            clave_id = (
                f"{plat_b}:id:{est['id_oferta']}"
                if plat_b in PORTALES_CON_PREFIJO_ID
                else f"id:{est['id_oferta']}"
            )
            if clave_id not in mapa:
                mapa[clave_id] = est

    return {
        "ok": True,
        "usuario_id": uid,
        "postuladas": postuladas,
        "bloqueadas": bloqueadas,
        "no_existentes": no_existentes,
        "mapa_estados": mapa,
    }


def db_actualizar_seguimiento_postulacion(
    usuario_id: str,
    vacante_key: str = "",
    id_oferta: str = "",
    estado_seguimiento: str = "sin_respuesta",
    nota_seguimiento: Optional[str] = None,
) -> Dict[str, Any]:
    """Actualiza el estado de seguimiento (aprobada, rechazada, sin_respuesta) de un CV enviado."""
    uid = (usuario_id or "").strip()
    if not uid or uid == "default_user":
        raise HTTPException(status_code=400, detail="Usuario autenticado requerido.")

    seg = _normalizar_estado_seguimiento(estado_seguimiento)
    coll_post, _ = init_postulaciones_db()
    criterios: List[Dict[str, Any]] = []
    if str(vacante_key or "").strip():
        criterios.append({"vacante_key": str(vacante_key).strip()})
    if str(id_oferta or "").strip():
        criterios.append({"id_oferta": str(id_oferta).strip()})
    if not criterios:
        raise HTTPException(status_code=400, detail="vacante_key o id_oferta requerido.")

    ahora = datetime.now(timezone.utc).isoformat()
    set_fields: Dict[str, Any] = {
        "estado_seguimiento": seg,
        "seguimiento_updated_at": ahora,
    }
    if nota_seguimiento is not None:
        set_fields["nota_seguimiento"] = str(nota_seguimiento).strip()[:600]

    doc = coll_post.find_one_and_update(
        {"usuario_id": uid, "$or": criterios},
        {"$set": set_fields},
        return_document=ReturnDocument.AFTER,
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Postulación enviada no encontrada para actualizar.")

    est = _enriquecer_postulada_para_ui(_construir_estado_vacante(doc.get("vacante_key") or "", postulada_doc=doc))
    return {"ok": True, "item": est}


class VerificarExistenciaRequest(BaseModel):
    id_oferta: Optional[str] = None
    url_oferta: Optional[str] = ""
    url_postular: Optional[str] = ""
    puesto: Optional[str] = ""
    empresa: Optional[str] = ""
    portal: Optional[str] = ""
    usuario_id: Optional[str] = "default_user"
    forzar: bool = False


class VerificarLoteExistenciaRequest(BaseModel):
    vacantes: List[Dict[str, Any]] = []
    usuario_id: Optional[str] = "default_user"
    solo_pasivos: bool = True


@router.get("/inexistentes")
def listar_vacantes_inexistentes_endpoint():
    """Devuelve el bloqueo global de vacantes que ya no existen en sus portales."""
    no_existentes, mapa_inex = db_listar_mapa_vacantes_inexistentes()
    return {
        "ok": True,
        "total": len(no_existentes),
        "no_existentes": no_existentes,
        "mapa_estados": mapa_inex,
    }


@router.post("/verificar_existencia")
async def verificar_existencia_vacante_endpoint(req: VerificarExistenciaRequest):
    """Comprueba en vivo si una vacante sigue vigente en su portal; si ya cerró o 404, la bloquea globalmente."""
    from verificador_vacantes import verificar_existencia_vacante_en_portal

    return await verificar_existencia_vacante_en_portal(
        id_oferta=req.id_oferta,
        url_oferta=req.url_oferta or "",
        url_postular=req.url_postular or "",
        puesto=req.puesto or "",
        empresa=req.empresa or "",
        nombre_portal=req.portal or "",
        usuario_id=req.usuario_id or "default_user",
        forzar=req.forzar,
        en_lote_pasivo=False,
    )


@router.post("/verificar_lote")
async def verificar_lote_existencia_endpoint(req: VerificarLoteExistenciaRequest):
    """Verifica de forma pasiva un subconjunto de vacantes visibles y bloquea globalmente las expiradas."""
    from verificador_vacantes import verificar_lote_existencia_vacantes

    return await verificar_lote_existencia_vacantes(
        vacantes=req.vacantes or [],
        usuario_id=req.usuario_id or "default_user",
        solo_pasivos=req.solo_pasivos,
    )


class EjecutarLimpiezaRequest(BaseModel):
    sin_chiripas: bool = False
    dry_run: bool = False
    portal: Optional[str] = None


@router.get("/limpieza/estado")
def estado_limpieza_diaria_endpoint():
    """Consulta el estado de la verificación/eliminación diaria de vacantes cerradas (06:00 AM)."""
    from limpiar_vacantes_cerradas import obtener_estado_limpieza_diaria

    return obtener_estado_limpieza_diaria()


@router.post("/limpieza/ejecutar")
async def ejecutar_limpieza_diaria_endpoint(req: Optional[EjecutarLimpiezaRequest] = None):
    """Ejecuta manualmente la auditoría y eliminación de vacantes cerradas en Qdrant y JSON."""
    from limpiar_vacantes_cerradas import ejecutar_limpieza_diaria

    params = req or EjecutarLimpiezaRequest()
    return await ejecutar_limpieza_diaria(
        modo="manual_api",
        incluir_chiripas=not params.sin_chiripas,
        dry_run=params.dry_run,
        solo_portal=params.portal,
    )


class ActualizarSeguimientoRequest(BaseModel):
    usuario_id: str
    vacante_key: Optional[str] = ""
    id_oferta: Optional[str] = ""
    estado_seguimiento: str = "sin_respuesta"
    nota_seguimiento: Optional[str] = None


@router.get("/usuario/{usuario_id}")
def listar_postulaciones_usuario_endpoint(usuario_id: str):
    """Lista las vacantes postuladas con éxito, bloqueadas y no existentes de un usuario."""
    if not (usuario_id or "").strip():
        raise HTTPException(status_code=400, detail="usuario_id requerido.")
    return db_listar_estado_vacantes_usuario(usuario_id)


@router.post("/seguimiento")
@router.patch("/seguimiento")
def actualizar_seguimiento_endpoint(req: ActualizarSeguimientoRequest):
    """Actualiza el estado de seguimiento (aprobada, rechazada, sin_respuesta) de una vacante postulada."""
    return db_actualizar_seguimiento_postulacion(
        usuario_id=req.usuario_id,
        vacante_key=req.vacante_key or "",
        id_oferta=req.id_oferta or "",
        estado_seguimiento=req.estado_seguimiento,
        nota_seguimiento=req.nota_seguimiento,
    )


@router.get("/estado")
def consultar_estado_vacante_endpoint(
    usuario_id: str = Query(...),
    id_oferta: Optional[str] = Query(default=None),
    url_oferta: Optional[str] = Query(default=""),
    url_postular: Optional[str] = Query(default=""),
    puesto: Optional[str] = Query(default=""),
    empresa: Optional[str] = Query(default=""),
):
    """Consulta si una vacante está ya postulada, bloqueada por 2 fallos o marcada como imposible."""
    est = db_consultar_estado_vacante_usuario(
        usuario_id=usuario_id,
        id_oferta=id_oferta,
        url_oferta=url_oferta or "",
        url_postular=url_postular or "",
        puesto=puesto or "",
        empresa=empresa or "",
    )
    return {"ok": True, **est}


def _fecha_local_cuota_rd() -> str:
    """Devuelve la fecha local en `America/Santo_Domingo` (YYYY-MM-DD) para la cuota del chat."""
    try:
        return datetime.now(ZoneInfo("America/Santo_Domingo")).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now(timezone(timedelta(hours=-4))).strftime("%Y-%m-%d")


def get_chat_cuota_collection():
    """Retorna la colección `Chat_Automatizacion_Cuota` con índices para cuota diaria del chat IA."""
    global _CHAT_CUOTA_INDEX_LISTO
    coll = get_postulaciones_db()[CHAT_CUOTA_COLLECTION_NAME]
    if not _CHAT_CUOTA_INDEX_LISTO:
        try:
            coll.create_index([("job_id", ASCENDING)], unique=True)
            coll.create_index([("usuario_id", ASCENDING), ("fecha_local", DESCENDING)])
            _CHAT_CUOTA_INDEX_LISTO = True
        except Exception as exc:
            logger.warning(f"No se pudieron crear índices en {CHAT_CUOTA_COLLECTION_NAME}: {exc}")
    return coll


def db_registrar_job_chat_cuota(
    usuario_id: str,
    job_id: str,
    vacante_key: str = "",
    puesto: str = "",
    nombre_portal: str = "",
    limite: int = MAX_VACANTES_CHAT_LIMITE,
) -> None:
    """Registra un intento de automatización lanzado desde el Chat IA (en curso hasta resolver éxito o error)."""
    uid = (usuario_id or "").strip()
    jid = (job_id or "").strip()
    if not uid or uid == "default_user" or not jid:
        return
    try:
        coll = get_chat_cuota_collection()
        ahora = datetime.now(timezone.utc).isoformat()
        fecha_hoy = _fecha_local_cuota_rd()
        coll.update_one(
            {"job_id": jid},
            {
                "$set": {
                    "usuario_id": uid,
                    "fecha_local": fecha_hoy,
                    "job_id": jid,
                    "vacante_key": str(vacante_key or "").strip(),
                    "puesto": str(puesto or "").strip(),
                    "nombre_portal": str(nombre_portal or "").strip(),
                    "status": "running",
                    "ok": None,
                    "cuenta_en_limite": True,
                    "limite": int(limite or MAX_VACANTES_CHAT_LIMITE),
                    "error": "",
                    "updated_at": ahora,
                },
                "$setOnInsert": {
                    "created_at": ahora,
                },
            },
            upsert=True,
        )
    except Exception as exc:
        logger.warning(f"No se pudo registrar cuota chat para job {jid}: {exc}")


def db_actualizar_estado_job_chat_cuota(
    job_id: str,
    ok: bool,
    error: str = "",
) -> None:
    """Actualiza el resultado de un job del chat IA: si sufrió error (`ok=False`), no se cuenta en el marcador."""
    jid = (job_id or "").strip()
    if not jid:
        return
    try:
        coll = get_chat_cuota_collection()
        coll.update_one(
            {"job_id": jid},
            {
                "$set": {
                    "status": "done",
                    "ok": bool(ok),
                    "cuenta_en_limite": bool(ok),
                    "error": "" if ok else str(error or "Error al postularse")[:300],
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            },
        )
    except Exception as exc:
        logger.warning(f"No se pudo actualizar cuota chat para job {jid}: {exc}")


def db_obtener_cuota_chat_usuario(
    usuario_id: str,
    jobs_memoria_dict: Optional[Dict[str, Any]] = None,
    limite: int = MAX_VACANTES_CHAT_LIMITE,
) -> Dict[str, Any]:
    """
    Calcula el marcador de vacantes automatizadas desde el Chat IA para el usuario hoy.
    Las vacantes que finalizaron con error (`ok=False`) quedan excluidas automáticamente del contador.
    """
    lim = max(1, int(limite or MAX_VACANTES_CHAT_LIMITE))
    uid = (usuario_id or "").strip()
    hoy = _fecha_local_cuota_rd()
    if not uid or uid == "default_user":
        return {
            "ok": True,
            "usuario_id": uid,
            "fecha_local": hoy,
            "limite": lim,
            "usadas": 0,
            "usadas_total": 0,
            "exitosas": 0,
            "en_curso": 0,
            "errores": 0,
            "restantes": lim,
            "items": [],
        }

    coll = get_chat_cuota_collection()
    docs = list(coll.find({"usuario_id": uid, "fecha_local": hoy}).sort("created_at", ASCENDING))
    jobs_mem = jobs_memoria_dict if isinstance(jobs_memoria_dict, dict) else {}
    ahora_utc = datetime.now(timezone.utc)

    items_resumen: List[Dict[str, Any]] = []
    exitosas = 0
    en_curso = 0
    errores = 0

    for d in docs:
        jid = str(d.get("job_id") or "").strip()
        if not jid:
            continue
        status_act = str(d.get("status") or "running")
        ok_act = d.get("ok")
        err_act = str(d.get("error") or "")

        mem_job = jobs_mem.get(jid)
        if isinstance(mem_job, dict):
            m_status = str(mem_job.get("status") or status_act)
            if m_status == "done":
                m_ok = bool(mem_job.get("ok"))
                m_err = str(mem_job.get("error") or "")
                if status_act != "done" or ok_act is not m_ok:
                    db_actualizar_estado_job_chat_cuota(jid, ok=m_ok, error=m_err)
                status_act = "done"
                ok_act = m_ok
                err_act = m_err
            elif m_status in ("queued", "running"):
                status_act = "running"
                ok_act = None
        elif status_act != "done":
            # Si no existe en memoria activa y superó 15 minutos, no dejarlo bloqueando un cupo fantasma
            created_raw = str(d.get("created_at") or "").strip()
            try:
                created_dt = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
                if (ahora_utc - created_dt).total_seconds() > 900:
                    db_actualizar_estado_job_chat_cuota(
                        jid, ok=False, error="Ejecución interrumpida antes de completarse."
                    )
                    status_act = "done"
                    ok_act = False
                    err_act = "Ejecución interrumpida antes de completarse."
            except Exception:
                pass

        cuenta = False
        if status_act == "done":
            if ok_act is True:
                exitosas += 1
                cuenta = True
            else:
                errores += 1
                cuenta = False
        else:
            en_curso += 1
            cuenta = True

        items_resumen.append(
            {
                "job_id": jid,
                "vacante_key": d.get("vacante_key") or "",
                "puesto": d.get("puesto") or "",
                "nombre_portal": d.get("nombre_portal") or "",
                "status": status_act,
                "ok": ok_act,
                "error": err_act,
                "cuenta_en_limite": cuenta,
                "fecha_local": hoy,
            }
        )

    usadas_real = exitosas + en_curso
    return {
        "ok": True,
        "usuario_id": uid,
        "fecha_local": hoy,
        "limite": lim,
        "usadas": min(lim, usadas_real),
        "usadas_total": usadas_real,
        "exitosas": exitosas,
        "en_curso": en_curso,
        "errores": errores,
        "restantes": max(0, lim - usadas_real),
        "items": items_resumen,
    }
