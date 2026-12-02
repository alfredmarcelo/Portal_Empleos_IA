import os
import sys

# Agregar la ruta interna para importar y reutilizar la implementación
current_dir = os.path.dirname(os.path.abspath(__file__))
sub_path = os.path.join(current_dir, "Scrap", "Insertar_datos_Qdrant")
if sub_path not in sys.path:
    sys.path.insert(0, sub_path)

from chat_ollama import (
    route,
    router,
    query_ollama,
    clean_think_tags,
    chat_ia_endpoint,
    ChatPayload,
    MessageItem,
    DEFAULT_MODEL,
    OLLAMA_HOST
)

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
    print(f"Iniciando chat_ollama en http://0.0.0.0:8000 con modelo {DEFAULT_MODEL}...")
    uvicorn.run(standalone_app, host="0.0.0.0", port=8000)

