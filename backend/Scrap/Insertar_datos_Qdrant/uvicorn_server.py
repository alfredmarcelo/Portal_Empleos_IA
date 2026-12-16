from datetime import datetime
from fastapi import FastAPI
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from typing import Any, Optional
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
from busqueda_semantica_ia import construir_resumen_markdown_ampliado
from chat_busqueda import (
    buscar_catalogo_paginado,
    buscar_vacantes_catalogo,
    detectar_modo_busqueda_rapida,
    resolver_coordenadas,
)
from chat_ollama import route as chat_ollama_route
from cv_parser import router as cv_parser_route
from curriculums_db import router as curriculums_route, init_curriculums_db
from aplicacion_api import router as aplicacion_route
from correo_verificacion_api import router as correo_verificacion_route
from usuarios_db import router as usuarios_route, init_usuarios_db
from postulaciones_db import (
    init_postulaciones_db,
    router as postulaciones_route,
)
from pruebas_ia_sandbox import router as pruebas_ia_sandbox_route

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
app.include_router(pruebas_ia_sandbox_route)

# Inicializar colecciones en MongoDB
try:
    init_curriculums_db()
    init_usuarios_db()
    init_postulaciones_db()
except Exception as e:
    print(f"Aviso al conectar con MongoDB: {e}")

_SCHEDULER_LIMPIEZA_TASK = None


async def _bucle_limpieza_diaria_0600():
    """Ejecuta verificación y eliminación diaria de vacantes cerradas a primera hora (06:00 AM)."""
    from limpiar_vacantes_cerradas import (
        calcular_proxima_ejecucion_0600,
        ejecutar_limpieza_diaria,
        limpieza_ejecutada_hoy,
    )

    await asyncio.sleep(12)
    try:
        ahora_ini = datetime.now()
        if ahora_ini.hour >= 6 and not limpieza_ejecutada_hoy(ahora_ini):
            print("🌅 Ejecutando verificación diaria pendiente de primera hora (catch-up)...")
            await ejecutar_limpieza_diaria(modo="startup_catchup_0600", incluir_chiripas=True)
    except Exception as exc:
        print(f"Aviso en verificación inicial diaria: {exc}")

    while True:
        try:
            ahora = datetime.now()
            proxima = calcular_proxima_ejecucion_0600(ahora)
            espera_seg = max(30.0, (proxima - ahora).total_seconds())
            print(f"🕕 Próxima verificación y limpieza diaria programada: {proxima.strftime('%Y-%m-%d %H:%M:%S')}")
            await asyncio.sleep(espera_seg)
            if not limpieza_ejecutada_hoy(datetime.now()):
                await ejecutar_limpieza_diaria(modo="scheduler_diario_0600", incluir_chiripas=True)
            await asyncio.sleep(65)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            print(f"⚠ Error en scheduler diario 06:00: {exc}")
            await asyncio.sleep(300)


@app.on_event("startup")
async def _arrancar_scheduler_limpieza():
    global _SCHEDULER_LIMPIEZA_TASK
    if _SCHEDULER_LIMPIEZA_TASK is None or _SCHEDULER_LIMPIEZA_TASK.done():
        _SCHEDULER_LIMPIEZA_TASK = asyncio.create_task(_bucle_limpieza_diaria_0600())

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
    usuario_id: Optional[str] = ""
    cv_id: Optional[str] = "automatico"
    offset: Optional[int] = 0
    limit: Optional[int] = 30
    modo_rapido: Optional[str] = None

@app.post('/prueba/')
def obtener_datos(datos: datos):
    datos = buscar(datos)
    return datos

@app.post('/pruebas_frontend/')
async def obtener_prompt_usuario(prompt: user_prompt):
    print(f'buscando vacante para prompt: "{prompt.prompt}" (usuario={prompt.usuario_id or "anon"}, cv={prompt.cv_id or "automatico"})')
    # Búsqueda directa en Qdrant con soporte paginado (Todas las vacantes / Mejores pagadas) y árbol semántico IA
    try:
        modo_rapido = (prompt.modo_rapido or "").strip().lower() or detectar_modo_busqueda_rapida(prompt.prompt)
        if modo_rapido in ("todas", "mejores_pagadas"):
            off = max(0, int(prompt.offset or 0))
            lim = max(1, min(60, int(prompt.limit or 30)))
            cat = buscar_catalogo_paginado(modo_rapido, offset=off, limit=lim)
            vacantes_list = cat["vacantes"]
            total_cat = cat["total"]
            if not vacantes_list and off == 0:
                print(f"No se encontraron puntos activos en Qdrant para modo '{modo_rapido}'")
                return {'datos': 'Vacio'}

            if modo_rapido == "mejores_pagadas":
                ia_text = (
                    f"### Vacantes Mejores Pagadas 💰\n\n"
                    f"Encontramos **{total_cat} vacantes con compensación publicada**, ordenadas de mayor a menor sueldo equivalente mensual (cargando en bloques de {lim} al desplazarte por la lista).\n\n"
                    f"💡 *Selecciona cualquier vacante para ver su salario, ubicación en el mapa y postular.*"
                )
            else:
                ia_text = (
                    f"### Todas las Vacantes Disponibles 📋\n\n"
                    f"Explorando el catálogo completo con **{total_cat} vacantes activas** (se cargan {lim} por bloque automáticamente al bajar por la lista).\n\n"
                    f"💡 *Selecciona cualquier vacante para consultar requisitos, mapa y aplicar.*"
                )

            return {
                'datos': {
                    'IA_text': ia_text if off == 0 else "",
                    'Vacantes': vacantes_list,
                    'total_vacantes': total_cat,
                    'has_more': cat["has_more"],
                    'next_offset': cat["next_offset"],
                    'modo_rapido': modo_rapido,
                    'modo_ia': "catalogo_paginado",
                    'rama_ia': modo_rapido,
                    'cvs_usados': [],
                    'atributos_ia': {},
                }
            }

        vacantes_list, meta_ia = buscar_vacantes_catalogo(
            prompt.prompt,
            incluir_meta=False,
            usuario_id=prompt.usuario_id or "",
            cv_id=prompt.cv_id or "automatico",
            retornar_detalle_ia=True,
        )
        if not vacantes_list:
            print("No se encontraron puntos activos en Qdrant")
            return {'datos': 'Vacio'}

        decision = meta_ia.get("decision") or {}
        if meta_ia.get("uso_expansion_ia"):
            ia_text = construir_resumen_markdown_ampliado(
                decision,
                vacantes_list,
                meta_ia.get("cvs_usados") or [],
                sin_cv=bool(meta_ia.get("sin_cv")),
            )
        else:
            from arbol_atributos_busqueda import resumir_etiqueta_atributos
            top_puestos = [v['payload'].get('Puesto', '') for v in vacantes_list[:5] if v['payload'].get('Puesto')]
            resumen_bullets = "\n".join([f"- **{p}**" for p in top_puestos])
            et_atr = resumir_etiqueta_atributos(decision.get("atributos"))
            nota_atr = f"\n\n🌳 **Filtros de árbol activos:** {et_atr}" if et_atr else ""
            ia_text = (
                f"### Resultados de la Búsqueda 🎯\n\n"
                f"Hemos identificado **{len(vacantes_list)} vacantes** que coinciden con tu búsqueda de **'{prompt.prompt}'**:{nota_atr}\n\n"
                f"{resumen_bullets}\n\n"
                f"💡 *Selecciona cualquier vacante en la lista para ver la ubicación en el mapa, cálculo de distancia, sueldo y aplicar.*"
            )

        return {
            'datos': {
                'IA_text': ia_text,
                'Vacantes': vacantes_list,
                'modo_ia': decision.get("modo") or "especifica",
                'rama_ia': decision.get("rama") or "especifica_directa",
                'cvs_usados': meta_ia.get("cvs_usados") or [],
                'atributos_ia': decision.get("atributos") or {},
            }
        }
    except Exception as e:
        print(f"Error en búsqueda directa de Qdrant: {e}")
        return {'datos': 'Vacio'}