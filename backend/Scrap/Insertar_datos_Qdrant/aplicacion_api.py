import os
import re
import sys
import uuid
import time
import json
import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../.."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import Pruebas_aplicar_vacantes as pav  # noqa: E402
from usuarios_db import db_obtener_usuario_por_id  # noqa: E402
from postulaciones_db import (  # noqa: E402
    detectar_plataforma_url,
    resolver_nombre_portal_vacante,
    resolver_vacante_key,
    db_consultar_estado_vacante_usuario,
    db_registrar_fallo_o_imposible_vacante,
)

router = APIRouter(prefix="/api/aplicar_automatico", tags=["Postulación Automática"])

SCRIPT_APLICAR = os.path.join(ROOT_DIR, "Pruebas_aplicar_vacantes.py")
PYTHON_BIN = os.path.join(ROOT_DIR, "backend", ".AppCurriculumLinux", "bin", "python3")
if not os.path.exists(PYTHON_BIN):
    PYTHON_BIN = sys.executable

_JOBS: Dict[str, Dict[str, Any]] = {}
_JOBS_LOCK = asyncio.Lock()
MAX_JOBS_ACTIVOS_POR_USUARIO = 2
JOB_TTL_DONE_SECONDS = 3600
JOB_MAX_RUN_SECONDS = 240


def _limpiar_jobs_vencidos(ahora: Optional[float] = None) -> None:
    ts = ahora if ahora is not None else time.time()
    borrar = []
    for jid, j in list(_JOBS.items()):
        creado = float(j.get("created_at") or ts)
        edad = ts - creado
        if j.get("status") == "done" and edad > JOB_TTL_DONE_SECONDS:
            borrar.append(jid)
        elif j.get("status") in ("queued", "running") and edad > JOB_MAX_RUN_SECONDS:
            j["status"] = "done"
            j["ok"] = False
            j["error"] = "Tiempo máximo de ejecución agotado para la automatización."
    for jid in borrar:
        _JOBS.pop(jid, None)


def _buscar_job_activo_vacante(usuario_id: str, vacante_key: str) -> Optional[Dict[str, Any]]:
    if not usuario_id or not vacante_key:
        return None
    _limpiar_jobs_vencidos()
    for j in _JOBS.values():
        if (
            j.get("status") in ("queued", "running")
            and j.get("usuario_id") == usuario_id
            and j.get("vacante_key") == vacante_key
        ):
            return j
    return None


class AplicarAutomaticoRequest(BaseModel):
    id_oferta: Optional[str] = None
    url_oferta: Optional[str] = None
    url_postular: Optional[str] = None
    puesto: Optional[str] = None
    empresa: Optional[str] = None
    busqueda: Optional[str] = None
    usuario_id: Optional[str] = None
    correo_vacantes: Optional[str] = None
    cv_id: Optional[str] = None
    enviar: bool = True
    test_campos_extra: bool = False
    headless: bool = True


def _extraer_resultado_json(stdout_text: str) -> Optional[Dict[str, Any]]:
    marcador = "=== RESULTADO APLICACIÓN VACANTES ==="
    if marcador in stdout_text:
        parte = stdout_text.split(marcador, 1)[-1].strip()
        try:
            return json.loads(parte)
        except Exception:
            pass
    m = re.search(r"\{[\s\S]*\}\s*$", stdout_text or "")
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return None
    return None


async def _ejecutar_job_aplicacion(job_id: str, cmd: list):
    job = _JOBS[job_id]
    job["status"] = "running"
    correo_info = job.get("correo_vacantes") or ""
    if correo_info:
        job["etapa"] = f"Verificando cuenta y preparando postulación con {correo_info}..."
    else:
        job["etapa"] = "Iniciando Playwright con sesión guardada y cargando vacante..."
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=ROOT_DIR,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await proc.communicate()
        stdout_s = stdout_b.decode("utf-8", errors="ignore")
        stderr_s = stderr_b.decode("utf-8", errors="ignore")
        parsed = _extraer_resultado_json(stdout_s)

        if proc.returncode != 0 or not parsed:
            job["status"] = "done"
            job["ok"] = False
            job["error"] = stderr_s.strip() or stdout_s.strip() or f"Código de salida {proc.returncode}"
            job["resultado"] = parsed
            uid_job = (job.get("usuario_id") or "").strip()
            if uid_job and uid_job != "default_user":
                try:
                    est_bd = db_registrar_fallo_o_imposible_vacante(
                        usuario_id=uid_job,
                        id_oferta=job.get("id_oferta"),
                        url_oferta=job.get("url_objetivo") or "",
                        puesto=job.get("puesto") or "",
                        empresa=job.get("empresa") or "",
                        imposible=False,
                        error=job["error"],
                        correo_usado=job.get("correo_vacantes") or "",
                    )
                    job["estado_vacante_bd"] = est_bd
                    if est_bd and est_bd.get("mensaje"):
                        job["error"] = est_bd["mensaje"]
                except Exception:
                    pass
            return

        capturas_web = []
        for ruta in parsed.get("capturas") or []:
            nombre = os.path.basename(ruta)
            if nombre:
                capturas_web.append({
                    "nombre": nombre,
                    "url": f"/api/aplicar_automatico/captura/{nombre}",
                })

        parsed["capturas_web"] = capturas_web
        job["status"] = "done"
        job["ok"] = parsed.get("estado") in ("completado",)
        job["estado_cuenta_plataforma"] = parsed.get("estado_cuenta_plataforma") or {}
        job["estado_vacante_bd"] = parsed.get("estado_vacante_bd")
        if parsed.get("cv_usado"):
            job["cv_usado"] = parsed.get("cv_usado")
        if parsed.get("estado") == "perfil_plataforma_pendiente":
            job["perfil_plataforma_pendiente"] = True
            job["faltantes"] = parsed.get("faltantes") or ["genero", "fecha_nacimiento"]
        elif parsed.get("estado") == "no_cumple_requisitos" or parsed.get("no_cumple_requisitos"):
            job["no_cumple_requisitos"] = True
            job["requisitos_faltantes"] = parsed.get("requisitos_faltantes") or []
        if not job["ok"]:
            job["error"] = parsed.get("detalle") or f"Estado: {parsed.get('estado')}"
            uid_job = (job.get("usuario_id") or "").strip()
            if (
                uid_job
                and uid_job != "default_user"
                and not job["estado_vacante_bd"]
                and parsed.get("estado") not in (
                    "perfil_plataforma_pendiente",
                    "no_cumple_requisitos",
                    "cuenta_existente_requiere_clave",
                )
                and not parsed.get("no_cumple_requisitos")
            ):
                try:
                    es_imposible = parsed.get("estado") in ("imposible_postular", "bloqueado_antibot", "no_disponible")
                    est_bd = db_registrar_fallo_o_imposible_vacante(
                        usuario_id=uid_job,
                        id_oferta=job.get("id_oferta"),
                        url_oferta=job.get("url_objetivo") or "",
                        puesto=job.get("puesto") or "",
                        empresa=job.get("empresa") or "",
                        nombre_portal=job.get("nombre_portal") or "",
                        imposible=es_imposible,
                        error=job["error"],
                        correo_usado=job.get("correo_vacantes") or "",
                    )
                    job["estado_vacante_bd"] = est_bd
                    if est_bd and est_bd.get("mensaje"):
                        job["error"] = est_bd["mensaje"]
                except Exception:
                    pass
        job["resultado"] = parsed
    except Exception as e:
        job["status"] = "done"
        job["ok"] = False
        job["error"] = str(e)


@router.post("/resolver")
def resolver_vacante_json_endpoint(req: AplicarAutomaticoRequest):
    """Resuelve si la vacante pertenece al catálogo habilitado y si el usuario puede postularse."""
    match = pav.resolver_vacante_desde_json(
        id_oferta=req.id_oferta,
        url_vacante=req.url_oferta or req.url_postular,
        puesto=req.puesto,
        empresa=req.empresa,
    )
    nombre_portal = resolver_nombre_portal_vacante(
        url_oferta=(match or {}).get("url_oferta") or req.url_oferta or "",
        url_postular=(match or {}).get("url_postular") or req.url_postular or "",
        nombre_portal=(match or {}).get("portal") or "",
    )
    estado_usuario = None
    uid = (req.usuario_id or "").strip()
    if uid and uid != "default_user":
        estado_usuario = db_consultar_estado_vacante_usuario(
            usuario_id=uid,
            id_oferta=(match or {}).get("id_oferta") or req.id_oferta,
            url_oferta=(match or {}).get("url_oferta") or req.url_oferta or "",
            url_postular=(match or {}).get("url_postular") or req.url_postular or "",
            puesto=(match or {}).get("puesto") or req.puesto or "",
            empresa=(match or {}).get("empresa") or req.empresa or "",
            nombre_portal=nombre_portal,
        )

    if not match:
        return {
            "encontrada_en_json": False,
            "disponible_automatizacion": False,
            "bloqueada": bool((estado_usuario or {}).get("bloqueada")),
            "estado_postulacion_usuario": estado_usuario,
            "motivo": (estado_usuario or {}).get("mensaje")
            or "Por el momento la postulación automática solo está disponible para vacantes de TrabajosDiarios o Empléate Ya.",
            "url_oferta": req.url_oferta or "",
            "url_postular": req.url_postular or "",
        }

    bloqueada = bool((estado_usuario or {}).get("bloqueada"))
    url_match = (match or {}).get("url_oferta") or req.url_oferta or ""
    url_post_match = (match or {}).get("url_postular") or req.url_postular or ""
    plat_match = detectar_plataforma_url(url_match, url_post_match, nombre_portal)
    requiere_cedula = bool(plat_match == "empleateya")
    falta_cedula = False
    motivo_res = (estado_usuario or {}).get("mensaje") or ""

    if requiere_cedula and uid and uid != "default_user":
        usr_doc = db_obtener_usuario_por_id(uid)
        tiene_doc = bool((usr_doc or {}).get("tiene_numero_documento"))
        ya_en_ey = bool(
            ((usr_doc or {}).get("plataformas_registradas") or {}).get("empleateya")
            or ((usr_doc or {}).get("plataformas_cuentas") or {}).get("empleateya", {}).get("registrada")
        )
        if usr_doc and not tiene_doc and not ya_en_ey:
            falta_cedula = True

    vacante_key_res = resolver_vacante_key(
        id_oferta=match.get("id_oferta"),
        url_oferta=url_match,
        url_postular=url_post_match,
        puesto=str(match.get("puesto") or req.puesto or ""),
        empresa=str(match.get("empresa") or req.empresa or ""),
        nombre_portal=nombre_portal,
    )
    job_activo = _buscar_job_activo_vacante(uid, vacante_key_res) if uid and uid != "default_user" else None

    return {
        "encontrada_en_json": True,
        "disponible_automatizacion": not bloqueada,
        "bloqueada": bloqueada,
        "automatizando_en_curso": bool(job_activo),
        "active_job_id": (job_activo or {}).get("job_id") or "",
        "vacante_key": vacante_key_res,
        "requiere_cedula": requiere_cedula,
        "falta_cedula": falta_cedula,
        "nombre_portal": nombre_portal,
        "estado_postulacion_usuario": estado_usuario,
        "motivo": motivo_res,
        "id_oferta": match.get("id_oferta"),
        "puesto": match.get("puesto"),
        "empresa": match.get("empresa"),
        "url_oferta": match.get("url_oferta") or "",
        "url_postular": match.get("url_postular") or "",
    }


@router.post("/start")
async def iniciar_aplicacion_automatica(req: AplicarAutomaticoRequest):
    """Inicia en segundo plano `Pruebas_aplicar_vacantes.py` para vacantes de TrabajosDiarios y Empléate Ya."""
    usuario_id_final = (req.usuario_id or "default_user").strip() or "default_user"
    usuario_doc: Optional[Dict[str, Any]] = None
    if usuario_id_final != "default_user":
        usuario_doc = db_obtener_usuario_por_id(usuario_id_final)
        if not usuario_doc:
            raise HTTPException(status_code=404, detail="Usuario autenticado no encontrado en MongoDB.")

    correo_vac_final = (
        ((usuario_doc or {}).get("correo_vacantes") or "").strip().lower()
        or (req.correo_vacantes or "").strip().lower()
    )
    if usuario_id_final != "default_user" and not correo_vac_final:
        raise HTTPException(
            status_code=400,
            detail="Debes configurar y autorizar un correo para vacantes antes de usar la aplicación automática.",
        )

    if usuario_id_final != "default_user":
        est_previo = db_consultar_estado_vacante_usuario(
            usuario_id=usuario_id_final,
            id_oferta=req.id_oferta,
            url_oferta=req.url_oferta or "",
            url_postular=req.url_postular or "",
            puesto=req.puesto or "",
            empresa=req.empresa or "",
        )
        if est_previo.get("bloqueada"):
            raise HTTPException(
                status_code=409,
                detail=est_previo.get("mensaje") or "Esta vacante se encuentra bloqueada para este usuario.",
            )

    match = pav.resolver_vacante_desde_json(
        id_oferta=req.id_oferta,
        url_vacante=req.url_oferta or req.url_postular,
        puesto=req.puesto,
        empresa=req.empresa,
    )
    if not match:
        msg_no_disp = "Por el momento la postulación automática solo está disponible para vacantes de TrabajosDiarios o Empléate Ya."
        if usuario_id_final != "default_user":
            db_registrar_fallo_o_imposible_vacante(
                usuario_id=usuario_id_final,
                id_oferta=req.id_oferta,
                url_oferta=req.url_oferta or "",
                url_postular=req.url_postular or "",
                puesto=req.puesto or "",
                empresa=req.empresa or "",
                imposible=True,
                error=msg_no_disp,
                correo_usado=correo_vac_final,
            )
        raise HTTPException(
            status_code=400,
            detail=msg_no_disp,
        )

    url_final = str(match.get("url_oferta") or match.get("url_postular") or "").strip()
    id_final = str(match.get("id_oferta") or pav._extraer_id_oferta_url(url_final)).strip()
    plat_target = detectar_plataforma_url(
        url_oferta=url_final,
        url_postular=str(match.get("url_postular") or ""),
        nombre_portal=str(match.get("portal") or ""),
    )
    nombre_portal = resolver_nombre_portal_vacante(
        url_oferta=url_final,
        url_postular=str(match.get("url_postular") or ""),
        nombre_portal=str(match.get("portal") or ""),
    )

    if usuario_id_final != "default_user":
        est_resuelto = db_consultar_estado_vacante_usuario(
            usuario_id=usuario_id_final,
            id_oferta=id_final,
            url_oferta=url_final,
            url_postular=str(match.get("url_postular") or ""),
            puesto=str(match.get("puesto") or req.puesto or ""),
            empresa=str(match.get("empresa") or req.empresa or ""),
            nombre_portal=nombre_portal,
        )
        if est_resuelto.get("bloqueada"):
            raise HTTPException(
                status_code=409,
                detail=est_resuelto.get("mensaje") or "Esta vacante se encuentra bloqueada para este usuario.",
            )

    if not url_final.startswith(("http://", "https://")):
        if usuario_id_final != "default_user":
            db_registrar_fallo_o_imposible_vacante(
                usuario_id=usuario_id_final,
                id_oferta=id_final,
                url_oferta=url_final,
                puesto=str(match.get("puesto") or req.puesto or ""),
                empresa=str(match.get("empresa") or req.empresa or ""),
                nombre_portal=nombre_portal,
                imposible=True,
                error="La vacante seleccionada no tiene una URL válida.",
                correo_usado=correo_vac_final,
            )
        raise HTTPException(
            status_code=400,
            detail="La vacante seleccionada no tiene una URL válida.",
        )

    cmd = [PYTHON_BIN, SCRIPT_APLICAR, "--rapido", "--plataforma", plat_target, "--url-vacante", url_final, "--usuario-id", usuario_id_final]
    if req.correo_vacantes:
        cmd.extend(["--correo-vacantes", req.correo_vacantes])
    cv_id_limpio = str(req.cv_id or "").strip()
    if cv_id_limpio and cv_id_limpio.lower() not in ("automatico", "auto"):
        cmd.extend(["--cv-id", cv_id_limpio])
    if req.headless:
        cmd.append("--headless")
    if id_final:
        cmd.extend(["--id-oferta", id_final])
    if req.puesto:
        cmd.extend(["--puesto", req.puesto])
    if req.empresa:
        cmd.extend(["--empresa", req.empresa])
    if req.enviar:
        cmd.append("--enviar")
    if req.test_campos_extra:
        cmd.append("--test-campos-extra")

    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get(plat_target) or {}
    plat_reg_flag = bool(
        ((usuario_doc or {}).get("plataformas_registradas") or {}).get(plat_target)
        or plat_guardada.get("registrada")
    )
    cuenta_ya_guardada = (
        plat_reg_flag
        and (
            plat_target == "empleateya"
            or (plat_guardada.get("correo_usado") or "").strip().lower() == correo_vac_final
        )
    )
    accion_txt = "enviando postulación real" if req.enviar else "preparando vista previa"
    etapa_inicial = (
        f"Reutilizando cuenta guardada en {nombre_portal} ({correo_vac_final}) y {accion_txt}..."
        if cuenta_ya_guardada and correo_vac_final
        else (
            f"Verificando cuenta en {nombre_portal} para {correo_vac_final}..."
            if correo_vac_final
            else "En cola..."
        )
    )

    vacante_key_actual = resolver_vacante_key(
        id_oferta=id_final,
        url_oferta=url_final,
        url_postular=str(match.get("url_postular") or ""),
        puesto=str(match.get("puesto") or req.puesto or ""),
        empresa=str(match.get("empresa") or req.empresa or ""),
        nombre_portal=nombre_portal,
    )

    job_id = str(uuid.uuid4())
    async with _JOBS_LOCK:
        _limpiar_jobs_vencidos()
        job_duplicado = _buscar_job_activo_vacante(usuario_id_final, vacante_key_actual)
        if job_duplicado:
            raise HTTPException(
                status_code=409,
                detail="Ya hay una automatización en curso para esta vacante. Espera a que finalice.",
            )
        if usuario_id_final != "default_user":
            activos_usr = [
                j
                for j in _JOBS.values()
                if j.get("status") in ("queued", "running") and j.get("usuario_id") == usuario_id_final
            ]
            if len(activos_usr) >= MAX_JOBS_ACTIVOS_POR_USUARIO:
                raise HTTPException(
                    status_code=429,
                    detail="Ya tienes el máximo de automatizaciones simultáneas en progreso. Espera a que finalice una antes de iniciar otra.",
                )

        _JOBS[job_id] = {
            "job_id": job_id,
            "vacante_key": vacante_key_actual,
            "status": "queued",
            "ok": None,
            "created_at": time.time(),
            "usuario_id": usuario_id_final,
            "correo_vacantes": correo_vac_final,
            "cv_id": cv_id_limpio or "automatico",
            "plataforma": plat_target,
            "nombre_portal": nombre_portal,
            "estado_cuenta_inicial": plat_guardada,
            "estado_cuenta_plataforma": None,
            "estado_vacante_bd": None,
            "puesto": req.puesto or match.get("puesto") or "",
            "empresa": req.empresa or match.get("empresa") or "",
            "url_objetivo": url_final,
            "id_oferta": id_final,
            "encontrada_en_json": bool(match),
            "etapa": etapa_inicial,
            "resultado": None,
            "error": None,
        }
        asyncio.create_task(_ejecutar_job_aplicacion(job_id, cmd))
    return _JOBS[job_id]


@router.get("/activos/{usuario_id}")
def listar_aplicaciones_activas_usuario(usuario_id: str):
    uid = (usuario_id or "").strip()
    if not uid:
        return {"ok": True, "usuario_id": "", "activos": []}
    _limpiar_jobs_vencidos()
    ahora = time.time()
    activos = [
        {
            "job_id": j["job_id"],
            "vacante_key": j.get("vacante_key") or "",
            "status": j.get("status"),
            "usuario_id": j.get("usuario_id"),
            "plataforma": j.get("plataforma"),
            "nombre_portal": j.get("nombre_portal"),
            "id_oferta": j.get("id_oferta"),
            "url_objetivo": j.get("url_objetivo"),
            "puesto": j.get("puesto"),
            "empresa": j.get("empresa"),
            "etapa": j.get("etapa") or "Automatizando postulación...",
            "elapsed_sec": round(ahora - float(j.get("created_at") or ahora), 1),
        }
        for j in _JOBS.values()
        if j.get("usuario_id") == uid and j.get("status") in ("queued", "running")
    ]
    return {"ok": True, "usuario_id": uid, "activos": activos}


@router.get("/status/{job_id}")
def estado_aplicacion_automatica(job_id: str):
    job = _JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Trabajo de automatización no encontrado")
    return {
        **job,
        "elapsed_sec": round(time.time() - job["created_at"], 1),
    }


@router.get("/captura/{filename}")
def obtener_captura_aplicacion(filename: str):
    if not re.match(r"^[a-zA-Z0-9_.-]+\.(png|pdf)$", filename):
        raise HTTPException(status_code=400, detail="Nombre de archivo inválido")
    base_dir = os.path.realpath(pav.SCREENSHOTS_DIR)
    full_path = os.path.realpath(os.path.join(base_dir, os.path.basename(filename)))
    if not full_path.startswith(base_dir + os.sep) or not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="Captura no encontrada")
    return FileResponse(full_path)
