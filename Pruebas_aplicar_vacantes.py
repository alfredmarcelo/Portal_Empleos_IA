#!/usr/bin/env python3
"""
Automatización de postulación a vacantes en TrabajosDiarios.com con Playwright + IA local (Ollama).

Flujo:
1. Carga el currículum real del candidato desde MongoDB (`cargar_perfil_cv`).
2. Reutiliza la sesión autenticada guardada por `Prueba_registrar_usuario.py`
   (o ejecuta autenticación automática vía Gmail OAuth si hace falta).
3. Audita/rellena campos extra del perfil candidato (`/candidatos/perfil`) usando Ollama + CV
   (en vista previa salvo `--actualizar-perfil`).
4. Busca vacantes afines al CV en `/ofertas-trabajo` y elige la de mayor afinidad con Ollama.
5. Detecta formularios y preguntas extra al postular, generando respuestas con Ollama
   estrictamente basadas en el CV real + adjuntando CV PDF generado del CV en MongoDB.
6. Toma capturas de pantalla antes del envío final (`--enviar` para confirmar envío real).
   Opcionalmente, `--test-campos-extra` ejecuta además una verificación end-to-end del
   rellenado IA sobre un cuestionario completo de preguntas adicionales antes de enviar.
"""

import os
import re
import sys
import json
import asyncio
import argparse
from typing import Any, Dict, List, Optional, Tuple

import httpx

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import Prueba_registrar_usuario as pru  # noqa: E402
import correos_pruebas as cp  # noqa: E402
from deepseek_client import (  # noqa: E402
    DEFAULT_DEEPSEEK_MODEL,
    DeepSeekAPIError,
    deepseek_json_sync,
    resolver_modelo_deepseek,
)

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
APP_FRONTEND_URL = os.getenv("APP_FRONTEND_URL", "http://localhost:5173")
DEFAULT_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_trabajosdiarios.json")
EMPLEATEYA_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_empleateya.json")
CHIRIPAS_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_chiripas.json")
COMPUTRABAJO_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_computrabajo.json")
ALDABA_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_aldaba.json")
TUEMPLEORD_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_tuempleord.json")
EMPLEOSNET_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_empleosnet.json")
ENLACELABORAL_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_enlaceaboral.json")
TOPTRABAJOS_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_toptrabajos.json")
CURRICULUMDO_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_curriculumdo.json")
REMOTEJOBIFY_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_remotejobify.json")
WEREMOTO_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_weremoto.json")
REMOTOS_API_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_remotos_api.json")
REMOTEJOBSLAT_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_remotejobslat.json")
AWORKADO_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_aworkado.json")
KICKSTART_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_kickstartremote.json")
WELLFOUND_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_wellfound.json")
ASHBY_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_ashby.json")
LOSCLASIFICADOS_VACANTES_JSON = os.path.join(BASE_DIR, "backend", "Scrap", "vacantes_losclasificadosrd.json")
_CATALOGOS_POR_PLATAFORMA = {
    "trabajosdiarios": DEFAULT_VACANTES_JSON,
    "empleateya": EMPLEATEYA_VACANTES_JSON,
    "chiripas": CHIRIPAS_VACANTES_JSON,
    "computrabajo": COMPUTRABAJO_VACANTES_JSON,
    "aldaba": ALDABA_VACANTES_JSON,
    "tuempleord": TUEMPLEORD_VACANTES_JSON,
    "empleosnet": EMPLEOSNET_VACANTES_JSON,
    "enlacelaboral": ENLACELABORAL_VACANTES_JSON,
    "toptrabajos": TOPTRABAJOS_VACANTES_JSON,
    "curriculumdo": CURRICULUMDO_VACANTES_JSON,
    "remotejobify": REMOTEJOBIFY_VACANTES_JSON,
    "weremoto": WEREMOTO_VACANTES_JSON,
    "remotos_api": REMOTOS_API_VACANTES_JSON,
    "remotejobslat": REMOTEJOBSLAT_VACANTES_JSON,
    "aworkado": AWORKADO_VACANTES_JSON,
    "kickstartremote": KICKSTART_VACANTES_JSON,
    "wellfound": WELLFOUND_VACANTES_JSON,
    "ashby": ASHBY_VACANTES_JSON,
    "losclasificadosrd": LOSCLASIFICADOS_VACANTES_JSON,
}
CATALOGOS_VACANTES_DEFAULT = tuple(_CATALOGOS_POR_PLATAFORMA.values())
_PORTALES_DIRECTOS_NUEVOS = frozenset({
    "empleosnet", "enlacelaboral", "toptrabajos", "curriculumdo",
    "breezy", "teamtailor", "remotejobify", "weremoto", "remotos_api",
    "remotejobslat", "aworkado", "kickstartremote", "wellfound", "losclasificadosrd",
})
TRABAJOSDIARIOS_BASE = pru.TRABAJOSDIARIOS_BASE
EMPLEATEYA_BASE = "https://empleateya.mt.gob.do"
CHIRIPAS_BASE = "https://chiripas.com"
COMPUTRABAJO_BASE = "https://do.computrabajo.com"
ALDABA_BASE = "https://www.aldaba.com"
TUEMPLEORD_BASE = "https://tuempleord.do"
SCREENSHOTS_DIR = pru.SCREENSHOTS_DIR
CAMPOS_EXCLUSION_SALARIO = (
    "pretension_salarial",
    "pretensión salarial",
    "pretencion salarial",
    "salario",
    "sueldo",
    "remuneracion",
    "remuneración",
)


def _es_campo_salario(campo: Dict[str, Any]) -> bool:
    """Devuelve True si el campo corresponde a pretensión salarial para dejarlo por defecto."""
    texto = " ".join([
        str(campo.get("label") or ""),
        str(campo.get("name") or ""),
        str(campo.get("id") or ""),
        str(campo.get("placeholder") or ""),
    ]).lower()
    return any(k in texto for k in CAMPOS_EXCLUSION_SALARIO)


def formatear_cv_para_ia(cv: Dict[str, Any]) -> str:
    """Serializa el currículum y detalles específicos del candidato a texto compacto para el LLM."""
    lineas = [
        f"Nombre completo: {cv.get('nombre_completo') or ''}",
        f"Correo: {cv.get('email') or ''}",
        f"Teléfono: {cv.get('telefono') or ''}",
        f"Ubicación: {cv.get('ubicacion') or ''}",
        f"Título profesional: {cv.get('titulo_profesional') or ''}",
    ]
    idiomas = cv.get("idiomas") or []
    if idiomas:
        lineas.append("Idiomas: " + json.dumps(idiomas, ensure_ascii=False))

    campos_extra = (
        ("anios_experiencia", "Años de experiencia declarados"),
        ("salario_minimo", "Pretensión / salario mínimo"),
        ("disponibilidad_inicio", "Disponibilidad de inicio"),
        ("horario_disponible", "Horario disponible"),
        ("jornada_trabajo", "Jornada preferida"),
        ("nivel_academico", "Nivel académico"),
        ("licencia_conducir", "Licencia de conducir"),
        ("vehiculo_propio", "Vehículo propio"),
        ("puede_viajar_interior", "Disponibilidad viajar interior"),
        ("puede_viajar_extranjero", "Disponibilidad viajar extranjero"),
        ("nacionalidad", "Nacionalidad"),
        ("fecha_nacimiento", "Fecha de nacimiento"),
        ("genero", "Género"),
        ("cedula", "Documento / Cédula"),
    )
    for k, etiqueta in campos_extra:
        val = cv.get(k)
        if val is not None and str(val).strip() != "":
            val_txt = "Sí" if val is True else ("No" if val is False else str(val).strip())
            lineas.append(f"{etiqueta}: {val_txt}")

    detalles_esp = cv.get("detalles_especificos")
    if isinstance(detalles_esp, dict):
        for dk, dv in detalles_esp.items():
            if dv is not None and str(dv).strip() != "":
                lineas.append(f"Detalle específico ({dk}): {dv}")

    enlaces = cv.get("enlaces")
    if isinstance(enlaces, dict) and any(str(v or "").strip() for v in enlaces.values()):
        pares = [f"{k}: {v}" for k, v in enlaces.items() if str(v or "").strip()]
        lineas.append("Enlaces: " + " | ".join(pares))

    lineas.append(f"Resumen: {cv.get('resumen') or ''}")

    habs = cv.get("habilidades") or []
    if habs:
        lineas.append("Habilidades: " + ", ".join(str(h) for h in habs))

    exps = cv.get("experiencia") or []
    if exps:
        lineas.append("Experiencia laboral:")
        for e in exps:
            if isinstance(e, str):
                lineas.append(f"- {e}")
                continue
            puesto = e.get("puesto") or e.get("cargo") or ""
            emp = e.get("empresa") or ""
            per = e.get("periodo") or ""
            desc = (e.get("descripcion") or "").replace("\n", " ").strip()
            lineas.append(f"- {puesto} en {emp} ({per}): {desc[:450]}")

    edus = cv.get("educacion") or []
    if edus:
        lineas.append("Educación:")
        for ed in edus:
            if isinstance(ed, str):
                lineas.append(f"- {ed}")
                continue
            lineas.append(
                f"- {ed.get('titulo') or ''} | {ed.get('institucion') or ''} ({ed.get('periodo') or ''})"
            )

    certs = cv.get("certificaciones") or []
    if certs:
        lineas.append("Certificaciones: " + ", ".join(
            (c.get("nombre") or c.get("titulo") or str(c)) if isinstance(c, dict) else str(c)
            for c in certs
        ))

    proys = cv.get("proyectos") or []
    if proys:
        lineas.append("Proyectos: " + "; ".join(
            (f"{p.get('nombre') or ''}: {p.get('descripcion') or ''}").strip(": ") if isinstance(p, dict) else str(p)
            for p in proys[:4]
        ))

    return "\n".join(lineas)


def _extraer_json_llm(texto: str) -> Dict[str, Any]:
    """Parsea JSON devuelto por Ollama tolerando bloques markdown alrededor."""
    raw = (texto or "").strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", raw)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return {}
    return {}


def llamar_deepseek_json(
    prompt_sistema: str,
    prompt_usuario: str,
    timeout: float = 45.0,
    modelo_preferido: Optional[str] = None,
) -> Dict[str, Any]:
    """Consulta DeepSeek Flash forzando JSON estructurado para postulación automática."""
    modelo = resolver_modelo_deepseek(modelo_preferido)
    try:
        parsed = deepseek_json_sync(
            prompt_sistema,
            prompt_usuario,
            model=modelo,
            timeout=timeout,
            temperature=0.1,
        )
        if isinstance(parsed, dict) and parsed:
            parsed.setdefault("_modelo_usado", modelo)
            return parsed
        return {}
    except DeepSeekAPIError as exc:
        print(f"⚠ [DEEPSEEK] {exc}")
        return {}
    except Exception as exc:
        print(f"⚠ [DEEPSEEK] Error consultando API: {exc}")
        return {}


# Alias de compatibilidad para automatizaciones de portales que importan llamar_ollama_json / consultar_ollama_json
llamar_ollama_json = llamar_deepseek_json


def consultar_ollama_json(
    prompt_usuario: str,
    timeout: float = 45.0,
    modelo_preferido: Optional[str] = None,
) -> Dict[str, Any]:
    """Wrapper compatible de un argumento que delega en DeepSeek Flash (`deepseek-flash`)."""
    return llamar_deepseek_json(
        "Eres un asistente de postulación laboral preciso. Responde ÚNICAMENTE JSON válido.",
        prompt_usuario,
        timeout=timeout,
        modelo_preferido=modelo_preferido,
    )


async def exportar_cv_principal_app_pdf(
    context,
    cv: Dict[str, Any],
    ruta_pdf: str,
    reporte: Dict[str, Any],
    usuario_id: str = "default_user",
) -> Dict[str, Any]:
    """
    Exporta a PDF el CV propio de la app guardado en MongoDB con la estrellita (`principal=True`),
    capturando directamente la vista renderizada de la app (`http://localhost:5173`) cuando aplica
    o generando el HTML formato Harvard con los datos exactos del usuario desde MongoDB.
    """
    import html as html_lib

    os.makedirs(os.path.dirname(os.path.abspath(ruta_pdf)), exist_ok=True)
    formato = (cv.get("formato") or "harvard").lower()
    info: Dict[str, Any] = {
        "usuario_id": usuario_id,
        "cv_id": cv.get("cv_id"),
        "cv_nombre": cv.get("cv_nombre"),
        "principal": cv.get("principal", False),
        "formato": formato,
        "origen_pdf": "respaldo_harvard_mongo",
        "ruta_pdf": ruta_pdf,
    }

    # 1) Intentar renderizar desde la app en ejecución solo para usuario default (evitar mezclar sesiones)
    if (usuario_id or "default_user") == "default_user" and not cv.get("_usar_plantilla_local"):
        app_page = await context.new_page()
        try:
            await app_page.goto(APP_FRONTEND_URL, wait_until="domcontentloaded", timeout=8000)
            await app_page.wait_for_timeout(1200)
            nav_cv = app_page.locator(".Nav-Section-Item:has-text('Curriculum')").first
            if await nav_cv.count() > 0:
                await nav_cv.click()
                await app_page.wait_for_selector(".preview-document", timeout=8000)
                await app_page.wait_for_timeout(800)

                # Asegurar que el CV marcado como Principal (estrellita) quede seleccionado
                principal_item = app_page.locator(".item_curriculum:has(.item_curriculum_tag)").first
                if await principal_item.count() > 0:
                    await principal_item.click()
                    await app_page.wait_for_timeout(400)

                await _capturar(app_page, "apply_00_cv_principal_app.png", reporte)

                doc_data = await app_page.evaluate(
                    """() => {
                        const doc = document.querySelector(".preview-document");
                        if (!doc) return null;
                        let css = "";
                        for (const sheet of document.styleSheets) {
                            try {
                                for (const rule of sheet.cssRules) css += rule.cssText + "\\n";
                            } catch (e) {}
                        }
                        return { outerHTML: doc.outerHTML, className: doc.className, css };
                    }"""
                )
                if doc_data and doc_data.get("outerHTML"):
                    clean_html = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><style>
{doc_data["css"]}
@page {{ size: letter portrait; margin: 12mm 15mm; }}
html, body {{ margin: 0 !important; padding: 0 !important; background: #fff !important; }}
.preview-document {{ width: 100% !important; max-width: 100% !important; box-shadow: none !important; margin: 0 !important; padding: 0 !important; border: 0 !important; }}
</style></head><body>{doc_data["outerHTML"]}</body></html>"""
                    pdf_page = await context.new_page()
                    try:
                        await pdf_page.set_content(clean_html, wait_until="load")
                        await pdf_page.pdf(path=ruta_pdf, format="Letter", print_background=True)
                        info["origen_pdf"] = "app_en_vivo_cv_principal_estrellita"
                        info["clase_documento"] = doc_data.get("className")
                        return info
                    finally:
                        await pdf_page.close()
        except Exception as e:
            info["aviso_app"] = f"No se pudo renderizar desde {APP_FRONTEND_URL} ({e}); usando plantilla Harvard de la app."
        finally:
            await app_page.close()
    else:
        info["origen_pdf"] = "perfil_usuario_mongodb_harvard"

    # 2) Respaldo exacto con los estilos Harvard oficiales de Curriculum_Screen.jsx y datos de MongoDB
    esc = lambda v: html_lib.escape(str(v or ""))
    exp_html = ""
    for e in cv.get("experiencia") or []:
        bullets = "".join(
            f"<li>{esc(line.lstrip('•-* ').strip())}</li>"
            for line in (e.get("descripcion") or "").splitlines()
            if line.strip()
        )
        exp_html += (
            f"<div class='harvard-entry'>"
            f"<div class='harvard-entry-row'><span class='harvard-org'>{esc(e.get('empresa'))}</span>"
            f"<span class='harvard-loc'>{esc(cv.get('ubicacion'))}</span></div>"
            f"<div class='harvard-entry-row'><span class='harvard-sub'>{esc(e.get('puesto'))}</span>"
            f"<span class='harvard-date'>{esc(e.get('periodo'))}</span></div>"
            + (f"<ul class='harvard-bullets'>{bullets}</ul>" if bullets else "")
            + "</div>"
        )
    edu_html = "".join(
        f"<div class='harvard-entry'>"
        f"<div class='harvard-entry-row'><span class='harvard-org'>{esc(ed.get('institucion'))}</span>"
        f"<span class='harvard-loc'>{esc(cv.get('ubicacion'))}</span></div>"
        f"<div class='harvard-entry-row'><span class='harvard-sub'>{esc(ed.get('titulo'))}</span>"
        f"<span class='harvard-date'>{esc(ed.get('periodo'))}</span></div></div>"
        for ed in (cv.get("educacion") or [])
    )
    habs_html = ", ".join(esc(h) for h in (cv.get("habilidades") or []))
    contacto = " <span class='harvard-sep'>•</span> ".join(
        esc(x) for x in (cv.get("ubicacion"), cv.get("telefono"), cv.get("email")) if x
    )

    doc = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><style>
@page {{ size: letter portrait; margin: 12mm 15mm; }}
body {{ margin: 0; padding: 0; background: #fff; color: #000; font-family: "Times New Roman", Times, Georgia, serif; }}
.harvard-name {{ font-size: 19pt; font-weight: 700; text-transform: uppercase; text-align: center; margin: 0 0 3pt 0; }}
.harvard-subheading {{ font-size: 11pt; font-style: italic; text-align: center; margin-bottom: 3pt; color: #222; }}
.harvard-contact {{ font-size: 9.5pt; text-align: center; margin-bottom: 6pt; }}
.harvard-section {{ margin-top: 7pt; }}
.harvard-section-title {{ font-size: 11pt; font-weight: 700; text-transform: uppercase; border-bottom: 1pt solid #000; padding-bottom: 1.5pt; margin: 0 0 3.5pt 0; }}
.harvard-summary, .harvard-skill-line, .harvard-bullets li {{ font-size: 9.5pt; line-height: 1.33; }}
.harvard-entry {{ margin-bottom: 5pt; }}
.harvard-entry-row {{ display: flex; justify-content: space-between; font-size: 9.5pt; }}
.harvard-org, .harvard-loc {{ font-weight: 700; }}
.harvard-sub, .harvard-date {{ font-style: italic; }}
.harvard-bullets {{ margin: 2pt 0 0 0; padding-left: 14pt; }}
</style></head><body>
<div class="harvard-doc">
  <h1 class="harvard-name">{esc(cv.get('nombre_completo'))}</h1>
  <div class="harvard-subheading">{esc(cv.get('titulo_profesional'))}</div>
  <div class="harvard-contact">{contacto}</div>
  <section class="harvard-section"><h2 class="harvard-section-title">Resumen Profesional</h2><p class="harvard-summary">{esc(cv.get('resumen'))}</p></section>
  <section class="harvard-section"><h2 class="harvard-section-title">Educación</h2>{edu_html}</section>
  <section class="harvard-section"><h2 class="harvard-section-title">Experiencia Laboral</h2>{exp_html}</section>
  <section class="harvard-section"><h2 class="harvard-section-title">Habilidades e Información Adicional</h2>
    <p class="harvard-skill-line"><strong>Habilidades Técnicas: </strong>{habs_html}</p></section>
</div></body></html>"""

    pdf_page = await context.new_page()
    try:
        await pdf_page.set_content(doc, wait_until="load")
        await pdf_page.pdf(path=ruta_pdf, format="Letter", print_background=True)
    finally:
        await pdf_page.close()
    return info


async def extraer_campos_formulario_rich(
    page,
    root_selector: str = "body",
    excluir_buscador: bool = True,
) -> List[Dict[str, Any]]:
    """
    Extrae campos interactivos visibles dentro de `root_selector` con su etiqueta/pregunta
    y opciones, estampando `data-ai-fid` para apuntar con precisión desde Playwright.
    """
    return await page.evaluate(
        """({rootSel, excluirBuscador}) => {
            const root = document.querySelector(rootSel) || document.body;
            const norm = (s) => (s || "").replace(/\\s+/g, " ").trim();
            const esVisible = (el) => {
                if (!el) return false;
                if (el.type === "file") {
                    const st = getComputedStyle(el);
                    return st.display !== "none" && el.closest(".modal:not(.show)") === null;
                }
                const r = el.getBoundingClientRect();
                return el.offsetParent !== null && r.width > 0 && r.height > 0;
            };

            const ignora = (el) => {
                if (!excluirBuscador) return false;
                if (/alerttoggle|filtro|filter|buscador|search/i.test((el.id || "") + " " + (el.name || ""))) return true;
                const f = el.closest("form");
                if (f && (/ofertas-trabajo|membresia|alertas-busqueda|buscar|search/i.test(f.action || ""))) return true;
                if (!f && el.type === "checkbox") return true;
                if (el.closest("#shareJobModal, #navNotifConfirmBorrarModal, header, nav, footer, .filtros, #filtros, [class*='filter' i], [id*='alert' i]")) return true;
                return false;
            };

            const getLabel = (el) => {
                if (el.id) {
                    const lbl = root.querySelector(`label[for="${CSS.escape(el.id)}"]`) || document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                    if (lbl && norm(lbl.innerText)) return norm(lbl.innerText);
                }
                const wrapLbl = el.closest("label");
                if (wrapLbl && norm(wrapLbl.innerText)) return norm(wrapLbl.innerText);
                const grp = el.closest(".form-group, .mb-3, .mb-2, .question-card, .field-wrapper, fieldset, div");
                if (grp) {
                    const lbl2 = grp.querySelector("label, legend, .question-title, h4, h5, strong");
                    if (lbl2 && !lbl2.contains(el) && norm(lbl2.innerText)) return norm(lbl2.innerText);
                }
                return norm(el.getAttribute("aria-label") || el.placeholder || el.name || el.id);
            };

            const campos = [];
            const radiosVistos = new Set();
            let fidCounter = 1;

            const elems = root.querySelectorAll("input, select, textarea");
            for (const el of elems) {
                if (el.disabled || el.readOnly) continue;
                const tag = el.tagName.toLowerCase();
                const type = (el.getAttribute("type") || (tag === "select" ? "select" : tag)).toLowerCase();
                if (["hidden", "submit", "button", "reset", "image"].includes(type)) continue;
                if (ignora(el) || !esVisible(el)) continue;

                if (type === "radio") {
                    const rname = el.name || ("radio_" + fidCounter);
                    if (radiosVistos.has(rname)) continue;
                    radiosVistos.add(rname);
                    const grupo = Array.from(root.querySelectorAll(`input[type="radio"][name="${CSS.escape(el.name)}"]`));
                    const fid = "ai_f_" + (fidCounter++);
                    const opts = [];
                    let checkedVal = "";
                    grupo.forEach((r, idx) => {
                        r.setAttribute("data-ai-fid", `${fid}__${idx}`);
                        const rLbl = (r.id && document.querySelector(`label[for="${CSS.escape(r.id)}"]`)?.innerText)
                            || r.closest("label")?.innerText
                            || r.value;
                        opts.push({ value: r.value, text: norm(rLbl) });
                        if (r.checked) checkedVal = r.value;
                    });
                    const fs = el.closest("fieldset, .question-card, .mb-3, .form-group");
                    const pregunta = norm(fs?.querySelector("legend, .question-title, label.fw-bold, p")?.innerText) || getLabel(el);
                    campos.push({
                        fid,
                        tag: "input",
                        type: "radio",
                        name: el.name || "",
                        id: el.id || "",
                        label: pregunta,
                        placeholder: "",
                        required: grupo.some(r => r.required),
                        value: checkedVal,
                        options: opts,
                    });
                    continue;
                }

                const fid = "ai_f_" + (fidCounter++);
                el.setAttribute("data-ai-fid", fid);
                const info = {
                    fid,
                    tag,
                    type,
                    name: el.name || "",
                    id: el.id || "",
                    label: getLabel(el),
                    placeholder: el.placeholder || "",
                    required: !!el.required,
                    value: type === "checkbox" ? !!el.checked : (el.value || ""),
                    options: [],
                };
                if (tag === "select") {
                    info.options = Array.from(el.options).map(o => ({
                        value: o.value,
                        text: norm(o.textContent),
                    }));
                }
                campos.push(info);
            }
            return campos;
        }""",
        {"rootSel": root_selector, "excluirBuscador": excluir_buscador},
    )


def generar_respuestas_ia_campos(
    campos: List[Dict[str, Any]],
    cv: Dict[str, Any],
    contexto_vacante: Dict[str, Any],
    solo_vacios: bool = False,
    incluir_salario: bool = False,
    modelo_preferido: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """
    Envía la lista de campos extra y el currículum real de MongoDB a Ollama para
    obtener respuestas precisas en JSON.
    """
    candidatos_campos = []
    for c in campos:
        if c["type"] == "file":
            continue
        if _es_campo_salario(c) and not incluir_salario:
            continue
        if solo_vacios and c["type"] not in ("checkbox",) and str(c.get("value") or "").strip():
            continue
        candidatos_campos.append({
            "fid": c["fid"],
            "label": c["label"],
            "type": c["type"],
            "name": c["name"],
            "placeholder": c["placeholder"],
            "required": c["required"],
            "valor_actual": c["value"],
            "options": c.get("options", [])[:25],
        })

    if not candidatos_campos:
        return {}

    sys_prompt = (
        "Eres un asistente experto en postulación laboral que responde campos de formularios de empleo "
        "en español de forma breve, honesta y estrictamente basada en el CV y detalles específicos proporcionados.\n"
        "Reglas obligatorias:\n"
        "1. Responde ÚNICAMENTE JSON válido con la estructura: "
        "{\"respuestas\": [{\"fid\": \"...\", \"valor\": \"...\", \"razon\": \"...\"}]}.\n"
        "2. Nunca inventes empresas, títulos académicos, maestrías ni certificaciones inexistentes; si el CV no posee un requisito pedido en radio/select, responde honestamente 'no' o la opción negativa.\n"
        "3. Para campos `select` o `radio`, elige SIEMPRE el `value` exacto de una de las `options`.\n"
        "4. Para `checkbox` de confirmación/veracidad/términos/privacidad, usa `true`.\n"
        "5. Para campos numéricos (ej. años de experiencia o salario), devuelve solo el número.\n"
        "6. Prioriza exactamente los campos 'Idiomas', 'Disponibilidad', 'Licencia', 'Ubicación', 'Enlaces' y 'Detalle específico (...)' sobre cualquier suposición (por ejemplo, si Idiomas indica B2, elige la opción 'intermedio_b2' y nunca 'basico')."
    )
    user_prompt = json.dumps(
        {
            "vacante": {
                "titulo": contexto_vacante.get("titulo", ""),
                "empresa": contexto_vacante.get("empresa", ""),
                "ubicacion": contexto_vacante.get("ubicacion", ""),
                "descripcion": (contexto_vacante.get("descripcion") or "")[:900],
            },
            "curriculum": formatear_cv_para_ia(cv),
            "campos_a_responder": candidatos_campos,
        },
        ensure_ascii=False,
    )

    data = llamar_ollama_json(sys_prompt, user_prompt, modelo_preferido=modelo_preferido)
    mapa: Dict[str, Dict[str, Any]] = {}
    for item in data.get("respuestas") or []:
        fid = item.get("fid")
        if fid:
            mapa[fid] = {
                "valor": item.get("valor"),
                "razon": item.get("razon") or "",
                "modelo": data.get("_modelo_usado") or "",
            }
    return mapa


async def rellenar_campos_playwright(
    page,
    campos: List[Dict[str, Any]],
    respuestas_ia: Dict[str, Dict[str, Any]],
    pdf_cv_path: Optional[str] = None,
    solo_vacios: bool = False,
    incluir_salario: bool = False,
) -> List[Dict[str, Any]]:
    """Aplica las respuestas generadas por la IA en cada control DOM mediante Playwright."""
    registro: List[Dict[str, Any]] = []
    for c in campos:
        fid = c["fid"]
        tipo = c["type"]

        if _es_campo_salario(c) and not incluir_salario:
            continue

        if tipo == "file":
            if pdf_cv_path and os.path.exists(pdf_cv_path):
                loc = page.locator(f"[data-ai-fid='{fid}']").first
                await loc.set_input_files(pdf_cv_path)
                registro.append({
                    "fid": fid,
                    "campo": c["label"] or c["name"],
                    "tipo": "file",
                    "valor": os.path.basename(pdf_cv_path),
                    "razon": "PDF exportado del CV principal (estrellita) de la app/MongoDB",
                    "ok": True,
                })
            continue

        if solo_vacios and tipo != "checkbox" and str(c.get("value") or "").strip():
            continue

        sug = respuestas_ia.get(fid)
        if not sug:
            continue
        val = sug.get("valor")
        ok = False

        try:
            if tipo == "radio":
                opts = c.get("options") or []
                objetivo_idx = 0
                encontrado_radio = False
                val_str = str(val or "").strip().lower()
                for idx, o in enumerate(opts):
                    if val_str in (str(o.get("value") or "").lower(), str(o.get("text") or "").lower()):
                        objetivo_idx = idx
                        encontrado_radio = True
                        break
                if not encontrado_radio and val_str:
                    for idx, o in enumerate(opts):
                        if val_str in str(o.get("text") or "").lower() or str(o.get("value") or "").lower() in val_str:
                            objetivo_idx = idx
                            break
                if opts and 0 <= objetivo_idx < len(opts):
                    val = opts[objetivo_idx].get("value")
                loc = page.locator(f"[data-ai-fid='{fid}__{objetivo_idx}']").first
                await loc.check(force=True)
                ok = True
            elif tipo == "select":
                loc = page.locator(f"[data-ai-fid='{fid}']").first
                val_str = str(val or "").strip()
                opts = c.get("options") or []
                elegido = None
                for o in opts:
                    if val_str == str(o.get("value")):
                        elegido = o["value"]
                        break
                if elegido is None:
                    for o in opts:
                        if val_str.lower() and val_str.lower() in str(o.get("text") or "").lower():
                            elegido = o["value"]
                            break
                if elegido is None:
                    elegido = next((o["value"] for o in opts if str(o.get("value") or "").strip()), None)
                if elegido is not None:
                    await loc.select_option(value=str(elegido))
                    val = elegido
                    ok = True
            elif tipo == "checkbox":
                loc = page.locator(f"[data-ai-fid='{fid}']").first
                marcar = str(val).lower() in ("true", "1", "si", "sí", "yes") if not isinstance(val, bool) else val
                if marcar:
                    await loc.check(force=True)
                else:
                    await loc.uncheck(force=True)
                ok = True
            else:
                val_texto = str(val if val is not None else "").strip()
                if not val_texto:
                    continue
                loc = page.locator(f"[data-ai-fid='{fid}']").first
                await loc.fill(val_texto)
                ok = True
        except Exception as e:
            registro.append({
                "fid": fid,
                "campo": c["label"] or c["name"],
                "tipo": tipo,
                "valor": val,
                "ok": False,
                "error": str(e),
            })
            continue

        registro.append({
            "fid": fid,
            "campo": c["label"] or c["name"],
            "tipo": tipo,
            "valor": val,
            "razon": sug.get("razon", ""),
            "modelo": sug.get("modelo", ""),
            "ok": ok,
        })
    return registro


async def _capturar(page, nombre: str, reporte: Dict[str, Any], full_page: bool = False) -> str:
    os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
    ruta = os.path.join(SCREENSHOTS_DIR, nombre)
    await page.screenshot(path=ruta, full_page=full_page)
    reporte["capturas"].append(ruta)
    return ruta


async def subir_cv_en_portal_trabajosdiarios(
    page,
    pdf_cv_path: str,
    reporte: Dict[str, Any],
    base_url: str = TRABAJOSDIARIOS_BASE,
    oferta_id: str = "",
) -> Dict[str, Any]:
    """
    Sube el CV PDF exportado de MongoDB al formulario `#archivo_cv` de TrabajosDiarios
    (`/candidatos/confirmar/cv` o `/candidatos/cv/{oferta_id}`) esperando la confirmación AJAX o redirección.
    """
    if not pdf_cv_path or not os.path.isfile(pdf_cv_path):
        return {"subido": False, "error": "No existe archivo PDF de CV para subir al portal."}

    tamano = os.path.getsize(pdf_cv_path)
    if tamano > 512 * 1024:
        return {"subido": False, "error": f"El CV PDF ({tamano // 1024} KB) supera el límite de 500 KB del portal."}

    if "/candidatos/confirmar/cv" not in page.url and "/candidatos/cv" not in page.url:
        # Si estamos en /trabajo-postular-error/3/{id}, seguir el botón o ir directo a /candidatos/cv/{id}
        btn_cv = page.locator("a[href*='/candidatos/cv']:visible").first
        if await btn_cv.count() > 0:
            await btn_cv.click()
        else:
            suf = f"/{oferta_id}" if oferta_id else ""
            await page.goto(f"{base_url.rstrip('/')}/candidatos/cv{suf}", wait_until="domcontentloaded", timeout=25000)
        await page.wait_for_timeout(1200)

    input_cv = page.locator("#archivo_cv").first
    if await input_cv.count() == 0:
        return {"subido": False, "error": f"No se encontró #archivo_cv en {page.url}"}

    await input_cv.set_input_files(pdf_cv_path)
    url_inicial = page.url
    resultado: Dict[str, Any] = {"subido": False, "url_final": page.url}

    for _ in range(30):
        await page.wait_for_timeout(500)
        url_actual = page.url
        if url_actual != url_inicial and "/candidatos/cv" not in url_actual and "/confirmar/cv" not in url_actual:
            resultado = {"subido": True, "redirect": True, "url_final": url_actual}
            break
        ok_vis = await page.locator("#contenedorMensajeCvExito:not(.d-none)").count() > 0
        if ok_vis:
            resultado = {"subido": True, "redirect": False, "url_final": url_actual}
            break
        err_vis = await page.locator("#contenedorMensajeCv:not(.d-none)").count() > 0
        if err_vis:
            err_msg = await page.evaluate(
                """() => {
                    const t = document.getElementById('tituloMensajeCv')?.innerText || '';
                    const d = document.getElementById('textoMensajeCv')?.innerText || '';
                    return [t.trim(), d.trim()].filter(Boolean).join(': ');
                }"""
            )
            resultado = {"subido": False, "error": err_msg or "Error al subir el CV al portal.", "url_final": url_actual}
            break

    await _capturar(page, "apply_03_cv_subido_portal.png", reporte)
    if not resultado.get("subido") and not resultado.get("error"):
        resultado = {
            "subido": False,
            "error": "Tiempo de espera agotado verificando la carga del CV en el portal.",
            "url_final": page.url,
        }
    return resultado


async def asegurar_sesion_trabajosdiarios(
    context,
    page,
    headless: bool,
    usuario_id: str = "default_user",
    email: Optional[str] = None,
    password: Optional[str] = None,
    storage_state_path: Optional[str] = None,
    usuario_doc: Optional[Dict[str, Any]] = None,
    base_url: str = TRABAJOSDIARIOS_BASE,
    reporte: Optional[Dict[str, Any]] = None,
    pdf_cv_path: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Comprueba el estado guardado o sesión activa para `correo_vacantes`; si no existe cuenta en la
    plataforma, registra una con los datos del usuario y guarda el estado en MongoDB para futuras postulaciones.
    """
    uid = (usuario_id or "default_user").strip() or "default_user"
    email_objetivo = (email or pru.DEFAULT_EMAIL).strip().lower()
    default_state_path, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma="trabajosdiarios")
    state_path_final = storage_state_path or default_state_path

    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get("trabajosdiarios") or {}
    mismo_correo_guardado = (plat_guardada.get("correo_usado") or "").strip().lower() == email_objetivo

    if os.path.isfile(state_path_final) and (uid == "default_user" or mismo_correo_guardado):
        await page.goto(f"{base_url}/candidatos/dashboard", wait_until="domcontentloaded", timeout=25000)
        await page.wait_for_timeout(1200)
        bloqueo = await pru.detectar_bloqueo_antibot(page)
        if bloqueo:
            return False, f"Bloqueo antibot detectado: {bloqueo}"

        necesita_login = (
            await page.locator("#password:visible").count() > 0
            or page.url.rstrip("/").endswith("/candidatos")
        )
        texto_dash = await page.evaluate("() => (document.body?.innerText || '').toLowerCase()")
        pide_validar = pru.texto_requiere_validacion_correo(texto_dash)
        en_conf_perfil = await pru._detectar_confirmar_perfil(page)
        if not necesita_login and not pide_validar and not en_conf_perfil and "/candidatos" in page.url and "/registro" not in page.url:
            if "/confirmar/cv" in page.url and pdf_cv_path and reporte is not None:
                res_cv = await subir_cv_en_portal_trabajosdiarios(page, pdf_cv_path, reporte, base_url=base_url)
                if res_cv.get("subido") and "/confirmar/cv" in page.url:
                    await page.goto(f"{base_url}/candidatos/dashboard", wait_until="domcontentloaded", timeout=25000)
                    await page.wait_for_timeout(1000)
            estado_reuso = {
                "usuario_id": uid,
                "plataforma": "trabajosdiarios",
                "correo_usado": email_objetivo,
                "candidato": (usuario_doc or {}).get("nombre_usuario") or "",
                "registrada": True,
                "cuenta_existia": True,
                "ya_registrado": True,
                "cuenta_creada": False,
                "reutilizo_estado_guardado": True,
                "correo_validado": True,
                "estado": "cuenta_existente_reutilizada",
                "detalle": f"Se reutilizó la sesión guardada en TrabajosDiarios para {email_objetivo}.",
                "url_final": page.url,
                "storage_state": state_path_final,
            }
            if reporte is not None:
                estado_reuso["candidato"] = reporte.get("candidato") or estado_reuso["candidato"]
                reporte["estado_cuenta_plataforma"] = estado_reuso
            await pru._guardar_storage_state(context, state_path_final)
            pru._guardar_estado_plataforma_mongodb(
                uid, "trabajosdiarios", estado_reuso, email_objetivo, base_url, state_path_final, nombre_portal="TrabajosDiarios"
            )
            return True, page.url

    print(f"🔐 Verificando cuenta en la plataforma para {email_objetivo} vía Prueba_registrar_usuario...")
    res = await pru.registrar_o_autenticar_usuario(
        email=email_objetivo,
        password=password,
        headless=headless,
        storage_state_path=state_path_final,
        usuario_id=uid,
        usuario_doc=usuario_doc,
        base_url=base_url,
        context_externo=context,
        page_externa=page,
    )
    if reporte is not None:
        reporte["estado_cuenta_plataforma"] = {
            "usuario_id": uid,
            "plataforma": "trabajosdiarios",
            "correo_usado": res.get("email") or email_objetivo,
            "candidato": res.get("candidato") or "",
            "registrada": bool(res.get("ya_registrado") or res.get("cuenta_creada") or res.get("correo_validado")),
            "cuenta_existia": bool(res.get("ya_registrado")),
            "cuenta_creada": bool(res.get("cuenta_creada")),
            "reutilizo_estado_guardado": bool(res.get("reutilizo_estado_guardado")),
            "correo_validado": bool(res.get("correo_validado")),
            "perfil_plataforma_completo": bool(res.get("perfil_plataforma_completo", True)),
            "faltantes": res.get("faltantes") or [],
            "estado": res.get("estado"),
            "detalle": res.get("detalle") or "",
            "url_final": res.get("url_final"),
            "storage_state": state_path_final,
        }

    if res.get("estado") in ("perfil_plataforma_pendiente", "perfil_plataforma_error") or not res.get("correo_validado"):
        return False, res.get("detalle") or f"No se pudo autenticar ({email_objetivo}): {res.get('estado')} - {res.get('detalle')}"

    # Recargar cookies nuevas en este contexto
    with open(state_path_final, "r", encoding="utf-8") as f:
        state = json.load(f)
    if state.get("cookies"):
        await context.add_cookies(state["cookies"])

    if "/confirmar/cv" in str(res.get("url_final") or "") and pdf_cv_path and reporte is not None:
        await page.goto(f"{base_url}/candidatos/confirmar/cv", wait_until="domcontentloaded", timeout=25000)
        await page.wait_for_timeout(1000)
        if "/confirmar/cv" in page.url:
            await subir_cv_en_portal_trabajosdiarios(page, pdf_cv_path, reporte, base_url=base_url)

    await page.goto(f"{base_url}/candidatos/dashboard", wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1200)
    return True, page.url


async def auditar_perfil_candidato_ia(
    page,
    cv: Dict[str, Any],
    actualizar_perfil: bool,
    reporte: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Inspecciona el formulario de Datos Personales en `/candidatos/perfil`, detecta campos vacíos
    o extra y los completa con Ollama + CV de MongoDB (solo guarda si `actualizar_perfil=True`).
    """
    await page.goto(f"{TRABAJOSDIARIOS_BASE}/candidatos/perfil", wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1200)
    bloqueo = await pru.detectar_bloqueo_antibot(page)
    if bloqueo:
        return {"bloqueado": bloqueo}

    btn_modal = page.locator("button[data-bs-target='#datosPersonalesModal'], button[data-target='#datosPersonalesModal']").first
    if await btn_modal.count() > 0:
        await btn_modal.click()
        await page.wait_for_timeout(800)

    campos = await extraer_campos_formulario_rich(page, "#datosPersonalesModal", excluir_buscador=False)
    vacios = [
        c for c in campos
        if c["type"] not in ("checkbox", "file")
        and not _es_campo_salario(c)
        and not str(c.get("value") or "").strip()
    ]

    respuestas_ia = {}
    rellenos = []
    if vacios:
        respuestas_ia = generar_respuestas_ia_campos(
            campos=campos,
            cv=cv,
            contexto_vacante={"titulo": "Perfil profesional del candidato", "empresa": "TrabajosDiarios", "descripcion": "Completar datos del perfil"},
            solo_vacios=True,
        )
        rellenos = await rellenar_campos_playwright(page, campos, respuestas_ia, solo_vacios=True)

    await _capturar(page, "apply_02_perfil_datos_ia.png", reporte)

    guardado = False
    if actualizar_perfil and rellenos:
        save_btn = page.locator("#datosPersonalesModal button[type='submit']:visible, #datosPersonalesModal button:has-text('Guardar'):visible").first
        if await save_btn.count() > 0:
            await save_btn.click()
            await page.wait_for_timeout(2000)
            guardado = True

    return {
        "total_campos_modal": len(campos),
        "pretension_salarial_dejada_por_defecto": True,
        "campos_vacios_detectados": [c["label"] or c["name"] for c in vacios],
        "rellenos_ia": rellenos,
        "guardado_en_portal": guardado,
    }


def detectar_plataforma_vacante(
    url_vacante: Optional[str] = None,
    ruta_json: Optional[str] = None,
    plataforma: Optional[str] = None,
) -> str:
    """Identifica el slug canónico del portal objetivo (RD y remotos soportados)."""
    plat = (plataforma or "").strip().lower()
    alias_directos = (
        (("empleateya", "rdtrabaja", "mt.gob.do", "empléate"), "empleateya"),
        (("chiripas",), "chiripas"),
        (("computrabajo",), "computrabajo"),
        (("aldaba",), "aldaba"),
        (("tuempleord", "tu empleo"), "tuempleord"),
        (("empleosnet", "empleos.net"), "empleosnet"),
        (("enlacelaboral", "enlace laboral", "enlacelaboralrd"), "enlacelaboral"),
        (("toptrabajos",), "toptrabajos"),
        (("curriculumdo", "curriculum.do"), "curriculumdo"),
        (("breezy",), "breezy"),
        (("teamtailor",), "teamtailor"),
        (("remotejobify",), "remotejobify"),
        (("weremoto",), "weremoto"),
        (("remotejobslat", "remotejobs.lat"), "remotejobslat"),
        (("aworkado",), "aworkado"),
        (("kickstart",), "kickstartremote"),
        (("wellfound",), "wellfound"),
        (("ashby",), "ashby"),
        (("losclasificadosrd", "los clasificados"), "losclasificadosrd"),
        (("trabajosdiarios",), "trabajosdiarios"),
    )
    for kws, slug in alias_directos:
        if any(k in plat for k in kws):
            return slug

    url_low = str(url_vacante or "").strip().lower()
    reglas_url = (
        (("empleateya.mt.gob.do", "#/empleo/", "mt.gob.do"), "empleateya"),
        (("chiripas.com",), "chiripas"),
        (("computrabajo.com",), "computrabajo"),
        (("aldaba.com",), "aldaba"),
        (("tuempleord.do",), "tuempleord"),
        (("empleos.net",), "empleosnet"),
        (("enlacelaboralrd.com",), "enlacelaboral"),
        (("toptrabajos.com",), "toptrabajos"),
        (("curriculum.do",), "curriculumdo"),
        (("breezy.hr",), "breezy"),
        (("teamtailor.com",), "teamtailor"),
        (("remotejobify.app",), "remotejobify"),
        (("weremoto.com",), "weremoto"),
        (("remotejobs.lat",), "remotejobslat"),
        (("aworkado.co",), "aworkado"),
        (("kickstartremote.com",), "kickstartremote"),
        (("wellfound.com",), "wellfound"),
        (("ashbyhq.com",), "ashby"),
        (("losclasificadosrd.com",), "losclasificadosrd"),
        (("trabajosdiarios.com",), "trabajosdiarios"),
    )
    for kws, slug in reglas_url:
        if any(k in url_low for k in kws):
            return slug

    if ruta_json:
        bn = os.path.basename(ruta_json).lower()
        if "enlaceaboral" in bn:
            return "enlacelaboral"
        for slug in _CATALOGOS_POR_PLATAFORMA:
            if slug in bn:
                return slug
    return "trabajosdiarios"


def _extraer_id_oferta_url(url: Optional[str]) -> str:
    """Extrae el ID de oferta desde URLs de TrabajosDiarios, Empléate Ya, Chiripas, Computrabajo o Aldaba."""
    if not url:
        return ""
    s = str(url)
    s_low = s.lower()
    m_ey = re.search(r"[?&#]id=(\d+)", s)
    if m_ey and ("empleateya" in s_low or "mt.gob.do" in s_low or "#/empleo" in s_low):
        return m_ey.group(1)
    m_ch = re.search(r"/empleo/[^?#]+/(\d+)(?:[/?#]|$)", s)
    if m_ch and "chiripas.com" in s_low:
        return m_ch.group(1)
    if "computrabajo.com" in s_low:
        m_ct_oi = re.search(r"[?&#]oi=([A-Fa-f0-9]{16,40})\b", s)
        if m_ct_oi:
            return m_ct_oi.group(1).upper()
        m_ct_slug = re.search(r"-([A-Fa-f0-9]{20,40})(?:[?#]|$)", s)
        if m_ct_slug:
            return m_ct_slug.group(1).upper()
    m_al = re.search(r"[?&#]oferta=(\d+)", s, re.IGNORECASE)
    if m_al and "aldaba.com" in s_low:
        return m_al.group(1)
    m = re.search(r"/(?:trabajo|postular)(?:/postular)?/(\d+)", s)
    if m:
        return m.group(1)
    m2 = re.search(r"/(\d+)(?:/|$|\?)", s)
    return m2.group(1) if m2 else ""


_INDICE_JSON_CACHE: Dict[str, Dict[str, Any]] = {}


def _normalizar_texto_clave(texto: Optional[str]) -> str:
    return re.sub(r"\s+", " ", str(texto or "").strip().lower())


def _obtener_indice_vacantes_json(ruta_json: str = DEFAULT_VACANTES_JSON) -> Dict[str, Any]:
    """
    Mantiene en memoria el índice O(1) de `vacantes_trabajosdiarios.json`,
    recargándolo únicamente cuando cambia la fecha de modificación (`mtime`) del archivo.
    """
    vacio = {"mtime": None, "vacantes": [], "by_id": {}, "by_url": {}, "by_puesto": {}}
    if not ruta_json or not os.path.exists(ruta_json):
        return vacio

    ruta_real = os.path.realpath(ruta_json)
    try:
        mtime = os.path.getmtime(ruta_real)
    except OSError:
        return vacio

    cached = _INDICE_JSON_CACHE.get(ruta_real)
    if cached and cached.get("mtime") == mtime:
        return cached

    vacantes: List[Dict[str, Any]] = []
    try:
        with open(ruta_real, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            vacantes = data.get("vacantes") or []
        elif isinstance(data, list):
            vacantes = data
    except Exception as e:
        print(f"⚠ No se pudo leer JSON de vacantes {ruta_real}: {e}")
        return vacio

    by_id: Dict[str, Dict[str, Any]] = {}
    by_url: Dict[str, Dict[str, Any]] = {}
    by_puesto: Dict[str, List[Dict[str, Any]]] = {}

    for v in vacantes:
        vid = str(v.get("id_oferta") or _extraer_id_oferta_url(v.get("url_oferta"))).strip()
        if vid:
            by_id.setdefault(vid, v)
        for key in ("url_oferta", "url_postular"):
            u = str(v.get(key) or "").strip().rstrip("/")
            if u:
                by_url.setdefault(u, v)
        vp = _normalizar_texto_clave(v.get("puesto"))
        if vp:
            by_puesto.setdefault(vp, []).append(v)

    nuevo = {
        "mtime": mtime,
        "vacantes": vacantes,
        "by_id": by_id,
        "by_url": by_url,
        "by_puesto": by_puesto,
    }
    _INDICE_JSON_CACHE[ruta_real] = nuevo
    return nuevo


def cargar_vacantes_json(ruta_json: str = DEFAULT_VACANTES_JSON) -> List[Dict[str, Any]]:
    """Devuelve las vacantes desde caché en memoria (actualizada solo si cambia el archivo)."""
    return _obtener_indice_vacantes_json(ruta_json)["vacantes"]


def _resolver_en_catalogo_unico(
    ruta_json: str,
    id_oferta: Optional[str] = None,
    url_vacante: Optional[str] = None,
    puesto: Optional[str] = None,
    empresa: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    indice = _obtener_indice_vacantes_json(ruta_json)
    if not indice["vacantes"]:
        return None

    url_norm = str(url_vacante or "").strip().rstrip("/")
    if url_norm and url_norm in indice["by_url"]:
        return indice["by_url"][url_norm]

    objetivo_id = _extraer_id_oferta_url(url_vacante) or str(id_oferta or "").strip()
    if objetivo_id and objetivo_id in indice["by_id"]:
        return indice["by_id"][objetivo_id]

    puesto_norm = _normalizar_texto_clave(puesto)
    if puesto_norm and puesto_norm in indice["by_puesto"]:
        emp_norm = _normalizar_texto_clave(empresa)
        for v in indice["by_puesto"][puesto_norm]:
            ve = _normalizar_texto_clave(v.get("empresa"))
            if not emp_norm or emp_norm in ve or ve in emp_norm:
                return v
    return None


def resolver_vacante_desde_json(
    ruta_json: Optional[str] = None,
    id_oferta: Optional[str] = None,
    url_vacante: Optional[str] = None,
    puesto: Optional[str] = None,
    empresa: Optional[str] = None,
    plataforma: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Busca en O(1) una vacante en los catálogos habilitados (`vacantes_trabajosdiarios.json`
    y `vacantes_empleateya.json`) por URL, ID o puesto/empresa respetando el portal destino.
    """
    if ruta_json and os.path.realpath(ruta_json) != os.path.realpath(DEFAULT_VACANTES_JSON):
        return _resolver_en_catalogo_unico(
            ruta_json=ruta_json,
            id_oferta=id_oferta,
            url_vacante=url_vacante,
            puesto=puesto,
            empresa=empresa,
        )

    url_low = str(url_vacante or "").strip().lower()
    dominios_cat = (
        "trabajosdiarios.com", "empleateya", "mt.gob.do", "chiripas.com",
        "computrabajo.com", "aldaba.com", "tuempleord.do", "empleos.net",
        "enlacelaboralrd.com", "toptrabajos.com", "curriculum.do",
        "remotejobify.app", "weremoto.com", "remotejobs.lat", "aworkado.co",
        "kickstartremote.com", "wellfound.com", "losclasificadosrd.com",
        "breezy.hr", "teamtailor.com",
    )
    if url_low.startswith(("http://", "https://")) and not any(d in url_low for d in dominios_cat):
        return None

    plat_hint = detectar_plataforma_vacante(url_vacante=url_vacante, plataforma=plataforma)
    if plat_hint in _CATALOGOS_POR_PLATAFORMA and (plat_hint != "trabajosdiarios" or "trabajosdiarios.com" in url_low or bool((plataforma or "").strip())):
        rutas = [_CATALOGOS_POR_PLATAFORMA[plat_hint]]
    elif plat_hint in ("breezy", "teamtailor"):
        rutas = [REMOTEJOBIFY_VACANTES_JSON, REMOTOS_API_VACANTES_JSON, AWORKADO_VACANTES_JSON, KICKSTART_VACANTES_JSON]
    else:
        rutas = list(CATALOGOS_VACANTES_DEFAULT)

    for r in rutas:
        match = _resolver_en_catalogo_unico(
            ruta_json=r,
            id_oferta=id_oferta,
            url_vacante=url_vacante,
            puesto=puesto,
            empresa=empresa,
        )
        if match:
            return match
    return None


def elegir_vacante_desde_json_ia(
    vacantes_json: List[Dict[str, Any]],
    cv: Dict[str, Any],
    busqueda: Optional[str] = None,
    ids_excluidos: Optional[set] = None,
    origen: Optional[str] = None,
) -> Tuple[int, Optional[Dict[str, Any]]]:
    """Selecciona con Ollama la vacante más afín directamente desde el JSON raspado."""
    excluidos = set(str(x) for x in (ids_excluidos or set()))
    disponibles = [
        v for v in vacantes_json
        if (v.get("url_oferta") or v.get("url_postular"))
        and str(v.get("id_oferta") or _extraer_id_oferta_url(v.get("url_oferta"))) not in excluidos
    ]
    if not disponibles:
        return 0, None

    termino = (busqueda or "").strip().lower()
    if termino:
        coincidentes = [
            v for v in disponibles
            if termino in " ".join([
                str(v.get("puesto") or ""),
                str(v.get("empresa") or ""),
                str(v.get("resumen_corto") or ""),
                str(v.get("descripcion") or ""),
                str(v.get("ubicacion") or ""),
            ]).lower()
        ]
        if coincidentes:
            disponibles = coincidentes

    else:
        tokens_cv = {
            t for t in re.findall(r"[a-záéíóúñ]{4,}", " ".join([
                str(cv.get("titulo_profesional") or ""),
                " ".join(str(h) for h in (cv.get("habilidades") or [])),
            ]).lower())
        }
        if tokens_cv:
            disponibles.sort(
                key=lambda v: sum(
                    1 for t in tokens_cv
                    if t in f"{v.get('puesto', '')} {v.get('resumen_corto', '')} {v.get('descripcion', '')}".lower()
                ),
                reverse=True,
            )

    muestra = disponibles[:20]
    sys_prompt = (
        "Eres un selector de empleo IA. Elige la vacante del catálogo JSON con mayor afinidad para el CV.\n"
        "Responde ÚNICAMENTE JSON: {\"indice\": <0-N>, \"afinidad_pct\": <0-100>, \"motivo\": \"...\"}."
    )
    user_prompt = json.dumps(
        {
            "cv_candidato": {
                "titulo": cv.get("titulo_profesional"),
                "ubicacion": cv.get("ubicacion"),
                "habilidades": cv.get("habilidades"),
                "resumen": cv.get("resumen"),
            },
            "vacantes": [
                {
                    "indice": i,
                    "id_oferta": str(v.get("id_oferta") or ""),
                    "puesto": v.get("puesto") or "",
                    "empresa": v.get("empresa") or "",
                    "ubicacion": v.get("ubicacion") or "",
                    "resumen": (v.get("resumen_corto") or v.get("descripcion") or "")[:220],
                }
                for i, v in enumerate(muestra)
            ],
        },
        ensure_ascii=False,
    )
    ranking = llamar_ollama_json(sys_prompt, user_prompt)
    idx = ranking.get("indice")
    if not isinstance(idx, int) or idx < 0 or idx >= len(muestra):
        idx = 0

    sel = muestra[idx]
    vid = str(sel.get("id_oferta") or _extraer_id_oferta_url(sel.get("url_oferta")))
    origen_nombre = (origen or "").strip() or "vacantes_trabajosdiarios.json"
    return len(disponibles), {
        "id": vid,
        "puesto": sel.get("puesto") or "",
        "empresa": sel.get("empresa") or "",
        "href": sel.get("url_oferta") or sel.get("url_postular") or "",
        "url_oferta": sel.get("url_oferta") or "",
        "url_postular": sel.get("url_postular") or "",
        "resumen_tarjeta": f"{sel.get('puesto', '')} - {sel.get('empresa', '')} ({sel.get('ubicacion', '')})".strip(),
        "descripcion_json": sel.get("resumen_corto") or sel.get("descripcion") or "",
        "afinidad_pct": ranking.get("afinidad_pct"),
        "motivo_ia": ranking.get("motivo") or f"Seleccionada desde {origen_nombre}",
        "modelo_ia": ranking.get("_modelo_usado") or "",
        "origen": origen_nombre,
    }


async def obtener_vacantes_ya_postuladas(page) -> set:
    """Obtiene los IDs de vacantes a las que el candidato ya se postuló en `/candidatos/postulaciones`."""
    try:
        await page.goto(f"{TRABAJOSDIARIOS_BASE}/candidatos/postulaciones", wait_until="domcontentloaded", timeout=20000)
        await page.wait_for_timeout(800)
        ids = await page.evaluate(
            """() => {
                const res = [];
                document.querySelectorAll("a[href*='/trabajo/']").forEach(a => {
                    const m = (a.href || "").match(/\\/trabajo\\/(\\d+)\\//);
                    if (m) res.push(m[1]);
                });
                return res;
            }"""
        )
        return set(ids or [])
    except Exception:
        return set()


async def buscar_y_elegir_vacante_ia(
    page,
    cv: Dict[str, Any],
    busqueda: Optional[str],
    reporte: Dict[str, Any],
    ids_excluidos: Optional[set] = None,
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], str]:
    """Busca ofertas en `/ofertas-trabajo` y usa Ollama para seleccionar la de mejor encaje."""
    excluidos = set(ids_excluidos or set())
    await page.goto(f"{TRABAJOSDIARIOS_BASE}/ofertas-trabajo", wait_until="domcontentloaded", timeout=25000)
    await page.wait_for_timeout(1000)
    bloqueo = await pru.detectar_bloqueo_antibot(page)
    if bloqueo:
        return [], None, bloqueo

    termino = (busqueda or "").strip()
    if not termino:
        titulo_low = (cv.get("titulo_profesional") or "").lower()
        if "desarrollador" in titulo_low or "full-stack" in titulo_low:
            termino = "programador"
        elif "sistemas" in titulo_low or "redes" in titulo_low:
            termino = "sistemas"
        else:
            termino = "tecnología"

    buscador = page.locator("form[action*='ofertas-trabajo'] input[name='key']:visible").first
    if await buscador.count() > 0 and termino:
        await buscador.fill(termino)
        await buscador.press("Enter")
        await page.wait_for_timeout(2000)

    await _capturar(page, "apply_03_busqueda_vacantes.png", reporte)

    vacantes = await page.evaluate(
        """() => {
            const seen = new Set();
            const out = [];
            document.querySelectorAll("a[href*='/trabajo/']").forEach(a => {
                const href = a.href || "";
                if (href.includes("/postular/") || seen.has(href)) return;
                seen.add(href);
                const m = href.match(/\\/trabajo\\/(\\d+)\\//);
                const id = m ? m[1] : "";
                const card = a.closest("article, .card, li, div") || a;
                const txt = (a.innerText || card.innerText || "").replace(/\\s+/g, " ").trim();
                if (!txt || txt.length < 8) return;
                out.push({ id, href, resumen_tarjeta: txt.slice(0, 260) });
            });
            return out.slice(0, 15);
        }"""
    )

    if excluidos:
        filtradas = [v for v in vacantes if v.get("id") not in excluidos]
        if filtradas:
            vacantes = filtradas

    if not vacantes:
        return [], None, ""

    sys_prompt = (
        "Eres un selector de empleo IA. Elige la vacante con mayor afinidad para el CV.\n"
        "Responde ÚNICAMENTE JSON: {\"indice\": <0-N>, \"afinidad_pct\": <0-100>, \"motivo\": \"...\"}."
    )
    user_prompt = json.dumps(
        {
            "cv_candidato": {
                "titulo": cv.get("titulo_profesional"),
                "ubicacion": cv.get("ubicacion"),
                "habilidades": cv.get("habilidades"),
                "resumen": cv.get("resumen"),
            },
            "vacantes": [
                {"indice": i, "id": v["id"], "resumen": v["resumen_tarjeta"]}
                for i, v in enumerate(vacantes)
            ],
        },
        ensure_ascii=False,
    )
    ranking = llamar_ollama_json(sys_prompt, user_prompt)
    idx = ranking.get("indice")
    if not isinstance(idx, int) or idx < 0 or idx >= len(vacantes):
        idx = 0
    elegida = dict(vacantes[idx])
    elegida["afinidad_pct"] = ranking.get("afinidad_pct")
    elegida["motivo_ia"] = ranking.get("motivo") or ""
    elegida["modelo_ia"] = ranking.get("_modelo_usado") or ""
    return vacantes, elegida, ""


async def _verificar_confirmacion_envio(page, habia_campos: bool = True) -> Tuple[bool, bool, str]:
    """Evalúa si el envío del formulario confirmó postulación, detectó ya postulada o falló."""
    info = await page.evaluate(
        """() => {
            const alertas = Array.from(
                document.querySelectorAll(".alert, .invalid-feedback, .text-danger, .error, [role='alert']")
            ).map(el => (el.innerText || "").trim()).filter(Boolean);
            const formsSubmit = document.querySelectorAll("form button[type='submit'], main form button[type='submit']").length;
            const h1 = (document.querySelector("h1, h2")?.innerText || "").trim();
            return {
                url: location.href,
                alertas,
                formsSubmit,
                h1,
                texto: (document.body?.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 2200),
            };
        }"""
    )
    url_low = (info.get("url") or "").lower()
    alertas_txt = " | ".join(info.get("alertas") or [])
    texto_low = f"{alertas_txt} {info.get('texto') or ''}".lower()

    if "/trabajo-postular-error" in url_low or any(
        k in texto_low
        for k in (
            "sube tu cv para postularte",
            "primero agrega tu currículum",
            "primero agrega tu curriculum",
            "acción necesaria:",
            "accion necesaria:",
            "no puedes postularte",
        )
    ):
        err_msg = alertas_txt or info.get("h1") or f"El portal rechazó la postulación ({info.get('url')})."
        return False, False, err_msg

    if any(k in texto_low for k in ("ya te postulaste", "ya aplicaste", "ya te has postulado", "tu postulación ya fue enviada")):
        return True, True, ""

    if "/trabajo-postular-exito/" in url_low or "/candidatos/postulaciones" in url_low or any(
        k in texto_low
        for k in (
            "postulación enviada",
            "postulacion enviada",
            "te has postulado",
            "aplicaste exitosamente",
            "gracias por postularte",
            "postulación registrada",
            "postulacion exitosa",
        )
    ):
        return True, False, ""

    if any(k in texto_low for k in ("error", "no se pudo", "campo obligatorio", "obligatorio", "inválid", "falló")):
        return False, False, alertas_txt or "El portal reportó un error al enviar la postulación."

    if habia_campos and int(info.get("formsSubmit") or 0) > 0 and alertas_txt:
        return False, False, alertas_txt

    if habia_campos and int(info.get("formsSubmit") or 0) == 0:
        return True, False, ""

    return False, False, alertas_txt or f"El portal no confirmó el envío de la postulación ({info.get('url')})."


def _url_es_mismo_portal(vacante_url: str, href_btn: str) -> bool:
    """Devuelve True si `href_btn` pertenece al mismo portal o es ruta relativa."""
    href = (href_btn or "").strip()
    if not href or href.startswith(("/", "#", "javascript:")):
        return True
    try:
        from urllib.parse import urlparse
        h_vac = (urlparse(vacante_url).hostname or "").lower()
        h_btn = (urlparse(href).hostname or "").lower()
        if not h_btn or not h_vac:
            return True
        return h_btn == h_vac or h_btn.endswith(f".{h_vac}") or "trabajosdiarios.com" in h_btn
    except Exception:
        return True


async def procesar_postulacion_vacante(
    context,
    page,
    vacante_url: str,
    cv: Dict[str, Any],
    pdf_cv_path: str,
    enviar: bool,
    reporte: Dict[str, Any],
    url_postular_json: Optional[str] = None,
) -> Dict[str, Any]:
    """Abre la vacante, detecta imposibilidades o ya postulada, rellena con IA y prepara/envía la postulación."""
    try:
        resp = await page.goto(vacante_url, wait_until="domcontentloaded", timeout=25000)
    except Exception as e:
        return {
            "vacante_url": vacante_url,
            "titulo": "",
            "estado": "imposible_postular",
            "imposible": True,
            "enviado": False,
            "detalle": f"No se pudo cargar la URL de la vacante ({e}).",
        }

    await page.wait_for_timeout(1200)
    if resp is not None and resp.status in (404, 410):
        return {
            "vacante_url": page.url or vacante_url,
            "titulo": "",
            "estado": "imposible_postular",
            "imposible": True,
            "no_existe": True,
            "enviado": False,
            "detalle": f"La oferta ya no existe en TrabajosDiarios (HTTP {resp.status}).",
        }
    if resp is not None and resp.status >= 400:
        return {
            "vacante_url": page.url or vacante_url,
            "titulo": "",
            "estado": "imposible_postular",
            "imposible": True,
            "enviado": False,
            "detalle": f"La oferta no está disponible (HTTP {resp.status}).",
        }

    bloqueo = await pru.detectar_bloqueo_antibot(page)
    if bloqueo:
        return {"estado": "bloqueado_antibot", "imposible": True, "enviado": False, "detalle": bloqueo}

    url_actual_low = (page.url or "").lower()
    if (
        "/ofertas-trabajo" in url_actual_low
        and "/ofertas-trabajo" not in (vacante_url or "").lower()
    ) or (
        "/trabajo/" in (vacante_url or "").lower()
        and "/trabajo/" not in url_actual_low
        and "/postular" not in url_actual_low
        and "/candidatos/" not in url_actual_low
    ):
        await _capturar(page, "apply_04_vacante_no_disponible.png", reporte)
        return {
            "vacante_url": vacante_url,
            "url_redirigida": page.url,
            "titulo": "",
            "estado": "imposible_postular",
            "imposible": True,
            "no_existe": True,
            "enviado": False,
            "detalle": f"La vacante ya cerró o fue eliminada en el portal (redirigió a {page.url}).",
        }

    info_vac = await page.evaluate(
        """() => ({
            url: location.href,
            titulo: (document.querySelector("h1")?.innerText || document.title || "").trim(),
            descripcion: (document.body?.innerText || "").slice(0, 2200)
        })"""
    )
    desc_low = (info_vac.get("descripcion") or "").lower()

    if any(k in desc_low for k in ("ya te postulaste", "ya aplicaste", "ya te has postulado", "tu postulación ya fue enviada")):
        await _capturar(page, "apply_04_vacante_ya_postulada.png", reporte)
        return {
            "vacante_url": info_vac["url"],
            "titulo": info_vac["titulo"],
            "modo": "ya_postulada_en_portal",
            "ya_postulada": True,
            "enviado": True,
        }

    if any(
        k in desc_low
        for k in (
            "esta oferta ya no está disponible",
            "la oferta ha expirado",
            "oferta cerrada",
            "vacante cerrada",
            "ya expiró",
            "ha finalizado el plazo",
            "oferta no encontrada",
            "oferta eliminada",
            "página no encontrada",
            "pagina no encontrada",
            "aviso finalizado",
            "ya no acepta aplicaciones",
        )
    ):
        await _capturar(page, "apply_04_vacante_no_disponible.png", reporte)
        return {
            "vacante_url": info_vac["url"],
            "titulo": info_vac["titulo"],
            "estado": "imposible_postular",
            "imposible": True,
            "no_existe": True,
            "enviado": False,
            "detalle": "La oferta ya cerró, expiró o fue eliminada en el portal.",
        }

    btn_sel = (
        "a[href*='/trabajo/postular/']:visible, "
        "a[href*='/candidatos/postular/']:visible, "
        "button:has-text('Postular'):visible, "
        "a:has-text('Postularme'):visible, "
        "a:has-text('Aplicar'):visible, "
        "button:has-text('Aplicar'):visible"
    )
    btn_loc = page.locator(btn_sel).first
    btn_info = None
    if await btn_loc.count() > 0:
        btn_info = await btn_loc.evaluate(
            "el => ({tag: el.tagName, text: (el.innerText||'').trim(), href: el.getAttribute('href') || ''})"
        )
        # Resaltar visualmente el botón elegido en la captura
        await btn_loc.evaluate("el => { el.style.boxShadow = '0 0 0 4px #f59e0b'; el.style.outline = '3px solid #b45309'; }")

    await _capturar(page, "apply_04_vacante_pre_envio.png", reporte)

    # Revisar si la propia página ya contiene un formulario de postulación con campos extra y botón de envío real
    submit_inline_loc = page.locator(
        "main form:not([action*='ofertas-trabajo']):not([action*='buscar']) button[type='submit']:visible, "
        "form:not([action*='ofertas-trabajo']):not([action*='buscar']):not([action*='membresia']) button[type='submit']:visible"
    ).first
    campos_inline = await extraer_campos_formulario_rich(page, "main, body", excluir_buscador=True)
    if campos_inline and await submit_inline_loc.count() > 0:
        respuestas = generar_respuestas_ia_campos(campos_inline, cv, info_vac)
        rellenos = await rellenar_campos_playwright(page, campos_inline, respuestas, pdf_cv_path=pdf_cv_path)
        await _capturar(page, "apply_05_campos_extra_rellenos_pre_envio.png", reporte)
        enviado = False
        ya_post = False
        fallo = False
        detalle_env = ""
        if enviar:
            await submit_inline_loc.click()
            await page.wait_for_timeout(2500)
            await _capturar(page, "apply_06_confirmacion_envio.png", reporte)
            enviado, ya_post, detalle_env = await _verificar_confirmacion_envio(page, habia_campos=True)
            fallo = not enviado
        return {
            "vacante_url": page.url,
            "titulo": info_vac["titulo"],
            "modo": "formulario_en_pagina",
            "campos_extra_rellenos": rellenos,
            "enviado": enviado,
            "ya_postulada": ya_post,
            "fallo": fallo,
            "detalle": detalle_env,
        }

    href_btn = (btn_info or {}).get("href") or url_postular_json or ""
    if href_btn and not _url_es_mismo_portal(vacante_url, href_btn):
        return {
            "vacante_url": info_vac["url"],
            "titulo": info_vac["titulo"],
            "modo": "enlace_externo_no_compatible",
            "estado": "imposible_postular",
            "imposible": True,
            "boton_detectado": btn_info,
            "enviado": False,
            "detalle": "La postulación redirige a un sitio externo no compatible con la automatización.",
        }

    es_1click_get = bool(re.search(r"/(?:trabajo|candidatos)/postular/\d+", href_btn))

    # IMPORTANTE: En TrabajosDiarios, GET /trabajo/postular/{id} dispara la postulación directa en servidor
    # cuando no hay cuestionario intermedio. Sin --enviar nos detenemos justo antes de pulsar ese enlace.
    if es_1click_get and not enviar:
        return {
            "vacante_url": info_vac["url"],
            "titulo": info_vac["titulo"],
            "modo": "postulacion_1click_trabajosdiarios",
            "boton_detectado": btn_info or {"tag": "JSON", "text": "url_postular", "href": href_btn},
            "url_postular_json": url_postular_json or "",
            "enviado": False,
            "motivo_pausa": "Detenido justo antes de pulsar el botón de envío real (usa 'Confirmar envío real' para postular).",
        }

    if await btn_loc.count() > 0 or (enviar and url_postular_json):
        oferta_id_act = _extraer_id_oferta_url(vacante_url) or _extraer_id_oferta_url(url_postular_json)
        for intento_cv in range(2):
            if await btn_loc.count() > 0:
                await btn_loc.click()
            elif url_postular_json:
                await page.goto(url_postular_json, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(2500)
            bloqueo2 = await pru.detectar_bloqueo_antibot(page)
            if bloqueo2:
                return {"estado": "bloqueado_antibot", "imposible": True, "enviado": False, "detalle": bloqueo2}

            if not _url_es_mismo_portal(vacante_url, page.url):
                return {
                    "vacante_url": info_vac["url"],
                    "url_formulario": page.url,
                    "titulo": info_vac["titulo"],
                    "modo": "enlace_externo_no_compatible",
                    "estado": "imposible_postular",
                    "imposible": True,
                    "enviado": False,
                    "detalle": f"La postulación redirigió fuera del portal ({page.url}).",
                }

            # Si TrabajosDiarios pide subir CV (`/trabajo-postular-error/3/...` o `/candidatos/confirmar/cv`),
            # subir automáticamente el PDF del CV y reintentar la postulación una vez.
            necesita_cv_portal = (
                "/trabajo-postular-error/3/" in page.url.lower()
                or "/candidatos/confirmar/cv" in page.url.lower()
                or (
                    "/trabajo-postular-error/" in page.url.lower()
                    and await page.locator("a[href*='/candidatos/cv']").count() > 0
                )
            )
            if necesita_cv_portal and intento_cv == 0 and pdf_cv_path:
                res_cv = await subir_cv_en_portal_trabajosdiarios(
                    page, pdf_cv_path, reporte, oferta_id=oferta_id_act
                )
                if res_cv.get("subido"):
                    if "/trabajo-postular-exito/" in page.url:
                        break
                    await page.goto(vacante_url, wait_until="domcontentloaded", timeout=25000)
                    await page.wait_for_timeout(1200)
                    txt_retry = (await page.evaluate("() => (document.body?.innerText || '').toLowerCase()")) or ""
                    if any(k in txt_retry for k in ("ya te postulaste", "ya aplicaste", "ya te has postulado")):
                        await _capturar(page, "apply_06_confirmacion_envio.png", reporte)
                        return {
                            "vacante_url": info_vac["url"],
                            "titulo": info_vac["titulo"],
                            "modo": "postulacion_directa_completada",
                            "ya_postulada": True,
                            "url_confirmacion": page.url,
                            "enviado": True,
                        }
                    btn_loc = page.locator(btn_sel).first
                    continue
                return {
                    "vacante_url": info_vac["url"],
                    "url_confirmacion": page.url,
                    "titulo": info_vac["titulo"],
                    "modo": "cv_requerido_en_portal",
                    "enviado": False,
                    "fallo": True,
                    "detalle": res_cv.get("error") or "No se pudo subir el CV PDF requerido por el portal.",
                }
            break

        if "/trabajo-postular-exito/" in page.url:
            await _capturar(page, "apply_06_confirmacion_envio.png", reporte)
            return {
                "vacante_url": info_vac["url"],
                "titulo": info_vac["titulo"],
                "modo": "postulacion_directa_completada",
                "url_confirmacion": page.url,
                "enviado": True,
            }

        # Si el botón abrió un paso intermedio (preguntas extra, /candidatos/cv o formulario)
        campos_post_click = await extraer_campos_formulario_rich(page, "body", excluir_buscador=True)
        if campos_post_click:
            respuestas = generar_respuestas_ia_campos(campos_post_click, cv, info_vac)
            rellenos = await rellenar_campos_playwright(
                page, campos_post_click, respuestas, pdf_cv_path=pdf_cv_path
            )
            await _capturar(page, "apply_05_campos_extra_rellenos_pre_envio.png", reporte)
            enviado = False
            ya_post = False
            fallo = False
            detalle_env = ""
            if enviar:
                submit = page.locator("form button[type='submit']:visible, button:has-text('Enviar'):visible").first
                if await submit.count() > 0:
                    await submit.click()
                    await page.wait_for_timeout(2500)
                    await _capturar(page, "apply_06_confirmacion_envio.png", reporte)
                    enviado, ya_post, detalle_env = await _verificar_confirmacion_envio(page, habia_campos=True)
                    fallo = not enviado
                else:
                    return {
                        "vacante_url": info_vac["url"],
                        "url_formulario": page.url,
                        "titulo": info_vac["titulo"],
                        "modo": "campos_extra_post_click",
                        "estado": "imposible_postular",
                        "imposible": True,
                        "enviado": False,
                        "detalle": "No se encontró botón de envío en el formulario de la vacante.",
                    }
            return {
                "vacante_url": info_vac["url"],
                "url_formulario": page.url,
                "titulo": info_vac["titulo"],
                "modo": "campos_extra_post_click",
                "campos_extra_rellenos": rellenos,
                "enviado": enviado,
                "ya_postulada": ya_post,
                "fallo": fallo,
                "detalle": detalle_env,
            }

        if enviar:
            enviado_dir, ya_post_dir, det_dir = await _verificar_confirmacion_envio(page, habia_campos=False)
            await _capturar(page, "apply_06_confirmacion_envio.png", reporte)
            return {
                "vacante_url": info_vac["url"],
                "url_confirmacion": page.url,
                "titulo": info_vac["titulo"],
                "modo": "postulacion_directa_completada" if enviado_dir else "postulacion_sin_confirmacion",
                "enviado": enviado_dir,
                "ya_postulada": ya_post_dir,
                "fallo": not enviado_dir,
                "detalle": det_dir,
            }

    return {
        "vacante_url": page.url,
        "titulo": info_vac["titulo"],
        "modo": "sin_accion_adicional",
        "estado": "imposible_postular",
        "imposible": True,
        "boton_detectado": btn_info,
        "enviado": False,
        "detalle": "La vacante no dispone de botón ni formulario compatible para postular automáticamente.",
    }


async def probar_formulario_preguntas_extra_ia(
    context,
    cv: Dict[str, Any],
    contexto_vacante: Dict[str, Any],
    pdf_cv_path: str,
    reporte: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Verifica end-to-end en Playwright el motor de extracción + Ollama + rellenado DOM
    sobre un formulario completo de preguntas adicionales de vacante (inputs de texto,
    número, select, radio, checkbox, textarea y archivo PDF del CV) antes del envío.
    """
    import html as html_lib

    titulo_v = html_lib.escape(contexto_vacante.get("titulo") or "Desarrollador / Sistemas")
    html_form = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<title>Cuestionario adicional de postulación | Demo de verificación IA</title>
<style>
body {{ font-family: Arial, sans-serif; background: #f3f6fb; margin: 0; padding: 28px; color: #1e293b; }}
.card {{ max-width: 760px; margin: 0 auto; background: #fff; border-radius: 12px; padding: 24px 28px; box-shadow: 0 4px 18px rgba(15,23,42,.08); border: 1px solid #e2e8f0; }}
.badge {{ display: inline-block; background: #dbeafe; color: #1d4ed8; font-size: 12px; font-weight: bold; padding: 4px 10px; border-radius: 999px; margin-bottom: 10px; }}
h1 {{ font-size: 20px; margin: 0 0 6px 0; }}
.sub {{ color: #64748b; font-size: 13px; margin-bottom: 18px; }}
.mb-3 {{ margin-bottom: 14px; }}
label.title {{ display: block; font-weight: 600; font-size: 13px; margin-bottom: 5px; }}
input[type='text'], input[type='number'], select, textarea {{ width: 100%; padding: 9px 11px; border: 1px solid #cbd5e1; border-radius: 8px; box-sizing: border-box; font-size: 13px; }}
.btn-submit {{ background: #e11d48; color: #fff; border: 0; border-radius: 8px; padding: 12px 22px; font-size: 14px; font-weight: bold; cursor: pointer; margin-top: 8px; }}
</style></head><body>
<div class="card">
  <span class="badge">Preguntas adicionales de la vacante</span>
  <h1>Postulación: {titulo_v}</h1>
  <div class="sub">El reclutador requiere información complementaria generada desde tu CV antes de enviar tu solicitud.</div>
  <form id="formPreguntasExtra">
    <div class="mb-3">
      <label class="title" for="q_anios">¿Cuántos años de experiencia laboral tienes en desarrollo de software o TI?</label>
      <input type="number" id="q_anios" name="anios_experiencia" required placeholder="Ingresa tus años de experiencia" />
    </div>
    <div class="mb-3">
      <label class="title" for="q_modalidad">Disponibilidad de incorporación</label>
      <select id="q_modalidad" name="disponibilidad" required>
        <option value="">Selecciona una opción...</option>
        <option value="inmediata">Inmediata</option>
        <option value="15_dias">En 15 días</option>
        <option value="30_dias">En 30 días</option>
      </select>
    </div>
    <div class="mb-3">
      <fieldset style="border:0;padding:0;margin:0;">
        <legend class="title">¿Posees experiencia administrando sistemas Linux y redes empresariales?</legend>
        <label><input type="radio" name="exp_linux_redes" value="si" /> Sí, comprobable en mi CV</label> &nbsp;&nbsp;
        <label><input type="radio" name="exp_linux_redes" value="no" /> No tengo experiencia previa</label>
      </fieldset>
    </div>
    <div class="mb-3">
      <label class="title" for="q_resumen">Resume brevemente tecnologías o proyectos de tu CV relevantes para este puesto</label>
      <textarea id="q_resumen" name="resumen_ajuste" rows="3" required></textarea>
    </div>
    <div class="mb-3">
      <label class="title" for="q_cv_pdf">Adjuntar currículum en formato PDF</label>
      <input type="file" id="q_cv_pdf" name="cv_pdf" accept=".pdf" />
    </div>
    <div class="mb-3">
      <label><input type="checkbox" id="q_veridica" name="declaracion_veridica" /> Confirmo que los datos proporcionados provienen de mi perfil real.</label>
    </div>
    <button type="submit" class="btn-submit">Enviar postulación</button>
  </form>
</div></body></html>"""

    test_page = await context.new_page()
    try:
        await test_page.set_content(html_form, wait_until="load")
        campos = await extraer_campos_formulario_rich(test_page, "#formPreguntasExtra", excluir_buscador=False)
        respuestas = generar_respuestas_ia_campos(campos, cv, contexto_vacante)
        rellenos = await rellenar_campos_playwright(
            test_page, campos, respuestas, pdf_cv_path=pdf_cv_path
        )
        await test_page.wait_for_timeout(300)
        await _capturar(test_page, "apply_05_preguntas_extra_ia_pre_envio.png", reporte, full_page=True)
        return {
            "total_campos_detectados": len(campos),
            "campos_rellenos_por_ia": rellenos,
            "captura_pre_envio": os.path.join(SCREENSHOTS_DIR, "apply_05_preguntas_extra_ia_pre_envio.png"),
        }
    finally:
        await test_page.close()


def _persistir_resultado_postulacion_bd(
    uid: str,
    elegida: Dict[str, Any],
    res_post: Dict[str, Any],
    reporte: Dict[str, Any],
    email_objetivo: str,
    nombre_portal: str = "TrabajosDiarios",
    id_oferta_fallback: Optional[str] = None,
    url_fallback: str = "",
    puesto_fallback: str = "",
    empresa_fallback: str = "",
    enviar: bool = False,
) -> None:
    """Persiste en `Postulaciones_App` el resultado final de cualquier portal soportado."""
    if uid == "default_user":
        es_inex_anon = bool(res_post.get("no_existe") or res_post.get("estado") == "vacante_no_existe")
        if es_inex_anon:
            try:
                from postulaciones_db import db_registrar_vacante_no_existe
                reporte["estado_vacante_bd"] = db_registrar_vacante_no_existe(
                    id_oferta=elegida.get("id") or id_oferta_fallback,
                    url_oferta=elegida.get("url_oferta") or elegida.get("href") or url_fallback or "",
                    url_postular=elegida.get("url_postular") or "",
                    puesto=elegida.get("puesto") or res_post.get("titulo") or puesto_fallback or "",
                    empresa=elegida.get("empresa") or empresa_fallback or "",
                    nombre_portal=nombre_portal,
                    motivo=res_post.get("detalle") or "La vacante ya no existe en su portal.",
                    origen="automatizacion",
                )
            except Exception:
                pass
            reporte["no_existe"] = True
            reporte["estado"] = "imposible_postular"
            reporte["detalle"] = res_post.get("detalle") or ""
        elif res_post.get("imposible") or res_post.get("estado") in ("imposible_postular", "bloqueado_antibot"):
            reporte["estado"] = "imposible_postular"
            reporte["detalle"] = res_post.get("detalle") or ""
        elif res_post.get("fallo"):
            reporte["estado"] = "fallo_postulacion"
            reporte["detalle"] = res_post.get("detalle") or ""
        else:
            reporte["estado"] = "completado"
        return

    try:
        from postulaciones_db import (
            db_registrar_vacante_postulada_exito,
            db_registrar_fallo_o_imposible_vacante,
        )
        vid_elegida = elegida.get("id") or id_oferta_fallback
        url_elegida = elegida.get("url_oferta") or elegida.get("href") or url_fallback or ""
        url_post_elegida = elegida.get("url_postular") or ""
        puesto_el = elegida.get("puesto") or res_post.get("titulo") or puesto_fallback or ""
        emp_el = elegida.get("empresa") or empresa_fallback or ""

        if res_post.get("enviado") or res_post.get("ya_postulada"):
            cv_info = reporte.get("cv_usado") if isinstance(reporte.get("cv_usado"), dict) else {}
            reporte["estado_vacante_bd"] = db_registrar_vacante_postulada_exito(
                usuario_id=uid,
                id_oferta=vid_elegida,
                url_oferta=url_elegida,
                url_postular=url_post_elegida,
                puesto=puesto_el,
                empresa=emp_el,
                nombre_portal=nombre_portal,
                correo_usado=email_objetivo,
                modo=res_post.get("modo") or "",
                url_confirmacion=res_post.get("url_confirmacion") or "",
                cv_id=str(cv_info.get("cv_id") or ""),
                cv_nombre=str(cv_info.get("cv_nombre") or ""),
                ubicacion=str(elegida.get("ubicacion") or ""),
                modalidad=str(elegida.get("modalidad") or ""),
                sueldo=str(elegida.get("formato_sueldo") or elegida.get("sueldo") or ""),
            )
            reporte["estado"] = "completado"
        elif res_post.get("no_existe") or res_post.get("estado") == "vacante_no_existe" or res_post.get("imposible") or res_post.get("estado") in ("imposible_postular", "bloqueado_antibot"):
            err_imp = res_post.get("detalle") or "Vacante imposible de postularse automáticamente."
            es_inex = bool(res_post.get("no_existe") or res_post.get("estado") == "vacante_no_existe")
            reporte["estado_vacante_bd"] = db_registrar_fallo_o_imposible_vacante(
                usuario_id=uid,
                id_oferta=vid_elegida,
                url_oferta=url_elegida,
                url_postular=url_post_elegida,
                puesto=puesto_el,
                empresa=emp_el,
                nombre_portal=nombre_portal,
                imposible=True,
                error=err_imp,
                correo_usado=email_objetivo,
                no_existe=es_inex,
            )
            if es_inex or (reporte.get("estado_vacante_bd") or {}).get("no_existe"):
                reporte["no_existe"] = True
            reporte["estado"] = "imposible_postular"
            reporte["detalle"] = err_imp
        elif res_post.get("fallo") or (enviar and not res_post.get("enviado")):
            err_fallo = res_post.get("detalle") or "No se pudo confirmar la postulación."
            reporte["estado_vacante_bd"] = db_registrar_fallo_o_imposible_vacante(
                usuario_id=uid,
                id_oferta=vid_elegida,
                url_oferta=url_elegida,
                url_postular=url_post_elegida,
                puesto=puesto_el,
                empresa=emp_el,
                nombre_portal=nombre_portal,
                imposible=False,
                error=err_fallo,
                correo_usado=email_objetivo,
            )
            reporte["estado"] = "fallo_postulacion"
            reporte["detalle"] = (
                (reporte.get("estado_vacante_bd") or {}).get("mensaje") or err_fallo
            )
        else:
            reporte["estado"] = "completado"
    except Exception as err_bd:
        print(f"⚠ Error persistiendo estado de vacante en Postulaciones_App: {err_bd}")
        reporte["estado"] = "completado" if not res_post.get("imposible") else "imposible_postular"


async def ejecutar_aplicacion_vacantes(
    headless: bool = False,
    busqueda: Optional[str] = None,
    url_vacante: Optional[str] = None,
    enviar: bool = False,
    actualizar_perfil: bool = False,
    test_campos_extra: bool = False,
    excluir_ids: Optional[List[str]] = None,
    json_vacantes: Optional[str] = None,
    id_oferta: Optional[str] = None,
    puesto: Optional[str] = None,
    empresa: Optional[str] = None,
    usar_json: bool = True,
    rapido: bool = False,
    usuario_id: str = "default_user",
    correo_vacantes: Optional[str] = None,
    base_url: str = TRABAJOSDIARIOS_BASE,
    plataforma: str = "auto",
    cv_id: Optional[str] = None,
) -> Dict[str, Any]:
    from playwright.async_api import async_playwright

    uid = (usuario_id or "default_user").strip() or "default_user"
    usuario_doc: Optional[Dict[str, Any]] = None
    if uid != "default_user":
        qdrant_dir = os.path.join(BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
        if os.path.isdir(qdrant_dir) and qdrant_dir not in sys.path:
            sys.path.insert(0, qdrant_dir)
        try:
            from usuarios_db import db_obtener_usuario_por_id
            usuario_doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True)
        except Exception:
            usuario_doc = None

    email_objetivo = (
        (correo_vacantes or "").strip()
        or ((usuario_doc or {}).get("correo_vacantes") or "").strip()
        or pru.DEFAULT_EMAIL
    ).lower()

    solicitada_explicita = bool(id_oferta or url_vacante or puesto)
    plat_resuelta = detectar_plataforma_vacante(
        url_vacante=url_vacante,
        ruta_json=json_vacantes,
        plataforma=None if plataforma in (None, "", "auto") else plataforma,
    )
    if plat_resuelta == "trabajosdiarios" and solicitada_explicita and not (url_vacante or "").strip() and not (plataforma in ("trabajosdiarios",)):
        # Comprobar si la vacante solicitada por ID/puesto pertenece a otro portal cuando no llegó URL
        m_td_probe = resolver_vacante_desde_json(
            ruta_json=DEFAULT_VACANTES_JSON,
            id_oferta=id_oferta,
            url_vacante=url_vacante,
            puesto=puesto,
            empresa=empresa,
        )
        if not m_td_probe:
            for slug_cand, ruta_cand in _CATALOGOS_POR_PLATAFORMA.items():
                if slug_cand == "trabajosdiarios" or not os.path.exists(ruta_cand):
                    continue
                if resolver_vacante_desde_json(
                    ruta_json=ruta_cand,
                    id_oferta=id_oferta,
                    url_vacante=url_vacante,
                    puesto=puesto,
                    empresa=empresa,
                ):
                    plat_resuelta = slug_cand
                    break

    nombre_portal = {
        "empleateya": "Empléate Ya",
        "chiripas": "Chiripas",
        "computrabajo": "Computrabajo",
        "aldaba": "Aldaba",
        "tuempleord": "Tu Empleo RD",
        "empleosnet": "Empleos.Net RD",
        "enlacelaboral": "Enlace Laboral RD",
        "toptrabajos": "TopTrabajos RD",
        "curriculumdo": "Curriculum.do",
        "breezy": "BreezyHR",
        "teamtailor": "Teamtailor",
        "remotejobify": "RemoteJobify",
        "weremoto": "WeRemoto",
        "remotos_api": "Remotos API",
        "remotejobslat": "RemoteJobs.lat",
        "aworkado": "Aworkado",
        "kickstartremote": "Kickstart Remote",
        "wellfound": "Wellfound",
        "ashby": "Ashby",
        "losclasificadosrd": "Los Clasificados RD",
    }.get(plat_resuelta, "TrabajosDiarios")
    storage_state_path, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma=plat_resuelta)
    cv = pru.cargar_perfil_cv(
        email_objetivo,
        usuario_id=uid,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto or busqueda,
        cv_id=cv_id,
    )

    reporte: Dict[str, Any] = {
        "usuario_id": uid,
        "plataforma": plat_resuelta,
        "nombre_portal": nombre_portal,
        "candidato": cv.get("nombre_completo"),
        "email": cv.get("email"),
        "correo_vacantes": email_objetivo,
        "modo_envio_real": enviar,
        "modo_rapido": rapido,
        "estado_cuenta_plataforma": {},
        "estado_vacante_bd": None,
        "capturas": [],
        "perfil_auditoria": {},
        "vacantes_encontradas": 0,
        "vacante_elegida": None,
        "resultado_postulacion": {},
        "prueba_formulario_preguntas_extra": None,
    }

    if uid != "default_user" and solicitada_explicita:
        try:
            from postulaciones_db import db_consultar_estado_vacante_usuario
            estado_pre = db_consultar_estado_vacante_usuario(
                usuario_id=uid,
                id_oferta=id_oferta,
                url_oferta=url_vacante or "",
                puesto=puesto or "",
                empresa=empresa or "",
                nombre_portal=nombre_portal,
            )
            reporte["estado_vacante_bd"] = estado_pre
            if estado_pre.get("bloqueada"):
                reporte["estado"] = "bloqueada"
                reporte["bloqueada"] = True
                reporte["detalle"] = estado_pre.get("mensaje") or "La vacante se encuentra bloqueada para este usuario."
                return reporte
        except Exception:
            pass

    if plat_resuelta == "empleateya":
        from empleateya_automation import aplicar_vacante_empleateya

        ruta_ey = json_vacantes or EMPLEATEYA_VACANTES_JSON
        elegida_ey = None
        if solicitada_explicita:
            m_ey = resolver_vacante_desde_json(
                ruta_json=ruta_ey,
                id_oferta=id_oferta,
                url_vacante=url_vacante,
                puesto=puesto,
                empresa=empresa,
                plataforma="empleateya",
            )
            if m_ey:
                desc_ey = m_ey.get("descripcion") or m_ey.get("resumen_corto") or ""
                if desc_ey:
                    cv = pru.cargar_perfil_cv(
                        email_objetivo,
                        usuario_id=uid,
                        usuario_doc=usuario_doc,
                        puesto_objetivo=m_ey.get("puesto") or puesto or busqueda,
                        descripcion_objetivo=desc_ey,
                        cv_id=cv_id,
                    )
                elegida_ey = {
                    "id": str(m_ey.get("id_oferta") or _extraer_id_oferta_url(m_ey.get("url_oferta")) or id_oferta or ""),
                    "puesto": m_ey.get("puesto") or puesto or "",
                    "empresa": m_ey.get("empresa") or empresa or "",
                    "href": m_ey.get("url_oferta") or url_vacante or EMPLEATEYA_BASE,
                    "url_oferta": m_ey.get("url_oferta") or url_vacante or "",
                    "url_postular": "",
                    "origen": "vacantes_empleateya.json",
                }
                reporte["vacantes_encontradas"] = 1
        elif os.path.exists(ruta_ey):
            vacantes_ey = cargar_vacantes_json(ruta_ey)
            if vacantes_ey:
                excl_ey = set(str(x) for x in (excluir_ids or []) if str(x).strip())
                total_ey, elegida_ey = elegir_vacante_desde_json_ia(
                    vacantes_ey, cv, busqueda=busqueda, ids_excluidos=excl_ey, origen=os.path.basename(ruta_ey)
                )
                reporte["vacantes_encontradas"] = total_ey

        if not elegida_ey and solicitada_explicita:
            elegida_ey = {
                "id": str(id_oferta or _extraer_id_oferta_url(url_vacante) or ""),
                "puesto": puesto or "",
                "empresa": empresa or "",
                "href": url_vacante or EMPLEATEYA_BASE,
                "url_oferta": url_vacante or "",
                "url_postular": "",
                "origen": "solicitud_directa",
            }
        elif not elegida_ey:
            elegida_ey = {
                "id": "",
                "puesto": "",
                "empresa": "",
                "href": EMPLEATEYA_BASE,
                "url_oferta": "",
                "url_postular": "",
                "origen": "ia_elegibles_empleateya",
            }

        reporte["vacante_elegida"] = elegida_ey
        res_ey = await aplicar_vacante_empleateya(
            usuario_id=uid,
            email=email_objetivo,
            id_oferta=elegida_ey.get("id") or None if solicitada_explicita else None,
            url_vacante=elegida_ey.get("url_oferta") or url_vacante if solicitada_explicita else None,
            puesto_objetivo=elegida_ey.get("puesto") or puesto if solicitada_explicita else None,
            empresa_objetivo=elegida_ey.get("empresa") or empresa,
            enviar=enviar,
            headless=headless,
            usar_ia_eligibles=not solicitada_explicita,
            busqueda=busqueda,
            excluir_ids=excluir_ids,
            perfil_cv=cv,
        )
        sel_ia = res_ey.get("vacante_seleccionada_ia")
        if isinstance(sel_ia, dict) and sel_ia.get("id"):
            elegida_ey = {
                "id": str(sel_ia["id"]),
                "puesto": sel_ia.get("titulo") or "",
                "empresa": empresa or "Empléate Ya",
                "href": sel_ia.get("url_oferta") or EMPLEATEYA_BASE,
                "url_oferta": sel_ia.get("url_oferta") or "",
                "url_postular": "",
                "afinidad_pct": sel_ia.get("afinidad_pct"),
                "motivo_ia": sel_ia.get("motivo_ia"),
                "modelo_ia": sel_ia.get("modelo_ia"),
                "origen": "deepseek_elegibles_empleateya",
            }
            reporte["vacante_elegida"] = elegida_ey
            reporte["vacantes_encontradas"] = max(
                reporte.get("vacantes_encontradas") or 0,
                int(sel_ia.get("total_elegibles") or 1),
            )
        reporte["estado_cuenta_plataforma"] = res_ey.get("estado_cuenta_plataforma") or {}
        reporte["cv_usado"] = res_ey.get("cv_usado") or reporte["estado_cuenta_plataforma"].get("cv_usado")
        reporte["capturas"].extend(res_ey.get("capturas") or [])
        if res_ey.get("estado") == "perfil_plataforma_pendiente":
            reporte["estado"] = "perfil_plataforma_pendiente"
            reporte["faltantes"] = res_ey.get("faltantes") or ["tipo_documento", "numero_documento", "nacionalidad"]
            reporte["detalle"] = res_ey.get("error") or res_ey.get("estado_cuenta_plataforma", {}).get("detalle") or ""
            return reporte
        if res_ey.get("no_cumple_requisitos") or res_ey.get("estado") == "no_cumple_requisitos":
            reporte["estado"] = "no_cumple_requisitos"
            reporte["no_cumple_requisitos"] = True
            reporte["requisitos_faltantes"] = res_ey.get("requisitos_faltantes") or []
            reporte["detalle"] = res_ey.get("error") or ""
            return reporte
        if res_ey.get("estado") == "cuenta_existente_requiere_clave":
            reporte["estado"] = "cuenta_existente_requiere_clave"
            reporte["detalle"] = res_ey.get("error") or res_ey.get("estado_cuenta_plataforma", {}).get("detalle") or ""
            return reporte

        res_post_ey = res_ey.get("resultado_postulacion") or {}
        if not res_post_ey and not res_ey.get("ok"):
            res_post_ey = {
                "enviado": False,
                "ya_postulada": False,
                "imposible": bool(res_ey.get("imposible") or res_ey.get("no_existe")),
                "no_existe": bool(res_ey.get("no_existe")),
                "fallo": not bool(res_ey.get("imposible") or res_ey.get("no_existe")),
                "detalle": res_ey.get("error") or "No se pudo completar el flujo en Empléate Ya.",
            }
        elif not res_ey.get("ok"):
            if res_ey.get("no_existe"):
                res_post_ey["no_existe"] = True
                res_post_ey["imposible"] = True
            else:
                res_post_ey.setdefault("fallo", True)
            res_post_ey.setdefault("detalle", res_ey.get("error") or res_post_ey.get("motivo_pausa") or "")
        reporte["resultado_postulacion"] = res_post_ey
        _persistir_resultado_postulacion_bd(
            uid=uid,
            elegida=elegida_ey,
            res_post=res_post_ey,
            reporte=reporte,
            email_objetivo=email_objetivo,
            nombre_portal="Empléate Ya",
            id_oferta_fallback=id_oferta,
            url_fallback=url_vacante or "",
            puesto_fallback=puesto or "",
            empresa_fallback=empresa or "",
            enviar=enviar,
        )
        return reporte

    if plat_resuelta == "chiripas":
        from chiripas_automation import aplicar_vacante_chiripas

        ruta_ch = json_vacantes or CHIRIPAS_VACANTES_JSON
        elegida_ch = None
        if solicitada_explicita:
            m_ch = resolver_vacante_desde_json(
                ruta_json=ruta_ch,
                id_oferta=id_oferta,
                url_vacante=url_vacante,
                puesto=puesto,
                empresa=empresa,
                plataforma="chiripas",
            )
            if m_ch:
                desc_ch = m_ch.get("descripcion") or m_ch.get("requisitos") or ""
                if desc_ch:
                    cv = pru.cargar_perfil_cv(
                        email_objetivo,
                        usuario_id=uid,
                        usuario_doc=usuario_doc,
                        puesto_objetivo=m_ch.get("puesto") or puesto or busqueda,
                        descripcion_objetivo=desc_ch,
                        cv_id=cv_id,
                    )
                elegida_ch = {
                    "id": str(m_ch.get("id_oferta") or _extraer_id_oferta_url(m_ch.get("url_oferta")) or id_oferta or ""),
                    "puesto": m_ch.get("puesto") or puesto or "",
                    "empresa": m_ch.get("empresa") or empresa or "",
                    "href": m_ch.get("url_oferta") or url_vacante or CHIRIPAS_BASE,
                    "url_oferta": m_ch.get("url_oferta") or url_vacante or "",
                    "url_postular": m_ch.get("url_postular") or "",
                    "origen": "vacantes_chiripas.json",
                }
                reporte["vacantes_encontradas"] = 1
        elif os.path.exists(ruta_ch):
            vacantes_ch = cargar_vacantes_json(ruta_ch)
            if vacantes_ch:
                excl_ch = set(str(x) for x in (excluir_ids or []) if str(x).strip())
                total_ch, elegida_ch = elegir_vacante_desde_json_ia(
                    vacantes_ch, cv, busqueda=busqueda, ids_excluidos=excl_ch, origen=os.path.basename(ruta_ch)
                )
                reporte["vacantes_encontradas"] = total_ch

        if not elegida_ch:
            elegida_ch = {
                "id": str(id_oferta or _extraer_id_oferta_url(url_vacante) or ""),
                "puesto": puesto or "",
                "empresa": empresa or "",
                "href": url_vacante or CHIRIPAS_BASE,
                "url_oferta": url_vacante or "",
                "url_postular": "",
                "origen": "solicitud_directa" if solicitada_explicita else "sin_catalogo",
            }

        reporte["vacante_elegida"] = elegida_ch
        res_ch = await aplicar_vacante_chiripas(
            usuario_id=uid,
            email=email_objetivo,
            id_oferta=elegida_ch.get("id") or None,
            url_vacante=elegida_ch.get("url_oferta") or url_vacante,
            puesto_objetivo=elegida_ch.get("puesto") or puesto,
            empresa_objetivo=elegida_ch.get("empresa") or empresa,
            enviar=enviar,
            headless=headless,
            perfil_cv=cv,
            cv_id=cv_id,
            usuario_doc=usuario_doc,
        )
        reporte["estado_cuenta_plataforma"] = res_ch.get("auth") or {}
        capturas_ch = res_ch.get("capturas") or res_ch.get("screenshots") or []
        reporte["capturas"].extend(capturas_ch)
        if res_ch.get("pdf_cv_generado"):
            reporte["pdf_cv_generado"] = res_ch["pdf_cv_generado"]

        err_txt = " | ".join(str(x) for x in (res_ch.get("errores") or []) if str(x).strip())
        if res_ch.get("estado") in ("pendiente_validacion_correo", "cuenta_en_pausa", "cuenta_existente_requiere_clave"):
            reporte["estado"] = res_ch["estado"]
            reporte["detalle"] = err_txt or "La cuenta en Chiripas requiere verificación, recuperación de clave o está en pausa temporal."
            return reporte
        res_post_ch = {
            "vacante_url": res_ch.get("vacante_url") or elegida_ch.get("url_oferta") or "",
            "titulo": res_ch.get("titulo") or elegida_ch.get("puesto") or "",
            "enviado": bool(res_ch.get("enviado")),
            "ya_postulada": bool(res_ch.get("ya_postulada")),
            "imposible": bool(res_ch.get("imposible")),
            "no_existe": bool(res_ch.get("no_existe")),
            "fallo": bool(err_txt and not res_ch.get("enviado") and not res_ch.get("ya_postulada") and not res_ch.get("imposible")),
            "modo": res_ch.get("modo") or ("enviado" if res_ch.get("enviado") else "pre_envio"),
            "motivo_pausa": res_ch.get("motivo_pausa") or "",
            "url_confirmacion": res_ch.get("url_confirmacion") or "",
            "detalle": res_ch.get("motivo_imposible") or err_txt or res_ch.get("motivo_pausa") or "",
            "capturas": capturas_ch,
        }
        reporte["resultado_postulacion"] = res_post_ch
        _persistir_resultado_postulacion_bd(
            uid=uid,
            elegida=elegida_ch,
            res_post=res_post_ch,
            reporte=reporte,
            email_objetivo=email_objetivo,
            nombre_portal="Chiripas",
            id_oferta_fallback=id_oferta,
            url_fallback=url_vacante or "",
            puesto_fallback=puesto or "",
            empresa_fallback=empresa or "",
            enviar=enviar,
        )
        return reporte

    if plat_resuelta == "computrabajo":
        from computrabajo_automation import aplicar_vacante_computrabajo

        ruta_ct = json_vacantes or COMPUTRABAJO_VACANTES_JSON
        elegida_ct = None
        if solicitada_explicita:
            m_ct = resolver_vacante_desde_json(
                ruta_json=ruta_ct,
                id_oferta=id_oferta,
                url_vacante=url_vacante,
                puesto=puesto,
                empresa=empresa,
                plataforma="computrabajo",
            )
            if m_ct:
                desc_ct = m_ct.get("descripcion") or m_ct.get("requisitos") or ""
                if isinstance(desc_ct, list):
                    desc_ct = "\n".join(str(x) for x in desc_ct)
                if desc_ct:
                    cv = pru.cargar_perfil_cv(
                        email_objetivo,
                        usuario_id=uid,
                        usuario_doc=usuario_doc,
                        puesto_objetivo=m_ct.get("puesto") or puesto or busqueda,
                        descripcion_objetivo=desc_ct,
                        cv_id=cv_id,
                    )
                elegida_ct = {
                    "id": str(m_ct.get("id_oferta") or _extraer_id_oferta_url(m_ct.get("url_oferta")) or id_oferta or ""),
                    "puesto": m_ct.get("puesto") or puesto or "",
                    "empresa": m_ct.get("empresa") or empresa or "",
                    "href": m_ct.get("url_oferta") or url_vacante or COMPUTRABAJO_BASE,
                    "url_oferta": m_ct.get("url_oferta") or url_vacante or "",
                    "url_postular": (m_ct.get("detalles") or {}).get("url_postular_portal") or m_ct.get("url_postular") or "",
                    "origen": "vacantes_computrabajo.json",
                }
                reporte["vacantes_encontradas"] = 1
        elif os.path.exists(ruta_ct):
            vacantes_ct = cargar_vacantes_json(ruta_ct)
            if vacantes_ct:
                excl_ct = set(str(x) for x in (excluir_ids or []) if str(x).strip())
                total_ct, elegida_ct = elegir_vacante_desde_json_ia(
                    vacantes_ct, cv, busqueda=busqueda, ids_excluidos=excl_ct, origen=os.path.basename(ruta_ct)
                )
                reporte["vacantes_encontradas"] = total_ct

        if not elegida_ct:
            elegida_ct = {
                "id": str(_extraer_id_oferta_url(url_vacante) or id_oferta or ""),
                "puesto": puesto or "",
                "empresa": empresa or "",
                "href": url_vacante or COMPUTRABAJO_BASE,
                "url_oferta": url_vacante or "",
                "url_postular": "",
                "origen": "solicitud_directa" if solicitada_explicita else "sin_catalogo",
            }

        reporte["vacante_elegida"] = elegida_ct
        res_ct = await aplicar_vacante_computrabajo(
            usuario_id=uid,
            email=email_objetivo,
            id_oferta=elegida_ct.get("id") or None,
            url_vacante=elegida_ct.get("url_oferta") or url_vacante,
            puesto_objetivo=elegida_ct.get("puesto") or puesto,
            empresa_objetivo=elegida_ct.get("empresa") or empresa,
            enviar=enviar,
            headless=headless,
            perfil_cv=cv,
            cv_id=cv_id,
            usuario_doc=usuario_doc,
        )
        reporte["estado_cuenta_plataforma"] = res_ct.get("auth") or {}
        capturas_ct = res_ct.get("capturas") or res_ct.get("screenshots") or []
        reporte["capturas"].extend(capturas_ct)
        if res_ct.get("pdf_cv_generado"):
            reporte["pdf_cv_generado"] = res_ct["pdf_cv_generado"]

        err_ct = " | ".join(str(x) for x in (res_ct.get("errores") or []) if str(x).strip())
        if res_ct.get("estado") in ("captcha_registro_requerido", "cuenta_existente_requiere_clave", "acceso_403_headless", "perfil_en_uso"):
            reporte["estado"] = res_ct["estado"]
            reporte["detalle"] = err_ct or "Computrabajo requiere verificación manual inicial o actualizar la contraseña de la cuenta."
            return reporte

        res_post_ct = {
            "vacante_url": res_ct.get("vacante_url") or elegida_ct.get("url_oferta") or "",
            "titulo": res_ct.get("titulo") or elegida_ct.get("puesto") or "",
            "enviado": bool(res_ct.get("enviado")),
            "ya_postulada": bool(res_ct.get("ya_postulada")),
            "imposible": bool(res_ct.get("imposible")),
            "no_existe": bool(res_ct.get("no_existe")),
            "fallo": bool(err_ct and not res_ct.get("enviado") and not res_ct.get("ya_postulada") and not res_ct.get("imposible")),
            "modo": res_ct.get("modo") or ("enviado" if res_ct.get("enviado") else "pre_envio"),
            "motivo_pausa": res_ct.get("motivo_pausa") or "",
            "url_confirmacion": res_ct.get("url_confirmacion") or "",
            "detalle": res_ct.get("motivo_imposible") or err_ct or res_ct.get("motivo_pausa") or "",
            "capturas": capturas_ct,
        }
        reporte["resultado_postulacion"] = res_post_ct
        _persistir_resultado_postulacion_bd(
            uid=uid,
            elegida=elegida_ct,
            res_post=res_post_ct,
            reporte=reporte,
            email_objetivo=email_objetivo,
            nombre_portal="Computrabajo",
            id_oferta_fallback=id_oferta,
            url_fallback=url_vacante or "",
            puesto_fallback=puesto or "",
            empresa_fallback=empresa or "",
            enviar=enviar,
        )
        return reporte

    if plat_resuelta == "tuempleord":
        from tuempleord_automation import aplicar_vacante_tuempleord

        ruta_tu = json_vacantes or TUEMPLEORD_VACANTES_JSON
        elegida_tu = None
        if solicitada_explicita:
            m_tu = resolver_vacante_desde_json(
                ruta_json=ruta_tu,
                id_oferta=id_oferta,
                url_vacante=url_vacante,
                puesto=puesto,
                empresa=empresa,
                plataforma="tuempleord",
            )
            if m_tu:
                desc_tu = m_tu.get("descripcion") or m_tu.get("resumen_corto") or ""
                if desc_tu:
                    cv = pru.cargar_perfil_cv(
                        email_objetivo,
                        usuario_id=uid,
                        usuario_doc=usuario_doc,
                        puesto_objetivo=m_tu.get("puesto") or puesto or busqueda,
                        descripcion_objetivo=desc_tu,
                        cv_id=cv_id,
                    )
                elegida_tu = {
                    "id": str(m_tu.get("id_oferta") or _extraer_id_oferta_url(m_tu.get("url_oferta")) or id_oferta or ""),
                    "puesto": m_tu.get("puesto") or puesto or "",
                    "empresa": m_tu.get("empresa") or empresa or "",
                    "href": m_tu.get("url_oferta") or url_vacante or TUEMPLEORD_BASE,
                    "url_oferta": m_tu.get("url_oferta") or url_vacante or "",
                    "url_postular": m_tu.get("url_postular") or m_tu.get("url_oferta") or url_vacante or "",
                    "origen": "vacantes_tuempleord.json",
                }
                reporte["vacantes_encontradas"] = 1
        elif os.path.exists(ruta_tu):
            vacantes_tu = cargar_vacantes_json(ruta_tu)
            if vacantes_tu:
                excl_tu = set(str(x) for x in (excluir_ids or []) if str(x).strip())
                total_tu, elegida_tu = elegir_vacante_desde_json_ia(
                    vacantes_tu, cv, busqueda=busqueda, ids_excluidos=excl_tu, origen=os.path.basename(ruta_tu)
                )
                reporte["vacantes_encontradas"] = total_tu

        if not elegida_tu:
            elegida_tu = {
                "id": str(_extraer_id_oferta_url(url_vacante) or id_oferta or ""),
                "puesto": puesto or "",
                "empresa": empresa or "",
                "href": url_vacante or TUEMPLEORD_BASE,
                "url_oferta": url_vacante or "",
                "url_postular": url_vacante or "",
                "origen": "solicitud_directa" if solicitada_explicita else "sin_catalogo",
            }

        reporte["vacante_elegida"] = elegida_tu
        res_tu = await aplicar_vacante_tuempleord(
            usuario_id=uid,
            email=email_objetivo,
            id_oferta=elegida_tu.get("id") or None,
            url_vacante=elegida_tu.get("url_oferta") or url_vacante,
            puesto_objetivo=elegida_tu.get("puesto") or puesto,
            empresa_objetivo=elegida_tu.get("empresa") or empresa,
            enviar=enviar,
            headless=headless,
            perfil_cv=cv,
            cv_id=cv_id,
            usuario_doc=usuario_doc,
            rapida=rapido,
        )
        reporte["estado_cuenta_plataforma"] = res_tu.get("auth") or {}
        reporte["cv_usado"] = res_tu.get("cv_usado") or {
            "cv_id": cv.get("cv_id"),
            "cv_nombre": cv.get("cv_nombre"),
            "cv_alternativo_seleccionado": bool(cv.get("cv_alternativo_seleccionado")),
            "principal": bool(cv.get("principal")),
        }
        capturas_tu = res_tu.get("capturas") or []
        reporte["capturas"].extend(capturas_tu)
        if res_tu.get("ruta_pdf_cv"):
            reporte["pdf_cv_generado"] = res_tu["ruta_pdf_cv"]
        if res_tu.get("correo_preview"):
            reporte["correo_preview"] = res_tu["correo_preview"]

        err_tu = " | ".join(str(x) for x in (res_tu.get("errores") or []) if str(x).strip())
        if res_tu.get("estado") in ("captcha_registro_requerido", "pendiente_validacion_correo"):
            reporte["estado"] = res_tu["estado"]
            reporte["detalle"] = err_tu or "Tu Empleo RD requiere autorizar Gmail OAuth antes de enviar la postulación."
            return reporte

        res_post_tu = {
            "vacante_url": res_tu.get("vacante_url") or elegida_tu.get("url_oferta") or "",
            "titulo": res_tu.get("titulo") or elegida_tu.get("puesto") or "",
            "enviado": bool(res_tu.get("enviado")),
            "ya_postulada": bool(res_tu.get("ya_postulada")),
            "imposible": bool(res_tu.get("imposible")),
            "no_existe": bool(res_tu.get("no_existe")),
            "fallo": bool(err_tu and not res_tu.get("enviado") and not res_tu.get("ya_postulada") and not res_tu.get("imposible")),
            "modo": res_tu.get("modo") or ("enviado" if res_tu.get("enviado") else "pre_envio"),
            "motivo_pausa": res_tu.get("motivo_pausa") or "",
            "url_confirmacion": res_tu.get("url_confirmacion") or "",
            "detalle": res_tu.get("motivo_imposible") or err_tu or res_tu.get("motivo_pausa") or "",
            "correo_destino": res_tu.get("correo_destino") or "",
            "asunto_correo": res_tu.get("asunto_correo") or "",
            "cuerpo_correo": res_tu.get("cuerpo_correo") or "",
            "ruta_pdf_cv": res_tu.get("ruta_pdf_cv") or "",
            "correo_preview": res_tu.get("correo_preview"),
            "capturas": capturas_tu,
        }
        reporte["resultado_postulacion"] = res_post_tu
        _persistir_resultado_postulacion_bd(
            uid=uid,
            elegida=elegida_tu,
            res_post=res_post_tu,
            reporte=reporte,
            email_objetivo=email_objetivo,
            nombre_portal="Tu Empleo RD",
            id_oferta_fallback=id_oferta,
            url_fallback=url_vacante or "",
            puesto_fallback=puesto or "",
            empresa_fallback=empresa or "",
            enviar=enviar,
        )
        return reporte

    if plat_resuelta == "aldaba":
        from aldaba_automation import aplicar_vacante_aldaba

        ruta_al = json_vacantes or ALDABA_VACANTES_JSON
        elegida_al = None
        if solicitada_explicita:
            m_al = resolver_vacante_desde_json(
                ruta_json=ruta_al,
                id_oferta=id_oferta,
                url_vacante=url_vacante,
                puesto=puesto,
                empresa=empresa,
                plataforma="aldaba",
            )
            if m_al:
                desc_al = m_al.get("descripcion") or m_al.get("requisitos") or ""
                if isinstance(desc_al, list):
                    desc_al = "\n".join(str(x) for x in desc_al)
                if desc_al:
                    cv = pru.cargar_perfil_cv(
                        email_objetivo,
                        usuario_id=uid,
                        usuario_doc=usuario_doc,
                        puesto_objetivo=m_al.get("puesto") or puesto or busqueda,
                        descripcion_objetivo=desc_al,
                        cv_id=cv_id,
                    )
                elegida_al = {
                    "id": str(m_al.get("id_oferta") or _extraer_id_oferta_url(m_al.get("url_oferta")) or id_oferta or ""),
                    "puesto": m_al.get("puesto") or puesto or "",
                    "empresa": m_al.get("empresa") or empresa or "",
                    "href": m_al.get("url_oferta") or url_vacante or ALDABA_BASE,
                    "url_oferta": m_al.get("url_oferta") or url_vacante or "",
                    "url_postular": (m_al.get("detalles") or {}).get("url_postular_portal") or m_al.get("url_postular") or "",
                    "origen": "vacantes_aldaba.json",
                }
                reporte["vacantes_encontradas"] = 1
        elif os.path.exists(ruta_al):
            vacantes_al = cargar_vacantes_json(ruta_al)
            if vacantes_al:
                excl_al = set(str(x) for x in (excluir_ids or []) if str(x).strip())
                total_al, elegida_al = elegir_vacante_desde_json_ia(
                    vacantes_al, cv, busqueda=busqueda, ids_excluidos=excl_al, origen=os.path.basename(ruta_al)
                )
                reporte["vacantes_encontradas"] = total_al

        if not elegida_al:
            elegida_al = {
                "id": str(_extraer_id_oferta_url(url_vacante) or id_oferta or ""),
                "puesto": puesto or "",
                "empresa": empresa or "",
                "href": url_vacante or ALDABA_BASE,
                "url_oferta": url_vacante or "",
                "url_postular": "",
                "origen": "solicitud_directa" if solicitada_explicita else "sin_catalogo",
            }

        reporte["vacante_elegida"] = elegida_al
        res_al = await aplicar_vacante_aldaba(
            usuario_id=uid,
            email=email_objetivo,
            id_oferta=elegida_al.get("id") or None,
            url_vacante=elegida_al.get("url_oferta") or url_vacante,
            puesto_objetivo=elegida_al.get("puesto") or puesto,
            empresa_objetivo=elegida_al.get("empresa") or empresa,
            enviar=enviar,
            headless=headless,
            perfil_cv=cv,
            cv_id=cv_id,
            usuario_doc=usuario_doc,
        )
        reporte["estado_cuenta_plataforma"] = res_al.get("auth") or {}
        capturas_al = res_al.get("capturas") or []
        reporte["capturas"].extend(capturas_al)

        err_al = " | ".join(str(x) for x in (res_al.get("errores") or []) if str(x).strip())
        if res_al.get("no_cumple_requisitos") or res_al.get("estado") == "no_cumple_requisitos":
            reporte["estado"] = "no_cumple_requisitos"
            reporte["no_cumple_requisitos"] = True
            reporte["requisitos_faltantes"] = res_al.get("requisitos_faltantes") or []
            reporte["detalle"] = err_al or res_al.get("motivo_imposible") or "Tu currículum actual no cumple un requisito de la vacante en Aldaba."
            return reporte
        if res_al.get("estado") == "perfil_plataforma_pendiente":
            reporte["estado"] = "perfil_plataforma_pendiente"
            reporte["faltantes"] = res_al.get("faltantes") or ["tipo_documento", "numero_documento", "nacionalidad"]
            reporte["detalle"] = err_al or "Faltan datos requeridos para completar tu perfil en Aldaba."
            return reporte
        if res_al.get("estado") in ("captcha_registro_requerido", "pendiente_validacion_correo", "cuenta_existente_requiere_clave", "perfil_en_uso"):
            reporte["estado"] = res_al["estado"]
            reporte["detalle"] = err_al or "Aldaba requiere completar la verificación manual (PIN o código visual) en Chrome."
            return reporte

        res_post_al = {
            "vacante_url": res_al.get("vacante_url") or elegida_al.get("url_oferta") or "",
            "titulo": res_al.get("titulo") or elegida_al.get("puesto") or "",
            "enviado": bool(res_al.get("enviado")),
            "ya_postulada": bool(res_al.get("ya_postulada")),
            "imposible": bool(res_al.get("imposible")),
            "no_existe": bool(res_al.get("no_existe")),
            "fallo": bool(err_al and not res_al.get("enviado") and not res_al.get("ya_postulada") and not res_al.get("imposible")),
            "modo": res_al.get("modo") or ("enviado" if res_al.get("enviado") else "pre_envio"),
            "motivo_pausa": res_al.get("motivo_pausa") or "",
            "url_confirmacion": res_al.get("url_confirmacion") or "",
            "detalle": res_al.get("motivo_imposible") or err_al or res_al.get("motivo_pausa") or "",
            "preguntas_filtro": res_al.get("preguntas_filtro") or {},
            "pasos_extra_aplicacion": res_al.get("pasos_extra_aplicacion") or [],
            "solicitud_revisable": bool(res_al.get("solicitud_revisable")),
            "advertencia_requisitos": res_al.get("advertencia_requisitos") or "",
            "capturas": capturas_al,
        }
        reporte["resultado_postulacion"] = res_post_al
        _persistir_resultado_postulacion_bd(
            uid=uid,
            elegida=elegida_al,
            res_post=res_post_al,
            reporte=reporte,
            email_objetivo=email_objetivo,
            nombre_portal="Aldaba",
            id_oferta_fallback=id_oferta,
            url_fallback=url_vacante or "",
            puesto_fallback=puesto or "",
            empresa_fallback=empresa or "",
            enviar=enviar,
        )
        return reporte

    if plat_resuelta in _PORTALES_DIRECTOS_NUEVOS:
        ruta_new = json_vacantes or _CATALOGOS_POR_PLATAFORMA.get(plat_resuelta)
        m_new = resolver_vacante_desde_json(
            ruta_json=ruta_new,
            id_oferta=id_oferta,
            url_vacante=url_vacante,
            puesto=puesto,
            empresa=empresa,
            plataforma=plat_resuelta,
        )
        puesto_n = (m_new or {}).get("puesto") or puesto or ""
        empresa_n = (m_new or {}).get("empresa") or empresa or ""
        desc_n = (m_new or {}).get("descripcion") or (m_new or {}).get("requisitos") or ""
        if isinstance(desc_n, list):
            desc_n = "\n".join(str(x) for x in desc_n)
        if desc_n or puesto_n:
            cv = pru.cargar_perfil_cv(
                email_objetivo,
                usuario_id=uid,
                usuario_doc=usuario_doc,
                puesto_objetivo=puesto_n or busqueda,
                descripcion_objetivo=desc_n,
                cv_id=cv_id,
            )
        url_of_n = (m_new or {}).get("url_oferta") or url_vacante or ""
        url_post_n = ((m_new or {}).get("detalles") or {}).get("url_postular_portal") or (m_new or {}).get("url_postular") or url_of_n
        email_cat_n = str((m_new or {}).get("email") or "").strip()
        id_n = str((m_new or {}).get("id_oferta") or id_oferta or "")

        from ats_directo_automation import detectar_ats_soportado, aplicar_vacante_ats_directo

        ats_url = url_post_n if detectar_ats_soportado(url_post_n) else (url_of_n if detectar_ats_soportado(url_of_n) else "")
        if ats_url or plat_resuelta in ("breezy", "teamtailor"):
            target_url = ats_url or url_post_n or url_of_n
            res_n = await aplicar_vacante_ats_directo(
                target_url,
                id_oferta=id_n, puesto=puesto_n, empresa=empresa_n,
                usuario_id=uid, email=email_objetivo, usuario_doc=usuario_doc,
                cv_id=cv_id, perfil_cv=cv, enviar=enviar, headless=headless,
            )
        elif plat_resuelta == "empleosnet":
            from empleosnet_automation import aplicar_vacante_empleosnet
            res_n = await aplicar_vacante_empleosnet(
                url_of_n or url_post_n,
                id_oferta=id_n, puesto=puesto_n, empresa=empresa_n,
                usuario_id=uid, email=email_objetivo, usuario_doc=usuario_doc,
                cv_id=cv_id, perfil_cv=cv, enviar=enviar, headless=headless,
            )
        elif plat_resuelta == "enlacelaboral":
            from enlacelaboral_automation import aplicar_vacante_enlacelaboral
            res_n = await aplicar_vacante_enlacelaboral(
                url_of_n or url_post_n,
                id_oferta=id_n, puesto=puesto_n, empresa=empresa_n,
                usuario_id=uid, email=email_objetivo, usuario_doc=usuario_doc,
                cv_id=cv_id, perfil_cv=cv, enviar=enviar, headless=headless,
            )
        elif plat_resuelta == "toptrabajos":
            from toptrabajos_automation import aplicar_vacante_toptrabajos
            res_n = await aplicar_vacante_toptrabajos(
                url_of_n or url_post_n,
                id_oferta=id_n, puesto=puesto_n, empresa=empresa_n,
                usuario_id=uid, email=email_objetivo, usuario_doc=usuario_doc,
                cv_id=cv_id, perfil_cv=cv, enviar=enviar, headless=headless,
            )
        else:
            from correo_directo_automation import aplicar_vacante_correo_directo
            res_n = await aplicar_vacante_correo_directo(
                url_of_n or url_post_n,
                plataforma=plat_resuelta,
                nombre_portal=nombre_portal,
                id_oferta=id_n,
                puesto=puesto_n,
                empresa=empresa_n,
                email_catalogo=email_cat_n,
                descripcion_catalogo=desc_n,
                usuario_id=uid,
                email=email_objetivo,
                usuario_doc=usuario_doc,
                cv_id=cv_id,
                perfil_cv=cv,
                enviar=enviar,
                headless=headless,
            )

        elegida_n = res_n.get("vacante_elegida") or {
            "id": id_n, "puesto": puesto_n, "empresa": empresa_n,
            "href": url_of_n, "url_oferta": url_of_n, "url_postular": url_post_n,
        }
        reporte.update({
            "vacante_elegida": elegida_n,
            "capturas": res_n.get("capturas") or [],
            "pdf_cv_generado": res_n.get("pdf_cv_generado"),
            "estado_cuenta_plataforma": {
                k: res_n.get(k) for k in ("registrada", "ya_existia", "cuenta_creada", "correo_validado", "correo_usado", "perfil_plataforma_completo", "reutilizo_estado_guardado", "sesion_activa", "sesion_reutilizada")
                if k in res_n
            } or {"registrada": bool(res_n.get("registrada")), "sesion_activa": bool(res_n.get("sesion_activa"))},
            "resultado_postulacion": res_n.get("resultado_postulacion") or {},
            "estado": res_n.get("estado") or "fallo_postulacion",
            "auth_estado": res_n.get("auth_estado") or "",
            "sesion_ok": bool(res_n.get("sesion_ok")),
            "modo": res_n.get("modo") or ("postulacion_real" if enviar else "pre_envio"),
            "detalle": res_n.get("detalle") or "",
            "errores": res_n.get("errores") or [],
            "ok": bool(res_n.get("ok")),
        })
        if res_n.get("estado") == "perfil_plataforma_pendiente":
            reporte["faltantes"] = res_n.get("faltantes") or ["numero_documento"]
            return reporte

        res_post_n = dict(reporte["resultado_postulacion"])
        res_post_n.setdefault("enviado", bool(enviar and reporte["ok"]))
        res_post_n.setdefault("no_existe", reporte["estado"] == "cerrada")
        res_post_n.setdefault("fallo", not reporte["ok"])
        res_post_n.setdefault("detalle", reporte["detalle"])
        res_post_n.setdefault("vacante_url", url_of_n or url_post_n)
        res_post_n.setdefault("titulo", puesto_n)
        _persistir_resultado_postulacion_bd(
            uid=uid,
            elegida=elegida_n,
            res_post=res_post_n,
            reporte=reporte,
            email_objetivo=email_objetivo,
            nombre_portal=nombre_portal,
            id_oferta_fallback=id_oferta,
            url_fallback=url_of_n,
            puesto_fallback=puesto_n,
            empresa_fallback=empresa_n,
            enviar=enviar,
        )
        return reporte

    pdf_filename = "cv_app_principal.pdf" if uid == "default_user" else f"cv_app_{pru._slug_seguro(uid)}_{os.getpid()}.pdf"
    pdf_cv_path = os.path.join(SCREENSHOTS_DIR, pdf_filename)
    ruta_json = json_vacantes or DEFAULT_VACANTES_JSON

    from sesion_persistente_browser import (
        abrir_contexto_persistente_plataforma,
        cerrar_contexto_persistente,
    )

    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get("trabajosdiarios") or {}
    correo_td_bd = (plat_guardada.get("correo_usado") or "").strip().lower()
    mismo_correo_td = uid == "default_user" or (not correo_td_bd) or correo_td_bd == email_objetivo

    pw_ctx = await async_playwright().start()
    lock_handle = None
    context = None
    if True:
        context, _, storage_state_path, lock_handle, _ = await abrir_contexto_persistente_plataforma(
            pw_ctx,
            usuario_id=uid,
            plataforma="trabajosdiarios",
            headless=headless,
            state_path=storage_state_path,
            mismo_correo=mismo_correo_td,
            locale="es-DO",
            viewport={"width": 1280, "height": 900},
        )
        page = context.pages[0] if context.pages else await context.new_page()

        try:
            if rapido and os.path.exists(pdf_cv_path):
                reporte["cv_principal_mongo"] = {
                    "cv_id": cv.get("cv_id"),
                    "cv_nombre": cv.get("cv_nombre"),
                    "principal": cv.get("principal", False),
                    "formato": cv.get("formato", "harvard"),
                    "origen_pdf": "reutilizado_cv_app_principal",
                    "ruta_pdf": pdf_cv_path,
                }
            else:
                info_cv_pdf = await exportar_cv_principal_app_pdf(
                    context, cv, pdf_cv_path, reporte, usuario_id=uid
                )
                reporte["cv_principal_mongo"] = info_cv_pdf
            reporte["pdf_cv_generado"] = pdf_cv_path

            ok, detail = await asegurar_sesion_trabajosdiarios(
                context,
                page,
                headless=headless,
                usuario_id=uid,
                email=email_objetivo,
                storage_state_path=storage_state_path,
                usuario_doc=usuario_doc,
                base_url=base_url,
                reporte=reporte,
                pdf_cv_path=pdf_cv_path,
            )
            if not ok:
                estado_auth = (reporte.get("estado_cuenta_plataforma") or {}).get("estado") or ""
                if estado_auth == "perfil_plataforma_pendiente":
                    reporte["estado"] = "perfil_plataforma_pendiente"
                    reporte["faltantes"] = (reporte.get("estado_cuenta_plataforma") or {}).get("faltantes") or ["genero", "fecha_nacimiento"]
                    reporte["detalle"] = detail
                    return reporte
                reporte["estado"] = "error_autenticacion"
                reporte["detalle"] = detail
                if uid != "default_user" and solicitada_explicita:
                    try:
                        from postulaciones_db import db_registrar_fallo_o_imposible_vacante
                        reporte["estado_vacante_bd"] = db_registrar_fallo_o_imposible_vacante(
                            usuario_id=uid,
                            id_oferta=id_oferta,
                            url_oferta=url_vacante or "",
                            puesto=puesto or "",
                            empresa=empresa or "",
                            imposible=False,
                            error=detail,
                            correo_usado=email_objetivo,
                        )
                    except Exception:
                        pass
                return reporte

            # Cerrar modal de bienvenida del dashboard si aparece
            cerrar_modal = page.locator(".modal.show button[data-bs-dismiss='modal']:visible, .modal.show button.btn-close:visible").first
            if await cerrar_modal.count() > 0:
                await cerrar_modal.click()
                await page.wait_for_timeout(400)
            if not rapido:
                await _capturar(page, "apply_01_dashboard.png", reporte)
                # Auditar campos extra en /candidatos/perfil con Ollama + CV (sin modificar pretensión salarial)
                reporte["perfil_auditoria"] = await auditar_perfil_candidato_ia(
                    page, cv, actualizar_perfil=actualizar_perfil, reporte=reporte
                )

            # Vincular exclusivamente con backend/Scrap/vacantes_trabajosdiarios.json
            elegida = None
            match_json = None
            solicitada_explicita = bool(id_oferta or url_vacante or puesto)

            if not usar_json or not os.path.exists(ruta_json):
                reporte["estado"] = "no_disponible"
                reporte["detalle"] = f"Solo se permite usar vacantes del catálogo JSON: {ruta_json}"
                return reporte

            if solicitada_explicita:
                match_json = resolver_vacante_desde_json(
                    ruta_json=ruta_json,
                    id_oferta=id_oferta,
                    url_vacante=url_vacante,
                    puesto=puesto,
                    empresa=empresa,
                )
                if not match_json or not (match_json.get("url_oferta") or match_json.get("url_postular")):
                    reporte["estado"] = "no_disponible"
                    reporte["detalle"] = (
                        "Por el momento la postulación automática solo está disponible para vacantes "
                        "incluidas en backend/Scrap/vacantes_trabajosdiarios.json."
                    )
                    if uid != "default_user":
                        try:
                            from postulaciones_db import db_registrar_fallo_o_imposible_vacante
                            reporte["estado_vacante_bd"] = db_registrar_fallo_o_imposible_vacante(
                                usuario_id=uid,
                                id_oferta=id_oferta,
                                url_oferta=url_vacante or "",
                                puesto=puesto or "",
                                empresa=empresa or "",
                                imposible=True,
                                error=reporte["detalle"],
                                correo_usado=email_objetivo,
                            )
                        except Exception:
                            pass
                    return reporte

                vid = str(match_json.get("id_oferta") or _extraer_id_oferta_url(match_json.get("url_oferta")))
                elegida = {
                    "id": vid,
                    "puesto": match_json.get("puesto") or puesto or "",
                    "empresa": match_json.get("empresa") or empresa or "",
                    "href": match_json.get("url_oferta") or match_json.get("url_postular"),
                    "url_oferta": match_json.get("url_oferta") or "",
                    "url_postular": match_json.get("url_postular") or "",
                    "resumen_tarjeta": f"{match_json.get('puesto', '')} - {match_json.get('empresa', '')} ({match_json.get('ubicacion', '')})".strip(),
                    "motivo_ia": "Vinculada directamente desde backend/Scrap/vacantes_trabajosdiarios.json",
                    "origen": "vacantes_trabajosdiarios.json",
                }
                reporte["vacantes_encontradas"] = 1
            else:
                ya_postuladas = await obtener_vacantes_ya_postuladas(page)
                ya_postuladas.update(str(x) for x in (excluir_ids or []) if str(x).strip())
                if uid != "default_user":
                    try:
                        from postulaciones_db import db_listar_estado_vacantes_usuario
                        mapa_usr = db_listar_estado_vacantes_usuario(uid)
                        for p_reg in mapa_usr.get("postuladas") or []:
                            if p_reg.get("id_oferta"):
                                ya_postuladas.add(str(p_reg["id_oferta"]))
                        for b_reg in mapa_usr.get("bloqueadas") or []:
                            if b_reg.get("bloqueada") and b_reg.get("id_oferta"):
                                ya_postuladas.add(str(b_reg["id_oferta"]))
                    except Exception:
                        pass
                reporte["vacantes_excluidas_ya_postuladas"] = sorted(ya_postuladas)

                vacantes_json = cargar_vacantes_json(ruta_json)
                if not vacantes_json:
                    reporte["estado"] = "no_disponible"
                    reporte["detalle"] = "El catálogo vacantes_trabajosdiarios.json no contiene vacantes disponibles."
                    return reporte

                total_json, elegida = elegir_vacante_desde_json_ia(
                    vacantes_json, cv, busqueda=busqueda, ids_excluidos=ya_postuladas, origen=os.path.basename(ruta_json)
                )
                reporte["vacantes_encontradas"] = total_json

            if not elegida:
                reporte["estado"] = "sin_vacantes"
                return reporte

            reporte["vacante_elegida"] = elegida
            reporte["resultado_postulacion"] = await procesar_postulacion_vacante(
                context=context,
                page=page,
                vacante_url=elegida["href"],
                cv=cv,
                pdf_cv_path=pdf_cv_path,
                enviar=enviar,
                reporte=reporte,
                url_postular_json=elegida.get("url_postular") or None,
            )

            if test_campos_extra:
                titulo_real = reporte["resultado_postulacion"].get("titulo") or elegida.get("resumen_tarjeta", "")[:80] or "Vacante TI"
                desc_real = await page.evaluate("() => (document.body?.innerText || '').replace(/\\s+/g, ' ').slice(0, 1100)")
                contexto_test = {
                    "titulo": titulo_real,
                    "empresa": "TrabajosDiarios",
                    "descripcion": desc_real or elegida.get("resumen_tarjeta", "") or titulo_real,
                }
                reporte["prueba_formulario_preguntas_extra"] = await probar_formulario_preguntas_extra_ia(
                    context=context,
                    cv=cv,
                    contexto_vacante=contexto_test,
                    pdf_cv_path=pdf_cv_path,
                    reporte=reporte,
                )

            await pru._guardar_storage_state(context, storage_state_path)
            res_post = reporte.get("resultado_postulacion") or {}
            _persistir_resultado_postulacion_bd(
                uid=uid,
                elegida=elegida,
                res_post=res_post,
                reporte=reporte,
                email_objetivo=email_objetivo,
                nombre_portal="TrabajosDiarios",
                id_oferta_fallback=id_oferta,
                url_fallback=url_vacante or "",
                puesto_fallback=puesto or "",
                empresa_fallback=empresa or "",
                enviar=enviar,
            )
            return reporte
        finally:
            await cerrar_contexto_persistente(context=context, lock_handle=lock_handle)
            try:
                await pw_ctx.stop()
            except Exception:
                pass


def main():
    parser = argparse.ArgumentParser(
        description="Postulación automática a vacantes en TrabajosDiarios y Empléate Ya con rellenado IA desde el CV."
    )
    parser.add_argument("--headless", action="store_true", help="Ejecutar navegador sin ventana visible.")
    parser.add_argument("--usuario-id", default="default_user", help="ID del usuario autenticado en MongoDB.")
    parser.add_argument("--correo-vacantes", default=None, help="Correo dedicado para vacantes provisto por el usuario.")
    parser.add_argument("--cv-id", default=None, help="ID del currículum específico a usar (o 'automatico').")
    parser.add_argument("--plataforma", default="auto", choices=["auto", "trabajosdiarios", "empleateya", "chiripas", "computrabajo", "aldaba", "tuempleord", "empleosnet", "enlacelaboral", "toptrabajos", "curriculumdo", "breezy", "teamtailor", "remotejobify", "weremoto", "remotos_api", "remotejobslat", "aworkado", "kickstartremote", "wellfound", "losclasificadosrd"], help="Portal objetivo.")
    parser.add_argument("--busqueda", help="Palabra clave para buscar/filtrar vacantes.")
    parser.add_argument("--url-vacante", help="URL directa de una vacante específica.")
    parser.add_argument("--id-oferta", help="ID de oferta en backend/Scrap/vacantes_trabajosdiarios.json o vacantes_empleateya.json.")
    parser.add_argument("--puesto", help="Nombre del puesto para resolver en el JSON si no se indica ID/URL.")
    parser.add_argument("--empresa", help="Nombre de la empresa para desambiguar en el JSON.")
    parser.add_argument("--json-vacantes", default=None, help="Ruta al JSON de vacantes.")
    parser.add_argument("--solo-web", action="store_true", help="Buscar en vivo en /ofertas-trabajo en lugar de usar el JSON.")
    parser.add_argument("--rapido", action="store_true", help="Saltar pasos de auditoría previa e ir directo a la vacante.")
    parser.add_argument("--enviar", action="store_true", help="Confirmar el envío real de la postulación.")
    parser.add_argument("--actualizar-perfil", action="store_true", help="Guardar en TrabajosDiarios campos faltantes detectados en el perfil.")
    parser.add_argument(
        "--excluir-id",
        action="append",
        default=[],
        help="ID de vacante adicional a omitir además de las ya postuladas.",
    )
    parser.add_argument(
        "--test-campos-extra",
        action="store_true",
        help="Ejecutar también prueba end-to-end del rellenado IA en un formulario de preguntas adicionales.",
    )
    args = parser.parse_args()

    res = asyncio.run(
        ejecutar_aplicacion_vacantes(
            headless=args.headless,
            busqueda=args.busqueda,
            url_vacante=args.url_vacante,
            enviar=args.enviar,
            actualizar_perfil=args.actualizar_perfil,
            test_campos_extra=args.test_campos_extra,
            excluir_ids=args.excluir_id,
            json_vacantes=args.json_vacantes,
            id_oferta=args.id_oferta,
            puesto=args.puesto,
            empresa=args.empresa,
            usar_json=not args.solo_web,
            rapido=args.rapido,
            usuario_id=args.usuario_id,
            correo_vacantes=args.correo_vacantes,
            plataforma=args.plataforma,
            cv_id=args.cv_id,
        )
    )
    print("\n=== RESULTADO APLICACIÓN VACANTES ===")
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
