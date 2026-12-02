import os
import time
import logging
from typing import Dict, Any, List, Optional
from datetime import datetime
from bson import ObjectId
from pymongo import MongoClient, ASCENDING, DESCENDING
from fastapi import APIRouter, HTTPException, Query, Body
from pydantic import BaseModel

logger = logging.getLogger("CurriculumsDB")

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017/")
DB_NAME = os.getenv("MONGO_DB_NAME", "Curriculums_App")
COLLECTION_NAME = "Curriculums"

router = APIRouter(prefix="/api/curriculums", tags=["Curriculums MongoDB"])

_mongo_client: Optional[MongoClient] = None

def get_mongo_client() -> MongoClient:
    global _mongo_client
    if _mongo_client is None:
        try:
            _mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000)
            # Validar conexión
            _mongo_client.admin.command('ping')
            logger.info(f"Conexión exitosa a MongoDB en {MONGO_URI}")
        except Exception as e:
            logger.error(f"Error conectando a MongoDB en {MONGO_URI}: {e}")
            raise
    return _mongo_client

def get_curriculums_collection():
    client = get_mongo_client()
    db = client[DB_NAME]
    coll = db[COLLECTION_NAME]
    return coll

def init_curriculums_db():
    """Inicializa la colección de Curriculums y crea los índices en MongoDB."""
    try:
        coll = get_curriculums_collection()
        # Crear índices para búsquedas rápidas
        coll.create_index([("usuario_id", ASCENDING)])
        coll.create_index([("id", ASCENDING)])
        coll.create_index([("updated_at", DESCENDING)])
    except Exception as e:
        logger.warning(f"Aviso al inicializar colección Curriculums en MongoDB: {e}")

def serialize_cv(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Normaliza un documento de MongoDB para consumo en frontend JSON."""
    if not doc:
        return {}
    res = dict(doc)
    if "_id" in res:
        res["_id"] = str(res["_id"])
    if "id" not in res or res["id"] is None:
        res["id"] = res["_id"]
    return res

def find_cv_query(cv_id: Any, usuario_id: str = "default_user") -> Dict[str, Any]:
    """Crea una query flexible para encontrar un CV por ID numérico, string o ObjectId de MongoDB."""
    or_clauses = [{"id": cv_id}]
    
    # Intentar como entero si es numérico
    try:
        or_clauses.append({"id": int(cv_id)})
    except (ValueError, TypeError):
        pass

    # Intentar como string
    try:
        or_clauses.append({"id": str(cv_id)})
    except Exception:
        pass

    # Intentar como ObjectId
    if isinstance(cv_id, str) and ObjectId.is_valid(cv_id):
        or_clauses.append({"_id": ObjectId(cv_id)})
    elif isinstance(cv_id, ObjectId):
        or_clauses.append({"_id": cv_id})

    return {
        "usuario_id": usuario_id,
        "$or": or_clauses
    }

# --- Funciones de servicio MongoDB ---

def db_list_curriculums(usuario_id: str = "default_user") -> List[Dict[str, Any]]:
    coll = get_curriculums_collection()
    docs = list(coll.find({"usuario_id": usuario_id}).sort([("principal", DESCENDING), ("updated_at", DESCENDING), ("id", ASCENDING)]))
    return [serialize_cv(d) for d in docs]

def db_get_curriculum(cv_id: Any, usuario_id: str = "default_user") -> Optional[Dict[str, Any]]:
    coll = get_curriculums_collection()
    query = find_cv_query(cv_id, usuario_id)
    doc = coll.find_one(query)
    return serialize_cv(doc) if doc else None

def db_save_curriculum(cv_data: Dict[str, Any], usuario_id: str = "default_user") -> Dict[str, Any]:
    coll = get_curriculums_collection()
    now = datetime.utcnow().isoformat()
    doc = dict(cv_data)
    
    doc["usuario_id"] = usuario_id
    doc["updated_at"] = now
    
    # Si tiene id, comprobar si existe para actualizar o insertar
    cv_id = doc.get("id")
    if cv_id is not None:
        query = find_cv_query(cv_id, usuario_id)
        existing = coll.find_one(query)
        if existing:
            # Mantener created_at original
            doc["created_at"] = existing.get("created_at", now)
            # Remover _id de actualización si existe para no chocar con inmutable _id
            doc_to_set = {k: v for k, v in doc.items() if k != "_id"}
            coll.update_one({"_id": existing["_id"]}, {"$set": doc_to_set})
            updated = coll.find_one({"_id": existing["_id"]})
            return serialize_cv(updated)
    
    # Nuevo currículum
    if not cv_id:
        doc["id"] = int(time.time() * 1000)
    doc["created_at"] = now
    doc["principal"] = bool(doc.get("principal", False))
    
    # Remover _id si viene en blanco o no es ObjectId
    if "_id" in doc and (doc["_id"] is None or isinstance(doc["_id"], str)):
        del doc["_id"]
        
    res = coll.insert_one(doc)
    doc["_id"] = str(res.inserted_id)
    return serialize_cv(doc)

def db_update_curriculum(cv_id: Any, updates: Dict[str, Any], usuario_id: str = "default_user") -> Optional[Dict[str, Any]]:
    coll = get_curriculums_collection()
    query = find_cv_query(cv_id, usuario_id)
    existing = coll.find_one(query)
    if not existing:
        return None
    
    clean_updates = {k: v for k, v in updates.items() if k not in ["_id", "usuario_id", "created_at"]}
    clean_updates["updated_at"] = datetime.utcnow().isoformat()
    
    coll.update_one({"_id": existing["_id"]}, {"$set": clean_updates})
    updated = coll.find_one({"_id": existing["_id"]})
    return serialize_cv(updated)

def db_delete_curriculum(cv_id: Any, usuario_id: str = "default_user") -> bool:
    coll = get_curriculums_collection()
    query = find_cv_query(cv_id, usuario_id)
    res = coll.delete_one(query)
    return res.deleted_count > 0

def db_set_principal_curriculum(cv_id: Any, usuario_id: str = "default_user") -> bool:
    coll = get_curriculums_collection()
    query = find_cv_query(cv_id, usuario_id)
    existing = coll.find_one(query)
    if not existing:
        return False
    
    # Poner principal=False en todos los CVs del usuario
    coll.update_many({"usuario_id": usuario_id}, {"$set": {"principal": False, "updated_at": datetime.utcnow().isoformat()}})
    # Poner principal=True en el CV seleccionado
    coll.update_one({"_id": existing["_id"]}, {"$set": {"principal": True, "updated_at": datetime.utcnow().isoformat()}})
    return True

# --- Modelos Pydantic para la API ---

class CurriculumPayload(BaseModel):
    id: Optional[Any] = None
    usuario_id: Optional[str] = "default_user"
    nombre: Optional[str] = "Nuevo Curriculum"
    profesion: Optional[str] = "Profesional"
    fecha: Optional[str] = "Actualizado hoy"
    principal: Optional[bool] = False
    datos: Optional[Dict[str, Any]] = None

# --- Rutas FastAPI ---

@router.get("")
@router.get("/")
def get_curriculums(usuario_id: str = Query("default_user")):
    """Obtiene todos los currículums almacenados en MongoDB para el usuario."""
    try:
        cvs = db_list_curriculums(usuario_id)
        return {
            "status": "success",
            "count": len(cvs),
            "curriculums": cvs
        }
    except Exception as e:
        logger.error(f"Error al obtener curriculums de MongoDB: {e}")
        raise HTTPException(status_code=500, detail=f"Error conectando a MongoDB: {str(e)}")

@router.get("/{cv_id}")
def get_single_curriculum(cv_id: str, usuario_id: str = Query("default_user")):
    """Obtiene un currículum específico por su ID desde MongoDB."""
    try:
        cv = db_get_curriculum(cv_id, usuario_id)
        if not cv:
            raise HTTPException(status_code=404, detail="Currículum no encontrado en MongoDB")
        return {
            "status": "success",
            "curriculum": cv
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error al obtener currículum {cv_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("")
@router.post("/")
def create_or_save_curriculum(payload: CurriculumPayload, usuario_id: str = Query("default_user")):
    """Crea o guarda un nuevo currículum en MongoDB."""
    try:
        data = payload.model_dump()
        saved = db_save_curriculum(data, usuario_id=usuario_id)
        return {
            "status": "success",
            "message": "Currículum guardado exitosamente en MongoDB",
            "curriculum": saved
        }
    except Exception as e:
        logger.error(f"Error al guardar currículum en MongoDB: {e}")
        raise HTTPException(status_code=500, detail=f"Error al guardar en MongoDB: {str(e)}")

@router.put("/{cv_id}")
def update_curriculum_endpoint(cv_id: str, updates: Dict[str, Any] = Body(...), usuario_id: str = Query("default_user")):
    """Actualiza los campos de un currículum en MongoDB."""
    try:
        updated = db_update_curriculum(cv_id, updates, usuario_id=usuario_id)
        if not updated:
            # Si no existe por ese ID, intentar guardarlo como nuevo
            updates["id"] = cv_id
            updated = db_save_curriculum(updates, usuario_id=usuario_id)
        return {
            "status": "success",
            "message": "Currículum actualizado en MongoDB",
            "curriculum": updated
        }
    except Exception as e:
        logger.error(f"Error actualizando currículum {cv_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/{cv_id}")
def delete_curriculum_endpoint(cv_id: str, usuario_id: str = Query("default_user")):
    """Elimina un currículum de MongoDB."""
    try:
        ok = db_delete_curriculum(cv_id, usuario_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Currículum no encontrado para eliminar")
        return {
            "status": "success",
            "message": f"Currículum {cv_id} eliminado de MongoDB"
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error eliminando currículum {cv_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.put("/{cv_id}/principal")
def mark_principal_endpoint(cv_id: str, usuario_id: str = Query("default_user")):
    """Marca un currículum como principal en MongoDB."""
    try:
        ok = db_set_principal_curriculum(cv_id, usuario_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Currículum no encontrado")
        return {
            "status": "success",
            "message": f"Currículum {cv_id} marcado como principal en MongoDB"
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error marcando principal {cv_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

