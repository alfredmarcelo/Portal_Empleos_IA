"""
Automatización directa de ATS sin CAPTCHA (BreezyHR y Teamtailor)
==================================================================
Permite postular directamente en ofertas remotas internacionales enlazadas desde
`RemoteJobify`, `Remotos API`, `Aworkado` o `Kickstart Remote` cuyo destino sea
`*.breezy.hr` o `*.teamtailor.com`, reutilizando perfil Chromium persistente y
el CV PDF más afín del usuario en MongoDB.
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


def detectar_ats_soportado(url_objetivo: str) -> str:
    low = str(url_objetivo or "").strip().lower()
    if "breezy.hr" in low:
        return "breezy"
    if "teamtailor.com" in low:
        return "teamtailor"
    return ""


async def _aplicar_breezy(
    page,
    url_apply: str,
    perfil: Dict[str, Any],
    email: str,
    ruta_pdf: str,
    puesto: str,
    reporte: Dict[str, Any],
    *,
    enviar: bool = False,
) -> Dict[str, Any]:
    if not url_apply.rstrip("/").endswith("/apply") and "/p/" in url_apply:
        url_apply = url_apply.split("?", 1)[0].rstrip("/") + "/apply"

    await page.goto(url_apply, wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1200)
    hay_cap, tipo_cap = await spb.detectar_captcha_en_pagina(page)
    if hay_cap:
        return {"ok": False, "estado": "fallo_postulacion", "detalle": f"BreezyHR mostró verificación {tipo_cap}."}

    nombre_full = str(perfil.get("nombre_completo") or "Candidate").strip()
    tel = str(perfil.get("telefono") or "8090000000").strip()
    cover = spb.responder_texto_corto_con_cv("cover letter", perfil, puesto, max_chars=450)
    sal_digits = re.sub(r"\D+", "", str((perfil.get("salario_minimo") or ""))) or "0"

    if await page.locator("input[name='cName']").count() > 0:
        await page.fill("input[name='cName']", nombre_full)
    if await page.locator("input[name='cEmail']").count() > 0:
        await page.fill("input[name='cEmail']", email)
    if await page.locator("input[name='cPhoneNumber']").count() > 0:
        await page.fill("input[name='cPhoneNumber']", tel)
    if await page.locator("input[name='cSalary']").count() > 0:
        await page.fill("input[name='cSalary']", sal_digits)
    if await page.locator("textarea[name='cCoverLetter']").count() > 0:
        await page.fill("textarea[name='cCoverLetter']", cover)

    # Adjuntar CV PDF y esperar a que termine la carga/parseo ("Attached") sin pisar cEmail
    file_inp = page.locator("input[type='file'][name='cResume'], input#main-attachment").first
    if await file_inp.count() > 0 and os.path.exists(ruta_pdf):
        await file_inp.set_input_files(ruta_pdf)
        try:
            await page.locator("text=Uploading Resume").wait_for(state="hidden", timeout=12000)
        except Exception:
            await page.wait_for_timeout(3500)
    # Reafirmar correo/nombre por si el auto-parser del CV sobrescribió algún campo
    if await page.locator("input[name='cEmail']").count() > 0:
        if (await page.locator("input[name='cEmail']").input_value()).strip() != email:
            await page.fill("input[name='cEmail']", email)
    if await page.locator("input[name='cName']").count() > 0:
        if not (await page.locator("input[name='cName']").input_value()).strip():
            await page.fill("input[name='cName']", nombre_full)

    # Preguntas visibles personalizadas (excluyendo estrictamente honeypot `hp_*`)
    preguntas = page.locator("input[name*='_question_']:visible, textarea[name*='_question_']:visible")
    total_q = await preguntas.count()
    for i in range(min(total_q, 10)):
        el = preguntas.nth(i)
        el_name = (await el.get_attribute("name")) or ""
        if el_name.startswith("hp_"):
            continue
        el_type = ((await el.get_attribute("type")) or "").lower()
        if el_type in ("checkbox", "radio"):
            continue
        lbl_txt = await el.evaluate(
            """node => {
                const wrap = node.closest('.question, .form-group, li, div');
                return wrap ? (wrap.innerText || '').slice(0, 180) : '';
            }"""
        )
        ans = spb.responder_texto_corto_con_cv(lbl_txt, perfil, puesto, max_chars=200)
        await el.fill(ans)

    # Selects visibles requeridos sin valor
    selects = page.locator("form select:visible")
    for i in range(await selects.count()):
        s = selects.nth(i)
        cur_val = await s.input_value()
        if not cur_val:
            opts = await s.evaluate("el => [...el.options].map(o => o.value).filter(Boolean)")
            if opts:
                await s.select_option(opts[0])

    await pru._capturar(page, "breezy_formulario_llenado.png", reporte)
    if not enviar:
        return {"ok": True, "estado": "completado", "modo": "pre_envio", "url_final": page.url}

    btn_sub = page.locator("button:has-text('Submit Application'), button[type='submit']").last
    if await btn_sub.count() > 0:
        await btn_sub.click()
        await page.wait_for_timeout(3000)
    await pru._capturar(page, "breezy_post_envio.png", reporte)
    return {"ok": True, "estado": "completado", "modo": "postulacion_real", "url_final": page.url}


async def _aplicar_teamtailor(
    page,
    url_oferta: str,
    perfil: Dict[str, Any],
    email: str,
    ruta_pdf: str,
    puesto: str,
    reporte: Dict[str, Any],
    *,
    enviar: bool = False,
) -> Dict[str, Any]:
    await page.goto(url_oferta, wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1200)
    hay_cap, tipo_cap = await spb.detectar_captcha_en_pagina(page)
    if hay_cap:
        return {"ok": False, "estado": "fallo_postulacion", "detalle": f"Teamtailor mostró verificación {tipo_cap}."}

    # Cerrar diálogo de cookies si bloquea los botones de Teamtailor
    try:
        cookie_btn = page.locator(
            "dialog[data-controller*='cookies'] button:visible, "
            "button:has-text('Accept all'):visible, "
            "button:has-text('Accept'):visible, "
            "button:has-text('Dismiss'):visible"
        ).first
        if await cookie_btn.count() > 0:
            await cookie_btn.click(timeout=3000)
            await page.wait_for_timeout(500)
    except Exception:
        pass

    btn_apply = page.locator("a:has-text('Apply'):visible, button:has-text('Apply'):visible").first
    if await btn_apply.count() > 0 and await page.locator("#candidate_email").count() == 0:
        await btn_apply.scroll_into_view_if_needed()
        try:
            await btn_apply.click(timeout=8000)
        except Exception:
            await btn_apply.evaluate("el => el.click()")
        await page.wait_for_timeout(1500)

    nombres, ap1, ap2 = spb.split_nombre_apellidos_do(perfil)
    apellidos = f"{ap1} {ap2}".strip() or ap1 or nombres
    tel = str(perfil.get("telefono") or "+1 809 000 0000").strip()
    cover = spb.responder_texto_corto_con_cv("cover letter", perfil, puesto, max_chars=450)

    if await page.locator("#candidate_first_name").count() > 0:
        await page.fill("#candidate_first_name", nombres)
    if await page.locator("#candidate_last_name").count() > 0:
        await page.fill("#candidate_last_name", apellidos)
    if await page.locator("#candidate_email").count() > 0:
        await page.fill("#candidate_email", email)
    if await page.locator("#candidate_phone").count() > 0:
        await page.fill("#candidate_phone", tel)
    if await page.locator("#candidate_resume_remote_url").count() > 0 and os.path.exists(ruta_pdf):
        await page.locator("#candidate_resume_remote_url").set_input_files(ruta_pdf)
        try:
            await page.locator("text=Uploading").first.wait_for(state="hidden", timeout=12000)
        except Exception:
            await page.wait_for_timeout(4500)
    if await page.locator("#candidate_email").count() > 0:
        if (await page.locator("#candidate_email").input_value()).strip() != email:
            await page.fill("#candidate_email", email)
    if await page.locator("#candidate_job_applications_attributes_0_cover_letter").count() > 0:
        await page.fill("#candidate_job_applications_attributes_0_cover_letter", cover)
    if await page.locator("#candidate_consent_given").count() > 0:
        await page.locator("#candidate_consent_given").check()

    await pru._capturar(page, "teamtailor_formulario_llenado.png", reporte)
    if not enviar:
        return {"ok": True, "estado": "completado", "modo": "pre_envio", "url_final": page.url}

    btn_sub = page.locator("input[type='submit'][name='commit'], button:has-text('Submit application')").last
    if await btn_sub.count() > 0:
        await btn_sub.click()
        await page.wait_for_timeout(3000)
    await pru._capturar(page, "teamtailor_post_envio.png", reporte)
    return {"ok": True, "estado": "completado", "modo": "postulacion_real", "url_final": page.url}


async def aplicar_vacante_ats_directo(
    url_destino: str,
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
    """Ejecuta postulación ATS CAPTCHA-free (BreezyHR o Teamtailor) con el CV más afín en PDF."""
    ats = detectar_ats_soportado(url_destino)
    if not ats:
        return {
            "ok": False,
            "estado": "fallo_postulacion",
            "detalle": "URL ATS no soportada directamente.",
            "errores": ["URL ATS no soportada directamente."],
        }

    uid, udoc, email_obj, cv = spb.resolver_usuario_y_cv(
        usuario_id=usuario_id,
        email=email,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto,
        descripcion_objetivo=f"{puesto or ''} {empresa or ''}".strip(),
        cv_id=cv_id,
        perfil_cv=perfil_cv,
    )
    if (udoc or {}).get("salario_minimo") and not cv.get("salario_minimo"):
        cv = {**cv, "salario_minimo": udoc.get("salario_minimo")}
    nombre_portal = "BreezyHR" if ats == "breezy" else "Teamtailor"
    reporte: Dict[str, Any] = {
        "usuario_id": uid,
        "plataforma": ats,
        "nombre_portal": nombre_portal,
        "candidato": cv.get("nombre_completo") or "Candidato",
        "email": email_obj,
        "correo_vacantes": email_obj,
        "modo_envio_real": bool(enviar),
        "registrada": True,
        "ya_existia": False,
        "cuenta_creada": False,
        "correo_validado": True,
        "perfil_plataforma_completo": True,
        "sesion_activa": True,
        "sesion_reutilizada": False,
        "auth_estado": "sin_registro_requerido",
        "capturas": [],
        "errores": [],
        "vacante_elegida": {
            "id": id_oferta or "",
            "puesto": puesto or "",
            "empresa": empresa or "",
            "url_oferta": url_destino,
            "url_postular": url_destino,
        },
        "estado": "en_proceso",
    }

    async with async_playwright() as p:
        ctx, _, state_path_final, lock_handle, _ = await spb.abrir_contexto_persistente_plataforma(
            p, uid, ats, headless=headless, locale="en-US", mismo_correo=True
        )
        try:
            ruta_pdf, info_pdf = await spb.exportar_cv_pdf_usuario(ctx, cv, uid, ats, reporte)
            reporte["pdf_cv_generado"] = ruta_pdf
            reporte["cv_export_info"] = info_pdf
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()

            if ats == "breezy":
                res_ats = await _aplicar_breezy(page, url_destino, cv, email_obj, ruta_pdf, puesto or "", reporte, enviar=enviar)
            else:
                res_ats = await _aplicar_teamtailor(page, url_destino, cv, email_obj, ruta_pdf, puesto or "", reporte, enviar=enviar)

            await spb.guardar_storage_state_completo(ctx, state_path_final)
            if not res_ats.get("ok"):
                reporte["estado"] = res_ats.get("estado") or "fallo_postulacion"
                reporte["detalle"] = res_ats.get("detalle") or f"Error procesando formulario {nombre_portal}."
                reporte["errores"].append(reporte["detalle"])
                return reporte

            reporte["ok"] = True
            reporte["estado"] = "completado"
            reporte["sesion_ok"] = True
            reporte["modo"] = res_ats.get("modo") or ("postulacion_real" if enviar else "pre_envio")
            reporte["resultado_postulacion"] = {
                "enviado": bool(enviar),
                "modo": reporte["modo"],
                "url_final": res_ats.get("url_final") or page.url,
                "pdf_adjunto": os.path.basename(ruta_pdf),
            }
            return reporte
        finally:
            await spb.cerrar_contexto_persistente(ctx, None, lock_handle)
