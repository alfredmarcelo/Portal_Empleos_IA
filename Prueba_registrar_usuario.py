#!/usr/bin/env python3
"""
Prueba de registro e inicio de sesión de candidato en TrabajosDiarios.com con Playwright.

Flujo:
1. Carga datos reales del currículum almacenado en MongoDB (si está disponible).
2. Intenta registrar al usuario en `https://do.trabajosdiarios.com/candidatos/registro`.
3. Si el usuario ya existe, inicia sesión en `https://do.trabajosdiarios.com/candidatos`.
4. Si el portal solicita validar el correo electrónico, consulta automáticamente el Gmail
   conectado por OAuth 2.0 (usando `correos_pruebas.py`), extrae el enlace de activación
   de `trabajosdiarios.com` y lo abre en el navegador aislado de Playwright.
5. Guarda la sesión autenticada (`storage_state`) para que `Pruebas_aplicar_vacantes.py`
   pueda postularse de inmediato, y toma capturas de pantalla en `screenshots_pruebas/`.
"""

import os
import re
import shutil
import sys
import html
import json
import time
import base64
import secrets
import asyncio
import argparse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

DEFAULT_EMAIL = os.getenv("TD_EMAIL", "quind12345@gmail.com")
DEFAULT_PASSWORD = os.getenv("TD_PASSWORD", "Quind12345@")
TRABAJOSDIARIOS_BASE = "https://do.trabajosdiarios.com"

OAUTH_CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".config", "autoempleo_gmail_oauth")
TOKENS_USUARIOS_DIR = os.path.join(OAUTH_CONFIG_DIR, "usuarios_tokens")
PLATAFORMAS_USUARIOS_DIR = os.path.join(OAUTH_CONFIG_DIR, "usuarios_plataformas")
STORAGE_STATE_PATH = os.path.join(OAUTH_CONFIG_DIR, "trabajosdiarios_state.json")
SCREENSHOTS_DIR = os.path.join(BASE_DIR, "screenshots_pruebas")


def _slug_seguro(valor: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", (valor or "").strip().lower()) or "default"


def resolver_token_oauth_correo(email: str, proveedor: str = "google") -> Optional[str]:
    """Resuelve la ruta del token OAuth por usuario para `correo_vacantes`."""
    correo = (email or "").strip().lower()
    if correo:
        token_usuario = os.path.join(TOKENS_USUARIOS_DIR, f"{proveedor.lower()}_{_slug_seguro(correo)}.json")
        if os.path.isfile(token_usuario):
            return token_usuario

    qdrant_dir = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
    if os.path.isdir(qdrant_dir) and qdrant_dir not in sys.path:
        sys.path.insert(0, qdrant_dir)
    try:
        import correos_pruebas as cp
        if os.path.isfile(cp.DEFAULT_TOKEN_FILE):
            return cp.DEFAULT_TOKEN_FILE
    except Exception:
        pass
    return None


def obtener_paths_plataforma_usuario(
    usuario_id: str = "default_user",
    plataforma: str = "trabajosdiarios",
) -> Tuple[str, str]:
    """Devuelve `(storage_state_path, creds_path)` aislados por usuario."""
    uid = (usuario_id or "default_user").strip()
    if not uid or uid == "default_user":
        os.makedirs(PLATAFORMAS_USUARIOS_DIR, exist_ok=True)
        state_def = (
            STORAGE_STATE_PATH
            if plataforma == "trabajosdiarios"
            else os.path.join(PLATAFORMAS_USUARIOS_DIR, f"{plataforma}_default_user_state.json")
        )
        return (
            state_def,
            os.path.join(PLATAFORMAS_USUARIOS_DIR, f"{plataforma}_default_user_creds.json"),
        )
    uid_slug = _slug_seguro(uid)
    os.makedirs(PLATAFORMAS_USUARIOS_DIR, exist_ok=True)
    return (
        os.path.join(PLATAFORMAS_USUARIOS_DIR, f"{plataforma}_{uid_slug}_state.json"),
        os.path.join(PLATAFORMAS_USUARIOS_DIR, f"{plataforma}_{uid_slug}_creds.json"),
    )


def obtener_o_crear_credencial_plataforma(
    usuario_id: str,
    email: str,
    password_explicita: Optional[str] = None,
    plataforma: str = "trabajosdiarios",
    usuario_doc: Optional[Dict[str, Any]] = None,
) -> str:
    """Obtiene desde MongoDB / archivo `0o600` o genera de forma segura la contraseña de plataforma."""
    if password_explicita:
        return password_explicita

    correo_limpio = (email or "").strip().lower()
    uid = (usuario_id or "default_user").strip()
    if (not uid or uid == "default_user") and correo_limpio == DEFAULT_EMAIL.lower():
        return DEFAULT_PASSWORD

    # 1) Consultar clave guardada en MongoDB (`Usuarios_App.Usuarios.plataformas_cuentas`)
    plat_bd = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get(plataforma) or {}
    if (
        isinstance(plat_bd, dict)
        and (plat_bd.get("correo_usado") or "").strip().lower() == correo_limpio
        and plat_bd.get("clave")
    ):
        return str(plat_bd["clave"])

    # 2) Respaldo en archivo local `0o600` (solo si cumple límite < 20 caracteres del portal)
    _, creds_path = obtener_paths_plataforma_usuario(uid, plataforma=plataforma)
    try:
        if os.path.isfile(creds_path):
            with open(creds_path, "r", encoding="utf-8") as f:
                data = json.load(f) or {}
            pw_guardada = str(data.get("password") or "")
            if (
                (data.get("email") or "").strip().lower() == correo_limpio
                and pw_guardada
                and len(pw_guardada) < 20
            ):
                return pw_guardada
    except Exception:
        pass

    os.makedirs(os.path.dirname(os.path.abspath(creds_path)), exist_ok=True)
    # TrabajosDiarios exige < 20 caracteres; generamos 14 caracteres con mayúscula, minúscula, dígito y símbolo
    suf_tok = secrets.token_urlsafe(8).replace("-", "X").replace("_", "Y")[:9]
    nueva_pw = f"Ae!{suf_tok}9a"
    payload = {
        "usuario_id": uid,
        "plataforma": plataforma,
        "email": correo_limpio,
        "password": nueva_pw,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    with open(creds_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(creds_path, 0o600)
    except Exception:
        pass
    return nueva_pw


def _dividir_nombre_completo(nombre_comp: str, email_fallback: str = "") -> Tuple[str, str, str]:
    """Separa un nombre completo en `(nombre_completo, nombres, apellidos)`."""
    limpio = " ".join((nombre_comp or "").split())
    if not limpio and email_fallback:
        local = email_fallback.split("@", 1)[0]
        limpio = re.sub(r"[._-]+", " ", local).strip().title() or "Candidato"
    partes = limpio.split()
    if len(partes) >= 4:
        return limpio, " ".join(partes[:2]), " ".join(partes[2:])
    if len(partes) >= 2:
        return limpio, partes[0], " ".join(partes[1:])
    if len(partes) == 1:
        return limpio, partes[0], "Candidato"
    return "Candidato", "Candidato", "Principal"


def _texto_busqueda_cv(cv_doc: Dict[str, Any]) -> str:
    """Concatena campos relevantes de un documento CV para comparar afinidad con una vacante."""
    d = cv_doc.get("datos") or {}
    partes = [
        str(cv_doc.get("nombre") or ""),
        str(cv_doc.get("profesion") or d.get("profesionTitulo") or ""),
        str(d.get("resumen") or ""),
        " ".join(str(x) for x in (d.get("habilidades") or [])),
    ]
    for ed in (d.get("educacion") or []):
        if isinstance(ed, dict):
            partes.extend(str(ed.get(k) or "") for k in ("titulo", "grado", "carrera", "institucion"))
        else:
            partes.append(str(ed))
    for exp in (d.get("experiencia") or []):
        if isinstance(exp, dict):
            partes.extend(str(exp.get(k) or "") for k in ("puesto", "cargo", "descripcion"))
    return " ".join(partes).lower()


def _seleccionar_cv_para_vacante(
    cvs: List[Dict[str, Any]],
    puesto_objetivo: Optional[str] = None,
    descripcion_objetivo: Optional[str] = None,
    modelo_preferido: Optional[str] = None,
) -> Tuple[Dict[str, Any], str, bool]:
    """
    Si el usuario tiene varios currículums en MongoDB y hay una vacante objetivo,
    elige con Ollama local + reglas de texto el CV cuyo perfil/área sea más afín.
    Retorna `(cv_elegido, motivo, fue_alternativo)`.
    """
    cv_principal = next((c for c in cvs if c.get("principal") is True), None) or cvs[0]
    objetivo = f"{puesto_objetivo or ''} {descripcion_objetivo or ''}".strip()
    if len(cvs) <= 1 or not objetivo:
        return cv_principal, "", False

    tokens_obj = {
        t for t in re.findall(r"[a-záéíóúñ]{4,}", objetivo.lower())
        if t not in ("para", "santo", "domingo", "este", "oeste", "norte", "manejo", "trabajo", "area", "área")
    }
    resumenes = []
    scores = []
    for idx, cv in enumerate(cvs):
        d = cv.get("datos") or {}
        blob = _texto_busqueda_cv(cv)
        score = sum(1 for t in tokens_obj if t in blob)
        scores.append(score)
        resumenes.append({
            "indice": idx,
            "nombre": cv.get("nombre"),
            "titulo_profesional": d.get("profesionTitulo") or cv.get("profesion") or "",
            "educacion": [
                (ed.get("titulo") if isinstance(ed, dict) else str(ed))
                for ed in (d.get("educacion") or [])[:4]
            ],
            "habilidades": (d.get("habilidades") or [])[:8],
            "resumen": str(d.get("resumen") or "")[:200],
            "es_principal": bool(cv.get("principal")),
        })

    # Consultar DeepSeek Flash para desempate semántico (con respaldo por puntaje léxico)
    idx_elegido = None
    motivo = ""
    try:
        from deepseek_client import deepseek_json_sync

        prompt_user = (
            f"Vacante objetivo: {objetivo[:400]}\n"
            f"Currículums del usuario:\n{json.dumps(resumenes, ensure_ascii=False)}\n\n"
            "Elige el currículum más afín al área y formación que pide esta vacante. "
            "Responde SOLO JSON: {\"indice\": <int>, \"afinidad_pct\": <0-100>, \"motivo\": \"...\"}."
        )
        parsed = deepseek_json_sync(
            "Eres un selector de currículums IA. Responde únicamente JSON válido.",
            prompt_user,
            model=modelo_preferido,
            timeout=15.0,
            temperature=0.0,
            max_tokens=160,
        )
        if parsed:
            cand_idx = int(parsed.get("indice", -1))
            afin = int(parsed.get("afinidad_pct", 0) or 0)
            if 0 <= cand_idx < len(cvs) and afin >= 45:
                max_score = max(scores) if scores else 0
                if max_score > 0 and scores[cand_idx] == 0:
                    cand_idx = scores.index(max_score)
                idx_elegido = cand_idx
                motivo = str(parsed.get("motivo") or "").strip()
    except Exception:
        idx_elegido = None

    if idx_elegido is None and scores:
        max_sc = max(scores)
        if max_sc > 0:
            idx_elegido = scores.index(max_sc)
            motivo = "Coincidencia directa del currículum con el área de la vacante."

    if idx_elegido is not None and 0 <= idx_elegido < len(cvs):
        elegido = cvs[idx_elegido]
        return elegido, motivo, elegido.get("id") != cv_principal.get("id")
    return cv_principal, "", False


def cargar_perfil_cv(
    email: str = DEFAULT_EMAIL,
    usuario_id: str = "default_user",
    usuario_doc: Optional[Dict[str, Any]] = None,
    puesto_objetivo: Optional[str] = None,
    descripcion_objetivo: Optional[str] = None,
    cv_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Carga el currículum elegido (o el más afín automáticamente / principal) desde MongoDB o usa datos base."""
    uid = (usuario_id or "default_user").strip() or "default_user"
    es_default = uid == "default_user"

    if es_default:
        nombre_base, nombres_base, apellidos_base = (
            "Alfred Marcelo Varela Ruiz",
            "Alfred Marcelo",
            "Varela Ruiz",
        )
        perfil: Dict[str, Any] = {
            "nombre_completo": nombre_base,
            "nombres": nombres_base,
            "apellidos": apellidos_base,
            "email": email,
            "telefono": "+1 849 282 2458",
            "ubicacion": "Santo Domingo, República Dominicana",
            "titulo_profesional": "Desarrollador Full-Stack y Administrador de Sistemas y Redes",
            "resumen": (
                "Desarrollador Full-Stack y Administrador de Sistemas y Redes con más de 5 años de experiencia "
                "en aplicaciones web, automatización de procesos y soporte de TI."
            ),
            "habilidades": ["Python", "JavaScript", "FastAPI", "React", "PostgreSQL", "Linux"],
            "experiencia": [],
            "educacion": [],
            "certificaciones": [],
            "idiomas": [],
            "proyectos": [],
            "enlaces": {},
        }
    else:
        u = usuario_doc or {}
        if not u:
            try:
                qdrant_dir_u = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
                if os.path.isdir(qdrant_dir_u) and qdrant_dir_u not in sys.path:
                    sys.path.insert(0, qdrant_dir_u)
                from usuarios_db import db_obtener_usuario_por_id
                u = db_obtener_usuario_por_id(uid) or {}
            except Exception:
                u = {}
        nombre_usr = (u.get("nombre_usuario") or "").strip()
        nombres_reg = (u.get("nombres") or "").strip()
        apellidos_reg = (u.get("apellidos") or "").strip()
        nombre_comp_reg = (u.get("nombre_completo") or "").strip()
        if nombres_reg and apellidos_reg:
            nombres_base = nombres_reg
            apellidos_base = apellidos_reg
            nombre_base = nombre_comp_reg or f"{nombres_reg} {apellidos_reg}".strip()
        elif nombre_comp_reg or nombres_reg or apellidos_reg:
            combinado = nombre_comp_reg or f"{nombres_reg} {apellidos_reg}".strip()
            nombre_base, nombres_base, apellidos_base = _dividir_nombre_completo(combinado, email)
        else:
            nombre_base, nombres_base, apellidos_base = _dividir_nombre_completo(nombre_usr, email)

        tel_usr = (u.get("telefono_whatsapp") or "").strip()
        linkedin_usr = (u.get("url_linkedin") or "").strip()
        prov_usr = (u.get("provincia") or "").strip()
        ciudad_usr = (u.get("ciudad") or "").strip()
        ubic_base = ", ".join(p for p in (ciudad_usr, prov_usr) if p) or "República Dominicana"
        cats_usr = u.get("categorias_interes") if isinstance(u.get("categorias_interes"), list) else []
        perfil = {
            "nombre_completo": nombre_base,
            "nombres": nombres_base,
            "apellidos": apellidos_base,
            "email": email,
            "telefono": tel_usr,
            "ubicacion": ubic_base,
            "genero": (u.get("genero") or "").strip(),
            "fecha_nacimiento": (u.get("fecha_nacimiento") or "").strip(),
            "provincia": prov_usr,
            "ciudad": ciudad_usr,
            "categorias_interes": [str(c).strip() for c in cats_usr if str(c).strip()][:2],
            "titulo_profesional": "",
            "resumen": "",
            "habilidades": [],
            "experiencia": [],
            "educacion": [],
            "certificaciones": [],
            "idiomas": [],
            "proyectos": [],
            "enlaces": {"linkedin": linkedin_usr} if linkedin_usr else {},
        }

    qdrant_dir = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
    if os.path.isdir(qdrant_dir) and qdrant_dir not in sys.path:
        sys.path.insert(0, qdrant_dir)

    try:
        from curriculums_db import db_list_curriculums
        cvs = db_list_curriculums(usuario_id=uid)
        if cvs:
            cv_id_limpio = str(cv_id or "").strip()
            cv_manual = None
            if cv_id_limpio and cv_id_limpio.lower() not in ("automatico", "auto"):
                cv_manual = next(
                    (
                        c for c in cvs
                        if str(c.get("id")) == cv_id_limpio or str(c.get("_id")) == cv_id_limpio
                    ),
                    None,
                )
            if cv_manual:
                cv_principal = cv_manual
                principal_real = next((c for c in cvs if c.get("principal") is True), None) or cvs[0]
                cv_alternativo = cv_principal.get("id") != principal_real.get("id")
                cv_motivo_ia = "Currículum seleccionado manualmente por el usuario."
                etiqueta_cv = "CV seleccionado manualmente"
            else:
                cv_principal, cv_motivo_ia, cv_alternativo = _seleccionar_cv_para_vacante(
                    cvs,
                    puesto_objetivo=puesto_objetivo,
                    descripcion_objetivo=descripcion_objetivo,
                )
                etiqueta_cv = "CV afín seleccionado con IA" if cv_alternativo else "CV principal (estrellita)"
            print(
                f"⭐ {etiqueta_cv} de MongoDB ({uid}): "
                f"{cv_principal.get('nombre')} | id={cv_principal.get('id')} | formato={cv_principal.get('formato', 'harvard')}"
            )

            datos = cv_principal.get("datos") or {}
            perfil["cv_id"] = cv_principal.get("id")
            perfil["cv_mongo_id"] = cv_principal.get("_id")
            perfil["cv_nombre"] = cv_principal.get("nombre")
            perfil["principal"] = bool(cv_principal.get("principal", False))
            perfil["formato"] = cv_principal.get("formato") or "harvard"
            perfil["total_cvs_usuario"] = len(cvs)
            perfil["cv_alternativo_seleccionado"] = bool(cv_alternativo)
            perfil["cv_motivo_ia"] = cv_motivo_ia

            nombre_comp = re.sub(r"\s+", " ", (datos.get("nombreCompleto") or "")).strip()
            if nombre_comp:
                full, nom, ape = _dividir_nombre_completo(nombre_comp, email)
                base_full = re.sub(r"\s+", " ", (perfil.get("nombre_completo") or "")).strip()
                partes_cv = [p for p in full.split() if p]
                partes_base = [p for p in base_full.split() if p]
                # Conservar el nombre completo real de la cuenta si el CV solo guardó el primer nombre (ej. "Alfred")
                if len(partes_base) >= 2 and len(partes_cv) < 2:
                    pass
                else:
                    perfil["nombre_completo"] = full
                    if not ((usuario_doc or u).get("nombres") or "").strip():
                        perfil["nombres"] = nom
                    if not ((usuario_doc or u).get("apellidos") or "").strip():
                        perfil["apellidos"] = ape

            perfil["telefono"] = datos.get("telefono") or perfil["telefono"]
            perfil["ubicacion"] = datos.get("ubicacion") or perfil["ubicacion"]
            perfil["titulo_profesional"] = (
                datos.get("profesionTitulo")
                or cv_principal.get("profesion")
                or perfil["titulo_profesional"]
            )
            perfil["resumen"] = datos.get("resumen") or perfil["resumen"]
            perfil["habilidades"] = datos.get("habilidades") or perfil["habilidades"]
            perfil["experiencia"] = datos.get("experiencia") or []
            perfil["educacion"] = datos.get("educacion") or []
            perfil["certificaciones"] = datos.get("certificaciones") or []
            perfil["idiomas"] = datos.get("idiomas") or []
            perfil["proyectos"] = datos.get("proyectos") or []
            perfil["enlaces"] = datos.get("enlaces") or {}
    except Exception as e:
        print(f"ℹ Aviso leyendo CV desde MongoDB ({e}); usando perfil base.")

    return perfil


async def detectar_bloqueo_antibot(page) -> Optional[str]:
    """Detecta CAPTCHA o verificación humana sin intentar evadirla."""
    info = await page.evaluate(
        """() => {
            const captchaEl = document.querySelector(".g-recaptcha, .cf-turnstile, .h-captcha, [data-sitekey]");
            const iframes = Array.from(document.querySelectorAll("iframe")).map(i => (i.src || "").toLowerCase());
            const tieneIframeCaptcha = iframes.some(src =>
                src.includes("recaptcha") || src.includes("turnstile") || src.includes("hcaptcha")
            );
            const texto = (document.body && document.body.innerText) ? document.body.innerText.toLowerCase() : "";
            const textoGate = texto.includes("verify you are human") || texto.includes("no soy un robot") || texto.includes("tráfico inusual");
            return { captchaEl: !!captchaEl, tieneIframeCaptcha, textoGate };
        }"""
    )
    if info["captchaEl"] or info["tieneIframeCaptcha"] or info["textoGate"]:
        return "Se detectó verificación anti-bot/CAPTCHA en la página; se detiene el flujo por seguridad."
    return None


async def inspeccionar_dom_pagina(page) -> Dict[str, Any]:
    """Extrae texto, alertas, campos visibles y botones de la página actual."""
    return await page.evaluate(
        """() => {
            const seenAlerts = new Set();
            const alertas = [];
            for (const a of document.querySelectorAll(".alert, .invalid-feedback, .text-danger, .error, [role='alert']")) {
                if (a.tagName === "A") continue;
                const txt = (a.innerText || "").trim();
                if (txt && !seenAlerts.has(txt)) {
                    seenAlerts.add(txt);
                    alertas.push(txt);
                }
            }

            const campos = [];
            for (const el of document.querySelectorAll("form input, form select, form textarea")) {
                const type = (el.type || el.tagName).toLowerCase();
                if (type === "hidden" || el.disabled) continue;
                const r = el.getBoundingClientRect();
                if (r.width === 0 && r.height === 0) continue;
                if (el.id === "key" || el.name === "key") continue;
                let selector = "";
                if (el.id) selector = `#${CSS.escape(el.id)}`;
                else if (el.name) selector = `${el.tagName.toLowerCase()}[name="${el.name}"]`;
                else continue;

                let label = "";
                if (el.id) {
                    const lbl = document.querySelector(`label[for="${el.id}"]`);
                    if (lbl) label = lbl.innerText.trim();
                }
                if (!label) {
                    const wrap = el.closest(".form-group, .mb-3, .col-12, .col-md-6, div");
                    const l = wrap ? wrap.querySelector("label") : null;
                    if (l) label = l.innerText.trim();
                }
                campos.push({
                    selector,
                    tag: el.tagName.toLowerCase(),
                    type,
                    name: el.name || "",
                    label: (label || el.placeholder || el.name || el.id || "").slice(0, 120),
                    placeholder: el.placeholder || "",
                    value: type === "password" ? "" : (el.value || ""),
                    required: !!el.required,
                });
            }

            return {
                url: window.location.href,
                title: document.title,
                alertas,
                campos,
                texto: (document.body?.innerText || "").slice(0, 1800),
            };
        }"""
    )


def _extraer_enlace_validacion_td(
    cuerpo: str,
    claves_requeridas: Optional[tuple] = None,
    dominios_permitidos: Optional[tuple] = None,
) -> Optional[str]:
    """Extrae el enlace de verificación o creación/recuperación de contraseña del portal permitido."""
    texto = html.unescape(cuerpo or "")
    hrefs = re.findall(r"""href=["'](https?://[^"']+)["']""", texto, flags=re.IGNORECASE)
    sueltas = re.findall(r"https?://[^\s\"'<>()]+", texto)
    urls = hrefs + sueltas

    prioritarias: List[str] = []
    ignorar = (
        ".png", ".jpg", ".jpeg", ".gif", ".css", ".js", ".svg",
        "unsubscribe", "desuscribir", "privacidad", "terminos", "empleos-diarios", "alerta",
    )
    claves_alta = claves_requeridas or (
        "recuperar", "restablecer", "reset", "contrasena", "password",
        "confirm", "verif", "valid", "activ", "token",
    )
    dominios = tuple(d.lower().strip() for d in (dominios_permitidos or ("trabajosdiarios.com",)) if str(d).strip())

    for u in urls:
        u_clean = u.rstrip(".,;:!?")
        low = u_clean.lower()
        if not any(dom in low for dom in dominios) or any(ext in low for ext in ignorar):
            continue
        if low.rstrip("/") in (
            f"{TRABAJOSDIARIOS_BASE}",
            f"{TRABAJOSDIARIOS_BASE}/candidatos",
            "https://chiripas.com",
            "https://chiripas.com/empleos",
            "https://chiripas.com/inicio-candidatos",
            "https://chiripas.com/registro-candidatos",
            "https://do.computrabajo.com",
            "https://candidato.do.computrabajo.com",
        ):
            continue
        if any(k in low for k in claves_alta):
            prioritarias.append(u_clean)

    return prioritarias[0] if prioritarias else None


def _extraer_html_gmail_raw(gmail, message_id: str) -> str:
    """Obtiene el contenido HTML/texto crudo de Gmail para conservar los atributos href."""
    raw = gmail._request("GET", f"/messages/{message_id}", params={"format": "full"})
    partes: List[str] = []

    def _walk(node: Dict[str, Any]):
        mime = (node.get("mimeType") or "").lower()
        data = (node.get("body") or {}).get("data")
        if data and mime in ("text/html", "text/plain"):
            pad = "=" * (-len(data) % 4)
            try:
                partes.append(base64.urlsafe_b64decode(data + pad).decode("utf-8", errors="ignore"))
            except Exception:
                pass
        for sub in node.get("parts") or []:
            _walk(sub)

    _walk(raw.get("payload") or {})
    return "\n".join(partes)


def _crear_cliente_gmail_oauth(
    email_esperado: str,
    remitentes_permitidos: Optional[tuple] = None,
):
    """Inicializa el cliente Gmail OAuth usando el token por usuario para `email_esperado`."""
    qdrant_dir = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
    if os.path.isdir(qdrant_dir) and qdrant_dir not in sys.path:
        sys.path.insert(0, qdrant_dir)

    try:
        import correos_pruebas as cp
    except Exception as e:
        print(f"⚠ No se pudo importar correos_pruebas.py ({e}).")
        return None, None

    token_path = resolver_token_oauth_correo(email_esperado)
    if not token_path:
        print(f"⚠ No hay token OAuth guardado para {email_esperado}.")
        return None, None

    oauth = cp.GmailOAuthClient(token_path=token_path)
    if not oauth.tiene_token_guardado():
        print(f"⚠ No hay credenciales OAuth válidas en {token_path}.")
        return None, None

    remitentes = list(remitentes_permitidos or ("trabajosdiarios.com", "mt.gob.do"))
    politica = cp.PoliticaAccesoCorreos(
        remitentes_lectura_permitidos=remitentes,
        destinatarios_envio_permitidos=[],
    )
    gmail = cp.GmailAPIClient(oauth, politica=politica)
    perfil = gmail.obtener_perfil()
    correo_oauth = (perfil.get("emailAddress") or "").strip().lower()
    if correo_oauth and email_esperado and correo_oauth != email_esperado.strip().lower():
        print(f"ℹ Aviso: Gmail OAuth en {token_path} pertenece a {correo_oauth}, distinto a {email_esperado}.")
        return None, None
    return oauth, gmail


def buscar_enlace_validacion_gmail_oauth(
    email_esperado: str,
    intentos: int = 8,
    espera_seg: int = 5,
    ids_previos: Optional[set] = None,
    claves_requeridas: Optional[tuple] = None,
    remitentes_permitidos: Optional[tuple] = None,
    query_gmail: str = "in:anywhere trabajosdiarios",
) -> Optional[str]:
    """
    Consulta Gmail vía OAuth 2.0 (por token del usuario, incluyendo Spam vía `in:anywhere`)
    buscando el enlace de validación o restablecimiento enviado por el portal autorizado.
    """
    try:
        _, gmail = _crear_cliente_gmail_oauth(
            email_esperado,
            remitentes_permitidos=remitentes_permitidos,
        )
        if not gmail:
            return None

        vistos = set(ids_previos or set())
        for intento in range(1, intentos + 1):
            print(f"📧 Consultando Gmail OAuth ({intento}/{intentos}) para enlace de activación...")
            mensajes = gmail.listar_correos(query=query_gmail, limite=8)
            for m in mensajes:
                mid = m.get("id")
                if not mid or mid in vistos:
                    continue
                try:
                    completo = gmail.leer_correo(mid)
                except Exception as err_pol:
                    # Respetar política de acceso si un mensaje no corresponde al remitente autorizado
                    vistos.add(mid)
                    print(f"ℹ Mensaje {mid} omitido por política de seguridad: {err_pol}")
                    continue

                enlace = _extraer_enlace_validacion_gmail_msg(
                    completo,
                    claves_requeridas=claves_requeridas,
                    dominios_permitidos=remitentes_permitidos,
                )
                if not enlace:
                    html_raw = _extraer_html_gmail_raw(gmail, mid)
                    enlace = _extraer_enlace_validacion_td(
                        html_raw,
                        claves_requeridas=claves_requeridas,
                        dominios_permitidos=remitentes_permitidos,
                    )
                if enlace:
                    return enlace
                vistos.add(mid)
            if intento < intentos:
                time.sleep(espera_seg)
    except Exception as e:
        print(f"⚠ Error consultando Gmail OAuth para validar correo: {e}")
    return None


def _extraer_enlace_validacion_gmail_msg(
    msg: Dict[str, Any],
    claves_requeridas: Optional[tuple] = None,
    dominios_permitidos: Optional[tuple] = None,
) -> Optional[str]:
    cuerpo = msg.get("cuerpo") or ""
    return _extraer_enlace_validacion_td(
        cuerpo,
        claves_requeridas=claves_requeridas,
        dominios_permitidos=dominios_permitidos,
    )


def obtener_ids_previos_td_oauth(
    email_esperado: str,
    remitentes_permitidos: Optional[tuple] = None,
    query_gmail: str = "in:anywhere trabajosdiarios",
) -> set:
    """Captura IDs actuales de correos del portal permitido (incluyendo Spam) para distinguir el recién enviado."""
    try:
        _, gmail = _crear_cliente_gmail_oauth(
            email_esperado,
            remitentes_permitidos=remitentes_permitidos,
        )
        if not gmail:
            return set()
        return {m["id"] for m in gmail.listar_correos(query=query_gmail, limite=8) if m.get("id")}
    except Exception:
        return set()


async def lanzar_chromium_seguro(pw_ctx, headless: bool = True, **extra_kwargs):
    """Lanza Chromium de Playwright o recurre a Chrome/Chromium del sistema si falta `ms-playwright`."""
    try:
        return await pw_ctx.chromium.launch(headless=headless, **extra_kwargs)
    except Exception as first_exc:
        candidatos: List[Dict[str, Any]] = [
            {"channel": "chrome"},
            {"channel": "chromium"},
        ]
        vistos = set()
        for bin_name in ("google-chrome", "chromium", "chromium-browser"):
            resolved = shutil.which(bin_name)
            if resolved and resolved not in vistos:
                vistos.add(resolved)
                candidatos.append({"executable_path": resolved})
        for path in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
            if os.path.exists(path) and path not in vistos:
                vistos.add(path)
                candidatos.append({"executable_path": path})

        last_exc = first_exc
        for opts in candidatos:
            try:
                return await pw_ctx.chromium.launch(headless=headless, **extra_kwargs, **opts)
            except Exception as exc:
                last_exc = exc
        raise last_exc


async def _capturar(page, nombre_archivo: str, reporte: Dict[str, Any]) -> str:
    os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
    ruta = os.path.join(SCREENSHOTS_DIR, nombre_archivo)
    await page.screenshot(path=ruta, full_page=False)
    reporte["capturas"].append(ruta)
    return ruta


async def _guardar_storage_state(context, storage_state_path: str):
    os.makedirs(os.path.dirname(os.path.abspath(storage_state_path)), exist_ok=True)
    try:
        await context.storage_state(path=storage_state_path, indexed_db=True, credentials=True)
    except TypeError:
        await context.storage_state(path=storage_state_path)
    try:
        os.chmod(storage_state_path, 0o600)
    except Exception:
        pass


def _guardar_estado_plataforma_mongodb(
    usuario_id: str,
    plataforma: str,
    reporte: Dict[str, Any],
    email: str,
    base_url: str,
    storage_state_path: str,
    clave_usada: Optional[str] = None,
    nombre_portal: str = "TrabajosDiarios",
) -> Optional[Dict[str, Any]]:
    """Persiste en MongoDB `Usuarios_App.Usuarios.plataformas_cuentas` el estado real, portal y clave."""
    uid = (usuario_id or "").strip()
    if not uid or uid == "default_user":
        return None
    qdrant_dir = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
    if os.path.isdir(qdrant_dir) and qdrant_dir not in sys.path:
        sys.path.insert(0, qdrant_dir)
    try:
        from usuarios_db import db_guardar_estado_plataforma
        estado = reporte.get("estado") or ""
        registrada = bool(
            reporte.get("ya_registrado")
            or reporte.get("cuenta_creada")
            or reporte.get("correo_validado")
            or estado in (
                "cuenta_existente_reutilizada",
                "cuenta_existente_autenticada",
                "ya_registrado_y_autenticado",
                "cuenta_creada_y_verificada",
                "registrado_y_verificado",
                "pendiente_validacion_correo",
                "cuenta_existente_detectada_en_registro",
                "cuenta_existente_requiere_clave",
            )
        )
        data_mongo: Dict[str, Any] = {
            "plataforma": plataforma,
            "nombre_portal": nombre_portal,
            "base_url": base_url,
            "registrada": registrada,
            "sesion_activa": bool(reporte.get("correo_validado")),
            "cuenta_existia": bool(reporte.get("ya_registrado")),
            "cuenta_creada": bool(reporte.get("cuenta_creada")),
            "reutilizo_estado_guardado": bool(reporte.get("reutilizo_estado_guardado")),
            "correo_usado": (email or "").strip().lower(),
            "correo_validado": bool(reporte.get("correo_validado")),
            "perfil_plataforma_completo": bool(
                reporte.get("perfil_plataforma_completo")
                if "perfil_plataforma_completo" in reporte
                else (reporte.get("correo_validado") and estado != "perfil_plataforma_pendiente")
            ),
            "candidato": reporte.get("candidato") or "",
            "estado": estado,
            "detalle": reporte.get("detalle") or "",
            "storage_state_path": storage_state_path,
            "verificada_en": datetime.now(timezone.utc).isoformat(),
        }
        # Guardar la clave dentro del usuario en Mongo cuando se creó la cuenta o se validó/estableció acceso
        if clave_usada and (reporte.get("cuenta_creada") or reporte.get("correo_validado")):
            data_mongo["clave"] = clave_usada
        return db_guardar_estado_plataforma(
            usuario_id=uid,
            plataforma=plataforma,
            estado_data=data_mongo,
        )
    except Exception as e:
        print(f"ℹ No se pudo guardar el estado de plataforma en MongoDB: {e}")
        return None


def _analizar_texto_pagina(snap: Dict[str, Any]) -> Tuple[str, str]:
    alertas = " | ".join(snap.get("alertas", []))
    texto_low = f"{alertas} {snap.get('texto', '')}".lower()
    return alertas, texto_low


async def _intentar_login_candidato(
    page,
    base_url: str,
    email: str,
    password: str,
    reporte: Dict[str, Any],
    capturar_nombre: Optional[str] = "02b_login_candidato.png",
) -> Tuple[Optional[str], Dict[str, Any], str, str]:
    """Abre `/candidatos` e intenta autenticar con correo y contraseña."""
    await page.goto(f"{base_url}/candidatos", wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1200)

    bloqueo = await detectar_bloqueo_antibot(page)
    if bloqueo:
        return bloqueo, {}, "", ""

    if await page.locator("#email:visible").count() > 0 and await page.locator("#password:visible").count() > 0:
        await page.locator("#email:visible").fill(email)
        await page.locator("#password:visible").fill(password)
        if await page.locator("#recordar").count() > 0:
            await page.locator("#recordar").check()
        if capturar_nombre:
            await _capturar(page, capturar_nombre, reporte)
        await page.locator("form button[type='submit']:visible").first.click()
        await page.wait_for_timeout(2500)

    snap = await inspeccionar_dom_pagina(page)
    alertas, texto_low = _analizar_texto_pagina(snap)
    return None, snap, alertas, texto_low


async def _ejecutar_recuperacion_contrasena_oauth(
    page,
    base_url: str,
    email: str,
    password: str,
    reporte: Dict[str, Any],
) -> Optional[str]:
    """Solicita restablecimiento en `/candidatos/recuperar-contrasena` y fija la nueva clave vía Gmail OAuth."""
    ids_ahora = obtener_ids_previos_td_oauth(email)
    await page.goto(f"{base_url}/candidatos/recuperar-contrasena", wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1200)

    bloqueo = await detectar_bloqueo_antibot(page)
    if bloqueo:
        return bloqueo

    if await page.locator("#email:visible").count() == 0:
        return None

    await page.locator("#email:visible").fill(email)
    await page.locator("form button[type='submit']:visible").first.click()
    await page.wait_for_timeout(2500)
    await _capturar(page, "03b_reg_recuperacion_enviada.png", reporte)
    reporte["pasos"].append(f"Solicitud de creación/recuperación enviada -> {page.url}")

    enlace_pw = buscar_enlace_validacion_gmail_oauth(
        email_esperado=email,
        intentos=8,
        espera_seg=5,
        ids_previos=ids_ahora,
        claves_requeridas=("restablecer-contrasena", "recuperar", "reset"),
    )
    if not enlace_pw:
        enlace_pw = buscar_enlace_validacion_gmail_oauth(
            email_esperado=email,
            intentos=1,
            espera_seg=1,
            ids_previos=set(),
            claves_requeridas=("restablecer-contrasena", "recuperar", "reset"),
        )
    if not enlace_pw:
        print("⚠ No llegó el correo de creación de contraseña dentro del tiempo de espera.")
        reporte["pasos"].append("No se encontró enlace de creación/recuperación en Gmail OAuth.")
        return None

    print(f"🔗 Abriendo enlace de recuperación/creación de contraseña OAuth: {enlace_pw}")
    await page.goto(enlace_pw, wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1500)

    bloqueo = await detectar_bloqueo_antibot(page)
    if bloqueo:
        return bloqueo

    email_rec = page.locator("input[name='email']:visible, #email:visible")
    if await email_rec.count() > 0:
        if not (await email_rec.first.input_value()).strip():
            await email_rec.first.fill(email)

    pass_inputs = page.locator("input[type='password']:visible")
    num_pw = await pass_inputs.count()
    for i in range(num_pw):
        await pass_inputs.nth(i).fill(password)

    await _capturar(page, "04_reg_crear_contrasena_form.png", reporte)
    if num_pw > 0:
        await page.locator("form button[type='submit']:visible").first.click()
        await page.wait_for_timeout(2500)
        await _capturar(page, "04b_reg_contrasena_creada.png", reporte)
        reporte["pasos"].append(f"Contraseña establecida -> {page.url}")
    return None


PALABRAS_VALIDAR_CORREO = (
    "debes validar tu correo",
    "validar tu dirección de correo",
    "es necesario validar tu dirección de correo",
    "para validar tu cuenta",
    "validar tu cuenta",
    "luego de haber validado tu correo",
    "te hemos enviado un correo",
    "verifica tu correo",
    "solicitar un nuevo correo de verificación",
    "solicitar un nuevo correo",
    "aún no has validado",
    "pendiente de validación",
)
PALABRAS_VALIDADO_OK = (
    "tu correo ha sido validado",
    "tu cuenta ha sido validada",
    "cuenta validada con éxito",
    "correo validado con éxito",
    "validación exitosa",
    "ya está validado",
)


def texto_requiere_validacion_correo(texto: str) -> bool:
    """Devuelve True si el texto de la página exige validar el correo antes de continuar."""
    txt = (texto or "").lower()
    if any(ok_p in txt for ok_p in PALABRAS_VALIDADO_OK):
        return False
    return any(k in txt for k in PALABRAS_VALIDAR_CORREO)


def _quitar_acentos(texto: str) -> str:
    import unicodedata
    return "".join(
        c for c in unicodedata.normalize("NFD", str(texto or ""))
        if unicodedata.category(c) != "Mn"
    ).strip().lower()


def _normalizar_genero_portal(valor: Any) -> str:
    low = _quitar_acentos(str(valor or ""))
    if low in ("masculino", "m", "hombre", "male"):
        return "Masculino"
    if low in ("femenino", "f", "mujer", "female"):
        return "Femenino"
    return ""


def _parsear_fecha_nacimiento_portal(valor: Any) -> Tuple[str, str, str]:
    """Convierte `YYYY-MM-DD` o `DD/MM/YYYY` a `(dia, mes, anio)` sin ceros iniciales."""
    raw = str(valor or "").strip()
    if not raw:
        return "", "", ""
    m_iso = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", raw)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
    else:
        m_es = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", raw)
        if not m_es:
            return "", "", ""
        d, m, y = int(m_es.group(1)), int(m_es.group(2)), int(m_es.group(3))

    if not (1 <= d <= 31 and 1 <= m <= 12 and 1950 <= y <= 2012):
        return "", "", ""
    return str(d), str(m), str(y)


def _sugerir_ubicacion_y_categorias_portal(
    perfil: Dict[str, Any],
    usuario_doc: Optional[Dict[str, Any]],
    opciones_dept: List[Dict[str, str]],
    categorias_disp: List[Dict[str, str]],
) -> Tuple[str, str, List[Dict[str, str]]]:
    """
    Elige provincia (`departamento_id`), ciudad y hasta 2 categorías de interés priorizando los datos
    ingresados por el usuario y usando Ollama local / reglas del CV únicamente para campos faltantes.
    """
    prov_usr = ((usuario_doc or {}).get("provincia") or perfil.get("provincia") or "").strip()
    ciudad_usr = ((usuario_doc or {}).get("ciudad") or perfil.get("ciudad") or "").strip()
    ubic_cv = (perfil.get("ubicacion") or "").strip()
    ubic_combinada = " ".join(x for x in (prov_usr, ciudad_usr, ubic_cv) if x).strip()

    dept_elegido = ""
    dept_por_usuario = False
    prov_norm = _quitar_acentos(prov_usr)
    if prov_norm:
        for op in opciones_dept:
            val, txt = str(op.get("v") or ""), str(op.get("t") or "")
            txt_norm = _quitar_acentos(txt)
            if val and txt_norm and (txt_norm == prov_norm or prov_norm in txt_norm or txt_norm in prov_norm):
                dept_elegido = val
                dept_por_usuario = True
                break

    ubic_norm = _quitar_acentos(ubic_combinada)
    if not dept_elegido:
        for op in opciones_dept:
            val, txt = str(op.get("v") or ""), str(op.get("t") or "")
            if not val:
                continue
            if _quitar_acentos(txt) and _quitar_acentos(txt) in ubic_norm:
                dept_elegido = val
                break
    if not dept_elegido and "santo domingo" in ubic_norm:
        dept_elegido = next((o["v"] for o in opciones_dept if "santo domingo" in _quitar_acentos(o["t"])), "")
    if not dept_elegido:
        dept_elegido = next((o["v"] for o in opciones_dept if o.get("v") == "556"), "") or next(
            (o["v"] for o in opciones_dept if o.get("v")), ""
        )

    ciudad_elegida = ciudad_usr
    if not ciudad_elegida and ubic_cv:
        primera_parte = ubic_cv.split(",")[0].strip()
        if primera_parte and _quitar_acentos(primera_parte) not in ("republica dominicana", "dominican republic"):
            ciudad_elegida = primera_parte
    if not ciudad_elegida:
        dept_label = next((o["t"] for o in opciones_dept if o.get("v") == dept_elegido), "Santo Domingo")
        ciudad_elegida = dept_label

    valid_cat_ids = {str(c.get("value")): c for c in categorias_disp if c.get("value")}
    cats_raw_usr = (usuario_doc or {}).get("categorias_interes") or perfil.get("categorias_interes") or []
    cat_ids_usuario: List[str] = []
    if isinstance(cats_raw_usr, list):
        for raw_cat in cats_raw_usr:
            raw_str = str(raw_cat or "").strip()
            if not raw_str:
                continue
            raw_norm = _quitar_acentos(raw_str)
            cid_match = None
            if raw_str in valid_cat_ids:
                cid_match = raw_str
            else:
                for c in categorias_disp:
                    lbl_norm = _quitar_acentos(str(c.get("label") or ""))
                    if lbl_norm == raw_norm:
                        cid_match = str(c["value"])
                        break
                if not cid_match:
                    for c in categorias_disp:
                        lbl_norm = _quitar_acentos(str(c.get("label") or ""))
                        if raw_norm and (raw_norm in lbl_norm or lbl_norm in raw_norm):
                            cid_match = str(c["value"])
                            break
            if cid_match and cid_match not in cat_ids_usuario:
                cat_ids_usuario.append(cid_match)
                if len(cat_ids_usuario) >= 2:
                    break

    perfil_txt = _quitar_acentos(
        " ".join([
            str(perfil.get("titulo_profesional") or ""),
            str(perfil.get("resumen") or ""),
            " ".join(str(h) for h in (perfil.get("habilidades") or [])),
        ])
    )
    reglas_cat = [
        (("python", "java", "react", "programador", "desarrollador", "software", "sistemas", "soporte tecnico", "informatica", "tecnologia", "ti", "redes"), "1"),
        (("atencion al cliente", "call center", "servicio al cliente", "recepcion", "soporte"), "26"),
        (("venta", "ventas", "comercial", "mercadeo", "marketing"), "5"),
        (("administracion", "oficina", "asistente", "secretaria", "facturacion"), "10"),
        (("contabilidad", "contador", "auditoria", "finanzas"), "14"),
        (("ingenieria", "calidad", "qa", "industrial"), "4"),
        (("almacen", "bodega", "logistica", "inventario"), "25"),
        (("chofer", "conductor", "transporte", "carga", "delivery"), "28"),
        (("electric", "electronica"), "3"),
        (("mecanica", "mantenimiento"), "8"),
        (("recursos humanos", "reclutamiento"), "7"),
    ]
    cat_ids_fallback: List[str] = list(cat_ids_usuario)
    if not cat_ids_fallback:
        for kws, cid in reglas_cat:
            if cid in valid_cat_ids and cid not in cat_ids_fallback and any(kw in perfil_txt for kw in kws):
                cat_ids_fallback.append(cid)
                if len(cat_ids_fallback) >= 2:
                    break
    if not cat_ids_fallback and categorias_disp:
        first_cid = next((c["value"] for c in categorias_disp if c.get("value") == "1"), categorias_disp[0]["value"])
        cat_ids_fallback.append(str(first_cid))

    if not (dept_por_usuario and ciudad_usr and cat_ids_usuario):
        try:
            from deepseek_client import deepseek_json_sync

            prompt = {
                "ubicacion_usuario": ubic_combinada,
                "titulo_cv": perfil.get("titulo_profesional") or "",
                "habilidades_cv": perfil.get("habilidades") or [],
                "provincias": [{"id": o["v"], "nombre": o["t"]} for o in opciones_dept if o.get("v")],
                "categorias": [{"id": c["value"], "nombre": c["label"]} for c in categorias_disp],
            }
            parsed = deepseek_json_sync(
                "Eres un asistente que completa perfiles de candidatos en República Dominicana. "
                "Elige la provincia exacta ('departamento_id'), la ciudad ('ciudad') y 1 o 2 categorías ('categoria_ids') "
                "más acordes al CV usando ÚNICAMENTE los IDs listados. "
                "Responde SOLO JSON: {\"departamento_id\": \"...\", \"ciudad\": \"...\", \"categoria_ids\": [\"...\"]}.",
                json.dumps(prompt, ensure_ascii=False),
                timeout=20.0,
                temperature=0.1,
            )
            if parsed:
                valid_depts = {o["v"] for o in opciones_dept if o.get("v")}
                if not dept_por_usuario and str(parsed.get("departamento_id") or "") in valid_depts:
                    dept_elegido = str(parsed["departamento_id"])
                if not ciudad_usr and str(parsed.get("ciudad") or "").strip():
                    ciudad_elegida = str(parsed["ciudad"]).strip()
                ia_cats = [str(x) for x in (parsed.get("categoria_ids") or []) if str(x) in valid_cat_ids][:2]
                if not cat_ids_usuario and ia_cats:
                    cat_ids_fallback = ia_cats
        except Exception:
            pass

    cats_elegidas = [valid_cat_ids[cid] for cid in cat_ids_fallback[:2] if cid in valid_cat_ids]
    return dept_elegido, ciudad_elegida, cats_elegidas


async def _detectar_confirmar_perfil(page) -> bool:
    """Devuelve True si el portal está exigiendo completar el perfil inicial de candidato."""
    if "/confirmar/perfil" in page.url:
        return True
    return await page.locator("#CProfileForm:visible, #guardar_btn:visible").count() > 0


async def completar_perfil_confirmacion_plataforma(
    page,
    perfil: Dict[str, Any],
    usuario_doc: Optional[Dict[str, Any]],
    reporte: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Completa el formulario obligatorio post-registro (`/candidatos/confirmar/perfil`):
    Nombres, Apellidos, Género, Fecha de Nacimiento, Provincia, Ciudad y hasta 2 Categorías.
    """
    genero_val = _normalizar_genero_portal((usuario_doc or {}).get("genero") or perfil.get("genero"))
    dia, mes, anio = _parsear_fecha_nacimiento_portal(
        (usuario_doc or {}).get("fecha_nacimiento") or perfil.get("fecha_nacimiento")
    )

    faltantes: List[str] = []
    if not genero_val:
        faltantes.append("genero")
    if not (dia and mes and anio):
        faltantes.append("fecha_nacimiento")
    if faltantes:
        return {
            "completado": False,
            "motivo": "faltan_datos_usuario",
            "faltantes": faltantes,
            "detalle": (
                "El portal TrabajosDiarios solicita completar tu Género y Fecha de Nacimiento "
                "para activar tu perfil de candidato."
            ),
        }

    meta = await page.evaluate(
        r"""() => {
            const deptSel = document.getElementById("departamento_id");
            const opciones_dept = deptSel
                ? Array.from(deptSel.options).map(o => ({ v: o.value, t: (o.text || "").trim() }))
                : [];
            let categorias = [];
            for (const s of document.querySelectorAll("script")) {
                const txt = s.innerText || "";
                const m = txt.match(/const\s+categoriasDisponibles\s*=\s*(\[[\s\S]*?\]);/);
                if (m) {
                    try { categorias = JSON.parse(m[1]); break; } catch (e) {}
                }
            }
            const catInputsCount = document.querySelectorAll("#categoria_inputs input[name='categorias[]']").length;
            return { opciones_dept, categorias, catInputsCount };
        }"""
    )

    opciones_dept = meta.get("opciones_dept") or []
    categorias_disp = meta.get("categorias") or []
    dept_id, ciudad_val, cats_elegidas = _sugerir_ubicacion_y_categorias_portal(
        perfil, usuario_doc, opciones_dept, categorias_disp
    )

    if await page.locator("#nombres:visible").count() > 0 and not (await page.locator("#nombres").input_value()).strip():
        await page.locator("#nombres").fill(perfil.get("nombres") or "Candidato")
    if await page.locator("#apellidos:visible").count() > 0 and not (await page.locator("#apellidos").input_value()).strip():
        await page.locator("#apellidos").fill(perfil.get("apellidos") or "Principal")

    if await page.locator("#genero:visible").count() > 0:
        await page.locator("#genero").select_option(value=genero_val)

    if await page.locator("#fecha_nacimiento_anio:visible").count() > 0:
        await page.locator("#fecha_nacimiento_anio").select_option(value=anio)
        await page.locator("#fecha_nacimiento_mes").select_option(value=mes)
        await page.locator("#fecha_nacimiento_dia").select_option(value=dia)
        await page.evaluate(
            """() => {
                if (window.jQuery) {
                    window.jQuery('#fecha_nacimiento_mes').trigger('change');
                    window.jQuery('#fecha_nacimiento_dia').trigger('change');
                }
                const hid = document.getElementById('fecha_nacimiento');
                if (hid && !hid.value) {
                    const d = ('0' + (document.getElementById('fecha_nacimiento_dia')?.value || '')).slice(-2);
                    const m = ('0' + (document.getElementById('fecha_nacimiento_mes')?.value || '')).slice(-2);
                    const y = document.getElementById('fecha_nacimiento_anio')?.value || '';
                    if (d && m && y) hid.value = d + '/' + m + '/' + y;
                }
            }"""
        )

    if dept_id and await page.locator("#departamento_id:visible").count() > 0:
        await page.locator("#departamento_id").select_option(value=dept_id)
        await page.wait_for_timeout(350)

    if ciudad_val and await page.locator("#ciudad:visible").count() > 0:
        ciudad_loc = page.locator("#ciudad")
        await ciudad_loc.click()
        await ciudad_loc.fill("")
        await ciudad_loc.type(ciudad_val[:30], delay=35)
        await page.wait_for_timeout(950)
        sug_ciudad = page.locator("ul.ui-autocomplete:visible li.ui-menu-item").first
        if await sug_ciudad.count() > 0:
            await sug_ciudad.click()
        elif not (await ciudad_loc.input_value()).strip():
            await ciudad_loc.fill(ciudad_val)

    if int(meta.get("catInputsCount") or 0) == 0 and await page.locator("#categoria_selector:visible").count() > 0:
        cat_sel = page.locator("#categoria_selector")
        for cat in cats_elegidas[:2]:
            lbl = str(cat.get("label") or "")
            termino = lbl.split("/")[0].strip() or lbl
            await cat_sel.click()
            await cat_sel.fill("")
            await cat_sel.type(termino, delay=30)
            await page.wait_for_timeout(450)
            menu_item = page.locator("ul.ui-autocomplete:visible li.ui-menu-item").filter(has_text=termino).first
            if await menu_item.count() > 0:
                await menu_item.click()
                await page.wait_for_timeout(200)
            else:
                menu_any = page.locator("ul.ui-autocomplete:visible li.ui-menu-item").first
                if await menu_any.count() > 0:
                    await menu_any.click()
                    await page.wait_for_timeout(200)

    # jQuery Validate exige `pretension_salarial` como entero positivo (>= 1) aunque no tenga asterisco visual
    if await page.locator("#pretension_salarial:visible").count() > 0:
        sal_loc = page.locator("#pretension_salarial")
        if not (await sal_loc.input_value()).strip():
            sal_raw = (usuario_doc or {}).get("pretension_salarial") or perfil.get("pretension_salarial") or ""
            sal_digits = re.sub(r"\D+", "", str(sal_raw))
            if not sal_digits or int(sal_digits) < 1:
                sal_digits = "30000"
            await sal_loc.fill(sal_digits[:9])

    await _capturar(page, "04c_perfil_confirmacion_lleno.png", reporte)
    reporte["pasos"].append(
        f"Formulario /confirmar/perfil rellenado (genero={genero_val}, dept={dept_id}, ciudad={ciudad_val}, categorias={[c.get('label') for c in cats_elegidas]})"
    )

    submit_btn = page.locator("#guardar_btn:visible, button:has-text('Guardar Información'):visible").first
    if await submit_btn.count() > 0:
        await submit_btn.click()
        await page.wait_for_timeout(2800)

    await _capturar(page, "04d_perfil_confirmacion_guardado.png", reporte)

    if not await _detectar_confirmar_perfil(page):
        reporte["pasos"].append(f"Perfil de plataforma completado -> {page.url}")
        return {"completado": True, "url_final": page.url}

    err_txt = await page.evaluate(
        """() => Array.from(document.querySelectorAll('.texto_rojo, .error, .invalid-feedback, .alert-danger'))
            .map(e => {
                const txt = (e.innerText || '').trim();
                if (!txt) return '';
                const campo = e.getAttribute('for') || e.id || '';
                return campo ? `[${campo}] ${txt}` : txt;
            }).filter(Boolean).join(' | ')"""
    )
    return {
        "completado": False,
        "motivo": "validacion_perfil",
        "detalle": err_txt or "El formulario /confirmar/perfil permaneció visible tras pulsar Guardar Información.",
    }


async def _finalizar_sesion_y_perfil(
    context,
    page,
    perfil: Dict[str, Any],
    usuario_doc: Optional[Dict[str, Any]],
    reporte: Dict[str, Any],
    uid: str,
    email_objetivo: str,
    base_url: str,
    state_path_final: str,
    password_final: str,
    estado_exito: str,
    snap_actual: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Completa `/confirmar/perfil` si aparece, guarda storage_state y persiste en MongoDB."""
    if await _detectar_confirmar_perfil(page):
        res_prof = await completar_perfil_confirmacion_plataforma(page, perfil, usuario_doc, reporte)
        snap_actual = await inspeccionar_dom_pagina(page)
        if not res_prof.get("completado"):
            reporte["correo_validado"] = True
            reporte["perfil_plataforma_completo"] = False
            reporte["faltantes"] = res_prof.get("faltantes") or []
            reporte["estado"] = (
                "perfil_plataforma_pendiente"
                if res_prof.get("motivo") == "faltan_datos_usuario"
                else "perfil_plataforma_error"
            )
            reporte["detalle"] = res_prof.get("detalle") or ""
            await _capturar(page, "05_reg_perfil_pendiente.png", reporte)
            await _guardar_storage_state(context, state_path_final)
            reporte["url_final"] = page.url
            reporte["campos_visibles_actuales"] = snap_actual.get("campos", [])
            _guardar_estado_plataforma_mongodb(
                uid, "trabajosdiarios", reporte, email_objetivo, base_url, state_path_final, clave_usada=password_final
            )
            return reporte
        reporte["reutilizo_estado_guardado"] = False

    reporte["correo_validado"] = True
    reporte["perfil_plataforma_completo"] = True
    reporte["estado"] = estado_exito
    await _capturar(page, "05_reg_panel_autenticado.png", reporte)
    await _guardar_storage_state(context, state_path_final)
    reporte["url_final"] = page.url
    reporte["campos_visibles_actuales"] = (snap_actual or {}).get("campos", [])
    _guardar_estado_plataforma_mongodb(
        uid,
        "trabajosdiarios",
        reporte,
        email_objetivo,
        base_url,
        state_path_final,
        clave_usada=password_final,
    )
    return reporte


def _es_estado_autenticado(en_formulario_login: bool, hay_error_login: bool, necesita_validar: bool, url_actual: str) -> bool:
    return (
        not en_formulario_login
        and not hay_error_login
        and not necesita_validar
        and "/recuperar-contrasena" not in url_actual
        and "/candidatos/registro" not in url_actual
    )


async def _abrir_y_confirmar_enlace_validacion(page, enlace: str, reporte: Dict[str, Any]) -> Dict[str, Any]:
    """Abre el enlace de confirmación OAuth y pulsa el botón 'Activar mi cuenta' si la página lo solicita."""
    print(f"🔗 Abriendo enlace de validación OAuth: {enlace}")
    await page.goto(enlace, wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1800)
    reporte["pasos"].append(f"Enlace OAuth abierto -> {page.url}")
    await _capturar(page, "04_reg_validacion_oauth.png", reporte)

    btn_activar = page.locator(
        "button:has-text('Activar mi cuenta'):visible, "
        "a:has-text('Activar mi cuenta'):visible, "
        "button:has-text('Confirmar registro'):visible, "
        "a:has-text('Confirmar registro'):visible, "
        "input[type='submit'][value*='Activar' i]:visible"
    ).first
    if await btn_activar.count() > 0:
        print("👆 Pulsando botón 'Activar mi cuenta' en página de confirmación...")
        await btn_activar.click()
        await page.wait_for_timeout(2500)
        reporte["pasos"].append(f"Botón 'Activar mi cuenta' pulsado -> {page.url}")
        await _capturar(page, "04b_cuenta_activada_oauth.png", reporte)

    return await inspeccionar_dom_pagina(page)


async def registrar_o_autenticar_usuario(
    email: Optional[str] = None,
    password: Optional[str] = None,
    headless: bool = False,
    storage_state_path: Optional[str] = None,
    usuario_id: str = "default_user",
    usuario_doc: Optional[Dict[str, Any]] = None,
    base_url: str = TRABAJOSDIARIOS_BASE,
    plataforma: str = "trabajosdiarios",
    solo_validar_formulario: bool = False,
    context_externo: Any = None,
    page_externa: Any = None,
) -> Dict[str, Any]:
    """
    Verifica primero si `correo_vacantes` ya tiene cuenta en la plataforma (vía estado guardado en MongoDB,
    sesión o inicio de sesión). Si no tiene cuenta, registra una con los datos reales del usuario,
    autovalida vía su Gmail OAuth si aplica y persiste el estado en MongoDB para futuras postulaciones.
    """
    plat_norm = (plataforma or "trabajosdiarios").strip().lower()
    if plat_norm == "empleateya" or "empleateya.mt.gob.do" in str(base_url or "").lower():
        from empleateya_automation import asegurar_cuenta_y_sesion_empleateya

        return await asegurar_cuenta_y_sesion_empleateya(
            email=email,
            password=password,
            headless=headless,
            storage_state_path=storage_state_path,
            usuario_id=usuario_id,
            usuario_doc=usuario_doc,
            solo_validar_formulario=solo_validar_formulario,
        )
    if plat_norm == "chiripas" or "chiripas.com" in str(base_url or "").lower():
        from chiripas_automation import asegurar_cuenta_y_sesion_chiripas

        return await asegurar_cuenta_y_sesion_chiripas(
            email=email,
            password=password,
            headless=headless,
            storage_state_path=storage_state_path,
            usuario_id=usuario_id,
            usuario_doc=usuario_doc,
            solo_validar_formulario=solo_validar_formulario,
        )
    if plat_norm == "computrabajo" or "computrabajo.com" in str(base_url or "").lower():
        from computrabajo_automation import asegurar_cuenta_y_sesion_computrabajo

        return await asegurar_cuenta_y_sesion_computrabajo(
            email=email,
            password=password,
            headless=headless,
            storage_state_path=storage_state_path,
            usuario_id=usuario_id,
            usuario_doc=usuario_doc,
            solo_validar_formulario=solo_validar_formulario,
        )
    if plat_norm == "aldaba" or "aldaba.com" in str(base_url or "").lower():
        from aldaba_automation import asegurar_cuenta_y_sesion_aldaba

        return await asegurar_cuenta_y_sesion_aldaba(
            email=email,
            password=password,
            headless=headless,
            storage_state_path=storage_state_path,
            usuario_id=usuario_id,
            usuario_doc=usuario_doc,
            solo_validar_formulario=solo_validar_formulario,
        )

    from playwright.async_api import async_playwright

    uid = (usuario_id or "default_user").strip() or "default_user"
    if usuario_doc is None and uid != "default_user":
        qdrant_dir = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
        if os.path.isdir(qdrant_dir) and qdrant_dir not in sys.path:
            sys.path.insert(0, qdrant_dir)
        try:
            from usuarios_db import db_obtener_usuario_por_id
            usuario_doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True)
        except Exception:
            usuario_doc = None

    email_objetivo = (
        (email or "").strip()
        or ((usuario_doc or {}).get("correo_vacantes") or "").strip()
        or DEFAULT_EMAIL
    ).lower()

    default_state_usuario, _ = obtener_paths_plataforma_usuario(uid, plataforma="trabajosdiarios")
    state_path_final = storage_state_path or default_state_usuario
    password_final = obtener_o_crear_credencial_plataforma(
        usuario_id=uid,
        email=email_objetivo,
        password_explicita=password,
        plataforma="trabajosdiarios",
        usuario_doc=usuario_doc,
    )

    perfil = cargar_perfil_cv(email_objetivo, usuario_id=uid, usuario_doc=usuario_doc)
    ids_previos_mail = obtener_ids_previos_td_oauth(email_objetivo)

    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get("trabajosdiarios") or {}
    correo_guardado_td = (plat_guardada.get("correo_usado") or "").strip().lower()
    plat_regs_td = (usuario_doc or {}).get("plataformas_registradas")
    if isinstance(plat_regs_td, dict) and "trabajosdiarios" in plat_regs_td:
        reg_flag_td = bool(plat_regs_td.get("trabajosdiarios"))
    else:
        reg_flag_td = bool(plat_guardada.get("registrada"))
    cuenta_en_bd = reg_flag_td and (not correo_guardado_td or correo_guardado_td == email_objetivo)

    reporte: Dict[str, Any] = {
        "usuario_id": uid,
        "email": email_objetivo,
        "candidato": perfil["nombre_completo"],
        "estado": "iniciando",
        "ya_registrado": cuenta_en_bd,
        "cuenta_creada": False,
        "reutilizo_estado_guardado": False,
        "correo_validado": False,
        "url_final": None,
        "storage_state": state_path_final,
        "capturas": [],
        "pasos": [],
    }

    errores_login_palabras = (
        "debes ingresar desde la autenticación con google",
        "crear una contraseña",
        "credenciales",
        "incorrecta",
        "inválid",
        "no coincide",
        "no hemos podido",
    )
    palabras_google_pass = (
        "crear una contraseña",
        "crear una contrasena",
        "ingresar desde la autenticación con google",
        "autenticación con google o crear",
    )
    palabras_ya_existe = (
        "ya existe un cuenta",
        "ya existe una cuenta",
        "ya existe un usuario registrado",
        "ya existe un usuario",
        "datos proporcionados",
        "ya está registrado",
        "ya se encuentra",
        "already been taken",
    )

    from sesion_persistente_browser import (
        abrir_contexto_persistente_plataforma,
        cerrar_contexto_persistente,
    )

    mismo_correo_td = (not correo_guardado_td) or (correo_guardado_td == email_objetivo)
    pw_ctx = None
    lock_handle = None
    context = context_externo
    page = page_externa

    if True:
        if context is None:
            pw_ctx = await async_playwright().start()
            context, _, state_path_final, lock_handle, perfil_existia_td = await abrir_contexto_persistente_plataforma(
                pw_ctx,
                usuario_id=uid,
                plataforma="trabajosdiarios",
                headless=headless,
                state_path=state_path_final,
                mismo_correo=mismo_correo_td,
                locale="es-DO",
                viewport={"width": 1280, "height": 900},
            )
            page = context.pages[0] if context.pages else await context.new_page()
        elif page is None:
            page = context.pages[0] if context.pages else await context.new_page()

        try:
            # 1. Si hay sesión guardada (o cuenta ya registrada en MongoDB), comprobar primero si sigue activa
            if os.path.isfile(state_path_final):
                print(f"🔎 Verificando sesión guardada de {email_objetivo} en {base_url}/candidatos/dashboard...")
                await page.goto(f"{base_url}/candidatos/dashboard", wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(1000)

                bloqueo = await detectar_bloqueo_antibot(page)
                if bloqueo:
                    reporte["estado"] = "bloqueado_antibot"
                    reporte["detalle"] = bloqueo
                    await _capturar(page, "01_reg_bloqueo.png", reporte)
                    return reporte

                snap_dash = await inspeccionar_dom_pagina(page)
                alertas_dash, texto_dash = _analizar_texto_pagina(snap_dash)
                en_login = await page.locator("#password:visible").count() > 0 or page.url.rstrip("/").endswith("/candidatos")
                pide_validar = texto_requiere_validacion_correo(texto_dash)
                if not en_login and not pide_validar and "/candidatos" in page.url and "/registro" not in page.url:
                    reporte["ya_registrado"] = True
                    reporte["cuenta_creada"] = False
                    reporte["reutilizo_estado_guardado"] = True
                    reporte["pasos"].append(f"Sesión reutilizada directamente -> {page.url}")
                    await _capturar(page, "00_sesion_reutilizada.png", reporte)
                    return await _finalizar_sesion_y_perfil(
                        context=context,
                        page=page,
                        perfil=perfil,
                        usuario_doc=usuario_doc,
                        reporte=reporte,
                        uid=uid,
                        email_objetivo=email_objetivo,
                        base_url=base_url,
                        state_path_final=state_path_final,
                        password_final=password_final,
                        estado_exito="cuenta_existente_reutilizada",
                        snap_actual=snap_dash,
                    )
                reporte["pasos"].append(
                    f"Sesión guardada expiró o pidió login ({page.url}); cuenta_en_bd={cuenta_en_bd}."
                )

            snap_auth: Dict[str, Any] = {}
            alertas_auth = ""
            texto_auth_low = ""

            if cuenta_en_bd:
                # 2a. MongoDB indica que el usuario ya se registró antes -> pasar directo a Login
                reporte["pasos"].append("MongoDB indica cuenta ya registrada en TrabajosDiarios -> pasando directo a Login.")
                print(f"🔑 {email_objetivo} ya registrado en MongoDB; iniciando sesión directo en {base_url}/candidatos...")
                bloqueo, snap_auth, alertas_auth, texto_auth_low = await _intentar_login_candidato(
                    page, base_url, email_objetivo, password_final, reporte, capturar_nombre="01_verificacion_login.png"
                )
                if bloqueo:
                    reporte["estado"] = "bloqueado_antibot"
                    reporte["detalle"] = bloqueo
                    return reporte

                en_form_login = await page.locator("#password:visible").count() > 0
                hay_error_login = any(k in texto_auth_low for k in errores_login_palabras)
                necesita_validar = texto_requiere_validacion_correo(texto_auth_low)
                necesita_crear_contrasena = any(k in texto_auth_low for k in palabras_google_pass)
                if necesita_validar or necesita_crear_contrasena:
                    reporte["ya_registrado"] = True

                if _es_estado_autenticado(en_form_login, hay_error_login, necesita_validar, page.url):
                    reporte["ya_registrado"] = True
                    reporte["cuenta_creada"] = False
                    reporte["pasos"].append(f"Cuenta existente autenticada en login directo -> {page.url}")
                    return await _finalizar_sesion_y_perfil(
                        context=context,
                        page=page,
                        perfil=perfil,
                        usuario_doc=usuario_doc,
                        reporte=reporte,
                        uid=uid,
                        email_objetivo=email_objetivo,
                        base_url=base_url,
                        state_path_final=state_path_final,
                        password_final=password_final,
                        estado_exito="cuenta_existente_autenticada",
                        snap_actual=snap_auth,
                    )
            else:
                # 2b. Primera vez (`cuenta_en_bd == False`) -> registrarse directo con los datos de AutoEmpleoRD + CV
                url_reg = f"{base_url}/candidatos/registro"
                print(f"🌐 Primera vez de {email_objetivo} en TrabajosDiarios; registrando en {url_reg}...")
                await page.goto(url_reg, wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(1200)

                bloqueo = await detectar_bloqueo_antibot(page)
                if bloqueo:
                    reporte["estado"] = "bloqueado_antibot"
                    reporte["detalle"] = bloqueo
                    await _capturar(page, "01_reg_bloqueo.png", reporte)
                    return reporte

                await page.locator("#nombres").fill(perfil["nombres"])
                await page.locator("#apellidos").fill(perfil["apellidos"])
                await page.locator("#email").fill(email_objetivo)
                await page.locator("#password").fill(password_final)
                await _capturar(page, "01_reg_formulario_lleno.png", reporte)

                await page.locator("form button[type='submit']:visible").first.click()
                await page.wait_for_timeout(2500)

                snap_post = await inspeccionar_dom_pagina(page)
                alertas_txt, texto_post_low = _analizar_texto_pagina(snap_post)
                ya_registrado = any(k in texto_post_low for k in palabras_ya_existe)
                necesita_validar_post = texto_requiere_validacion_correo(texto_post_low)
                sigue_form_registro = (
                    "/candidatos/registro" in page.url
                    and "/confirmar" not in page.url
                    and not necesita_validar_post
                    and await page.locator("#nombres:visible").count() > 0
                )
                reporte["ya_registrado"] = ya_registrado
                reporte["pasos"].append(f"Post-registro -> {page.url}")
                print(f"📍 Post-registro -> {page.url} | Ya existía cuenta: {ya_registrado}")

                if ya_registrado:
                    reporte["ya_registrado"] = True
                    reporte["cuenta_creada"] = False
                    reporte["estado"] = "cuenta_existente_detectada_en_registro"
                    reporte["pasos"].append(
                        "Portal indicó cuenta ya registrada -> guardando booleano en MongoDB e intentando Login directo."
                    )
                    await _capturar(page, "02_reg_usuario_ya_existe.png", reporte)
                    _guardar_estado_plataforma_mongodb(
                        uid,
                        "trabajosdiarios",
                        reporte,
                        email_objetivo,
                        base_url,
                        state_path_final,
                        nombre_portal="TrabajosDiarios",
                    )
                    bloqueo, snap_auth, alertas_auth, texto_auth_low = await _intentar_login_candidato(
                        page, base_url, email_objetivo, password_final, reporte
                    )
                    if bloqueo:
                        reporte["estado"] = "bloqueado_antibot"
                        reporte["detalle"] = bloqueo
                        return reporte
                    en_form_login_post = await page.locator("#password:visible").count() > 0
                    hay_error_login_post = any(k in texto_auth_low for k in errores_login_palabras)
                    necesita_validar_post_login = texto_requiere_validacion_correo(texto_auth_low)
                    if _es_estado_autenticado(en_form_login_post, hay_error_login_post, necesita_validar_post_login, page.url):
                        reporte["pasos"].append(f"Cuenta existente autenticada tras detección en registro -> {page.url}")
                        return await _finalizar_sesion_y_perfil(
                            context=context,
                            page=page,
                            perfil=perfil,
                            usuario_doc=usuario_doc,
                            reporte=reporte,
                            uid=uid,
                            email_objetivo=email_objetivo,
                            base_url=base_url,
                            state_path_final=state_path_final,
                            password_final=password_final,
                            estado_exito="cuenta_existente_autenticada",
                            snap_actual=snap_auth,
                        )
                elif sigue_form_registro:
                    reporte["ya_registrado"] = False
                    reporte["cuenta_creada"] = False
                    reporte["correo_validado"] = False
                    reporte["estado"] = "registro_rechazado_validacion"
                    reporte["detalle"] = alertas_txt or "El formulario de registro rechazó los datos ingresados."
                    await _capturar(page, "02_reg_rechazado_validacion.png", reporte)
                    await _guardar_storage_state(context, state_path_final)
                    reporte["url_final"] = page.url
                    reporte["campos_visibles_actuales"] = snap_post.get("campos", [])
                    _guardar_estado_plataforma_mongodb(
                        uid, "trabajosdiarios", reporte, email_objetivo, base_url, state_path_final
                    )
                    return reporte
                else:
                    reporte["cuenta_creada"] = True
                    snap_auth, alertas_auth, texto_auth_low = snap_post, alertas_txt, texto_post_low
                    await _capturar(page, "02_reg_enviado.png", reporte)
                    await _guardar_storage_state(context, state_path_final)
                    _guardar_estado_plataforma_mongodb(
                        uid,
                        "trabajosdiarios",
                        {**reporte, "estado": "pendiente_validacion_correo" if necesita_validar_post else reporte.get("estado")},
                        email_objetivo,
                        base_url,
                        state_path_final,
                        clave_usada=password_final,
                        nombre_portal="TrabajosDiarios",
                    )

            # Si cuenta existía sin validar en Gmail, intentar abrir enlace de confirmación pendiente antes de resetear clave
            necesita_crear_contrasena = any(k in texto_auth_low for k in palabras_google_pass)
            login_rechazado_cuenta_existente = reporte["ya_registrado"] and any(
                k in texto_auth_low for k in ("credenciales", "incorrecta", "inválid", "no coincide", "no hemos podido")
            )
            if login_rechazado_cuenta_existente and not plat_guardada.get("correo_validado") and not texto_requiere_validacion_correo(texto_auth_low):
                enlace_prev = buscar_enlace_validacion_gmail_oauth(
                    email_esperado=email_objetivo,
                    intentos=1,
                    espera_seg=1,
                    ids_previos=set(),
                    claves_requeridas=("confirmar", "valid", "verif", "activ"),
                )
                if enlace_prev:
                    await _abrir_y_confirmar_enlace_validacion(page, enlace_prev, reporte)
                    bloqueo, snap_auth, alertas_auth, texto_auth_low = await _intentar_login_candidato(
                        page, base_url, email_objetivo, password_final, reporte
                    )
                    if bloqueo:
                        reporte["estado"] = "bloqueado_antibot"
                        reporte["detalle"] = bloqueo
                        return reporte
                    necesita_crear_contrasena = any(k in texto_auth_low for k in palabras_google_pass)
                    login_rechazado_cuenta_existente = any(
                        k in texto_auth_low for k in ("credenciales", "incorrecta", "inválid", "no coincide", "no hemos podido")
                    )

            if necesita_crear_contrasena or login_rechazado_cuenta_existente:
                motivo = "Google OAuth" if necesita_crear_contrasena else "contraseña previa"
                print(f"🔑 Cuenta existente ({motivo}); intentando establecer acceso vía Gmail OAuth...")
                await _capturar(page, "03_reg_necesita_crear_contrasena.png", reporte)
                reporte["pasos"].append(f"Cuenta existente requiere crear/restablecer contraseña ({motivo})")
                bloqueo = await _ejecutar_recuperacion_contrasena_oauth(
                    page, base_url, email_objetivo, password_final, reporte
                )
                if bloqueo:
                    reporte["estado"] = "bloqueado_antibot"
                    reporte["detalle"] = bloqueo
                    return reporte
                snap_auth = await inspeccionar_dom_pagina(page)
                alertas_auth, texto_auth_low = _analizar_texto_pagina(snap_auth)

            # Verificar si el portal solicita validar el correo electrónico
            necesita_validar = texto_requiere_validacion_correo(texto_auth_low)
            if necesita_validar:
                print("📧 La plataforma solicita validar el correo electrónico; entrando a Gmail OAuth...")
                await _capturar(page, "03_reg_pendiente_validacion.png", reporte)

                enlace = buscar_enlace_validacion_gmail_oauth(
                    email_esperado=email_objetivo,
                    intentos=10 if reporte["cuenta_creada"] else 2,
                    espera_seg=5,
                    ids_previos=ids_previos_mail if reporte["cuenta_creada"] else set(),
                    claves_requeridas=("confirmar", "valid", "verif", "activ"),
                )
                if not enlace and reporte["cuenta_creada"] and ids_previos_mail:
                    # Respaldo por si el correo llegó con uno de los IDs ya presentes o sin etiqueta de reintento
                    enlace = buscar_enlace_validacion_gmail_oauth(
                        email_esperado=email_objetivo,
                        intentos=1,
                        espera_seg=1,
                        ids_previos=set(),
                        claves_requeridas=("confirmar", "valid", "verif", "activ"),
                    )
                if not enlace and await page.locator("button:has-text('Solicitar un nuevo correo'), a:has-text('Solicitar un nuevo correo')").count() > 0:
                    print("🔄 Solicitando nuevo correo de verificación en la plataforma...")
                    ids_ahora = obtener_ids_previos_td_oauth(email_objetivo)
                    await page.locator("button:has-text('Solicitar un nuevo correo'), a:has-text('Solicitar un nuevo correo')").first.click()
                    await page.wait_for_timeout(2500)
                    enlace = buscar_enlace_validacion_gmail_oauth(
                        email_esperado=email_objetivo,
                        intentos=8,
                        espera_seg=5,
                        ids_previos=ids_ahora,
                        claves_requeridas=("confirmar", "valid", "verif", "activ"),
                    )

                if enlace:
                    snap_auth = await _abrir_y_confirmar_enlace_validacion(page, enlace, reporte)
                    alertas_auth, texto_auth_low = _analizar_texto_pagina(snap_auth)
                    necesita_validar = texto_requiere_validacion_correo(texto_auth_low)

                    # Si tras validar el enlace anterior sigue pidiendo validar y existe reenvío, solicitar correo nuevo
                    if necesita_validar and await page.locator("button:has-text('Solicitar un nuevo correo'), a:has-text('Solicitar un nuevo correo')").count() > 0:
                        print("🔄 El enlace previo no activó la cuenta; solicitando un nuevo correo de verificación...")
                        ids_ahora = obtener_ids_previos_td_oauth(email_objetivo)
                        await page.locator("button:has-text('Solicitar un nuevo correo'), a:has-text('Solicitar un nuevo correo')").first.click()
                        await page.wait_for_timeout(2500)
                        enlace_nuevo = buscar_enlace_validacion_gmail_oauth(
                            email_esperado=email_objetivo,
                            intentos=8,
                            espera_seg=5,
                            ids_previos=ids_ahora,
                            claves_requeridas=("confirmar", "valid", "verif", "activ"),
                        )
                        if enlace_nuevo:
                            snap_auth = await _abrir_y_confirmar_enlace_validacion(page, enlace_nuevo, reporte)
                            alertas_auth, texto_auth_low = _analizar_texto_pagina(snap_auth)
                            necesita_validar = texto_requiere_validacion_correo(texto_auth_low)

                    # Si tras validar el portal dejó en /confirmar o landing sin formulario login ni dashboard, ir a /candidatos
                    if not necesita_validar and "/dashboard" not in page.url and await page.locator("#password:visible").count() == 0:
                        await page.goto(f"{base_url}/candidatos", wait_until="domcontentloaded", timeout=25000)
                        await page.wait_for_timeout(1200)
                        snap_auth = await inspeccionar_dom_pagina(page)
                        alertas_auth, texto_auth_low = _analizar_texto_pagina(snap_auth)
                else:
                    reporte["pasos"].append("No se encontró enlace automático en Gmail OAuth.")

            if not necesita_validar:
                if await page.locator("#email:visible").count() > 0 and await page.locator("#password:visible").count() > 0:
                    await page.locator("#email:visible").fill(email_objetivo)
                    await page.locator("#password:visible").fill(password_final)
                    if await page.locator("#recordar").count() > 0:
                        await page.locator("#recordar").check()
                    await page.locator("form button[type='submit']:visible").first.click()
                    await page.wait_for_timeout(2500)
                    snap_auth = await inspeccionar_dom_pagina(page)
                    alertas_auth, texto_auth_low = _analizar_texto_pagina(snap_auth)

                en_formulario_login = await page.locator("#password:visible").count() > 0
                hay_error_login = any(k in texto_auth_low for k in errores_login_palabras)
                sigue_pendiente_validar = texto_requiere_validacion_correo(texto_auth_low)

                if _es_estado_autenticado(en_formulario_login, hay_error_login, sigue_pendiente_validar, page.url):
                    if not reporte["cuenta_creada"]:
                        reporte["ya_registrado"] = True
                    estado_exito = (
                        "cuenta_creada_y_verificada"
                        if reporte["cuenta_creada"]
                        else "cuenta_existente_autenticada"
                    )
                    return await _finalizar_sesion_y_perfil(
                        context=context,
                        page=page,
                        perfil=perfil,
                        usuario_doc=usuario_doc,
                        reporte=reporte,
                        uid=uid,
                        email_objetivo=email_objetivo,
                        base_url=base_url,
                        state_path_final=state_path_final,
                        password_final=password_final,
                        estado_exito=estado_exito,
                        snap_actual=snap_auth,
                    )
                elif sigue_pendiente_validar:
                    reporte["correo_validado"] = False
                    reporte["estado"] = "pendiente_validacion_correo"
                    reporte["detalle"] = alertas_auth or "El correo aún requiere validación en el portal."
                    await _capturar(page, "05_reg_pendiente_validacion.png", reporte)
                else:
                    reporte["correo_validado"] = False
                    reporte["estado"] = (
                        "cuenta_existente_requiere_clave" if reporte["ya_registrado"] else "login_fallido"
                    )
                    reporte["detalle"] = alertas_auth or "El formulario de acceso sigue visible sin autenticar."
                    await _capturar(page, "05_reg_error_autenticacion.png", reporte)
            else:
                reporte["correo_validado"] = False
                reporte["estado"] = "pendiente_validacion_correo"

            await _guardar_storage_state(context, state_path_final)
            reporte["url_final"] = page.url
            reporte["campos_visibles_actuales"] = snap_auth.get("campos", [])
            _guardar_estado_plataforma_mongodb(
                uid,
                "trabajosdiarios",
                reporte,
                email_objetivo,
                base_url,
                state_path_final,
                clave_usada=password_final,
            )
            return reporte

        finally:
            if context_externo is None:
                await cerrar_contexto_persistente(context=context, lock_handle=lock_handle)
                if pw_ctx is not None:
                    try:
                        await pw_ctx.stop()
                    except Exception:
                        pass


def main():
    parser = argparse.ArgumentParser(description="Registro/autenticación Playwright en TrabajosDiarios.com")
    parser.add_argument("--usuario-id", type=str, default="default_user")
    parser.add_argument("--plataforma", type=str, default="trabajosdiarios", choices=["trabajosdiarios", "empleateya", "chiripas", "computrabajo", "aldaba"])
    parser.add_argument("--solo-validar", action="store_true", help="Rellena y valida el formulario sin enviar registro")
    parser.add_argument("--email", type=str, default=None)
    parser.add_argument("--password", type=str, default=None)
    parser.add_argument("--headless", action="store_true", help="Ejecutar Chromium sin ventana visible")
    parser.add_argument("--storage-state", type=str, default=None)
    args = parser.parse_args()

    res = asyncio.run(
        registrar_o_autenticar_usuario(
            email=args.email,
            password=args.password,
            headless=args.headless,
            storage_state_path=args.storage_state,
            usuario_id=args.usuario_id,
            plataforma=args.plataforma,
            solo_validar_formulario=args.solo_validar,
        )
    )
    print("\n=== RESULTADO REGISTRO / AUTENTICACIÓN ===")
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
