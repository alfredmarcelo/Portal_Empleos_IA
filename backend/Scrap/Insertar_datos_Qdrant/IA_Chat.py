import asyncio
import re
import time
import uuid
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Any, Optional, List, Dict, Tuple
from curriculums_db import db_get_curriculum, db_list_curriculums
from aplicacion_api import (
    AplicarAutomaticoRequest,
    crear_y_lanzar_job_aplicacion,
    obtener_jobs_memoria_aplicacion,
    obtener_vacante_keys_activas_usuario,
)
from postulaciones_db import db_obtener_cuota_chat_usuario
from chat_automatizacion import (
    detectar_intencion_automatizacion_chat,
    historial_espera_respuesta_alcance_cv,
    planificar_automatizacion_chat,
)
from chat_busqueda import (
    detectar_intencion_busqueda_vacantes_chat,
    ejecutar_busqueda_vacantes_chat,
)
from chat_ollama import (
    query_ollama,
    DEFAULT_MODEL,
    es_consulta_sistema_interno,
    filtrar_fugas_sistema,
    MENSAJE_CONFIDENCIALIDAD_SISTEMA
)

route = APIRouter(prefix="/users", tags=["users"])

CHAT_JOBS: Dict[str, Dict[str, Any]] = {}
CHAT_TASKS: set = set()
CHAT_JOB_TTL_SECONDS = 900


def _limpiar_jobs_expirados():
    """Elimina trabajos de chat antiguos para evitar crecimiento ilimitado en memoria."""
    ahora = time.time()
    expirados = [
        jid for jid, job in CHAT_JOBS.items()
        if ahora - job.get("created_at", 0) > CHAT_JOB_TTL_SECONDS
    ]
    for jid in expirados:
        CHAT_JOBS.pop(jid, None)


def _formatear_respuesta_chat(respuesta_ia: str) -> Dict[str, Any]:
    """Construye la estructura estándar de respuesta consumida por el frontend."""
    return {
        "output": respuesta_ia,
        "response": respuesta_ia,
        "IA_text": respuesta_ia,
        "message": {
            "role": "assistant",
            "content": respuesta_ia
        }
    }

class prompt(BaseModel):
    ususario_respuesta: Optional[str] = None
    chatInput: Optional[str] = None
    prompt: Optional[str] = None
    contexto_vacante: Optional[str] = None
    vacante: Optional[Any] = None
    system_prompt: Optional[str] = None
    messages: Optional[List[Dict[str, Any]]] = None
    model: Optional[str] = None
    usuario_id: Optional[str] = None
    cv_id: Optional[str] = None
    alcance_cv: Optional[str] = None
    cv_objetivo_id: Optional[str] = None
    accion_chat: Optional[str] = None
    consulta_original: Optional[str] = None
    cantidad_vacantes: Optional[int] = None

def formatear_datos_vacante(vacante: Any) -> str:
    """Convierte un objeto/diccionario de vacante en un texto formateado con sus campos."""
    if not vacante:
        return ""
    if isinstance(vacante, str):
        return vacante
    if isinstance(vacante, dict):
        p = vacante.get("payload", vacante) if isinstance(vacante.get("payload"), dict) else vacante
        puesto = p.get("Puesto") or p.get("puesto") or "No especificado"
        empresa = p.get("Nombre_Empresa") or p.get("nombre_empresa") or p.get("empresa") or "Confidencial"
        ubicacion = p.get("Ubicacion") or p.get("ubicacion") or "República Dominicana"
        modalidad = p.get("Modalidad") or p.get("modalidad") or "Presencial"
        sueldo = p.get("Sueldo_Texto") or p.get("Sueldo") or p.get("salario_mostrado") or "A convenir"
        horario = p.get("Horario") or p.get("horario") or "Tiempo Completo"
        telefono = p.get("Telefono") or p.get("Numero_Telefono") or p.get("telefono") or p.get("numero_telefono") or "Sin teléfono"
        if str(telefono).lower() in ["no especificado", "desconocido", "none", "null", ""]:
            telefono = "Sin teléfono"
        email = p.get("Email") or p.get("email") or "No especificado"
        descripcion = p.get("Descripcion") or p.get("descripcion") or "No especificada"
        req = p.get("Requisitos") or p.get("requisitos") or []
        req_texto = ", ".join(req) if isinstance(req, list) else str(req or "No especificados")

        return (
            f"Vacante específica actualmente seleccionada por el usuario:\n"
            f"- Puesto: {puesto}\n"
            f"- Empresa: {empresa}\n"
            f"- Ubicación: {ubicacion}\n"
            f"- Modalidad: {modalidad}\n"
            f"- Sueldo: {sueldo}\n"
            f"- Horario: {horario}\n"
            f"- Teléfono/WhatsApp de contacto: {telefono}\n"
            f"- Correo/Email de contacto: {email}\n"
            f"- Descripción: {descripcion}\n"
            f"- Requisitos: {req_texto}"
        )
    return str(vacante)

def _seleccionar_cv_rapido_chat(cvs: List[Dict[str, Any]], vacante: Any, contexto_vacante_texto: str = "") -> Dict[str, Any]:
    """Elige instantáneamente (sin I/O externo) el CV más afín a la vacante o el principal."""
    principal = next((c for c in cvs if c.get("principal") is True), None) or cvs[0]
    p = vacante.get("payload", vacante) if isinstance(vacante, dict) else {}
    texto_vac = " ".join([
        str(p.get("Puesto") or p.get("puesto") or ""),
        str(p.get("Descripcion") or p.get("descripcion") or ""),
        contexto_vacante_texto or "",
    ]).lower()
    tokens = {
        t for t in re.findall(r"[a-záéíóúñ]{4,}", texto_vac)
        if t not in ("para", "santo", "domingo", "trabajo", "area", "área", "puesto", "empresa")
    }
    if not tokens or len(cvs) <= 1:
        return principal

    mejor_cv = principal
    mejor_score = 0
    for cv in cvs:
        d = cv.get("datos") or {}
        blob = " ".join([
            str(cv.get("nombre") or ""),
            str(cv.get("profesion") or d.get("profesionTitulo") or ""),
            str(d.get("resumen") or ""),
            " ".join(str(x) for x in (d.get("habilidades") or [])),
            " ".join(str(ed.get("titulo") if isinstance(ed, dict) else ed) for ed in (d.get("educacion") or [])),
            " ".join(str(ex.get("puesto") if isinstance(ex, dict) else ex) for ex in (d.get("experiencia") or [])),
        ]).lower()
        score = sum(1 for t in tokens if t in blob)
        if score > mejor_score:
            mejor_score = score
            mejor_cv = cv
    return mejor_cv


def _obtener_contexto_cv_chat(
    usuario_id: Optional[str],
    cv_id: Optional[str],
    vacante: Any,
    contexto_vacante_texto: str = "",
) -> str:
    """Construye un resumen laboral del CV seleccionado (o elegido automáticamente) para el prompt del chat."""
    uid = str(usuario_id or "").strip()
    if not uid or uid == "default_user":
        return ""
    try:
        cv_sel = None
        cv_id_limpio = str(cv_id or "").strip()
        modo_auto = not cv_id_limpio or cv_id_limpio.lower() in ("automatico", "auto")
        if not modo_auto:
            cv_sel = db_get_curriculum(cv_id_limpio, uid)
        if not cv_sel:
            cvs = db_list_curriculums(uid)
            if not cvs:
                return ""
            cv_sel = _seleccionar_cv_rapido_chat(cvs, vacante, contexto_vacante_texto)
            etiqueta = "Currículum elegido automáticamente según la vacante/principal"
        else:
            etiqueta = "Currículum seleccionado manualmente por el usuario"

        datos = cv_sel.get("datos") or {}
        nombre_cv = cv_sel.get("nombre") or "Currículum"
        profesion = datos.get("profesionTitulo") or cv_sel.get("profesion") or "No especificada"
        resumen = str(datos.get("resumen") or "").strip()[:450]
        habilidades = ", ".join(str(h) for h in (datos.get("habilidades") or [])[:12] if str(h).strip())
        educacion = "; ".join(
            f"{ed.get('titulo', '')} ({ed.get('institucion', '')})".strip(" ()")
            if isinstance(ed, dict) else str(ed)
            for ed in (datos.get("educacion") or [])[:4]
            if ed
        )
        experiencia = "; ".join(
            f"{ex.get('puesto', '')} en {ex.get('empresa', '')}".strip()
            if isinstance(ex, dict) else str(ex)
            for ex in (datos.get("experiencia") or [])[:4]
            if ex
        )
        lineas = [
            f"{etiqueta}: {nombre_cv}",
            f"- Área / Título profesional: {profesion}",
        ]
        if resumen:
            lineas.append(f"- Resumen profesional: {resumen}")
        if habilidades:
            lineas.append(f"- Habilidades: {habilidades}")
        if educacion:
            lineas.append(f"- Educación: {educacion}")
        if experiencia:
            lineas.append(f"- Experiencia: {experiencia}")
        return "\n".join(lineas)
    except Exception:
        return ""


def _preparar_chat(usuario_respuesta: prompt):
    """Extrae el prompt, valida confidencialidad y construye los mensajes del sistema e historial."""
    texto_usuario = usuario_respuesta.ususario_respuesta or usuario_respuesta.chatInput or usuario_respuesta.prompt
    if not texto_usuario and usuario_respuesta.messages:
        for m in reversed(usuario_respuesta.messages):
            if m.get("role") == "user":
                texto_usuario = m.get("content")
                break
        if not texto_usuario and usuario_respuesta.messages:
            texto_usuario = str(usuario_respuesta.messages[-1].get("content", ""))

    texto_usuario = (texto_usuario or "").strip() or "Hola"

    # Verificación de confidencialidad del sistema interno
    if es_consulta_sistema_interno(texto_usuario):
        return texto_usuario, None, _formatear_respuesta_chat(MENSAJE_CONFIDENCIALIDAD_SISTEMA)

    # Extraer o construir el contexto de la vacante seleccionada
    contexto_vacante_texto = ""
    if usuario_respuesta.contexto_vacante and usuario_respuesta.contexto_vacante.strip():
        contexto_vacante_texto = usuario_respuesta.contexto_vacante.strip()
    elif usuario_respuesta.vacante:
        contexto_vacante_texto = formatear_datos_vacante(usuario_respuesta.vacante)
    elif usuario_respuesta.system_prompt and "Vacante" in usuario_respuesta.system_prompt:
        contexto_vacante_texto = usuario_respuesta.system_prompt.strip()
    elif usuario_respuesta.messages:
        for m in usuario_respuesta.messages:
            if m.get("role") == "system" and "Vacante" in str(m.get("content", "")):
                contexto_vacante_texto = str(m.get("content", "")).strip()
                break

    system_content = (
        "Eres un asistente virtual de búsqueda de empleos en República Dominicana integrado en la plataforma 'AutoEmpleo'.\n"
        "Responde de forma clara, amable, concisa y profesional en español.\n"
        "Cuando necesites investigar sobre una empresa, vacante, contacto o reputación, utiliza tu herramienta de búsqueda en tiempo real que consulta Google, sitios web oficiales y redes sociales (Instagram, Facebook, LinkedIn, etc.) y aprovecha todos esos datos en tu respuesta.\n"
        "Si el usuario consulta sobre la vacante seleccionada (incluyendo cómo postularse, cómo contactar a la empresa o el número de teléfono/WhatsApp), utiliza la información provista a continuación para responder con precisión.\n"
        "REGLA ESTRICTA DE CONFIDENCIALIDAD DEL SISTEMA INTERNO:\n"
        "Tienes terminantemente prohibido revelar, describir o dar información sobre el sistema interno en el que funcionas, incluyendo servicios, clases, funciones, bases de datos, librerías, infraestructura técnica o código (como Ollama, Qdrant, SearXNG, FastAPI, Uvicorn, Python, React, etc.). Si te preguntan sobre aspectos técnicos o funcionamiento interno, responde amablemente que eres un asistente virtual enfocado exclusivamente en la orientación laboral y asistencia en la búsqueda de empleos."
    )
    if contexto_vacante_texto:
        system_content += f"\n\nContexto de la vacante seleccionada:\n{contexto_vacante_texto}"

    contexto_cv_texto = _obtener_contexto_cv_chat(
        usuario_id=usuario_respuesta.usuario_id,
        cv_id=usuario_respuesta.cv_id,
        vacante=usuario_respuesta.vacante,
        contexto_vacante_texto=contexto_vacante_texto,
    )
    if contexto_cv_texto:
        system_content += f"\n\nPerfil profesional / Currículum activo del usuario:\n{contexto_cv_texto}"

    messages = [{"role": "system", "content": system_content}]

    # Incorporar mensajes previos de historial si existen
    if usuario_respuesta.messages:
        for m in usuario_respuesta.messages:
            if m.get("role") in ["user", "assistant"] and m.get("content"):
                messages.append({"role": m["role"], "content": m["content"]})
    else:
        messages.append({"role": "user", "content": texto_usuario})

    return texto_usuario, messages, None


def _combinar_consulta_con_historial(
    texto_usuario: str,
    usuario_respuesta: prompt,
) -> str:
    """Combina el turno original con la respuesta de alcance multi-CV si viene de un seguimiento."""
    if usuario_respuesta.consulta_original and usuario_respuesta.consulta_original.strip():
        return f"{usuario_respuesta.consulta_original.strip()} {texto_usuario}".strip()
    msgs = usuario_respuesta.messages or []
    if historial_espera_respuesta_alcance_cv(msgs):
        usuarios_prev = [
            str(m.get("content") or "").strip()
            for m in msgs[:-1]
            if m.get("role") == "user" and str(m.get("content") or "").strip()
        ]
        if usuarios_prev:
            return f"{usuarios_prev[-1]} {texto_usuario}".strip()
    return texto_usuario


async def _ejecutar_automatizacion_chat(texto_usuario: str, usuario_respuesta: prompt) -> Dict[str, Any]:
    """Planifica vacantes según uno o varios CVs y lanza hasta 5 jobs simultáneos."""
    uid = str(usuario_respuesta.usuario_id or "").strip()
    consulta_compuesta = _combinar_consulta_con_historial(texto_usuario, usuario_respuesta)
    active_keys = obtener_vacante_keys_activas_usuario(uid) if uid else set()

    plan = await planificar_automatizacion_chat(
        usuario_id=uid,
        texto_usuario=consulta_compuesta,
        cv_id=usuario_respuesta.cv_id,
        alcance_cv=usuario_respuesta.alcance_cv,
        cv_objetivo_id=usuario_respuesta.cv_objetivo_id,
        messages=usuario_respuesta.messages,
        active_keys=active_keys,
        cantidad_forzada=usuario_respuesta.cantidad_vacantes,
        jobs_memoria_dict=obtener_jobs_memoria_aplicacion(),
    )

    if plan.get("status") != "listo":
        msg_txt = filtrar_fugas_sistema(plan.get("mensaje") or "No fue posible iniciar la automatización.")
        res_bloqueado = {
            **_formatear_respuesta_chat(msg_txt),
            "auto_apply_action": plan.get("auto_apply_action"),
        }
        if uid and uid != "default_user":
            res_bloqueado["auto_quota"] = db_obtener_cuota_chat_usuario(
                uid, jobs_memoria_dict=obtener_jobs_memoria_aplicacion()
            )
        return res_bloqueado

    jobs_lanzados: List[Dict[str, Any]] = []
    errores_lanzamiento: List[Dict[str, Any]] = []
    seleccionadas = plan.get("seleccionadas") or []

    async def _lanzar_uno(item: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        req_job = AplicarAutomaticoRequest(
            id_oferta=str(item.get("id_oferta") or "") or None,
            url_oferta=item.get("url_oferta") or None,
            url_postular=item.get("url_postular") or None,
            puesto=item.get("puesto") or None,
            empresa=item.get("empresa") or None,
            usuario_id=uid,
            correo_vacantes=plan.get("correo_vacantes") or None,
            cv_id=str(item.get("cv_id") or "") or None,
            enviar=bool(plan.get("enviar", True)),
            headless=True,
        )
        try:
            job = await crear_y_lanzar_job_aplicacion(
                req_job,
                cv_nombre_info=item.get("cv_nombre") or "",
                es_chat_ia=True,
            )
            return {
                "job_id": job.get("job_id"),
                "vacante_key": job.get("vacante_key") or item.get("vacante_key"),
                "status": job.get("status") or "queued",
                "etapa": job.get("etapa") or "En cola...",
                "puesto": item.get("puesto") or job.get("puesto"),
                "empresa": item.get("empresa") or job.get("empresa"),
                "nombre_portal": job.get("nombre_portal") or item.get("nombre_portal"),
                "plataforma": job.get("plataforma") or item.get("plataforma"),
                "id_oferta": item.get("id_oferta") or job.get("id_oferta"),
                "url_oferta": item.get("url_oferta") or job.get("url_objetivo"),
                "url_postular": item.get("url_postular") or "",
                "cv_id": item.get("cv_id"),
                "cv_nombre": item.get("cv_nombre"),
                "afinidad_pct": item.get("afinidad_pct"),
                "motivo": item.get("motivo"),
                "vacante_obj": item.get("vacante_obj"),
            }, None
        except HTTPException as exc:
            return None, {"puesto": item.get("puesto") or "", "error": str(exc.detail)}
        except Exception as exc:
            return None, {"puesto": item.get("puesto") or "", "error": str(exc)}

    resultados_lanzamiento = await asyncio.gather(*(_lanzar_uno(it) for it in seleccionadas))
    for job_ok, err_item in resultados_lanzamiento:
        if job_ok:
            jobs_lanzados.append(job_ok)
        elif err_item:
            errores_lanzamiento.append(err_item)

    if not jobs_lanzados:
        motivos = "; ".join(f"{e['puesto']}: {e['error']}" for e in errores_lanzamiento[:3])
        msg_fail = f"No se pudo iniciar ninguna postulación automática ({motivos or 'sin vacantes disponibles'})."
        return {
            **_formatear_respuesta_chat(filtrar_fugas_sistema(msg_fail)),
            "auto_apply_action": {"tipo": "sin_vacantes", "errores": errores_lanzamiento},
        }

    distribucion = plan.get("distribucion") or []
    resumen_dist = ", ".join(
        f"**{d['cantidad']}** para *{d['cv_nombre']}*"
        for d in distribucion
    )
    aviso_limite = ""
    if plan.get("recortado_por_cuota"):
        c_prev = plan.get("cuota_previa") or {}
        aviso_limite = f" *(Se ajustó al cupo restante de tu marcador {c_prev.get('usadas', 0)}/{c_prev.get('limite', 5)}.)*"
    elif plan.get("recortado_por_limite"):
        aviso_limite = " *(Se aplicó el límite máximo de **5 vacantes** simultáneas.)*"
    cuota_actualizada = db_obtener_cuota_chat_usuario(
        uid, jobs_memoria_dict=obtener_jobs_memoria_aplicacion()
    )
    modo_txt = "de forma simultánea" if plan.get("enviar") else "en modo prueba (pre-envío, sin confirmar envío)"
    lineas_jobs = "\n".join(
        f"- **{j['puesto']}** · {j['empresa']} *({j['nombre_portal']} — CV: {j['cv_nombre']}, {j['afinidad_pct']}% afinidad)*"
        for j in jobs_lanzados
    )
    msg_final = (
        f"Inicié **{len(jobs_lanzados)} automatización(es)** {modo_txt}.{aviso_limite}\n\n"
        f"**Reparto por currículum:** {resumen_dist}\n\n"
        f"{lineas_jobs}\n\n"
        "Puedes seguir el progreso en tiempo real debajo de este mensaje o directamente en la lista de vacantes."
    )
    msg_final = filtrar_fugas_sistema(msg_final)

    return {
        **_formatear_respuesta_chat(msg_final),
        "auto_quota": cuota_actualizada,
        "auto_apply_action": {
            "tipo": "lote_iniciado",
            "enviar": bool(plan.get("enviar", True)),
            "limite": plan.get("limite", len(jobs_lanzados)),
            "alcance": plan.get("alcance", "uno"),
            "distribucion": distribucion,
            "jobs": jobs_lanzados,
            "errores": errores_lanzamiento,
        },
    }


async def _ejecutar_consulta_ia(
    texto_usuario: str,
    messages: List[Dict[str, Any]],
    usuario_respuesta: Optional[prompt] = None,
) -> Dict[str, Any]:
    """Ejecuta automatización solicitada desde el chat o query_ollama si es conversación normal."""
    if usuario_respuesta is not None and detectar_intencion_automatizacion_chat(
        texto_usuario,
        messages=usuario_respuesta.messages or messages,
        accion_chat=usuario_respuesta.accion_chat,
    ):
        try:
            return await _ejecutar_automatizacion_chat(texto_usuario, usuario_respuesta)
        except Exception as e:
            import traceback
            traceback.print_exc()
            return {
                **_formatear_respuesta_chat(
                    filtrar_fugas_sistema(
                        f"Ocurrió un inconveniente al planificar la automatización desde el chat: {e}"
                    )
                ),
                "auto_apply_action": {"tipo": "sin_vacantes"},
            }

    if usuario_respuesta is not None and detectar_intencion_busqueda_vacantes_chat(
        texto_usuario,
        accion_chat=usuario_respuesta.accion_chat,
        messages=usuario_respuesta.messages or messages,
    ):
        try:
            return await ejecutar_busqueda_vacantes_chat(
                texto_usuario=texto_usuario,
                usuario_id=str(usuario_respuesta.usuario_id or "").strip(),
                cv_id=usuario_respuesta.cv_id,
            )
        except Exception as e:
            import traceback
            traceback.print_exc()
            return {
                **_formatear_respuesta_chat(
                    filtrar_fugas_sistema(
                        f"Ocurrió un inconveniente al buscar vacantes desde el chat: {e}"
                    )
                ),
                "search_action": {"tipo": "sin_resultados", "vacantes_panel": [], "vacantes_destacadas": []},
            }

    print(f"Chat IA prompt recibido para Ollama local (modelo {DEFAULT_MODEL}): {texto_usuario[:100]}...")
    try:
        respuesta_ia = await query_ollama(messages, model=DEFAULT_MODEL, enable_tools=True)
        return _formatear_respuesta_chat(respuesta_ia)
    except Exception as e:
        print(f"Error al consultar Ollama local: {e}")
        fallback_msg = f"Recibí tu consulta: \"{texto_usuario}\". Estoy analizando las mejores opciones de empleo para ti."
        return _formatear_respuesta_chat(fallback_msg)


async def _procesar_job_chat(
    job_id: str,
    texto_usuario: str,
    messages: List[Dict[str, Any]],
    usuario_respuesta: Optional[prompt] = None,
):
    """Ejecuta un trabajo de chat en segundo plano y guarda el resultado para polling corto."""
    resultado = await _ejecutar_consulta_ia(texto_usuario, messages, usuario_respuesta=usuario_respuesta)
    if job_id in CHAT_JOBS:
        CHAT_JOBS[job_id] = {
            "status": "done",
            "created_at": CHAT_JOBS[job_id].get("created_at", time.time()),
            "result": resultado,
        }


@route.post('/Chat_llm/start')
@route.post('/Chat_llm/start/')
async def iniciar_session_chat(usuario_respuesta: prompt):
    """Inicia una consulta al chat IA de forma asíncrona para evitar timeouts HTTP del navegador."""
    _limpiar_jobs_expirados()
    texto_usuario, messages, respuesta_confidencial = _preparar_chat(usuario_respuesta)
    job_id = uuid.uuid4().hex

    if respuesta_confidencial is not None:
        CHAT_JOBS[job_id] = {
            "status": "done",
            "created_at": time.time(),
            "result": respuesta_confidencial,
        }
        return {"job_id": job_id, "status": "done", **respuesta_confidencial}

    CHAT_JOBS[job_id] = {
        "status": "pending",
        "created_at": time.time(),
        "result": None,
    }
    task = asyncio.create_task(_procesar_job_chat(job_id, texto_usuario, messages, usuario_respuesta=usuario_respuesta))
    CHAT_TASKS.add(task)
    task.add_done_callback(CHAT_TASKS.discard)
    return {"job_id": job_id, "status": "pending"}


@route.get('/Chat_llm/status/{job_id}')
@route.get('/Chat_llm/status/{job_id}/')
async def obtener_estado_chat(job_id: str):
    """Devuelve el estado actual de un trabajo de chat iniciado con /Chat_llm/start."""
    _limpiar_jobs_expirados()
    job = CHAT_JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Trabajo de chat no encontrado o expirado")

    if job["status"] == "pending":
        return {"job_id": job_id, "status": "pending"}

    resultado = job.get("result") or _formatear_respuesta_chat("No se obtuvo respuesta del modelo.")
    return {"job_id": job_id, "status": "done", **resultado}


@route.get('/Chat_llm/cuota/{usuario_id}')
@route.get('/Chat_llm/cuota/{usuario_id}/')
async def obtener_cuota_chat_endpoint(usuario_id: str):
    """Devuelve el marcador actual de vacantes automatizadas en el Chat IA (excluye errores)."""
    return db_obtener_cuota_chat_usuario(
        usuario_id,
        jobs_memoria_dict=obtener_jobs_memoria_aplicacion(),
    )


@route.post('/Chat_llm/')
@route.post('/Chat_llm')
async def Abrir_session_Chat(usuario_respuesta: prompt):
    texto_usuario, messages, respuesta_confidencial = _preparar_chat(usuario_respuesta)
    if respuesta_confidencial is not None:
        return respuesta_confidencial
    return await _ejecutar_consulta_ia(texto_usuario, messages, usuario_respuesta=usuario_respuesta)
