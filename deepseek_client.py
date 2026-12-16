"""
Cliente compartido de DeepSeek API (OpenAI-compatible) para AutoEmpleo.

Se utiliza exclusivamente en:
- Automatización de postulación a empleos (`Pruebas_aplicar_vacantes.py`, `Prueba_registrar_usuario.py`,
  `empleateya_automation.py`, `chiripas_automation.py`, `aldaba_automation.py`,
  `computrabajo_automation.py`, `tuempleord_automation.py`, `pruebas_ia_sandbox.py`).

El resto de servicios (Chat de IA en `chat_ollama.py`/`IA_Chat.py`/`chat_automatizacion.py`, scraping,
normalizador_ia, embeddings Qdrant, búsqueda semántica y cv_parser) mantienen la IA local con Ollama.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional

import httpx

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ENV_PATH = os.path.join(BASE_DIR, ".env")
DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_DEEPSEEK_MODEL = "deepseek-flash"
MODELOS_DEEPSEEK_DISPONIBLES = ("deepseek-flash", "deepseek-v4-pro")


class DeepSeekAPIError(RuntimeError):
    """Error estructurado al invocar la API de DeepSeek."""

    def __init__(self, status_code: int, message: str, code: str = ""):
        self.status_code = int(status_code or 0)
        self.api_message = str(message or "").strip()
        self.code = str(code or "").strip()
        super().__init__(self.formato_legible())

    def formato_legible(self) -> str:
        if self.status_code == 402 or "insufficient_balance" in self.code.lower() or "insufficient balance" in self.api_message.lower():
            return "DeepSeek API devolvió HTTP 402 (saldo insuficiente en la cuenta). Recarga crédito en platform.deepseek.com."
        if self.status_code == 401:
            return "DeepSeek API devolvió HTTP 401 (API key inválida o revocada en .env)."
        if self.status_code == 429:
            return "DeepSeek API devolvió HTTP 429 (límite de tasa alcanzado temporalmente)."
        if self.status_code:
            return f"DeepSeek API HTTP {self.status_code}: {self.api_message or self.code or 'Error de solicitud'}"
        return self.api_message or "Error de conexión con DeepSeek API."


def cargar_env_raiz(env_path: str = DEFAULT_ENV_PATH) -> None:
    """Carga variables clave=valor desde `.env` en la raíz del proyecto sin sobrescribir entorno existente."""
    ruta = env_path
    if not os.path.isfile(ruta):
        return
    try:
        with open(ruta, "r", encoding="utf-8") as f:
            for linea in f:
                s = linea.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                clave, val = s.split("=", 1)
                clave = clave.strip()
                if clave.startswith("export "):
                    clave = clave[7:].strip()
                val = val.strip()
                if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
                    val = val[1:-1]
                if clave and clave not in os.environ:
                    os.environ[clave] = val
    except OSError:
        pass


cargar_env_raiz()


def obtener_config_deepseek(modelo_preferido: Optional[str] = None) -> Dict[str, str]:
    """Devuelve api_key, base_url y model vigentes desde `.env`/entorno."""
    cargar_env_raiz()
    api_key = (os.getenv("DEEPSEEK_API_KEY") or "").strip()
    base_url = (os.getenv("DEEPSEEK_BASE_URL") or DEFAULT_DEEPSEEK_BASE_URL).strip().rstrip("/")
    model = resolver_modelo_deepseek(modelo_preferido)
    return {"api_key": api_key, "base_url": base_url, "model": model}


def resolver_modelo_deepseek(preferido: Optional[str] = None) -> str:
    """Normaliza el nombre de modelo hacia DeepSeek Flash por defecto (mapea modelos locales heredados)."""
    cargar_env_raiz()
    env_def = (os.getenv("DEEPSEEK_MODEL") or DEFAULT_DEEPSEEK_MODEL).strip() or DEFAULT_DEEPSEEK_MODEL
    cand = (preferido or "").strip()
    if not cand:
        return env_def
    low = cand.lower()
    if low in ("flash", "deepseek_flash"):
        return "deepseek-flash"
    if low in ("pro", "deepseek_pro"):
        return "deepseek-v4-pro"
    if any(tok in low for tok in ("maternion", "ling-", "lfm", "llama", "qwen", "ollama", ":")) or "/" in cand:
        return env_def
    return cand


def limpiar_texto_deepseek(raw_text: Any) -> str:
    """Limpia etiquetas `<think>...</think>` y espacios extremos en respuestas del modelo."""
    texto = str(raw_text or "").strip()
    if not texto:
        return ""
    if "</think>" in texto:
        texto = texto.split("</think>")[-1].strip()
    else:
        texto = re.sub(r"<think>.*?</think>", "", texto, flags=re.DOTALL).strip()
    return texto.strip()


def extraer_json_dict(raw_text: Any) -> Dict[str, Any]:
    """Extrae un diccionario JSON válido desde texto crudo o bloque Markdown ```json."""
    limpio = limpiar_texto_deepseek(raw_text)
    if not limpio:
        return {}
    limpio = re.sub(r"^```(?:json)?\s*|\s*```$", "", limpio, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        obj = json.loads(limpio)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", limpio)
    if m:
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}
    return {}


def extraer_json_list(raw_text: Any) -> List[Any]:
    """Extrae un arreglo JSON válido desde texto crudo o bloque Markdown ```json."""
    limpio = limpiar_texto_deepseek(raw_text)
    if not limpio:
        return []
    limpio = re.sub(r"^```(?:json)?\s*|\s*```$", "", limpio, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        arr = json.loads(limpio)
        return arr if isinstance(arr, list) else []
    except Exception:
        pass
    m = re.search(r"\[[\s\S]*\]", limpio)
    if m:
        try:
            arr = json.loads(m.group(0))
            return arr if isinstance(arr, list) else []
        except Exception:
            return []
    return []


def _parsear_error_httpx(resp: httpx.Response) -> DeepSeekAPIError:
    msg = ""
    code = ""
    try:
        data = resp.json()
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            msg = str(err.get("message") or "")
            code = str(err.get("code") or err.get("type") or "")
    except Exception:
        msg = (resp.text or "")[:300]
    return DeepSeekAPIError(resp.status_code, msg or (resp.text or "")[:200], code)


def _construir_payload_chat(
    messages: List[Dict[str, Any]],
    *,
    model: str,
    tools: Optional[List[Dict[str, Any]]] = None,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    response_format: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "model": model,
        "messages": [dict(m) for m in messages],
        "stream": False,
    }
    if tools:
        payload["tools"] = tools
    if temperature is not None:
        payload["temperature"] = float(temperature)
    if max_tokens is not None:
        payload["max_tokens"] = int(max_tokens)
    if response_format is not None:
        payload["response_format"] = response_format
    return payload


def _extraer_mensaje_respuesta(data: Dict[str, Any]) -> Dict[str, Any]:
    choices = data.get("choices") or []
    first = choices[0] if choices and isinstance(choices[0], dict) else {}
    msg = first.get("message") if isinstance(first.get("message"), dict) else {}
    return {
        "content": limpiar_texto_deepseek(msg.get("content") or ""),
        "tool_calls": msg.get("tool_calls") or [],
        "raw_message": msg,
        "model": str(data.get("model") or ""),
        "usage": data.get("usage") or {},
    }


def deepseek_chat_sync(
    messages: List[Dict[str, Any]],
    *,
    model: Optional[str] = None,
    tools: Optional[List[Dict[str, Any]]] = None,
    temperature: float = 0.2,
    max_tokens: Optional[int] = None,
    response_format: Optional[Dict[str, Any]] = None,
    timeout: float = 45.0,
) -> Dict[str, Any]:
    """Ejecuta una llamada sincrónica `/chat/completions` contra DeepSeek API."""
    cfg = obtener_config_deepseek(model)
    if not cfg["api_key"]:
        raise DeepSeekAPIError(401, "Falta DEEPSEEK_API_KEY en el archivo .env.", "missing_api_key")
    payload = _construir_payload_chat(
        messages,
        model=cfg["model"],
        tools=tools,
        temperature=temperature,
        max_tokens=max_tokens,
        response_format=response_format,
    )
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(f"{cfg['base_url']}/chat/completions", headers=headers, json=payload)
        if resp.status_code >= 400 and response_format is not None and resp.status_code == 400:
            payload_sin_fmt = {k: v for k, v in payload.items() if k != "response_format"}
            resp = client.post(f"{cfg['base_url']}/chat/completions", headers=headers, json=payload_sin_fmt)
        if resp.status_code >= 400:
            raise _parsear_error_httpx(resp)
        return _extraer_mensaje_respuesta(resp.json())


async def deepseek_chat_async(
    messages: List[Dict[str, Any]],
    *,
    model: Optional[str] = None,
    tools: Optional[List[Dict[str, Any]]] = None,
    temperature: float = 0.2,
    max_tokens: Optional[int] = None,
    response_format: Optional[Dict[str, Any]] = None,
    timeout: float = 60.0,
) -> Dict[str, Any]:
    """Ejecuta una llamada asíncrona `/chat/completions` contra DeepSeek API."""
    cfg = obtener_config_deepseek(model)
    if not cfg["api_key"]:
        raise DeepSeekAPIError(401, "Falta DEEPSEEK_API_KEY en el archivo .env.", "missing_api_key")
    payload = _construir_payload_chat(
        messages,
        model=cfg["model"],
        tools=tools,
        temperature=temperature,
        max_tokens=max_tokens,
        response_format=response_format,
    )
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(f"{cfg['base_url']}/chat/completions", headers=headers, json=payload)
        if resp.status_code >= 400 and response_format is not None and resp.status_code == 400:
            payload_sin_fmt = {k: v for k, v in payload.items() if k != "response_format"}
            resp = await client.post(f"{cfg['base_url']}/chat/completions", headers=headers, json=payload_sin_fmt)
        if resp.status_code >= 400:
            raise _parsear_error_httpx(resp)
        return _extraer_mensaje_respuesta(resp.json())


def deepseek_json_sync(
    prompt_sistema: str,
    prompt_usuario: str,
    *,
    model: Optional[str] = None,
    timeout: float = 45.0,
    temperature: float = 0.1,
    max_tokens: int = 1600,
) -> Dict[str, Any]:
    """Consulta sincrónica a DeepSeek solicitando JSON estructurado con trazabilidad de modelo."""
    mensajes = []
    if prompt_sistema:
        mensajes.append({"role": "system", "content": prompt_sistema})
    mensajes.append({"role": "user", "content": prompt_usuario})
    usa_json = "json" in f"{prompt_sistema} {prompt_usuario}".lower()
    res = deepseek_chat_sync(
        mensajes,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        response_format={"type": "json_object"} if usa_json else None,
        timeout=timeout,
    )
    parsed = extraer_json_dict(res.get("content") or "")
    if isinstance(parsed, dict) and parsed:
        parsed["_modelo_usado"] = res.get("model") or resolver_modelo_deepseek(model)
        parsed["_proveedor"] = "deepseek"
        return parsed
    return {}
