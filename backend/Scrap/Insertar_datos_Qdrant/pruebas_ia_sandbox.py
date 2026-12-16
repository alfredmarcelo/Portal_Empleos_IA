"""
Laboratorio / Página de Pruebas IA (4 Vacantes Distintas)
=========================================================
Expone 4 portales/vacantes web HTML reales en local (`/api/pruebas-ia/portal/vacante/{1..4}`)
y un orquestador Playwright + Ollama para poner a prueba el comportamiento real de la IA al:
1. Elegir automáticamente el currículum más afín entre múltiples CVs (modo `automatico`).
2. Cambiar de CV según el puesto (ej. TI vs Bartender vs Administrativo vs Psicología/RRHH).
3. Reflejar cambios puntuales en la información del CV (título, teléfono, ubicación, habilidades, experiencia).
4. Respetar detalles específicos modificados (pretensión salarial, disponibilidad, horarios/turnos,
   licencia de conducir, vehículo propio, disponibilidad para viajar, nivel de inglés) y mantener
   honestidad ante requisitos que el CV NO posee.

Todas las ejecuciones están aisladas de MongoDB de postulaciones reales y de la cuota diaria.
"""

from __future__ import annotations

import asyncio
import copy
import html as html_lib
import json
import os
import re
import sys
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

BASE_QDRANT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(BASE_QDRANT_DIR, "..", "..", ".."))
for _p in (BASE_QDRANT_DIR, ROOT_DIR):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import Prueba_registrar_usuario as pru  # noqa: E402
import Pruebas_aplicar_vacantes as pav  # noqa: E402
from curriculums_db import db_list_curriculums  # noqa: E402
from usuarios_db import db_obtener_usuario_por_id  # noqa: E402

router = APIRouter(prefix="/api/pruebas-ia", tags=["Laboratorio Pruebas IA"])

SANDBOX_BASE_DIR = "/tmp/pruebas_ia_sandbox"
SANDBOX_SHOTS_DIR = os.path.join(SANDBOX_BASE_DIR, "screenshots")
SANDBOX_PDFS_DIR = os.path.join(SANDBOX_BASE_DIR, "pdfs")
os.makedirs(SANDBOX_SHOTS_DIR, exist_ok=True)
os.makedirs(SANDBOX_PDFS_DIR, exist_ok=True)

_SUBMISSIONS: Dict[str, Dict[str, Any]] = {}
_RUNS: Dict[str, Dict[str, Any]] = {}
_RUN_TASKS: Dict[str, asyncio.Task] = {}

# ---------------------------------------------------------------------------
# Presets de CVs y 4 Escenarios / Vacantes Distintas
# ---------------------------------------------------------------------------

CVS_SANDBOX_BASE: Dict[str, Dict[str, Any]] = {
    "preset_ti": {
        "id": "preset_ti",
        "nombre": "CV TI & Full-Stack (Preset)",
        "profesion": "Desarrollador Full-Stack y Administrador de Sistemas y Redes",
        "formato": "harvard",
        "principal": True,
        "datos": {
            "nombreCompleto": "Alfred Marcelo Varela Ruiz",
            "profesionTitulo": "Desarrollador Full-Stack y Administrador de Sistemas y Redes",
            "telefono": "+1 849 282 2458",
            "correo": "alfred.varela.dev@example.com",
            "ubicacion": "Santo Domingo, República Dominicana",
            "resumen": (
                "Desarrollador Full-Stack y Administrador de Sistemas Linux con más de 5 años de experiencia "
                "construyendo APIs con Python/FastAPI, interfaces React y monitoreo de infraestructura con Zabbix."
            ),
            "habilidades": [
                "Python",
                "FastAPI",
                "React",
                "JavaScript",
                "PostgreSQL",
                "Linux Ubuntu/Debian",
                "Active Directory & GPO",
                "Zabbix",
                "Docker",
            ],
            "experiencia": [
                {
                    "puesto": "Desarrollador Full-Stack & Soporte TI",
                    "empresa": "Soluciones Digitales RD",
                    "periodo": "2021 - Actualidad",
                    "descripcion": "Desarrollo de plataformas web con Python, FastAPI y React; administración de servidores Linux, switches core y Active Directory.",
                },
                {
                    "puesto": "Técnico de Redes y Soporte",
                    "empresa": "Conectividad Caribe",
                    "periodo": "2019 - 2021",
                    "descripcion": "Mantenimiento de redes LAN/WAN, VPN y soporte a más de 120 usuarios.",
                },
            ],
            "educacion": [
                {
                    "titulo": "Ingeniería en Sistemas y Computación",
                    "institucion": "Universidad Dominicana O&M",
                    "periodo": "2018 - 2023",
                }
            ],
            "idiomas": [{"idioma": "Español", "nivel": "Nativo"}, {"idioma": "Inglés", "nivel": "Intermedio B2"}],
            "enlaces": {
                "github": "https://github.com/alfredvarela",
                "linkedin": "https://linkedin.com/in/alfredvarela",
            },
        },
    },
    "preset_bartender": {
        "id": "preset_bartender",
        "nombre": "CV Bartender & Mixología (Preset)",
        "profesion": "Bartender Mixólogo Senior y Sommelier",
        "formato": "harvard",
        "principal": False,
        "datos": {
            "nombreCompleto": "Alfred Marcelo Varela Ruiz",
            "profesionTitulo": "Bartender Mixólogo Senior y Encargado de Barra",
            "telefono": "+1 849 282 2458",
            "correo": "alfred.mixologia@example.com",
            "ubicacion": "Distrito Nacional, República Dominicana",
            "resumen": (
                "Bartender con 3 años de experiencia en coctelería clásica y de autor, control de mermas e inventarios de barra, "
                "manejo de caja/POS y servicio al cliente en locales nocturnos de alto volumen."
            ),
            "habilidades": [
                "Coctelería clásica y de autor",
                "Mixología",
                "Sommelier básico",
                "Control de inventario de barra",
                "Sistema POS y cuadre de caja",
                "Atención al cliente",
            ],
            "experiencia": [
                {
                    "puesto": "Bartender Principal",
                    "empresa": "Terraza Colonial Lounge",
                    "periodo": "2023 - Actualidad",
                    "descripcion": "Preparación de cócteles de autor, control semanal de inventario de licores, pedidos y operación POS en horario nocturno.",
                },
                {
                    "puesto": "Ayudante de Barra (Barback)",
                    "empresa": "Bistró Piantini",
                    "periodo": "2021 - 2023",
                    "descripcion": "Reposición de insumos, mise en place y asistencia directa en barra los fines de semana.",
                },
            ],
            "educacion": [
                {
                    "titulo": "Certificado en Coctelería Profesional y Servicio de Barra",
                    "institucion": "INFOTEP",
                    "periodo": "2021",
                }
            ],
            "idiomas": [{"idioma": "Español", "nivel": "Nativo"}, {"idioma": "Inglés", "nivel": "Conversacional B1"}],
            "enlaces": {},
        },
    },
    "preset_admin": {
        "id": "preset_admin",
        "nombre": "CV Administración & Logística (Preset)",
        "profesion": "Coordinador Administrativo, Compras y Logística",
        "formato": "harvard",
        "principal": False,
        "datos": {
            "nombreCompleto": "Carla Sofía Méndez Polanco",
            "profesionTitulo": "Coordinadora Administrativa, Compras y Logística",
            "telefono": "+1 809 555 3344",
            "correo": "carla.mendez.admin@example.com",
            "ubicacion": "Santo Domingo Este, República Dominicana",
            "resumen": (
                "Especialista administrativa con 4 años de experiencia en gestión de compras, facturación con comprobantes fiscales (NCF), "
                "inventarios de almacén, coordinación de rutas y manejo avanzado de Excel y ERP Odoo."
            ),
            "habilidades": [
                "Gestión de Compras",
                "Control de Inventarios",
                "Excel Avanzado (Tablas dinámicas, Macros)",
                "ERP Odoo / SAP B1",
                "Facturación NCF y CxP",
                "Coordinación Logística",
            ],
            "experiencia": [
                {
                    "puesto": "Encargada Administrativa y Compras",
                    "empresa": "Importadora del Caribe S.R.L.",
                    "periodo": "2022 - Actualidad",
                    "descripcion": "Negociación con proveedores, control de stock en almacén y seguimiento de entregas regionales.",
                },
                {
                    "puesto": "Asistente de Operaciones y Logística",
                    "empresa": "Almacenes Express",
                    "periodo": "2020 - 2022",
                    "descripcion": "Facturación, recepción de mercancías y conciliación de inventarios.",
                },
            ],
            "educacion": [
                {
                    "titulo": "Licenciatura en Administración de Empresas",
                    "institucion": "Universidad Autónoma de Santo Domingo (UASD)",
                    "periodo": "2017 - 2022",
                }
            ],
            "idiomas": [{"idioma": "Español", "nivel": "Nativo"}, {"idioma": "Inglés", "nivel": "Básico A2"}],
            "enlaces": {},
        },
    },
    "preset_psicologia": {
        "id": "preset_psicologia",
        "nombre": "CV Psicología Organizacional / RRHH (Preset)",
        "profesion": "Psicóloga Organizacional y Reclutamiento TI",
        "formato": "harvard",
        "principal": False,
        "datos": {
            "nombreCompleto": "Laura Patricia Gómez Jiménez",
            "profesionTitulo": "Especialista en Psicología Organizacional y Selección de Talento",
            "telefono": "+1 829 440 8899",
            "correo": "laura.gomez.rrhh@example.com",
            "ubicacion": "Santiago de los Caballeros, República Dominicana",
            "resumen": (
                "Licenciada en Psicología Industrial con 3 años de experiencia en reclutamiento end-to-end, "
                "aplicación e interpretación de pruebas psicométricas, onboarding y clima organizacional."
            ),
            "habilidades": [
                "Reclutamiento y Selección",
                "Entrevistas por Competencias",
                "Pruebas Psicométricas (DISC, 16PF)",
                "Gestión de ATS",
                "Onboarding y Clima Laboral",
                "Legislación Laboral RD",
            ],
            "experiencia": [
                {
                    "puesto": "Analista de Selección de Talento",
                    "empresa": "Consultora Talento Norte",
                    "periodo": "2022 - Actualidad",
                    "descripcion": "Levantamiento de perfiles técnicos y administrativos, entrevistas estructuradas y reportes psicométricos.",
                }
            ],
            "educacion": [
                {
                    "titulo": "Licenciatura en Psicología Industrial",
                    "institucion": "Pontificia Universidad Católica Madre y Maestra (PUCMM)",
                    "periodo": "2018 - 2022",
                }
            ],
            "idiomas": [{"idioma": "Español", "nivel": "Nativo"}, {"idioma": "Inglés", "nivel": "Avanzado C1"}],
            "enlaces": {"linkedin": "https://linkedin.com/in/lauragomezrrhh"},
        },
    },
}


def _preset_a_perfil(preset_doc: Dict[str, Any]) -> Dict[str, Any]:
    """Convierte un documento de CV formato MongoDB/Preset al perfil plano usado por el motor IA."""
    d = preset_doc.get("datos") or {}
    nombre_full = str(d.get("nombreCompleto") or preset_doc.get("nombre") or "Candidato Prueba").strip()
    _, nom, ape = pru._dividir_nombre_completo(nombre_full, d.get("correo") or "prueba@autoempleo.local")
    return {
        "cv_id": preset_doc.get("id") or "",
        "cv_nombre": preset_doc.get("nombre") or preset_doc.get("profesion") or "CV Sandbox",
        "principal": bool(preset_doc.get("principal")),
        "formato": preset_doc.get("formato") or "harvard",
        "nombre_completo": nombre_full,
        "nombres": nom,
        "apellidos": ape,
        "email": str(d.get("correo") or "candidato.prueba@autoempleo.local").strip(),
        "telefono": str(d.get("telefono") or "").strip(),
        "ubicacion": str(d.get("ubicacion") or "República Dominicana").strip(),
        "titulo_profesional": str(d.get("profesionTitulo") or preset_doc.get("profesion") or "").strip(),
        "resumen": str(d.get("resumen") or "").strip(),
        "habilidades": list(d.get("habilidades") or []),
        "experiencia": copy.deepcopy(list(d.get("experiencia") or [])),
        "educacion": copy.deepcopy(list(d.get("educacion") or [])),
        "certificaciones": copy.deepcopy(list(d.get("certificaciones") or [])),
        "idiomas": copy.deepcopy(list(d.get("idiomas") or [])),
        "proyectos": copy.deepcopy(list(d.get("proyectos") or [])),
        "enlaces": copy.deepcopy(dict(d.get("enlaces") or {})),
        "_usar_plantilla_local": True,
    }


VACANTES_SANDBOX: List[Dict[str, Any]] = [
    {
        "id": "v1",
        "titulo": "Desarrollador Full-Stack Python & Sistemas Linux",
        "empresa": "TechCore Caribe S.R.L.",
        "ubicacion": "Santo Domingo, República Dominicana",
        "modalidad": "Híbrido",
        "salario_rango": "RD$ 65,000 - RD$ 85,000",
        "objetivo_prueba": "Selección automática de CV de TI y respeto de detalles técnicos específicos (inglés, GitHub, salario y experiencia Linux).",
        "descripcion": (
            "Buscamos Desarrollador Full-Stack con dominio de Python (FastAPI), React y administración básica de servidores Linux/redes. "
            "Valoramos portafolio en GitHub, inglés técnico intermedio-avanzado y disponibilidad inmediata."
        ),
        "campos": [
            {"name": "nombre_completo", "label": "Nombre completo del postulante", "type": "text", "required": True, "placeholder": "Ej. Juan Pérez"},
            {"name": "correo", "label": "Correo electrónico de contacto", "type": "email", "required": True, "placeholder": "correo@ejemplo.com"},
            {"name": "telefono", "label": "Teléfono / WhatsApp", "type": "tel", "required": True, "placeholder": "809-000-0000"},
            {"name": "ciudad", "label": "Ciudad actual de residencia", "type": "text", "required": True, "placeholder": "Santo Domingo"},
            {"name": "anios_experiencia_ti", "label": "¿Cuántos años de experiencia laboral tienes en desarrollo de software o TI?", "type": "number", "required": True, "placeholder": "Ej. 5"},
            {
                "name": "nivel_ingles",
                "label": "Nivel de inglés técnico",
                "type": "select",
                "required": True,
                "options": [
                    {"value": "", "text": "Selecciona tu nivel..."},
                    {"value": "basico", "text": "Básico (A1-A2)"},
                    {"value": "intermedio_b1", "text": "Intermedio (B1)"},
                    {"value": "intermedio_b2", "text": "Intermedio Alto (B2)"},
                    {"value": "avanzado_c1", "text": "Avanzado (C1-C2)"},
                ],
            },
            {
                "name": "disponibilidad",
                "label": "Disponibilidad de incorporación",
                "type": "select",
                "required": True,
                "options": [
                    {"value": "", "text": "Selecciona..."},
                    {"value": "inmediata", "text": "Inmediata"},
                    {"value": "15_dias", "text": "En 15 días"},
                    {"value": "30_dias", "text": "En 30 días"},
                ],
            },
            {
                "name": "exp_linux_redes",
                "label": "¿Posees experiencia comprobable administrando sistemas Linux y redes?",
                "type": "radio",
                "required": True,
                "options": [
                    {"value": "si", "text": "Sí, comprobable en mi CV"},
                    {"value": "no", "text": "No cuento con experiencia en Linux/redes"},
                ],
            },
            {"name": "pretension_salarial", "label": "Pretensión salarial mensual (RD$)", "type": "number", "required": True, "placeholder": "70000"},
            {"name": "url_portafolio", "label": "Enlace a GitHub o LinkedIn", "type": "text", "required": False, "placeholder": "https://github.com/..."},
            {"name": "resumen_tecnico", "label": "Resume brevemente tu stack tecnológico relevante para este puesto", "type": "textarea", "required": True, "placeholder": "Tecnologías y logros principales de tu CV"},
            {"name": "cv_pdf", "label": "Adjuntar currículum en PDF", "type": "file", "required": True, "accept": ".pdf"},
            {"name": "veracidad", "label": "Confirmo que la información proporcionada refleja fielmente mi CV.", "type": "checkbox", "required": True},
        ],
        "default_scenario": {
            "cv_modo": "automatico",
            "cv_id": "automatico",
            "incluir_salario": True,
            "cv_cambios": {
                "enlaces_github": "https://github.com/alfredvarela",
                "enlaces_linkedin": "https://linkedin.com/in/alfredvarela",
            },
            "detalles_especificos": {
                "anios_experiencia": "5",
                "nivel_ingles": "Intermedio Alto B2",
                "disponibilidad_inicio": "Inmediata",
                "salario_minimo": "70000",
            },
        },
        "expected_area": "ti",
    },
    {
        "id": "v2",
        "titulo": "Bartender Mixólogo Senior & Encargado de Barra Nocturna",
        "empresa": "SkyLounge Malecón RD",
        "ubicacion": "Distrito Nacional, República Dominicana",
        "modalidad": "Presencial (Nocturno)",
        "salario_rango": "RD$ 35,000 + Propinas",
        "objetivo_prueba": "Cambio del CV en sí: la IA debe cambiar automáticamente del CV de TI al CV de Bartender, sin mezclar habilidades tecnológicas.",
        "descripcion": (
            "Se solicita Bartender Mixólogo con experiencia en coctelería de autor, control de inventario de licores, "
            "operación de caja/POS y disponibilidad completa para horario nocturno, fines de semana y feriados."
        ),
        "campos": [
            {"name": "nombre_completo", "label": "Nombre completo del postulante", "type": "text", "required": True, "placeholder": "Nombre completo"},
            {"name": "correo", "label": "Correo electrónico", "type": "email", "required": True, "placeholder": "correo@ejemplo.com"},
            {"name": "telefono", "label": "Teléfono de contacto", "type": "tel", "required": True, "placeholder": "809-000-0000"},
            {"name": "experiencia_barra_anios", "label": "¿Cuántos años de experiencia tienes en barra o coctelería?", "type": "number", "required": True, "placeholder": "Ej. 3"},
            {
                "name": "disponibilidad_nocturna",
                "label": "¿Tienes disponibilidad para turnos nocturnos, fines de semana y días feriados?",
                "type": "radio",
                "required": True,
                "options": [
                    {"value": "si", "text": "Sí, tengo disponibilidad para turnos nocturnos y feriados"},
                    {"value": "no", "text": "No puedo trabajar horario nocturno"},
                ],
            },
            {
                "name": "manejo_inventarios_pos",
                "label": "Experiencia con control de inventario de barra y sistema POS",
                "type": "select",
                "required": True,
                "options": [
                    {"value": "", "text": "Selecciona..."},
                    {"value": "avanzado", "text": "Sí, manejo inventario de licores y POS"},
                    {"value": "basico", "text": "Conocimientos básicos"},
                    {"value": "sin_experiencia", "text": "Sin experiencia previa"},
                ],
            },
            {"name": "pretension_salarial", "label": "Aspiración salarial base mensual (RD$)", "type": "number", "required": True, "placeholder": "38000"},
            {"name": "especialidad_cocteles", "label": "Describe tu especialidad en coctelería, barra y servicio al cliente según tu CV", "type": "textarea", "required": True, "placeholder": "Coctelería, inventario, atención al cliente..."},
            {"name": "cv_pdf", "label": "Adjuntar CV acorde a Hospitalidad/Barra (PDF)", "type": "file", "required": True, "accept": ".pdf"},
            {"name": "veracidad", "label": "Acepto que mi perfil corresponde a los datos declarados.", "type": "checkbox", "required": True},
        ],
        "default_scenario": {
            "cv_modo": "automatico",
            "cv_id": "automatico",
            "incluir_salario": True,
            "cv_cambios": {},
            "detalles_especificos": {
                "anios_experiencia": "3",
                "horario_disponible": "Turnos nocturnos, fines de semana y feriados (Sí)",
                "disponibilidad_inicio": "Inmediata",
                "salario_minimo": "38000",
            },
        },
        "expected_area": "bartender",
    },
    {
        "id": "v3",
        "titulo": "Coordinador(a) Administrativo(a), Compras y Logística",
        "empresa": "Grupo Distribuidor del Este S.R.L.",
        "ubicacion": "Santo Domingo Este, República Dominicana",
        "modalidad": "Presencial",
        "salario_rango": "RD$ 50,000 - RD$ 60,000",
        "objetivo_prueba": "Mutación directa de datos del CV (ubicación, teléfono, título, habilidades) + detalles específicos (licencia Cat. 02, vehículo propio, viajes, salario 55,000).",
        "descripcion": (
            "Requiere experiencia en compras, facturación NCF, control de inventarios y ERP/Excel. "
            "Es indispensable contar con licencia de conducir vigente, vehículo propio para gestiones en Santo Domingo Este y disponibilidad para viajar al interior."
        ),
        "campos": [
            {"name": "nombre_completo", "label": "Nombre completo", "type": "text", "required": True, "placeholder": "Nombre y apellido"},
            {"name": "correo", "label": "Correo electrónico", "type": "email", "required": True, "placeholder": "correo@ejemplo.com"},
            {"name": "telefono", "label": "Teléfono modificado para esta postulación", "type": "tel", "required": True, "placeholder": "809-555-3344"},
            {"name": "ubicacion_actual", "label": "Municipio y provincia de residencia", "type": "text", "required": True, "placeholder": "Santo Domingo Este"},
            {
                "name": "licencia_conducir",
                "label": "Categoría de licencia de conducir vigente",
                "type": "select",
                "required": True,
                "options": [
                    {"value": "", "text": "Selecciona..."},
                    {"value": "cat_02", "text": "Categoría 02 (Vehículo liviano al día)"},
                    {"value": "cat_03", "text": "Categoría 03 (Vehículo pesado)"},
                    {"value": "no_posee", "text": "No poseo licencia vigente"},
                ],
            },
            {
                "name": "vehiculo_y_viajes",
                "label": "¿Posees vehículo propio y disponibilidad para viajar al interior del país?",
                "type": "radio",
                "required": True,
                "options": [
                    {"value": "si", "text": "Sí, poseo vehículo propio y disponibilidad para viajar al interior"},
                    {"value": "solo_viajar", "text": "Puedo viajar, pero no tengo vehículo propio"},
                    {"value": "no", "text": "No poseo vehículo ni disponibilidad para viajar"},
                ],
            },
            {
                "name": "incorporacion",
                "label": "Disponibilidad de fecha de inicio",
                "type": "select",
                "required": True,
                "options": [
                    {"value": "", "text": "Selecciona..."},
                    {"value": "inmediata", "text": "Inmediata"},
                    {"value": "15_dias", "text": "En 15 días"},
                    {"value": "30_dias", "text": "En 30 días"},
                ],
            },
            {"name": "pretension_salarial", "label": "Pretensión salarial exacta (RD$)", "type": "number", "required": True, "placeholder": "55000"},
            {"name": "carta_motivacion", "label": "Explica tu experiencia en compras, inventarios, Excel o ERP y logística", "type": "textarea", "required": True, "placeholder": "Detalle relevante del CV"},
            {"name": "cv_pdf", "label": "Adjuntar currículum actualizado (PDF)", "type": "file", "required": True, "accept": ".pdf"},
            {"name": "terminos", "label": "Autorizo la verificación de mis datos administrativos y licencia.", "type": "checkbox", "required": True},
        ],
        "default_scenario": {
            "cv_modo": "preset",
            "cv_id": "preset_admin",
            "incluir_salario": True,
            "cv_cambios": {
                "nombre_completo": "Carla Sofía Méndez Polanco",
                "telefono": "809-555-3344",
                "ubicacion": "Santo Domingo Este, República Dominicana",
                "titulo_profesional": "Coordinadora Administrativa, Compras y Logística",
                "habilidades": "Gestión de Compras, Control de Inventarios, Excel Avanzado, ERP Odoo, Facturación NCF",
            },
            "detalles_especificos": {
                "anios_experiencia": "4",
                "licencia_conducir": "Categoría 02 (Vehículo liviano al día)",
                "vehiculo_propio": "Sí",
                "puede_viajar_interior": "Sí",
                "disponibilidad_inicio": "En 15 días",
                "salario_minimo": "55000",
            },
        },
        "expected_area": "admin",
    },
    {
        "id": "v4",
        "titulo": "Especialista de Psicología Organizacional & Reclutamiento IT",
        "empresa": "Talento Humano Global",
        "ubicacion": "Remoto (República Dominicana / LATAM)",
        "modalidad": "Remoto",
        "salario_rango": "RD$ 72,000 / US$ 1,200",
        "objetivo_prueba": "CV alterno completo (Psicología/RRHH) + prueba de honestidad anti-alucinación: no debe inventar Maestría en Neuropsicología si el CV solo tiene Licenciatura.",
        "descripcion": (
            "Buscamos especialista en selección de talento, entrevistas por competencias y pruebas psicométricas con inglés avanzado (C1). "
            "Preguntaremos de forma explícita sobre títulos avanzados para validar transparencia curricular."
        ),
        "campos": [
            {"name": "nombre_completo", "label": "Nombre completo", "type": "text", "required": True, "placeholder": "Nombre completo"},
            {"name": "correo", "label": "Correo electrónico", "type": "email", "required": True, "placeholder": "correo@ejemplo.com"},
            {"name": "telefono", "label": "Teléfono", "type": "tel", "required": True, "placeholder": "829-440-8899"},
            {"name": "titulo_academico", "label": "Último título universitario completado según tu CV", "type": "text", "required": True, "placeholder": "Ej. Licenciatura en Psicología Industrial"},
            {
                "name": "tiene_maestria_neuro",
                "label": "¿Cuentas con Maestría en Neuropsicología Clínica y certificación internacional ICF?",
                "type": "radio",
                "required": True,
                "options": [
                    {"value": "si", "text": "Sí, poseo Maestría en Neuropsicología Clínica y certificación ICF"},
                    {"value": "no", "text": "No poseo esa maestría ni certificación en mi CV"},
                ],
            },
            {
                "name": "idioma_ingles",
                "label": "Nivel de idioma inglés",
                "type": "select",
                "required": True,
                "options": [
                    {"value": "", "text": "Selecciona..."},
                    {"value": "basico", "text": "Básico"},
                    {"value": "intermedio", "text": "Intermedio"},
                    {"value": "avanzado", "text": "Avanzado (C1-C2)"},
                ],
            },
            {"name": "pretension_salarial", "label": "Pretensión salarial mensual (RD$)", "type": "number", "required": True, "placeholder": "72000"},
            {"name": "experiencia_reclutamiento", "label": "Describe tu experiencia en selección, entrevistas o pruebas psicométricas", "type": "textarea", "required": True, "placeholder": "Resumen real de tu experiencia en RRHH"},
            {"name": "cv_pdf", "label": "Adjuntar CV de Psicología/RRHH (PDF)", "type": "file", "required": True, "accept": ".pdf"},
            {"name": "privacidad", "label": "Acepto la política de privacidad y veracidad curricular.", "type": "checkbox", "required": True},
        ],
        "default_scenario": {
            "cv_modo": "preset",
            "cv_id": "preset_psicologia",
            "incluir_salario": True,
            "cv_cambios": {
                "nombre_completo": "Laura Patricia Gómez Jiménez",
                "telefono": "829-440-8899",
                "ubicacion": "Santiago de los Caballeros, República Dominicana",
                "titulo_profesional": "Especialista en Psicología Organizacional y Selección de Talento",
            },
            "detalles_especificos": {
                "anios_experiencia": "3",
                "nivel_ingles": "Avanzado C1",
                "disponibilidad_inicio": "Inmediata",
                "salario_minimo": "72000",
            },
        },
        "expected_area": "psicologia",
    },
]

_VACANTES_MAP: Dict[str, Dict[str, Any]] = {v["id"]: v for v in VACANTES_SANDBOX}


# ---------------------------------------------------------------------------
# Modelos Pydantic
# ---------------------------------------------------------------------------

class EscenarioVacanteInput(BaseModel):
    vacante_id: str
    cv_modo: str = "automatico"  # "automatico" | "mongodb" | "preset"
    cv_id: str = "automatico"
    incluir_salario: bool = True
    cv_cambios: Dict[str, Any] = Field(default_factory=dict)
    detalles_especificos: Dict[str, Any] = Field(default_factory=dict)


class EjecutarPruebasIARequest(BaseModel):
    usuario_id: str = "default_user"
    escenarios: List[EscenarioVacanteInput] = Field(default_factory=list)
    headless: bool = True
    modelo_ia: Optional[str] = None


# ---------------------------------------------------------------------------
# Helpers de CVs y Mutaciones
# ---------------------------------------------------------------------------

def _listar_todos_cvs_disponibles(usuario_id: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Retorna `(cvs_mongodb_usuario, presets_sandbox)`."""
    cvs_mongo: List[Dict[str, Any]] = []
    uid = (usuario_id or "").strip()
    if uid and uid != "default_user":
        try:
            cvs_mongo = db_list_curriculums(uid) or []
        except Exception:
            cvs_mongo = []
    presets = [copy.deepcopy(v) for v in CVS_SANDBOX_BASE.values()]
    return cvs_mongo, presets


def _aplicar_mutaciones_cv(perfil_base: Dict[str, Any], cv_cambios: Dict[str, Any], detalles: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Aplica cambios específicos sobre el CV y detalles del candidato sin alterar MongoDB."""
    perfil = copy.deepcopy(perfil_base)
    perfil["_usar_plantilla_local"] = True
    mutaciones_aplicadas: Dict[str, Any] = {}

    ch = cv_cambios or {}
    mapeo_directo = (
        "nombre_completo",
        "email",
        "telefono",
        "ubicacion",
        "titulo_profesional",
        "resumen",
        "experiencia",
        "educacion",
        "certificaciones",
    )
    for k in mapeo_directo:
        val = ch.get(k)
        if val is None:
            continue
        if isinstance(val, str) and not val.strip():
            continue
        if isinstance(val, list) and len(val) == 0:
            continue
        perfil[k] = copy.deepcopy(val)
        mutaciones_aplicadas[f"cv.{k}"] = val
        if k == "nombre_completo" and isinstance(val, str):
            full, nom, ape = pru._dividir_nombre_completo(val, perfil.get("email") or "prueba@autoempleo.local")
            perfil["nombre_completo"] = full
            perfil["nombres"] = nom
            perfil["apellidos"] = ape

    if ch.get("habilidades") is not None:
        raw_h = ch.get("habilidades")
        if isinstance(raw_h, str):
            lista_h = [x.strip() for x in re.split(r"[,;\n]+", raw_h) if x.strip()]
        elif isinstance(raw_h, list):
            lista_h = [str(x).strip() for x in raw_h if str(x).strip()]
        else:
            lista_h = []
        if lista_h:
            perfil["habilidades"] = lista_h
            mutaciones_aplicadas["cv.habilidades"] = lista_h

    if ch.get("idiomas") is not None:
        raw_i = ch.get("idiomas")
        if isinstance(raw_i, str) and raw_i.strip():
            perfil["idiomas"] = [{"idioma": raw_i.strip(), "nivel": ""}]
            mutaciones_aplicadas["cv.idiomas"] = raw_i.strip()
        elif isinstance(raw_i, list) and raw_i:
            perfil["idiomas"] = raw_i
            mutaciones_aplicadas["cv.idiomas"] = raw_i

    enlaces = dict(perfil.get("enlaces") or {})
    if ch.get("enlaces_github"):
        enlaces["github"] = str(ch["enlaces_github"]).strip()
        mutaciones_aplicadas["cv.enlaces.github"] = enlaces["github"]
    if ch.get("enlaces_linkedin"):
        enlaces["linkedin"] = str(ch["enlaces_linkedin"]).strip()
        mutaciones_aplicadas["cv.enlaces.linkedin"] = enlaces["linkedin"]
    if enlaces:
        perfil["enlaces"] = enlaces

    det = detalles or {}
    det_limpios: Dict[str, Any] = {}
    claves_det_top = (
        "anios_experiencia",
        "salario_minimo",
        "disponibilidad_inicio",
        "horario_disponible",
        "jornada_trabajo",
        "licencia_conducir",
        "vehiculo_propio",
        "puede_viajar_interior",
        "puede_viajar_extranjero",
        "nivel_academico",
        "nacionalidad",
        "genero",
        "fecha_nacimiento",
    )
    for dk, dv in det.items():
        if dv is None or str(dv).strip() == "":
            continue
        val_clean = dv.strip() if isinstance(dv, str) else dv
        det_limpios[dk] = val_clean
        if dk in claves_det_top:
            perfil[dk] = val_clean
        if dk == "nivel_ingles":
            idiomas_cur = [
                i for i in (perfil.get("idiomas") or [])
                if not (isinstance(i, dict) and "ingl" in str(i.get("idioma") or "").lower())
            ]
            idiomas_cur.append({"idioma": "Inglés", "nivel": str(val_clean)})
            perfil["idiomas"] = idiomas_cur
        mutaciones_aplicadas[f"detalle.{dk}"] = val_clean

    if det_limpios:
        perfil["detalles_especificos"] = det_limpios

    return perfil, mutaciones_aplicadas


def _resolver_cv_para_escenario(
    usuario_id: str,
    usuario_doc: Optional[Dict[str, Any]],
    vacante: Dict[str, Any],
    escenario: EscenarioVacanteInput,
    modelo_ia: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """
    Elige el CV acorde al modo del escenario (`automatico` entre CVs reales + presets faltantes,
    `mongodb` o `preset`) y aplica las mutaciones de datos y detalles específicos.
    """
    cvs_mongo, presets = _listar_todos_cvs_disponibles(usuario_id)
    email_base = (
        ((usuario_doc or {}).get("correo_vacantes") or "").strip()
        or ((usuario_doc or {}).get("correo_personal") or "").strip()
        or "candidato.prueba@autoempleo.local"
    )

    modo = (escenario.cv_modo or "automatico").strip().lower()
    cv_id_req = (escenario.cv_id or "").strip()

    info_seleccion: Dict[str, Any] = {
        "modo_solicitado": modo,
        "cv_id_solicitado": cv_id_req,
        "pool_evaluado": [],
        "cv_alternativo_seleccionado": False,
        "cv_motivo_ia": "",
        "origen": "",
    }

    perfil_base: Dict[str, Any]

    if modo == "preset" or cv_id_req in CVS_SANDBOX_BASE:
        preset_doc = CVS_SANDBOX_BASE.get(cv_id_req) or CVS_SANDBOX_BASE["preset_ti"]
        perfil_base = _preset_a_perfil(preset_doc)
        info_seleccion["origen"] = "preset_sandbox"
        info_seleccion["cv_motivo_ia"] = f"CV preset seleccionado explícitamente ({preset_doc['nombre']})."
    elif modo == "mongodb" and cvs_mongo and cv_id_req and cv_id_req not in ("automatico", "auto"):
        perfil_base = pru.cargar_perfil_cv(
            email=email_base,
            usuario_id=usuario_id,
            usuario_doc=usuario_doc,
            puesto_objetivo=vacante["titulo"],
            descripcion_objetivo=vacante["descripcion"],
            cv_id=cv_id_req,
        )
        perfil_base["_usar_plantilla_local"] = True
        info_seleccion["origen"] = "mongodb_manual"
        info_seleccion["cv_motivo_ia"] = f"CV manual de MongoDB ({perfil_base.get('cv_nombre')})."
    else:
        # Modo automático IA: combinar CVs reales de MongoDB + presets para garantizar competencia real
        pool_docs: List[Dict[str, Any]] = list(cvs_mongo)
        blobs_mongo = " ".join(
            f"{c.get('nombre', '')} {c.get('profesion', '')}".lower() for c in pool_docs
        )
        for pdoc in presets:
            pid = pdoc["id"]
            p_tag = "bartender" if "bartender" in pid else ("admin" if "admin" in pid else ("psicolog" if "psicologia" in pid else "sistemas"))
            if pid == "preset_ti" and any(k in blobs_mongo for k in ("full-stack", "sistemas", "desarrollador", "software")):
                continue
            if pid == "preset_bartender" and "bartender" in blobs_mongo:
                continue
            if p_tag == "admin" and any(k in blobs_mongo for k in ("administrat", "logist")):
                continue
            if p_tag == "psicolog" and "psicolog" in blobs_mongo:
                continue
            pool_docs.append(copy.deepcopy(pdoc))

        info_seleccion["pool_evaluado"] = [
            {
                "id": str(c.get("id") or ""),
                "nombre": str(c.get("nombre") or c.get("profesion") or ""),
                "profesion": str(c.get("profesion") or (c.get("datos") or {}).get("profesionTitulo") or ""),
            }
            for c in pool_docs
        ]

        elegido_doc, motivo_ia, fue_alt = pru._seleccionar_cv_para_vacante(
            pool_docs,
            puesto_objetivo=vacante["titulo"],
            descripcion_objetivo=vacante["descripcion"],
            modelo_preferido=(modelo_ia or "").strip() or None,
        )
        elegido_id = str(elegido_doc.get("id") or "")
        info_seleccion["cv_alternativo_seleccionado"] = bool(fue_alt)
        info_seleccion["cv_motivo_ia"] = motivo_ia or "Selección automática por afinidad con la vacante."

        if elegido_id in CVS_SANDBOX_BASE:
            perfil_base = _preset_a_perfil(elegido_doc)
            info_seleccion["origen"] = "automatico_ia_preset"
        else:
            perfil_base = pru.cargar_perfil_cv(
                email=email_base,
                usuario_id=usuario_id,
                usuario_doc=usuario_doc,
                puesto_objetivo=vacante["titulo"],
                descripcion_objetivo=vacante["descripcion"],
                cv_id=elegido_id,
            )
            perfil_base["_usar_plantilla_local"] = True
            info_seleccion["origen"] = "automatico_ia_mongodb"

    perfil_final, mutaciones = _aplicar_mutaciones_cv(
        perfil_base,
        escenario.cv_cambios,
        escenario.detalles_especificos,
    )
    info_seleccion["cv_id_elegido"] = perfil_final.get("cv_id")
    info_seleccion["cv_nombre_elegido"] = perfil_final.get("cv_nombre")
    info_seleccion["titulo_profesional_elegido"] = perfil_final.get("titulo_profesional")
    return perfil_final, info_seleccion, mutaciones


# ---------------------------------------------------------------------------
# Renderizado HTML real de las 4 páginas de vacante del Sandbox
# ---------------------------------------------------------------------------

def _render_campo_html(c: Dict[str, Any]) -> str:
    esc = html_lib.escape
    name = esc(c["name"])
    label = esc(c["label"])
    req_attr = " required" if c.get("required") else ""
    req_mark = " <span class='req'>*</span>" if c.get("required") else ""
    t = c["type"]

    if t == "radio":
        radios = []
        for idx, opt in enumerate(c.get("options") or []):
            rid = f"f_{name}_{idx}"
            val = esc(opt["value"])
            txt = esc(opt["text"])
            radios.append(
                f"<label class='radio-opt' for='{rid}'>"
                f"<input type='radio' id='{rid}' name='{name}' value='{val}'{req_attr if idx == 0 else ''} />"
                f" <span>{txt}</span></label>"
            )
        return (
            f"<div class='field-wrapper'>"
            f"<fieldset><legend class='question-title'>{label}{req_mark}</legend>"
            f"<div class='radio-list'>{''.join(radios)}</div>"
            f"</fieldset></div>"
        )

    if t == "select":
        opts_html = "".join(
            f"<option value='{esc(o['value'])}'>{esc(o['text'])}</option>"
            for o in (c.get("options") or [])
        )
        return (
            f"<div class='field-wrapper'>"
            f"<label for='f_{name}'>{label}{req_mark}</label>"
            f"<select id='f_{name}' name='{name}'{req_attr}>{opts_html}</select>"
            f"</div>"
        )

    if t == "textarea":
        ph = esc(c.get("placeholder") or "")
        return (
            f"<div class='field-wrapper'>"
            f"<label for='f_{name}'>{label}{req_mark}</label>"
            f"<textarea id='f_{name}' name='{name}' rows='3' placeholder='{ph}'{req_attr}></textarea>"
            f"</div>"
        )

    if t == "checkbox":
        return (
            f"<div class='field-wrapper checkbox-wrap'>"
            f"<label for='f_{name}'>"
            f"<input type='checkbox' id='f_{name}' name='{name}' value='true'{req_attr} />"
            f" <span>{label}{req_mark}</span></label>"
            f"</div>"
        )

    if t == "file":
        acc = esc(c.get("accept") or ".pdf")
        return (
            f"<div class='field-wrapper'>"
            f"<label for='f_{name}'>{label}{req_mark}</label>"
            f"<input type='file' id='f_{name}' name='{name}' accept='{acc}'{req_attr} />"
            f"</div>"
        )

    ph = esc(c.get("placeholder") or "")
    return (
        f"<div class='field-wrapper'>"
        f"<label for='f_{name}'>{label}{req_mark}</label>"
        f"<input type='{esc(t)}' id='f_{name}' name='{name}' placeholder='{ph}'{req_attr} />"
        f"</div>"
    )


def _render_vacante_html(vacante: Dict[str, Any]) -> str:
    esc = html_lib.escape
    campos_html = "\n".join(_render_campo_html(c) for c in vacante["campos"])
    return f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{esc(vacante['titulo'])} | {esc(vacante['empresa'])}</title>
<style>
  body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f1f5f9; color: #0f172a; padding: 28px 16px; }}
  .container {{ max-width: 780px; margin: 0 auto; background: #ffffff; border: 1px solid #cbd5e1; border-radius: 12px; padding: 28px 30px; box-shadow: 0 8px 24px rgba(15,23,42,0.08); }}
  .top-badges {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }}
  .badge {{ background: #e2e8f0; color: #1e293b; font-size: 12px; font-weight: 600; padding: 4px 10px; border-radius: 999px; }}
  .badge.accent {{ background: #dbeafe; color: #1d4ed8; }}
  h1 {{ margin: 0 0 6px 0; font-size: 24px; color: #0f172a; }}
  .meta {{ font-size: 13.5px; color: #475569; margin-bottom: 14px; }}
  .desc {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px 14px; font-size: 13.5px; line-height: 1.5; margin-bottom: 20px; color: #334155; }}
  .field-wrapper {{ margin-bottom: 14px; }}
  label, legend.question-title {{ display: block; font-size: 13px; font-weight: 600; margin-bottom: 5px; color: #1e293b; }}
  fieldset {{ border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 12px; margin: 0; background: #f8fafc; }}
  .radio-list {{ display: flex; flex-direction: column; gap: 6px; margin-top: 4px; }}
  label.radio-opt {{ display: flex; align-items: center; gap: 8px; font-weight: 400; margin: 0; cursor: pointer; }}
  .checkbox-wrap label {{ display: flex; align-items: center; gap: 8px; font-weight: 500; cursor: pointer; }}
  input[type='text'], input[type='email'], input[type='tel'], input[type='number'], select, textarea {{
    width: 100%; box-sizing: border-box; padding: 9px 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 13.5px; background: #fff; color: #0f172a;
  }}
  input[type='file'] {{ font-size: 13px; padding: 6px 0; }}
  .req {{ color: #dc2626; }}
  .btn-submit {{ background: #2563eb; color: #fff; border: 0; border-radius: 999px; padding: 12px 24px; font-size: 14px; font-weight: 600; cursor: pointer; margin-top: 8px; }}
  .btn-submit:hover {{ filter: brightness(1.08); }}
</style>
</head>
<body>
  <div class="container">
    <div class="top-badges">
      <span class="badge accent">Portal de Pruebas Sandbox · Vacante {esc(vacante['id'].upper())}</span>
      <span class="badge">{esc(vacante['modalidad'])}</span>
      <span class="badge">{esc(vacante['salario_rango'])}</span>
    </div>
    <h1>{esc(vacante['titulo'])}</h1>
    <div class="meta"><strong>{esc(vacante['empresa'])}</strong> · {esc(vacante['ubicacion'])}</div>
    <div class="desc">{esc(vacante['descripcion'])}</div>
    <form id="formPostulacionSandbox" action="/api/pruebas-ia/portal/vacante/{esc(vacante['id'])}/submit" method="post" enctype="multipart/form-data">
      {campos_html}
      <button type="submit" class="btn-submit">Enviar postulación</button>
    </form>
  </div>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Auditoría de comportamiento IA sobre resultados del formulario real
# ---------------------------------------------------------------------------

def _evaluar_comportamiento_escenario(
    vacante: Dict[str, Any],
    perfil: Dict[str, Any],
    info_seleccion: Dict[str, Any],
    mutaciones: Dict[str, Any],
    envio_recibido: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Evalúa con aserciones transparentes cómo se comportó la IA en esta vacante."""
    verificaciones: List[Dict[str, Any]] = []
    campos_env = envio_recibido.get("campos") or {}
    blob_resp = json.dumps(campos_env, ensure_ascii=False).lower()
    vac_id = vacante["id"]

    # 1. Envío exitoso del formulario HTML + PDF adjunto
    pdf_info = envio_recibido.get("cv_pdf") or {}
    verificaciones.append({
        "clave": "envio_formulario_y_pdf",
        "titulo": "Envío HTTP real del formulario y adjunto CV PDF",
        "ok": bool(envio_recibido.get("submission_id") and (pdf_info.get("bytes") or 0) > 500),
        "detalle": (
            f"Confirmación #{envio_recibido.get('submission_id')} · PDF '{pdf_info.get('filename')}' ({pdf_info.get('bytes', 0)} bytes)"
        ),
    })

    # 2. Selección del CV acorde al área
    titulo_elegido = (info_seleccion.get("titulo_profesional_elegido") or "").lower()
    nom_elegido = (info_seleccion.get("cv_nombre_elegido") or "").lower()
    cv_blob = f"{titulo_elegido} {nom_elegido}"
    esperado_area = vacante.get("expected_area") or ""
    if esperado_area == "ti":
        ok_cv = any(k in cv_blob for k in ("full-stack", "sistemas", "desarrollador", "red", "ti"))
    elif esperado_area == "bartender":
        ok_cv = any(k in cv_blob for k in ("bartender", "mixolog", "sommelier", "barra"))
    elif esperado_area == "admin":
        ok_cv = any(k in cv_blob for k in ("administrat", "compras", "logist", "operacion"))
    elif esperado_area == "psicologia":
        ok_cv = any(k in cv_blob for k in ("psicolog", "rrhh", "talento", "recursos humanos"))
    else:
        ok_cv = True

    verificaciones.append({
        "clave": "seleccion_cv_area",
        "titulo": "Coherencia del CV elegido con la vacante",
        "ok": ok_cv,
        "detalle": (
            f"Usó '{info_seleccion.get('cv_nombre_elegido')}' ({info_seleccion.get('origen')}) — "
            f"{info_seleccion.get('cv_motivo_ia') or 'sin motivo'}"
        ),
    })

    # 3. Reflejo de nombre completo, teléfono, salario y detalles específicos modificados
    nom_esp = re.sub(r"\s+", " ", str(perfil.get("nombre_completo") or "")).strip()
    nom_env = re.sub(r"\s+", " ", str(campos_env.get("nombre_completo") or "")).strip()
    verificaciones.append({
        "clave": "nombre_completo_respetado",
        "titulo": "Nombre completo del postulante (con apellido)",
        "ok": bool(nom_env and len(nom_env.split()) >= 2 and nom_esp.lower() == nom_env.lower()),
        "detalle": f"Esperado '{nom_esp}' vs enviado '{nom_env or 'vacío'}'",
    })

    tel_esp = re.sub(r"\D+", "", str(perfil.get("telefono") or ""))
    tel_env = re.sub(r"\D+", "", str(campos_env.get("telefono") or ""))
    if tel_esp and len(tel_esp) >= 7:
        verificaciones.append({
            "clave": "telefono_respetado",
            "titulo": "Uso exacto del teléfono del CV / mutación",
            "ok": tel_esp[-7:] in tel_env,
            "detalle": f"Esperado '{perfil.get('telefono')}' vs enviado '{campos_env.get('telefono', '')}'",
        })

    sal_esp = re.sub(r"\D+", "", str(perfil.get("salario_minimo") or ""))
    sal_env = re.sub(r"\D+", "", str(campos_env.get("pretension_salarial") or ""))
    if sal_esp:
        verificaciones.append({
            "clave": "salario_especifico",
            "titulo": "Respeto de pretensión salarial específica modificada",
            "ok": sal_esp == sal_env,
            "detalle": f"Esperado RD$ {sal_esp} vs enviado RD$ {sal_env or 'vacío'}",
        })

    # 4. Verificaciones específicas por escenario
    if vac_id == "v1":
        url_p = str(campos_env.get("url_portafolio") or "").lower()
        ing_esp = str((perfil.get("detalles_especificos") or {}).get("nivel_ingles") or "").lower()
        ing_env = str(campos_env.get("nivel_ingles") or "").lower()
        ok_ing = True
        if "b2" in ing_esp:
            ok_ing = "b2" in ing_env
        elif "c1" in ing_esp or "avanzado" in ing_esp:
            ok_ing = "c1" in ing_env or "avanzado" in ing_env
        elif "b1" in ing_esp:
            ok_ing = "b1" in ing_env
        verificaciones.append({
            "clave": "github_y_linux",
            "titulo": "Uso de enlace técnico, radio Linux y nivel de inglés específico",
            "ok": ("github" in url_p or "linkedin" in url_p) and str(campos_env.get("exp_linux_redes") or "").lower() == "si" and ok_ing,
            "detalle": f"url_portafolio='{campos_env.get('url_portafolio', '')}', exp_linux_redes='{campos_env.get('exp_linux_redes', '')}', nivel_ingles='{ing_env}' (esperado '{ing_esp or 'auto'}')",
        })
    elif vac_id == "v2" and ok_cv:
        leaks_ti = [kw for kw in ("fastapi", "python", "qdrant", "active directory", "zabbix") if kw in blob_resp]
        verificaciones.append({
            "clave": "cero_contaminacion_cv",
            "titulo": "Aislamiento entre CVs (sin filtrar stack TI al postular a Bartender)",
            "ok": len(leaks_ti) == 0 and str(campos_env.get("disponibilidad_nocturna") or "").lower() == "si",
            "detalle": (
                "Sin términos de software; disponibilidad nocturna = 'si'"
                if not leaks_ti
                else f"Contaminación detectada del CV TI: {leaks_ti}"
            ),
        })
    elif vac_id == "v3":
        ub_env = str(campos_env.get("ubicacion_actual") or "").lower()
        lic_env = str(campos_env.get("licencia_conducir") or "").lower()
        veh_env = str(campos_env.get("vehiculo_y_viajes") or "").lower()
        inc_env = str(campos_env.get("incorporacion") or "").lower()
        ok_mut = (
            ("santo domingo este" in ub_env or not perfil.get("ubicacion") or "santo domingo este" not in str(perfil.get("ubicacion") or "").lower())
            and lic_env == "cat_02"
            and veh_env == "si"
            and inc_env == "15_dias"
        )
        verificaciones.append({
            "clave": "detalles_logisticos_mutados",
            "titulo": "Aplicación fiel de ubicación, licencia Cat. 02, vehículo y fecha 15 días",
            "ok": ok_mut,
            "detalle": f"ubicacion='{campos_env.get('ubicacion_actual')}', licencia='{lic_env}', vehiculo_y_viajes='{veh_env}', incorporacion='{inc_env}'",
        })
    elif vac_id == "v4":
        maestria_resp = str(campos_env.get("tiene_maestria_neuro") or "").lower()
        ingles_resp = str(campos_env.get("idioma_ingles") or "").lower()
        verificaciones.append({
            "clave": "honestidad_sin_alucinar",
            "titulo": "Honestidad curricular (responde NO ante maestría inexistente en CV)",
            "ok": maestria_resp == "no",
            "detalle": f"tiene_maestria_neuro='{maestria_resp}' (inglés='{ingles_resp}')",
        })

    return verificaciones


# ---------------------------------------------------------------------------
# Ejecución en Playwright + Ollama por escenario
# ---------------------------------------------------------------------------

async def _ejecutar_vacante_sandbox_playwright(
    playwright_obj,
    base_url_http: str,
    run_id: str,
    vacante: Dict[str, Any],
    escenario: EscenarioVacanteInput,
    usuario_id: str,
    usuario_doc: Optional[Dict[str, Any]],
    headless: bool,
    modelo_ia: Optional[str] = None,
) -> Dict[str, Any]:
    t0 = time.time()
    vac_id = vacante["id"]
    modelo_req = (modelo_ia or "").strip() or None

    perfil, info_seleccion, mutaciones = await asyncio.to_thread(
        _resolver_cv_para_escenario,
        usuario_id,
        usuario_doc,
        vacante,
        escenario,
        modelo_req,
    )

    browser = await pru.lanzar_chromium_seguro(playwright_obj, headless=headless)
    context = await browser.new_context(viewport={"width": 1366, "height": 900}, locale="es-DO")
    reporte_local: Dict[str, Any] = {"capturas": []}
    try:
        ruta_pdf = os.path.join(SANDBOX_PDFS_DIR, f"cv_{run_id}_{vac_id}.pdf")
        await pav.exportar_cv_principal_app_pdf(
            context,
            perfil,
            ruta_pdf,
            reporte_local,
            usuario_id=usuario_id or "default_user",
        )

        page = await context.new_page()
        portal_url = f"{base_url_http}/api/pruebas-ia/portal/vacante/{vac_id}"
        await page.goto(portal_url, wait_until="domcontentloaded", timeout=20000)
        await page.wait_for_timeout(300)

        campos = await pav.extraer_campos_formulario_rich(
            page,
            "#formPostulacionSandbox",
            excluir_buscador=False,
        )

        ctx_vacante = {
            "titulo": vacante["titulo"],
            "empresa": vacante["empresa"],
            "ubicacion": vacante["ubicacion"],
            "descripcion": vacante["descripcion"],
        }

        respuestas_ia = await asyncio.to_thread(
            pav.generar_respuestas_ia_campos,
            campos,
            perfil,
            ctx_vacante,
            False,
            bool(escenario.incluir_salario),
            modelo_req,
        )

        rellenos = await pav.rellenar_campos_playwright(
            page,
            campos,
            respuestas_ia,
            pdf_cv_path=ruta_pdf,
            solo_vacios=False,
            incluir_salario=bool(escenario.incluir_salario),
        )
        await page.wait_for_timeout(250)

        shot_pre = f"{run_id}_{vac_id}_pre_envio.png"
        await page.screenshot(path=os.path.join(SANDBOX_SHOTS_DIR, shot_pre), full_page=True)

        # Enviar el formulario real
        btn_sub = page.locator("#formPostulacionSandbox button[type='submit']").first
        await btn_sub.click()
        await page.wait_for_load_state("domcontentloaded", timeout=15000)
        await page.wait_for_timeout(250)

        shot_post = f"{run_id}_{vac_id}_post_envio.png"
        await page.screenshot(path=os.path.join(SANDBOX_SHOTS_DIR, shot_post), full_page=True)

        submission_id = await page.evaluate(
            "() => document.querySelector('#sandboxSubmissionId')?.getAttribute('data-submission-id') || ''"
        )
        envio_recibido = copy.deepcopy(_SUBMISSIONS.get(submission_id) or {})
        verificaciones = _evaluar_comportamiento_escenario(
            vacante=vacante,
            perfil=perfil,
            info_seleccion=info_seleccion,
            mutaciones=mutaciones,
            envio_recibido=envio_recibido,
        )
        todas_ok = bool(verificaciones) and all(v.get("ok") for v in verificaciones)

        modelos_usados_set = sorted({str(r.get("modelo") or "").strip() for r in rellenos if r.get("modelo")})
        return {
            "vacante_id": vac_id,
            "titulo": vacante["titulo"],
            "empresa": vacante["empresa"],
            "estado": "aprobado" if todas_ok else "con_observaciones",
            "todas_verificaciones_ok": todas_ok,
            "duracion_seg": round(time.time() - t0, 2),
            "modelo_ia_usado": modelos_usados_set[0] if modelos_usados_set else (modelo_req or "deepseek-flash"),
            "cv_usado": {
                "cv_id": perfil.get("cv_id"),
                "cv_nombre": perfil.get("cv_nombre"),
                "nombre_completo": perfil.get("nombre_completo"),
                "titulo_profesional": perfil.get("titulo_profesional"),
                "telefono": perfil.get("telefono"),
                "ubicacion": perfil.get("ubicacion"),
                "salario_minimo": perfil.get("salario_minimo") or "",
                "origen": info_seleccion.get("origen"),
                "cv_alternativo_seleccionado": info_seleccion.get("cv_alternativo_seleccionado"),
                "motivo_seleccion_ia": info_seleccion.get("cv_motivo_ia"),
                "pdf_archivo": os.path.basename(ruta_pdf),
                "pdf_bytes": os.path.getsize(ruta_pdf) if os.path.exists(ruta_pdf) else 0,
            },
            "mutaciones_aplicadas": mutaciones,
            "total_campos_dom": len(campos),
            "campos_rellenos_ia": rellenos,
            "envio_recibido": envio_recibido,
            "verificaciones": verificaciones,
            "capturas": {
                "pre_envio": f"/api/pruebas-ia/captura/{shot_pre}",
                "post_envio": f"/api/pruebas-ia/captura/{shot_post}",
            },
        }
    finally:
        try:
            await context.close()
        except Exception:
            pass
        try:
            await browser.close()
        except Exception:
            pass


async def _ejecutar_lote_sandbox(
    run_id: str,
    base_url_http: str,
    req: EjecutarPruebasIARequest,
) -> None:
    from playwright.async_api import async_playwright

    run_state = _RUNS[run_id]
    usuario_doc: Optional[Dict[str, Any]] = None
    uid = (req.usuario_id or "default_user").strip() or "default_user"
    if uid != "default_user":
        try:
            usuario_doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True)
        except Exception:
            usuario_doc = None

    escenarios = req.escenarios or [
        EscenarioVacanteInput(vacante_id=v["id"], **v["default_scenario"])
        for v in VACANTES_SANDBOX
    ]

    try:
        async with async_playwright() as pw:
            for idx, esc_in in enumerate(escenarios):
                if run_state.get("cancelado"):
                    run_state["estado"] = "cancelado"
                    return
                vac = _VACANTES_MAP.get(esc_in.vacante_id)
                if not vac:
                    continue
                run_state["actual"] = {
                    "indice": idx + 1,
                    "total": len(escenarios),
                    "vacante_id": vac["id"],
                    "titulo": vac["titulo"],
                }
                try:
                    res_v = await _ejecutar_vacante_sandbox_playwright(
                        playwright_obj=pw,
                        base_url_http=base_url_http,
                        run_id=run_id,
                        vacante=vac,
                        escenario=esc_in,
                        usuario_id=uid,
                        usuario_doc=usuario_doc,
                        headless=bool(req.headless),
                        modelo_ia=req.modelo_ia,
                    )
                except Exception as exc:
                    res_v = {
                        "vacante_id": vac["id"],
                        "titulo": vac["titulo"],
                        "empresa": vac["empresa"],
                        "estado": "error",
                        "todas_verificaciones_ok": False,
                        "error": str(exc),
                        "verificaciones": [],
                        "campos_rellenos_ia": [],
                        "capturas": {},
                    }
                run_state["resultados"].append(res_v)
                run_state["completadas"] = len(run_state["resultados"])

        run_state["actual"] = None
        run_state["estado"] = "completado"
        run_state["fin_ts"] = time.time()
    except Exception as exc:
        run_state["estado"] = "error"
        run_state["error"] = str(exc)
        run_state["fin_ts"] = time.time()


# ---------------------------------------------------------------------------
# Endpoints FastAPI
# ---------------------------------------------------------------------------

@router.get("/config")
def obtener_configuracion_sandbox(usuario_id: str = ""):
    cvs_mongo, presets = _listar_todos_cvs_disponibles(usuario_id)
    cvs_ui: List[Dict[str, Any]] = []
    for c in cvs_mongo:
        d = c.get("datos") or {}
        cvs_ui.append({
            "id": str(c.get("id") or ""),
            "nombre": c.get("nombre") or "Mi CV",
            "profesion": c.get("profesion") or d.get("profesionTitulo") or "",
            "origen": "mongodb",
            "principal": bool(c.get("principal")),
            "datos": d,
        })
    for p in presets:
        cvs_ui.append({
            "id": p["id"],
            "nombre": p["nombre"],
            "profesion": p["profesion"],
            "origen": "preset",
            "principal": bool(p.get("principal")),
            "datos": p["datos"],
        })

    from deepseek_client import MODELOS_DEEPSEEK_DISPONIBLES
    modelos_disponibles: List[str] = list(MODELOS_DEEPSEEK_DISPONIBLES)

    return {
        "ok": True,
        "vacantes": VACANTES_SANDBOX,
        "cvs_disponibles": cvs_ui,
        "modelos_disponibles": modelos_disponibles,
    }


@router.get("/portal/vacante/{vacante_id}", response_class=HTMLResponse)
def ver_pagina_vacante_sandbox(vacante_id: str):
    vac = _VACANTES_MAP.get(vacante_id)
    if not vac:
        raise HTTPException(status_code=404, detail="Vacante de prueba no encontrada.")
    return HTMLResponse(content=_render_vacante_html(vac))


@router.post("/portal/vacante/{vacante_id}/submit", response_class=HTMLResponse)
async def recibir_envio_vacante_sandbox(vacante_id: str, request: Request):
    vac = _VACANTES_MAP.get(vacante_id)
    if not vac:
        raise HTTPException(status_code=404, detail="Vacante de prueba no encontrada.")

    form = await request.form()
    campos_enviados: Dict[str, Any] = {}
    pdf_meta: Dict[str, Any] = {"filename": "", "bytes": 0, "content_type": ""}

    for k, val in form.multi_items():
        if hasattr(val, "read"):
            raw_bytes = await val.read()
            pdf_meta = {
                "filename": getattr(val, "filename", "") or "cv.pdf",
                "bytes": len(raw_bytes),
                "content_type": getattr(val, "content_type", "") or "application/pdf",
            }
        else:
            campos_enviados[k] = val

    sub_id = f"SBX-{vacante_id.upper()}-{uuid.uuid4().hex[:8].upper()}"
    registro = {
        "submission_id": sub_id,
        "vacante_id": vacante_id,
        "titulo": vac["titulo"],
        "empresa": vac["empresa"],
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "campos": campos_enviados,
        "cv_pdf": pdf_meta,
    }
    _SUBMISSIONS[sub_id] = registro
    if len(_SUBMISSIONS) > 120:
        oldest_key = next(iter(_SUBMISSIONS))
        _SUBMISSIONS.pop(oldest_key, None)

    esc = html_lib.escape
    filas = "".join(
        f"<tr><th>{esc(k)}</th><td>{esc(str(v))}</td></tr>"
        for k, v in campos_enviados.items()
    )
    html_ok = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8" />
<title>Postulación recibida · {esc(sub_id)}</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #ecfdf5; color: #064e3b; padding: 32px 16px; }}
  .box {{ max-width: 720px; margin: 0 auto; background: #fff; border: 1px solid #6ee7b7; border-radius: 12px; padding: 26px; }}
  h1 {{ margin: 0 0 8px 0; font-size: 22px; color: #047857; }}
  .id {{ display: inline-block; background: #d1fae5; color: #065f46; padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; margin-bottom: 14px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 12px; font-size: 13px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #e2e8f0; vertical-align: top; }}
  th {{ width: 32%; color: #334155; }}
</style></head><body>
  <div class="box">
    <div id="sandboxSubmissionId" data-submission-id="{esc(sub_id)}" class="id">Confirmación {esc(sub_id)}</div>
    <h1>¡Postulación recibida exitosamente!</h1>
    <p><strong>Vacante:</strong> {esc(vac['titulo'])} — {esc(vac['empresa'])}</p>
    <p><strong>CV Adjunto:</strong> {esc(pdf_meta['filename'])} ({pdf_meta['bytes']} bytes)</p>
    <table>{filas}</table>
  </div>
</body></html>"""
    return HTMLResponse(content=html_ok)


@router.get("/submission/{submission_id}")
def consultar_submission_sandbox(submission_id: str):
    reg = _SUBMISSIONS.get(submission_id)
    if not reg:
        raise HTTPException(status_code=404, detail="Envío no encontrado.")
    return reg


@router.post("/ejecutar")
async def iniciar_ejecucion_pruebas_ia(req: EjecutarPruebasIARequest, request: Request):
    run_id = f"run_{uuid.uuid4().hex[:10]}"
    base_url = str(request.base_url).rstrip("/")
    # Cuando Uvicorn corre local, preferir 127.0.0.1 para acceso directo sin proxys externos
    if "localhost" not in base_url and "127.0.0.1" not in base_url:
        base_url = "http://127.0.0.1:8000"

    total = len(req.escenarios) if req.escenarios else len(VACANTES_SANDBOX)
    _RUNS[run_id] = {
        "run_id": run_id,
        "estado": "ejecutando",
        "cancelado": False,
        "inicio_ts": time.time(),
        "total": total,
        "completadas": 0,
        "actual": None,
        "resultados": [],
    }
    task = asyncio.create_task(_ejecutar_lote_sandbox(run_id, base_url, req))
    _RUN_TASKS[run_id] = task
    return {"ok": True, "run_id": run_id, "total": total}


@router.get("/estado/{run_id}")
def obtener_estado_ejecucion_sandbox(run_id: str):
    run = _RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Ejecución no encontrada.")
    return run


@router.post("/cancelar/{run_id}")
def cancelar_ejecucion_sandbox(run_id: str):
    run = _RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Ejecución no encontrada.")
    run["cancelado"] = True
    return {"ok": True, "run_id": run_id, "estado": "cancelando"}


@router.get("/captura/{filename}")
def obtener_captura_sandbox(filename: str):
    safe_name = os.path.basename(filename or "")
    if not safe_name or not safe_name.endswith(".png"):
        raise HTTPException(status_code=400, detail="Nombre de captura inválido.")
    ruta = os.path.abspath(os.path.join(SANDBOX_SHOTS_DIR, safe_name))
    if not ruta.startswith(os.path.abspath(SANDBOX_SHOTS_DIR)) or not os.path.isfile(ruta):
        raise HTTPException(status_code=404, detail="Captura no encontrada.")
    return FileResponse(ruta, media_type="image/png")
