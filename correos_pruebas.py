#!/usr/bin/env python3
"""
Servidor MCP (Model Context Protocol) + Cliente Puente para Ollama Local
con acceso OAuth 2.0 a Gmail para ver, leer y enviar determinados correos.

Modos principales:
- `--accion configurar` / `agregar-tokens`: Guarda `credentials.json`, `Client ID/Secret`
  o tokens OAuth (`access_token` / `refresh_token`) de forma segura (~/.config/autoempleo_gmail_oauth/).
- `--accion auth`: Inicia el flujo OAuth 2.0 (PKCE) en el navegador y guarda `token.json`.
- `--accion mcp`: Inicia el servidor MCP oficial (`stdio` o `streamable-http`) con las herramientas
  `ver_correos`, `leer_correo`, `enviar_correo` y `estado_gmail_oauth`.
- `--accion config-mcp`: Imprime el bloque JSON listo para registrar este servidor en Antigravity / IDEs MCP.
- `--accion chat` / `prompt`: Conecta Ollama local a este servidor MCP vía protocolo MCP (`stdio_client`).
"""

import os
import re
import sys
import json
import time
import shutil
import base64
import asyncio
import hashlib
import secrets
import argparse
import threading
import mimetypes
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlencode, urlparse, parse_qs
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Annotated, Any, Dict, List, Optional, Tuple

import httpx
from pydantic import Field
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.server.mcpserver import MCPServer


# ==============================================================================
# Configuración general y rutas seguras (fuera del repositorio git)
# ==============================================================================

DEFAULT_CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".config", "autoempleo_gmail_oauth")
DEFAULT_CREDENTIALS_FILE = os.getenv(
    "GMAIL_OAUTH_CREDENTIALS",
    os.path.join(DEFAULT_CONFIG_DIR, "credentials.json"),
)
DEFAULT_TOKEN_FILE = os.getenv(
    "GMAIL_OAUTH_TOKEN",
    os.path.join(DEFAULT_CONFIG_DIR, "token.json"),
)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"

# Scopes mínimos recomendados: listar/leer + enviar + saber el email conectado
DEFAULT_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/userinfo.email",
]

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
PREFERRED_OLLAMA_MODELS = [
    "maternion/ling-3.0-tiny:8b"
]


# ==============================================================================
# 1. Utilidades PKCE, limpieza HTML y decodificación MIME
# ==============================================================================

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(texto: str) -> bytes:
    limpio = (texto or "").strip()
    padding = (-len(limpio)) % 4
    return base64.urlsafe_b64decode(limpio + ("=" * padding))


def generar_par_pkce() -> Tuple[str, str]:
    """Genera (code_verifier, code_challenge S256) según RFC 7636."""
    verifier = _b64url_encode(secrets.token_bytes(48))
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = _b64url_encode(digest)
    return verifier, challenge


def _limpiar_html_basico(html: str) -> str:
    texto = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html or "", flags=re.DOTALL | re.IGNORECASE)
    texto = re.sub(r"<br\s*/?>", "\n", texto, flags=re.IGNORECASE)
    texto = re.sub(r"</(?:p|div|li|tr|h[1-6])\s*>", "\n", texto, flags=re.IGNORECASE)
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = re.sub(r"[ \t]+", " ", texto)
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    return texto.strip()


def _clean_think_tags(text: str) -> str:
    if not text:
        return ""
    if "</think>" in text:
        text = text.split("</think>")[-1].strip()
    else:
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    return text.strip()


def extraer_cuerpo_payload_gmail(payload: Dict[str, Any]) -> Tuple[str, List[str]]:
    """Extrae texto legible y nombres de adjuntos desde un payload de Gmail API (format=full)."""
    planos: List[str] = []
    htmls: List[str] = []
    adjuntos: List[str] = []

    def _walk(part: Dict[str, Any]):
        if not isinstance(part, dict):
            return
        filename = (part.get("filename") or "").strip()
        mime_type = (part.get("mimeType") or "").lower()
        body = part.get("body") or {}
        data_b64 = body.get("data")

        if filename:
            adjuntos.append(filename)

        if data_b64 and not filename:
            try:
                raw = _b64url_decode(data_b64).decode("utf-8", errors="replace")
            except Exception:
                raw = ""
            if mime_type == "text/plain":
                planos.append(raw.strip())
            elif mime_type == "text/html":
                htmls.append(raw.strip())

        for sub in part.get("parts") or []:
            _walk(sub)

    _walk(payload or {})
    cuerpo = "\n\n".join(p for p in planos if p).strip()
    if not cuerpo and htmls:
        cuerpo = _limpiar_html_basico("\n\n".join(h for h in htmls if h))
    return cuerpo, adjuntos


def extraer_headers_gmail(payload: Dict[str, Any]) -> Dict[str, str]:
    salida: Dict[str, str] = {}
    for h in (payload or {}).get("headers") or []:
        nombre = (h.get("name") or "").lower()
        if nombre in ("from", "to", "subject", "date", "message-id", "reply-to"):
            salida[nombre] = (h.get("value") or "").strip()
    return salida


# ==============================================================================
# 2. Gestión de credenciales OAuth 2.0 y tokens
# ==============================================================================

def cargar_credenciales_oauth(
    credentials_path: Optional[str] = None,
    client_id: Optional[str] = None,
    client_secret: Optional[str] = None,
    redirect_uri: Optional[str] = None,
    obligatorio: bool = True,
) -> Dict[str, Any]:
    """
    Carga client_id, client_secret y redirect_uri desde archivo JSON de Google Cloud
    (sección 'installed' o 'web') o desde argumentos / variables de entorno.
    """
    cid = (client_id or os.getenv("GOOGLE_CLIENT_ID") or "").strip()
    csec = (client_secret or os.getenv("GOOGLE_CLIENT_SECRET") or "").strip()
    ruri = (redirect_uri or os.getenv("GOOGLE_REDIRECT_URI") or "").strip()
    tipo = "installed"

    ruta = os.path.expanduser(credentials_path or DEFAULT_CREDENTIALS_FILE)
    if not cid and ruta and os.path.isfile(ruta):
        with open(ruta, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if "installed" in raw:
            cfg = raw["installed"]
            tipo = "installed"
        elif "web" in raw:
            cfg = raw["web"]
            tipo = "web"
        else:
            cfg = raw
        cid = (cfg.get("client_id") or "").strip()
        csec = (cfg.get("client_secret") or "").strip()
        uris = cfg.get("redirect_uris") or []
        if not ruri and uris:
            # Elegir redirect localhost/127.0.0.1 si existe en el JSON
            local_uris = [u for u in uris if "127.0.0.1" in u or "localhost" in u]
            ruri = local_uris[0] if local_uris else uris[0]

    if obligatorio and not cid:
        raise RuntimeError(
            "No se encontraron credenciales OAuth de Google.\n"
            f"Ejecuta `--accion configurar` o coloca tu JSON en: {ruta}\n"
            "También puedes usar `--credentials RUTA` o `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`."
        )

    return {
        "client_id": cid,
        "client_secret": csec,
        "redirect_uri": ruri,
        "tipo": tipo,
        "credentials_path": ruta if os.path.isfile(ruta) else None,
    }


def _guardar_json_seguro(ruta: str, data: Dict[str, Any]):
    ruta_abs = os.path.abspath(os.path.expanduser(ruta))
    carpeta = os.path.dirname(ruta_abs)
    os.makedirs(carpeta, exist_ok=True)
    with open(ruta_abs, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(ruta_abs, 0o600)
    except Exception:
        pass


def guardar_credenciales_y_tokens(
    credentials_dest: str = DEFAULT_CREDENTIALS_FILE,
    token_dest: str = DEFAULT_TOKEN_FILE,
    ruta_json_origen: Optional[str] = None,
    client_id: Optional[str] = None,
    client_secret: Optional[str] = None,
    redirect_uri: Optional[str] = None,
    access_token: Optional[str] = None,
    refresh_token: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Permite activar el MCP guardando `credentials.json` (o Client ID/Secret)
    y/o tokens OAuth (`access_token`, `refresh_token`) directamente con permisos 0600.
    """
    resultado: Dict[str, Any] = {"credentials_guardado": False, "token_guardado": False}

    if ruta_json_origen:
        origen = os.path.abspath(os.path.expanduser(ruta_json_origen.strip()))
        if not os.path.isfile(origen):
            raise FileNotFoundError(f"No existe el archivo JSON indicado: {origen}")
        with open(origen, "r", encoding="utf-8") as f:
            parsed = json.load(f)
        if not ("installed" in parsed or "web" in parsed or "client_id" in parsed):
            raise ValueError("El JSON no parece un archivo válido de credenciales OAuth de Google Cloud.")
        dest_abs = os.path.abspath(os.path.expanduser(credentials_dest))
        os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
        shutil.copyfile(origen, dest_abs)
        try:
            os.chmod(dest_abs, 0o600)
        except Exception:
            pass
        resultado["credentials_guardado"] = dest_abs
    elif client_id:
        creds_obj = {
            "installed": {
                "client_id": client_id.strip(),
                "client_secret": (client_secret or "").strip(),
                "auth_uri": GOOGLE_AUTH_URL,
                "token_uri": GOOGLE_TOKEN_URL,
                "redirect_uris": [redirect_uri or "http://127.0.0.1:8765/callback"],
            }
        }
        _guardar_json_seguro(credentials_dest, creds_obj)
        resultado["credentials_guardado"] = os.path.expanduser(credentials_dest)

    if access_token or refresh_token:
        tok_actual: Dict[str, Any] = {}
        tok_path_exp = os.path.expanduser(token_dest)
        if os.path.isfile(tok_path_exp):
            try:
                with open(tok_path_exp, "r", encoding="utf-8") as f:
                    tok_actual = json.load(f)
            except Exception:
                tok_actual = {}

        if access_token:
            tok_actual["access_token"] = access_token.strip()
            tok_actual["token_type"] = tok_actual.get("token_type") or "Bearer"
            # Si nos dan access_token sin expires_in, asumimos vigencia temporal inicial
            tok_actual["expires_at"] = int(time.time()) + 3300
        if refresh_token:
            tok_actual["refresh_token"] = refresh_token.strip()
            if not access_token:
                # Forzar auto-refresco inmediato en la primera llamada API
                tok_actual["expires_at"] = 0

        _guardar_json_seguro(tok_path_exp, tok_actual)
        resultado["token_guardado"] = tok_path_exp

    return resultado


class GmailOAuthClient:
    """Maneja autorización OAuth 2.0 (PKCE), guardado de tokens y refresco automático."""

    def __init__(
        self,
        credentials_path: Optional[str] = None,
        token_path: Optional[str] = None,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        redirect_uri: Optional[str] = None,
        scopes: Optional[List[str]] = None,
        access_token: Optional[str] = None,
        refresh_token: Optional[str] = None,
    ):
        self.token_path = os.path.expanduser(token_path or DEFAULT_TOKEN_FILE)
        self.scopes = scopes or list(DEFAULT_SCOPES)
        self.creds_cfg = cargar_credenciales_oauth(
            credentials_path=credentials_path,
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            obligatorio=False,
        )
        self._token_data: Optional[Dict[str, Any]] = self._cargar_token(
            access_token=access_token,
            refresh_token=refresh_token,
        )

    def _cargar_token(
        self,
        access_token: Optional[str] = None,
        refresh_token: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        tok: Dict[str, Any] = {}
        if self.token_path and os.path.isfile(self.token_path):
            try:
                with open(self.token_path, "r", encoding="utf-8") as f:
                    tok = json.load(f) or {}
            except Exception:
                tok = {}

        env_acc = (access_token or os.getenv("GMAIL_ACCESS_TOKEN") or "").strip()
        env_ref = (refresh_token or os.getenv("GMAIL_REFRESH_TOKEN") or "").strip()
        if env_acc:
            tok["access_token"] = env_acc
            if "expires_at" not in tok:
                tok["expires_at"] = int(time.time()) + 3300
        if env_ref:
            tok["refresh_token"] = env_ref
            if not env_acc and not tok.get("access_token"):
                tok["expires_at"] = 0

        return tok if (tok.get("access_token") or tok.get("refresh_token")) else None

    def tiene_token_guardado(self) -> bool:
        return bool(self._token_data and (self._token_data.get("access_token") or self._token_data.get("refresh_token")))

    def _resolver_callback_local(self, puerto_preferido: int = 8765) -> Tuple[str, str, int, str]:
        """Determina host, puerto, path y redirect_uri final para el servidor callback."""
        ruri_cfg = self.creds_cfg.get("redirect_uri") or ""
        if ruri_cfg.startswith("http"):
            parsed = urlparse(ruri_cfg)
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or puerto_preferido
            path = parsed.path or "/callback"
            uri_final = f"{parsed.scheme}://{host}:{port}{path}"
            return uri_final, host, port, path

        host = "127.0.0.1"
        path = "/callback"
        return f"http://{host}:{puerto_preferido}{path}", host, puerto_preferido, path

    def autenticar_interactivo(
        self,
        puerto: int = 8765,
        abrir_navegador: bool = True,
        timeout_segundos: int = 180,
        manual_code: bool = False,
    ) -> Dict[str, Any]:
        """
        Ejecuta el flujo OAuth 2.0 + PKCE abriendo el navegador del usuario
        y capturando el código de autorización en localhost.
        """
        code_verifier, code_challenge = generar_par_pkce()
        state_esperado = secrets.token_urlsafe(24)

        if not self.creds_cfg.get("client_id"):
            raise RuntimeError(
                "Faltan credenciales OAuth de Google (credentials.json o GOOGLE_CLIENT_ID).\n"
                "Ejecuta primero `--accion configurar` para añadir tu archivo JSON o Client ID/Secret."
            )

        redirect_uri, host, port, expected_path = self._resolver_callback_local(puerto_preferido=puerto)
        if self.creds_cfg.get("tipo") == "web" and not self.creds_cfg.get("redirect_uri"):
            print(
                f"⚠ Tu archivo OAuth es tipo 'web' y no tiene 'redirect_uris' definidos.\n"
                f"  En Google Cloud Console -> Credenciales -> tu OAuth Client ID,\n"
                f"  agrega exactamente este URI autorizado: {redirect_uri}\n"
                f"  (O crea un cliente OAuth tipo 'Aplicación de escritorio' / 'Desktop app').\n"
            )
        resultado_cb: Dict[str, Any] = {"code": None, "error": None, "state": None}
        evento = threading.Event()

        servidor = None
        if not manual_code:
            class _OAuthHandler(BaseHTTPRequestHandler):
                def log_message(self, format, *args):
                    return

                def do_GET(self):
                    parsed = urlparse(self.path)
                    if expected_path and parsed.path != expected_path and parsed.path != "/":
                        self.send_response(404)
                        self.end_headers()
                        return
                    qs = parse_qs(parsed.query)
                    resultado_cb["state"] = (qs.get("state") or [None])[0]
                    resultado_cb["code"] = (qs.get("code") or [None])[0]
                    resultado_cb["error"] = (qs.get("error") or [None])[0]

                    ok = bool(resultado_cb["code"] and not resultado_cb["error"])
                    html_resp = (
                        "<html><body style='font-family:sans-serif;padding:40px;text-align:center;'>"
                        + ("<h2>Autorización completada</h2><p>Ya puedes cerrar esta pestaña y volver a la terminal.</p>"
                           if ok else f"<h2>Error de autorización</h2><p>{resultado_cb['error'] or 'Cancelado'}</p>")
                        + "</body></html>"
                    ).encode("utf-8")
                    self.send_response(200 if ok else 400)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html_resp)))
                    self.end_headers()
                    self.wfile.write(html_resp)
                    evento.set()

            try:
                servidor = HTTPServer((host, port), _OAuthHandler)
            except OSError:
                if self.creds_cfg.get("tipo") == "web":
                    raise RuntimeError(
                        f"El puerto {port} en {host} está ocupado; libera el puerto o usa otro URI autorizado."
                    )
                servidor = HTTPServer((host, 0), _OAuthHandler)
                real_port = servidor.server_address[1]
                redirect_uri = f"http://{host}:{real_port}{expected_path}"

            hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
            hilo.start()

        params = {
            "client_id": self.creds_cfg["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(self.scopes),
            "access_type": "offline",
            "prompt": "consent",
            "state": state_esperado,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        auth_url = f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

        print("\n=== Autorización OAuth 2.0 de Gmail ===")
        print(f"Abre esta URL en tu navegador y autoriza el acceso:\n{auth_url}\n")

        if manual_code:
            url_o_codigo = input("Pega aquí la URL de redirección completa o el parámetro 'code': ").strip()
            if url_o_codigo.startswith("http"):
                qs = parse_qs(urlparse(url_o_codigo).query)
                resultado_cb["code"] = (qs.get("code") or [None])[0]
                resultado_cb["state"] = (qs.get("state") or [state_esperado])[0]
            else:
                resultado_cb["code"] = url_o_codigo
                resultado_cb["state"] = state_esperado
        else:
            if abrir_navegador:
                try:
                    webbrowser.open(auth_url)
                except Exception:
                    pass
            print(f"Esperando respuesta en {redirect_uri} (máx {timeout_segundos}s)...")
            recibido = evento.wait(timeout=timeout_segundos)
            if servidor:
                servidor.shutdown()
                servidor.server_close()
            if not recibido:
                raise TimeoutError("Tiempo de espera agotado esperando la autorización de Google en el navegador.")

        if resultado_cb.get("error"):
            raise RuntimeError(f"Google rechazó la autorización OAuth: {resultado_cb['error']}")
        if resultado_cb.get("state") != state_esperado:
            raise RuntimeError("El parámetro 'state' de OAuth no coincide (posible solicitud inválida).")
        if not resultado_cb.get("code"):
            raise RuntimeError("No se recibió el código de autorización ('code') de Google.")

        return self._intercambiar_codigo_por_token(
            code=resultado_cb["code"],
            redirect_uri=redirect_uri,
            code_verifier=code_verifier,
        )

    def _intercambiar_codigo_por_token(self, code: str, redirect_uri: str, code_verifier: str) -> Dict[str, Any]:
        payload = {
            "client_id": self.creds_cfg["client_id"],
            "code": code,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        if self.creds_cfg.get("client_secret"):
            payload["client_secret"] = self.creds_cfg["client_secret"]

        resp = httpx.post(GOOGLE_TOKEN_URL, data=payload, timeout=20.0)
        if resp.status_code != 200:
            raise RuntimeError(f"Error intercambiando código por token ({resp.status_code}): {resp.text}")

        tok = resp.json()
        tok["expires_at"] = int(time.time()) + int(tok.get("expires_in", 3600))
        self._token_data = tok
        _guardar_json_seguro(self.token_path, tok)
        print(f"✔ Token OAuth guardado de forma segura en: {self.token_path}")
        return tok

    def refrescar_token(self) -> Dict[str, Any]:
        if not self._token_data or not self._token_data.get("refresh_token"):
            raise RuntimeError("No hay refresh_token disponible. Ejecuta `--accion auth` o `--accion configurar`.")
        if not self.creds_cfg.get("client_id"):
            raise RuntimeError(
                "Para usar/refrescar `refresh_token` necesitas configurar también `client_id` (y `client_secret`) "
                "mediante `--accion configurar` o `--credentials`."
            )

        payload = {
            "client_id": self.creds_cfg["client_id"],
            "grant_type": "refresh_token",
            "refresh_token": self._token_data["refresh_token"],
        }
        if self.creds_cfg.get("client_secret"):
            payload["client_secret"] = self.creds_cfg["client_secret"]

        resp = httpx.post(GOOGLE_TOKEN_URL, data=payload, timeout=20.0)
        if resp.status_code != 200:
            raise RuntimeError(f"Error refrescando token OAuth ({resp.status_code}): {resp.text}")

        nuevo = resp.json()
        merged = dict(self._token_data)
        merged.update(nuevo)
        merged["expires_at"] = int(time.time()) + int(nuevo.get("expires_in", 3600))
        self._token_data = merged
        _guardar_json_seguro(self.token_path, merged)
        return merged

    def obtener_access_token(self) -> str:
        if not self._token_data:
            raise RuntimeError("Aún no has autorizado Gmail. Ejecuta `--accion auth` o `--accion configurar`.")

        expires_at = int(self._token_data.get("expires_at") or 0)
        if not self._token_data.get("access_token") or (self._token_data.get("refresh_token") and time.time() >= (expires_at - 90)):
            if self._token_data.get("refresh_token"):
                self.refrescar_token()
            elif not self._token_data.get("access_token"):
                raise RuntimeError("No hay access_token válido. Ejecuta `--accion auth` o `--accion configurar`.")
        return str(self._token_data["access_token"])


# ==============================================================================
# 3. Política de alcance: permitir ver, leer y enviar "determinados correos"
# ==============================================================================

class PoliticaAccesoCorreos:
    """
    Restringe qué correos puede listar/leer la IA y a qué destinatarios puede enviar.
    Si una lista está vacía, no restringe ese eje (excepto `confirmar_antes_de_enviar`).
    """

    def __init__(
        self,
        remitentes_lectura_permitidos: Optional[List[str]] = None,
        query_base_lectura: str = "",
        destinatarios_envio_permitidos: Optional[List[str]] = None,
        confirmar_antes_de_enviar: bool = True,
    ):
        self.remitentes_lectura_permitidos = [r.strip().lower() for r in (remitentes_lectura_permitidos or []) if r.strip()]
        self.query_base_lectura = (query_base_lectura or "").strip()
        self.destinatarios_envio_permitidos = [d.strip().lower() for d in (destinatarios_envio_permitidos or []) if d.strip()]
        self.confirmar_antes_de_enviar = confirmar_antes_de_enviar

    def construir_query_gmail(self, query_usuario: str = "", solo_no_leidos: bool = False) -> str:
        partes: List[str] = []
        if solo_no_leidos:
            partes.append("is:unread")
        if self.query_base_lectura:
            partes.append(f"({self.query_base_lectura})")
        if self.remitentes_lectura_permitidos:
            or_from = " OR ".join(f"from:{r}" for r in self.remitentes_lectura_permitidos)
            partes.append(f"({or_from})")
        if query_usuario and query_usuario.strip():
            partes.append(f"({query_usuario.strip()})")
        return " ".join(partes).strip()

    def permite_leer_remitente(self, header_from: str) -> bool:
        if not self.remitentes_lectura_permitidos:
            return True
        _, email_addr = parseaddr(header_from or "")
        email_lower = (email_addr or header_from or "").strip().lower()
        return any(
            email_lower == regla or email_lower.endswith(f"@{regla}") or regla in email_lower
            for regla in self.remitentes_lectura_permitidos
        )

    def validar_envio(self, destinatario: str) -> Tuple[bool, str]:
        _, email_addr = parseaddr((destinatario or "").strip())
        if "@" not in email_addr:
            return False, f"Destinatario inválido: {destinatario!r}"

        email_lower = email_addr.lower()
        if not self.destinatarios_envio_permitidos:
            return True, email_lower

        autorizado = any(
            email_lower == regla or email_lower.endswith(f"@{regla}")
            for regla in self.destinatarios_envio_permitidos
        )
        if not autorizado:
            return False, (
                f"Envío bloqueado por política: '{email_lower}' no está dentro de "
                f"los destinatarios/dominios permitidos ({', '.join(self.destinatarios_envio_permitidos)})."
            )
        return True, email_lower


# ==============================================================================
# 4. Cliente Gmail API REST (ver, leer y enviar con OAuth 2.0)
# ==============================================================================

class GmailAPIClient:
    """Cliente REST sobre la API oficial de Gmail usando access tokens OAuth 2.0."""

    def __init__(self, oauth_client: GmailOAuthClient, politica: Optional[PoliticaAccesoCorreos] = None):
        self.oauth = oauth_client
        self.politica = politica or PoliticaAccesoCorreos()

    def _headers(self) -> Dict[str, str]:
        token = self.oauth.obtener_access_token()
        return {"Authorization": f"Bearer {token}"}

    def _request(self, method: str, path: str, **kwargs) -> Dict[str, Any]:
        url = f"{GMAIL_API_BASE}{path}"
        with httpx.Client(timeout=25.0) as client:
            resp = client.request(method, url, headers=self._headers(), **kwargs)
            if resp.status_code == 401:
                self.oauth.refrescar_token()
                resp = client.request(method, url, headers=self._headers(), **kwargs)
            if resp.status_code >= 400:
                raise RuntimeError(f"Error Gmail API {resp.status_code}: {resp.text}")
            return resp.json()

    def obtener_perfil(self) -> Dict[str, Any]:
        return self._request("GET", "/profile")

    def listar_correos(
        self,
        query: str = "",
        limite: int = 10,
        solo_no_leidos: bool = False,
    ) -> List[Dict[str, Any]]:
        """Lista correos permitidos con asunto, remitente, fecha y snippet."""
        q_final = self.politica.construir_query_gmail(query_usuario=query, solo_no_leidos=solo_no_leidos)
        params: Dict[str, Any] = {"maxResults": max(1, min(int(limite), 25))}
        if q_final:
            params["q"] = q_final

        listado = self._request("GET", "/messages", params=params)
        mensajes_raw = listado.get("messages") or []
        salida: List[Dict[str, Any]] = []

        for item in mensajes_raw:
            mid = item.get("id")
            if not mid:
                continue
            meta = self._request(
                "GET",
                f"/messages/{mid}",
                params=[
                    ("format", "metadata"),
                    ("metadataHeaders", "From"),
                    ("metadataHeaders", "To"),
                    ("metadataHeaders", "Subject"),
                    ("metadataHeaders", "Date"),
                ],
            )
            headers = extraer_headers_gmail(meta.get("payload") or {})
            if not self.politica.permite_leer_remitente(headers.get("from", "")):
                continue
            salida.append({
                "id": mid,
                "thread_id": meta.get("threadId"),
                "de": headers.get("from", ""),
                "para": headers.get("to", ""),
                "asunto": headers.get("subject", "(Sin asunto)"),
                "fecha": headers.get("date", ""),
                "extracto": meta.get("snippet", ""),
                "etiquetas": meta.get("labelIds") or [],
            })

        return salida

    def leer_correo(self, message_id: str) -> Dict[str, Any]:
        """Lee el contenido completo de un correo específico validando política de acceso."""
        mid = (message_id or "").strip()
        if not mid:
            raise ValueError("Debes indicar un message_id válido.")

        data = self._request("GET", f"/messages/{mid}", params={"format": "full"})
        payload = data.get("payload") or {}
        headers = extraer_headers_gmail(payload)

        if not self.politica.permite_leer_remitente(headers.get("from", "")):
            raise PermissionError(
                f"Acceso denegado por política de seguridad: el remitente '{headers.get('from', '')}' "
                "no coincide con los remitentes autorizados."
            )

        cuerpo, adjuntos = extraer_cuerpo_payload_gmail(payload)
        return {
            "id": data.get("id"),
            "thread_id": data.get("threadId"),
            "de": headers.get("from", ""),
            "para": headers.get("to", ""),
            "responder_a": headers.get("reply-to", ""),
            "asunto": headers.get("subject", "(Sin asunto)"),
            "fecha": headers.get("date", ""),
            "message_id_header": headers.get("message-id", ""),
            "cuerpo": cuerpo,
            "adjuntos": adjuntos,
        }

    def construir_mime_base64(
        self,
        destinatario: str,
        asunto: str,
        cuerpo: str,
        adjuntos: Optional[List[str]] = None,
        in_reply_to: Optional[str] = None,
    ) -> str:
        msg = EmailMessage()
        msg["To"] = destinatario
        msg["Subject"] = asunto
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = in_reply_to
        msg.set_content(cuerpo, subtype="plain", charset="utf-8")

        for ruta in adjuntos or []:
            if not os.path.isfile(ruta):
                raise FileNotFoundError(f"No existe el archivo adjunto: {ruta}")
            ctype, encoding = mimetypes.guess_type(ruta)
            if ctype is None or encoding is not None:
                ctype = "application/octet-stream"
            maintype, subtype = ctype.split("/", 1)
            with open(ruta, "rb") as f:
                msg.add_attachment(
                    f.read(),
                    maintype=maintype,
                    subtype=subtype,
                    filename=os.path.basename(ruta),
                )

        return _b64url_encode(msg.as_bytes())

    def enviar_correo(
        self,
        destinatario: str,
        asunto: str,
        cuerpo: str,
        adjuntos: Optional[List[str]] = None,
        thread_id: Optional[str] = None,
        in_reply_to: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Envía un correo validando primero la lista blanca / política de seguridad."""
        valido, detalle = self.politica.validar_envio(destinatario)
        if not valido:
            raise PermissionError(detalle)

        raw_b64 = self.construir_mime_base64(
            destinatario=detalle,
            asunto=asunto,
            cuerpo=cuerpo,
            adjuntos=adjuntos,
            in_reply_to=in_reply_to,
        )
        body: Dict[str, Any] = {"raw": raw_b64}
        if thread_id:
            body["threadId"] = thread_id

        enviado = self._request("POST", "/messages/send", json=body)
        return {
            "enviado": True,
            "id": enviado.get("id"),
            "thread_id": enviado.get("threadId"),
            "para": detalle,
            "asunto": asunto,
        }


# ==============================================================================
# 5. Servidor MCP oficial (MCPServer) + Puente MCP para Ollama Local
# ==============================================================================

def crear_servidor_mcp(
    gmail_client: GmailAPIClient,
    solo_lectura: bool = False,
) -> MCPServer:
    """
    Construye un servidor MCP (Model Context Protocol) con herramientas para ver,
    leer y enviar determinados correos en Gmail mediante OAuth 2.0.
    """
    mcp = MCPServer(
        name="autoempleo-gmail-oauth",
        title="AutoEmpleo Gmail OAuth MCP",
        instructions=(
            "Servidor MCP de correo Gmail autenticado vía OAuth 2.0 con políticas de seguridad.\n"
            "Usa `ver_correos` para listar/buscar mensajes permitidos, `leer_correo` para ver su cuerpo "
            "completo y `enviar_correo` (si no está en modo solo lectura) para enviar o responder."
        ),
        log_level="WARNING",
    )

    @mcp.tool(
        name="ver_correos",
        description="Lista y busca determinados correos permitidos en el Gmail del usuario.",
    )
    def ver_correos(
        query: Annotated[str, Field(description="Filtro estilo Gmail (ej. 'from:trabajosdiarios', 'entrevista', 'is:unread') o vacío para recientes.")] = "",
        limite: Annotated[int, Field(description="Cantidad máxima de correos a listar (entre 1 y 15).")] = 10,
        solo_no_leidos: Annotated[bool, Field(description="Si true, lista únicamente correos no leídos.")] = False,
    ) -> str:
        try:
            items = gmail_client.listar_correos(query=query, limite=limite, solo_no_leidos=solo_no_leidos)
            return json.dumps({"ok": True, "cantidad": len(items), "correos": items}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @mcp.tool(
        name="leer_correo",
        description="Lee el cuerpo completo y detalles de un correo concreto usando su `message_id`.",
    )
    def leer_correo(
        message_id: Annotated[str, Field(description="ID exacto del mensaje de Gmail obtenido previamente con ver_correos.")],
    ) -> str:
        try:
            correo = gmail_client.leer_correo(message_id)
            correo["cuerpo"] = (correo.get("cuerpo") or "")[:4500]
            return json.dumps({"ok": True, "correo": correo}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    if not solo_lectura:
        @mcp.tool(
            name="enviar_correo",
            description="Envía o responde un correo electrónico desde el Gmail autorizado vía OAuth 2.0.",
        )
        def enviar_correo(
            para: Annotated[str, Field(description="Dirección de correo electrónico del destinatario.")],
            asunto: Annotated[str, Field(description="Asunto del correo.")],
            cuerpo: Annotated[str, Field(description="Texto completo del cuerpo del correo a enviar.")],
            thread_id: Annotated[str, Field(description="Opcional: ID del hilo (thread_id) para responder en la misma conversación.")] = "",
        ) -> str:
            try:
                res = gmail_client.enviar_correo(
                    destinatario=para,
                    asunto=asunto,
                    cuerpo=cuerpo,
                    thread_id=thread_id or None,
                )
                return json.dumps({"ok": True, "resultado": res}, ensure_ascii=False)
            except Exception as e:
                return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @mcp.tool(
        name="estado_gmail_oauth",
        description="Consulta el correo Gmail conectado por OAuth y las restricciones de acceso activas.",
    )
    def estado_gmail_oauth() -> str:
        info: Dict[str, Any] = {
            "solo_lectura": solo_lectura,
            "remitentes_lectura_permitidos": gmail_client.politica.remitentes_lectura_permitidos,
            "query_base_lectura": gmail_client.politica.query_base_lectura,
            "destinatarios_envio_permitidos": gmail_client.politica.destinatarios_envio_permitidos,
        }
        try:
            info["perfil"] = gmail_client.obtener_perfil()
            info["ok"] = True
        except Exception as e:
            info["ok"] = False
            info["error"] = str(e)
        return json.dumps(info, ensure_ascii=False)

    @mcp.resource("gmail://politica")
    def recurso_politica() -> str:
        return json.dumps({
            "solo_lectura": solo_lectura,
            "remitentes_lectura_permitidos": gmail_client.politica.remitentes_lectura_permitidos,
            "query_base_lectura": gmail_client.politica.query_base_lectura,
            "destinatarios_envio_permitidos": gmail_client.politica.destinatarios_envio_permitidos,
            "confirmar_antes_de_enviar": gmail_client.politica.confirmar_antes_de_enviar,
        }, ensure_ascii=False, indent=2)

    return mcp


def _extraer_texto_resultado_mcp(call_res: Any) -> str:
    """Extrae texto limpio de un CallToolResult de mcp 2.x."""
    if call_res is None:
        return json.dumps({"ok": False, "error": "Respuesta vacía del servidor MCP"})
    partes = []
    for item in getattr(call_res, "content", None) or []:
        txt = getattr(item, "text", None)
        if txt:
            partes.append(txt)
    if partes:
        return "\n".join(partes)
    sc = getattr(call_res, "structured_content", None)
    if sc is None:
        sc = getattr(call_res, "structuredContent", None)
    if sc is not None:
        return json.dumps(sc, ensure_ascii=False)
    return str(call_res)


def _mcp_tools_para_ollama(mcp_tools: List[Any]) -> List[Dict[str, Any]]:
    """Convierte Tool schemas recibidos por MCP (`session.list_tools`) al formato `tools` de Ollama."""
    salida = []
    for t in mcp_tools or []:
        raw_schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {"type": "object", "properties": {}}
        schema = dict(raw_schema)
        props = {}
        for k, v in (schema.get("properties") or {}).items():
            if isinstance(v, dict):
                prop_clean = {pk: pv for pk, pv in v.items() if pk in ("type", "description", "enum")}
                if "type" not in prop_clean and "anyOf" in v:
                    tipos = [x.get("type") for x in v["anyOf"] if isinstance(x, dict) and x.get("type") and x.get("type") != "null"]
                    prop_clean["type"] = tipos[0] if tipos else "string"
                props[k] = prop_clean
        salida.append({
            "type": "function",
            "function": {
                "name": t.name,
                "description": getattr(t, "description", "") or "",
                "parameters": {
                    "type": "object",
                    "properties": props,
                    "required": schema.get("required") or [],
                },
            },
        })
    return salida


class AgenteCorreoMCP:
    """
    Cliente MCP + Ollama local: lanza o se conecta al servidor MCP (`--accion mcp`)
    vía `stdio_client` + `ClientSession`, descubre las tools MCP y permite a Ollama invocarlas.
    """

    def __init__(
        self,
        server_args: List[str],
        politica: PoliticaAccesoCorreos,
        model: Optional[str] = None,
        ollama_host: str = OLLAMA_HOST,
        env_extra: Optional[Dict[str, str]] = None,
        confirmador_envio=None,
    ):
        self.server_args = server_args
        self.politica = politica
        self.ollama_host = ollama_host.rstrip("/")
        self.model = _seleccionar_modelo_ollama(self.ollama_host, model)
        self.env_extra = env_extra or {}
        self.confirmador_envio = confirmador_envio

        reglas_info = []
        if politica.remitentes_lectura_permitidos:
            reglas_info.append(f"Lectura restringida a remitentes/dominios: {', '.join(politica.remitentes_lectura_permitidos)}")
        if politica.query_base_lectura:
            reglas_info.append(f"Filtro fijo de búsqueda: {politica.query_base_lectura}")
        if politica.destinatarios_envio_permitidos:
            reglas_info.append(f"Envío autorizado solo a: {', '.join(politica.destinatarios_envio_permitidos)}")

        contexto_reglas = "\n".join(reglas_info) if reglas_info else "Confirmación interactiva antes de enviar."
        self.historial: List[Dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    "Eres un asistente privado conectado a Gmail vía un servidor MCP autenticado con OAuth 2.0.\n"
                    "Usa las herramientas MCP disponibles (`ver_correos`, `leer_correo`, `enviar_correo`, `estado_gmail_oauth`).\n"
                    "REGLAS:\n"
                    "1. Usa `ver_correos` antes de afirmar qué correos existen.\n"
                    "2. Usa `leer_correo` con `message_id` exacto para leer el cuerpo completo.\n"
                    "3. Solo usa `enviar_correo` si el usuario solicita explícitamente enviar o responder un correo.\n"
                    "4. Nunca inventes mensajes ni confirmes envíos cancelados o fallidos.\n"
                    f"Política de acceso activa:\n{contexto_reglas}"
                ),
            }
        ]

    async def consultar_async(self, mensaje_usuario: str, max_pasos: int = 5) -> str:
        env = dict(os.environ)
        env.update(self.env_extra)
        server_params = StdioServerParameters(
            command=sys.executable,
            args=self.server_args,
            env=env,
        )

        self.historial.append({"role": "user", "content": mensaje_usuario.strip()})

        async with stdio_client(server_params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                tools_res = await session.list_tools()
                ollama_tools = _mcp_tools_para_ollama(tools_res.tools)

                for _ in range(max_pasos):
                    payload = {
                        "model": self.model,
                        "think": False,
                        "messages": self.historial,
                        "tools": ollama_tools,
                        "stream": False,
                        "options": {"temperature": 0.15},
                    }
                    async with httpx.AsyncClient(timeout=90.0) as client:
                        resp = await client.post(f"{self.ollama_host}/api/chat", json=payload)
                        resp.raise_for_status()
                        msg = resp.json().get("message") or {}

                    tool_calls = msg.get("tool_calls") or []
                    if not tool_calls:
                        contenido = _clean_think_tags(msg.get("content") or msg.get("thinking") or "")
                        self.historial.append({"role": "assistant", "content": contenido})
                        return contenido

                    self.historial.append({
                        "role": "assistant",
                        "content": msg.get("content") or "",
                        "tool_calls": tool_calls,
                    })

                    for tc in tool_calls:
                        fn = tc.get("function") or {}
                        fn_name = fn.get("name") or ""
                        fn_args = fn.get("arguments") or {}
                        if isinstance(fn_args, str):
                            try:
                                fn_args = json.loads(fn_args)
                            except Exception:
                                fn_args = {}

                        print(f"🔌 [Ollama -> MCP:{fn_name}] args={json.dumps(fn_args, ensure_ascii=False)}")

                        if fn_name == "enviar_correo" and self.politica.confirmar_antes_de_enviar:
                            para = str(fn_args.get("para") or "").strip()
                            asunto = str(fn_args.get("asunto") or "").strip()
                            cuerpo = str(fn_args.get("cuerpo") or "").strip()
                            ok_dest, detalle_dest = self.politica.validar_envio(para)
                            if not ok_dest:
                                self.historial.append({
                                    "role": "tool",
                                    "content": json.dumps({"ok": False, "error": detalle_dest}, ensure_ascii=False),
                                })
                                continue

                            if callable(self.confirmador_envio):
                                confirmado = bool(self.confirmador_envio(detalle_dest, asunto, cuerpo))
                            else:
                                print("\n--- Confirmación requerida antes de enviar vía MCP ---")
                                print(f"Para  : {detalle_dest}")
                                print(f"Asunto: {asunto}")
                                print(f"Cuerpo:\n{cuerpo}\n" + "-" * 50)
                                resp_u = input("¿Confirmas enviar este correo? [s/N]: ").strip().lower()
                                confirmado = resp_u in ("s", "si", "sí", "y", "yes")

                            if not confirmado:
                                self.historial.append({
                                    "role": "tool",
                                    "content": json.dumps({"ok": False, "cancelado": True, "error": "Envío cancelado por el usuario."}, ensure_ascii=False),
                                })
                                continue

                        call_res = await session.call_tool(fn_name, fn_args)
                        texto_tool = _extraer_texto_resultado_mcp(call_res)
                        self.historial.append({
                            "role": "tool",
                            "content": texto_tool,
                        })

        return "Se alcanzó el máximo de pasos de herramientas MCP sin respuesta final."

    def consultar(self, mensaje_usuario: str, max_pasos: int = 5) -> str:
        return asyncio.run(self.consultar_async(mensaje_usuario, max_pasos=max_pasos))

def _seleccionar_modelo_ollama(ollama_host: str = OLLAMA_HOST, preferido: Optional[str] = None) -> str:
    if preferido:
        return preferido
    try:
        ps = httpx.get(f"{ollama_host}/api/ps", timeout=3.0)
        if ps.status_code == 200:
            cargados = [m.get("name") for m in ps.json().get("models", []) if "embed" not in (m.get("name") or "").lower()]
            for pref in PREFERRED_OLLAMA_MODELS:
                if pref in cargados:
                    return pref
            if cargados:
                return cargados[0]

        tags = httpx.get(f"{ollama_host}/api/tags", timeout=3.0)
        if tags.status_code == 200:
            disp = [m.get("name") for m in tags.json().get("models", []) if "embed" not in (m.get("name") or "").lower()]
            for pref in PREFERRED_OLLAMA_MODELS:
                if pref in disp:
                    return pref
            if disp:
                return disp[0]
    except Exception:
        pass
    return PREFERRED_OLLAMA_MODELS[0]


# ==============================================================================
# 6. CLI + Asistente para agregar tokens y generar config MCP
# ==============================================================================

def _construir_politica_desde_args(args) -> PoliticaAccesoCorreos:
    remitentes = [x.strip() for x in (args.permitir_remitentes or "").split(",") if x.strip()]
    destinos = [x.strip() for x in (args.permitir_envio_a or "").split(",") if x.strip()]
    return PoliticaAccesoCorreos(
        remitentes_lectura_permitidos=remitentes,
        query_base_lectura=args.query_fija or "",
        destinatarios_envio_permitidos=destinos,
        confirmar_antes_de_enviar=not args.auto_enviar,
    )


def _construir_clientes_desde_args(args) -> Tuple[GmailOAuthClient, GmailAPIClient]:
    politica = _construir_politica_desde_args(args)
    mock_file = os.getenv("GMAIL_MCP_MOCK_FILE", "").strip()
    if mock_file and os.path.isfile(mock_file):
        oauth = GmailOAuthClient(
            credentials_path=args.credentials,
            token_path=args.token_file,
            client_id=args.client_id or "mock-client-id",
            client_secret=args.client_secret,
            access_token="mock-access-token",
        )
        return oauth, _MockGmailAPIClient(mock_file, oauth, politica)

    oauth = GmailOAuthClient(
        credentials_path=args.credentials,
        token_path=args.token_file,
        client_id=args.client_id,
        client_secret=args.client_secret,
        redirect_uri=args.redirect_uri,
        access_token=getattr(args, "access_token", None),
        refresh_token=getattr(args, "refresh_token", None),
    )
    return oauth, GmailAPIClient(oauth, politica=politica)


class _MockGmailAPIClient(GmailAPIClient):
    """Cliente Gmail simulado opcional únicamente cuando se define GMAIL_MCP_MOCK_FILE en pruebas."""

    def __init__(self, mock_file: str, oauth_client: GmailOAuthClient, politica: PoliticaAccesoCorreos):
        super().__init__(oauth_client, politica=politica)
        with open(mock_file, "r", encoding="utf-8") as f:
            self._data = json.load(f)

    def obtener_perfil(self) -> Dict[str, Any]:
        return self._data.get("perfil") or {"emailAddress": "mock@gmail.com"}

    def listar_correos(self, query: str = "", limite: int = 10, solo_no_leidos: bool = False) -> List[Dict[str, Any]]:
        salida = []
        for m in self._data.get("mensajes", []):
            if not self.politica.permite_leer_remitente(m.get("de", "")):
                continue
            if solo_no_leidos and "UNREAD" not in (m.get("etiquetas") or []):
                continue
            salida.append({
                "id": m["id"],
                "thread_id": m.get("thread_id", "thr_mock"),
                "de": m.get("de", ""),
                "para": m.get("para", ""),
                "asunto": m.get("asunto", ""),
                "fecha": m.get("fecha", ""),
                "extracto": (m.get("cuerpo") or "")[:120],
                "etiquetas": m.get("etiquetas") or [],
            })
            if len(salida) >= limite:
                break
        return salida

    def leer_correo(self, message_id: str) -> Dict[str, Any]:
        for m in self._data.get("mensajes", []):
            if m.get("id") == message_id:
                if not self.politica.permite_leer_remitente(m.get("de", "")):
                    raise PermissionError(f"Acceso denegado por política: {m.get('de')}")
                return dict(m)
        raise RuntimeError(f"Mensaje no encontrado: {message_id}")

    def enviar_correo(self, destinatario: str, asunto: str, cuerpo: str, adjuntos=None, thread_id=None, in_reply_to=None) -> Dict[str, Any]:
        valido, detalle = self.politica.validar_envio(destinatario)
        if not valido:
            raise PermissionError(detalle)
        reg = {"enviado": True, "id": "mock_sent_1", "thread_id": thread_id or "thr_mock", "para": detalle, "asunto": asunto, "cuerpo": cuerpo}
        log_path = self._data.get("sent_log_path")
        if log_path:
            _guardar_json_seguro(log_path, reg)
        return reg


def _generar_config_mcp_json(args) -> Dict[str, Any]:
    script_abs = os.path.abspath(__file__)
    py_abs = os.path.abspath(sys.executable)
    mcp_args = [
        script_abs,
        "--accion", "mcp",
        "--credentials", os.path.expanduser(args.credentials),
        "--token-file", os.path.expanduser(args.token_file),
    ]
    if args.permitir_remitentes:
        mcp_args.extend(["--permitir-remitentes", args.permitir_remitentes])
    if args.query_fija:
        mcp_args.extend(["--query-fija", args.query_fija])
    if args.permitir_envio_a:
        mcp_args.extend(["--permitir-envio-a", args.permitir_envio_a])
    if args.solo_lectura:
        mcp_args.append("--solo-lectura")

    return {
        "mcpServers": {
            "autoempleo-gmail-oauth": {
                "command": py_abs,
                "args": mcp_args,
            }
        }
    }


def _ejecutar_configurar(args):
    # Modo no interactivo si pasaron flags directos
    if any([args.ruta_json, args.client_id, args.access_token, args.refresh_token]):
        res = guardar_credenciales_y_tokens(
            credentials_dest=args.credentials,
            token_dest=args.token_file,
            ruta_json_origen=args.ruta_json,
            client_id=args.client_id,
            client_secret=args.client_secret,
            redirect_uri=args.redirect_uri,
            access_token=args.access_token,
            refresh_token=args.refresh_token,
        )
        print("✔ Configuración OAuth guardada:", json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print("\n=== Activación de Tokens OAuth para el MCP de Gmail ===")
        print("Elige cómo quieres activar el acceso:")
        print("  1) Cargar credentials.json descargado de Google Cloud (recomendado)")
        print("  2) Ingresar Client ID y Client Secret manualmente y autorizar en navegador")
        print("  3) Pegar tokens existentes (access_token y/o refresh_token)")
        opcion = input("Opción [1-3]: ").strip()

        if opcion == "1":
            ruta = input("Ruta al archivo credentials.json (ej. ~/Descargas/client_secret.json): ").strip()
            res = guardar_credenciales_y_tokens(
                credentials_dest=args.credentials,
                token_dest=args.token_file,
                ruta_json_origen=ruta,
            )
            print("✔ Archivo copiado de forma segura:", res["credentials_guardado"])
            lanzar = input("¿Abrir navegador ahora para autorizar tu Gmail y obtener token.json? [S/n]: ").strip().lower()
            if lanzar in ("", "s", "si", "sí", "y", "yes"):
                oauth, gmail = _construir_clientes_desde_args(args)
                oauth.autenticar_interactivo(puerto=args.puerto, manual_code=args.manual_code)
                print("✔ Gmail conectado:", json.dumps(gmail.obtener_perfil(), ensure_ascii=False))
                return
        elif opcion == "2":
            cid = input("GOOGLE_CLIENT_ID: ").strip()
            csec = input("GOOGLE_CLIENT_SECRET: ").strip()
            guardar_credenciales_y_tokens(
                credentials_dest=args.credentials,
                token_dest=args.token_file,
                client_id=cid,
                client_secret=csec,
                redirect_uri=args.redirect_uri,
            )
            lanzar = input("¿Autorizar tu Gmail en el navegador ahora? [S/n]: ").strip().lower()
            if lanzar in ("", "s", "si", "sí", "y", "yes"):
                oauth, gmail = _construir_clientes_desde_args(args)
                oauth.autenticar_interactivo(puerto=args.puerto, manual_code=args.manual_code)
                print("✔ Gmail conectado:", json.dumps(gmail.obtener_perfil(), ensure_ascii=False))
                return
        elif opcion == "3":
            acc = input("Access Token (opcional si das Refresh Token): ").strip()
            ref = input("Refresh Token (opcional si das Access Token): ").strip()
            cid = ""
            csec = ""
            if ref and not os.path.isfile(os.path.expanduser(args.credentials)):
                cid = input("Client ID (necesario para auto-refrescar el refresh_token): ").strip()
                csec = input("Client Secret: ").strip()
            res = guardar_credenciales_y_tokens(
                credentials_dest=args.credentials,
                token_dest=args.token_file,
                client_id=cid or None,
                client_secret=csec or None,
                access_token=acc or None,
                refresh_token=ref or None,
            )
            print("✔ Tokens guardados:", json.dumps(res, ensure_ascii=False))
        else:
            print("Opción no válida.")
            return

    # Si ya quedó algún token guardado, verificar conectividad inmediatamente
    if os.path.isfile(os.path.expanduser(args.token_file)):
        try:
            _, gmail = _construir_clientes_desde_args(args)
            perfil = gmail.obtener_perfil()
            print("✔ Token verificado correctamente con Gmail:", json.dumps(perfil, ensure_ascii=False))
        except Exception as e:
            print(f"⚠ Tokens guardados, pero la verificación devolvió: {e}")


def _args_servidor_mcp_desde_cli(args) -> List[str]:
    server_args = [
        os.path.abspath(__file__),
        "--accion", "mcp",
        "--credentials", os.path.expanduser(args.credentials),
        "--token-file", os.path.expanduser(args.token_file),
    ]
    if args.client_id:
        server_args.extend(["--client-id", args.client_id])
    if args.client_secret:
        server_args.extend(["--client-secret", args.client_secret])
    if args.permitir_remitentes:
        server_args.extend(["--permitir-remitentes", args.permitir_remitentes])
    if args.query_fija:
        server_args.extend(["--query-fija", args.query_fija])
    if args.permitir_envio_a:
        server_args.extend(["--permitir-envio-a", args.permitir_envio_a])
    if args.solo_lectura:
        server_args.append("--solo-lectura")
    return server_args


def main():
    parser = argparse.ArgumentParser(description="Servidor MCP + Cliente Ollama OAuth 2.0 para Gmail")
    parser.add_argument(
        "--accion",
        choices=["configurar", "agregar-tokens", "auth", "estado", "mcp", "config-mcp", "chat", "prompt", "ver", "leer", "enviar"],
        default="chat",
    )
    parser.add_argument("--credentials", type=str, default=DEFAULT_CREDENTIALS_FILE, help="Ruta al credentials.json de Google Cloud")
    parser.add_argument("--token-file", type=str, default=DEFAULT_TOKEN_FILE, help="Ruta donde guardar token.json OAuth")
    parser.add_argument("--ruta-json", type=str, default=None, help="Archivo JSON fuente a importar en --accion configurar")
    parser.add_argument("--client-id", type=str, default=None)
    parser.add_argument("--client-secret", type=str, default=None)
    parser.add_argument("--access-token", type=str, default=None, help="Access token OAuth 2.0 existente")
    parser.add_argument("--refresh-token", type=str, default=None, help="Refresh token OAuth 2.0 existente")
    parser.add_argument("--redirect-uri", type=str, default=None)
    parser.add_argument("--puerto", type=int, default=8765)
    parser.add_argument("--manual-code", action="store_true", help="Pegar URL/código manualmente sin servidor local")
    parser.add_argument("--model", type=str, default=None, help="Modelo Ollama local (opcional)")

    # Opciones de transporte MCP
    parser.add_argument("--transport", choices=["stdio", "streamable-http", "sse"], default="stdio")
    parser.add_argument("--mcp-host", type=str, default="127.0.0.1")
    parser.add_argument("--mcp-port", type=int, default=8766)
    parser.add_argument("--solo-lectura", action="store_true", help="Deshabilita la herramienta enviar_correo en el servidor MCP")

    # Controles de acceso para "determinados correos"
    parser.add_argument("--permitir-remitentes", type=str, default="", help="Lista separada por comas de correos o dominios permitidos para leer")
    parser.add_argument("--query-fija", type=str, default="", help="Filtro Gmail obligatorio aplicado siempre al ver correos")
    parser.add_argument("--permitir-envio-a", type=str, default="", help="Lista separada por comas de correos o dominios permitidos para enviar")
    parser.add_argument("--auto-enviar", action="store_true", help="Enviar sin confirmación manual [s/N] en consola")

    # Parámetros de acciones directas
    parser.add_argument("--prompt", type=str, default="", help="Instrucción única para --accion prompt")
    parser.add_argument("--query", type=str, default="", help="Búsqueda para --accion ver")
    parser.add_argument("--limite", type=int, default=8)
    parser.add_argument("--no-leidos", action="store_true")
    parser.add_argument("--id", type=str, default="", help="ID del mensaje para --accion leer")
    parser.add_argument("--para", type=str, default="", help="Destinatario para --accion enviar")
    parser.add_argument("--asunto", type=str, default="", help="Asunto para --accion enviar")
    parser.add_argument("--cuerpo", type=str, default="", help="Cuerpo para --accion enviar")
    parser.add_argument("--adjunto", nargs="*", default=None)
    args = parser.parse_args()

    if args.accion in ("configurar", "agregar-tokens"):
        _ejecutar_configurar(args)
        return

    if args.accion == "config-mcp":
        print(json.dumps(_generar_config_mcp_json(args), ensure_ascii=False, indent=2))
        return

    if args.accion == "estado":
        modelo = _seleccionar_modelo_ollama(preferido=args.model)
        cred_exp = os.path.expanduser(args.credentials)
        tok_exp = os.path.expanduser(args.token_file)
        info: Dict[str, Any] = {
            "credentials_file": cred_exp,
            "credentials_existe": os.path.isfile(cred_exp),
            "token_file": tok_exp,
            "token_existe": os.path.isfile(tok_exp),
            "env_access_token": bool(os.getenv("GMAIL_ACCESS_TOKEN")),
            "env_refresh_token": bool(os.getenv("GMAIL_REFRESH_TOKEN")),
            "modelo_ollama_detectado": modelo,
        }
        if info["token_existe"] or info["env_access_token"] or info["env_refresh_token"]:
            try:
                _, gmail = _construir_clientes_desde_args(args)
                info["gmail_perfil"] = gmail.obtener_perfil()
            except Exception as e:
                info["gmail_error"] = str(e)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return

    oauth, gmail = _construir_clientes_desde_args(args)

    if args.accion == "mcp":
        servidor = crear_servidor_mcp(gmail, solo_lectura=args.solo_lectura)
        if args.transport == "stdio":
            servidor.run(transport="stdio")
        else:
            servidor.run(transport=args.transport, host=args.mcp_host, port=args.mcp_port)
        return

    if args.accion == "auth":
        oauth.autenticar_interactivo(puerto=args.puerto, manual_code=args.manual_code)
        perfil = gmail.obtener_perfil()
        print("✔ Conectado a Gmail vía OAuth:", json.dumps(perfil, ensure_ascii=False))
        return

    if not oauth.tiene_token_guardado():
        print("ℹ No hay tokens guardados todavía. Iniciando autorización en el navegador...")
        oauth.autenticar_interactivo(puerto=args.puerto, manual_code=args.manual_code)

    if args.accion == "ver":
        items = gmail.listar_correos(query=args.query, limite=args.limite, solo_no_leidos=args.no_leidos)
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return

    if args.accion == "leer":
        if not args.id:
            raise SystemExit("Debes indicar --id MESSAGE_ID con --accion leer.")
        print(json.dumps(gmail.leer_correo(args.id), ensure_ascii=False, indent=2))
        return

    if args.accion == "enviar":
        if not args.para or not args.asunto:
            raise SystemExit("Debes indicar --para y --asunto con --accion enviar.")
        print(json.dumps(gmail.enviar_correo(args.para, args.asunto, args.cuerpo, adjuntos=args.adjunto), ensure_ascii=False, indent=2))
        return

    agente = AgenteCorreoMCP(
        server_args=_args_servidor_mcp_desde_cli(args),
        politica=gmail.politica,
        model=args.model,
    )

    if args.accion == "prompt":
        if not args.prompt:
            raise SystemExit("Debes indicar --prompt '...' cuando usas --accion prompt.")
        print(agente.consultar(args.prompt))
        return

    # Modo chat interactivo conectado por protocolo MCP a Ollama local
    perfil = gmail.obtener_perfil()
    print(f"\n=== Chat IA Local ({agente.model}) conectado por MCP + OAuth a {perfil.get('emailAddress')} ===")
    print("Ejemplos: 'muestra mis últimos correos de trabajosdiarios', 'lee el correo <id>', 'escribe un correo a ...'")
    print("Escribe 'salir' para terminar.\n")

    while True:
        try:
            entrada = input("Tú: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not entrada or entrada.lower() in ("salir", "exit", "quit"):
            break
        respuesta = agente.consultar(entrada)
        print(f"\nIA:\n{respuesta}\n")


if __name__ == "__main__":
    main()
