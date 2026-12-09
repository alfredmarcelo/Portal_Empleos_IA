import os
import re
import sys
import json
import html
import time
import base64
import asyncio
import hashlib
import secrets
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode, urlparse, parse_qs

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../.."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

try:
    import correos_pruebas as cp  # noqa: E402
except Exception:
    cp = None

logger = logging.getLogger("OAuthCorreo")

CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".config", "autoempleo_gmail_oauth")
TOKENS_USUARIOS_DIR = os.path.join(CONFIG_DIR, "usuarios_tokens")
DEFAULT_GOOGLE_CREDENTIALS = os.getenv(
    "GMAIL_OAUTH_CREDENTIALS",
    os.path.join(CONFIG_DIR, "credentials.json"),
)
DEFAULT_MICROSOFT_CREDENTIALS = os.getenv(
    "MICROSOFT_OAUTH_CREDENTIALS",
    os.path.join(CONFIG_DIR, "microsoft_credentials.json"),
)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/userinfo.email",
]
GOOGLE_LOGIN_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
]

MS_AUTH_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
MS_TOKEN_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
MS_USERINFO_URL = "https://graph.microsoft.com/v1.0/me"
MS_SCOPES = [
    "openid",
    "profile",
    "email",
    "offline_access",
    "https://graph.microsoft.com/User.Read",
    "https://graph.microsoft.com/Mail.Read",
    "https://graph.microsoft.com/Mail.Send",
]

oauth_router = APIRouter(prefix="/oauth", tags=["OAuth Correo Vacantes"])

_OAUTH_FLOWS: Dict[str, Dict[str, Any]] = {}
_FLOW_TTL_SECONDS = 900
_CALLBACK_SERVERS: Dict[Tuple[str, int], ThreadingHTTPServer] = {}
_CALLBACK_SERVERS_LOCK = threading.Lock()
_MAIN_LOOP: Optional[asyncio.AbstractEventLoop] = None


class IniciarOAuthRequest(BaseModel):
    proveedor: str = "google"  # "google" | "microsoft"
    correo_personal: str
    correo_sugerido: Optional[str] = ""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _generar_pkce() -> Tuple[str, str]:
    verifier = _b64url(secrets.token_bytes(48))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def normalizar_correo_canonico(correo: str) -> str:
    """
    Normaliza correos para evitar que se reutilice el correo personal mediante
    mayúsculas, variantes `googlemail.com`, puntos o `+alias` en Gmail.
    """
    limpio = (correo or "").strip().lower()
    if "@" not in limpio:
        return limpio
    local, dom = limpio.split("@", 1)
    if dom in ("gmail.com", "googlemail.com"):
        dom = "gmail.com"
        local = local.split("+", 1)[0].replace(".", "")
    elif dom in ("outlook.com", "hotmail.com", "live.com", "msn.com"):
        local = local.split("+", 1)[0]
    return f"{local}@{dom}"


def es_mismo_correo_personal(correo_autorizado: str, correo_personal: str) -> bool:
    """Retorna True si el correo autorizado por OAuth equivale al correo personal."""
    a = normalizar_correo_canonico(correo_autorizado)
    b = normalizar_correo_canonico(correo_personal)
    return bool(a and b and a == b)


def _limpiar_flows_expirados():
    ahora = time.time()
    expirados = [
        fid for fid, info in _OAUTH_FLOWS.items()
        if ahora - float(info.get("created_at") or ahora) > _FLOW_TTL_SECONDS
    ]
    for fid in expirados:
        _OAUTH_FLOWS.pop(fid, None)


def _cargar_credenciales_google() -> Dict[str, Any]:
    cid = (os.getenv("GOOGLE_CLIENT_ID") or "").strip()
    csec = (os.getenv("GOOGLE_CLIENT_SECRET") or "").strip()
    ruri = (os.getenv("GOOGLE_REDIRECT_URI") or "").strip()

    if not cid and cp is not None:
        try:
            cfg = cp.cargar_credenciales_oauth(obligatorio=False)
            cid = (cfg.get("client_id") or "").strip()
            csec = (cfg.get("client_secret") or "").strip()
            ruri = ruri or (cfg.get("redirect_uri") or "").strip()
        except Exception:
            pass

    if not cid and os.path.isfile(DEFAULT_GOOGLE_CREDENTIALS):
        try:
            with open(DEFAULT_GOOGLE_CREDENTIALS, "r", encoding="utf-8") as f:
                raw = json.load(f)
            sub = raw.get("web") or raw.get("installed") or raw
            cid = (sub.get("client_id") or "").strip()
            csec = (sub.get("client_secret") or "").strip()
            uris = sub.get("redirect_uris") or []
            if not ruri and uris:
                local_uris = [u for u in uris if "127.0.0.1" in u or "localhost" in u]
                ruri = local_uris[0] if local_uris else uris[0]
        except Exception:
            pass

    if not ruri:
        ruri = "http://127.0.0.1:8000/api/correo_vacantes/oauth/callback"

    return {
        "configured": bool(cid),
        "client_id": cid,
        "client_secret": csec,
        "redirect_uri": ruri,
    }


def _cargar_credenciales_microsoft() -> Dict[str, Any]:
    cid = (os.getenv("MICROSOFT_CLIENT_ID") or os.getenv("MS_CLIENT_ID") or "").strip()
    csec = (os.getenv("MICROSOFT_CLIENT_SECRET") or os.getenv("MS_CLIENT_SECRET") or "").strip()
    ruri = (os.getenv("MICROSOFT_REDIRECT_URI") or os.getenv("MS_REDIRECT_URI") or "").strip()

    if not cid and os.path.isfile(DEFAULT_MICROSOFT_CREDENTIALS):
        try:
            with open(DEFAULT_MICROSOFT_CREDENTIALS, "r", encoding="utf-8") as f:
                raw = json.load(f)
            cid = (raw.get("client_id") or "").strip()
            csec = (raw.get("client_secret") or "").strip()
            ruri = ruri or (raw.get("redirect_uri") or "").strip()
        except Exception:
            pass

    if not ruri:
        ruri = "http://127.0.0.1:8000/api/correo_vacantes/oauth/callback"

    return {
        "configured": bool(cid),
        "client_id": cid,
        "client_secret": csec,
        "redirect_uri": ruri,
    }


def _guardar_token_correo_vacantes(correo: str, proveedor: str, token_data: Dict[str, Any]) -> str:
    """Guarda el token OAuth del correo para vacantes fuera del repositorio con permisos 0600."""
    os.makedirs(TOKENS_USUARIOS_DIR, exist_ok=True)
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", correo.strip().lower())
    ruta = os.path.join(TOKENS_USUARIOS_DIR, f"{proveedor}_{slug}.json")
    payload = {
        "correo_vacantes": correo.strip().lower(),
        "proveedor": proveedor,
        "access_token": token_data.get("access_token"),
        "refresh_token": token_data.get("refresh_token"),
        "token_type": token_data.get("token_type") or "Bearer",
        "scope": token_data.get("scope") or "",
        "expires_at": int(time.time()) + int(token_data.get("expires_in", 3600)),
        "updated_at": time.time(),
    }
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(ruta, 0o600)
    except Exception:
        pass
    return ruta


def _render_callback_html(ok: bool, titulo: str, mensaje: str) -> str:
    color = "#10b981" if ok else "#ef4444"
    simbolo = "&#10003;" if ok else "&#10005;"
    auto_close = "<script>setTimeout(() => { try { window.close(); } catch (e) {} }, 1400);</script>" if ok else ""
    return f"""<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(titulo)} - AutoEmpleo</title>
  <style>
    body {{
      margin: 0;
      min-height: 100vh;
      background: #000000;
      color: #e9ecef;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 24px;
      box-sizing: border-box;
    }}
    .card {{
      width: 100%;
      max-width: 440px;
      background: #121212;
      border: 1px solid #2c2c2c;
      border-top: 3px solid {color};
      border-radius: 12px;
      padding: 28px 24px;
      text-align: center;
      box-sizing: border-box;
    }}
    .icon {{
      width: 60px;
      height: 60px;
      margin: 0 auto 16px;
      border-radius: 50%;
      border: 2px solid {color};
      color: {color};
      font-size: 30px;
      line-height: 56px;
    }}
    h1 {{
      margin: 0 0 10px;
      font-size: 19px;
      color: #ffffff;
    }}
    p {{
      margin: 0 0 18px;
      font-size: 14px;
      line-height: 1.5;
      color: #adb5bd;
    }}
    button {{
      background: #474747;
      color: #ffffff;
      border: none;
      border-radius: 8px;
      padding: 10px 20px;
      font-size: 13.5px;
      font-weight: 600;
      cursor: pointer;
    }}
  </style>
</head>
<body>
  <div class="card">
    <div class="icon">{simbolo}</div>
    <h1>{html.escape(titulo)}</h1>
    <p>{html.escape(mensaje)}</p>
    <button type="button" onclick="window.close()">Cerrar ventana</button>
  </div>
  {auto_close}
</body>
</html>"""


async def _revocar_token_google_best_effort(token: str):
    if not token:
        return
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            await client.post(GOOGLE_REVOKE_URL, data={"token": token})
    except Exception:
        pass


async def _procesar_oauth_callback(
    state: Optional[str],
    code: Optional[str],
    error: Optional[str],
    error_description: Optional[str] = None,
) -> Tuple[int, str]:
    """Intercambia el código OAuth, valida que NO sea el correo personal y guarda resultado."""
    if not state or state not in _OAUTH_FLOWS:
        body = _render_callback_html(
            False,
            "Sesión de autorización inválida",
            "La solicitud OAuth expiró o no existe. Regresa a AutoEmpleo e inténtalo nuevamente.",
        )
        return 400, body

    flow = _OAUTH_FLOWS[state]
    proposito = flow.get("proposito") or "correo_vacantes"
    if flow.get("status") == "done":
        ok_prev = bool(flow.get("ok"))
        titulo_prev = (
            ("Sesión iniciada" if ok_prev else "No se pudo iniciar sesión")
            if proposito == "login"
            else ("Correo autorizado" if ok_prev else "Autorización no completada")
        )
        return 200, _render_callback_html(ok_prev, titulo_prev, flow.get("motivo") or "")

    proveedor = flow["proveedor"]

    if error or not code:
        motivo = error_description or (
            "Autorización cancelada por el usuario." if error == "access_denied"
            else f"El proveedor rechazó la autorización ({error or 'sin código'})."
        )
        flow.update({
            "status": "done",
            "ok": False,
            "estado": "oauth_cancelado" if error == "access_denied" else "oauth_error",
            "motivo": motivo,
        })
        return 200, _render_callback_html(False, "Autorización no completada", motivo)

    try:
        if proveedor == "google":
            creds = _cargar_credenciales_google()
            payload = {
                "client_id": creds["client_id"],
                "code": code,
                "code_verifier": flow["code_verifier"],
                "grant_type": "authorization_code",
                "redirect_uri": flow["redirect_uri"],
            }
            if creds.get("client_secret"):
                payload["client_secret"] = creds["client_secret"]

            async with httpx.AsyncClient(timeout=20.0) as client:
                tok_resp = await client.post(GOOGLE_TOKEN_URL, data=payload)
                if tok_resp.status_code != 200:
                    raise RuntimeError(f"Error intercambiando código con Google ({tok_resp.status_code}).")
                tok = tok_resp.json()

                access_token = (tok.get("access_token") or "").strip()
                ui_resp = await client.get(
                    GOOGLE_USERINFO_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if ui_resp.status_code != 200:
                    raise RuntimeError("No se pudo verificar el correo autorizado en Google.")
                email_autorizado = (ui_resp.json().get("email") or "").strip()

            if not email_autorizado:
                raise RuntimeError("Google no devolvió el correo electrónico de la cuenta autorizada.")

            if proposito == "login":
                import usuarios_db as udb  # Import diferido para evitar ciclo
                usr, session_token = udb.db_login_usuario_google(email_autorizado)
                if not usr:
                    await _revocar_token_google_best_effort(tok.get("refresh_token") or access_token)
                    motivo = (
                        f"No existe ninguna cuenta registrada con {email_autorizado}. "
                        "Haz clic en Registrarse para crear tu cuenta."
                    )
                    flow.update({
                        "status": "done",
                        "ok": False,
                        "estado": "usuario_no_encontrado",
                        "correo_autorizado": email_autorizado,
                        "motivo": motivo,
                    })
                    return 200, _render_callback_html(False, "Cuenta no registrada", motivo)

                motivo_login = f"Sesión iniciada como {usr.get('nombre_usuario')}."
                flow.update({
                    "status": "done",
                    "ok": True,
                    "estado": "login_confirmado",
                    "correo_autorizado": email_autorizado,
                    "usuario": usr,
                    "token": session_token,
                    "motivo": motivo_login,
                })
                return 200, _render_callback_html(
                    True,
                    "Sesión iniciada",
                    f"Bienvenido, {usr.get('nombre_usuario')}. Ya puedes cerrar esta ventana.",
                )

            if es_mismo_correo_personal(email_autorizado, flow["correo_personal"]):
                await _revocar_token_google_best_effort(tok.get("refresh_token") or access_token)
                motivo = (
                    f"Autorizaste tu correo personal ({email_autorizado}). "
                    "Por seguridad, selecciona o crea una cuenta distinta exclusiva para tus vacantes."
                )
                flow.update({
                    "status": "done",
                    "ok": False,
                    "estado": "correo_personal_rechazado",
                    "correo_autorizado": email_autorizado,
                    "motivo": motivo,
                })
                return 200, _render_callback_html(False, "Correo personal no permitido", motivo)

            _guardar_token_correo_vacantes(email_autorizado, "google", tok)

        elif proveedor == "microsoft":
            creds = _cargar_credenciales_microsoft()
            payload = {
                "client_id": creds["client_id"],
                "code": code,
                "code_verifier": flow["code_verifier"],
                "grant_type": "authorization_code",
                "redirect_uri": flow["redirect_uri"],
                "scope": " ".join(MS_SCOPES),
            }
            if creds.get("client_secret"):
                payload["client_secret"] = creds["client_secret"]

            async with httpx.AsyncClient(timeout=20.0) as client:
                tok_resp = await client.post(MS_TOKEN_URL, data=payload)
                if tok_resp.status_code != 200:
                    raise RuntimeError(f"Error intercambiando código con Microsoft ({tok_resp.status_code}).")
                tok = tok_resp.json()

                access_token = (tok.get("access_token") or "").strip()
                me_resp = await client.get(
                    MS_USERINFO_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if me_resp.status_code != 200:
                    raise RuntimeError("No se pudo verificar el correo autorizado en Microsoft.")
                me_data = me_resp.json()
                email_autorizado = (me_data.get("mail") or me_data.get("userPrincipalName") or "").strip()

            if not email_autorizado:
                raise RuntimeError("Microsoft no devolvió el correo de la cuenta autorizada.")

            if es_mismo_correo_personal(email_autorizado, flow["correo_personal"]):
                motivo = (
                    f"Autorizaste tu correo personal ({email_autorizado}). "
                    "Por seguridad, selecciona o crea una cuenta distinta exclusiva para tus vacantes."
                )
                flow.update({
                    "status": "done",
                    "ok": False,
                    "estado": "correo_personal_rechazado",
                    "correo_autorizado": email_autorizado,
                    "motivo": motivo,
                })
                return 200, _render_callback_html(False, "Correo personal no permitido", motivo)

            _guardar_token_correo_vacantes(email_autorizado, "microsoft", tok)
        else:
            raise RuntimeError(f"Proveedor OAuth no soportado: {proveedor}")

        motivo_ok = f"Cuenta {email_autorizado} autorizada correctamente mediante OAuth."
        flow.update({
            "status": "done",
            "ok": True,
            "estado": "acceso_confirmado",
            "correo_autorizado": email_autorizado,
            "motivo": motivo_ok,
        })
        return 200, _render_callback_html(
            True,
            "Correo autorizado",
            f"La cuenta {email_autorizado} quedó vinculada para tus vacantes. Ya puedes cerrar esta ventana.",
        )

    except Exception as exc:
        logger.warning("Error procesando callback OAuth: %s", exc)
        motivo = str(exc) or "Error completando la autorización OAuth."
        flow.update({
            "status": "done",
            "ok": False,
            "estado": "oauth_error",
            "motivo": motivo,
        })
        return 200, _render_callback_html(False, "Error de autorización", motivo)


def _asegurar_listener_callback_local(redirect_uri: str):
    """
    Si `redirect_uri` apunta a un puerto local distinto del servidor FastAPI (p. ej. 127.0.0.1:8765),
    inicia un listener singleton en ese puerto para recibir el callback OAuth sin colisiones.
    """
    parsed = urlparse(redirect_uri)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port
    expected_path = parsed.path or "/callback"

    if not port or port in (80, 443, 8000, 5173):
        return

    key = (host, port)
    with _CALLBACK_SERVERS_LOCK:
        if key in _CALLBACK_SERVERS:
            return

        class _LocalOAuthCallbackHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                req_parsed = urlparse(self.path)
                if expected_path and req_parsed.path not in (expected_path, "/"):
                    self.send_response(404)
                    self.end_headers()
                    return

                qs = parse_qs(req_parsed.query)
                state = (qs.get("state") or [None])[0]
                code = (qs.get("code") or [None])[0]
                error = (qs.get("error") or [None])[0]
                error_desc = (qs.get("error_description") or [None])[0]

                loop = _MAIN_LOOP
                if loop is not None and loop.is_running():
                    fut = asyncio.run_coroutine_threadsafe(
                        _procesar_oauth_callback(state, code, error, error_desc),
                        loop,
                    )
                    status_code, html_body = fut.result(timeout=25)
                else:
                    status_code, html_body = asyncio.run(
                        _procesar_oauth_callback(state, code, error, error_desc)
                    )

                raw = html_body.encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        try:
            class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
                allow_reuse_address = True
                daemon_threads = True

            srv = _ReusableThreadingHTTPServer((host, port), _LocalOAuthCallbackHandler)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            _CALLBACK_SERVERS[key] = srv
            logger.info("Listener OAuth local activo en http://%s:%s%s", host, port, expected_path)
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"El puerto local de callback OAuth ({host}:{port}) está ocupado: {exc}",
            )


@oauth_router.get("/providers")
def listar_proveedores_oauth():
    """Indica qué proveedores OAuth están configurados en el backend."""
    g = _cargar_credenciales_google()
    m = _cargar_credenciales_microsoft()
    return {
        "google": {
            "configured": g["configured"],
            "label": "Google / Gmail",
            "redirect_uri": g["redirect_uri"] if g["configured"] else "",
        },
        "microsoft": {
            "configured": m["configured"],
            "label": "Microsoft / Outlook",
            "redirect_uri": m["redirect_uri"] if m["configured"] else "",
        },
    }


@oauth_router.post("/start")
async def iniciar_flujo_oauth(req: IniciarOAuthRequest):
    """Genera URL OAuth 2.0 + PKCE forzando selector de cuenta y bloqueando el correo personal."""
    global _MAIN_LOOP
    _MAIN_LOOP = asyncio.get_running_loop()

    proveedor = (req.proveedor or "google").strip().lower()
    correo_personal = (req.correo_personal or "").strip()
    correo_sugerido = (req.correo_sugerido or "").strip()

    if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", correo_personal):
        raise HTTPException(status_code=400, detail="Falta un correo personal válido en el registro.")

    if correo_sugerido:
        if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", correo_sugerido):
            raise HTTPException(status_code=400, detail="El correo para vacantes indicado no tiene formato válido.")
        if es_mismo_correo_personal(correo_sugerido, correo_personal):
            raise HTTPException(
                status_code=400,
                detail="No puedes usar tu correo personal como correo para vacantes. Usa otra cuenta.",
            )

    _limpiar_flows_expirados()

    code_verifier, code_challenge = _generar_pkce()
    flow_id = secrets.token_urlsafe(24)

    if proveedor == "google":
        creds = _cargar_credenciales_google()
        if not creds["configured"]:
            raise HTTPException(
                status_code=503,
                detail="Falta configurar credenciales OAuth de Google (credentials.json o GOOGLE_CLIENT_ID).",
            )
        redirect_uri = creds["redirect_uri"]
        _asegurar_listener_callback_local(redirect_uri)

        params = {
            "client_id": creds["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(GOOGLE_SCOPES),
            "access_type": "offline",
            "include_granted_scopes": "true",
            "prompt": "select_account consent",
            "state": flow_id,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if correo_sugerido:
            params["login_hint"] = correo_sugerido
        auth_url = f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

    elif proveedor == "microsoft":
        creds = _cargar_credenciales_microsoft()
        if not creds["configured"]:
            raise HTTPException(
                status_code=503,
                detail="Falta configurar MICROSOFT_CLIENT_ID en el backend para habilitar OAuth de Outlook.",
            )
        redirect_uri = creds["redirect_uri"]
        _asegurar_listener_callback_local(redirect_uri)

        params = {
            "client_id": creds["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(MS_SCOPES),
            "response_mode": "query",
            "prompt": "select_account",
            "state": flow_id,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if correo_sugerido:
            params["login_hint"] = correo_sugerido
        auth_url = f"{MS_AUTH_URL}?{urlencode(params)}"
    else:
        raise HTTPException(status_code=400, detail="Proveedor OAuth inválido (usa 'google' o 'microsoft').")

    _OAUTH_FLOWS[flow_id] = {
        "flow_id": flow_id,
        "proveedor": proveedor,
        "status": "pending",
        "ok": None,
        "estado": "esperando_autorizacion",
        "correo_personal": correo_personal,
        "correo_sugerido": correo_sugerido,
        "correo_autorizado": "",
        "motivo": "",
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
        "created_at": time.time(),
    }

    return {
        "flow_id": flow_id,
        "proveedor": proveedor,
        "auth_url": auth_url,
        "redirect_uri": redirect_uri,
        "status": "pending",
    }


@oauth_router.post("/login/start")
async def iniciar_login_google_oauth():
    """Genera URL OAuth 2.0 + PKCE para iniciar sesión con Google buscando en Usuarios_App."""
    global _MAIN_LOOP
    _MAIN_LOOP = asyncio.get_running_loop()

    creds = _cargar_credenciales_google()
    if not creds["configured"]:
        raise HTTPException(
            status_code=503,
            detail="Falta configurar credenciales OAuth de Google (credentials.json o GOOGLE_CLIENT_ID).",
        )

    _limpiar_flows_expirados()
    code_verifier, code_challenge = _generar_pkce()
    flow_id = secrets.token_urlsafe(24)
    redirect_uri = creds["redirect_uri"]
    _asegurar_listener_callback_local(redirect_uri)

    params = {
        "client_id": creds["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(GOOGLE_LOGIN_SCOPES),
        "prompt": "select_account",
        "state": flow_id,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    auth_url = f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

    _OAUTH_FLOWS[flow_id] = {
        "flow_id": flow_id,
        "proposito": "login",
        "proveedor": "google",
        "status": "pending",
        "ok": None,
        "estado": "esperando_autorizacion",
        "correo_personal": "",
        "correo_sugerido": "",
        "correo_autorizado": "",
        "usuario": None,
        "token": "",
        "motivo": "",
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
        "created_at": time.time(),
    }

    return {
        "flow_id": flow_id,
        "proveedor": "google",
        "auth_url": auth_url,
        "redirect_uri": redirect_uri,
        "status": "pending",
    }


@oauth_router.get("/callback", response_class=HTMLResponse)
async def callback_oauth_fastapi(request: Request):
    """Endpoint callback directo en FastAPI cuando redirect_uri apunta a :8000."""
    qp = request.query_params
    status_code, html_body = await _procesar_oauth_callback(
        state=qp.get("state"),
        code=qp.get("code"),
        error=qp.get("error"),
        error_description=qp.get("error_description"),
    )
    return HTMLResponse(content=html_body, status_code=status_code)


@oauth_router.get("/status/{flow_id}")
def estado_flujo_oauth(flow_id: str):
    """Retorna el estado actual del flujo OAuth sin exponer secretos."""
    flow = _OAUTH_FLOWS.get(flow_id)
    if not flow:
        raise HTTPException(status_code=404, detail="Flujo OAuth no encontrado o expirado.")
    res = {
        "flow_id": flow["flow_id"],
        "proposito": flow.get("proposito") or "correo_vacantes",
        "proveedor": flow["proveedor"],
        "status": flow["status"],
        "ok": flow["ok"],
        "estado": flow["estado"],
        "correo_autorizado": flow.get("correo_autorizado") or "",
        "motivo": flow.get("motivo") or "",
        "elapsed_sec": round(time.time() - flow["created_at"], 1),
    }
    if flow.get("proposito") == "login" and flow.get("ok") is True and flow.get("usuario"):
        res["usuario"] = flow["usuario"]
        res["token"] = flow.get("token") or ""
    return res


@oauth_router.post("/cancel/{flow_id}")
def cancelar_flujo_oauth(flow_id: str):
    """Marca un flujo OAuth pendiente como cancelado si el usuario cerró la ventana."""
    flow = _OAUTH_FLOWS.get(flow_id)
    if not flow:
        raise HTTPException(status_code=404, detail="Flujo OAuth no encontrado.")
    if flow["status"] == "pending":
        flow.update({
            "status": "done",
            "ok": False,
            "estado": "oauth_cancelado",
            "motivo": "Se cerró la ventana de autorización antes de completar el acceso.",
        })
    return {
        "flow_id": flow["flow_id"],
        "status": flow["status"],
        "ok": flow["ok"],
        "estado": flow["estado"],
        "motivo": flow["motivo"],
    }
