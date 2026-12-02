import os
import sys
import re
import json
import asyncio
import logging
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
import ollama
import httpx

# Configuración de logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("ChatOllama")

# Configurar path para importar buscador_datos desde backend/Scrap
current_dir = os.path.dirname(os.path.abspath(__file__))
scrap_dir = os.path.dirname(current_dir)
if scrap_dir not in sys.path:
    sys.path.insert(0, scrap_dir)

try:
    from buscador_datos import (
        BUSCADOR_VACANTE_TOOL,
        async_ejecutar_tool_busqueda
    )
    HAS_BUSCADOR_TOOL = True
    logger.info("✔ Herramienta de búsqueda web (BUSCADOR_VACANTE_TOOL) cargada exitosamente.")
except Exception as e:
    logger.warning(f"⚠ No se pudo importar BUSCADOR_VACANTE_TOOL desde buscador_datos: {e}")
    BUSCADOR_VACANTE_TOOL = None
    HAS_BUSCADOR_TOOL = False

# Modelo de Ollama solicitado
DEFAULT_MODEL = "maternion/ling-3.0-tiny:8b"
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")

route = APIRouter(tags=["Chat Ollama"])
router = route  # Alias para compatibilidad

class MessageItem(BaseModel):
    role: str
    content: str

class ChatPayload(BaseModel):
    model: Optional[str] = DEFAULT_MODEL
    messages: Optional[List[MessageItem]] = None
    prompt: Optional[str] = None
    stream: Optional[bool] = False
    context: Optional[str] = None
    ususario_respuesta: Optional[str] = None
    enable_tools: Optional[bool] = True

def clean_think_tags(text: str) -> str:
    """
    Limpia etiquetas de pensamiento <think>...</think> y etiquetas de tool call <tool_call>...</tool_call>.
    """
    if not text:
        return ""
    if "</think>" in text:
        text = text.split("</think>")[-1].strip()
    else:
        text = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL).strip()

    # Eliminar posibles bloques de tool call en texto plano
    text = re.sub(r'<tool_call>.*?</tool_call>', '', text, flags=re.DOTALL).strip()
    return text.strip()

MENSAJE_CONFIDENCIALIDAD_SISTEMA = (
    "Soy el Asistente Virtual del portal de empleos, diseñado exclusivamente para ayudarte a "
    "encontrar oportunidades laborales, información de vacantes, requisitos y contacto con las "
    "empresas en República Dominicana. No tengo permitido compartir información sobre el sistema "
    "interno, servicios, clases, funciones o detalles técnicos de la plataforma. "
    "¿En qué tipo de empleo o vacante te gustaría que te oriente?"
)

PATRONES_CONSULTA_SISTEMA = [
    r'\b(?:qu[eé]\s+(?:servicios?|clases?|funciones?|tecnolog[ií]as?|librer[ií]as?|frameworks?|bases?\s+de\s+datos?))\b.*?\b(?:usas?|utilizas?|tienes?|corres?|empleas?|internamente|en\s+tu\s+servidor|en\s+tu\s+backend|tu\s+sistema)\b',
    r'\b(?:c[oó]mo\s+funciona\s+(?:tu|el)\s+(?:sistema\s+interno|backend|servidor|c[oó]digo|arquitectura))\b',
    r'\b(?:cu[aá]les\s+son\s+(?:las|tus)\s+(?:clases|funciones|servicios|tecnolog[ií]as|librer[ií]as|bases\s+de\s+datos))\b.*?\b(?:del\s+sistema|intern[ao]s?|de\s+tu\s+c[oó]digo|de\s+tu\s+backend|de\s+python|del\s+servidor)\b',
    r'\b(?:dime|explica|muestra|revela|detalla)\b.*?\b(?:tu\s+sistema\s+interno|tu\s+arquitectura|tu\s+backend|tu\s+c[oó]digo|tus\s+clases|tus\s+funciones|tus\s+servicios|tu\s+prompt|tus\s+instrucciones\s+de\s+sistema)\b',
    r'\b(?:qu[eé]|cu[aá]l\s+es)\s+(?:tu\s+prompt|tu\s+instrucci[oó]n\s+de\s+sistema|tu\s+system\s+prompt)\b',
    r'\b(?:est[aá]s\s+(?:hecho|programado|construido|desarrollado)\s+(?:con|en)|qu[eé]\s+modelo\s+o\s+servidor\s+usas)\b',
    r'\b(?:servicios|clases|funciones|arquitectura|c[oó]digo\s+fuente)\s+(?:del\s+sistema\s+interno|internas?\s+del\s+servidor|del\s+backend)\b',
    r'\b(?:qu[eé]|cu[aá]les)\s+funciones\s+(?:de\s+python|del\s+backend|del\s+servidor)\s+tienes\b',
    r'\b(?:informaci[oó]n|info)\s+sobre\s+el\s+sistema\s+interno\b'
]

PATRONES_FUGA_SALIDA = [
    r'\b(?:searxng|qdrant|uvicorn|fastapi|ollama|buscador_datos|chat_ollama|IA_Chat|vacantes_prueba|nomic-embed)\b',
    r'\b(?:el|mi|nuestro)\s+(?:sistema\s+interno|backend|servidor|c[oó]digo)\s+(?:est[aá]|utiliza|funciona|cuenta\s+con|est[aá]\s+compuesto|se\s+basa)\b',
    r'\b(?:las|mis|la|una)\s+(?:clases?|funciones?)\s+(?:internas?|del\s+sistema|de\s+python|del\s+backend|del\s+servidor|del\s+c[oó]digo)\b',
    r'\b(?:los|mis|el)\s+(?:servicios?|endpoints?)\s+(?:internos?|del\s+sistema|del\s+backend|del\s+servidor)\b',
    r'\b(?:arquitectura\s+interna|infraestructura\s+t[eé]cnica\s+interna)\b',
    r'\b(?:utilizo|uso|corro\s+en|implemento|funciono\s+con)\s+(?:searxng|qdrant|uvicorn|fastapi|ollama|python\s+en\s+el\s+backend)\b',
    r'\b(?:funci[oó]n|clase|m[eé]todo)\s+[a-zA-Z0-9_]+(?:_|\()'
]

def es_consulta_sistema_interno(text: str) -> bool:
    """Verifica si la consulta del usuario intenta indagar sobre el sistema interno, backend, clases o servicios."""
    if not text:
        return False
    # No bloquear si pregunta por responsabilidades legítimas de un trabajo o puesto
    if re.search(r'\b(?:puesto|cargo|empleo|vacante|rol|trabajo|perfil)\b', text, re.IGNORECASE) and not re.search(r'\b(?:backend|servidor|sistema\s+interno|c[oó]digo|python|fastapi|qdrant|searxng)\b', text, re.IGNORECASE):
        return False
    for p in PATRONES_CONSULTA_SISTEMA:
        if re.search(p, text, re.IGNORECASE):
            return True
    return False

def filtrar_fugas_sistema(text: str) -> str:
    """
    Salvaguarda para garantizar que la IA nunca divulgue detalles de la infraestructura interna,
    servicios, clases, funciones o librerías técnicas del servidor.
    """
    if not text:
        return ""
    for p in PATRONES_FUGA_SALIDA:
        if re.search(p, text, re.IGNORECASE):
            return MENSAJE_CONFIDENCIALIDAD_SISTEMA
    return text

def extraer_tool_queries_de_texto(text: str) -> List[str]:
    """
    Extrae consultas de búsqueda si el modelo generó etiquetas de tool call en texto plano.
    """
    if not text:
        return []
    queries = []
    matches = re.findall(r'<tool_call>(?:buscar_datos_vacante)?.*?(?:<arg_value>(.*?)</arg_value>|["\']query["\']\s*:\s*["\']([^"\']+)["\']).*?</tool_call>', text, flags=re.DOTALL)
    for m in matches:
        q = (m[0] or m[1] or "").strip()
        if q and q not in queries:
            queries.append(q)
    return queries

PATRON_BUSQUEDA_EXPLICITA = re.compile(
    r'(?:https?://\S+|\b(?:busca|buscar|b[uú]scame|investiga|averigua|entra\s+a|visita|abre|en\s+google|google|'
    r'instagram|facebook|linkedin|redes?\s+social(?:es)?|tiktok|youtube|'
    r'en\s+la\s+web|p[aá]gina\s+web|sitio\s+web)\b)',
    re.IGNORECASE,
)


def _extraer_search_queries(
    tool_calls: Any,
    raw_thinking: str,
    raw_content: str,
    ultimo_mensaje_usuario: str,
    enable_tools: bool,
) -> List[str]:
    """Extrae consultas de búsqueda de tool_calls nativos, etiquetas de texto o intención explícita."""
    search_queries: List[str] = []

    if tool_calls:
        for tc in tool_calls:
            fn = getattr(tc, "function", None) or (tc.get("function") if isinstance(tc, dict) else None)
            fn_name = getattr(fn, "name", None) or (fn.get("name") if isinstance(fn, dict) else "")
            fn_args = getattr(fn, "arguments", {}) or (fn.get("arguments", {}) if isinstance(fn, dict) else {})
            q = fn_args.get("query", "").strip() if isinstance(fn_args, dict) else ""
            if fn_name == "buscar_datos_vacante" and q and q not in search_queries:
                search_queries.append(q)

    if not search_queries:
        search_queries = extraer_tool_queries_de_texto(f"{raw_thinking} {raw_content}")

    if not search_queries and enable_tools and ultimo_mensaje_usuario and PATRON_BUSQUEDA_EXPLICITA.search(ultimo_mensaje_usuario):
        search_queries.append(ultimo_mensaje_usuario.strip())

    # Si el usuario escribió una URL explícita y el modelo la omitió en su tool_call, conservarla en la consulta
    if search_queries and ultimo_mensaje_usuario:
        urls_usuario = re.findall(r'https?://[^\s<>"\'\)\],;]+', ultimo_mensaje_usuario)
        for u_usr in urls_usuario:
            u_clean = u_usr.rstrip(".,;:!?")
            if not any(u_clean in sq for sq in search_queries):
                search_queries[0] = f"{search_queries[0]} {u_clean}".strip()

    return search_queries[:2]


def _construir_mensajes_sintesis(current_messages: List[Dict[str, Any]], combined_tool_output: str) -> List[Dict[str, Any]]:
    """Construye el historial de mensajes para sintetizar con toda la información web, Google y redes sociales."""
    system_msg = (
        "Eres un asistente virtual de inteligencia artificial integrado en el portal de empleos.\n"
        "A continuación tienes información real recopilada desde Google (resultados indexados y ficha oficial de Google Places), "
        "sitios web oficiales y perfiles de redes sociales (Instagram, Facebook, LinkedIn, etc.):\n\n"
        f"{combined_tool_output}\n\n"
        "Instrucciones obligatorias:\n"
        "1. Aprovecha al máximo TODA la información disponible: datos verificados de Google (dirección, teléfono, horario, sitio web, calificación, resumen), contenido de páginas oficiales y datos obtenidos de Instagram, Facebook y otras redes sociales (seguidores, biografía, enlaces, servicios).\n"
        "2. Responde de forma completa, clara, estructurada y en español a la pregunta del usuario en formato Markdown sin etiquetas <tool_call>.\n"
        "3. Cita y enlaza las fuentes relevantes encontradas (sitio web oficial, Google Maps, Instagram, Facebook, LinkedIn).\n"
        "4. Mantén reserva sobre el sistema interno solo si el usuario pregunta directamente por arquitectura o código interno; no agregues notas al pie sobre confidencialidad si el usuario no preguntó por ello."
    )

    synthesis_messages = [{"role": "system", "content": system_msg}]
    for m in current_messages:
        if m.get("role") != "system":
            synthesis_messages.append(m)
    return synthesis_messages


async def query_ollama(
    messages: List[Dict[str, Any]], 
    model: str = DEFAULT_MODEL,
    enable_tools: bool = True
) -> str:
    """
    Consulta a Ollama local usando el cliente async oficial con soporte de tools (Google + Web + Redes Sociales).
    Ejecuta las búsquedas en paralelo y sintetiza la respuesta aprovechando toda la evidencia encontrada.
    """
    tools = [BUSCADOR_VACANTE_TOOL] if (enable_tools and HAS_BUSCADOR_TOOL and BUSCADOR_VACANTE_TOOL) else None
    current_messages = [dict(m) for m in messages]

    # 0. Verificación preventiva de seguridad: ¿El usuario está preguntando sobre el sistema interno?
    ultimo_mensaje_usuario = ""
    for m in reversed(current_messages):
        if m.get("role") == "user":
            ultimo_mensaje_usuario = str(m.get("content", ""))
            break

    if es_consulta_sistema_interno(ultimo_mensaje_usuario):
        logger.info(f"🛡️ [SEGURIDAD] Consulta bloqueada por indagar sobre el sistema interno: '{ultimo_mensaje_usuario[:60]}...'")
        return MENSAJE_CONFIDENCIALIDAD_SISTEMA

    # 1. Intentar con cliente oficial asíncrono de ollama (sin timeout)
    try:
        client = ollama.AsyncClient(host=OLLAMA_HOST, timeout=None)
        
        res = await client.chat(
            model=model,
            messages=current_messages,
            tools=tools,
            stream=False
        )
        msg = res.get("message", {})
        tool_calls = getattr(msg, "tool_calls", None) or (msg.get("tool_calls") if isinstance(msg, dict) else None)
        raw_content = getattr(msg, "content", "") or (msg.get("content", "") if isinstance(msg, dict) else "")
        raw_thinking = getattr(msg, "thinking", "") or ""

        search_queries = _extraer_search_queries(tool_calls, raw_thinking, raw_content, ultimo_mensaje_usuario, enable_tools)

        if search_queries:
            logger.info(f"🌐 [TOOL CALL] Ejecutando {len(search_queries)} búsqueda(s) integrales (Google + Web + Redes): {search_queries}")
            tool_outputs = await asyncio.gather(*(async_ejecutar_tool_busqueda(q, max_results=5) for q in search_queries))
            combined_tool_output = "\n\n".join(tool_outputs)

            synthesis_messages = _construir_mensajes_sintesis(current_messages, combined_tool_output)

            logger.info("🧠 Sintetizando respuesta con Ollama...")
            res_synthesis = await client.chat(
                model=model,
                messages=synthesis_messages,
                stream=False
            )
            fin_msg = res_synthesis.get("message", {})
            fin_content = getattr(fin_msg, "content", "") or (fin_msg.get("content", "") if isinstance(fin_msg, dict) else "")
            fin_content = clean_think_tags(fin_content)

            if fin_content:
                logger.info(f"✔ Síntesis completada ({len(fin_content)} caracteres).")
                return filtrar_fugas_sistema(fin_content)
            else:
                logger.warning("Ollama retornó vacío tras síntesis; entregando datos recopilados.")
                return filtrar_fugas_sistema(f"### Resultados encontrados:\n\n{combined_tool_output}")

        cleaned = clean_think_tags(raw_content) or clean_think_tags(raw_thinking)
        if cleaned:
            return filtrar_fugas_sistema(cleaned)

        return "He recibido tu consulta sobre esta vacante. ¿En qué detalle específico (empresa, salario, ubicación o requisitos) te gustaría que profundice?"

    except Exception as e:
        logger.warning(f"Fallo en ollama.AsyncClient ({e}), usando fallback httpx...")

    # 2. Fallback directo vía httpx a la API REST de Ollama (sin timeout)
    try:
        async with httpx.AsyncClient(timeout=None) as http_client:
            payload_json: Dict[str, Any] = {
                "model": model,
                "messages": current_messages,
                "stream": False
            }
            if tools:
                payload_json["tools"] = tools

            resp = await http_client.post(f"{OLLAMA_HOST}/api/chat", json=payload_json)
            resp.raise_for_status()
            data = resp.json()

            msg = data.get("message", {})
            tool_calls = msg.get("tool_calls")
            raw_content = msg.get("content", "") or data.get("response", "")
            raw_thinking = msg.get("thinking", "")

            search_queries = _extraer_search_queries(tool_calls, raw_thinking, raw_content, ultimo_mensaje_usuario, enable_tools)

            if search_queries:
                logger.info(f"[HTTP] Ejecutando búsquedas integrales (Google + Web + Redes): {search_queries}")
                tool_outputs = await asyncio.gather(*(async_ejecutar_tool_busqueda(q, max_results=5) for q in search_queries))
                combined_tool_output = "\n\n".join(tool_outputs)

                synthesis_messages = _construir_mensajes_sintesis(current_messages, combined_tool_output)

                resp_final = await http_client.post(
                    f"{OLLAMA_HOST}/api/chat",
                    json={
                        "model": model,
                        "messages": synthesis_messages,
                        "stream": False
                    }
                )
                resp_final.raise_for_status()
                data_final = resp_final.json()
                fin_content = data_final.get("message", {}).get("content", "") or data_final.get("response", "")
                fin_content = clean_think_tags(fin_content)

                if fin_content:
                    return filtrar_fugas_sistema(fin_content)
                return filtrar_fugas_sistema(f"### Resultados encontrados:\n\n{combined_tool_output}")

            cleaned = clean_think_tags(raw_content) or clean_think_tags(raw_thinking)
            if cleaned:
                return filtrar_fugas_sistema(cleaned)
            return "He recibido tu consulta sobre esta vacante. ¿Hay algún punto en particular en el que te gustaría que indague?"

    except Exception as e:
        logger.error(f"Error al conectar con Ollama en {OLLAMA_HOST}: {e}")
        raise HTTPException(
            status_code=503,
            detail=f"No se pudo comunicar con el servicio Ollama en {OLLAMA_HOST}: {str(e)}"
        )

@route.post("/api/chat")
@route.post("/api/chat/")
@route.post("/chat_ia")
@route.post("/chat_ia/")
async def chat_ia_endpoint(payload: ChatPayload):
    """
    Endpoint que recibe el fetch del chat de IA desde main.jsx.
    Procesa el historial y responde utilizando el modelo maternion/ling-3.0-tiny:8b de Ollama,
    con soporte para tool calling vía SearXNG (buscador_datos.py).
    """
    model_to_use = payload.model or DEFAULT_MODEL

    formatted_messages: List[Dict[str, Any]] = []

    if payload.messages and len(payload.messages) > 0:
        for m in payload.messages:
            formatted_messages.append({"role": m.role, "content": m.content})
    elif payload.prompt:
        formatted_messages.append({"role": "user", "content": payload.prompt})
    elif payload.ususario_respuesta:
        formatted_messages.append({"role": "user", "content": payload.ususario_respuesta})
    else:
        raise HTTPException(
            status_code=400,
            detail="Debe proporcionar 'messages' o un 'prompt'/'ususario_respuesta'."
        )

    # Si se especificó contexto y no hay mensaje system previo, anteponerlo
    if payload.context and not any(m["role"] == "system" for m in formatted_messages):
        formatted_messages.insert(0, {"role": "system", "content": payload.context})

    use_tools = payload.enable_tools if payload.enable_tools is not None else True
    logger.info(f"Consultando Ollama con modelo '{model_to_use}' ({len(formatted_messages)} mensajes, tools={use_tools})...")

    try:
        content = await query_ollama(formatted_messages, model=model_to_use, enable_tools=use_tools)
        content = filtrar_fugas_sistema(content)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error inesperado procesando consulta: {e}")
        content = "Disculpa, ocurrió un inconveniente temporal al consultar el modelo de IA."

    content = filtrar_fugas_sistema(content)

    return {
        "model": model_to_use,
        "message": {
            "role": "assistant",
            "content": content
        },
        "response": content,
        "output": content,
        "done": True
    }

if __name__ == "__main__":
    import uvicorn
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware

    standalone_app = FastAPI(title="Servicio Ollama Chat - Portal Empleos IA")
    standalone_app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    standalone_app.include_router(route)
    print("Iniciando servidor independiente en http://0.0.0.0:8000...")
    uvicorn.run(standalone_app, host="0.0.0.0", port=8000)
