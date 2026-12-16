#!/usr/bin/env python3
"""
Automatización Playwright para Empléate Ya / RD Trabaja (Ministerio de Trabajo RD):
https://empleateya.mt.gob.do/

Flujo:
1. Verifica si el usuario ya tiene sesión OIDC activa en `/web/` (cookies + localStorage).
2. Si falta Tipo de documento (`Cédula` / `Pasaporte`), Número de documento o Nacionalidad
   en MongoDB (`Usuarios_App.Usuarios`), retorna `estado="perfil_plataforma_pendiente"`
   con `faltantes` para solicitarlos al usuario sin inventar documentos oficiales.
3. Intenta iniciar sesión en `/idp/account/login` por documento + contraseña.
4. Si la cuenta no existe, intenta registrarse en `/idp/Account/Register` con los datos reales
   del usuario (y consulta Gmail OAuth por remitente `mt.gob.do` si se envía enlace de activación).
5. Completa datos básicos faltantes del perfil/currículum interno (`/web/#/candidatos/perfil`)
   y postula en `/web/#/candidatos/puestos`.
"""

import os
import re
import sys
import json
import asyncio
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

EMPLEATEYA_BASE = "https://empleateya.mt.gob.do"
EMPLEATEYA_WEB = f"{EMPLEATEYA_BASE}/web"
EMPLEATEYA_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_empleateya.json")


def extraer_id_empleateya_url(url: Optional[str]) -> str:
    """Extrae el ID numérico de oferta desde enlaces de `empleateya.mt.gob.do`."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    m = re.search(r"[?&#]id=(\d+)", raw)
    if m:
        return m.group(1)
    m2 = re.search(r"/(?:puestos|empleo)/(\d+)", raw)
    return m2.group(1) if m2 else ""


def _normalizar_fecha_iso(valor: Any) -> str:
    """Convierte `YYYY-MM-DD` o `DD/MM/YYYY` al formato ISO `YYYY-MM-DD` requerido por `<input type="date">`."""
    txt = str(valor or "").strip()
    if not txt:
        return ""
    if re.match(r"^\d{4}-\d{2}-\d{2}$", txt):
        return txt
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", txt)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return ""


def _mapear_tipo_documento_empleateya(valor: Any) -> Tuple[str, str]:
    """Devuelve `(codigo_select, etiqueta_legible)` (`'21'` Cédula o `'22'` Pasaporte)."""
    low = str(valor or "").strip().lower().replace("é", "e")
    if low in ("22", "pasaporte", "p"):
        return "22", "Pasaporte"
    if low in ("21", "cedula", "c"):
        return "21", "Cédula"
    return "", ""


def _limpiar_numero_documento(valor: Any) -> str:
    """Elimina guiones y espacios preservando alfanuméricos según regex `^[a-zA-Z0-9]*$` del portal."""
    return re.sub(r"[\s\-]+", "", str(valor or "").strip()).upper()


def validar_requisitos_registro_empleateya(
    usuario_doc: Optional[Dict[str, Any]],
    perfil: Dict[str, Any],
) -> Tuple[List[str], Dict[str, str]]:
    """Valida que existan todos los datos reales exigidos por `/idp/Account/Register` sin inventar IDs."""
    u = usuario_doc or {}
    genero_raw = str(u.get("genero") or perfil.get("genero") or "").strip().lower()
    if genero_raw in ("m", "masculino", "hombre"):
        sexo = "Masculino"
    elif genero_raw in ("f", "femenino", "mujer"):
        sexo = "Femenino"
    else:
        sexo = ""

    fecha_iso = _normalizar_fecha_iso(u.get("fecha_nacimiento") or perfil.get("fecha_nacimiento"))
    num_doc = _limpiar_numero_documento(u.get("numero_documento") or u.get("cedula") or "")
    doc_code, doc_label = _mapear_tipo_documento_empleateya(u.get("tipo_documento"))
    if num_doc and not doc_code:
        if re.match(r"^\d{11}$", num_doc):
            doc_code, doc_label = "21", "Cédula"
        else:
            doc_code, doc_label = "22", "Pasaporte"

    nacionalidad = " ".join(str(u.get("nacionalidad") or "").strip().split()).upper()
    nombres = str(perfil.get("nombres") or u.get("nombres") or "").strip()
    apellidos = str(perfil.get("apellidos") or u.get("apellidos") or "").strip()
    if not nombres or not apellidos:
        # Asegurar apellidos separados si perfil solo tenía username
        partes = [p for p in str(perfil.get("nombre_completo") or "").split() if p]
        if len(partes) >= 2 and not apellidos:
            nombres, apellidos = partes[0], " ".join(partes[1:])

    faltantes: List[str] = []
    if not sexo:
        faltantes.append("genero")
    if not fecha_iso:
        faltantes.append("fecha_nacimiento")
    if not doc_code:
        faltantes.append("tipo_documento")
    if not num_doc:
        faltantes.append("numero_documento")
    if not nacionalidad:
        faltantes.append("nacionalidad")

    datos = {
        "nombres": nombres or "Candidato",
        "apellidos": apellidos or "Principal",
        "tipo_documento_code": doc_code or "21",
        "tipo_documento_label": doc_label or "Cédula",
        "numero_documento": num_doc,
        "nacionalidad": nacionalidad or "DOMINICANA",
        "sexo": sexo,
        "fecha_nacimiento": fecha_iso,
        "email": str(perfil.get("email") or u.get("correo_vacantes") or "").strip().lower(),
    }
    return faltantes, datos


def _preparar_storage_state_empleateya(state_path: Optional[str]) -> Optional[Dict[str, Any]]:
    """
    Carga el `storage_state` de Playwright eliminando tokens `oidc.user:*` ya expirados en `localStorage`.
    Si se deja un `oidc.user:*` vencido, Angular ejecuta `signoutRedirect` y envía a
    `/idp/account/login?returnUrl=%2Fidp%2Faccount%2Flogout`, provocando logout inmediato tras iniciar sesión.
    """
    if not state_path or not os.path.isfile(state_path):
        return None
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            raw_state = json.load(f)
        if not isinstance(raw_state, dict):
            return None
        ahora = int(datetime.now().timestamp())
        origins_limpios = []
        for orig in (raw_state.get("origins") or []):
            if not isinstance(orig, dict):
                continue
            ls_items = []
            for item in (orig.get("localStorage") or []):
                if not isinstance(item, dict):
                    continue
                nombre = str(item.get("name") or "")
                if nombre.startswith("oidc.user:"):
                    try:
                        parsed = json.loads(item.get("value") or "{}")
                        exp = parsed.get("expires_at")
                        if not parsed.get("access_token") or (exp is not None and float(exp) <= ahora + 45):
                            continue
                    except Exception:
                        continue
                ls_items.append(item)
            origins_limpios.append({**orig, "localStorage": ls_items})
        return {**raw_state, "origins": origins_limpios}
    except Exception:
        return None


def _es_url_login_oidc_valida_empleateya(url: str) -> bool:
    """Verifica que `/idp/account/login` tenga un `returnUrl` de autorización válido y no de `/logout`."""
    low = str(url or "").lower()
    if "/idp/account/login" not in low:
        return False
    if "logout" in low or "endsession" in low:
        return False
    if "empleateya.mt.gob.do" in low and "returnurl=" not in low:
        return False
    return True


async def _asegurar_entrada_login_oidc_empleateya(page) -> bool:
    """
    Garantiza que la página esté en un `/idp/account/login` con `returnUrl` OIDC válido (y no `logout`),
    o retorna `True` si al reentrar por `/web` el SSO silencioso ya dejó la sesión activa.
    """
    if await verificar_sesion_activa_empleateya(page, esperar_ms=1000):
        return True
    if _es_url_login_oidc_valida_empleateya(page.url):
        return False
    try:
        await page.evaluate("""() => {
            const ahora = Math.floor(Date.now() / 1000);
            for (const k of Object.keys(localStorage)) {
                if (k.startsWith('oidc.user:')) {
                    try {
                        const p = JSON.parse(localStorage.getItem(k) || '{}');
                        if (!p.access_token || (p.expires_at && Number(p.expires_at) <= ahora + 45)) {
                            localStorage.removeItem(k);
                        }
                    } catch (e) { localStorage.removeItem(k); }
                }
            }
        }""")
    except Exception:
        pass
    await page.goto(EMPLEATEYA_WEB, wait_until="networkidle", timeout=30000)
    await page.wait_for_timeout(1500)
    if await verificar_sesion_activa_empleateya(page, esperar_ms=2500):
        return True
    return False


async def verificar_sesion_activa_empleateya(page, esperar_ms: int = 4500) -> bool:
    """Comprueba si `/web/` mantiene token OIDC vigente en localStorage (permitiendo SSO silencioso en `/idp/connect`)."""
    pasos = max(1, esperar_ms // 500)
    for _ in range(pasos):
        url_act = page.url.lower()
        if "/idp/account/login" in url_act or "/idp/account/register" in url_act:
            return False
        tiene_token = await page.evaluate("""() => {
            try {
                const bodyTxt = (document.body?.innerText || '').trim().toLowerCase();
                if (bodyTxt === 'not found') return false;
                const ahora = Math.floor(Date.now() / 1000);
                for (let i = 0; i < localStorage.length; i++) {
                    const k = localStorage.key(i) || '';
                    if (k.startsWith('oidc.user:')) {
                        const raw = localStorage.getItem(k);
                        if (raw) {
                            const parsed = JSON.parse(raw);
                            if (parsed && parsed.access_token) {
                                if (!parsed.expires_at || Number(parsed.expires_at) > ahora + 45) {
                                    return true;
                                }
                            }
                        }
                    }
                }
            } catch (e) {}
            return false;
        }""")
        if tiene_token and "/web" in url_act:
            return True
        await page.wait_for_timeout(500)
    return False


async def seleccionar_nacionalidad_en_select(page, nacionalidad: str) -> str:
    """Selecciona la opción más exacta en `#Nacionalidad` comparando valor y texto sin acentos."""
    from Prueba_registrar_usuario import _quitar_acentos

    objetivo = _quitar_acentos(nacionalidad)
    opciones = await page.evaluate("""() => {
        const s = document.querySelector('#Nacionalidad');
        if (!s) return [];
        return Array.from(s.options).map(o => ({v: o.value, t: (o.text || '').trim()}));
    }""")
    elegida = None
    for o in opciones:
        if _quitar_acentos(o["v"]) == objetivo or _quitar_acentos(o["t"]) == objetivo:
            elegida = o["v"]
            break
    if not elegida and objetivo:
        for o in opciones:
            if o["v"] and (objetivo in _quitar_acentos(o["v"]) or objetivo in _quitar_acentos(o["t"])):
                elegida = o["v"]
                break
    if not elegida:
        for o in opciones:
            if "dominic" in _quitar_acentos(o["v"]):
                elegida = o["v"]
                break
    if elegida:
        await page.locator("#Nacionalidad").select_option(value=elegida)
        return elegida
    return ""


async def _marcar_checkbox_seguro(page, selector: str) -> bool:
    """Marca un checkbox aun cuando Fuse/Material superponga `<span class='checkbox-icon'>`."""
    chk = page.locator(selector).first
    if await chk.count() == 0:
        return False
    if await chk.is_checked():
        return True
    try:
        await chk.check(force=True)
    except Exception:
        pass
    if not await chk.is_checked():
        await page.evaluate("""(sel) => {
            const el = document.querySelector(sel);
            if (!el) return;
            const icon = el.parentElement ? el.parentElement.querySelector('.checkbox-icon') : null;
            if (icon) icon.click();
            if (!el.checked) {
                el.checked = true;
                el.dispatchEvent(new Event('change', { bubbles: true }));
            }
        }""", selector)
    return await chk.is_checked()


async def llenar_formulario_registro_empleateya(
    page,
    datos_reg: Dict[str, str],
    password_final: str,
) -> Dict[str, Any]:
    """Llena todos los campos del formulario `/idp/Account/Register` sin enviar todavía."""
    await page.locator("#user-type-selector").select_option(value="Candidato")
    await page.locator("#registerFormInputFirstNames").fill(datos_reg["nombres"][:150])
    await page.locator("#registerFormInputLastNames").fill(datos_reg["apellidos"][:150])
    await page.locator("#login-param-selector").select_option(value=datos_reg["tipo_documento_code"])
    await page.locator("#registerFormInputIdentificationDocument").fill(datos_reg["numero_documento"][:30])

    if datos_reg.get("email"):
        await page.locator("#registerFormInputEmail").fill(datos_reg["email"])

    await page.locator("#registerFormInputPassword").fill(password_final)
    await page.locator("#registerFormInputPasswordConfirm").fill(password_final)
    if datos_reg.get("sexo"):
        await page.locator("#Sexo").select_option(value=datos_reg["sexo"])
    nac_sel = await seleccionar_nacionalidad_en_select(page, datos_reg.get("nacionalidad") or "DOMINICANA")
    if datos_reg.get("fecha_nacimiento"):
        await page.locator("#registerFormInputNacimiento").fill(datos_reg["fecha_nacimiento"])

    await _marcar_checkbox_seguro(page, "#registerFormInputAcceptTerms")

    # Verificar validación unobtrusive del cliente si está cargada
    errores_cliente = await page.evaluate("""() => {
        const errs = [];
        document.querySelectorAll('.field-validation-error, .input-validation-error').forEach(el => {
            const t = (el.innerText || el.id || el.name || '').trim();
            if (t) errs.push(t);
        });
        const form = document.querySelector('form');
        let validClient = true;
        try {
            if (window.jQuery && window.jQuery(form).valid) {
                validClient = Boolean(window.jQuery(form).valid());
            }
        } catch (e) {}
        return {validClient, errs};
    }""")
    return {"nacionalidad_seleccionada": nac_sel, **errores_cliente}


async def _capturar_enmascarado(
    page,
    nombre_archivo: str,
    reporte: Dict[str, Any],
    full_page: bool = False,
) -> None:
    """Enmascara visualmente inputs/textos de Cédula antes de capturar el screenshot."""
    from Prueba_registrar_usuario import _capturar, SCREENSHOTS_DIR

    sels = "#IdentificationDocument, #registerFormInputIdentificationDocument, input[name*='Identification' i], input[name*='Document' i]"
    prev = []
    text_backups = []
    try:
        res_mask = await page.evaluate("""(sel) => {
            const items = [];
            document.querySelectorAll(sel).forEach((el, idx) => {
                items.push({ idx, type: el.type || 'text', sec: el.style.webkitTextSecurity || '' });
                el.dataset.eyMaskIdx = String(idx);
                el.style.webkitTextSecurity = 'disc';
                try { el.type = 'password'; } catch (e) {}
            });
            const texts = [];
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null);
            let node;
            const reDoc = /\\b\\d{3}-?\\d{7}-?\\d\\b/g;
            let tIdx = 0;
            while ((node = walker.nextNode())) {
                if (node.nodeValue && reDoc.test(node.nodeValue)) {
                    const orig = node.nodeValue;
                    const p = node.parentElement;
                    if (p) {
                        const marker = 'eyTxtMask_' + (tIdx++);
                        p.dataset[marker] = '1';
                        texts.push({ marker, orig });
                        node.nodeValue = orig.replace(reDoc, '***-*******-*');
                    }
                }
                reDoc.lastIndex = 0;
            }
            return { items, texts };
        }""", sels)
        prev = res_mask.get("items") or []
        text_backups = res_mask.get("texts") or []
    except Exception:
        prev, text_backups = [], []
    try:
        if full_page:
            os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
            ruta = os.path.join(SCREENSHOTS_DIR, nombre_archivo)
            await page.screenshot(path=ruta, full_page=True)
            reporte.setdefault("capturas", []).append(ruta)
        else:
            await _capturar(page, nombre_archivo, reporte)
    finally:
        if prev or text_backups:
            try:
                await page.evaluate("""({items, texts}) => {
                    items.forEach(it => {
                        const el = document.querySelector(`[data-ey-mask-idx="${it.idx}"]`);
                        if (!el) return;
                        try { el.type = it.type || 'text'; } catch (e) {}
                        el.style.webkitTextSecurity = it.sec || '';
                        delete el.dataset.eyMaskIdx;
                    });
                    texts.forEach(t => {
                        const els = document.querySelectorAll(`[data-${t.marker.replace(/([A-Z])/g, m => '-' + m.toLowerCase())}]`);
                        if (!els.length) return;
                    });
                }""", {"items": prev, "texts": []})
            except Exception:
                pass
        if text_backups:
            # No revertir si es una lectura efímera de screenshot en login/perfil o recarga natural; opcional: restaurar exacto
            try:
                await page.evaluate("""(texts) => {
                    for (const t of texts) {
                        const attr = 'data-' + t.marker.replace(/([A-Z])/g, m => '-' + m.toLowerCase());
                        const p = document.querySelector(`[${attr}]`);
                        if (p && p.firstChild) {
                            for (const n of p.childNodes) {
                                if (n.nodeType === 3 && n.nodeValue && n.nodeValue.includes('***-*******-*')) {
                                    n.nodeValue = t.orig;
                                }
                            }
                            delete p.dataset[t.marker];
                        }
                    }
                }""", text_backups)
            except Exception:
                pass


def _detecta_usuario_ya_existe_empleateya(err_reg: str, body_low: str) -> bool:
    """Detecta mensajes de cuenta/documento duplicado en `/idp/Account/Register` sin falsos positivos."""
    err_low = str(err_reg or "").lower()
    txt_low = str(body_low or "").lower()
    frases_exactas = (
        "ya existe un usuario registrado",
        "datos proporcionados",
        "ya existe una cuenta",
        "ya posee una cuenta",
        "ya se encuentra registrado",
        "ya está registrado",
        "ya esta registrado",
        "already registered",
        "already exists",
    )
    if any(k in err_low for k in ("ya existe", "ya se encuentra", "already", "registrado", "datos proporcionados")):
        return True
    return any(k in txt_low for k in frases_exactas)


async def _intentar_login_empleateya(
    page,
    datos_reg: Dict[str, str],
    password_final: str,
    reporte: Dict[str, Any],
) -> Tuple[bool, str]:
    """Ejecuta el formulario `/idp/account/login` y retorna `(autenticado, mensaje_error)`."""
    from Prueba_registrar_usuario import detectar_bloqueo_antibot

    if await _asegurar_entrada_login_oidc_empleateya(page):
        return True, ""

    await page.locator("#user-type-selector").wait_for(state="visible", timeout=15000)
    await page.locator("#user-type-selector").select_option(value="Candidato")
    await page.locator("#LoginParam").select_option(value=datos_reg["tipo_documento_code"])
    await page.locator("#IdentificationDocument").fill(datos_reg["numero_documento"])
    await page.locator("#Password").fill(password_final)
    await _marcar_checkbox_seguro(page, "#RememberMe")

    await _capturar_enmascarado(page, "ey_01_login_lleno.png", reporte)
    await page.locator("form button[type='submit']:visible, button:has-text('INICIAR SESIÓN'):visible").first.click()
    await page.wait_for_timeout(3000)

    bloq = await detectar_bloqueo_antibot(page)
    if bloq:
        return False, bloq

    if await verificar_sesion_activa_empleateya(page, esperar_ms=7500):
        return True, ""

    # Si autenticó en `/idp` pero quedó fuera de `/web`, reentrar a `/web` para completar el callback OIDC
    if "/idp/account/login" not in page.url.lower():
        await page.goto(EMPLEATEYA_WEB, wait_until="networkidle", timeout=30000)
        if await verificar_sesion_activa_empleateya(page, esperar_ms=5000):
            return True, ""

    err_txt = await page.evaluate("""() => {
        const sels = '.validation-summary-errors, .alert-danger, .text-danger, .field-validation-error';
        return Array.from(document.querySelectorAll(sels))
            .map(e => (e.innerText || '').trim())
            .filter(Boolean)
            .join(' | ');
    }""")
    return False, err_txt or "No se pudo autenticar en Empléate Ya con ese documento/contraseña."


async def _navegar_panel_empleateya(
    page,
    ruta_objetivo: str,
    textos_enlace: Tuple[str, ...],
) -> bool:
    """
    Navega dentro del SPA Angular `/web/...` (sin `#/`), iniciando por `/web/candidatos/dashboard`
    y haciendo clic en el menú lateral para evitar redirecciones de arranque de OIDC.
    Compatible también con mocks locales.
    """
    ruta_norm = ruta_objetivo.strip().lstrip("/")
    en_mock = "127.0.0.1" in (page.url or "") or "localhost" in (page.url or "") or "127.0.0.1" in EMPLEATEYA_WEB or "localhost" in EMPLEATEYA_WEB

    if "/idp/account/login" in (page.url or "").lower() or "/web" not in (page.url or "").lower():
        destino = f"{EMPLEATEYA_WEB}/#/{ruta_norm}" if en_mock else f"{EMPLEATEYA_WEB}/candidatos/dashboard"
        await page.goto(destino, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(1800)

    if "/idp/account/login" in (page.url or "").lower():
        return False

    # Esperar arranque de OIDC/Angular o DOM del portal
    for _ in range(12):
        listo = await page.evaluate("""() => {
            for (let i = 0; i < localStorage.length; i++) {
                if ((localStorage.key(i) || '').startsWith('oidc.user:')) return true;
            }
            return Boolean(document.querySelector('puestos-publicacion-list, a[href*="/candidatos/"]'));
        }""")
        if listo:
            break
        await page.wait_for_timeout(500)

    if f"/{ruta_norm}" in (page.url or "").lower():
        return True

    # Intentar enlace exacto o texto del menú lateral Angular
    selectores = [f"a[href*='/{ruta_norm}']:visible"] + [
        f"a:has-text('{txt}'):visible, button:has-text('{txt}'):visible" for txt in textos_enlace
    ]
    for sel in selectores:
        loc = page.locator(sel).first
        if await loc.count() > 0:
            try:
                await loc.click()
                await page.wait_for_timeout(2000)
                return True
            except Exception:
                pass

    # Respaldo para servidores mock cuando el menú lateral no está presente o cambia por ruta directa
    if en_mock:
        await page.goto(f"{EMPLEATEYA_WEB}/{ruta_norm}", wait_until="domcontentloaded", timeout=15000)
        await page.wait_for_timeout(600)
        return True

    return False


def _nivel_orden_educativo(patron: str) -> int:
    """Orden jerárquico de niveles académicos para evitar degradar grados universitarios."""
    mapa = {
        "bachillerato academico": 1,
        "tecnico superior": 2,
        "licenciatura": 3,
        "ingenieria": 3,
        "maestria": 4,
        "doctorado": 5,
    }
    return mapa.get(str(patron or "").strip().lower(), 1)


def _patron_nivel_desde_texto(texto: Any) -> Tuple[str, str]:
    """Inferencia de nivel académico compatible con `conceptos.nivelAcademico` desde un texto."""
    blob = str(texto or "").lower()
    if any(k in blob for k in ("doctorado", "phd")):
        return "doctorado", "Doctorado"
    if any(k in blob for k in ("maestr", "master", "postgrado", "especializ")):
        return "maestria", "Maestría"
    if any(k in blob for k in ("ingenier", "sistemas", "software", "computac")):
        return "ingenieria", "Ingeniería"
    if any(k in blob for k in (
        "universitari", "licenciad", "licenciatura", "psicolog", "rrhh", "recursos humanos",
        "contabil", "administrac", "derecho", "mercadeo", "econom", "educac", "grado",
    )):
        return "licenciatura", "Licenciatura"
    if any(k in blob for k in ("tecnolog", "tecnico superior", "técnico superior", "infotep")):
        return "tecnico superior", "Técnico Superior"
    return "bachillerato academico", "Bachillerato"


def _inferir_nivel_educativo_cv(perfil: Dict[str, Any], nivel_usuario: str = "") -> Tuple[str, str]:
    """Devuelve `(patron_nivel, etiqueta_basica)` más alto entre CV y nivel académico registrado."""
    educacion = perfil.get("educacion") or []
    candidatos = [
        str(perfil.get("titulo_profesional") or ""),
        str(perfil.get("resumen") or ""),
        str(nivel_usuario or ""),
    ]
    for ed in educacion:
        if isinstance(ed, dict):
            candidatos.append(" ".join(str(ed.get(k) or "") for k in ("titulo", "grado", "carrera", "institucion", "nivel")))
        else:
            candidatos.append(str(ed))
    mejor_pat, mejor_et = "bachillerato academico", "Bachillerato"
    mejor_rank = 1
    for txt in candidatos:
        pat, et = _patron_nivel_desde_texto(txt)
        rk = _nivel_orden_educativo(pat)
        if rk > mejor_rank:
            mejor_pat, mejor_et, mejor_rank = pat, et, rk
    return mejor_pat, mejor_et


def _analizar_perfil_cv_con_ia_local(
    perfil: Dict[str, Any],
    usuario_doc: Optional[Dict[str, Any]],
    catalogos: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Usa Ollama local para mapear el currículum y perfil MongoDB hacia los catálogos de Empléate Ya
    (`actividadEconomica`, situación laboral, conocimientos informáticos y descripción de experiencia).
    Incluye respaldo determinista ante entornos mock o sin catálogo.
    """
    u = usuario_doc or {}
    from Prueba_registrar_usuario import _quitar_acentos
    cats = catalogos or {}
    actividades = [
        str(x.get("descripcion") or "").strip()
        for x in (cats.get("actividadEconomica") or [])
        if str(x.get("descripcion") or "").strip()
    ]
    blob_cv = " ".join([
        str(perfil.get("titulo_profesional") or ""),
        str(perfil.get("resumen") or ""),
        " ".join(str(h) for h in (perfil.get("habilidades") or [])),
    ]).lower()

    # Respaldo determinista sólido
    area_def = "Otra"
    if any(k in blob_cv for k in ("soporte", "tecnic", "python", "software", "sistemas", "redes", "ti ", "informatic")):
        area_def = next(
            (a for a in actividades if "informatic" in _quitar_acentos(a) or "tecnologias" in _quitar_acentos(a)),
            "Informática / Tecnología",
        )
    elif any(k in blob_cv for k in ("psicolog", "rrhh", "recursos humanos", "reclut", "seleccion")):
        area_def = next((a for a in actividades if "recursos" in a.lower() or "administrativ" in a.lower()), "Administrativa")
    elif any(k in blob_cv for k in ("venta", "comerc", "cliente")):
        area_def = next((a for a in actividades if "comerc" in a.lower()), "Comercio")
    elif actividades:
        area_def = actividades[0]

    es_ti = any(k in blob_cv for k in ("software", "program", "python", "react", "javascript", "sistemas", "redes", "desarrollador"))
    soporta_ofimatica = any(
        k in blob_cv
        for k in (
            "office", "ofimatica", "ofimática", "word", "excel", "powerpoint",
            "rrhh", "recursos humanos", "psicolog", "auxiliar admin", "administracion de empresas",
            "administración de empresas", "contab", "atencion al cliente", "atención al cliente",
            "soporte tecnico", "soporte técnico",
        )
    )
    tipo_inf_def = "Desarrollador de Software" if (es_ti and not soporta_ofimatica) else "Aplicaciones de Oficina"
    sit_lab_def = "Empleado Buscando Mejorar" if any(
        isinstance(ex, dict) and any(w in str(ex.get("periodo") or "").lower() for w in ("actual", "presente"))
        for ex in (perfil.get("experiencia") or [])
    ) else "Desempleado"

    resultado: Dict[str, Any] = {
        "area_trabajo": area_def,
        "situacion_laboral": sit_lab_def,
        "tiempo_buscando": "Menos de 14 Días",
        "tipo_conocimiento_inf": tipo_inf_def,
        "nivel_informatica": str(u.get("nivel_informatica") or ("Avanzado" if (es_ti or soporta_ofimatica) else "Intermedio")),
        "descripcion_experiencia": str(perfil.get("resumen") or "").strip()[:500],
        "provincia_objetivo": str(u.get("provincia") or "Santo Domingo").strip(),
        "municipio_objetivo": str(u.get("ciudad") or "").strip(),
        "origen_ia": "reglas_cv",
        "modelo_ia": None,
    }

    if not actividades:
        return resultado

    try:
        from deepseek_client import resolver_modelo_deepseek
        from Pruebas_aplicar_vacantes import llamar_deepseek_json

        modelo = resolver_modelo_deepseek()
        sys_prompt = (
            "Eres un especialista en perfiles laborales de Empléate Ya (República Dominicana). "
            "Analiza el CV y datos del usuario y devuelve ÚNICAMENTE JSON válido seleccionando opciones "
            "exactas de los catálogos sin inventar títulos ni empresas."
        )
        user_prompt = json.dumps({
            "cv": {
                "titulo_profesional": perfil.get("titulo_profesional"),
                "resumen": str(perfil.get("resumen") or "")[:400],
                "habilidades": (perfil.get("habilidades") or [])[:12],
                "experiencia": (perfil.get("experiencia") or [])[:3],
                "educacion": (perfil.get("educacion") or [])[:3],
                "ubicacion": perfil.get("ubicacion"),
            },
            "datos_usuario": {
                "nivel_academico": u.get("nivel_academico"),
                "provincia": u.get("provincia"),
                "ciudad": u.get("ciudad"),
            },
            "catalogos_permitidos": {
                "actividadEconomica": actividades[:50],
                "situacionLaboralActual": ["Desempleado", "Empleado Buscando Mejorar", "Buscando Primer Empleo"],
                "tiempoBuscandoEmpleo": ["Menos de 14 Días", "De 15 Días a Un Mes", "De 1 a 3 Meses"],
                "tipoConocimientoInformatico": [
                    "Aplicaciones de Oficina (Word, Excel)",
                    "Desarrollador de Software",
                    "Administración de Sistemas",
                    "Administración de redes",
                ],
                "nivelConocimientoInformatico": ["Básico", "Intermedio", "Avanzado"],
            },
            "instrucciones_json": (
                'Responde JSON con claves: "area_trabajo", "situacion_laboral", "tiempo_buscando", '
                '"tipo_conocimiento_inf", "nivel_informatica", "descripcion_experiencia", "municipio_objetivo".'
            ),
        }, ensure_ascii=False)
        res_ia = llamar_deepseek_json(sys_prompt, user_prompt, timeout=22.0)
        if isinstance(res_ia, dict) and res_ia:
            for k_src, k_dst in (
                ("area_trabajo", "area_trabajo"),
                ("situacion_laboral", "situacion_laboral"),
                ("tiempo_buscando", "tiempo_buscando"),
                ("tipo_conocimiento_inf", "tipo_conocimiento_inf"),
                ("nivel_informatica", "nivel_informatica"),
                ("descripcion_experiencia", "descripcion_experiencia"),
                ("municipio_objetivo", "municipio_objetivo"),
            ):
                val = str(res_ia.get(k_src) or "").strip()
                if val:
                    resultado[k_dst] = val[:500]
            resultado["origen_ia"] = "deepseek"
            resultado["modelo_ia"] = str(res_ia.get("_modelo_usado") or modelo)
    except Exception:
        pass
    return resultado


def _normalizar_anio_fecha(periodo_o_fecha: Any, default_iso: str) -> str:
    """Extrae año/fecha inicial o final válida (`YYYY-MM-DD`) desde textos de experiencia o educación."""
    raw = str(periodo_o_fecha or "").strip()
    m_iso = re.search(r"(\d{4}-\d{2}-\d{2})", raw)
    if m_iso:
        return m_iso.group(1)
    m_yr = re.findall(r"(19\d{2}|20\d{2})", raw)
    if m_yr:
        return f"{m_yr[0]}-01-01"
    return default_iso


async def completar_perfil_y_curriculum_empleateya(
    page,
    perfil: Dict[str, Any],
    usuario_doc: Optional[Dict[str, Any]],
    reporte: Dict[str, Any],
    id_puesto_objetivo: Optional[str] = None,
    puesto_objetivo: Optional[str] = None,
    capturar_vistas_perfil: bool = True,
) -> Dict[str, Any]:
    """
    Asegura que el candidato tenga TODAS las pestañas del perfil y currículum sincronizadas
    en Empléate Ya (`/web/candidatos/perfil` y `/api/`) usando MongoDB + currículum + IA local (Ollama).
    """
    from Prueba_registrar_usuario import _capturar

    es_portal_live = "empleateya.mt.gob.do" in (EMPLEATEYA_WEB or "")
    if capturar_vistas_perfil:
        if es_portal_live:
            await _navegar_panel_empleateya(page, "candidatos/dashboard", ("Panel Principal",))
            await _capturar(page, "ey_02d_dashboard_autenticado.png", reporte)
        await _navegar_panel_empleateya(page, "candidatos/perfil", ("Mi Perfil",))
    elif es_portal_live:
        await _capturar(page, "ey_02d_dashboard_autenticado.png", reporte)

    u = usuario_doc or {}
    tel_digitos = re.sub(r"\D+", "", str(perfil.get("telefono") or u.get("telefono_whatsapp") or ""))
    if len(tel_digitos) == 11 and tel_digitos.startswith("1"):
        tel_digitos = tel_digitos[1:]
    if not (7 <= len(tel_digitos) <= 15):
        tel_digitos = ""

    # 0. Consultar catálogos en vivo antes de mapear con IA local (tolerante a mocks)
    catalogos_live = await page.evaluate("""async () => {
        let token = null;
        for (let i = 0; i < localStorage.length; i++) {
            const k = localStorage.key(i) || '';
            if (k.startsWith('oidc.user:')) {
                try {
                    const obj = JSON.parse(localStorage.getItem(k) || '{}');
                    if (obj && obj.access_token) { token = obj.access_token; break; }
                } catch (e) {}
            }
        }
        if (!token) return {};
        try {
            const r = await fetch('/api/conceptos/', { headers: { Authorization: 'Bearer ' + token } });
            if (!r.ok) return {};
            const j = await r.json();
            return j?.conceptos || j || {};
        } catch (e) {
            return {};
        }
    }""")

    ia_perfil = _analizar_perfil_cv_con_ia_local(perfil, u, catalogos_live)
    reporte["analisis_ia_perfil"] = {
        "area_trabajo": ia_perfil.get("area_trabajo"),
        "situacion_laboral": ia_perfil.get("situacion_laboral"),
        "tipo_conocimiento_inf": ia_perfil.get("tipo_conocimiento_inf"),
        "nivel_informatica": ia_perfil.get("nivel_informatica"),
        "origen_ia": ia_perfil.get("origen_ia"),
        "modelo_ia": ia_perfil.get("modelo_ia"),
    }

    nivel_patron, _ = _inferir_nivel_educativo_cv(perfil, str(u.get("nivel_academico") or ""))
    nivel_rank = _nivel_orden_educativo(nivel_patron)
    blob_cv = " ".join([
        str(perfil.get("titulo_profesional") or ""),
        str(perfil.get("resumen") or ""),
        " ".join(str(x) for x in (perfil.get("habilidades") or [])),
    ]).lower()
    es_perfil_ti = any(k in blob_cv for k in ("software", "program", "python", "react", "javascript", "sistemas", "redes", "desarrollador"))
    soporta_ofimatica = any(
        k in blob_cv
        for k in (
            "office", "ofimatica", "ofimática", "word", "excel", "powerpoint",
            "rrhh", "recursos humanos", "psicolog", "auxiliar admin", "administracion de empresas",
            "administración de empresas", "contab", "atencion al cliente", "atención al cliente",
            "soporte tecnico", "soporte técnico",
        )
    )

    habilidades_lista = [str(h).strip() for h in (perfil.get("habilidades") or []) if str(h).strip()]
    habilidades_str = ", ".join(habilidades_lista)[:440]
    desc_ia_base = str(ia_perfil.get("descripcion_experiencia") or perfil.get("resumen") or "").strip()

    experiencias_cv = []
    for exp in (perfil.get("experiencia") or [])[:3]:
        if not isinstance(exp, dict):
            continue
        puesto_exp = str(exp.get("puesto") or exp.get("cargo") or "").strip()
        empresa_exp = str(exp.get("empresa") or "").strip() or "Experiencia independiente"
        desc_raw = str(exp.get("descripcion") or "").strip()
        if not desc_raw or desc_raw.lower() == puesto_exp.lower():
            desc_raw = desc_ia_base or puesto_exp
        if habilidades_str and habilidades_str.lower() not in desc_raw.lower():
            desc_raw = f"{desc_raw} Habilidades: {habilidades_str}.".strip()
        periodo_exp = str(exp.get("periodo") or "")
        if puesto_exp or empresa_exp:
            experiencias_cv.append({
                "empresa": empresa_exp[:440],
                "posicion": (puesto_exp or "Profesional")[:440],
                "descripcionPosicion": (desc_raw or "Funciones del puesto.")[:950],
                "fechaInicio": _normalizar_anio_fecha(exp.get("fecha_inicio") or periodo_exp, "2020-01-01"),
                "fechaFinal": _normalizar_anio_fecha(exp.get("fecha_fin") or "", "2024-12-01") if not any(w in periodo_exp.lower() for w in ("actual", "presente", "current")) and not periodo_exp == "" else None,
            })

    educaciones_cv = []
    for ed in (perfil.get("educacion") or [])[:4]:
        if isinstance(ed, dict):
            titulo_ed = str(ed.get("titulo") or ed.get("grado") or ed.get("carrera") or "").strip()
            centro_ed = str(ed.get("institucion") or ed.get("centro") or "").strip()
            fecha_ed = str(ed.get("periodo") or ed.get("fecha") or "")
        else:
            titulo_ed = str(ed or "").strip()
            centro_ed = ""
            fecha_ed = ""
        if titulo_ed:
            ed_patron, _ = _patron_nivel_desde_texto(titulo_ed)
            educaciones_cv.append({
                "tituloObtenido": titulo_ed[:440],
                "centroAcademico": (centro_ed or "Institución Educativa")[:440],
                "nivelPatron": ed_patron,
                "fechaInicio": _normalizar_anio_fecha(fecha_ed, "2019-01-01"),
                "fechaFinal": _normalizar_anio_fecha(fecha_ed, "2023-06-01"),
                "enProceso": any(w in fecha_ed.lower() for w in ("actual", "cursando", "presente", "en curso")),
            })

    certificaciones_cv = []
    for cert in (perfil.get("certificaciones") or [])[:4]:
        if isinstance(cert, dict):
            t_cert = str(cert.get("titulo") or cert.get("nombre") or "").strip()
            inst_cert = str(cert.get("institucion") or cert.get("centro") or "Institución certificadora").strip()
            f_cert = str(cert.get("periodo") or cert.get("fecha") or "")
        else:
            t_cert = str(cert or "").strip()
            inst_cert = "Institución certificadora"
            f_cert = ""
        if t_cert:
            certificaciones_cv.append({
                "cursoTecnico": t_cert[:200],
                "centroAcademico": inst_cert[:300],
                "fechaInicio": _normalizar_anio_fecha(f_cert, "2022-01-01"),
                "fechaFinal": _normalizar_anio_fecha(f_cert, "2022-12-01"),
            })

    idiomas_txt = " ".join(str(x) for x in (perfil.get("idiomas") or [])) + " " + " ".join(str(x) for x in (u.get("idiomas") or [])) + " " + blob_cv
    incluir_ingles = any(k in idiomas_txt.lower() for k in ("ingl", "english", "biling"))

    genero_raw = str(u.get("genero") or perfil.get("genero") or "").strip().lower()
    sexo_texto = "Masculino" if genero_raw in ("m", "masculino", "hombre") else ("Femenino" if genero_raw in ("f", "femenino", "mujer") else "")
    fecha_iso = _normalizar_fecha_iso(u.get("fecha_nacimiento") or perfil.get("fecha_nacimiento"))
    nacionalidad_texto = " ".join(str(u.get("nacionalidad") or "").strip().split()).upper() or "DOMINICANA"
    correo_principal = str(perfil.get("email") or u.get("correo_vacantes") or "").strip().lower()
    enlaces = perfil.get("enlaces") if isinstance(perfil.get("enlaces"), dict) else {}
    linkedin_url = str(enlaces.get("linkedin") or u.get("url_linkedin") or "").strip()

    sync_payload = {
        "objetivo": (perfil.get("resumen") or perfil.get("titulo_profesional") or "Profesional con interés en desarrollarme y aportar valor en el área laboral.").strip()[:480],
        "puedeViajarInterior": bool(u.get("puede_viajar_interior")),
        "puedeViajarExtranjero": bool(u.get("puede_viajar_extranjero")),
        "vehiculoPropio": bool(u.get("vehiculo_propio")),
        "nivelInformaticaTexto": str(ia_perfil.get("nivel_informatica") or u.get("nivel_informatica") or ("Avanzado" if (es_perfil_ti or soporta_ofimatica) else "Intermedio")),
        "tipoConocimientoTexto": str(ia_perfil.get("tipo_conocimiento_inf") or ("Desarrollador de Software" if (es_perfil_ti and not soporta_ofimatica) else "Aplicaciones de Oficina")),
        "soportaOfimatica": soporta_ofimatica,
        "esPerfilTi": es_perfil_ti,
        "idPuestoObjetivo": str(id_puesto_objetivo or "").strip(),
        "puestoObjetivo": str(puesto_objetivo or "").strip(),
        "disponibilidadTexto": str(u.get("disponibilidad_inicio") or "Inmediata"),
        "horarioTexto": str(u.get("horario_disponible") or "Indiferente"),
        "jornadaTexto": str(u.get("jornada_trabajo") or "Completa"),
        "nivelEducativoPatron": nivel_patron,
        "nivelEducativoRank": nivel_rank,
        "estadoCivilTexto": str(u.get("estado_civil") or "Soltero"),
        "sexoTexto": sexo_texto,
        "fechaNacimientoIso": f"{fecha_iso}T00:00:00" if fecha_iso else "",
        "nacionalidadTexto": nacionalidad_texto,
        "correoPrincipal": correo_principal,
        "telefonoDigitos": tel_digitos,
        "linkedinUrl": linkedin_url,
        "habilidadesTecnicas": habilidades_str,
        "areaTrabajoTexto": str(ia_perfil.get("area_trabajo") or ""),
        "situacionLaboralTexto": str(ia_perfil.get("situacion_laboral") or "Desempleado"),
        "tiempoBuscandoTexto": str(ia_perfil.get("tiempo_buscando") or "Menos de 14 Días"),
        "salarioMinimoTexto": str(u.get("salario_minimo") or ""),
        "provinciaTexto": str(ia_perfil.get("provincia_objetivo") or u.get("provincia") or "Santo Domingo").strip(),
        "municipioTexto": str(ia_perfil.get("municipio_objetivo") or u.get("ciudad") or "").strip(),
        "sectorTexto": str(u.get("sector") or "").strip(),
        "calleTexto": str(u.get("direccion_calle") or "").strip(),
        "experiencias": experiencias_cv,
        "educaciones": educaciones_cv,
        "certificaciones": certificaciones_cv,
        "incluirIngles": incluir_ingles,
    }

    estado_api = await page.evaluate("""async (cfg) => {
        let token = null;
        for (let i = 0; i < localStorage.length; i++) {
            const k = localStorage.key(i) || '';
            if (k.startsWith('oidc.user:')) {
                try {
                    const obj = JSON.parse(localStorage.getItem(k) || '{}');
                    if (obj && obj.access_token) { token = obj.access_token; break; }
                } catch (e) {}
            }
        }
        if (!token) return {ok: false, motivo: 'sin_token_oidc'};
        const headers = { 'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json' };
        const norm = s => String(s || '').normalize('NFD').replace(/[\\u0300-\\u036f]/g, '').toLowerCase().trim();
        const matchCod = (lista, target, fallbackCod) => {
            if (!Array.isArray(lista)) return fallbackCod;
            const tgt = norm(target);
            if (tgt) {
                const exact = lista.find(x => norm(x.descripcion || x.nombre) === tgt);
                if (exact && exact.codigo !== undefined) return exact.codigo;
                const partial = lista.find(x => {
                    const d = norm(x.descripcion || x.nombre);
                    return d && (d.includes(tgt) || tgt.includes(d));
                });
                if (partial && partial.codigo !== undefined) return partial.codigo;
            }
            return fallbackCod;
        };
        const matchTerr = (lista, target, fallbackIdx = 0) => {
            if (!Array.isArray(lista) || lista.length === 0) return null;
            const tgt = norm(target);
            if (tgt) {
                const exact = lista.find(x => norm(x.descripcion || x.nombre) === tgt);
                if (exact) return exact;
                const partial = lista.find(x => {
                    const d = norm(x.descripcion || x.nombre);
                    return d && (d.includes(tgt) || tgt.includes(d));
                });
                if (partial) return partial;
            }
            return lista[fallbackIdx] || lista[0];
        };

        try {
            const pResp = await fetch('/api/perfil/', { headers });
            if (!pResp.ok) return {ok: false, status: pResp.status};
            let data = await pResp.json();
            const cand = data?.candidato || {};
            const usr = data?.usuario || {};
            const idUsuario = usr.id || cand.idUsuario || null;
            const idCandidato = cand.id || null;
            const acciones = [];

            let c = {};
            try {
                const cResp = await fetch('/api/conceptos/', { headers });
                if (cResp.ok) {
                    const cJson = await cResp.json();
                    c = cJson?.conceptos || cJson || {};
                }
            } catch (e) {}

            // Si hay vacante objetivo, consultar su perfil requerido para ajustar campos compatibles del CV
            let reqPuesto = null;
            if (cfg.idPuestoObjetivo) {
                try {
                    const qResp = await fetch('/api/puestos/?pageIndex=0&pageSize=5&filters=' + encodeURIComponent(JSON.stringify({id: cfg.idPuestoObjetivo})), { headers });
                    if (qResp.ok) {
                        const qJson = await qResp.json();
                        reqPuesto = (qJson?.data || [])[0]?.puesto || null;
                    }
                } catch (e) {}
            }

            // 1. Completar TODOS los datos básicos del perfil en /api/perfil/
            if (idCandidato && idUsuario) {
                const putPerfil = {};
                let cambioPerfil = false;

                if (!cand.fechaNacimiento && cfg.fechaNacimientoIso) {
                    putPerfil.fechaNacimiento = cfg.fechaNacimientoIso;
                    cambioPerfil = true;
                }
                if (!cand.sexo && cfg.sexoTexto) {
                    const codSexo = matchCod(c.sexo, cfg.sexoTexto, undefined);
                    if (codSexo !== undefined) {
                        putPerfil.sexo = codSexo;
                        cambioPerfil = true;
                    }
                }
                if (!cand.nacionalidad && cfg.nacionalidadTexto) {
                    const codNac = matchCod(c.nacionalidad, cfg.nacionalidadTexto, undefined);
                    if (codNac !== undefined) {
                        putPerfil.nacionalidad = codNac;
                        cambioPerfil = true;
                    }
                }
                if (!cand.estadoCivil) {
                    const codEC = matchCod(c.estadoCivil, cfg.estadoCivilTexto, 27);
                    if (codEC !== undefined) {
                        putPerfil.estadoCivil = codEC;
                        cambioPerfil = true;
                    }
                }
                const codNE = matchCod(c.nivelAcademico, cfg.nivelEducativoPatron, 4759);
                const rankActual = (() => {
                    const hit = Array.isArray(c.nivelAcademico) ? c.nivelAcademico.find(x => x.codigo === cand.maximoNivelEducativo) : null;
                    const d = norm(hit ? (hit.descripcion || hit.nombre) : '');
                    if (d.includes('doctor')) return 5;
                    if (d.includes('maestr')) return 4;
                    if (d.includes('grado') || d.includes('licenc') || d.includes('ingenier')) return 3;
                    if (d.includes('tecnic')) return 2;
                    return cand.maximoNivelEducativo ? 1 : 0;
                })();
                if (codNE !== undefined && (!cand.maximoNivelEducativo || (cfg.nivelEducativoRank >= rankActual && String(cand.maximoNivelEducativo) !== String(codNE)))) {
                    putPerfil.maximoNivelEducativo = codNE;
                    cambioPerfil = true;
                }
                if (!cand.telefonoPrincipal && cfg.telefonoDigitos) {
                    putPerfil.telefonoPrincipal = cfg.telefonoDigitos;
                    cambioPerfil = true;
                }
                if (!cand.correoPrincipal && cfg.correoPrincipal) {
                    putPerfil.correoPrincipal = cfg.correoPrincipal;
                    cambioPerfil = true;
                }
                if (cfg.habilidadesTecnicas && String(cand.habilidadesTecnicas || '').trim() !== cfg.habilidadesTecnicas) {
                    putPerfil.habilidadesTecnicas = cfg.habilidadesTecnicas;
                    cambioPerfil = true;
                }

                if (cambioPerfil) {
                    // Preservar campos existentes no nulos del candidato para que PUT no los limpie
                    const payloadPerfil = {};
                    for (const [k, v] of Object.entries(cand)) {
                        if (v !== null && v !== undefined && v !== '') payloadPerfil[k] = v;
                    }
                    Object.assign(payloadPerfil, putPerfil, { id: idCandidato, idUsuario });
                    const r1 = await fetch('/api/perfil/', { method: 'PUT', headers, body: JSON.stringify(payloadPerfil) });
                    acciones.push({step: 'perfil_basico', status: r1.status, campos: Object.keys(putPerfil)});
                }
            }

            // Resolver territorio (Provincia / Municipio) para Curriculum y Dirección
            let provObj = null;
            let muniObj = null;
            let distObj = null;
            let secObj = null;
            try {
                const dtResp = await fetch('/api/conceptos/divisionesTerritoriales/', { headers });
                if (dtResp.ok) {
                    const dt = await dtResp.json();
                    const provs = Array.isArray(dt?.provincias) ? dt.provincias : [];
                    provObj = matchTerr(provs, cfg.provinciaTexto);
                    if (provObj && provObj.id) {
                        const mResp = await fetch(`/api/conceptos/divisionesTerritoriales/${provObj.id}`, { headers });
                        if (mResp.ok) {
                            const munis = await mResp.json();
                            if (Array.isArray(munis) && munis.length > 0) {
                                muniObj = matchTerr(munis, cfg.municipioTexto || cfg.sectorTexto || cfg.provinciaTexto);
                                if (muniObj && muniObj.id) {
                                    const dResp = await fetch(`/api/conceptos/divisionesTerritoriales/${muniObj.id}`, { headers });
                                    if (dResp.ok) {
                                        const dists = await dResp.json();
                                        if (Array.isArray(dists) && dists.length > 0) distObj = dists[0];
                                    }
                                    if (distObj && distObj.id) {
                                        const sResp = await fetch(`/api/conceptos/divisionesTerritoriales/${distObj.id}`, { headers });
                                        if (sResp.ok) {
                                            const secs = await sResp.json();
                                            if (Array.isArray(secs) && secs.length > 0) secObj = secs[0];
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            } catch (e) {}

            // 2. Completar/ajustar TODA la pestaña Información Adicional (/api/Curriculum)
            const curr = data?.curriculum || {};
            let desiredTipoInf = matchCod(c.tipoConocimientoInformatico, cfg.tipoConocimientoTexto, 412);
            if (reqPuesto && reqPuesto.conocimientoInformatica && reqPuesto.tipoConocimientoInformatico) {
                const reqInf = Number(reqPuesto.tipoConocimientoInformatico);
                if (reqInf === 412 && cfg.soportaOfimatica) desiredTipoInf = 412;
                else if ([375, 376, 380, 413, 415].includes(reqInf) && cfg.esPerfilTi) desiredTipoInf = reqInf;
            }
            let desiredNivInf = matchCod(c.nivelConocimientoInformatico, cfg.nivelInformaticaTexto, 379);
            if (reqPuesto && reqPuesto.gradoConocimientoInform && (cfg.soportaOfimatica || cfg.esPerfilTi)) {
                desiredNivInf = reqPuesto.gradoConocimientoInform;
            }
            const codArea = matchCod(c.actividadEconomica, cfg.areaTrabajoTexto, curr.areaATrabajar || undefined);
            const codSitLab = curr.situacionLaboralAct || matchCod(c.situacionLaboralActual, cfg.situacionLaboralTexto, 306);
            const codTiempoBusq = curr.tiempoBuscandoEmpleo || matchCod(c.tiempoBuscandoEmpleo, cfg.tiempoBuscandoTexto, 290);
            const codVia = curr.viaEnterarse || matchCod(c.viaEnterarse, 'Otro', 363);
            const codSalMin = (curr.salarioMinimo !== null && curr.salarioMinimo !== undefined) ? curr.salarioMinimo : 0;
            const codRangoSal = curr.rangoSalario || (cfg.salarioMinimoTexto ? matchCod(c.salario, cfg.salarioMinimoTexto, undefined) : undefined);
            const provDesea = curr.provinciaDeseaTrabajar || (provObj ? provObj.id : undefined);
            const muniDesea = curr.municipioDeseaTrabajar || (muniObj ? muniObj.id : undefined);

            const faltaCurr = (
                !curr.id
                || !curr.objetivo
                || (cfg.objetivo && curr.objetivo !== cfg.objetivo)
                || !curr.disponibilidadInicio
                || !curr.horarioDisponible
                || !curr.jornadaTrabajo
                || !curr.nivelInformatica
                || (codArea !== undefined && String(curr.areaATrabajar || '') !== String(codArea))
                || !curr.situacionLaboralAct
                || !curr.tiempoBuscandoEmpleo
                || curr.salarioMinimo === null
                || curr.salarioMinimo === undefined
                || (!curr.provinciaDeseaTrabajar && provDesea !== undefined)
                || (desiredTipoInf !== undefined && String(curr.tipoConocimientoInf || '') !== String(desiredTipoInf))
                || (desiredNivInf !== undefined && String(curr.nivelInformatica || '') !== String(desiredNivInf))
            );
            if (idUsuario && faltaCurr) {
                const payloadCurr = {};
                for (const [k, v] of Object.entries(curr)) {
                    if (v !== null && v !== undefined) payloadCurr[k] = v;
                }
                Object.assign(payloadCurr, {
                    id: curr.id || 0,
                    idUsuario,
                    objetivo: cfg.objetivo || curr.objetivo,
                    puedeViajarInterior: Boolean(curr.puedeViajarInterior ?? cfg.puedeViajarInterior),
                    puedeViajarExtranjero: Boolean(curr.puedeViajarExtranjero ?? cfg.puedeViajarExtranjero),
                    vehiculoPropio: Boolean(curr.vehiculoPropio ?? cfg.vehiculoPropio),
                    emprendeEmpresa: Boolean(curr.emprendeEmpresa ?? false),
                    disponibilidadInicio: curr.disponibilidadInicio || matchCod(c.disponibilidadInicio, cfg.disponibilidadTexto, 344),
                    horarioDisponible: curr.horarioDisponible || matchCod(c.horario, cfg.horarioTexto, 327),
                    jornadaTrabajo: curr.jornadaTrabajo || matchCod(c.tipoJornada, cfg.jornadaTexto, 85),
                    nivelInformatica: desiredNivInf || curr.nivelInformatica || 378,
                    tipoConocimientoInf: String(desiredTipoInf || curr.tipoConocimientoInf || 412),
                    salarioMinimo: codSalMin,
                    ...(codArea !== undefined ? { areaATrabajar: codArea } : {}),
                    ...(codSitLab !== undefined ? { situacionLaboralAct: codSitLab } : {}),
                    ...(codTiempoBusq !== undefined ? { tiempoBuscandoEmpleo: codTiempoBusq } : {}),
                    ...(codVia !== undefined ? { viaEnterarse: codVia } : {}),
                    ...(codRangoSal !== undefined ? { rangoSalario: codRangoSal } : {}),
                    ...(provDesea !== undefined ? { provinciaDeseaTrabajar: provDesea } : {}),
                    ...(muniDesea !== undefined ? { municipioDeseaTrabajar: muniDesea } : {}),
                });
                const r2 = await fetch('/api/Curriculum', { method: 'PUT', headers, body: JSON.stringify(payloadCurr) });
                acciones.push({step: 'curriculum', status: r2.status});
            }

            // 3. Completar Dirección (/api/DireccionesEntidades/) si falta
            if (cand.rowid && provObj && (!data?.direccion || !data.direccion.idProvincia)) {
                try {
                    const bodyDir = {
                        entidad: cand.rowid,
                        tipoEntidad: 3,
                        idProvincia: provObj.id,
                        ...(muniObj ? { idMunicipio: muniObj.id } : {}),
                        ...(distObj ? { idDistritoMunicipal: distObj.id } : {}),
                        ...(secObj ? { idSeccion: secObj.id } : {}),
                        ...(cfg.calleTexto ? { calle: cfg.calleTexto } : {}),
                    };
                    if (data?.direccion?.id) {
                        bodyDir.id = data.direccion.id;
                        const rd = await fetch(`/api/DireccionesEntidades/${data.direccion.id}`, { method: 'PUT', headers, body: JSON.stringify(bodyDir) });
                        acciones.push({step: 'direccion_put', status: rd.status});
                    } else {
                        const rd = await fetch('/api/DireccionesEntidades/', { method: 'POST', headers, body: JSON.stringify(bodyDir) });
                        acciones.push({step: 'direccion_post', status: rd.status});
                    }
                } catch (e) {}
            }

            // 4. Información de Contacto adicional (/api/Contactos) desde CV/MongoDB
            try {
                const tiposResp = await fetch('/api/TiposContactos', { headers });
                if (tiposResp.ok) {
                    const tiposLista = await tiposResp.json();
                    const contExist = Array.isArray(data?.contactos) ? data.contactos : [];
                    if (Array.isArray(tiposLista) && idUsuario) {
                        const agregarContacto = async (matchKeys, valor) => {
                            if (!valor) return;
                            const tipoObj = tiposLista.find(t => matchKeys.some(k => norm(t.descripcion || t.nombre).includes(k)));
                            if (!tipoObj) return;
                            const yaExiste = contExist.some(x => String(x.tipo) === String(tipoObj.id) || norm(x.valor) === norm(valor));
                            if (yaExiste) return;
                            const rc = await fetch('/api/Contactos', {
                                method: 'POST',
                                headers,
                                body: JSON.stringify({ idUsuario, tipo: tipoObj.id, valor: String(valor).slice(0, 200) }),
                            });
                            acciones.push({step: 'contacto', tipo: tipoObj.descripcion || tipoObj.id, status: rc.status});
                            contExist.push({ tipo: tipoObj.id, valor });
                        };
                        await agregarContacto(['celular', 'movil', 'tel'], cfg.telefonoDigitos);
                        await agregarContacto(['correo', 'email', 'mail'], cfg.correoPrincipal);
                        if (cfg.linkedinUrl) await agregarContacto(['linkedin', 'red', 'web'], cfg.linkedinUrl);
                    }
                }
            } catch (e) {}

            // 5. Experiencias laborales del CV (crear faltantes o enriquecer descripción genérica)
            const expsExist = Array.isArray(data?.experienciasLaborales) ? data.experienciasLaborales : [];
            const expsNorm = new Map(expsExist.map(x => [norm(x.posicion || ''), x]));
            if (idUsuario && Array.isArray(cfg.experiencias) && cfg.experiencias.length > 0) {
                for (const exp of cfg.experiencias) {
                    const existingExp = expsNorm.get(norm(exp.posicion));
                    if (existingExp) {
                        const dAct = norm(existingExp.descripcionPosicion || '');
                        if ((!dAct || dAct === norm(existingExp.posicion)) && exp.descripcionPosicion && dAct !== norm(exp.descripcionPosicion)) {
                            const bodyExpUpd = { ...existingExp, idUsuario, ...(idCandidato ? { idCandidato } : {}), descripcionPosicion: exp.descripcionPosicion };
                            const r3u = await fetch(`/api/experienciasLaborales/${existingExp.id}`, { method: 'PUT', headers, body: JSON.stringify(bodyExpUpd) });
                            acciones.push({step: 'experiencia_update', status: r3u.status});
                        }
                        continue;
                    }
                    const bodyExp = {
                        idUsuario,
                        ...(idCandidato ? { idCandidato } : {}),
                        empresa: exp.empresa,
                        posicion: exp.posicion,
                        descripcionPosicion: exp.descripcionPosicion,
                        fechaInicio: exp.fechaInicio,
                    };
                    if (exp.fechaFinal) bodyExp.fechaFinal = exp.fechaFinal;
                    const r3 = await fetch('/api/experienciasLaborales/', { method: 'POST', headers, body: JSON.stringify(bodyExp) });
                    acciones.push({step: 'experiencia', status: r3.status});
                    expsNorm.set(norm(exp.posicion), bodyExp);
                }
            }

            // 6. Formaciones académicas reales faltantes del CV elegido (sin duplicar existentes)
            const formsExist = Array.isArray(data?.formacionesAcademicas) ? data.formacionesAcademicas : [];
            const formsNorm = new Set(formsExist.map(x => norm(x.tituloObtenido || '')));
            if (idUsuario && Array.isArray(cfg.educaciones) && cfg.educaciones.length > 0) {
                const codTipo = matchCod(c.tipoFormacionAcademica, 'Formación Academica', 331);
                const codPais = matchCod(c.pais, 'República Dominicana', undefined);
                for (const ed of cfg.educaciones) {
                    if (formsNorm.has(norm(ed.tituloObtenido))) continue;
                    const codNivelEd = matchCod(c.nivelAcademico, ed.nivelPatron || cfg.nivelEducativoPatron, 4759);
                    const bodyEd = {
                        idUsuario,
                        ...(idCandidato ? { idCandidato } : {}),
                        tipoFormacion: codTipo,
                        nivelAcademico: codNivelEd,
                        tituloObtenido: ed.tituloObtenido,
                        centroAcademico: ed.centroAcademico,
                        fechaInicio: ed.fechaInicio,
                        fechaFinal: ed.fechaFinal,
                        enProceso: Boolean(ed.enProceso),
                        graduado: !ed.enProceso,
                        ...(codPais !== undefined ? { pais: codPais } : {}),
                    };
                    const r4 = await fetch('/api/formacionesAcademicas/', { method: 'POST', headers, body: JSON.stringify(bodyEd) });
                    acciones.push({step: 'formacion', status: r4.status});
                    formsNorm.add(norm(ed.tituloObtenido));
                }
            }

            // 7. Formaciones técnicas desde certificaciones reales del CV
            const ftExist = Array.isArray(data?.formacionesTecnicas) ? data.formacionesTecnicas : [];
            const ftNorm = new Set(ftExist.map(x => norm(x.curso || x.nombre || '')));
            if (idUsuario && Array.isArray(cfg.certificaciones) && cfg.certificaciones.length > 0) {
                for (const cert of cfg.certificaciones) {
                    if (ftNorm.has(norm(cert.cursoTecnico))) continue;
                    const cursoObj = Array.isArray(c.cursosTecnicos)
                        ? c.cursosTecnicos.find(x => norm(x.descripcion).includes(norm(cert.cursoTecnico)))
                        : null;
                    const bodyFt = {
                        idUsuario,
                        ...(idCandidato ? { idCandidato } : {}),
                        ...(cursoObj ? { idCurso: cursoObj.codigo } : {}),
                        curso: cert.cursoTecnico,
                        centroAcademico: cert.centroAcademico,
                        fechaInicio: cert.fechaInicio,
                        fechaFinal: cert.fechaFinal,
                    };
                    try {
                        const rft = await fetch('/api/formacionesTecnicas/', { method: 'POST', headers, body: JSON.stringify(bodyFt) });
                        acciones.push({step: 'formacion_tecnica', status: rft.status});
                    } catch (e) {}
                }
            }

            // 8. Idiomas (asegurar Español nativo si no está registrado)
            const idiomsExist = Array.isArray(data?.idiomas) ? data.idiomas : [];
            const codEs = matchCod(c.idiomas, 'Español', 36);
            const codNativo = matchCod(c.nivelIdioma, 'Nativo', 41);
            if (idUsuario && !idiomsExist.some(x => x.idioma === codEs)) {
                const r5 = await fetch('/api/idiomasCandidatos/', {
                    method: 'POST',
                    headers,
                    body: JSON.stringify({
                        idUsuario,
                        idioma: codEs,
                        nivelHablado: codNativo,
                        nivelEscrito: codNativo,
                        nivelLectura: codNativo,
                    }),
                });
                acciones.push({step: 'idioma_es', status: r5.status});
            }
            if (idUsuario && cfg.incluirIngles) {
                const codEn = matchCod(c.idiomas, 'Inglés', 31);
                const codInt = matchCod(c.nivelIdioma, 'Intermedio', 39);
                if (!idiomsExist.some(x => x.idioma === codEn)) {
                    const r6 = await fetch('/api/idiomasCandidatos/', {
                        method: 'POST',
                        headers,
                        body: JSON.stringify({
                            idUsuario,
                            idioma: codEn,
                            nivelHablado: codInt,
                            nivelEscrito: codInt,
                            nivelLectura: codInt,
                        }),
                    });
                    acciones.push({step: 'idioma_en', status: r6.status});
                }
            }

            // Releer /api/perfil/ si realizamos mutaciones para retornar resumen actualizado SIN PII
            if (acciones.length > 0) {
                const pResp2 = await fetch('/api/perfil/', { headers });
                if (pResp2.ok) data = await pResp2.json();
            }

            const currFin = data?.curriculum || {};
            const candFin = data?.candidato || {};
            return {
                ok: true,
                idCandidato: candFin.id || null,
                idUsuario: data?.usuario?.id || null,
                tieneFechaNacimiento: Boolean(candFin.fechaNacimiento),
                sexo: candFin.sexo || null,
                nacionalidad: candFin.nacionalidad || null,
                tieneTelefonoPrincipal: Boolean(candFin.telefonoPrincipal),
                tieneCorreoPrincipal: Boolean(candFin.correoPrincipal),
                habilidadesTecnicas: candFin.habilidadesTecnicas || null,
                estadoCivil: candFin.estadoCivil || null,
                maximoNivelEducativo: candFin.maximoNivelEducativo || null,
                curriculumId: currFin.id || null,
                areaATrabajar: currFin.areaATrabajar || null,
                situacionLaboralAct: currFin.situacionLaboralAct || null,
                curriculumCompleto: Boolean(currFin.id && currFin.disponibilidadInicio && currFin.horarioDisponible && currFin.jornadaTrabajo),
                tieneDireccion: Boolean(data?.direccion && data.direccion.idProvincia),
                contactosCount: Array.isArray(data?.contactos) ? data.contactos.length : 0,
                formacionesCount: Array.isArray(data?.formacionesAcademicas) ? data.formacionesAcademicas.length : 0,
                formacionesTecnicasCount: Array.isArray(data?.formacionesTecnicas) ? data.formacionesTecnicas.length : 0,
                experienciasCount: Array.isArray(data?.experienciasLaborales) ? data.experienciasLaborales.length : 0,
                idiomasCount: Array.isArray(data?.idiomas) ? data.idiomas.length : 0,
                acciones,
            };
        } catch (e) {
            return {ok: false, error: String(e)};
        }
    }""", sync_payload)

    # Refrescar vista Angular de /web/candidatos/perfil vía menú lateral solo cuando se solicitan capturas de perfil
    if capturar_vistas_perfil:
        if es_portal_live:
            try:
                await _navegar_panel_empleateya(page, "candidatos/dashboard", ("Panel Principal",))
                await _navegar_panel_empleateya(page, "candidatos/perfil", ("Mi Perfil",))
                await page.locator("input[formcontrolname='fechaNacimiento']").first.wait_for(state="visible", timeout=10000)
                await page.wait_for_timeout(1200)
            except Exception:
                await page.wait_for_timeout(1000)
        await _capturar_enmascarado(page, "ey_03_perfil_interno.png", reporte)

        if es_portal_live:
            for tab_texto, img_name in (
                ("Información Adicional", "ey_03_perfil_adicional.png"),
                ("Dirección", "ey_03_perfil_direccion.png"),
            ):
                try:
                    tab_loc = page.locator(f"mat-tab-header [role='tab']:has-text('{tab_texto}'), mat-tab-header .mat-tab-label:has-text('{tab_texto}')").first
                    if await tab_loc.count() > 0:
                        await tab_loc.scroll_into_view_if_needed()
                        await tab_loc.click()
                        await page.wait_for_timeout(900)
                        await _capturar_enmascarado(page, img_name, reporte)
                except Exception:
                    pass
            try:
                if await _navegar_panel_empleateya(page, "candidatos/curriculum", ("Curriculum",)):
                    await page.wait_for_timeout(1500)
                    await _capturar_enmascarado(page, "ey_03_curriculum_vista.png", reporte, full_page=True)
            except Exception:
                pass

    reporte["perfil_api_empleateya"] = estado_api
    return {"completado": bool(isinstance(estado_api, dict) and estado_api.get("ok")), "estado_api": estado_api}


async def asegurar_cuenta_y_sesion_empleateya(
    email: Optional[str] = None,
    password: Optional[str] = None,
    headless: bool = False,
    storage_state_path: Optional[str] = None,
    usuario_id: str = "default_user",
    usuario_doc: Optional[Dict[str, Any]] = None,
    solo_validar_formulario: bool = False,
    perfil_override: Optional[Dict[str, Any]] = None,
    id_puesto_objetivo: Optional[str] = None,
    puesto_objetivo: Optional[str] = None,
    descripcion_objetivo: Optional[str] = None,
    context_externo: Any = None,
    page_externa: Any = None,
    capturar_vistas_perfil: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Reutiliza sesión, inicia sesión por Cédula/Pasaporte o registra cuenta nueva en `empleateya.mt.gob.do`.
    Si se pasan `context_externo` y `page_externa`, opera dentro de esa misma ventana abierta sin abrir un segundo navegador.
    Nunca fabrica documentos de identidad: si faltan en MongoDB devuelve `perfil_plataforma_pendiente`.
    """
    from playwright.async_api import async_playwright
    from Prueba_registrar_usuario import (
        DEFAULT_EMAIL,
        _capturar,
        _guardar_estado_plataforma_mongodb,
        _guardar_storage_state,
        buscar_enlace_validacion_gmail_oauth,
        cargar_perfil_cv,
        detectar_bloqueo_antibot,
        lanzar_chromium_seguro,
        obtener_ids_previos_td_oauth,
        obtener_o_crear_credencial_plataforma,
        obtener_paths_plataforma_usuario,
    )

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

    default_state_usuario, _ = obtener_paths_plataforma_usuario(uid, plataforma="empleateya")
    state_path_final = storage_state_path or default_state_usuario
    clave_manual = str((usuario_doc or {}).get("clave_empleateya") or "").strip() or None
    password_final = obtener_o_crear_credencial_plataforma(
        usuario_id=uid,
        email=email_objetivo,
        password_explicita=password or clave_manual,
        plataforma="empleateya",
        usuario_doc=usuario_doc,
    )
    perfil = perfil_override or cargar_perfil_cv(
        email_objetivo,
        usuario_id=uid,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto_objetivo,
        descripcion_objetivo=descripcion_objetivo,
    )
    faltantes, datos_reg = validar_requisitos_registro_empleateya(usuario_doc, perfil)

    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get("empleateya") or {}
    plat_regs_map = (usuario_doc or {}).get("plataformas_registradas")
    if isinstance(plat_regs_map, dict) and "empleateya" in plat_regs_map:
        cuenta_en_bd = bool(plat_regs_map.get("empleateya"))
    else:
        cuenta_en_bd = bool(plat_guardada.get("registrada"))

    reporte: Dict[str, Any] = {
        "usuario_id": uid,
        "plataforma": "empleateya",
        "nombre_portal": "Empléate Ya",
        "email": email_objetivo,
        "candidato": perfil["nombre_completo"],
        "cv_usado": {
            "cv_id": perfil.get("cv_id"),
            "cv_nombre": perfil.get("cv_nombre"),
            "cv_alternativo_seleccionado": bool(perfil.get("cv_alternativo_seleccionado")),
            "cv_motivo_ia": perfil.get("cv_motivo_ia") or "",
        },
        "estado": "iniciando",
        "ya_registrado": cuenta_en_bd,
        "cuenta_creada": False,
        "reutilizo_estado_guardado": False,
        "correo_validado": False,
        "perfil_plataforma_completo": False,
        "faltantes": [],
        "url_final": None,
        "storage_state": state_path_final,
        "capturas": [],
        "pasos": [],
    }

    if faltantes:
        reporte["estado"] = "perfil_plataforma_pendiente"
        reporte["faltantes"] = faltantes
        reporte["detalle"] = (
            "Empléate Ya requiere Tipo de documento (Cédula o Pasaporte), Número de documento (sin guiones), "
            f"Nacionalidad, Género y Fecha de nacimiento. Faltan: {', '.join(faltantes)}."
        )
        return reporte

    async def _ejecutar_en_contexto(context, page) -> Dict[str, Any]:
        def _persistir_estado_mongo_ey(clave_a_guardar: Optional[str] = None) -> None:
            _guardar_estado_plataforma_mongodb(
                uid,
                "empleateya",
                reporte,
                email_objetivo,
                EMPLEATEYA_BASE,
                state_path_final,
                clave_usada=clave_a_guardar,
                nombre_portal="Empléate Ya",
            )

        async def _finalizar_sesion_ey(
            estado_exito: str,
            *,
            capt_vistas: bool,
            clave_a_guardar: Optional[str] = None,
        ) -> Dict[str, Any]:
            await _guardar_storage_state(context, state_path_final)
            await completar_perfil_y_curriculum_empleateya(
                page,
                perfil,
                usuario_doc,
                reporte,
                id_puesto_objetivo=id_puesto_objetivo,
                puesto_objetivo=puesto_objetivo,
                capturar_vistas_perfil=capt_vistas,
            )
            reporte["perfil_plataforma_completo"] = True
            reporte["estado"] = estado_exito
            reporte["url_final"] = page.url
            await _guardar_storage_state(context, state_path_final)
            _persistir_estado_mongo_ey(clave_a_guardar=clave_a_guardar)
            return reporte

        async def _resolver_cuenta_existente_via_login(detalle_previo: str = "") -> Dict[str, Any]:
            if not _es_url_login_oidc_valida_empleateya(page.url):
                if "/idp/account/register" in page.url.lower():
                    login_link = page.locator(
                        "a[href*='Account/Login' i]:visible, a:has-text('INICIAR SESIÓN'):visible, a:has-text('Iniciar sesión'):visible"
                    ).first
                    if await login_link.count() > 0:
                        await login_link.click()
                        await page.wait_for_load_state("networkidle")
                if await _asegurar_entrada_login_oidc_empleateya(page):
                    reporte["ya_registrado"] = True
                    reporte["correo_validado"] = True
                    capt_vistas = bool(capturar_vistas_perfil) if capturar_vistas_perfil is not None else True
                    return await _finalizar_sesion_ey(
                        "cuenta_existente_reutilizada",
                        capt_vistas=capt_vistas,
                        clave_a_guardar=password_final,
                    )

            bloq_login_prev = await detectar_bloqueo_antibot(page)
            if bloq_login_prev:
                reporte["estado"] = "bloqueado_antibot"
                reporte["detalle"] = bloq_login_prev
                reporte["url_final"] = page.url
                _persistir_estado_mongo_ey()
                return reporte

            autenticado_rec, err_login_rec = await _intentar_login_empleateya(page, datos_reg, password_final, reporte)
            if autenticado_rec:
                reporte["ya_registrado"] = True
                reporte["correo_validado"] = True
                capt_vistas = bool(capturar_vistas_perfil) if capturar_vistas_perfil is not None else True
                return await _finalizar_sesion_ey(
                    "cuenta_existente_autenticada",
                    capt_vistas=capt_vistas,
                    clave_a_guardar=password_final,
                )

            bloq_post_login = await detectar_bloqueo_antibot(page)
            reporte["ya_registrado"] = True
            reporte["correo_validado"] = False
            reporte["url_final"] = page.url
            if bloq_post_login:
                reporte["estado"] = "bloqueado_antibot"
                reporte["detalle"] = bloq_post_login
            else:
                reporte["estado"] = "cuenta_existente_requiere_clave"
                reporte["detalle"] = (
                    err_login_rec
                    or detalle_previo
                    or "Ya existe un usuario registrado con los datos proporcionados en Empléate Ya."
                )
            _persistir_estado_mongo_ey()
            return reporte

        # 1. Comprobar si la sesión Playwright guardada sigue activa (evita volver a pasar por login)
        tiene_archivo_sesion = os.path.isfile(state_path_final)
        await page.goto(EMPLEATEYA_WEB, wait_until="networkidle", timeout=30000)
        await page.wait_for_timeout(1200)
        bloq = await detectar_bloqueo_antibot(page)
        if bloq:
            reporte["estado"] = "bloqueado_antibot"
            reporte["detalle"] = bloq
            await _capturar(page, "ey_01_bloqueo.png", reporte)
            return reporte

        if await verificar_sesion_activa_empleateya(page, esperar_ms=4500 if tiene_archivo_sesion else 1500):
            reporte["reutilizo_estado_guardado"] = True
            reporte["ya_registrado"] = True
            reporte["correo_validado"] = True
            reporte["pasos"].append(f"Sesión Playwright reutilizada directamente -> {page.url}")
            capt_vistas = (
                bool(capturar_vistas_perfil)
                if capturar_vistas_perfil is not None
                else (not bool(plat_guardada.get("perfil_plataforma_completo")) or page_externa is None)
            )
            return await _finalizar_sesion_ey(
                "cuenta_existente_reutilizada",
                capt_vistas=capt_vistas,
                clave_a_guardar=password_final,
            )

        # 2. Al no haber sesión vigente (solicitó iniciar sesión): asegurar `returnUrl` OIDC válido (nunca `/logout`)
        if await _asegurar_entrada_login_oidc_empleateya(page):
            reporte["reutilizo_estado_guardado"] = True
            reporte["ya_registrado"] = True
            reporte["correo_validado"] = True
            reporte["pasos"].append(f"Sesión OIDC renovada por SSO silencioso -> {page.url}")
            capt_vistas = (
                bool(capturar_vistas_perfil)
                if capturar_vistas_perfil is not None
                else (not bool(plat_guardada.get("perfil_plataforma_completo")) or page_externa is None)
            )
            return await _finalizar_sesion_ey(
                "cuenta_existente_reutilizada",
                capt_vistas=capt_vistas,
                clave_a_guardar=password_final,
            )
        if tiene_archivo_sesion:
            reporte["pasos"].append(
                f"Sesión Playwright ausente/expirada ({page.url}); cuenta_registrada_en_bd={cuenta_en_bd}."
            )

        if cuenta_en_bd and not solo_validar_formulario:
            reporte["ya_registrado"] = True
            reporte["pasos"].append("MongoDB indica cuenta ya registrada en Empléate Ya -> pasando directo a Login.")
            return await _resolver_cuenta_existente_via_login()

        # 3. Primera vez (`cuenta_en_bd == False`) o validación de formulario -> Registro en `/idp/Account/Register`
        reg_link = page.locator("a:has-text('REGISTRATE'):visible, a[href*='Account/Register' i]:visible").first
        if await reg_link.count() > 0:
            await reg_link.click()
            await page.wait_for_load_state("networkidle")
        else:
            await page.goto(f"{EMPLEATEYA_BASE}/idp/Account/Register", wait_until="networkidle", timeout=30000)

        bloq = await detectar_bloqueo_antibot(page)
        if bloq:
            reporte["estado"] = "bloqueado_antibot"
            reporte["detalle"] = bloq
            return reporte

        valid_form = await llenar_formulario_registro_empleateya(page, datos_reg, password_final)
        await _capturar_enmascarado(page, "ey_02_registro_lleno.png", reporte, full_page=True)
        reporte["pasos"].append(f"Formulario /idp/Account/Register rellenado (validClient={valid_form.get('validClient')})")

        if solo_validar_formulario:
            reporte["estado"] = "formulario_registro_validado"
            reporte["detalle"] = (
                "Formulario de Empléate Ya validado sin enviar registro "
                f"(nacionalidad={valid_form.get('nacionalidad_seleccionada')})."
            )
            reporte["url_final"] = page.url
            return reporte

        ids_previos = obtener_ids_previos_td_oauth(email_objetivo)
        btn_reg = page.locator("form button[type='submit']:visible, button:has-text('SOLICITAR MI CUENTA'):visible").first
        await btn_reg.click()
        await page.wait_for_timeout(3500)

        # Verificar si autenticó directo al callback/web
        if await verificar_sesion_activa_empleateya(page, esperar_ms=4500):
            reporte["cuenta_creada"] = True
            reporte["ya_registrado"] = False
            reporte["correo_validado"] = True
            capt_vistas = bool(capturar_vistas_perfil) if capturar_vistas_perfil is not None else True
            return await _finalizar_sesion_ey(
                "cuenta_creada_y_verificada",
                capt_vistas=capt_vistas,
                clave_a_guardar=password_final,
            )

        body_low = (await page.evaluate("() => document.body.innerText || ''") or "").lower()
        err_reg = await page.evaluate("""() => {
            return Array.from(document.querySelectorAll('.validation-summary-errors, .alert-danger, .text-danger, .field-validation-error'))
                .map(e => (e.innerText || '').trim()).filter(Boolean).join(' | ');
        }""")

        if _detecta_usuario_ya_existe_empleateya(err_reg, body_low):
            reporte["ya_registrado"] = True
            reporte["cuenta_creada"] = False
            reporte["estado"] = "cuenta_existente_detectada_en_registro"
            reporte["detalle"] = err_reg or "Ya existe un usuario registrado con los datos proporcionados."
            reporte["url_final"] = page.url
            reporte["pasos"].append(
                "Portal indicó usuario ya registrado en registro -> guardando booleano en MongoDB e intentando Login directo."
            )
            await _capturar(page, "ey_02b_cuenta_existente.png", reporte)
            _persistir_estado_mongo_ey()
            return await _resolver_cuenta_existente_via_login(detalle_previo=reporte["detalle"])

        if any(k in body_low for k in ("correo", "confirmar", "activ", "verif")) and "/account/register" not in page.url.lower():
            reporte["cuenta_creada"] = True
            reporte["estado"] = "pendiente_validacion_correo"
            _persistir_estado_mongo_ey(clave_a_guardar=password_final)
            enlace = buscar_enlace_validacion_gmail_oauth(
                email_esperado=email_objetivo,
                intentos=6,
                espera_seg=5,
                ids_previos=ids_previos,
                claves_requeridas=("confirm", "activ", "verif", "account"),
                remitentes_permitidos=("mt.gob.do",),
                query_gmail="in:anywhere mt.gob.do",
            )
            if enlace:
                await page.goto(enlace, wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(2000)
                await page.goto(EMPLEATEYA_WEB, wait_until="networkidle", timeout=30000)
                if not await verificar_sesion_activa_empleateya(page, esperar_ms=2500):
                    await _intentar_login_empleateya(page, datos_reg, password_final, reporte)
                if await verificar_sesion_activa_empleateya(page, esperar_ms=3000):
                    reporte["cuenta_creada"] = True
                    reporte["correo_validado"] = True
                    capt_vistas = bool(capturar_vistas_perfil) if capturar_vistas_perfil is not None else True
                    return await _finalizar_sesion_ey(
                        "cuenta_creada_y_verificada",
                        capt_vistas=capt_vistas,
                        clave_a_guardar=password_final,
                    )

        reporte["estado"] = "registro_rechazado_validacion" if err_reg else "login_fallido"
        reporte["detalle"] = err_reg or "Empléate Ya no completó el registro ni la sesión OIDC."
        reporte["url_final"] = page.url
        await _capturar(page, "ey_02c_error_registro.png", reporte)
        _persistir_estado_mongo_ey()
        return reporte

    if context_externo is not None and page_externa is not None:
        return await _ejecutar_en_contexto(context_externo, page_externa)

    from sesion_persistente_browser import (
        abrir_contexto_persistente_plataforma,
        cerrar_contexto_persistente,
    )

    mismo_correo_ey = (not (plat_guardada.get("correo_usado") or "").strip()) or (
        (plat_guardada.get("correo_usado") or "").strip().lower() == email_objetivo
    )
    pw_ctx = await async_playwright().start()
    context, _, state_path_final, lock_handle, _ = await abrir_contexto_persistente_plataforma(
        pw_ctx,
        usuario_id=uid,
        plataforma="empleateya",
        headless=headless,
        state_path=state_path_final,
        mismo_correo=mismo_correo_ey,
        locale="es-DO",
        viewport={"width": 1280, "height": 900},
        limpiar_oidc_expirado=True,
    )
    page = context.pages[0] if context.pages else await context.new_page()
    try:
        return await _ejecutar_en_contexto(context, page)
    finally:
        await cerrar_contexto_persistente(context=context, lock_handle=lock_handle)
        try:
            await pw_ctx.stop()
        except Exception:
            pass


async def seleccionar_vacante_empleateya_con_ia(
    page,
    id_candidato: Optional[int],
    perfil: Dict[str, Any],
    busqueda: Optional[str] = None,
    ids_excluidos: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Consulta puestos activos en Empléate Ya (`/api/puestos/`), filtra únicamente los que pasan
    `/api/puestos/{id}/{idCandidato}` (`elegible === true && !haAplicado`) y pide a Ollama local
    elegir el puesto más afín al currículum real del candidato.
    """
    if not id_candidato:
        return None
    excluidos = [str(x).strip() for x in (ids_excluidos or []) if str(x).strip()]
    elegibles = await page.evaluate("""async ({idCand, excl}) => {
        let tok = '';
        for (let i = 0; i < localStorage.length; i++) {
            const k = localStorage.key(i) || '';
            if (k.startsWith('oidc.user:')) {
                try { tok = JSON.parse(localStorage.getItem(k) || '{}').access_token || ''; } catch (e) {}
            }
        }
        if (!tok) return [];
        const headers = { Authorization: 'Bearer ' + tok };
        const exclSet = new Set(excl);
        const candidatos = [];
        for (let pi = 0; pi < 3; pi++) {
            try {
                const r = await fetch(`/api/puestos/?pageIndex=${pi}&pageSize=100`, { headers });
                if (!r.ok) break;
                const j = await r.json();
                const rows = Array.isArray(j?.data) ? j.data : [];
                if (rows.length === 0) break;
                for (const item of rows) {
                    const p = item?.puesto;
                    if (!p || !p.id || item?.haAplicado || exclSet.has(String(p.id))) continue;
                    candidatos.push(p);
                }
            } catch (e) { break; }
        }
        const ok = [];
        // Priorizar vacantes afines a tecnología/administración/soporte si existen primero
        const kwPriority = /soporte|tecnic|sistemas|ti\b|software|admin|analista|auxiliar|atencion|cliente|oficina/i;
        candidatos.sort((a, b) => (kwPriority.test(b.titulo || '') ? 1 : 0) - (kwPriority.test(a.titulo || '') ? 1 : 0));
        for (let i = 0; i < Math.min(candidatos.length, 80); i += 20) {
            const batch = candidatos.slice(i, i + 20);
            const res = await Promise.all(batch.map(async (p) => {
                try {
                    const vr = await fetch(`/api/puestos/${p.id}/${idCand}`, { headers });
                    if (!vr.ok) return null;
                    const vj = await vr.json();
                    if (vj && vj.elegible === true && !vj.haAplicado) {
                        return {
                            id: String(p.id),
                            titulo: String(p.titulo || '').replace(/\\s+/g, ' ').trim(),
                            descripcion: String(p.descripcion || '').replace(/\\s+/g, ' ').trim().slice(0, 260),
                            salarioOfrecido: p.salarioOfrecido || null,
                        };
                    }
                } catch (e) {}
                return null;
            }));
            for (const item of res) {
                if (item) ok.push(item);
            }
            if (ok.length >= 20) break;
        }
        return ok;
    }""", {"idCand": int(id_candidato), "excl": excluidos})

    if not elegibles:
        return None

    termino = (busqueda or "").strip().lower()
    if termino:
        filtrados = [
            v for v in elegibles
            if termino in f"{v.get('titulo', '')} {v.get('descripcion', '')}".lower()
        ]
        if filtrados:
            elegibles = filtrados

    muestra = elegibles[:15]
    try:
        from deepseek_client import resolver_modelo_deepseek
        from Pruebas_aplicar_vacantes import llamar_deepseek_json

        modelo = resolver_modelo_deepseek()
        sys_prompt = (
            "Eres un selector de empleo IA. Elige la vacante elegible más afín al currículum del candidato.\n"
            "Responde ÚNICAMENTE JSON válido: {\"indice\": <0-N>, \"afinidad_pct\": <0-100>, \"motivo\": \"...\"}."
        )
        user_prompt = json.dumps({
            "cv_candidato": {
                "titulo_profesional": perfil.get("titulo_profesional"),
                "resumen": perfil.get("resumen"),
                "habilidades": perfil.get("habilidades"),
                "ubicacion": perfil.get("ubicacion"),
            },
            "vacantes_elegibles": [{"indice": i, **v} for i, v in enumerate(muestra)],
        }, ensure_ascii=False)
        res_ia = llamar_deepseek_json(sys_prompt, user_prompt, timeout=45.0)
        idx = int(res_ia.get("indice", 0))
        if idx < 0 or idx >= len(muestra):
            idx = 0
        elegida = dict(muestra[idx])
        elegida["afinidad_pct"] = res_ia.get("afinidad_pct", 85)
        elegida["motivo_ia"] = str(res_ia.get("motivo") or "Seleccionada por compatibilidad con el CV.")
        elegida["modelo_ia"] = str(res_ia.get("_modelo_usado") or modelo)
        elegida["total_elegibles"] = len(elegibles)
        elegida["url_oferta"] = f"{EMPLEATEYA_BASE}/#/empleo/buscar-empleo?id={elegida['id']}"
        return elegida
    except Exception:
        elegida = dict(muestra[0])
        elegida["afinidad_pct"] = 80
        elegida["motivo_ia"] = "Primera vacante elegible compatible encontrada."
        elegida["modelo_ia"] = "regla_elegibilidad"
        elegida["total_elegibles"] = len(elegibles)
        elegida["url_oferta"] = f"{EMPLEATEYA_BASE}/#/empleo/buscar-empleo?id={elegida['id']}"
        return elegida


async def aplicar_vacante_empleateya(
    usuario_id: str = "default_user",
    email: Optional[str] = None,
    password: Optional[str] = None,
    id_oferta: Optional[str] = None,
    url_vacante: Optional[str] = None,
    puesto_objetivo: Optional[str] = None,
    empresa_objetivo: Optional[str] = None,
    enviar: bool = False,
    headless: bool = True,
    usar_ia_eligibles: bool = False,
    busqueda: Optional[str] = None,
    excluir_ids: Optional[List[str]] = None,
    perfil_cv: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Orquesta login/registro en Empléate Ya (`/web/`), busca la vacante (o elige una elegible
    con Ollama local cuando `usar_ia_eligibles=True`), verifica elegibilidad y envía o prepara la postulación real.
    """
    from playwright.async_api import async_playwright
    from Prueba_registrar_usuario import _capturar, _guardar_storage_state, _quitar_acentos, cargar_perfil_cv, lanzar_chromium_seguro, obtener_paths_plataforma_usuario

    uid = (usuario_id or "default_user").strip() or "default_user"
    id_target = str(id_oferta or "").strip() or extraer_id_empleateya_url(url_vacante)
    puesto_str = re.sub(r"\s+", " ", str(puesto_objetivo or "")).strip()
    state_path_inicial, _ = obtener_paths_plataforma_usuario(uid, plataforma="empleateya")

    from sesion_persistente_browser import (
        abrir_contexto_persistente_plataforma,
        cerrar_contexto_persistente,
    )

    pw_ctx = await async_playwright().start()
    context, _, state_path_inicial, lock_handle, _ = await abrir_contexto_persistente_plataforma(
        pw_ctx,
        usuario_id=uid,
        plataforma="empleateya",
        headless=headless,
        state_path=state_path_inicial,
        mismo_correo=True,
        locale="es-DO",
        viewport={"width": 1280, "height": 900},
        limpiar_oidc_expirado=True,
    )
    page = context.pages[0] if context.pages else await context.new_page()
    if True:

        salida: Dict[str, Any] = {
            "ok": False,
            "plataforma": "empleateya",
            "nombre_portal": "Empléate Ya",
            "estado_cuenta_plataforma": None,
            "estado": "",
            "faltantes": [],
            "no_cumple_requisitos": False,
            "imposible": False,
            "no_existe": False,
            "requisitos_faltantes": [],
            "cv_usado": None,
            "sesion_guardada": False,
            "storage_state": state_path_inicial,
            "capturas": [],
            "vacante_seleccionada_ia": None,
            "resultado_postulacion": None,
            "error": "",
        }
        try:
            # Reutilizar la sesión iniciada dentro de este mismo navegador y contexto (sin abrir otro)
            res_auth = await asegurar_cuenta_y_sesion_empleateya(
                email=email,
                password=password,
                headless=headless,
                storage_state_path=state_path_inicial,
                usuario_id=uid,
                solo_validar_formulario=False,
                perfil_override=perfil_cv,
                id_puesto_objetivo=id_target or None,
                puesto_objetivo=puesto_str or None,
                context_externo=context,
                page_externa=page,
            )

            salida["estado_cuenta_plataforma"] = res_auth
            salida["estado"] = res_auth.get("estado") or ""
            salida["faltantes"] = res_auth.get("faltantes") or []
            salida["cv_usado"] = res_auth.get("cv_usado")
            salida["storage_state"] = res_auth.get("storage_state") or state_path_inicial
            salida["capturas"] = list(res_auth.get("capturas") or [])

            if not res_auth.get("correo_validado"):
                salida["error"] = res_auth.get("detalle") or "No se pudo iniciar sesión o registrar la cuenta en Empléate Ya."
                return salida

            id_candidato = (res_auth.get("perfil_api_empleateya") or {}).get("idCandidato")

            nav_ok = await _navegar_panel_empleateya(page, "candidatos/puestos", ("Buscar Puestos",))
            if not nav_ok:
                await _capturar(page, "ey_04_sin_sesion_puestos.png", salida)
                salida["error"] = "No se pudo abrir '/web/candidatos/puestos' tras autenticar en Empléate Ya."
                return salida

            # Si estamos en modo selección con IA local (o sin objetivo específico), elegir vacante elegible con Ollama
            if usar_ia_eligibles and id_candidato:
                cv_local = perfil_cv or cargar_perfil_cv(res_auth.get("email") or "", usuario_id=uid)
                seleccion_ia = await seleccionar_vacante_empleateya_con_ia(
                    page=page,
                    id_candidato=id_candidato,
                    perfil=cv_local,
                    busqueda=busqueda,
                    ids_excluidos=excluir_ids,
                )
                if seleccion_ia and seleccion_ia.get("id"):
                    salida["vacante_seleccionada_ia"] = seleccion_ia
                    id_target = seleccion_ia["id"]
                    puesto_str = seleccion_ia["titulo"]
                    url_vacante = seleccion_ia.get("url_oferta") or url_vacante

            # Helper interno para ejecutar filtro en Búsqueda Avanzada de Angular o input simple de mock
            async def _buscar_en_panel(id_val: str = "", titulo_val: str = "") -> int:
                panel_hdr = page.locator("mat-expansion-panel-header:has-text('Búsqueda Avanzada'):visible").first
                if await panel_hdr.count() > 0:
                    expanded = await panel_hdr.get_attribute("aria-expanded")
                    if expanded != "true":
                        await panel_hdr.click()
                        await page.wait_for_timeout(500)

                titulo_clean = re.sub(r"\s+", " ", str(titulo_val or "")).strip()[:60]
                in_id = page.locator("input[formcontrolname='id']:visible").first
                in_tit = page.locator(
                    "input[formcontrolname='titulo']:visible, input[placeholder*='Palabra' i]:visible, input[formcontrolname*='palabra' i]:visible"
                ).first
                if await in_id.count() > 0:
                    await in_id.fill(id_val)
                if await in_tit.count() > 0:
                    await in_tit.fill(titulo_clean)

                if id_val or titulo_clean:
                    btn_buscar = page.locator(
                        "mat-expansion-panel button:has-text('Buscar'):visible, button:has-text('Buscar'):visible"
                    ).first
                    if await btn_buscar.count() > 0:
                        await btn_buscar.click()
                        await page.wait_for_timeout(2200)

                return await page.evaluate("""() => {
                    const list = document.querySelector('puestos-publicacion-list');
                    if (!list) return 0;
                    const eyes = Array.from(list.querySelectorAll('mat-icon')).filter(i => (i.innerText || '').trim() === 'remove_red_eye');
                    if (eyes.length > 0) return eyes.length;
                    return list.querySelectorAll('mat-card, tr, .datatable-body-row, mat-list-item, .mat-list-item').length;
                }""")

            total_items = 0
            # Si hay ID o título específico, intentar primero filtro por ID, luego por título/palabra clave
            if id_target or puesto_str:
                if id_target:
                    total_items = await _buscar_en_panel(id_val=id_target, titulo_val="")
                if total_items == 0 and puesto_str:
                    total_items = await _buscar_en_panel(id_val="", titulo_val=puesto_str)
                if total_items == 0 and puesto_str:
                    palabras = [w for w in re.split(r"\s+", puesto_str) if len(w) >= 4]
                    if len(palabras) > 1:
                        total_items = await _buscar_en_panel(id_val="", titulo_val=palabras[0])
            else:
                total_items = await _buscar_en_panel(id_val="", titulo_val="")

            await _capturar(page, "ey_03b_lista_puestos.png", salida)

            titulo_norm = _quitar_acentos(puesto_str)
            # Identificar la fila coincidente y hacer clic sobre `remove_red_eye` (o card en mock)
            seleccion = await page.evaluate("""({idTarget, tituloNorm}) => {
                const norm = s => String(s || '').normalize('NFD').replace(/[\\u0300-\\u036f]/g, '').toLowerCase().replace(/\\s+/g, ' ').trim();
                const list = document.querySelector('puestos-publicacion-list');
                if (!list) return {total: 0, idx: -1};

                const eyes = Array.from(list.querySelectorAll('mat-icon')).filter(i => (i.innerText || '').trim() === 'remove_red_eye');
                if (eyes.length > 0) {
                    const items = eyes.map((icon, i) => {
                        const row = icon.closest('mat-list-item, .mat-list-item, mat-card, li, tr, div[fxlayout]') || icon.parentElement?.parentElement || icon;
                        return {i, text: norm(row ? row.innerText : ''), rawText: (row ? row.innerText : '').trim().slice(0, 180)};
                    });
                    let elegido = items.findIndex(x => (idTarget && x.text.includes(norm(idTarget))) || (tituloNorm && x.text.includes(tituloNorm)));
                    if (elegido < 0) elegido = 0;
                    const targetIcon = eyes[elegido];
                    const btn = targetIcon.closest('mat-list-item, .mat-list-item, button, a') || targetIcon;
                    btn.scrollIntoView({block: 'center'});
                    btn.click();
                    return {total: eyes.length, idx: elegido, tipo: 'remove_red_eye', preview: items[elegido].rawText};
                }

                const cards = Array.from(list.querySelectorAll('mat-card, tr, .datatable-body-row'));
                if (cards.length === 0) return {total: 0, idx: -1};
                let elegido = cards.findIndex(el => {
                    const t = norm(el.innerText);
                    return (idTarget && t.includes(norm(idTarget))) || (tituloNorm && t.includes(tituloNorm));
                });
                if (elegido < 0) elegido = 0;
                cards[elegido].scrollIntoView({block: 'center'});
                cards[elegido].click();
                return {total: cards.length, idx: elegido, tipo: 'card', preview: (cards[elegido].innerText || '').trim().slice(0, 180)};
            }""", {"idTarget": id_target, "tituloNorm": titulo_norm})

            if not seleccion or seleccion.get("idx", -1) < 0:
                await _capturar(page, "ey_04_sin_resultados.png", salida)
                if id_target and id_target.isdigit():
                    info_api_ey = await page.evaluate("""async (pid) => {
                        try {
                            const r = await fetch(`/api/puestos/${pid}`);
                            if (r.status === 404 || r.status === 410) return { inexistente: true, status: r.status };
                            if (!r.ok) return { inexistente: false, status: r.status };
                            const j = await r.json();
                            if (j?.estado !== undefined && Number(j.estado) !== 341) return { inexistente: true, status: r.status, estado: j.estado };
                            if (j?.cantidad !== undefined && Number(j.cantidad) <= 0) return { inexistente: true, status: r.status, cantidad: j.cantidad };
                            const lr = await fetch('/api/puestos/?pageIndex=0&pageSize=1&filters=' + encodeURIComponent(JSON.stringify({id: Number(pid)})));
                            if (lr.ok) {
                                const lj = await lr.json();
                                const inList = Array.isArray(lj?.data) && lj.data.length > 0;
                                return { inexistente: !inList, status: r.status, estado: j?.estado };
                            }
                            return { inexistente: false, status: r.status, estado: j?.estado };
                        } catch (e) { return { inexistente: false }; }
                    }""", id_target)
                    if (info_api_ey or {}).get("inexistente"):
                        salida["no_existe"] = True
                        salida["imposible"] = True
                        salida["estado"] = "vacante_no_existe"
                        salida["error"] = f"La vacante {id_target} ya no existe, cerró o se encuentra inactiva en Empléate Ya."
                        return salida
                salida["error"] = "No se encontraron vacantes disponibles en /candidatos/puestos para este criterio."
                return salida

            puesto_mostrado = puesto_str or (seleccion.get("preview") or "").splitlines()[0].strip()
            await page.wait_for_timeout(2500)

            # Esperar a que termine "Verificando si puede aplicar..."
            for _ in range(10):
                verif_pend = await page.evaluate("""() => {
                    const s = document.querySelector('mat-sidenav, puesto-publicacion');
                    return Boolean(s && (s.innerText || '').toLowerCase().includes('verificando si puede aplicar'));
                }""")
                if not verif_pend:
                    break
                await page.wait_for_timeout(600)

            # Leer panel `puesto-publicacion` y estado de elegibilidad
            panel_info = await page.evaluate("""() => {
                const sidenav = document.querySelector('mat-sidenav, puesto-publicacion') || document.body;
                const txt = (sidenav.innerText || '').trim();
                const btns = Array.from(sidenav.querySelectorAll('button')).map(b => ({
                    text: (b.innerText || '').trim(),
                    disabled: Boolean(b.disabled)
                }));
                return {txt, btns};
            }""")
            txt_low = (panel_info.get("txt") or "").lower()

            if "ya usted ha aplicado" in txt_low or "ya ha aplicado" in txt_low or "ya aplico" in txt_low or "ya aplicó" in txt_low:
                await _capturar(page, "ey_04b_ya_aplicada.png", salida)
                salida["ok"] = True
                salida["resultado_postulacion"] = {
                    "id_oferta": id_target,
                    "enviado": True,
                    "ya_postulada": True,
                    "modo": "ya_postulada",
                    "titulo": puesto_mostrado,
                    "vacante_url": url_vacante or EMPLEATEYA_WEB,
                    "motivo_pausa": "Ya te habías postulado anteriormente a este puesto en Empléate Ya.",
                    **({"motivo_ia": salida["vacante_seleccionada_ia"].get("motivo_ia"), "modelo_ia": salida["vacante_seleccionada_ia"].get("modelo_ia"), "afinidad_pct": salida["vacante_seleccionada_ia"].get("afinidad_pct")} if salida.get("vacante_seleccionada_ia") else {}),
                }
                return salida

            await _capturar(page, "ey_04_vacante_detalle.png", salida)
            btn_aplicar = page.locator("mat-sidenav button:has-text('Aplicar'):visible, puesto-publicacion button:has-text('Aplicar'):visible").first
            if await btn_aplicar.count() == 0 or await btn_aplicar.is_disabled():
                detalle_req = await page.evaluate("""async ({idTarget, idCand}) => {
                    let tok = '';
                    for (let i = 0; i < localStorage.length; i++) {
                        const k = localStorage.key(i) || '';
                        if (k.startsWith('oidc.user:')) {
                            try { tok = JSON.parse(localStorage.getItem(k) || '{}').access_token || ''; } catch (e) {}
                        }
                    }
                    const headers = tok ? { Authorization: 'Bearer ' + tok } : {};
                    let reqs = [];
                    let tieneVacantes = true;
                    try {
                        let pid = idTarget;
                        if (!pid) {
                            const txt = document.querySelector('mat-sidenav, puesto-publicacion')?.innerText || '';
                            const m = txt.match(/ID:\\s*(\\d+)/i);
                            if (m) pid = m[1];
                        }
                        if (pid && idCand && tok) {
                            const [vr, cr, lr] = await Promise.all([
                                fetch(`/api/puestos/${pid}/${idCand}`, { headers }).then(r => r.ok ? r.json() : null),
                                fetch('/api/conceptos/', { headers }).then(r => r.ok ? r.json() : null),
                                fetch('/api/puestos/?pageIndex=0&pageSize=5&filters=' + encodeURIComponent(JSON.stringify({id: pid})), { headers }).then(r => r.ok ? r.json() : null),
                            ]);
                            const c = cr?.conceptos || cr || {};
                            const descCod = (lista, cod) => {
                                if (!Array.isArray(lista) || cod === null || cod === undefined) return '';
                                const h = lista.find(x => String(x.codigo) === String(cod));
                                return h ? (h.descripcion || h.nombre || '') : '';
                            };
                            const puesto = (lr?.data || [])[0]?.puesto || {};
                            const insat = vr?.requisitosInsatisfechos || {};
                            if (vr && vr.tieneVacantes === false) tieneVacantes = false;
                            if ('NivelAcademico' in insat) {
                                const niv = descCod(c.nivelAcademico, puesto.nivelAcademico);
                                const extra = puesto.requisitosGenerales ? ` (${puesto.requisitosGenerales.slice(0, 110)})` : '';
                                reqs.push(`Nivel académico: ${niv || 'Formación académica requerida'}${extra}`);
                            }
                            if ('ConocimientoInformatica' in insat) {
                                const tip = descCod(c.tipoConocimientoInformatico, puesto.tipoConocimientoInformatico);
                                const gra = descCod(c.nivelConocimientoInformatico, puesto.gradoConocimientoInform);
                                reqs.push(`Conocimiento informático: ${tip || 'Área informática'}${gra ? ' (' + gra + ')' : ''}`);
                            }
                            if ('IdiomasRequeridos' in insat) reqs.push('Idiomas requeridos por el puesto');
                            if ('DisponibilidadHorario' in insat) reqs.push(`Horario: ${descCod(c.horario, puesto.disponibilidadHorario) || 'requerido'}`);
                            if ('FechaIncorporacion' in insat) reqs.push(`Disponibilidad de inicio: ${descCod(c.disponibilidadInicio, puesto.fechaIncorporacion) || 'requerida'}`);
                            if ('TipoLicenciaConducir' in insat) reqs.push('Licencia de conducir requerida');
                            if ('TipoVehiculoPropio' in insat) reqs.push('Vehículo propio requerido');
                            if ('ViajarAlInterior' in insat) reqs.push('Disponibilidad para viajar al interior');
                            if ('ViajarAlExtranjero' in insat) reqs.push('Disponibilidad para viajar al extranjero');
                        }
                    } catch (e) {}
                    return { reqs, tieneVacantes };
                }""", {"idTarget": id_target, "idCand": id_candidato})

                reqs_falt = (detalle_req or {}).get("reqs") or []
                no_cumple = bool(reqs_falt) or ("no cumple con todos los requisitos" in txt_low)
                if no_cumple:
                    salida["estado"] = "no_cumple_requisitos"
                    salida["no_cumple_requisitos"] = True
                    salida["requisitos_faltantes"] = reqs_falt
                    resumen_req = "; ".join(reqs_falt) if reqs_falt else "Perfil/currículum en el área requerida por la vacante."
                    salida["error"] = (
                        f"Tu currículum actual no cumple los requisitos exigidos por Empléate Ya para \"{puesto_mostrado}\" ({resumen_req}). "
                        "Crea o selecciona un currículum en AutoEmpleo orientado a esa área y vuelve a intentar."
                    )
                else:
                    if not (detalle_req or {}).get("tieneVacantes", True) or any(
                        k in txt_low for k in ("ya no acepta aplicaciones", "puesto inactivo", "oferta cerrada", "expirada", "vencida")
                    ):
                        salida["no_existe"] = True
                        salida["imposible"] = True
                        salida["estado"] = "vacante_no_existe"
                    salida["error"] = f"La vacante \"{puesto_mostrado}\" no acepta aplicaciones o cerró en Empléate Ya en este momento."
                return salida

            if not enviar:
                salida["ok"] = True
                salida["resultado_postulacion"] = {
                    "id_oferta": id_target,
                    "enviado": False,
                    "ya_postulada": False,
                    "modo": "pre_envio",
                    "titulo": puesto_mostrado,
                    "vacante_url": url_vacante or EMPLEATEYA_WEB,
                    "motivo_pausa": "Vista previa lista: botón 'Aplicar' habilitado en Empléate Ya (detenido antes de confirmar).",
                    **({"motivo_ia": salida["vacante_seleccionada_ia"].get("motivo_ia"), "modelo_ia": salida["vacante_seleccionada_ia"].get("modelo_ia"), "afinidad_pct": salida["vacante_seleccionada_ia"].get("afinidad_pct")} if salida.get("vacante_seleccionada_ia") else {}),
                }
                return salida

            await btn_aplicar.click()
            await page.wait_for_timeout(1200)
            await _capturar(page, "ey_04c_confirmacion_modal.png", salida)
            btn_si = page.locator("button:has-text('Si'):visible, button:has-text('Sí'):visible").first
            if await btn_si.count() > 0:
                await btn_si.click()
                # Esperar a que termine el POST /api/puestos-aplicados/ ("Verificando si puede aplicar..." / toast / ya aplicado)
                for _ in range(24):
                    await page.wait_for_timeout(500)
                    estado_post = await page.evaluate("""() => {
                        const txt = (document.body.innerText || '').toLowerCase();
                        const cargando = txt.includes('verificando si puede aplicar');
                        const listo = txt.includes('aplicación exitosa') || txt.includes('aplicacion exitosa') || txt.includes('creada con éxito') || txt.includes('creada con exito') || txt.includes('ya usted ha aplicado');
                        return { cargando, listo };
                    }""")
                    if estado_post.get("listo") or not estado_post.get("cargando"):
                        await page.wait_for_timeout(500)
                        break

            post_txt = (await page.evaluate("() => document.body.innerText || ''") or "").lower()
            await _capturar(page, "ey_05_postulacion_confirmada.png", salida)
            await _guardar_storage_state(context, res_auth["storage_state"])

            confirmado_api = False
            if id_target:
                confirmado_api = await page.evaluate("""async (pid) => {
                    let tok = '';
                    for (let i = 0; i < localStorage.length; i++) {
                        const k = localStorage.key(i) || '';
                        if (k.startsWith('oidc.user:')) {
                            try { tok = JSON.parse(localStorage.getItem(k) || '{}').access_token || ''; } catch (e) {}
                        }
                    }
                    if (!tok) return false;
                    try {
                        const r = await fetch('/api/perfil/', { headers: { Authorization: 'Bearer ' + tok } });
                        if (!r.ok) return false;
                        const j = await r.json();
                        return Array.isArray(j?.puestosAplicados) && j.puestosAplicados.some(x => String(x?.idPuesto || '') === String(pid));
                    } catch (e) { return false; }
                }""", id_target)

            exito = confirmado_api or any(
                k in post_txt for k in ("aplicación exitosa", "aplicacion exitosa", "creada con éxito", "creada con exito", "ya usted ha aplicado")
            )
            salida["ok"] = exito
            salida["resultado_postulacion"] = {
                "id_oferta": id_target,
                "enviado": exito,
                "ya_postulada": False,
                "modo": "enviado_real" if exito else "sin_confirmacion",
                "titulo": puesto_mostrado,
                "vacante_url": url_vacante or EMPLEATEYA_WEB,
                "motivo_pausa": "Postulación confirmada en Empléate Ya." if exito else "No se detectó el mensaje de confirmación 'Aplicación Exitosa'.",
                **({"motivo_ia": salida["vacante_seleccionada_ia"].get("motivo_ia"), "modelo_ia": salida["vacante_seleccionada_ia"].get("modelo_ia"), "afinidad_pct": salida["vacante_seleccionada_ia"].get("afinidad_pct")} if salida.get("vacante_seleccionada_ia") else {}),
            }
            if not exito:
                salida["error"] = salida["resultado_postulacion"]["motivo_pausa"]
            return salida
        finally:
            try:
                if await verificar_sesion_activa_empleateya(page, esperar_ms=1000):
                    await _guardar_storage_state(context, salida["storage_state"])
                    salida["sesion_guardada"] = True
            except Exception:
                pass
            await cerrar_contexto_persistente(context=context, lock_handle=lock_handle)
            try:
                await pw_ctx.stop()
            except Exception:
                pass
