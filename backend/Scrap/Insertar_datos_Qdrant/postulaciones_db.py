import os
import re
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query
from pymongo import ASCENDING, DESCENDING, ReturnDocument

from curriculums_db import get_mongo_client
from usuarios_db import db_registrar_vacante_aplicada

logger = logging.getLogger("PostulacionesDB")

POSTULACIONES_DB_NAME = os.getenv("MONGO_POSTULACIONES_DB_NAME", "Postulaciones_App")
POSTULADAS_COLLECTION_NAME = "Vacantes_Postuladas"
BLOQUEADAS_COLLECTION_NAME = "Vacantes_Bloqueadas"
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


def detectar_plataforma_url(url_oferta: str = "", url_postular: str = "", nombre_portal: str = "") -> str:
    """Identifica el slug canónico de plataforma (`empleateya` o `trabajosdiarios`)."""
    portal_raw = (nombre_portal or "").strip().lower()
    if "empleate" in portal_raw or "mt.gob.do" in portal_raw or "rdtrabaja" in portal_raw:
        return "empleateya"
    for u in (url_oferta or "", url_postular or ""):
        low = str(u or "").strip().lower()
        if "empleateya.mt.gob.do" in low or "/#/empleo/" in low or "mt.gob.do" in low:
            return "empleateya"
        if "trabajosdiarios.com" in low:
            return "trabajosdiarios"
    return "trabajosdiarios"


def resolver_nombre_portal_vacante(
    url_oferta: str = "",
    url_postular: str = "",
    nombre_portal: str = "",
) -> str:
    plat = detectar_plataforma_url(url_oferta, url_postular, nombre_portal)
    if plat == "empleateya":
        return "Empléate Ya"
    return (nombre_portal or "").strip() or "TrabajosDiarios"


def extraer_id_numerico_vacante(
    id_oferta: Any = None,
    url_oferta: str = "",
    url_postular: str = "",
) -> str:
    """Extrae el ID numérico de la vacante desde ID o URLs de TrabajosDiarios o Empléate Ya."""
    for u in (url_oferta or "", url_postular or ""):
        s = str(u or "")
        m_ey = re.search(r"[?&#]id=(\d+)", s)
        if m_ey and ("empleateya" in s.lower() or "mt.gob.do" in s.lower() or "#/empleo" in s.lower()):
            return m_ey.group(1)
        m = re.search(r"/(?:trabajo|candidatos)(?:/postular)?/(\d+)", s)
        if m:
            return m.group(1)
    id_str = str(id_oferta or "").strip()
    if id_str and id_str.lower() not in ("none", "null", "undefined"):
        if re.match(r"^\d+$", id_str):
            return id_str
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
    pref = "empleateya:" if plat == "empleateya" else ""
    id_norm = extraer_id_numerico_vacante(id_oferta=id_oferta, url_oferta=url_oferta, url_postular=url_postular)
    if id_norm:
        if id_norm.startswith("empleateya:"):
            return f"empleateya:id:{id_norm.split(':', 1)[1]}"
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


def _buscar_doc_vacante(
    coll,
    usuario_id: str,
    vacante_key: str,
    id_oferta: str,
    url_norm: str,
    nombre_portal: str = "",
) -> Optional[Dict[str, Any]]:
    plat = detectar_plataforma_url(url_norm, "", nombre_portal)
    criterios: List[Dict[str, Any]] = [{"vacante_key": vacante_key}]
    if plat != "empleateya" and id_oferta:
        criterios.append({"id_oferta": id_oferta, "nombre_portal": {"$ne": "Empléate Ya"}})
    elif plat == "empleateya" and id_oferta:
        criterios.append({"id_oferta": id_oferta, "nombre_portal": "Empléate Ya"})
    if url_norm:
        criterios.append({"url_oferta": url_norm})
    return coll.find_one({"usuario_id": usuario_id, "$or": criterios})


def _construir_estado_vacante(
    vacante_key: str,
    postulada_doc: Optional[Dict[str, Any]] = None,
    bloqueada_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if postulada_doc:
        return {
            "vacante_key": postulada_doc.get("vacante_key") or vacante_key,
            "id_oferta": postulada_doc.get("id_oferta") or "",
            "bloqueada": True,
            "postulada": True,
            "imposible": False,
            "intentos_fallidos": 0,
            "max_intentos": MAX_INTENTOS_FALLIDOS,
            "motivo_codigo": "ya_postulada",
            "mensaje": "Ya te postulaste con éxito a esta vacante.",
            "nombre_portal": postulada_doc.get("nombre_portal") or "TrabajosDiarios",
            "fecha": postulada_doc.get("updated_at") or postulada_doc.get("created_at") or "",
            "registro": _serializar_doc(postulada_doc),
        }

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
        "intentos_fallidos": 0,
        "max_intentos": MAX_INTENTOS_FALLIDOS,
        "motivo_codigo": None,
        "mensaje": "",
        "nombre_portal": "TrabajosDiarios",
        "fecha": "",
        "registro": None,
    }


def db_consultar_estado_vacante_usuario(
    usuario_id: str,
    id_oferta: Any = None,
    url_oferta: str = "",
    url_postular: str = "",
    puesto: str = "",
    empresa: str = "",
    nombre_portal: str = "",
) -> Dict[str, Any]:
    """Consulta si una vacante ya fue postulada con éxito, es imposible o alcanzó 2 fallos."""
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
    if not uid or uid == "default_user":
        est_vacio = _construir_estado_vacante(key)
        est_vacio["nombre_portal"] = portal_nombre
        return est_vacio

    coll_post, coll_bloq = init_postulaciones_db()
    post_doc = _buscar_doc_vacante(coll_post, uid, key, id_norm, url_norm, portal_nombre)
    if post_doc:
        return _construir_estado_vacante(key, postulada_doc=post_doc)

    bloq_doc = _buscar_doc_vacante(coll_bloq, uid, key, id_norm, url_norm, portal_nombre)
    return _construir_estado_vacante(key, bloqueada_doc=bloq_doc)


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

    doc = coll_post.find_one_and_update(
        {"usuario_id": uid, "vacante_key": target_key},
        {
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
                "modo": (modo or "").strip(),
                "url_confirmacion": (url_confirmacion or "").strip(),
                "enviado": True,
                "estado": "postulada",
                "updated_at": ahora,
            },
            "$setOnInsert": {"created_at": ahora},
        },
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )

    # Limpiar posible intento previo fallido si finalmente se postuló con éxito
    coll_bloq.delete_many({"usuario_id": uid, "$or": [{"vacante_key": target_key}, {"vacante_key": key}]})
    if plat == "empleateya" and id_norm:
        db_registrar_vacante_aplicada(uid, f"empleateya:{id_norm}")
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
) -> Optional[Dict[str, Any]]:
    """
    Registra un fallo o imposibilidad de postulación en `Postulaciones_App.Vacantes_Bloqueadas`.
    Bloquea de inmediato si `imposible=True`, o al acumular 2 intentos fallidos.
    """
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


def db_listar_estado_vacantes_usuario(usuario_id: str) -> Dict[str, Any]:
    """Devuelve todas las vacantes postuladas y bloqueadas del usuario para caché del frontend."""
    uid = (usuario_id or "").strip()
    if not uid or uid == "default_user":
        return {"ok": True, "usuario_id": uid, "postuladas": [], "bloqueadas": [], "mapa_estados": {}}

    coll_post, coll_bloq = init_postulaciones_db()
    post_docs = list(coll_post.find({"usuario_id": uid}).sort("updated_at", DESCENDING))
    bloq_docs = list(coll_bloq.find({"usuario_id": uid}).sort("updated_at", DESCENDING))

    mapa: Dict[str, Dict[str, Any]] = {}
    postuladas = []
    bloqueadas = []

    for p in post_docs:
        est = _construir_estado_vacante(p.get("vacante_key") or "", postulada_doc=p)
        postuladas.append(est)
        mapa[est["vacante_key"]] = est
        if est.get("id_oferta"):
            plat_p = detectar_plataforma_url(p.get("url_oferta") or "", p.get("url_postular") or "", est.get("nombre_portal") or "")
            clave_id = f"empleateya:id:{est['id_oferta']}" if plat_p == "empleateya" else f"id:{est['id_oferta']}"
            mapa[clave_id] = est

    for b in bloq_docs:
        est = _construir_estado_vacante(b.get("vacante_key") or "", bloqueada_doc=b)
        bloqueadas.append(est)
        if est["vacante_key"] not in mapa:
            mapa[est["vacante_key"]] = est
        if est.get("id_oferta"):
            plat_b = detectar_plataforma_url(b.get("url_oferta") or "", b.get("url_postular") or "", est.get("nombre_portal") or "")
            clave_id = f"empleateya:id:{est['id_oferta']}" if plat_b == "empleateya" else f"id:{est['id_oferta']}"
            if clave_id not in mapa:
                mapa[clave_id] = est

    return {
        "ok": True,
        "usuario_id": uid,
        "postuladas": postuladas,
        "bloqueadas": bloqueadas,
        "mapa_estados": mapa,
    }


@router.get("/usuario/{usuario_id}")
def listar_postulaciones_usuario_endpoint(usuario_id: str):
    """Lista las vacantes postuladas con éxito y bloqueadas de un usuario."""
    if not (usuario_id or "").strip():
        raise HTTPException(status_code=400, detail="usuario_id requerido.")
    return db_listar_estado_vacantes_usuario(usuario_id)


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
