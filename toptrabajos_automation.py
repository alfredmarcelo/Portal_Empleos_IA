"""
Automatización de TopTrabajos RD (https://www.toptrabajos.com/do/)
==================================================================
Respeta `robots.txt` operando únicamente sobre rutas públicas `/do/empleos/...`
con perfil Chromium persistente por usuario, exportando el CV en PDF desde MongoDB.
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

TOPTRABAJOS_WEB = "https://www.toptrabajos.com/do/"


async def aplicar_vacante_toptrabajos(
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
    """Llena la postulación directa de `/do/empleos/...` con el CV elegido en PDF."""
    uid, udoc, email_obj, cv = spb.resolver_usuario_y_cv(
        usuario_id=usuario_id,
        email=email,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto,
        descripcion_objetivo=f"{puesto or ''} {empresa or ''}".strip(),
        cv_id=cv_id,
        perfil_cv=perfil_cv,
    )
    reg_bd, mismo_correo, _ = spb.consultar_registro_plataforma_bd(udoc, "toptrabajos", email_obj)
    reporte: Dict[str, Any] = {
        "usuario_id": uid,
        "plataforma": "toptrabajos",
        "nombre_portal": "TopTrabajos RD",
        "candidato": cv.get("nombre_completo") or "Candidato",
        "email": email_obj,
        "correo_vacantes": email_obj,
        "modo_envio_real": bool(enviar),
        "registrada": True,
        "ya_existia": bool(reg_bd),
        "cuenta_creada": False,
        "correo_validado": True,
        "perfil_plataforma_completo": True,
        "sesion_activa": True,
        "sesion_reutilizada": bool(reg_bd),
        "reutilizo_estado_guardado": bool(reg_bd),
        "auth_estado": "sin_registro_requerido",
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
            p, uid, "toptrabajos", headless=headless, mismo_correo=mismo_correo
        )
        try:
            ruta_pdf, info_pdf = await spb.exportar_cv_pdf_usuario(ctx, cv, uid, "toptrabajos", reporte)
            reporte["pdf_cv_generado"] = ruta_pdf
            reporte["cv_export_info"] = info_pdf

            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto(url_vacante, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(1400)

            hay_cap, tipo_cap = await spb.detectar_captcha_en_pagina(page)
            if hay_cap:
                reporte["estado"] = "fallo_postulacion"
                reporte["detalle"] = f"TopTrabajos mostró verificación {tipo_cap}."
                reporte["errores"].append(reporte["detalle"])
                return reporte

            btn_send = page.locator("button:has-text('Enviar postulación'), button:has-text('Postular')").first
            if await btn_send.count() == 0:
                reporte["estado"] = "cerrada"
                reporte["detalle"] = "No se encontró el formulario de postulación en esta oferta de TopTrabajos RD."
                return reporte

            nombre_full = str(cv.get("nombre_completo") or (udoc or {}).get("nombre_completo") or "Candidato").strip()
            tel = re.sub(r"\D+", "", str(cv.get("telefono") or (udoc or {}).get("telefono") or ""))
            if tel.startswith("1") and len(tel) == 11:
                tel = tel[1:]
            tel_local = tel[:10] or "8090000000"

            inp_nombre = page.locator("main input[type='text']:visible, form input[type='text']:visible, input[type='text']:visible").first
            inp_email = page.locator("input[type='email']:visible").first
            inp_tel = page.locator("input#qa-phone, input[name='phone'], input[type='tel']").first
            inp_file = page.locator("input[type='file']").first

            if await inp_nombre.count() > 0:
                await inp_nombre.fill(nombre_full)
            if await inp_email.count() > 0:
                await inp_email.fill(email_obj)
            if await inp_tel.count() > 0:
                await inp_tel.fill(tel_local)
            if await inp_file.count() > 0 and os.path.exists(ruta_pdf):
                await inp_file.set_input_files(ruta_pdf)

            await page.wait_for_timeout(600)
            await pru._capturar(page, "toptrabajos_formulario_llenado.png", reporte)

            if not enviar:
                await spb.guardar_storage_state_completo(ctx, state_path_final)
                reporte["ok"] = True
                reporte["estado"] = "completado"
                reporte["sesion_ok"] = True
                reporte["sesion_reutilizada"] = bool(perfil_existia or reg_bd)
                reporte["modo"] = "pre_envio"
                reporte["detalle"] = "Formulario TopTrabajos RD rellenado con tu CV en PDF (sin enviar)."
                reporte["resultado_postulacion"] = {
                    "enviado": False,
                    "modo": "pre_envio",
                    "pdf_adjunto": os.path.basename(ruta_pdf),
                    "url_final": page.url,
                }
                return reporte

            await btn_send.click()
            await page.wait_for_timeout(2500)
            await pru._capturar(page, "toptrabajos_post_envio.png", reporte)
            await spb.guardar_storage_state_completo(ctx, state_path_final)
            pru._guardar_estado_plataforma_mongodb(
                uid, "toptrabajos", reporte, email_obj, TOPTRABAJOS_WEB, state_path_final,
                nombre_portal="TopTrabajos RD",
            )

            reporte["ok"] = True
            reporte["estado"] = "completado"
            reporte["sesion_ok"] = True
            reporte["modo"] = "postulacion_real"
            reporte["resultado_postulacion"] = {
                "enviado": True,
                "modo": "postulacion_real",
                "url_final": page.url,
                "mensaje": "Postulación enviada en TopTrabajos RD.",
            }
            return reporte
        finally:
            await spb.cerrar_contexto_persistente(ctx, None, lock_handle)
