import os
import re
import sys
import uuid
import time
import json
import signal
import asyncio
from typing import Any, Dict, List, Optional, Set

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
    es_oferta_automatizable,
    resolver_nombre_portal_vacante,
    resolver_vacante_key,
    db_consultar_estado_vacante_usuario,
    db_registrar_fallo_o_imposible_vacante,
    db_registrar_vacante_no_existe,
    db_registrar_job_chat_cuota,
    db_actualizar_estado_job_chat_cuota,
)
from verificador_vacantes import verificar_existencia_vacante_en_portal  # noqa: E402

router = APIRouter(prefix="/api/aplicar_automatico", tags=["Postulación Automática"])

SCRIPT_APLICAR = os.path.join(ROOT_DIR, "Pruebas_aplicar_vacantes.py")
PYTHON_BIN = os.path.join(ROOT_DIR, "backend", ".AppCurriculumLinux", "bin", "python3")
if not os.path.exists(PYTHON_BIN):
    PYTHON_BIN = sys.executable

_JOBS: Dict[str, Dict[str, Any]] = {}
_JOB_PROCS: Dict[str, asyncio.subprocess.Process] = {}
_JOB_TASKS: Dict[str, asyncio.Task] = {}
_JOBS_LOCK = asyncio.Lock()
_SEMAFOROS_PORTAL: Dict[str, asyncio.Semaphore] = {}
MAX_JOBS_ACTIVOS_POR_USUARIO = 5
JOB_TTL_DONE_SECONDS = 3600
JOB_MAX_RUN_SECONDS = 240


def _terminar_proceso_job(job_id: str) -> None:
    """Detiene inmediatamente el subproceso y su grupo de procesos (incluyendo Chromium headless)."""
    proc = _JOB_PROCS.get(job_id)
    if not proc or proc.returncode is not None:
        return
    try:
        if os.name == "posix":
            try:
                pgid = os.getpgid(proc.pid)
                os.killpg(pgid, signal.SIGTERM)
                return
            except ProcessLookupError:
                return
            except Exception:
                pass
        proc.terminate()
    except ProcessLookupError:
        pass
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _marcar_job_cancelado(job: Dict[str, Any]) -> None:
    """Marca un trabajo como interrumpido por el usuario y detiene su tarea/subproceso."""
    jid = str(job.get("job_id") or "")
    job["cancelado"] = True
    job["status"] = "done"
    job["ok"] = False
    job["etapa"] = "Automatización interrumpida por el usuario."
    job["error"] = "Automatización interrumpida por el usuario."
    _terminar_proceso_job(jid)
    task = _JOB_TASKS.get(jid)
    if task and not task.done():
        try:
            task.cancel()
        except Exception:
            pass
    if job.get("es_chat_ia"):
        try:
            db_actualizar_estado_job_chat_cuota(jid, ok=False, error=job["error"])
        except Exception:
            pass


def _obtener_semaforo_portal(usuario_id: str, plataforma: str) -> asyncio.Semaphore:
    """Serializa automatizaciones del mismo portal/usuario para evitar bloqueos de perfil mientras distintos portales corren en paralelo."""
    plat = (plataforma or "trabajosdiarios").strip().lower()
    uid = (usuario_id or "default_user").strip()
    clave = f"{uid}:{plat}"
    if clave not in _SEMAFOROS_PORTAL:
        capacidad = 3 if plat in ("tuempleord", "curriculumdo", "toptrabajos", "breezy", "teamtailor") else 1
        _SEMAFOROS_PORTAL[clave] = asyncio.Semaphore(capacidad)
    return _SEMAFOROS_PORTAL[clave]


def obtener_vacante_keys_activas_usuario(usuario_id: str) -> Set[str]:
    """Retorna las `vacante_key` actualmente en cola o ejecución para el usuario."""
    uid = (usuario_id or "").strip()
    if not uid:
        return set()
    _limpiar_jobs_vencidos()
    return {
        str(j.get("vacante_key") or "")
        for j in _JOBS.values()
        if j.get("usuario_id") == uid and j.get("status") in ("queued", "running") and j.get("vacante_key")
    }


def obtener_jobs_memoria_aplicacion() -> Dict[str, Dict[str, Any]]:
    """Devuelve el diccionario vivo de jobs en memoria (incluyendo estado actualizado por vencimiento)."""
    _limpiar_jobs_vencidos()
    return _JOBS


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
            _terminar_proceso_job(jid)
            if j.get("es_chat_ia"):
                db_actualizar_estado_job_chat_cuota(jid, ok=False, error=j["error"])
    for jid in borrar:
        _JOBS.pop(jid, None)
        _JOB_PROCS.pop(jid, None)
        _JOB_TASKS.pop(jid, None)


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


class CancelarVacanteRequest(BaseModel):
    usuario_id: Optional[str] = "default_user"
    vacante_key: Optional[str] = ""
    id_oferta: Optional[str] = None
    url_oferta: Optional[str] = None
    url_postular: Optional[str] = None
    puesto: Optional[str] = None
    empresa: Optional[str] = None


class AbrirAccesoManualRequest(BaseModel):
    usuario_id: Optional[str] = None
    correo_vacantes: Optional[str] = None
    url_objetivo: Optional[str] = None


class AplicarLoteItem(BaseModel):
    id_oferta: Optional[str] = None
    url_oferta: Optional[str] = None
    url_postular: Optional[str] = None
    puesto: Optional[str] = None
    empresa: Optional[str] = None
    correo_vacantes: Optional[str] = None
    cv_id: Optional[str] = None
    enviar: Optional[bool] = None


class AplicarLoteRequest(BaseModel):
    usuario_id: str
    vacantes: List[AplicarLoteItem]
    enviar: bool = True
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
    sem = _obtener_semaforo_portal(job.get("usuario_id") or "default_user", job.get("plataforma") or "trabajosdiarios")
    if sem.locked() and not job.get("cancelado"):
        job["etapa"] = f"En cola para {job.get('nombre_portal') or 'el portal'}..."
    try:
        async with sem:
            if job.get("cancelado"):
                job["status"] = "done"
                job["ok"] = False
                return
            job["status"] = "running"
            correo_info = job.get("correo_vacantes") or ""
            if correo_info:
                job["etapa"] = f"Verificando cuenta y preparando postulación con {correo_info}..."
            else:
                job["etapa"] = "Iniciando Playwright con sesión guardada y cargando vacante..."
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=ROOT_DIR,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=(os.name == "posix"),
            )
            _JOB_PROCS[job_id] = proc
            if job.get("cancelado"):
                _terminar_proceso_job(job_id)
            stdout_b, stderr_b = await proc.communicate()
            stdout_s = stdout_b.decode("utf-8", errors="ignore")
            stderr_s = stderr_b.decode("utf-8", errors="ignore")

            if job.get("cancelado"):
                job["status"] = "done"
                job["ok"] = False
                job["etapa"] = "Automatización interrumpida por el usuario."
                job["error"] = "Automatización interrumpida por el usuario."
                return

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
                            nombre_portal=job.get("nombre_portal") or "",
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
            res_post_parsed = parsed.get("resultado_postulacion") or {}
            es_no_existe_res = bool(
                parsed.get("no_existe")
                or parsed.get("estado") == "vacante_no_existe"
                or res_post_parsed.get("no_existe")
                or (job.get("estado_vacante_bd") or {}).get("no_existe")
            )
            if es_no_existe_res:
                job["no_existe"] = True
            if parsed.get("cv_usado"):
                job["cv_usado"] = parsed.get("cv_usado")
            if parsed.get("estado") == "perfil_plataforma_pendiente":
                job["perfil_plataforma_pendiente"] = True
                job["faltantes"] = parsed.get("faltantes") or ["genero", "fecha_nacimiento"]
            elif parsed.get("estado") == "no_cumple_requisitos" or parsed.get("no_cumple_requisitos"):
                job["no_cumple_requisitos"] = True
                job["requisitos_faltantes"] = parsed.get("requisitos_faltantes") or []
            elif parsed.get("estado") in ("captcha_registro_requerido", "perfil_en_uso") or (
                job.get("plataforma") in ("aldaba", "tuempleord") and parsed.get("estado") == "pendiente_validacion_correo"
            ):
                job["requiere_acceso_manual"] = True
                job["codigo_estado"] = parsed.get("estado")
            if not job["ok"]:
                job["error"] = parsed.get("detalle") or f"Estado: {parsed.get('estado')}"
                uid_job = (job.get("usuario_id") or "").strip()
                if es_no_existe_res and not job.get("estado_vacante_bd"):
                    try:
                        est_inex = db_registrar_vacante_no_existe(
                            id_oferta=job.get("id_oferta"),
                            url_oferta=job.get("url_objetivo") or "",
                            puesto=job.get("puesto") or "",
                            empresa=job.get("empresa") or "",
                            nombre_portal=job.get("nombre_portal") or "",
                            motivo=job["error"],
                            origen="automatizacion",
                        )
                        job["estado_vacante_bd"] = est_inex
                        if est_inex and est_inex.get("mensaje"):
                            job["error"] = est_inex["mensaje"]
                    except Exception:
                        pass
                elif (
                    uid_job
                    and uid_job != "default_user"
                    and not job["estado_vacante_bd"]
                    and parsed.get("estado") not in (
                        "perfil_plataforma_pendiente",
                        "no_cumple_requisitos",
                        "cuenta_existente_requiere_clave",
                        "captcha_registro_requerido",
                        "perfil_en_uso",
                        "acceso_403_headless",
                        "pendiente_validacion_correo",
                        "cuenta_en_pausa",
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
                            no_existe=es_no_existe_res,
                        )
                        job["estado_vacante_bd"] = est_bd
                        if est_bd and est_bd.get("mensaje"):
                            job["error"] = est_bd["mensaje"]
                    except Exception:
                        pass
            job["resultado"] = parsed
    except asyncio.CancelledError:
        _terminar_proceso_job(job_id)
        job["cancelado"] = True
        job["status"] = "done"
        job["ok"] = False
        job["etapa"] = "Automatización interrumpida por el usuario."
        job["error"] = "Automatización interrumpida por el usuario."
    except Exception as e:
        if not job.get("cancelado"):
            job["status"] = "done"
            job["ok"] = False
            job["error"] = str(e)
    finally:
        _JOB_PROCS.pop(job_id, None)
        _JOB_TASKS.pop(job_id, None)
        if job.get("es_chat_ia") and job.get("status") == "done":
            db_actualizar_estado_job_chat_cuota(
                job_id,
                ok=bool(job.get("ok")),
                error=str(job.get("error") or ""),
            )


def _match_directo_tuempleord(req: AplicarAutomaticoRequest) -> Optional[Dict[str, Any]]:
    url_of = str(req.url_oferta or "").strip()
    url_post = str(req.url_postular or "").strip()
    url_cand = url_of or url_post
    ok_auto, canal = es_oferta_automatizable(url_of, url_post, "")
    if ok_auto and url_cand.startswith(("http://", "https://")):
        nom = resolver_nombre_portal_vacante(url_of, url_post, "")
        return {
            "id_oferta": req.id_oferta or "",
            "puesto": req.puesto or "",
            "empresa": req.empresa or "",
            "url_oferta": url_of or url_cand,
            "url_postular": url_post or url_of or url_cand,
            "portal": nom,
        }
    return None


@router.post("/resolver")
def resolver_vacante_json_endpoint(req: AplicarAutomaticoRequest):
    """Resuelve si la vacante pertenece al catálogo habilitado y si el usuario puede postularse."""
    match = pav.resolver_vacante_desde_json(
        id_oferta=req.id_oferta,
        url_vacante=req.url_oferta or req.url_postular,
        puesto=req.puesto,
        empresa=req.empresa,
    ) or _match_directo_tuempleord(req)
    nombre_portal = resolver_nombre_portal_vacante(
        url_oferta=(match or {}).get("url_oferta") or req.url_oferta or "",
        url_postular=(match or {}).get("url_postular") or req.url_postular or "",
        nombre_portal=(match or {}).get("portal") or "",
    )
    uid = (req.usuario_id or "").strip()
    estado_usuario = db_consultar_estado_vacante_usuario(
        usuario_id=uid or "default_user",
        id_oferta=(match or {}).get("id_oferta") or req.id_oferta,
        url_oferta=(match or {}).get("url_oferta") or req.url_oferta or "",
        url_postular=(match or {}).get("url_postular") or req.url_postular or "",
        puesto=(match or {}).get("puesto") or req.puesto or "",
        empresa=(match or {}).get("empresa") or req.empresa or "",
        nombre_portal=nombre_portal,
    )

    msg_no_soportado = (
        "Esta vacante usa CAPTCHA/anti-bot, muro de registro externo o suscripción paga no automatizable. "
        "Portales automatizables: TrabajosDiarios, Empléate Ya, Chiripas, Computrabajo, Aldaba, "
        "Tu Empleo RD, Empleos.Net RD, Enlace Laboral RD, TopTrabajos RD, Curriculum.do y ATS directos (BreezyHR/Teamtailor)."
    )
    if not match:
        return {
            "encontrada_en_json": False,
            "disponible_automatizacion": False,
            "bloqueada": bool((estado_usuario or {}).get("bloqueada")),
            "no_existe": bool((estado_usuario or {}).get("no_existe")),
            "estado_postulacion_usuario": estado_usuario,
            "motivo": (estado_usuario or {}).get("mensaje") or msg_no_soportado,
            "url_oferta": req.url_oferta or "",
            "url_postular": req.url_postular or "",
        }

    bloqueada = bool((estado_usuario or {}).get("bloqueada"))
    url_match = (match or {}).get("url_oferta") or req.url_oferta or ""
    url_post_match = (match or {}).get("url_postular") or ((match or {}).get("detalles") or {}).get("url_postular_portal") or req.url_postular or ""
    email_match = str((match or {}).get("email") or "").strip()
    es_auto, _ = es_oferta_automatizable(url_match, url_post_match, nombre_portal, email_match)
    plat_match = detectar_plataforma_url(url_match, url_post_match, nombre_portal)
    requiere_cedula = bool(plat_match in ("empleateya", "empleosnet"))
    falta_cedula = False
    motivo_res = (estado_usuario or {}).get("mensaje") or ("" if es_auto else msg_no_soportado)

    if requiere_cedula and uid and uid != "default_user":
        usr_doc = db_obtener_usuario_por_id(uid)
        tiene_doc = bool((usr_doc or {}).get("tiene_numero_documento"))
        ya_reg_doc = bool(
            ((usr_doc or {}).get("plataformas_registradas") or {}).get(plat_match)
            or ((usr_doc or {}).get("plataformas_cuentas") or {}).get(plat_match, {}).get("registrada")
        )
        if usr_doc and not tiene_doc and not ya_reg_doc:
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
        "disponible_automatizacion": bool(es_auto and not bloqueada),
        "bloqueada": bloqueada,
        "no_existe": bool((estado_usuario or {}).get("no_existe")),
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


async def crear_y_lanzar_job_aplicacion(
    req: AplicarAutomaticoRequest,
    cv_nombre_info: str = "",
    es_chat_ia: bool = False,
) -> Dict[str, Any]:
    """Valida prerequisitos, encola el subproceso en `_JOBS` y arranca la ejecución asíncrona."""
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
    ) or _match_directo_tuempleord(req)
    url_of_m = (match or {}).get("url_oferta") or req.url_oferta or ""
    url_post_m = (match or {}).get("url_postular") or ((match or {}).get("detalles") or {}).get("url_postular_portal") or req.url_postular or ""
    portal_m = (match or {}).get("portal") or ""
    email_m = str((match or {}).get("email") or "").strip()
    es_auto_m, _ = es_oferta_automatizable(url_of_m, url_post_m, portal_m, email_m)
    if not match or not es_auto_m:
        msg_no_disp = (
            "Esta vacante no es automatizable de forma automática (usa CAPTCHA/anti-bot, "
            "formulario externo restringido o suscripción paga)."
        )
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
            detail=est_resuelto.get("mensaje") or "Esta vacante se encuentra bloqueada.",
        )

    verif_viva = await verificar_existencia_vacante_en_portal(
        id_oferta=id_final,
        url_oferta=url_final,
        url_postular=str(match.get("url_postular") or ""),
        puesto=str(match.get("puesto") or req.puesto or ""),
        empresa=str(match.get("empresa") or req.empresa or ""),
        nombre_portal=nombre_portal,
        usuario_id=usuario_id_final,
        forzar=False,
        en_lote_pasivo=False,
    )
    if verif_viva.get("no_existe"):
        raise HTTPException(
            status_code=409,
            detail=verif_viva.get("motivo") or "Esta vacante ya no existe o cerró en su portal de origen.",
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
    tiene_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    if req.headless and not (plat_target == "computrabajo" and tiene_display):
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
    if plat_target in ("tuempleord", "curriculumdo"):
        etapa_inicial = (
            f"Extrayendo correo de la oferta y preparando envío desde {correo_vac_final}..."
            if correo_vac_final
            else "Extrayendo correo de la oferta..."
        )
    else:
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
                    detail=f"Ya tienes el máximo de {MAX_JOBS_ACTIVOS_POR_USUARIO} automatizaciones simultáneas en progreso. Espera a que finalice una antes de iniciar otra.",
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
            "cv_nombre": cv_nombre_info or "",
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
            "cancelado": False,
            "es_chat_ia": bool(es_chat_ia),
        }
        if es_chat_ia and usuario_id_final != "default_user":
            db_registrar_job_chat_cuota(
                usuario_id=usuario_id_final,
                job_id=job_id,
                vacante_key=vacante_key_actual,
                puesto=req.puesto or match.get("puesto") or "",
                nombre_portal=nombre_portal,
                limite=MAX_JOBS_ACTIVOS_POR_USUARIO,
            )
        _JOB_TASKS[job_id] = asyncio.create_task(_ejecutar_job_aplicacion(job_id, cmd))
    return _JOBS[job_id]


@router.post("/start")
async def iniciar_aplicacion_automatica(req: AplicarAutomaticoRequest):
    """Inicia en segundo plano `Pruebas_aplicar_vacantes.py` para una vacante."""
    return await crear_y_lanzar_job_aplicacion(req)


@router.post("/lote/start")
async def iniciar_lote_aplicaciones_endpoint(req: AplicarLoteRequest):
    """Inicia de forma simultánea hasta 5 postulaciones automáticas para un usuario."""
    uid = (req.usuario_id or "").strip()
    if not uid or uid == "default_user":
        raise HTTPException(status_code=400, detail="Debes iniciar sesión para automatizar en lote.")
    items = list(req.vacantes or [])[:MAX_JOBS_ACTIVOS_POR_USUARIO]
    iniciados = []
    errores = []
    for item in items:
        item_req = AplicarAutomaticoRequest(
            id_oferta=item.id_oferta,
            url_oferta=item.url_oferta,
            url_postular=item.url_postular,
            puesto=item.puesto,
            empresa=item.empresa,
            usuario_id=uid,
            correo_vacantes=item.correo_vacantes,
            cv_id=item.cv_id,
            enviar=req.enviar if item.enviar is None else item.enviar,
            headless=req.headless,
        )
        try:
            job = await crear_y_lanzar_job_aplicacion(item_req)
            iniciados.append(job)
        except HTTPException as exc:
            errores.append({"puesto": item.puesto or item.id_oferta, "error": exc.detail})
    return {"ok": len(iniciados) > 0, "total_iniciados": len(iniciados), "jobs": iniciados, "errores": errores}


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


@router.post("/cancel/{job_id}")
async def cancelar_aplicacion_automatica(job_id: str):
    """Interrumpe una automatización en cola o ejecución sin marcar intento fallido en BD."""
    async with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return {"ok": True, "cancelado": True, "ya_finalizado": True, "job_id": job_id}
        if job.get("status") == "done":
            return {
                "ok": True,
                "cancelado": bool(job.get("cancelado")),
                "ya_finalizado": True,
                "job_id": job_id,
                "vacante_key": job.get("vacante_key") or "",
            }
        _marcar_job_cancelado(job)
        return {
            "ok": True,
            "cancelado": True,
            "ya_finalizado": False,
            "job_id": job_id,
            "vacante_key": job.get("vacante_key") or "",
        }


@router.post("/cancel_vacante")
async def cancelar_aplicacion_por_vacante(req: CancelarVacanteRequest):
    """Interrumpe la automatización activa correspondiente a un usuario y vacante."""
    uid = (req.usuario_id or "default_user").strip() or "default_user"
    vkey_req = (req.vacante_key or "").strip()
    if not vkey_req:
        nombre_portal = resolver_nombre_portal_vacante(
            url_oferta=req.url_oferta or "",
            url_postular=req.url_postular or "",
            nombre_portal="",
        )
        vkey_req = resolver_vacante_key(
            id_oferta=req.id_oferta,
            url_oferta=req.url_oferta or "",
            url_postular=req.url_postular or "",
            puesto=req.puesto or "",
            empresa=req.empresa or "",
            nombre_portal=nombre_portal,
        )

    cancelados: List[str] = []
    async with _JOBS_LOCK:
        _limpiar_jobs_vencidos()
        for j in _JOBS.values():
            if j.get("status") not in ("queued", "running"):
                continue
            if j.get("usuario_id") != uid:
                continue
            coincide = (
                (vkey_req and j.get("vacante_key") == vkey_req)
                or (req.id_oferta and str(j.get("id_oferta") or "") == str(req.id_oferta))
                or (req.url_oferta and j.get("url_objetivo") == req.url_oferta)
            )
            if coincide:
                _marcar_job_cancelado(j)
                cancelados.append(str(j.get("job_id") or ""))
    return {"ok": True, "cancelados": cancelados, "total_cancelados": len(cancelados)}


@router.post("/computrabajo/abrir_acceso")
def abrir_acceso_manual_computrabajo_endpoint(req: AbrirAccesoManualRequest):
    """Abre una ventana de Chrome real sobre el perfil persistente de Computrabajo para que el usuario pase el reCAPTCHA."""
    uid = (req.usuario_id or "default_user").strip() or "default_user"
    usuario_doc: Optional[Dict[str, Any]] = None
    if uid != "default_user":
        usuario_doc = db_obtener_usuario_por_id(uid)
        if not usuario_doc:
            raise HTTPException(status_code=404, detail="Usuario autenticado no encontrado en MongoDB.")

    correo_sugerido = (
        ((usuario_doc or {}).get("correo_vacantes") or "").strip().lower()
        or (req.correo_vacantes or "").strip().lower()
    )

    import computrabajo_automation as ct_auto
    res = ct_auto.abrir_ventana_acceso_manual_computrabajo(
        usuario_id=uid,
        url=(req.url_objetivo or ct_auto.COMPUTRABAJO_LOGIN_URL),
    )
    if not res.get("ok"):
        raise HTTPException(status_code=500, detail=res.get("error") or "No se pudo abrir Chrome en Computrabajo.")
    return {
        **res,
        "correo_sugerido": correo_sugerido,
    }


@router.get("/computrabajo/estado_perfil/{usuario_id}")
def estado_perfil_computrabajo_endpoint(usuario_id: str):
    """Consulta si la ventana manual de Chrome en Computrabajo sigue abierta o ya tiene perfil persistente."""
    uid = (usuario_id or "default_user").strip() or "default_user"
    import computrabajo_automation as ct_auto
    en_uso, pid_uso = ct_auto.perfil_chrome_en_uso(uid)
    profile_dir = ct_auto.obtener_profile_dir_computrabajo(uid)
    tiene_cookies = os.path.exists(os.path.join(profile_dir, "Default", "Cookies"))
    return {
        "ok": True,
        "usuario_id": uid,
        "ventana_abierta": en_uso,
        "pid": pid_uso,
        "chrome_profile_existe": tiene_cookies,
    }


@router.post("/aldaba/abrir_acceso")
def abrir_acceso_manual_aldaba_endpoint(req: AbrirAccesoManualRequest):
    """Abre una ventana de Chrome real sobre el perfil persistente de Aldaba para PIN/CAPTCHA o envío directo."""
    uid = (req.usuario_id or "default_user").strip() or "default_user"
    usuario_doc: Optional[Dict[str, Any]] = None
    if uid != "default_user":
        usuario_doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True)
        if not usuario_doc:
            raise HTTPException(status_code=404, detail="Usuario autenticado no encontrado en MongoDB.")

    correo_sugerido = (
        ((usuario_doc or {}).get("correo_vacantes") or "").strip().lower()
        or (req.correo_vacantes or "").strip().lower()
    )

    import aldaba_automation as al_auto
    res = al_auto.abrir_ventana_acceso_manual_aldaba(
        usuario_id=uid,
        url=req.url_objetivo,
        usuario_doc=usuario_doc,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=500, detail=res.get("error") or "No se pudo abrir Chrome en Aldaba.")
    return {
        **res,
        "correo_sugerido": correo_sugerido,
    }


@router.get("/aldaba/estado_perfil/{usuario_id}")
def estado_perfil_aldaba_endpoint(usuario_id: str):
    """Consulta si la ventana manual de Chrome en Aldaba sigue abierta o ya tiene perfil persistente."""
    uid = (usuario_id or "default_user").strip() or "default_user"
    import aldaba_automation as al_auto
    en_uso, pid_uso = al_auto.perfil_chrome_en_uso(uid)
    profile_dir = al_auto.obtener_profile_dir_aldaba(uid)
    tiene_cookies = os.path.exists(os.path.join(profile_dir, "Default", "Cookies"))
    return {
        "ok": True,
        "usuario_id": uid,
        "ventana_abierta": en_uso,
        "pid": pid_uso,
        "chrome_profile_existe": tiene_cookies,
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
