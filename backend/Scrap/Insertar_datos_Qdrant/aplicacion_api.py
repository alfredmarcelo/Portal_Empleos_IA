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

router = APIRouter(prefix="/api/aplicar_automatico", tags=["Postulación Automática"])

SCRIPT_APLICAR = os.path.join(ROOT_DIR, "Pruebas_aplicar_vacantes.py")
PYTHON_BIN = os.path.join(ROOT_DIR, "backend", ".AppCurriculumLinux", "bin", "python3")
if not os.path.exists(PYTHON_BIN):
    PYTHON_BIN = sys.executable

_JOBS: Dict[str, Dict[str, Any]] = {}


class AplicarAutomaticoRequest(BaseModel):
    id_oferta: Optional[str] = None
    url_oferta: Optional[str] = None
    url_postular: Optional[str] = None
    puesto: Optional[str] = None
    empresa: Optional[str] = None
    busqueda: Optional[str] = None
    enviar: bool = False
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
        job["resultado"] = parsed
    except Exception as e:
        job["status"] = "done"
        job["ok"] = False
        job["error"] = str(e)


@router.post("/resolver")
def resolver_vacante_json_endpoint(req: AplicarAutomaticoRequest):
    """Resuelve si la vacante pertenece al catálogo habilitado (`vacantes_trabajosdiarios.json`)."""
    match = pav.resolver_vacante_desde_json(
        ruta_json=pav.DEFAULT_VACANTES_JSON,
        id_oferta=req.id_oferta,
        url_vacante=req.url_oferta or req.url_postular,
        puesto=req.puesto,
        empresa=req.empresa,
    )
    if not match:
        return {
            "encontrada_en_json": False,
            "disponible_automatizacion": False,
            "motivo": "Por el momento la postulación automática solo está disponible para vacantes de TrabajosDiarios (vacantes_trabajosdiarios.json).",
            "url_oferta": req.url_oferta or "",
            "url_postular": req.url_postular or "",
        }
    return {
        "encontrada_en_json": True,
        "disponible_automatizacion": True,
        "id_oferta": match.get("id_oferta"),
        "puesto": match.get("puesto"),
        "empresa": match.get("empresa"),
        "url_oferta": match.get("url_oferta") or "",
        "url_postular": match.get("url_postular") or "",
    }


@router.post("/start")
async def iniciar_aplicacion_automatica(req: AplicarAutomaticoRequest):
    """Inicia en segundo plano `Pruebas_aplicar_vacantes.py` solo para vacantes presentes en `vacantes_trabajosdiarios.json`."""
    match = pav.resolver_vacante_desde_json(
        ruta_json=pav.DEFAULT_VACANTES_JSON,
        id_oferta=req.id_oferta,
        url_vacante=req.url_oferta or req.url_postular,
        puesto=req.puesto,
        empresa=req.empresa,
    )
    if not match:
        raise HTTPException(
            status_code=400,
            detail="Por el momento la postulación automática solo está disponible para vacantes de TrabajosDiarios incluidas en vacantes_trabajosdiarios.json.",
        )

    url_final = str(match.get("url_oferta") or match.get("url_postular") or "").strip()
    id_final = str(match.get("id_oferta") or pav._extraer_id_oferta_url(url_final)).strip()

    if not url_final.startswith(("http://", "https://")):
        raise HTTPException(
            status_code=400,
            detail="La vacante seleccionada en vacantes_trabajosdiarios.json no tiene una URL válida.",
        )

    cmd = [PYTHON_BIN, SCRIPT_APLICAR, "--rapido", "--url-vacante", url_final]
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

    job_id = str(uuid.uuid4())
    _JOBS[job_id] = {
        "job_id": job_id,
        "status": "queued",
        "ok": None,
        "created_at": time.time(),
        "url_objetivo": url_final,
        "id_oferta": id_final,
        "encontrada_en_json": bool(match),
        "etapa": "En cola...",
        "resultado": None,
        "error": None,
    }
    asyncio.create_task(_ejecutar_job_aplicacion(job_id, cmd))
    return _JOBS[job_id]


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
