import os
import re
import json
import time
import uuid
import hmac
import base64
import hashlib
import logging
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Header
from pydantic import BaseModel
from pymongo import ASCENDING
from pymongo.errors import CollectionInvalid, DuplicateKeyError

from curriculums_db import get_mongo_client

try:
    from oauth_correo import (
        normalizar_correo_canonico,
        es_mismo_correo_personal,
        _OAUTH_FLOWS as OAUTH_FLOWS_MAP,
    )
except Exception:
    OAUTH_FLOWS_MAP = {}

    def normalizar_correo_canonico(correo: str) -> str:
        return (correo or "").strip().lower()

    def es_mismo_correo_personal(a: str, b: str) -> bool:
        return normalizar_correo_canonico(a) == normalizar_correo_canonico(b)

logger = logging.getLogger("UsuariosDB")

USERS_DB_NAME = os.getenv("MONGO_USERS_DB_NAME", "Usuarios_App")
USERS_COLLECTION_NAME = "Usuarios"

router = APIRouter(prefix="/api/usuarios", tags=["Usuarios MongoDB"])

USUARIOS_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": [
            "nombre_usuario",
            "correo_personal",
            "correo_vacantes",
            "telefono_whatsapp",
            "url_linkedin",
            "tipo_usuario",
            "curriculums_ids",
            "vacantes_aplicadas_ids",
            "vacantes_con_respuesta_ids",
            "vacantes_sin_respuesta_ids",
        ],
        "properties": {
            "usuario_id": {"bsonType": "string"},
            "nombre_usuario": {"bsonType": "string"},
            "correo_personal": {"bsonType": "string"},
            "correo_vacantes": {"bsonType": "string"},
            "telefono_whatsapp": {"bsonType": "string"},
            "url_linkedin": {"bsonType": "string"},
            "tipo_usuario": {"bsonType": "string", "enum": ["default", "pro", "premium"]},
            "curriculums_ids": {"bsonType": "array"},
            "vacantes_aplicadas_ids": {"bsonType": "array"},
            "vacantes_con_respuesta_ids": {"bsonType": "array"},
            "vacantes_sin_respuesta_ids": {"bsonType": "array"},
            "password_hash": {"bsonType": "string"},
            "oauth_proveedor": {"bsonType": "string"},
            "correo_vacantes_verificado": {"bsonType": "bool"},
            "genero": {"bsonType": ["string", "null"]},
            "fecha_nacimiento": {"bsonType": ["string", "null"]},
            "tipo_documento": {"bsonType": ["string", "null"]},
            "numero_documento": {"bsonType": ["string", "null"]},
            "cedula": {"bsonType": ["string", "null"]},
            "nacionalidad": {"bsonType": ["string", "null"]},
            "nombres": {"bsonType": ["string", "null"]},
            "apellidos": {"bsonType": ["string", "null"]},
            "nombre_completo": {"bsonType": ["string", "null"]},
            "provincia": {"bsonType": ["string", "null"]},
            "ciudad": {"bsonType": ["string", "null"]},
            "sector": {"bsonType": ["string", "null"]},
            "direccion_calle": {"bsonType": ["string", "null"]},
            "estado_civil": {"bsonType": ["string", "null"]},
            "nivel_academico": {"bsonType": ["string", "null"]},
            "nivel_informatica": {"bsonType": ["string", "null"]},
            "disponibilidad_inicio": {"bsonType": ["string", "null"]},
            "horario_disponible": {"bsonType": ["string", "null"]},
            "jornada_trabajo": {"bsonType": ["string", "null"]},
            "salario_minimo": {"bsonType": ["string", "null"]},
            "licencia_conducir": {"bsonType": ["string", "null"]},
            "vehiculo_propio": {"bsonType": ["bool", "null"]},
            "puede_viajar_interior": {"bsonType": ["bool", "null"]},
            "puede_viajar_extranjero": {"bsonType": ["bool", "null"]},
            "idiomas": {"bsonType": ["array", "null"]},
            "clave_empleateya": {"bsonType": ["string", "null"]},
            "categorias_interes": {"bsonType": ["array", "null"]},
            "plataformas_cuentas": {"bsonType": "object"},
            "plataformas_registradas": {"bsonType": "object"},
            "last_login_at": {"bsonType": "string"},
            "created_at": {"bsonType": "string"},
            "updated_at": {"bsonType": "string"},
        },
    }
}


SESSION_SECRET_FILE = os.path.join(
    os.path.expanduser("~"), ".config", "autoempleo_gmail_oauth", ".session_secret"
)
SESSION_TTL_SECONDS = 7 * 24 * 3600


def _obtener_auth_secret() -> bytes:
    env_sec = (os.getenv("AUTOEMPLEO_AUTH_SECRET") or "").strip()
    if env_sec:
        return env_sec.encode("utf-8")
    try:
        if os.path.isfile(SESSION_SECRET_FILE):
            with open(SESSION_SECRET_FILE, "r", encoding="utf-8") as f:
                val = f.read().strip()
            if val:
                return val.encode("utf-8")
        os.makedirs(os.path.dirname(SESSION_SECRET_FILE), exist_ok=True)
        nuevo = os.urandom(32).hex()
        with open(SESSION_SECRET_FILE, "w", encoding="utf-8") as f:
            f.write(nuevo)
        try:
            os.chmod(SESSION_SECRET_FILE, 0o600)
        except Exception:
            pass
        return nuevo.encode("utf-8")
    except Exception:
        return b"autoempleo_dev_session_fallback_key"


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(texto: str) -> bytes:
    limpio = (texto or "").strip()
    return base64.urlsafe_b64decode(limpio + ("=" * (-len(limpio) % 4)))


def crear_token_sesion(usuario_id: str) -> str:
    """Genera un token firmado HMAC-SHA256 con vigencia de 7 días."""
    payload = {
        "uid": usuario_id,
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
    }
    body = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(_obtener_auth_secret(), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64url_encode(sig)}"


def verificar_token_sesion(token: str) -> Optional[str]:
    """Valida firma HMAC y expiración; retorna `usuario_id` o None."""
    try:
        parte_body, parte_sig = (token or "").strip().split(".", 1)
        sig_esperada = _b64url_encode(
            hmac.new(_obtener_auth_secret(), parte_body.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(sig_esperada, parte_sig):
            return None
        payload = json.loads(_b64url_decode(parte_body).decode("utf-8"))
        if int(payload.get("exp") or 0) < int(time.time()):
            return None
        uid = (payload.get("uid") or "").strip()
        return uid or None
    except Exception:
        return None


class LoginUsuarioRequest(BaseModel):
    email: str
    password: str


class DisponibilidadUsuarioRequest(BaseModel):
    nombre_usuario: Optional[str] = ""
    correo_personal: Optional[str] = ""


class RegistroUsuarioRequest(BaseModel):
    nombre_usuario: str
    correo_personal: str
    password: str
    correo_vacantes: str
    telefono_whatsapp: Optional[str] = ""
    url_linkedin: Optional[str] = ""
    nombres: Optional[str] = ""
    apellidos: Optional[str] = ""
    genero: Optional[str] = ""
    fecha_nacimiento: Optional[str] = ""
    tipo_documento: Optional[str] = ""
    numero_documento: Optional[str] = ""
    nacionalidad: Optional[str] = ""
    provincia: Optional[str] = ""
    ciudad: Optional[str] = ""
    categorias_interes: Optional[List[str]] = None
    oauth_proveedor: Optional[str] = ""
    oauth_flow_id: Optional[str] = ""


class ActualizarCorreoVacantesRequest(BaseModel):
    correo_vacantes: str
    oauth_proveedor: Optional[str] = ""
    oauth_flow_id: Optional[str] = ""


class ActualizarPerfilDatosRequest(BaseModel):
    nombres: Optional[str] = None
    apellidos: Optional[str] = None
    genero: Optional[str] = None
    fecha_nacimiento: Optional[str] = None
    tipo_documento: Optional[str] = None
    numero_documento: Optional[str] = None
    cedula: Optional[str] = None
    nacionalidad: Optional[str] = None
    provincia: Optional[str] = None
    ciudad: Optional[str] = None
    sector: Optional[str] = None
    direccion_calle: Optional[str] = None
    estado_civil: Optional[str] = None
    nivel_academico: Optional[str] = None
    nivel_informatica: Optional[str] = None
    disponibilidad_inicio: Optional[str] = None
    horario_disponible: Optional[str] = None
    jornada_trabajo: Optional[str] = None
    salario_minimo: Optional[str] = None
    licencia_conducir: Optional[str] = None
    vehiculo_propio: Optional[bool] = None
    puede_viajar_interior: Optional[bool] = None
    puede_viajar_extranjero: Optional[bool] = None
    idiomas: Optional[List[str]] = None
    categorias_interes: Optional[List[str]] = None
    telefono_whatsapp: Optional[str] = None
    url_linkedin: Optional[str] = None


def _normalizar_genero_input(valor: Optional[str]) -> str:
    g_clean = (valor or "").strip()
    if not g_clean:
        return ""
    low = g_clean.lower()
    if low in ("m", "masculino", "hombre"):
        return "Masculino"
    if low in ("f", "femenino", "mujer"):
        return "Femenino"
    raise HTTPException(status_code=400, detail="Género inválido (usa Masculino o Femenino).")


def _validar_fecha_nacimiento_input(valor: Optional[str]) -> str:
    fn_clean = (valor or "").strip()
    if fn_clean and not re.match(r"^(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})$", fn_clean):
        raise HTTPException(
            status_code=400,
            detail="Formato de fecha de nacimiento inválido (YYYY-MM-DD o DD/MM/YYYY).",
        )
    return fn_clean


def _normalizar_tipo_documento(valor: Optional[str]) -> str:
    val = (valor or "").strip()
    if not val:
        return ""
    low = val.lower().replace("é", "e")
    if low in ("21", "cedula", "c"):
        return "Cédula"
    if low in ("22", "pasaporte", "p"):
        return "Pasaporte"
    raise HTTPException(
        status_code=400,
        detail="Tipo de documento inválido (usa Cédula o Pasaporte).",
    )


def _normalizar_numero_documento(valor: Optional[str], tipo_documento: str = "") -> str:
    limpio = re.sub(r"[\s\-]+", "", (valor or "").strip()).upper()
    if not limpio:
        return ""
    if not re.match(r"^[A-Z0-9]{4,30}$", limpio):
        raise HTTPException(
            status_code=400,
            detail="Número de documento inválido (solo letras y números sin guiones, 4 a 30 caracteres).",
        )
    if tipo_documento == "Cédula" and not re.match(r"^\d{11}$", limpio):
        raise HTTPException(
            status_code=400,
            detail="La Cédula debe contener exactamente 11 dígitos sin guiones.",
        )
    return limpio


def _normalizar_nacionalidad(valor: Optional[str]) -> str:
    txt = " ".join((valor or "").strip().split())
    if not txt:
        return ""
    if len(txt) > 100:
        raise HTTPException(status_code=400, detail="Nacionalidad demasiado larga.")
    return txt.upper()


def _enmascarar_documento(numero: str) -> str:
    limpio = (numero or "").strip()
    if not limpio:
        return ""
    if len(limpio) <= 4:
        return "*" * len(limpio)
    return ("*" * (len(limpio) - 4)) + limpio[-4:]


def _normalizar_categorias_interes(items: Optional[List[str]]) -> List[str]:
    if not items:
        return []
    vistos = []
    for item in items:
        txt = str(item or "").strip()
        if txt and txt not in vistos:
            vistos.append(txt)
        if len(vistos) >= 2:
            break
    return vistos


def _hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return f"scrypt${salt.hex()}${dk.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        alg, salt_hex, hash_hex = (stored_hash or "").split("$", 2)
        if alg != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=16384,
            r=8,
            p=1,
        )
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


PORTALES_NOMBRES = {
    "trabajosdiarios": "TrabajosDiarios",
    "empleateya": "Empléate Ya",
    "chiripas": "Chiripas",
    "computrabajo": "Computrabajo",
    "linkedin": "LinkedIn",
    "aldaba": "Aldaba",
    "tuempleord": "TuEmpleoRD",
    "empleosnet": "Empleos.Net RD",
    "enlacelaboral": "Enlace Laboral RD",
    "toptrabajos": "TopTrabajos RD",
    "curriculumdo": "Curriculum.do",
    "breezy": "BreezyHR",
    "teamtailor": "Teamtailor",
}


def resolver_nombre_portal(plataforma: str) -> str:
    plat = re.sub(r"[^a-zA-Z0-9_]+", "_", (plataforma or "").strip().lower())
    return PORTALES_NOMBRES.get(plat) or (plataforma or "").strip().title() or "Portal de Empleo"


def _serializar_usuario(doc: Dict[str, Any], incluir_credenciales_plataforma: bool = False) -> Dict[str, Any]:
    res = dict(doc)
    if "_id" in res:
        res["_id"] = str(res["_id"])
    res.pop("password_hash", None)
    num_doc = str(res.get("numero_documento") or res.get("cedula") or "").strip()
    res["tiene_numero_documento"] = bool(num_doc)
    res["numero_documento_mascara"] = _enmascarar_documento(num_doc) if num_doc else ""
    if not incluir_credenciales_plataforma:
        res.pop("numero_documento", None)
        res.pop("cedula", None)
        res.pop("clave_empleateya", None)
    if not incluir_credenciales_plataforma and isinstance(res.get("plataformas_cuentas"), dict):
        plat_safe: Dict[str, Any] = {}
        for k, v in res["plataformas_cuentas"].items():
            if isinstance(v, dict):
                entry = dict(v)
                tiene_clave = bool(entry.pop("clave", None) or entry.pop("password", None))
                entry.pop("access_token", None)
                entry.pop("refresh_token", None)
                entry.pop("token", None)
                if tiene_clave:
                    entry["tiene_clave_guardada"] = True
                plat_safe[k] = entry
            else:
                plat_safe[k] = v
        res["plataformas_cuentas"] = plat_safe
    reg_map: Dict[str, bool] = {}
    if isinstance(res.get("plataformas_registradas"), dict):
        for rk, rv in res["plataformas_registradas"].items():
            reg_map[str(rk)] = bool(rv)
    if isinstance(res.get("plataformas_cuentas"), dict):
        for pk, pv in res["plataformas_cuentas"].items():
            if isinstance(pv, dict) and str(pk) not in reg_map:
                reg_map[str(pk)] = bool(pv.get("registrada"))
    res["plataformas_registradas"] = reg_map
    if "nombre" not in res and res.get("nombre_usuario"):
        res["nombre"] = res["nombre_usuario"]
    return res


def get_usuarios_db():
    """Retorna la base de datos nueva de usuarios en MongoDB (`Usuarios_App`)."""
    client = get_mongo_client()
    return client[USERS_DB_NAME]


def get_usuarios_collection():
    """Retorna la colección `Usuarios` dentro de `Usuarios_App`."""
    return get_usuarios_db()[USERS_COLLECTION_NAME]


def init_usuarios_db():
    """Crea la base de datos `Usuarios_App`, su colección con esquema e índices base."""
    db = get_usuarios_db()
    if USERS_COLLECTION_NAME not in db.list_collection_names():
        try:
            db.create_collection(USERS_COLLECTION_NAME, validator=USUARIOS_VALIDATOR)
            logger.info(f"Colección {USERS_DB_NAME}.{USERS_COLLECTION_NAME} creada con validador.")
        except CollectionInvalid:
            pass
    else:
        db.command("collMod", USERS_COLLECTION_NAME, validator=USUARIOS_VALIDATOR)

    coll = db[USERS_COLLECTION_NAME]
    coll.create_index([("nombre_usuario", ASCENDING)], unique=True)
    coll.create_index([("correo_personal", ASCENDING)], unique=True)
    coll.create_index([("usuario_id", ASCENDING)], unique=True, sparse=True)
    return coll


def db_verificar_disponibilidad(nombre_usuario: str = "", correo_personal: str = "") -> Dict[str, Any]:
    """Verifica si `nombre_usuario` y `correo_personal` están disponibles en MongoDB."""
    coll = init_usuarios_db()
    nombre = (nombre_usuario or "").strip()
    correo = (correo_personal or "").strip().lower()

    nombre_ocupado = False
    correo_ocupado = False

    if nombre:
        nombre_ocupado = bool(
            coll.find_one({"nombre_usuario": {"$regex": f"^{re.escape(nombre)}$", "$options": "i"}})
        )
    if correo:
        correo_ocupado = bool(
            coll.find_one({"correo_personal": {"$regex": f"^{re.escape(correo)}$", "$options": "i"}})
        )

    motivos = []
    if nombre_ocupado:
        motivos.append("Ese nombre de usuario ya está registrado.")
    if correo_ocupado:
        motivos.append("Ese correo personal ya está registrado.")

    return {
        "disponible": not (nombre_ocupado or correo_ocupado),
        "nombre_disponible": not nombre_ocupado,
        "correo_disponible": not correo_ocupado,
        "detalle": " ".join(motivos),
    }


def _validar_flujo_oauth_si_existe(oauth_flow_id: str, correo_vacantes: str, correo_personal: str) -> bool:
    if es_mismo_correo_personal(correo_vacantes, correo_personal):
        raise HTTPException(
            status_code=400,
            detail="El correo para vacantes no puede ser igual a tu correo personal.",
        )

    fid = (oauth_flow_id or "").strip()
    if fid and fid in OAUTH_FLOWS_MAP:
        flow = OAUTH_FLOWS_MAP[fid]
        if flow.get("status") != "done" or flow.get("ok") is not True:
            raise HTTPException(
                status_code=400,
                detail="La autorización OAuth del correo para vacantes no fue completada.",
            )
        correo_flow = (flow.get("correo_autorizado") or "").strip().lower()
        if correo_flow and correo_flow != correo_vacantes.strip().lower():
            raise HTTPException(
                status_code=400,
                detail="El correo para vacantes no coincide con la cuenta autorizada vía OAuth.",
            )
        return True

    return bool(fid)


def db_registrar_usuario(req: RegistroUsuarioRequest) -> Dict[str, Any]:
    """Inserta un usuario nuevo en `Usuarios_App.Usuarios` validando unicidad y OAuth."""
    nombre_limpio = (req.nombre_usuario or "").strip()
    correo_pers_limpio = (req.correo_personal or "").strip().lower()
    correo_vac_limpio = (req.correo_vacantes or "").strip().lower()
    telefono_limpio = (req.telefono_whatsapp or "").strip()
    linkedin_limpio = (req.url_linkedin or "").strip()
    password = req.password or ""

    if len(nombre_limpio) < 2:
        raise HTTPException(status_code=400, detail="El nombre de usuario debe tener al menos 2 caracteres.")
    if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", correo_pers_limpio):
        raise HTTPException(status_code=400, detail="El correo personal no tiene un formato válido.")
    if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", correo_vac_limpio):
        raise HTTPException(status_code=400, detail="El correo para vacantes no tiene un formato válido.")
    if len(password.strip()) < 4:
        raise HTTPException(status_code=400, detail="La contraseña debe tener al menos 4 caracteres.")

    verificado = _validar_flujo_oauth_si_existe(req.oauth_flow_id or "", correo_vac_limpio, correo_pers_limpio)

    coll = init_usuarios_db()
    disp = db_verificar_disponibilidad(nombre_limpio, correo_pers_limpio)
    if not disp["disponible"]:
        raise HTTPException(status_code=409, detail=disp["detalle"])

    nombres_limpio = " ".join((req.nombres or "").split())
    apellidos_limpio = " ".join((req.apellidos or "").split())
    nombre_comp_limpio = " ".join(x for x in (nombres_limpio, apellidos_limpio) if x).strip()
    genero_limpio = _normalizar_genero_input(req.genero)
    fecha_nac_limpia = _validar_fecha_nacimiento_input(req.fecha_nacimiento)
    tipo_doc_limpio = _normalizar_tipo_documento(req.tipo_documento)
    num_doc_limpio = _normalizar_numero_documento(req.numero_documento, tipo_doc_limpio)
    if num_doc_limpio and not tipo_doc_limpio:
        tipo_doc_limpio = "Cédula" if re.match(r"^\d{11}$", num_doc_limpio) else "Pasaporte"
    nacionalidad_limpia = _normalizar_nacionalidad(req.nacionalidad)
    cats_limpias = _normalizar_categorias_interes(req.categorias_interes)

    ahora = datetime.now(timezone.utc).isoformat()
    doc = {
        "usuario_id": f"usr_{uuid.uuid4().hex[:12]}",
        "nombre_usuario": nombre_limpio,
        "nombres": nombres_limpio,
        "apellidos": apellidos_limpio,
        "nombre_completo": nombre_comp_limpio,
        "correo_personal": correo_pers_limpio,
        "correo_vacantes": correo_vac_limpio,
        "telefono_whatsapp": telefono_limpio,
        "url_linkedin": linkedin_limpio,
        "tipo_usuario": "default",
        "curriculums_ids": [],
        "vacantes_aplicadas_ids": [],
        "vacantes_con_respuesta_ids": [],
        "vacantes_sin_respuesta_ids": [],
        "password_hash": _hash_password(password),
        "oauth_proveedor": (req.oauth_proveedor or "").strip().lower(),
        "correo_vacantes_verificado": bool(verificado or req.oauth_proveedor),
        "genero": genero_limpio,
        "fecha_nacimiento": fecha_nac_limpia,
        "tipo_documento": tipo_doc_limpio or "Cédula",
        "numero_documento": num_doc_limpio,
        "cedula": num_doc_limpio,
        "nacionalidad": nacionalidad_limpia,
        "provincia": (req.provincia or "").strip(),
        "ciudad": (req.ciudad or "").strip(),
        "sector": "",
        "direccion_calle": "",
        "estado_civil": "",
        "nivel_academico": "",
        "nivel_informatica": "",
        "disponibilidad_inicio": "",
        "horario_disponible": "",
        "jornada_trabajo": "",
        "salario_minimo": "",
        "licencia_conducir": "",
        "vehiculo_propio": False,
        "puede_viajar_interior": False,
        "puede_viajar_extranjero": False,
        "idiomas": ["Español"],
        "clave_empleateya": "",
        "categorias_interes": cats_limpias,
        "plataformas_cuentas": {},
        "plataformas_registradas": {},
        "created_at": ahora,
        "updated_at": ahora,
    }

    try:
        ins = coll.insert_one(doc)
        guardado = coll.find_one({"_id": ins.inserted_id})
        return _serializar_usuario(guardado or doc)
    except DuplicateKeyError as exc:
        msg = str(exc)
        if "nombre_usuario" in msg:
            raise HTTPException(status_code=409, detail="Ese nombre de usuario ya está registrado.")
        if "correo_personal" in msg:
            raise HTTPException(status_code=409, detail="Ese correo personal ya está registrado.")
        raise HTTPException(status_code=409, detail="El usuario ya existe en la base de datos.")


def db_actualizar_correo_vacantes(usuario_id: str, req: ActualizarCorreoVacantesRequest) -> Dict[str, Any]:
    """Actualiza el correo autorizado para vacantes de un usuario ya guardado."""
    uid = (usuario_id or "").strip()
    correo_vac_limpio = (req.correo_vacantes or "").strip().lower()
    if not uid or not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", correo_vac_limpio):
        raise HTTPException(status_code=400, detail="Datos inválidos para actualizar correo para vacantes.")

    coll = init_usuarios_db()
    existente = coll.find_one({"usuario_id": uid})
    if not existente:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    verificado = _validar_flujo_oauth_si_existe(
        req.oauth_flow_id or "",
        correo_vac_limpio,
        existente.get("correo_personal") or "",
    )

    ahora = datetime.now(timezone.utc).isoformat()
    coll.update_one(
        {"usuario_id": uid},
        {
            "$set": {
                "correo_vacantes": correo_vac_limpio,
                "oauth_proveedor": (req.oauth_proveedor or "").strip().lower(),
                "correo_vacantes_verificado": bool(verificado or req.oauth_proveedor),
                "updated_at": ahora,
            }
        },
    )
    actualizado = coll.find_one({"usuario_id": uid})
    return _serializar_usuario(actualizado or existente)


@router.post("/disponibilidad")
def verificar_disponibilidad_usuario(req: DisponibilidadUsuarioRequest):
    """Comprueba si nombre_usuario y correo_personal están disponibles antes de OAuth."""
    return db_verificar_disponibilidad(req.nombre_usuario or "", req.correo_personal or "")


@router.post("/registro")
def registrar_usuario_endpoint(req: RegistroUsuarioRequest):
    """Guarda el usuario registrado en `Usuarios_App.Usuarios` (MongoDB)."""
    usuario = db_registrar_usuario(req)
    token = crear_token_sesion(usuario["usuario_id"])
    return {"ok": True, "usuario": usuario, "token": token}


def _buscar_usuario_por_correo_personal(coll, correo: str) -> Optional[Dict[str, Any]]:
    limpio = (correo or "").strip().lower()
    if not limpio:
        return None
    doc = coll.find_one({"correo_personal": {"$regex": f"^{re.escape(limpio)}$", "$options": "i"}})
    if doc:
        return doc

    # Respaldo canónico (puntos/+alias en Gmail)
    canon = normalizar_correo_canonico(limpio)
    if "@" in limpio and limpio.split("@", 1)[1] in ("gmail.com", "googlemail.com"):
        for cand in coll.find({"correo_personal": {"$regex": "@(gmail|googlemail)\\.com$", "$options": "i"}}):
            if normalizar_correo_canonico(cand.get("correo_personal") or "") == canon:
                return cand
    return None


def db_autenticar_usuario(email: str, password: str) -> Tuple[Dict[str, Any], str]:
    """Autentica por correo personal y contraseña contra MongoDB `Usuarios_App.Usuarios`."""
    correo = (email or "").strip().lower()
    pw = password or ""
    if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", correo) or not pw.strip():
        raise HTTPException(status_code=400, detail="Ingresa tu email y contraseña válidos.")

    coll = init_usuarios_db()
    doc = _buscar_usuario_por_correo_personal(coll, correo)
    if not doc or not _verify_password(pw, doc.get("password_hash") or ""):
        raise HTTPException(status_code=401, detail="Correo o contraseña incorrectos.")

    ahora = datetime.now(timezone.utc).isoformat()
    coll.update_one(
        {"_id": doc["_id"]},
        {"$set": {"last_login_at": ahora, "updated_at": ahora}},
    )
    doc["last_login_at"] = ahora
    doc["updated_at"] = ahora
    usr = _serializar_usuario(doc)
    token = crear_token_sesion(usr["usuario_id"])
    return usr, token


def db_login_usuario_google(email_google: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Busca un usuario existente por su correo verificado de Google OAuth."""
    correo = (email_google or "").strip().lower()
    if not correo:
        return None, ""

    coll = init_usuarios_db()
    doc = _buscar_usuario_por_correo_personal(coll, correo)
    if not doc:
        return None, ""

    ahora = datetime.now(timezone.utc).isoformat()
    coll.update_one(
        {"_id": doc["_id"]},
        {"$set": {"last_login_at": ahora, "updated_at": ahora}},
    )
    doc["last_login_at"] = ahora
    doc["updated_at"] = ahora
    usr = _serializar_usuario(doc)
    token = crear_token_sesion(usr["usuario_id"])
    return usr, token


@router.post("/login")
def login_usuario_endpoint(req: LoginUsuarioRequest):
    """Inicia sesión con correo personal y contraseña verificados contra MongoDB."""
    usuario, token = db_autenticar_usuario(req.email, req.password)
    return {"ok": True, "usuario": usuario, "token": token}


@router.get("/me")
def obtener_usuario_sesion_endpoint(authorization: Optional[str] = Header(default=None)):
    """Valida el Bearer token de sesión y devuelve el usuario actual de MongoDB."""
    auth_val = (authorization or "").strip()
    if not auth_val.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Sesión no proporcionada o inválida.")
    token = auth_val.split(" ", 1)[1].strip()
    uid = verificar_token_sesion(token)
    if not uid:
        raise HTTPException(status_code=401, detail="Tu sesión expiró o no es válida.")

    coll = init_usuarios_db()
    doc = coll.find_one({"usuario_id": uid})
    if not doc:
        raise HTTPException(status_code=401, detail="Usuario no encontrado.")
    return {"ok": True, "usuario": _serializar_usuario(doc)}


@router.put("/{usuario_id}/correo_vacantes")
def actualizar_correo_vacantes_endpoint(usuario_id: str, req: ActualizarCorreoVacantesRequest):
    """Permite cambiar el correo OAuth para vacantes tras el alta inicial."""
    usuario = db_actualizar_correo_vacantes(usuario_id, req)
    return {"ok": True, "usuario": usuario}


def db_actualizar_perfil_datos(usuario_id: str, req: ActualizarPerfilDatosRequest) -> Dict[str, Any]:
    """Actualiza datos personales de perfil del usuario (género, fecha de nacimiento, ubicación)."""
    uid = (usuario_id or "").strip()
    if not uid:
        raise HTTPException(status_code=400, detail="usuario_id requerido.")

    coll = init_usuarios_db()
    existente = coll.find_one({"usuario_id": uid})
    if not existente:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    set_fields: Dict[str, Any] = {"updated_at": datetime.now(timezone.utc).isoformat()}
    if req.nombres is not None:
        set_fields["nombres"] = " ".join(req.nombres.split())
    if req.apellidos is not None:
        set_fields["apellidos"] = " ".join(req.apellidos.split())
    if req.nombres is not None or req.apellidos is not None:
        nom_act = set_fields.get("nombres", existente.get("nombres") or "")
        ape_act = set_fields.get("apellidos", existente.get("apellidos") or "")
        set_fields["nombre_completo"] = " ".join(x for x in (nom_act, ape_act) if x).strip()
    if req.genero is not None:
        set_fields["genero"] = _normalizar_genero_input(req.genero)
    if req.fecha_nacimiento is not None:
        set_fields["fecha_nacimiento"] = _validar_fecha_nacimiento_input(req.fecha_nacimiento)
    if req.tipo_documento is not None:
        set_fields["tipo_documento"] = _normalizar_tipo_documento(req.tipo_documento)
    raw_doc_input = req.numero_documento if req.numero_documento is not None else req.cedula
    if raw_doc_input is not None:
        tipo_doc_ref = set_fields.get("tipo_documento", existente.get("tipo_documento") or "")
        num_doc_val = _normalizar_numero_documento(raw_doc_input, tipo_doc_ref)
        set_fields["numero_documento"] = num_doc_val
        set_fields["cedula"] = num_doc_val
        if num_doc_val and not tipo_doc_ref:
            set_fields["tipo_documento"] = "Cédula" if re.match(r"^\d{11}$", num_doc_val) else "Pasaporte"
    if req.nacionalidad is not None:
        set_fields["nacionalidad"] = _normalizar_nacionalidad(req.nacionalidad)
    if req.provincia is not None:
        set_fields["provincia"] = req.provincia.strip()
    if req.ciudad is not None:
        set_fields["ciudad"] = req.ciudad.strip()
    for campo_str in (
        "sector",
        "direccion_calle",
        "estado_civil",
        "nivel_academico",
        "nivel_informatica",
        "disponibilidad_inicio",
        "horario_disponible",
        "jornada_trabajo",
        "salario_minimo",
        "licencia_conducir",
    ):
        val_str = getattr(req, campo_str, None)
        if val_str is not None:
            set_fields[campo_str] = str(val_str).strip()
    for campo_bool in ("vehiculo_propio", "puede_viajar_interior", "puede_viajar_extranjero"):
        val_bool = getattr(req, campo_bool, None)
        if val_bool is not None:
            set_fields[campo_bool] = bool(val_bool)
    if req.idiomas is not None:
        set_fields["idiomas"] = [str(x).strip() for x in req.idiomas if str(x).strip()]
    if req.categorias_interes is not None:
        set_fields["categorias_interes"] = _normalizar_categorias_interes(req.categorias_interes)
    if req.telefono_whatsapp is not None:
        set_fields["telefono_whatsapp"] = req.telefono_whatsapp.strip()
    if req.url_linkedin is not None:
        set_fields["url_linkedin"] = req.url_linkedin.strip()

    coll.update_one({"_id": existente["_id"]}, {"$set": set_fields})
    actualizado = coll.find_one({"_id": existente["_id"]})
    return _serializar_usuario(actualizado or existente)


def db_asegurar_campos_empleateya_usuario(
    usuario_id: str,
    defaults_extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Agrega en MongoDB solo los campos faltantes requeridos por Empléate Ya sin sobrescribir valores ya llenos."""
    uid = (usuario_id or "").strip()
    if not uid:
        raise HTTPException(status_code=400, detail="usuario_id requerido.")

    coll = init_usuarios_db()
    existente = coll.find_one({"usuario_id": uid})
    if not existente:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    plantilla: Dict[str, Any] = {
        "nombres": "",
        "apellidos": "",
        "nombre_completo": "",
        "tipo_documento": "Cédula",
        "numero_documento": "",
        "cedula": "",
        "nacionalidad": "",
        "provincia": "",
        "ciudad": "",
        "sector": "",
        "direccion_calle": "",
        "estado_civil": "",
        "nivel_academico": "",
        "nivel_informatica": "",
        "disponibilidad_inicio": "",
        "horario_disponible": "",
        "jornada_trabajo": "",
        "salario_minimo": "",
        "licencia_conducir": "",
        "vehiculo_propio": False,
        "puede_viajar_interior": False,
        "puede_viajar_extranjero": False,
        "idiomas": ["Español"],
        "clave_empleateya": "",
    }
    if defaults_extra:
        plantilla.update(defaults_extra)

    faltantes_set: Dict[str, Any] = {}
    for k, val_def in plantilla.items():
        if k not in existente or existente.get(k) is None:
            faltantes_set[k] = val_def
        elif isinstance(val_def, str) and not str(existente.get(k) or "").strip() and val_def:
            faltantes_set[k] = val_def
        elif isinstance(val_def, list) and not existente.get(k) and val_def:
            faltantes_set[k] = val_def

    if faltantes_set:
        faltantes_set["updated_at"] = datetime.now(timezone.utc).isoformat()
        coll.update_one({"_id": existente["_id"]}, {"$set": faltantes_set})

    actualizado = coll.find_one({"_id": existente["_id"]})
    return _serializar_usuario(actualizado or existente, incluir_credenciales_plataforma=True)


@router.put("/{usuario_id}/perfil_datos")
def actualizar_perfil_datos_endpoint(usuario_id: str, req: ActualizarPerfilDatosRequest):
    """Guarda género, fecha de nacimiento y ubicación para completar formularios en portales."""
    usuario = db_actualizar_perfil_datos(usuario_id, req)
    return {"ok": True, "usuario": usuario}


@router.get("/{usuario_id}/plataformas")
def obtener_plataformas_usuario_endpoint(usuario_id: str):
    """Retorna el estado guardado de cuentas en plataformas externas para el usuario."""
    usuario = db_obtener_usuario_por_id(usuario_id)
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    return {
        "ok": True,
        "usuario_id": usuario.get("usuario_id"),
        "correo_vacantes": usuario.get("correo_vacantes", ""),
        "plataformas_cuentas": usuario.get("plataformas_cuentas") or {},
        "plataformas_registradas": usuario.get("plataformas_registradas") or {},
        "tiene_numero_documento": bool(usuario.get("tiene_numero_documento")),
        "numero_documento_mascara": usuario.get("numero_documento_mascara") or "",
        "tipo_documento": usuario.get("tipo_documento") or "",
        "nacionalidad": usuario.get("nacionalidad") or "",
        "genero": usuario.get("genero") or "",
        "fecha_nacimiento": usuario.get("fecha_nacimiento") or "",
        "nombres": usuario.get("nombres") or "",
        "apellidos": usuario.get("apellidos") or "",
        "provincia": usuario.get("provincia") or "",
        "ciudad": usuario.get("ciudad") or "",
    }


def db_obtener_usuario_por_id(
    usuario_id: str,
    incluir_credenciales_plataforma: bool = False,
) -> Optional[Dict[str, Any]]:
    """Busca un usuario en `Usuarios_App.Usuarios` por su `usuario_id` y lo serializa."""
    uid = (usuario_id or "").strip()
    if not uid:
        return None
    coll = init_usuarios_db()
    doc = coll.find_one({"usuario_id": uid})
    if not doc:
        return None
    return _serializar_usuario(doc, incluir_credenciales_plataforma=incluir_credenciales_plataforma)


def db_usuario_registrado_en_plataforma(
    usuario_doc: Optional[Dict[str, Any]],
    plataforma: str,
    email_esperado: Optional[str] = None,
) -> bool:
    """
    Lee el booleano persistido en MongoDB que indica si el usuario ya se registró en `plataforma`
    (`plataformas_registradas.<plat>` o `plataformas_cuentas.<plat>.registrada`).
    """
    if not isinstance(usuario_doc, dict):
        return False
    plat = re.sub(r"[^a-zA-Z0-9_]+", "_", (plataforma or "").strip().lower())
    if not plat:
        return False
    plat_cuentas = ((usuario_doc.get("plataformas_cuentas") or {}).get(plat) or {})
    if email_esperado and plat in ("trabajosdiarios", "chiripas", "computrabajo", "aldaba") and isinstance(plat_cuentas, dict):
        correo_guardado = (plat_cuentas.get("correo_usado") or "").strip().lower()
        if correo_guardado and correo_guardado != email_esperado.strip().lower():
            return False
    plat_regs = usuario_doc.get("plataformas_registradas")
    if isinstance(plat_regs, dict) and plat in plat_regs:
        return bool(plat_regs.get(plat))
    if isinstance(plat_cuentas, dict):
        return bool(plat_cuentas.get("registrada"))
    return False


def db_guardar_estado_plataforma(
    usuario_id: str,
    plataforma: str,
    estado_data: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """
    Persiste el estado de cuenta de una plataforma externa en `Usuarios_App.Usuarios`,
    incluyendo el booleano `plataformas_registradas.<plat>`, `nombre_portal` y `clave`.
    """
    uid = (usuario_id or "").strip()
    plat = re.sub(r"[^a-zA-Z0-9_]+", "_", (plataforma or "").strip().lower())
    if not uid or not plat or not isinstance(estado_data, dict):
        return None

    coll = init_usuarios_db()
    existente = coll.find_one({"usuario_id": uid})
    if not existente:
        return None

    ahora = datetime.now(timezone.utc).isoformat()
    sanitizado = {
        k: v
        for k, v in estado_data.items()
        if k not in ("password_hash", "access_token", "refresh_token", "token", "forzar_reset_registro")
    }
    if not sanitizado.get("nombre_portal"):
        sanitizado["nombre_portal"] = resolver_nombre_portal(plat)

    plat_prev = ((existente.get("plataformas_cuentas") or {}).get(plat) or {})
    reg_prev_map = existente.get("plataformas_registradas") if isinstance(existente.get("plataformas_registradas"), dict) else {}
    ya_estaba_registrada = bool(reg_prev_map.get(plat)) or (isinstance(plat_prev, dict) and bool(plat_prev.get("registrada")))
    registrada_bool = bool(sanitizado.get("registrada")) or (
        ya_estaba_registrada and not bool(estado_data.get("forzar_reset_registro"))
    )
    sanitizado["registrada"] = registrada_bool

    # Normalizar clave si llegó como `password` o `clave` y preservar la previa si no se envió una nueva
    clave_nueva = sanitizado.pop("password", None) or sanitizado.get("clave")
    if isinstance(clave_nueva, str) and clave_nueva.strip():
        sanitizado["clave"] = clave_nueva
    else:
        sanitizado.pop("clave", None)
        if isinstance(plat_prev, dict) and plat_prev.get("clave"):
            sanitizado["clave"] = plat_prev["clave"]

    sanitizado["updated_at"] = ahora

    set_doc: Dict[str, Any] = {
        "updated_at": ahora,
    }
    # Garantizar que `plataformas_cuentas` y `plataformas_registradas` existan como objetos aunque el doc sea previo.
    if not isinstance(existente.get("plataformas_cuentas"), dict):
        actual_map = dict(existente.get("plataformas_cuentas") or {})
        actual_map[plat] = sanitizado
        set_doc["plataformas_cuentas"] = actual_map
    else:
        set_doc[f"plataformas_cuentas.{plat}"] = sanitizado

    if not isinstance(existente.get("plataformas_registradas"), dict):
        reg_actual = dict(reg_prev_map)
        for pk, pv in (existente.get("plataformas_cuentas") or {}).items():
            if isinstance(pv, dict) and str(pk) not in reg_actual:
                reg_actual[str(pk)] = bool(pv.get("registrada"))
        reg_actual[plat] = registrada_bool
        set_doc["plataformas_registradas"] = reg_actual
    else:
        set_doc[f"plataformas_registradas.{plat}"] = registrada_bool

    coll.update_one({"_id": existente["_id"]}, {"$set": set_doc})
    actualizado = coll.find_one({"_id": existente["_id"]})
    return _serializar_usuario(actualizado or existente)


def db_registrar_vacante_aplicada(usuario_id: str, id_oferta: Any) -> Optional[Dict[str, Any]]:
    """Registra una vacante aplicada en `vacantes_aplicadas_ids` sin duplicar."""
    uid = (usuario_id or "").strip()
    oferta_str = str(id_oferta or "").strip()
    if not uid or uid == "default_user" or not oferta_str:
        return None

    coll = init_usuarios_db()
    existente = coll.find_one({"usuario_id": uid})
    if not existente:
        return None

    ahora = datetime.now(timezone.utc).isoformat()
    coll.update_one(
        {"_id": existente["_id"]},
        {
            "$addToSet": {"vacantes_aplicadas_ids": oferta_str},
            "$set": {"updated_at": ahora},
        },
    )
    actualizado = coll.find_one({"_id": existente["_id"]})
    return _serializar_usuario(actualizado or existente)


def db_vincular_curriculum_usuario(
    usuario_id: str,
    cv_id: Any,
    url_linkedin: str = "",
) -> Optional[Dict[str, Any]]:
    """Registra el `cv_id` en `Usuarios_App.Usuarios.curriculums_ids` sin duplicar."""
    uid = (usuario_id or "").strip()
    if not uid or uid == "default_user" or cv_id is None:
        return None

    coll = init_usuarios_db()
    existente = coll.find_one({"usuario_id": uid})
    if not existente:
        return None

    ahora = datetime.now(timezone.utc).isoformat()
    update_doc: Dict[str, Any] = {
        "$addToSet": {"curriculums_ids": cv_id},
        "$set": {"updated_at": ahora},
    }
    linkedin_clean = (url_linkedin or "").strip()
    if linkedin_clean and not (existente.get("url_linkedin") or "").strip():
        update_doc["$set"]["url_linkedin"] = linkedin_clean

    coll.update_one({"_id": existente["_id"]}, update_doc)
    actualizado = coll.find_one({"_id": existente["_id"]})
    return _serializar_usuario(actualizado or existente)


def insertar_ejemplo_prueba() -> Dict[str, Any]:
    """Inserta o retorna un registro de ejemplo de usuario en `Usuarios_App.Usuarios`."""
    coll = init_usuarios_db()
    ahora = datetime.now(timezone.utc).isoformat()

    ejemplo = {
        "usuario_id": "default_user",
        "nombre_usuario": "alfred_varela_prueba",
        "correo_personal": "alfred.personal.prueba@ejemplo.com",
        "correo_vacantes": "quind12345@gmail.com",
        "telefono_whatsapp": "+1 849 282 2458",
        "url_linkedin": "https://www.linkedin.com/in/alfred-varela-prueba",
        "tipo_usuario": "default",
        "curriculums_ids": [1, "6aff393cdb9a135462dfd627"],
        "vacantes_aplicadas_ids": ["3112588", "3111241", "3115887"],
        "vacantes_con_respuesta_ids": ["3112588"],
        "vacantes_sin_respuesta_ids": ["3111241", "3115887"],
        "created_at": ahora,
        "updated_at": ahora,
    }

    existente = coll.find_one({"nombre_usuario": ejemplo["nombre_usuario"]})
    if existente:
        res = dict(existente)
        res["_id"] = str(res["_id"])
        return res

    ins = coll.insert_one(ejemplo)
    doc = coll.find_one({"_id": ins.inserted_id})
    res = dict(doc)
    res["_id"] = str(res["_id"])
    return res


if __name__ == "__main__":
    import json

    logging.basicConfig(level=logging.INFO)
    doc_creado = insertar_ejemplo_prueba()
    db_names = get_mongo_client().list_database_names()
    print("BASES_DE_DATOS:", db_names)
    print("DOCUMENTO_PRUEBA:", json.dumps(doc_creado, ensure_ascii=False, indent=2))
