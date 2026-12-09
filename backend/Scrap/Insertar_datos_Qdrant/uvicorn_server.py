from fastapi import FastAPI
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from typing import Any
import asyncio

# --- Parche de resiliencia para Uvicorn (evita cierre prematuro de sockets en consultas de IA) ---
try:
    import uvicorn.protocols.http.h11_impl as h11_mod
    import h11

    orig_init = h11_mod.H11Protocol.__init__
    def patched_init(self, config, *args, **kwargs):
        config.timeout_keep_alive = 600  # 10 minutos
        orig_init(self, config, *args, **kwargs)
        self.timeout_keep_alive = 600

    h11_mod.H11Protocol.__init__ = patched_init

    orig_handler = h11_mod.H11Protocol.timeout_keep_alive_handler
    def safe_timeout_keep_alive_handler(self):
        # Si la conexión está esperando la respuesta generada por Ollama/SearXNG, NO cerrar el socket
        if hasattr(self, 'conn') and self.conn is not None:
            try:
                if self.conn.our_state is not h11.DONE or self.conn.their_state is not h11.DONE:
                    return
            except Exception:
                pass
        orig_handler(self)

    h11_mod.H11Protocol.timeout_keep_alive_handler = safe_timeout_keep_alive_handler
except Exception as e:
    print(f"Aviso: No se pudo aplicar parche a H11Protocol: {e}")
# -------------------------------------------------------------------------------------------------
from Qdrant_search import buscar
import httpx
import json
from IA_Chat import route as IA_Chat, Abrir_session_Chat, prompt as IA_Prompt
from chat_ollama import route as chat_ollama_route
from cv_parser import router as cv_parser_route
from curriculums_db import router as curriculums_route, init_curriculums_db
from aplicacion_api import router as aplicacion_route, pav
from correo_verificacion_api import router as correo_verificacion_route
from usuarios_db import router as usuarios_route, init_usuarios_db
from postulaciones_db import router as postulaciones_route, init_postulaciones_db

def resolver_coordenadas(payload: dict) -> tuple:
    """
    Retorna (latitud, longitud) solo si existen coordenadas numéricas exactas
    en el payload de la vacante. Si no se encontraron coordenadas exactas,
    retorna (None, None) sin utilizar coordenadas por defecto.
    """
    lat = payload.get('latitud')
    lng = payload.get('longitud')
    if lat is not None and lng is not None:
        try:
            n_lat = float(lat)
            n_lng = float(lng)
            if n_lat != 0 and n_lng != 0:
                return n_lat, n_lng
        except (ValueError, TypeError):
            pass
    # Si no se encontraron coordenadas exactas, dejar el campo vacío
    return None, None

import time

app = FastAPI()

@app.middleware("http")
async def log_requests(request, call_next):
    t0 = time.time()
    origin = request.headers.get("origin", "no-origin")
    path = request.url.path
    method = request.method
    client = request.client.host if request.client else "unknown"
    log_line = f"[{time.strftime('%X')}] INCOMING: {method} {path} from {client} (origin={origin})\n"
    with open("/tmp/uvicorn_requests.log", "a") as f:
        f.write(log_line)
    try:
        response = await call_next(request)
        elapsed = time.time() - t0
        log_line2 = f"[{time.strftime('%X')}] FINISHED: {method} {path} -> {response.status_code} in {elapsed:.2f}s\n"
        with open("/tmp/uvicorn_requests.log", "a") as f:
            f.write(log_line2)
        response.headers["Keep-Alive"] = "timeout=600, max=1000"
        response.headers["Connection"] = "keep-alive"
        return response
    except Exception as e:
        elapsed = time.time() - t0
        log_line3 = f"[{time.strftime('%X')}] ERROR: {method} {path} -> {e} in {elapsed:.2f}s\n"
        with open("/tmp/uvicorn_requests.log", "a") as f:
            f.write(log_line3)
        raise

app.include_router(IA_Chat)
app.include_router(chat_ollama_route)
app.include_router(cv_parser_route)
app.include_router(curriculums_route)
app.include_router(aplicacion_route)
app.include_router(correo_verificacion_route)
app.include_router(usuarios_route)
app.include_router(postulaciones_route)

# Inicializar colecciones en MongoDB
try:
    init_curriculums_db()
    init_usuarios_db()
    init_postulaciones_db()
except Exception as e:
    print(f"Aviso al conectar con MongoDB: {e}")

@app.get('/test_delay/{delay_seconds}')
@app.post('/test_delay/{delay_seconds}')
@app.get('/users/test_delay/{delay_seconds}')
@app.post('/users/test_delay/{delay_seconds}')
async def test_delay_endpoint(delay_seconds: int):
    await asyncio.sleep(delay_seconds)
    return {"status": "ok", "delayed": delay_seconds}

@app.post('/api/Chat_llm')
@app.post('/api/Chat_llm/')
@app.post('/Chat_llm')
@app.post('/Chat_llm/')
async def forward_chat_llm(datos_prompt: IA_Prompt):
    return await Abrir_session_Chat(datos_prompt)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_origin_regex=r".*",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class datos(BaseModel):
    payloads: Any
    texto: str

class user_prompt(BaseModel):
    prompt: str

@app.post('/prueba/')
def obtener_datos(datos: datos):
    datos = buscar(datos)
    return datos

@app.post('/pruebas_frontend/')
async def obtener_prompt_usuario(prompt: user_prompt):
    print(f'buscando vacante para prompt: "{prompt.prompt}"')
    # Búsqueda directa en Qdrant (evitando n8n por el momento)
    try:
        qdrant_res = buscar(datos(payloads={}, texto=prompt.prompt))
        puntos = getattr(qdrant_res, 'points', [])
        if not puntos:
            print("No se encontraron puntos en Qdrant")
            return {'datos': 'Vacio'}

        vacantes_list = []
        for p in puntos:
            payload = getattr(p, 'payload', {}) or {}
            c_lat, c_lng = resolver_coordenadas(payload)
            payload['latitud'] = c_lat
            payload['longitud'] = c_lng
            payload['ubicacion_exacta'] = bool(c_lat is not None and c_lng is not None)
            if c_lat is None or c_lng is None:
                payload['info_ubicacion'] = "No se encontraron coordenadas del sitio"

            match_json = pav.resolver_vacante_desde_json(
                id_oferta=payload.get("id_oferta") or getattr(p, 'id', None),
                url_vacante=payload.get("URL") or payload.get("url_oferta"),
                puesto=payload.get("Puesto"),
                empresa=payload.get("Nombre_Empresa"),
            )
            payload['disponible_automatizacion'] = bool(match_json)
            if match_json:
                if not payload.get("id_oferta") and match_json.get("id_oferta"):
                    payload["id_oferta"] = str(match_json["id_oferta"])
                if not payload.get("URL"):
                    payload["URL"] = match_json.get("url_oferta") or ""
                if not payload.get("url_oferta"):
                    payload["url_oferta"] = match_json.get("url_oferta") or ""
                if not payload.get("url_postular"):
                    payload["url_postular"] = match_json.get("url_postular") or ""
            plat_payload = pav.detectar_plataforma_vacante(
                url_vacante=payload.get("url_oferta") or payload.get("URL") or payload.get("url_postular"),
                plataforma=payload.get("portal") or (match_json or {}).get("portal"),
            )
            payload['requiere_cedula'] = bool(plat_payload == "empleateya")

            vacantes_list.append({
                "id": getattr(p, 'id', None),
                "payload": payload
            })

        top_puestos = [v['payload'].get('Puesto', '') for v in vacantes_list[:5] if v['payload'].get('Puesto')]
        resumen_bullets = "\n".join([f"- **{p}**" for p in top_puestos])

        ia_text = (
            f"### Resultados de la Búsqueda 🎯\n\n"
            f"Hemos identificado **{len(vacantes_list)} vacantes** que coinciden con tu búsqueda de **'{prompt.prompt}'**:\n\n"
            f"{resumen_bullets}\n\n"
            f"💡 *Selecciona cualquier vacante en la lista para ver la ubicación en el mapa, cálculo de distancia, sueldo y aplicar.*"
        )

        return {
            'datos': {
                'IA_text': ia_text,
                'Vacantes': vacantes_list
            }
        }
    except Exception as e:
        print(f"Error en búsqueda directa de Qdrant: {e}")
        return {'datos': 'Vacio'}