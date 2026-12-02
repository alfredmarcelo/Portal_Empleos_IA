import os
import logging
from datetime import datetime, timezone
from typing import Dict, Any

from pymongo import ASCENDING
from pymongo.errors import CollectionInvalid

from curriculums_db import get_mongo_client

logger = logging.getLogger("UsuariosDB")

USERS_DB_NAME = os.getenv("MONGO_USERS_DB_NAME", "Usuarios_App")
USERS_COLLECTION_NAME = "Usuarios"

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
            "created_at": {"bsonType": "string"},
            "updated_at": {"bsonType": "string"},
        },
    }
}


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
