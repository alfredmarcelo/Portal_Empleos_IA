"""
Automatización de Empleos.Net RD (https://empleos.net/)
======================================================
Arquitectura unificada:
1. Primera vez: registra al candidato en `/sel_reg.php` -> `/registrar_candidato.php` (6 pasos)
   usando los datos reales del CV seleccionado y MongoDB (`plataformas_registradas.empleosnet`),
   guardando cookies y sesión persistente en Chromium.
2. Siguientes ejecuciones: reutiliza cookies/sesión guardada; si expiró, inicia sesión en
   `/iniciar_sesion_candidatos.php` usando `inicio[Email]`, `inicio[Clave]`, `inicio[Pais]=6`.
3. En la oferta `/puesto/<id>_<slug>`: navega autenticado al flujo de postulación verificando
   si existe CAPTCHA o requisitos faltantes sin fabricar cédula ni evadir controles.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from playwright.async_api import async_playwright

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
QDRANT_DB_DIR = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
for _p in (BASE_DIR, QDRANT_DB_DIR):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import Prueba_registrar_usuario as pru
import sesion_persistente_browser as spb

EMPLEOSNET_WEB = "https://empleos.net"
EMPLEOSNET_LOGIN_URL = "https://empleos.net/iniciar_sesion_candidatos.php"
EMPLEOSNET_REG_URL = "https://empleos.net/sel_reg.php"
EMPLEOSNET_CATALOGO_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_empleosnet.json")

_PROVINCIA_MAP: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("distrito nacional", "piantini", "naco", "gazcue", "evaristo morales", "bella vista"), "45"),
    (("santo domingo", "sto dgo", "sto. dgo"), "574"),
    (("santiago rodriguez",), "69"),
    (("santiago",), "68"),
    (("altagracia", "punta cana", "bavaro", "higuey"), "52"),
    (("la romana", "romana"), "53"),
    (("puerto plata",), "61"),
    (("san cristobal",), "64"),
    (("san pedro",), "66"),
    (("la vega", "vega"), "54"),
    (("duarte", "san francisco"), "46"),
    (("monsenor nouel", "bonao"), "56"),
    (("espaillat", "moca"), "49"),
    (("peravia", "bani"), "60"),
    (("azua",), "41"),
    (("barahona",), "43"),
    (("samana",), "63"),
    (("monte plata",), "57"),
    (("san juan",), "65"),
    (("valverde", "mao"), "70"),
    (("republica dominicana",), "574"),
)

_AREA_MAP: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("programacion", "desarrollador", "full stack", "fullstack", "python", "react", "javascript", "backend", "frontend", "software"), "182"),
    (("informatica", "computo", "tecnologia", "ti ", "it ", "redes", "soporte tecnico", "sistemas", "sysadmin", "zabbix", "active directory"), "5"),
    (("ciberseguridad", "seguridad informatica"), "183"),
    (("contabilidad", "contador", "cxc", "cxp", "impuestos"), "6"),
    (("finanzas", "tesoreria"), "9"),
    (("auditoria", "auditor"), "1"),
    (("administracion", "administrativo", "asistente ejecutiva", "asistente administrativo"), "2"),
    (("recursos humanos", "rrhh", "talento humano", "reclutamiento"), "18"),
    (("psicologia",), "16"),
    (("servicio al cliente", "atencion al cliente", "recepcion"), "20"),
    (("call center", "telemercadeo"), "41"),
    (("ventas", "ejecutivo de ventas"), "22"),
    (("mercadeo", "marketing", "publicidad"), "14"),
    (("logistica", "almacen", "inventario", "bodega"), "35"),
    (("ingenieria", "ingeniero"), "11"),
    (("legal", "abogado", "derecho"), "12"),
    (("docencia", "profesor", "maestro"), "7"),
    (("medicina", "medico", "enfermeria", "salud"), "13"),
    (("compras",), "40"),
    (("operaciones",), "37"),
)


def _norm(texto: Any) -> str:
    return re.sub(r"\s+", " ", pru._quitar_acentos(str(texto or "")).lower()).strip()


def _asegurar_politica_clave_empleosnet(clave: str) -> str:
    """Garantiza de forma determinística que la clave cumpla mayúscula, minúscula, dígito, símbolo y >=8 chars."""
    s = str(clave or "").strip()
    if len(s) < 8:
        s = f"{s}Ae9!2026"
    if not re.search(r"[A-Z]", s):
        s += "A"
    if not re.search(r"[a-z]", s):
        s += "a"
    if not re.search(r"[0-9]", s):
        s += "9"
    if not re.search(r"[!%&@#$^*?_~+\-/.]", s):
        s += "#"
    return s


def extraer_id_empleosnet_url(url: Optional[str]) -> str:
    u = str(url or "").strip()
    m = re.search(r"(?:/puesto/|IdNumPuesto=)(\d+)", u, flags=re.IGNORECASE)
    return m.group(1) if m else ""


def _resolver_provincia_empleosnet(ubicacion: str) -> str:
    u = _norm(ubicacion)
    for kws, code in _PROVINCIA_MAP:
        if any(k in u for k in kws):
            return code
    return "574"


def _resolver_area_empleosnet(perfil: Dict[str, Any], puesto_objetivo: str = "") -> str:
    txt = f" {_norm(puesto_objetivo)} {_norm(perfil.get('titulo_profesional'))} {_norm(perfil.get('resumen'))} "
    for kws, code in _AREA_MAP:
        if any(k in txt for k in kws):
            return code
    return "2"


def _resolver_titulo_obtenido(perfil: Dict[str, Any]) -> str:
    trozos = [str(perfil.get("titulo_profesional") or ""), str(perfil.get("resumen") or "")]
    for ed in (perfil.get("educacion") or []):
        if isinstance(ed, dict):
            trozos.extend(str(ed.get(k) or "") for k in ("nivel", "titulo", "grado", "carrera"))
        else:
            trozos.append(str(ed))
    txt = _norm(" ".join(trozos))
    if "doctorado" in txt or "phd" in txt:
        return "19"
    if "maestria" in txt or "master" in txt or "postgrado" in txt or "posgrado" in txt:
        return "17"
    if "ingenier" in txt:
        return "25"
    if "licenciad" in txt or "licenciatura" in txt or "bachelor" in txt:
        return "15"
    if "estudiante universit" in txt or "cursando" in txt or "universidad" in txt:
        return "21"
    if "tecnico" in txt or "tecnolog" in txt:
        return "5"
    if "bachiller" in txt:
        return "8"
    return "15"


def _resolver_nivel_computo(perfil: Dict[str, Any]) -> str:
    txt = _norm(
        f"{perfil.get('titulo_profesional') or ''} {perfil.get('resumen') or ''} "
        + " ".join(str(s.get("nombre") if isinstance(s, dict) else s) for s in (perfil.get("habilidades") or []))
    )
    if any(k in txt for k in ("python", "javascript", "java", "c#", "sql", "react", "programacion")):
        return "2"
    if any(k in txt for k in ("sistemas", "analista", "redes", "linux", "servidor")):
        return "9"
    if any(k in txt for k in ("soporte", "help desk", "hardware")):
        return "19"
    if any(k in txt for k in ("excel", "office", "word", "powerpoint")):
        return "3"
    return "21"


def _resolver_nivel_ingles(perfil: Dict[str, Any]) -> str:
    trozos = [str(perfil.get("resumen") or "")]
    for lang in (perfil.get("idiomas") or []):
        if isinstance(lang, dict):
            trozos.append(f"{lang.get('idioma') or lang.get('nombre') or ''} {lang.get('nivel') or ''}")
        else:
            trozos.append(str(lang))
    txt = _norm(" ".join(trozos))
    if not any(k in txt for k in ("ingles", "english")):
        return ""
    if any(k in txt for k in ("c2", "c1", "avanzado", "nativo", "fluent", "bilingue")):
        return "90"
    if any(k in txt for k in ("b2", "intermedio alto")):
        return "70"
    if any(k in txt for k in ("b1", "intermedio")):
        return "60"
    return "40"


async def verificar_sesion_empleosnet(page) -> bool:
    """Verifica si la sesión de candidato ya está autenticada en Empleos.Net."""
    try:
        cur = (page.url or "").lower()
        if "iniciar_sesion" in cur or "sel_reg.php" in cur:
            return False
        est = await page.evaluate(
            """() => {
                const txt = (document.body?.innerText || '').toLowerCase();
                const hasLogout = !!document.querySelector('a[href*="cerrar"], a[href*="cerrarSession"], a[href*="logout"], a[href*="salir"]');
                const hasPanel = !!document.querySelector('a[href*="candidatov2"], a[href*="mi_cuenta"], a[href*="curriculum"], a[href*="postulaciones"]');
                const hasLoginForm = !!document.querySelector('input[name="inicio[Email]"]');
                const hasActionAplicar = !!document.querySelector('button.actionAplicar, .actionAplicarDeNuevo');
                return {hasLogout, hasPanel, hasLoginForm, hasActionAplicar, txt: txt.slice(0, 800)};
            }"""
        )
        if est.get("hasLoginForm"):
            return False
        if est.get("hasLogout") or est.get("hasActionAplicar"):
            return True
        if est.get("hasPanel") and ("cerrar sesion" in _norm(est.get("txt")) or "que gusto verte" in _norm(est.get("txt"))):
            return True
    except Exception:
        pass
    return False


async def _intentar_login_empleosnet(
    page,
    email: str,
    clave: str,
    reporte: Dict[str, Any],
) -> Tuple[bool, str]:
    await page.goto(EMPLEOSNET_LOGIN_URL, wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1000)
    if await verificar_sesion_empleosnet(page):
        return True, ""

    hay_cap, tipo_cap = await spb.detectar_captcha_en_pagina(page)
    if hay_cap:
        return False, f"Empleos.Net mostró verificación {tipo_cap} en inicio de sesión."

    await page.fill("input[name='inicio[Email]'], #inputEmail", email)
    await page.fill("input[name='inicio[Clave]'], #inputPassword", clave)
    sel_pais = page.locator("select[name='inicio[Pais]'], #inputPais")
    if await sel_pais.count() > 0:
        await sel_pais.select_option("6")

    btn = page.locator("button[type='submit']:has-text('Ingresar'), input[type='submit']").first
    if await btn.count() > 0:
        await btn.click()
    else:
        await page.locator("input[name='inicio[Clave]']").press("Enter")

    await page.wait_for_timeout(2000)
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=12000)
    except Exception:
        pass

    await pru._capturar(page, "empleosnet_post_login.png", reporte)
    if await verificar_sesion_empleosnet(page):
        return True, ""

    msg = await page.evaluate(
        "() => [...document.querySelectorAll('.alert, .error, .text-danger')].map(e => e.innerText.trim()).filter(Boolean).join(' | ').slice(0, 350)"
    )
    return False, msg or "No se pudo autenticar en Empleos.Net con ese correo y contraseña."


async def _registrar_empleosnet_wizard(
    page,
    perfil: Dict[str, Any],
    usuario_doc: Optional[Dict[str, Any]],
    email: str,
    clave: str,
    puesto_objetivo: str,
    reporte: Dict[str, Any],
    *,
    enviar_registro: bool = False,
) -> Dict[str, Any]:
    """Llena y valida el wizard de 6 pasos de Empleos.Net a partir del CV elegido y MongoDB."""
    res: Dict[str, Any] = {
        "ok": False,
        "registrada": False,
        "solo_validacion": not enviar_registro,
        "faltan_datos_usuario": [],
        "error": "",
    }
    tipo_doc, num_doc = spb.extraer_documento_usuario(usuario_doc, perfil)
    if not num_doc:
        msg_doc = (
            "Empleos.Net exige número de Cédula o Pasaporte válido para crear tu cuenta de candidato. "
            "Agrégala en tu perfil de AutoEmpleo antes de automatizar este portal."
        )
        res["faltan_datos_usuario"].append("numero_documento")
        res["error"] = msg_doc
        return res

    await page.goto(EMPLEOSNET_REG_URL, wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1000)
    hay_cap, tipo_cap = await spb.detectar_captcha_en_pagina(page)
    if hay_cap:
        res["error"] = f"Empleos.Net mostró verificación {tipo_cap} en el registro."
        return res

    await page.select_option("select[name='idPais']", "6")
    chk_tos = page.locator("input[name='acuerdoTerminos']")
    if await chk_tos.count() > 0:
        await chk_tos.check()
    await page.locator("input[type='submit'], button[type='submit']").first.click()
    await page.wait_for_load_state("domcontentloaded", timeout=20000)
    await page.wait_for_timeout(1200)

    nombres, ap1, ap2 = spb.split_nombre_apellidos_do(perfil, usuario_doc)
    udoc_d = usuario_doc or {}
    tel_raw = str(perfil.get("telefono") or udoc_d.get("telefono_whatsapp") or udoc_d.get("telefono") or "").strip()
    tel_clean = re.sub(r"\D+", "", tel_raw)[:15] or "8090000000"
    ubic_mongo = ", ".join(x for x in (udoc_d.get("ciudad"), udoc_d.get("provincia")) if x)
    ubicacion = str(perfil.get("ubicacion") or ubic_mongo or udoc_d.get("ubicacion") or "Santo Domingo").strip()
    ciudad = str(udoc_d.get("ciudad") or ubicacion.split(",")[0]).strip()[:60] or "Santo Domingo"
    direccion = str(udoc_d.get("direccion_calle") or ubicacion).strip()[:150] or "Santo Domingo, República Dominicana"
    titulo_prof = str(perfil.get("titulo_profesional") or puesto_objetivo or "Profesional").strip()[:90]
    exp_list = perfil.get("experiencia") if isinstance(perfil.get("experiencia"), list) else []
    exp0 = exp_list[0] if exp_list and isinstance(exp_list[0], dict) else {}

    # Paso 1: Credenciales
    await page.fill("#inputEmail, input[name='email']", email)
    await page.fill("#inputPassword, input[name='password']", clave)
    await page.locator("#inputPassword").dispatch_event("keyup")
    await page.fill("#inputPassword_again, input[name='password_again']", clave)
    await page.locator("#inputPassword_again").dispatch_event("keyup")
    next_btn = page.locator("button:has-text('Siguiente'):visible").first
    if await next_btn.count() > 0:
        await next_btn.click()
        await page.wait_for_timeout(900)

    msg_step0 = _norm(await page.evaluate("() => [...document.querySelectorAll('.invalid-feedback, #wizardAlert')].map(e=>e.innerText).join(' ')"))
    if "ya esta siendo utilizado" in msg_step0 or "ya existe" in msg_step0:
        res["ya_existia"] = True
        return res
    try:
        await page.locator("input[name='nombre']").wait_for(state="visible", timeout=5000)
    except Exception:
        res["error"] = f"El paso 1 del registro en Empleos.Net no avanzó ({msg_step0 or 'validación de contraseña o correo'})."
        return res

    # Paso 2: Datos personales
    await page.fill("input[name='nombre']", nombres[:50])
    await page.fill("input[name='apellido1']", (ap1 or nombres)[:50])
    await page.fill("input[name='apellido2']", (ap2 or ap1 or nombres)[:50])
    await page.select_option("select[name='tipoIdentificacion']", "2" if tipo_doc == "pasaporte" else "1")
    await page.fill("input[name='numeroIdentificacion']", num_doc[:25])
    await page.select_option("select[name='pasaporteAlDia']", "1" if tipo_doc == "pasaporte" else "0")
    await page.fill("input[name='telefonoPrincipal']", tel_clean)
    await page.select_option("select[name='tipoTelefonoPrincipal']", "1")
    next_btn = page.locator("button:has-text('Siguiente'):visible").first
    if await next_btn.count() > 0:
        await next_btn.click()
        await page.wait_for_timeout(700)

    # Paso 3: Ubicación
    await page.select_option("select[name='estadoProvincia']", _resolver_provincia_empleosnet(ubicacion))
    await page.fill("input[name='ciudad']", ciudad)
    await page.fill("textarea[name='direccionExacta']", direccion)
    next_btn = page.locator("button:has-text('Siguiente'):visible").first
    if await next_btn.count() > 0:
        await next_btn.click()
        await page.wait_for_timeout(700)

    # Paso 4: Formación / Idiomas / Cómputo
    await page.select_option("select#tituloObtenido, select[name='tituloObtenido']", _resolver_titulo_obtenido(perfil))
    await page.select_option("select[name='Idioma[1]']", "100")
    eng_val = _resolver_nivel_ingles(perfil)
    if eng_val:
        await page.select_option("select[name='Idioma[2]']", eng_val)
    await page.select_option("select#nivelComputo, select[name='nivelComputo']", _resolver_nivel_computo(perfil))
    next_btn = page.locator("button:has-text('Siguiente'):visible").first
    if await next_btn.count() > 0:
        await next_btn.click()
        await page.wait_for_timeout(700)

    # Paso 5 (CARD 4): Experiencia laboral (opcional si sin experiencia o clic en #agregarExperienciaLaboral)
    if exp0:
        if await page.locator("input[name='nombreEmpresa[]']:visible").count() == 0:
            btn_add_exp = page.locator("#agregarExperienciaLaboral:visible").first
            if await btn_add_exp.count() > 0:
                await btn_add_exp.click()
                await page.wait_for_timeout(400)
        emp_name = str(exp0.get("empresa") or "Independiente").strip()[:90]
        puesto_name = str(exp0.get("puesto") or exp0.get("cargo") or titulo_prof).strip()[:90]
        if await page.locator("input[name='nombreEmpresa[]']:visible").count() > 0:
            await page.locator("input[name='nombreEmpresa[]']:visible").first.fill(emp_name)
        if await page.locator("input[name='puestoEnEmpresa[]']:visible").count() > 0:
            await page.locator("input[name='puestoEnEmpresa[]']:visible").first.fill(puesto_name)
        if exp0.get("descripcion") and await page.locator("textarea[name='funcionesEnEmpresa[]']:visible").count() > 0:
            await page.locator("textarea[name='funcionesEnEmpresa[]']:visible").first.fill(str(exp0.get("descripcion") or "")[:400])

    next_btn = page.locator("button:has-text('Siguiente'):visible").first
    if await next_btn.count() > 0:
        await next_btn.click()
        await page.wait_for_timeout(700)

    # Paso 6 (CARD 5): Intereses y disponibilidad (step final -> Registrarme)
    await page.select_option("select[name='area[1]']", _resolver_area_empleosnet(perfil, puesto_objetivo))
    await page.fill("input[name='puestoDeseado[1]']", titulo_prof)
    for rname in ("viajar", "vivirOtraCiudad", "vivirOtroPais"):
        loc_r = page.locator(f"input[type='radio'][name='{rname}'][value='0']")
        if await loc_r.count() > 0:
            await loc_r.first.check()

    await pru._capturar(page, "empleosnet_registro_llenado.png", reporte)
    val_dom = await page.evaluate(
        """() => {
            const inv = [];
            document.querySelectorAll('form input, form select, form textarea').forEach(el => {
                if (el.type === 'hidden') return;
                if (!el.checkValidity()) inv.push({name: el.name || el.id, msg: el.validationMessage});
            });
            return {valid: inv.length === 0, invalidos: inv};
        }"""
    )
    res["validacion_dom"] = val_dom
    if not val_dom.get("valid"):
        invs = ", ".join(f"{x.get('name')}: {x.get('msg')}" for x in (val_dom.get("invalidos") or [])[:5])
        res["error"] = f"Campos inválidos en registro de Empleos.Net: {invs}"
        return res

    if not enviar_registro:
        res["ok"] = True
        return res

    btn_fin = page.locator(
        "button:has-text('Registrarme'):visible, input[type='submit'][value*='Registrar']:visible"
    ).first
    await btn_fin.click()
    await page.wait_for_timeout(3000)
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass
    await pru._capturar(page, "empleosnet_registro_post_envio.png", reporte)

    if await verificar_sesion_empleosnet(page):
        res["ok"] = True
        res["registrada"] = True
        return res

    body_msg = _norm(await page.evaluate("() => (document.body?.innerText || '').slice(0, 4000)"))
    cur_url_post = (page.url or "").lower()

    # Pantalla opcional posterior al registro ("¿Quieres que tu Curriculum sea Solidario?" con botón "Omitir Paso")
    if (
        "solidario" in cur_url_post
        or any(k in body_msg for k in ("curriculum solidario", "repartiendo felicidad", "omitir paso", "mejora tu curriculum, invita"))
    ):
        btn_omitir = page.locator(
            "button:has-text('Omitir Paso'):visible, a:has-text('Omitir Paso'):visible, "
            "button:has-text('Omitir'):visible, input[value*='Omitir']:visible"
        ).first
        if await btn_omitir.count() > 0:
            try:
                await btn_omitir.click()
                await page.wait_for_timeout(2000)
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=12000)
                except Exception:
                    pass
                await pru._capturar(page, "empleosnet_post_solidario.png", reporte)
            except Exception:
                pass
        res["ok"] = True
        res["registrada"] = True
        res["requiere_login_post_registro"] = not await verificar_sesion_empleosnet(page)
        return res

    if any(k in body_msg for k in ("ya existe", "ya esta registrado", "ya esta siendo utilizado", "correo ya")):
        res["ya_existia"] = True
        return res
    if any(k in body_msg for k in ("exito", "bienvenido", "cuenta creada", "verifica", "confirm", "que gusto verte")):
        res["ok"] = True
        res["registrada"] = True
        return res

    res["error"] = "No se pudo confirmar el registro en Empleos.Net."
    return res


async def aplicar_vacante_empleosnet(
    url_vacante: str,
    *,
    id_oferta: Optional[str] = None,
    puesto: Optional[str] = None,
    empresa: Optional[str] = None,
    usuario_id: str = "default_user",
    email: Optional[str] = None,
    usuario_doc: Optional[Dict[str, Any]] = None,
    cv_id: Optional[str] = None,
    perfil_cv: Optional[Dict[str, Any]] = None,
    enviar: bool = False,
    headless: bool = True,
) -> Dict[str, Any]:
    """Ejecuta el ciclo completo de Empleos.Net RD: sesión persistente -> registro/login -> aplicar."""
    uid, udoc, email_obj, cv = spb.resolver_usuario_y_cv(
        usuario_id=usuario_id,
        email=email,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto,
        descripcion_objetivo=f"{puesto or ''} {empresa or ''}".strip(),
        cv_id=cv_id,
        perfil_cv=perfil_cv,
    )
    reg_bd, mismo_correo, plat_guardada = spb.consultar_registro_plataforma_bd(udoc, "empleosnet", email_obj)
    clave_raw = str((plat_guardada or {}).get("clave") or "").strip() or pru.obtener_o_crear_credencial_plataforma(uid, "empleosnet", email_obj)
    clave_final = _asegurar_politica_clave_empleosnet(clave_raw)

    reporte: Dict[str, Any] = {
        "usuario_id": uid,
        "plataforma": "empleosnet",
        "nombre_portal": "Empleos.Net RD",
        "candidato": cv.get("nombre_completo") or "Candidato",
        "email": email_obj,
        "correo_vacantes": email_obj,
        "modo_envio_real": bool(enviar),
        "registrada": bool(reg_bd),
        "ya_existia": bool(reg_bd),
        "cuenta_creada": False,
        "correo_validado": bool(reg_bd),
        "perfil_plataforma_completo": bool(reg_bd),
        "sesion_activa": False,
        "sesion_reutilizada": False,
        "reutilizo_estado_guardado": False,
        "capturas": [],
        "errores": [],
        "vacante_elegida": {
            "id": id_oferta or extraer_id_empleosnet_url(url_vacante),
            "puesto": puesto or "",
            "empresa": empresa or "",
            "url_oferta": url_vacante,
            "url_postular": url_vacante,
        },
        "estado": "en_proceso",
    }

    async with async_playwright() as p:
        ctx, _, state_path_final, lock_handle, perfil_existia = await spb.abrir_contexto_persistente_plataforma(
            p, uid, "empleosnet", headless=headless, mismo_correo=mismo_correo
        )
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto(f"{EMPLEOSNET_WEB}/candidatov2/", wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(1000)

            sesion_ok = await verificar_sesion_empleosnet(page)
            if sesion_ok:
                reporte["sesion_activa"] = True
                reporte["sesion_reutilizada"] = True
                reporte["reutilizo_estado_guardado"] = True
                reporte["registrada"] = True
                reporte["auth_estado"] = "cuenta_existente_reutilizada"
            elif reg_bd:
                ok_l, err_l = await _intentar_login_empleosnet(page, email_obj, clave_final, reporte)
                if not ok_l:
                    reporte["estado"] = "fallo_postulacion"
                    reporte["detalle"] = err_l
                    reporte["errores"].append(err_l)
                    return reporte
                reporte["sesion_activa"] = True
                reporte["registrada"] = True
                reporte["auth_estado"] = "cuenta_existente_autenticada"
            else:
                res_reg = await _registrar_empleosnet_wizard(
                    page,
                    cv,
                    udoc,
                    email_obj,
                    clave_final,
                    puesto or "",
                    reporte,
                    enviar_registro=enviar,
                )
                if res_reg.get("ya_existia"):
                    ok_l, err_l = await _intentar_login_empleosnet(page, email_obj, clave_final, reporte)
                    if not ok_l:
                        reporte["estado"] = "fallo_postulacion"
                        reporte["detalle"] = err_l
                        reporte["errores"].append(err_l)
                        return reporte
                    reporte["registrada"] = True
                    reporte["ya_existia"] = True
                    reporte["sesion_activa"] = True
                    reporte["auth_estado"] = "cuenta_existente_autenticada"
                elif not res_reg.get("ok"):
                    reporte["estado"] = "perfil_plataforma_pendiente" if res_reg.get("faltan_datos_usuario") else "fallo_postulacion"
                    reporte["detalle"] = res_reg.get("error") or "No se pudo preparar el registro en Empleos.Net."
                    reporte["errores"].append(reporte["detalle"])
                    return reporte
                else:
                    if enviar:
                        reporte["registrada"] = True
                        reporte["cuenta_creada"] = True
                        reporte["perfil_plataforma_completo"] = True
                        sesion_post = await verificar_sesion_empleosnet(page)
                        if not sesion_post:
                            ok_l, _ = await _intentar_login_empleosnet(page, email_obj, clave_final, reporte)
                            sesion_post = ok_l
                        reporte["sesion_activa"] = bool(sesion_post)
                        reporte["auth_estado"] = "cuenta_creada_y_autenticada"
                    else:
                        reporte["auth_estado"] = "pre_envio_registro_validado"

            if reporte.get("registrada"):
                await spb.guardar_storage_state_completo(ctx, state_path_final)
                pru._guardar_estado_plataforma_mongodb(
                    uid, "empleosnet", reporte, email_obj, EMPLEOSNET_WEB, state_path_final,
                    clave_usada=clave_final, nombre_portal="Empleos.Net RD",
                )

            # Navegar a la vacante objetivo
            await page.goto(url_vacante, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(1200)
            hay_cap, tipo_cap = await spb.detectar_captcha_en_pagina(page)
            if hay_cap:
                reporte["estado"] = "fallo_postulacion"
                reporte["detalle"] = f"Empleos.Net mostró verificación {tipo_cap} en la oferta."
                reporte["errores"].append(reporte["detalle"])
                return reporte

            body_of = _norm(await page.evaluate("() => (document.body?.innerText || '').slice(0, 1200)"))
            if any(k in body_of for k in ("oferta no encontrada", "ya no esta disponible", "puesto cerrado", "ha expirado")):
                reporte["estado"] = "cerrada"
                reporte["detalle"] = "La vacante ya no está disponible en Empleos.Net."
                return reporte

            await pru._capturar(page, "empleosnet_oferta_lista.png", reporte)
            btn_reaplicar = page.locator(".actionAplicarDeNuevo:visible").first
            if await btn_reaplicar.count() > 0 or "ya aplicaste" in body_of:
                reporte["ok"] = True
                reporte["estado"] = "completado"
                reporte["sesion_ok"] = bool(reporte.get("sesion_activa"))
                reporte["modo"] = "ya_postulada"
                reporte["detalle"] = "Ya figuraba una postulación previa para esta vacante en Empleos.Net RD."
                reporte["resultado_postulacion"] = {
                    "enviado": True,
                    "ya_postulada": True,
                    "modo": "ya_postulada",
                    "url_final": page.url,
                    "mensaje": reporte["detalle"],
                }
                return reporte

            btn_app = page.locator(
                "button.actionAplicar:visible, a:has-text('Aplicar al Puesto'):visible, "
                "button:has-text('Aplicar'):visible, a[href*='aplicar_puesto']:visible"
            ).first
            if await btn_app.count() == 0:
                reporte["estado"] = "fallo_postulacion"
                reporte["detalle"] = "No se encontró el botón 'Aplicar al Puesto' en Empleos.Net."
                reporte["errores"].append(reporte["detalle"])
                return reporte

            if not enviar:
                reporte["ok"] = True
                reporte["estado"] = "completado"
                reporte["sesion_ok"] = bool(reporte.get("sesion_activa") or reporte.get("auth_estado") == "pre_envio_registro_validado")
                reporte["modo"] = "pre_envio"
                reporte["detalle"] = "Vista previa Empleos.Net validada (registro/sesión y botón Aplicar listos, sin enviar)."
                reporte["resultado_postulacion"] = {"enviado": False, "modo": "pre_envio", "url_final": page.url}
                return reporte

            # Verificar si el botón real redirige a login por sesión expirada antes de pulsar
            href_app = (await btn_app.get_attribute("href") or "").lower()
            if "iniciar_sesion" in href_app:
                ok_l, err_l = await _intentar_login_empleosnet(page, email_obj, clave_final, reporte)
                if not ok_l:
                    reporte["estado"] = "fallo_postulacion"
                    reporte["detalle"] = err_l
                    reporte["errores"].append(err_l)
                    return reporte
                await page.goto(url_vacante, wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(1200)
                btn_app = page.locator(
                    "button.actionAplicar:visible, a:has-text('Aplicar al Puesto'):visible, button:has-text('Aplicar'):visible"
                ).first

            alert_msgs: List[str] = []
            ajax_res: Dict[str, Any] = {}

            def _on_dialog(dlg):
                alert_msgs.append(str(dlg.message or "").strip())
                asyncio.create_task(dlg.accept())

            async def _on_response(resp):
                if "aplicaravacante" in (resp.url or "").lower():
                    try:
                        data_j = await resp.json()
                        if isinstance(data_j, dict):
                            ajax_res.update(data_j)
                    except Exception:
                        pass

            page.on("dialog", _on_dialog)
            page.on("response", _on_response)
            try:
                await btn_app.click()
                await page.wait_for_timeout(3000)
                btn_conf = page.locator("button:has-text('Confirmar'):visible, button:has-text('Enviar'):visible, input[type='submit'][value*='Aplicar']:visible").first
                if await btn_conf.count() > 0:
                    await btn_conf.click()
                    await page.wait_for_timeout(2500)
            finally:
                try:
                    page.remove_listener("dialog", _on_dialog)
                    page.remove_listener("response", _on_response)
                except Exception:
                    pass

            await pru._capturar(page, "empleosnet_postulacion_resultado.png", reporte)
            if "iniciar_sesion" in (page.url or "").lower():
                reporte["estado"] = "fallo_postulacion"
                reporte["detalle"] = "Empleos.Net redirigió a inicio de sesión al intentar postular."
                reporte["errores"].append(reporte["detalle"])
                return reporte

            if ajax_res and not ajax_res.get("exito"):
                msj_err = str(ajax_res.get("msj") or "").strip()
                if ajax_res.get("tipoMensaje") == 2:
                    msj_err = "Esta vacante en Empleos.Net exige completar un test previo diseñado por la empresa antes de postular."
                reporte["estado"] = "fallo_postulacion"
                reporte["detalle"] = msj_err or "Empleos.Net rechazó la postulación."
                reporte["errores"].append(reporte["detalle"])
                return reporte

            if alert_msgs and not ajax_res.get("exito"):
                reporte["estado"] = "fallo_postulacion"
                reporte["detalle"] = " | ".join(alert_msgs)
                reporte["errores"].append(reporte["detalle"])
                return reporte

            await spb.guardar_storage_state_completo(ctx, state_path_final)
            reporte["ok"] = True
            reporte["estado"] = "completado"
            reporte["sesion_ok"] = True
            reporte["modo"] = "postulacion_real"
            reporte["resultado_postulacion"] = {
                "enviado": True,
                "modo": "postulacion_real",
                "url_final": page.url,
                "mensaje": "Postulación procesada en Empleos.Net RD.",
            }
            return reporte
        finally:
            await spb.cerrar_contexto_persistente(ctx, None, lock_handle)
