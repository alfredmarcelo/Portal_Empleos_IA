"""
Automatización de Enlace Laboral RD (https://enlacelaboralrd.com/)
=================================================================
Arquitectura unificada respetando `robots.txt` (`/banco-de-talento` y `/vacantes/<uuid>`):
1. Primera vez: registra el perfil del candidato en `/banco-de-talento` con el CV elegido y guarda
   `plataformas_registradas.enlacelaboral = True` más cookies y perfil Chromium persistente.
2. En `/vacantes/<uuid>`: hace clic en `Aplicar` para abrir `[role="dialog"]`:
   - Si existe formulario integrado (`Tu nombre completo`, `Tu WhatsApp o correo`, experiencia y
     checkbox `consentimiento`), lo rellena con datos reales del CV y lo envía (o valida en `pre_envio`).
   - Si no existe formulario o la oferta indica `ENVÍA TU CV A ESTE CORREO <correo>`, envía el CV
     en PDF por Gmail OAuth cuando está autorizado (o genera vista previa en `pre_envio`).
"""

from __future__ import annotations

import os
import re
import sys
from typing import Any, Dict, Optional

from playwright.async_api import async_playwright

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
QDRANT_DB_DIR = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
for _p in (BASE_DIR, QDRANT_DB_DIR):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import Prueba_registrar_usuario as pru
import sesion_persistente_browser as spb
import tuempleord_automation as te

ENLACE_WEB = "https://enlacelaboralrd.com"
ENLACE_TALENTO_URL = "https://enlacelaboralrd.com/banco-de-talento"


def _resolver_area_enlace(perfil: Dict[str, Any], puesto: str = "") -> str:
    txt = pru._quitar_acentos(f"{puesto} {perfil.get('titulo_profesional') or ''} {perfil.get('resumen') or ''}").lower()
    if any(k in txt for k in ("software", "python", "react", "desarrollador", "redes", "soporte", "tecnologia", "sistemas", "ti ", "it ")):
        return "Tecnología"
    if any(k in txt for k in ("contab", "finanz", "auditor", "cxc", "cxp")):
        return "Contabilidad y Finanzas"
    if any(k in txt for k in ("recurso", "rrhh", "reclut", "talento")):
        return "Recursos Humanos"
    if any(k in txt for k in ("mercad", "marketing", "social", "diseno", "comunicacion")):
        return "Mercadeo y Comunicación"
    if any(k in txt for k in ("almacen", "logist", "despacho", "inventario")):
        return "Logística"
    if any(k in txt for k in ("servicio al cliente", "atencion", "call center", "recepcion")):
        return "Servicio al Cliente"
    if any(k in txt for k in ("venta", "comercial", "ejecutivo")):
        return "Ventas"
    return "Administración"


def _resolver_provincia_enlace(ubicacion: str) -> str:
    u = pru._quitar_acentos(ubicacion).lower()
    if "distrito nacional" in u:
        return "Distrito Nacional"
    if "santiago" in u:
        return "Santiago"
    if "punta cana" in u or "altagracia" in u:
        return "La Altagracia (Punta Cana)"
    if "romana" in u:
        return "La Romana"
    if "puerto plata" in u:
        return "Puerto Plata"
    if "san cristobal" in u:
        return "San Cristóbal"
    return "Santo Domingo"


async def _registrar_banco_talento_enlace(
    page,
    perfil: Dict[str, Any],
    usuario_doc: Optional[Dict[str, Any]],
    email: str,
    puesto_objetivo: str,
    reporte: Dict[str, Any],
    *,
    enviar_registro: bool = False,
) -> Dict[str, Any]:
    await page.goto(ENLACE_TALENTO_URL, wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1200)
    hay_cap, tipo_cap = await spb.detectar_captcha_en_pagina(page)
    if hay_cap:
        return {"ok": False, "error": f"Enlace Laboral mostró verificación {tipo_cap} en /banco-de-talento."}

    nombre_full = str(perfil.get("nombre_completo") or (usuario_doc or {}).get("nombre_completo") or "Candidato").strip()
    tel = str(perfil.get("telefono") or (usuario_doc or {}).get("telefono_whatsapp") or (usuario_doc or {}).get("telefono") or "").strip()
    tel_clean = re.sub(r"[^\d\-\s()]", "", tel)[:20] or "809 000 0000"
    puesto_des = str(perfil.get("titulo_profesional") or puesto_objetivo or "Profesional").strip()[:90]
    ubic_mongo = ", ".join(x for x in ((usuario_doc or {}).get("ciudad"), (usuario_doc or {}).get("provincia")) if x)
    ubicacion = str(perfil.get("ubicacion") or ubic_mongo or (usuario_doc or {}).get("ubicacion") or "Santo Domingo").strip()

    form = page.locator("form").first
    if await form.count() == 0:
        return {"ok": False, "error": "No se encontró el formulario /banco-de-talento en Enlace Laboral."}

    inputs_text = form.locator("input:not([type='hidden']):not([type='checkbox']):not([type='submit'])")
    if await inputs_text.count() >= 4:
        await inputs_text.nth(0).fill(nombre_full)
        await inputs_text.nth(1).fill(tel_clean)
        await inputs_text.nth(2).fill(email)
        await inputs_text.nth(3).fill(puesto_des)

    selects = form.locator("select")
    if await selects.count() >= 1:
        await selects.nth(0).select_option(label=_resolver_area_enlace(perfil, puesto_objetivo))
    if await selects.count() >= 2:
        await selects.nth(1).select_option(label=_resolver_provincia_enlace(ubicacion))

    await pru._capturar(page, "enlacelaboral_banco_talento.png", reporte)
    if not enviar_registro:
        return {"ok": True, "registrada": False}

    btn_sub = form.locator("button[type='submit']").first
    if await btn_sub.count() > 0:
        await btn_sub.click()
        await page.wait_for_timeout(2000)
    return {"ok": True, "registrada": True}


async def aplicar_vacante_enlacelaboral(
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
    """Automatiza Enlace Laboral RD: registro único en Banco de Talento + postulación por modal/correo."""
    uid, udoc, email_obj, cv = spb.resolver_usuario_y_cv(
        usuario_id=usuario_id,
        email=email,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto,
        descripcion_objetivo=f"{puesto or ''} {empresa or ''}".strip(),
        cv_id=cv_id,
        perfil_cv=perfil_cv,
    )
    reg_bd, mismo_correo, _ = spb.consultar_registro_plataforma_bd(udoc, "enlacelaboral", email_obj)
    reporte: Dict[str, Any] = {
        "usuario_id": uid,
        "plataforma": "enlacelaboral",
        "nombre_portal": "Enlace Laboral RD",
        "candidato": cv.get("nombre_completo") or "Candidato",
        "email": email_obj,
        "correo_vacantes": email_obj,
        "modo_envio_real": bool(enviar),
        "registrada": bool(reg_bd),
        "ya_existia": bool(reg_bd),
        "cuenta_creada": False,
        "correo_validado": bool(reg_bd),
        "perfil_plataforma_completo": bool(reg_bd),
        "sesion_activa": True,
        "sesion_reutilizada": bool(reg_bd),
        "reutilizo_estado_guardado": bool(reg_bd),
        "capturas": [],
        "errores": [],
        "vacante_elegida": {
            "id": id_oferta or "",
            "puesto": puesto or "",
            "empresa": empresa or "",
            "url_oferta": url_vacante,
            "url_postular": url_vacante,
        },
        "estado": "en_proceso",
    }

    async with async_playwright() as p:
        ctx, _, state_path_final, lock_handle, perfil_existia = await spb.abrir_contexto_persistente_plataforma(
            p, uid, "enlacelaboral", headless=headless, mismo_correo=mismo_correo
        )
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            if not reg_bd:
                res_reg = await _registrar_banco_talento_enlace(
                    page, cv, udoc, email_obj, puesto or "", reporte, enviar_registro=enviar
                )
                if not res_reg.get("ok"):
                    reporte["estado"] = "fallo_postulacion"
                    reporte["detalle"] = res_reg.get("error") or "Error preparando perfil en Enlace Laboral."
                    reporte["errores"].append(reporte["detalle"])
                    return reporte
                if enviar and res_reg.get("registrada"):
                    reporte["registrada"] = True
                    reporte["cuenta_creada"] = True
                    reporte["perfil_plataforma_completo"] = True
                    reporte["auth_estado"] = "cuenta_creada_y_autenticada"
                    await spb.guardar_storage_state_completo(ctx, state_path_final)
                    pru._guardar_estado_plataforma_mongodb(
                        uid, "enlacelaboral", reporte, email_obj, ENLACE_WEB, state_path_final,
                        nombre_portal="Enlace Laboral RD",
                    )
                else:
                    reporte["auth_estado"] = "pre_envio_registro_validado"
            else:
                reporte["auth_estado"] = "cuenta_existente_reutilizada" if perfil_existia else "cuenta_existente_autenticada"

            # Navegar a la oferta específica
            await page.goto(url_vacante, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(1200)
            hay_cap, tipo_cap = await spb.detectar_captcha_en_pagina(page)
            if hay_cap:
                reporte["estado"] = "fallo_postulacion"
                reporte["detalle"] = f"Enlace Laboral mostró verificación {tipo_cap}."
                reporte["errores"].append(reporte["detalle"])
                return reporte

            btn_ap = page.locator(
                "main a.btn-aplicar:has-text('Aplicar'):visible, "
                "main button:has-text('Aplicar'):visible, "
                "a.btn-aplicar:has-text('Aplicar'):visible"
            ).first
            if await btn_ap.count() == 0:
                btn_ap = page.locator("button:has-text('Aplicar'):visible, a:has-text('Aplicar'):visible").first
            if await btn_ap.count() == 0:
                reporte["estado"] = "cerrada"
                reporte["detalle"] = "No se encontró el botón Aplicar en esta vacante de Enlace Laboral RD."
                return reporte

            href_ap = (await btn_ap.get_attribute("href") or "").strip()
            if href_ap.lower().startswith("mailto:"):
                from correo_directo_automation import enviar_o_previsualizar_correo_directo

                em_href, as_href = te.parsear_mailto_tuempleord(href_ap)
                if te._es_email_empleador_valido(em_href):
                    return await enviar_o_previsualizar_correo_directo(
                        context=ctx,
                        email_destino=em_href,
                        url_vacante=url_vacante,
                        plataforma="enlacelaboral",
                        nombre_portal="Enlace Laboral RD",
                        puesto=puesto or "Vacante",
                        empresa=empresa or "",
                        descripcion="",
                        usuario_id=uid,
                        email_remitente=email_obj,
                        perfil_cv=cv,
                        reporte=reporte,
                        enviar=enviar,
                        asunto_sugerido=as_href or (f"Aplicación: {puesto}" if puesto else ""),
                    )

            await btn_ap.click()
            await page.wait_for_timeout(1200)

            modal_info = await page.evaluate(
                """() => {
                    const d = document.querySelector('[role="dialog"]');
                    if (!d) return { abierto: false, texto: '' };
                    const tieneForm = !!d.querySelector('input[placeholder*="nombre" i], textarea');
                    return { abierto: true, texto: (d.innerText || ''), tieneForm };
                }"""
            )
            texto_mod = modal_info.get("texto") or ""
            m_mail = re.search(r"([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})", texto_mod)
            email_emp = m_mail.group(1).strip() if m_mail and te._es_email_empleador_valido(m_mail.group(1)) else ""

            if modal_info.get("tieneForm"):
                dlg = page.locator("[role='dialog']").first
                inp_nom = dlg.locator("input[placeholder*='nombre' i]").first
                inp_cto = dlg.locator("input[placeholder*='WhatsApp' i], input[placeholder*='correo' i]").first
                txt_exp = dlg.locator("textarea").first
                chk_cons = dlg.locator("input[type='checkbox'][name='consentimiento'], input[type='checkbox']").first

                nombre_full = str(cv.get("nombre_completo") or "Candidato").strip()
                contacto = str(cv.get("telefono") or email_obj).strip()
                resumen_exp = spb.responder_texto_corto_con_cv("experiencia", cv, puesto or "", max_chars=360)

                if await inp_nom.count() > 0:
                    await inp_nom.fill(nombre_full)
                if await inp_cto.count() > 0:
                    await inp_cto.fill(contacto)
                if await txt_exp.count() > 0:
                    await txt_exp.fill(resumen_exp)
                if await chk_cons.count() > 0:
                    await chk_cons.check()

                await pru._capturar(page, "enlacelaboral_modal_llenado.png", reporte)
                if not enviar:
                    reporte["ok"] = True
                    reporte["estado"] = "completado"
                    reporte["sesion_ok"] = True
                    reporte["modo"] = "pre_envio"
                    reporte["detalle"] = "Formulario de Enlace Laboral RD rellenado desde tu CV (sin enviar)."
                    reporte["resultado_postulacion"] = {
                        "enviado": False,
                        "modo": "pre_envio",
                        "email_alternativo": email_emp,
                        "url_final": page.url,
                    }
                    return reporte

                sub_btn = dlg.locator("button[type='submit']").last
                if await sub_btn.count() > 0:
                    await sub_btn.click()
                    await page.wait_for_timeout(2000)
                await pru._capturar(page, "enlacelaboral_post_envio.png", reporte)
                await spb.guardar_storage_state_completo(ctx, state_path_final)
                reporte["ok"] = True
                reporte["estado"] = "completado"
                reporte["sesion_ok"] = True
                reporte["modo"] = "postulacion_real"
                reporte["resultado_postulacion"] = {
                    "enviado": True,
                    "modo": "formulario_enlacelaboral",
                    "url_final": page.url,
                    "mensaje": "Postulación enviada en Enlace Laboral RD.",
                }
                return reporte

            if email_emp:
                from correo_directo_automation import enviar_o_previsualizar_correo_directo

                return await enviar_o_previsualizar_correo_directo(
                    context=ctx,
                    email_destino=email_emp,
                    url_vacante=url_vacante,
                    plataforma="enlacelaboral",
                    nombre_portal="Enlace Laboral RD",
                    puesto=puesto or "Vacante",
                    empresa=empresa or "",
                    descripcion=texto_mod[:900],
                    usuario_id=uid,
                    email_remitente=email_obj,
                    perfil_cv=cv,
                    reporte=reporte,
                    enviar=enviar,
                    asunto_sugerido=f"Aplicación: {puesto}" if puesto else "",
                )

            reporte["estado"] = "fallo_postulacion"
            reporte["detalle"] = "Esta oferta en Enlace Laboral RD solo acepta contacto manual (WhatsApp/externo) sin correo ni formulario."
            reporte["errores"].append(reporte["detalle"])
            return reporte
        finally:
            await spb.cerrar_contexto_persistente(ctx, None, lock_handle)
