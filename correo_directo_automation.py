"""
Automatización por Correo Directo (Gmail OAuth + CV PDF + Carta IA)
====================================================================
Unifica la postulación por correo electrónico para portales que exponen `mailto:` o dirección de
reclutamiento en el detalle de la oferta sin requerir registro de portal:
- Curriculum.do (`Aplicar por correo` con `mailto:` real)
- WeRemoto (`mailto:` o correo del reclutador; detecta Tally hCaptcha sin intentar evadirlo)
- Wellfound / Remotos API / RemoteJobs.lat / Los Clasificados RD (cuando incluyen email directo)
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


async def enviar_o_previsualizar_correo_directo(
    *,
    context,
    email_destino: str,
    url_vacante: str,
    plataforma: str,
    nombre_portal: str,
    puesto: str,
    empresa: str,
    descripcion: str,
    usuario_id: str,
    email_remitente: str,
    perfil_cv: Dict[str, Any],
    reporte: Dict[str, Any],
    enviar: bool = False,
    asunto_sugerido: str = "",
) -> Dict[str, Any]:
    """Reutiliza el exportador PDF y Gmail OAuth (`tuempleord_automation`) para enviar o previsualizar."""
    ruta_pdf, info_pdf = await spb.exportar_cv_pdf_usuario(context, perfil_cv, usuario_id, plataforma, reporte)
    reporte["pdf_cv_generado"] = ruta_pdf
    reporte["cv_export_info"] = info_pdf

    redaccion = te.redactar_correo_postulacion_ia(
        cv=perfil_cv,
        puesto=puesto or "Vacante",
        empresa=empresa or "",
        descripcion=descripcion or "",
        asunto_mailto=asunto_sugerido or "",
    )
    asunto = redaccion.get("asunto") or f"Postulación: {puesto or 'Vacante'} - {perfil_cv.get('nombre_completo') or ''}"
    cuerpo = redaccion.get("cuerpo") or ""
    tamano_pdf = os.path.getsize(ruta_pdf) if ruta_pdf and os.path.exists(ruta_pdf) else 0

    await te._capturar_vista_previa_correo_tuempleord(
        context=context,
        reporte=reporte,
        email_origen=email_remitente,
        correo_destino=email_destino,
        asunto=asunto,
        cuerpo=cuerpo,
        ruta_pdf=ruta_pdf,
        tamano_pdf=tamano_pdf,
        puesto=puesto or "",
        empresa=empresa or "",
        url_objetivo=url_vacante,
        cv_nombre=str(perfil_cv.get("nombre_completo") or "CV"),
    )

    if not enviar:
        reporte["ok"] = True
        reporte["estado"] = "completado"
        reporte["sesion_ok"] = True
        reporte["auth_estado"] = "correo_oauth_disponible"
        reporte["modo"] = "pre_envio"
        reporte["detalle"] = f"Vista previa de correo directo a {email_destino} preparada (sin enviar)."
        reporte["resultado_postulacion"] = {
            "enviado": False,
            "modo": "pre_envio",
            "destinatario": email_destino,
            "asunto": asunto,
            "pdf_adjunto": os.path.basename(ruta_pdf) if ruta_pdf else "",
            "url_final": url_vacante,
        }
        return reporte

    oauth, gmail, oauth_err = te._verificar_gmail_oauth_tuempleord(email_remitente)
    if oauth_err or oauth is None or gmail is None:
        reporte["estado"] = "pendiente_validacion_correo"
        reporte["auth_estado"] = "pendiente_validacion_correo"
        reporte["detalle"] = oauth_err or f"El correo {email_remitente} no tiene token Gmail OAuth activo."
        reporte["errores"].append(reporte["detalle"])
        return reporte

    if not ruta_pdf or not os.path.isfile(ruta_pdf) or os.path.getsize(ruta_pdf) < 200:
        reporte["estado"] = "fallo_postulacion"
        reporte["detalle"] = "No se pudo generar el archivo PDF del currículum para adjuntarlo."
        reporte["errores"].append(reporte["detalle"])
        return reporte

    dest_norm = (email_destino or "").strip().lower()
    gmail.politica.destinatarios_envio_permitidos = [dest_norm] if dest_norm else []
    try:
        enviado = gmail.enviar_correo(
            destinatario=email_destino,
            asunto=asunto,
            cuerpo=cuerpo,
            adjuntos=[ruta_pdf],
        )
    except Exception as exc:
        msg = f"Error al enviar la postulación por Gmail API a {email_destino}: {exc}"
        low_exc = str(exc).lower()
        es_auth = any(k in low_exc for k in ("401", "invalid_grant", "token", "unauthorized", "auth"))
        reporte["estado"] = "pendiente_validacion_correo" if es_auth else "fallo_postulacion"
        if es_auth:
            reporte["auth_estado"] = "pendiente_validacion_correo"
        reporte["detalle"] = msg
        reporte["errores"].append(msg)
        return reporte

    if not enviado or not (isinstance(enviado, dict) and enviado.get("enviado")):
        msg = f"Gmail API no confirmó el envío del correo a {email_destino}."
        reporte["estado"] = "fallo_postulacion"
        reporte["detalle"] = msg
        reporte["errores"].append(msg)
        return reporte

    reporte["ok"] = True
    reporte["enviado"] = True
    reporte["estado"] = "completado"
    reporte["sesion_ok"] = True
    reporte["modo"] = "correo_oauth_directo"
    reporte["detalle"] = f"Postulación enviada por Gmail a {email_destino}."
    reporte["resultado_postulacion"] = {
        "enviado": True,
        "modo": "correo_oauth_directo",
        "destinatario": email_destino,
        "asunto": asunto,
        "message_id": (enviado or {}).get("id") if isinstance(enviado, dict) else "",
        "thread_id": (enviado or {}).get("thread_id") if isinstance(enviado, dict) else "",
        "pdf_adjunto": os.path.basename(ruta_pdf),
        "url_final": url_vacante,
        "mensaje": f"Postulación enviada por Gmail a {email_destino}.",
    }
    return reporte


async def _extraer_destino_en_pagina(page, url_vacante: str) -> Dict[str, Any]:
    await page.goto(url_vacante, wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1200)
    hay_cap, tipo_cap = await spb.detectar_captcha_en_pagina(page)
    if hay_cap:
        return {"bloqueado_captcha": tipo_cap}

    data = await page.evaluate(
        """() => {
            const mailtos = [...document.querySelectorAll('a[href^="mailto:"]')].map(a => a.getAttribute('href') || '');
            const cfEls = [...document.querySelectorAll('[data-cfemail]')].map(e => e.getAttribute('data-cfemail') || '');
            const extLinks = [...document.querySelectorAll('a')].map(a => ({t: (a.innerText||'').trim(), h: a.href||''}))
                .filter(x => /breezy\\.hr|teamtailor\\.com/i.test(x.h));
            const tallyLinks = [...document.querySelectorAll('a[href*="aplicar.weremoto"], a[href*="tally.so"], iframe[src*="hcaptcha"]')].map(e => e.href || e.src || '');
            const bodyTxt = (document.body?.innerText || '').slice(0, 2500);
            return {mailtos, cfEls, extLinks, tallyLinks, bodyTxt};
        }"""
    )

    email_found = ""
    asunto_found = ""
    for raw_mt in (data.get("mailtos") or []):
        em, asu = te.parsear_mailto_tuempleord(raw_mt)
        em = te._sanitizar_email_extraido(em)
        if te._es_email_empleador_valido(em):
            email_found, asunto_found = em, asu
            break
    if not email_found:
        for hx in (data.get("cfEls") or []):
            em = te._sanitizar_email_extraido(te.decodificar_cf_email(hx))
            if te._es_email_empleador_valido(em):
                email_found = em
                break
    if not email_found:
        for cand in re.findall(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", data.get("bodyTxt") or ""):
            em = te._sanitizar_email_extraido(cand)
            if te._es_email_empleador_valido(em) and not any(b in em.lower() for b in ("curriculum.do", "weremoto.com", "wellfound.com", "example.")):
                email_found = em
                break

    ext_ats = ""
    if data.get("extLinks"):
        ext_ats = str(data["extLinks"][0].get("h") or "").strip()

    return {
        "email": email_found,
        "asunto": asunto_found,
        "ext_ats": ext_ats,
        "tiene_tally_hcaptcha": bool(data.get("tallyLinks")),
        "descripcion": (data.get("bodyTxt") or "")[:1200],
    }


async def aplicar_vacante_correo_directo(
    url_vacante: str,
    *,
    plataforma: str = "curriculumdo",
    nombre_portal: str = "Curriculum.do",
    id_oferta: Optional[str] = None,
    puesto: Optional[str] = None,
    empresa: Optional[str] = None,
    email_catalogo: Optional[str] = None,
    descripcion_catalogo: Optional[str] = None,
    usuario_id: str = "default_user",
    email: Optional[str] = None,
    usuario_doc: Optional[Dict[str, Any]] = None,
    cv_id: Optional[str] = None,
    perfil_cv: Optional[Dict[str, Any]] = None,
    enviar: bool = False,
    headless: bool = True,
) -> Dict[str, Any]:
    """Resuelve correo real del empleador (o ATS sin CAPTCHA enlazado) y postula con el CV elegido."""
    uid, udoc, email_rem, cv = spb.resolver_usuario_y_cv(
        usuario_id=usuario_id,
        email=email,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto,
        descripcion_objetivo=descripcion_catalogo or f"{puesto or ''} {empresa or ''}".strip(),
        cv_id=cv_id,
        perfil_cv=perfil_cv,
    )
    reporte: Dict[str, Any] = {
        "usuario_id": uid,
        "plataforma": plataforma,
        "nombre_portal": nombre_portal,
        "candidato": cv.get("nombre_completo") or "Candidato",
        "email": email_rem,
        "correo_vacantes": email_rem,
        "modo_envio_real": bool(enviar),
        "registrada": True,
        "ya_existia": False,
        "cuenta_creada": False,
        "correo_validado": True,
        "perfil_plataforma_completo": True,
        "sesion_activa": True,
        "sesion_reutilizada": False,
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

    email_clean = te._sanitizar_email_extraido(str(email_catalogo or ""))
    if not te._es_email_empleador_valido(email_clean):
        email_clean = ""

    async with async_playwright() as p:
        ctx, _, state_path_final, lock_handle, _ = await spb.abrir_contexto_persistente_plataforma(
            p, uid, plataforma, headless=headless, mismo_correo=True
        )
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            asunto_sug = ""
            desc_final = str(descripcion_catalogo or "").strip()

            if not email_clean and str(url_vacante or "").startswith("http"):
                det = await _extraer_destino_en_pagina(page, url_vacante)
                if det.get("bloqueado_captcha"):
                    reporte["estado"] = "fallo_postulacion"
                    reporte["detalle"] = f"{nombre_portal} mostró verificación {det['bloqueado_captcha']}."
                    reporte["errores"].append(reporte["detalle"])
                    return reporte
                if det.get("ext_ats"):
                    await spb.cerrar_contexto_persistente(ctx, None, lock_handle)
                    lock_handle = None
                    ctx = None
                    from ats_directo_automation import aplicar_vacante_ats_directo
                    return await aplicar_vacante_ats_directo(
                        det["ext_ats"],
                        id_oferta=id_oferta,
                        puesto=puesto,
                        empresa=empresa,
                        usuario_id=uid,
                        email=email_rem,
                        usuario_doc=udoc,
                        cv_id=cv_id,
                        perfil_cv=cv,
                        enviar=enviar,
                        headless=headless,
                    )
                email_clean = det.get("email") or ""
                asunto_sug = det.get("asunto") or ""
                desc_final = desc_final or det.get("descripcion") or ""
                if not email_clean and det.get("tiene_tally_hcaptcha"):
                    reporte["estado"] = "fallo_postulacion"
                    reporte["detalle"] = f"Esta oferta en {nombre_portal} dirige a formulario protegido con hCaptcha/Tally."
                    reporte["errores"].append(reporte["detalle"])
                    return reporte

            if not email_clean:
                reporte["estado"] = "fallo_postulacion"
                reporte["detalle"] = f"Esta vacante en {nombre_portal} no expone correo directo ni formulario ATS sin CAPTCHA."
                reporte["errores"].append(reporte["detalle"])
                return reporte

            res = await enviar_o_previsualizar_correo_directo(
                context=ctx,
                email_destino=email_clean,
                url_vacante=url_vacante,
                plataforma=plataforma,
                nombre_portal=nombre_portal,
                puesto=puesto or "Vacante",
                empresa=empresa or "",
                descripcion=desc_final,
                usuario_id=uid,
                email_remitente=email_rem,
                perfil_cv=cv,
                reporte=reporte,
                enviar=enviar,
                asunto_sugerido=asunto_sug,
            )
            await spb.guardar_storage_state_completo(ctx, state_path_final)
            return res
        finally:
            if ctx is not None:
                await spb.cerrar_contexto_persistente(ctx, None, lock_handle)
