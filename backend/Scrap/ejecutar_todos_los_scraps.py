#!/usr/bin/env python3
"""
Orquestador Central de Scrapers de Empleo RD
===========================================
Ejecuta los scrapers oficiales de portales de empleo de República Dominicana y remotos
elegibles desde RD:
  1. TrabajosDiarios (Scrap_TrabajosDiarios.py)
  2. Tu Empleo RD (Scrap_TuEmpleoRD.py)
  3. Empléate Ya / RD Trabaja - Ministerio de Trabajo RD (Scrap_EmpleateYa.py)
  4. Chiripas RD (Scrap_Chiripas.py)
  5. Computrabajo RD (Scrap_Computrabajo.py)
  6. Aldaba RD, Buscojobs RD, VacantesRD, Corotos
  7. RemoteJobs.lat, WeRemoto, Remotos Web, Remotos API, RemoteJobify
  8. Enlace Laboral RD, TalentosRD, Empleos.Net, Los Clasificados RD,
     TopTrabajos RD, Curriculum.do, Kickstart Remote, Aworkado,
     Wellfound, ReLomote y AshbyHQ (ver PORTALES para la lista completa)

Garantiza por defecto que:
  - Se extraen vacantes de TODAS las áreas y categorías laborales.
  - La antigüedad máxima de publicación es de 1 MES (30 días).
  - Los campos estándar de correlación (sueldo, empresa, ubicación, horario, teléfono/ws, distancia)
    estén normalizados con el mismo formato en todos los resultados.
  - Opcionalmente indexa los resultados recopilados en Qdrant.
"""

import os
import sys
import time
import json
import argparse
import subprocess
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional

SCRAP_DIR = os.path.abspath(os.path.dirname(__file__))
BASE_DIR = os.path.abspath(os.path.join(SCRAP_DIR, ".."))
PYTHON_BIN = sys.executable

class Colors:
    HEADER = '\033[95m'
    CYAN = '\033[96m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    RED = '\033[91m'
    BOLD = '\033[1m'
    DIM = '\033[2m'
    RESET = '\033[0m'

def log_info(msg: str):
    print(f"{Colors.CYAN}ℹ [ORQUESTADOR]{Colors.RESET} {msg}")

def log_success(msg: str):
    print(f"{Colors.GREEN}✔ [ÉXITO]{Colors.RESET} {msg}")

def log_warning(msg: str):
    print(f"{Colors.YELLOW}⚠ [ALERTA]{Colors.RESET} {msg}")

def log_error(msg: str):
    print(f"{Colors.RED}✖ [ERROR]{Colors.RESET} {msg}")

PORTALES = {
    "trabajosdiarios": {
        "nombre": "TrabajosDiarios RD",
        "script": os.path.join(SCRAP_DIR, "Scrap_TrabajosDiarios.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_trabajosdiarios.json"),
        "paginas_default": 35
    },
    "tuempleord": {
        "nombre": "Tu Empleo RD",
        "script": os.path.join(SCRAP_DIR, "Scrap_TuEmpleoRD.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_tuempleord.json"),
        "paginas_default": 5
    },
    "empleateya": {
        "nombre": "Empléate Ya (Ministerio de Trabajo RD)",
        "script": os.path.join(SCRAP_DIR, "Scrap_EmpleateYa.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_empleateya.json"),
        "paginas_default": 10
    },
    "chiripas": {
        "nombre": "Chiripas RD",
        "script": os.path.join(SCRAP_DIR, "Scrap_Chiripas.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_chiripas.json"),
        "paginas_default": 20
    },
    "computrabajo": {
        "nombre": "Computrabajo RD",
        "script": os.path.join(SCRAP_DIR, "Scrap_Computrabajo.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_computrabajo.json"),
        "paginas_default": 15
    },
    "aldaba": {
        "nombre": "Aldaba RD",
        "script": os.path.join(SCRAP_DIR, "Scrap_Aldaba.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_aldaba.json"),
        "paginas_default": 30
    },
    "buscojobs": {
        "nombre": "Buscojobs RD",
        "script": os.path.join(SCRAP_DIR, "Scrap_Buscojobs.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_buscojobs.json"),
        "paginas_default": 10
    },
    "vacantesrd": {
        "nombre": "VacantesRD",
        "script": os.path.join(SCRAP_DIR, "Scrap_VacantesRD.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_vacantesrd.json"),
        "paginas_default": 10
    },
    "corotos": {
        "nombre": "Corotos RD",
        "script": os.path.join(SCRAP_DIR, "Scrap_Corotos.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_corotos.json"),
        "paginas_default": 6
    },
    "remotejobslat": {
        "nombre": "RemoteJobs.lat (RD / LATAM)",
        "script": os.path.join(SCRAP_DIR, "Scrap_RemoteJobsLat.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_remotejobslat.json"),
        "paginas_default": 4
    },
    "weremoto": {
        "nombre": "WeRemoto (LATAM / EE. UU.)",
        "script": os.path.join(SCRAP_DIR, "Scrap_WeRemoto.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_weremoto.json"),
        "paginas_default": 4
    },
    "remotosweb": {
        "nombre": "Remotos Web (DailyRemote / RemotoJob)",
        "script": os.path.join(SCRAP_DIR, "Scrap_RemotosWeb.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_remotos_web.json"),
        "paginas_default": 3
    },
    "remotosapi": {
        "nombre": "Remotos API (Himalayas / GetOnBrd / Jobicy / WWR / Remotive / RemoteOK / ATS)",
        "script": os.path.join(SCRAP_DIR, "Scrap_RemotosAPI.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_remotos_api.json"),
        "paginas_default": 3
    },
    "remotejobify": {
        "nombre": "RemoteJobify (RD / LATAM / Worldwide)",
        "script": os.path.join(SCRAP_DIR, "Scrap_RemoteJobify.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_remotejobify.json"),
        "paginas_default": 30
    },
    "enlaceaboral": {
        "nombre": "Enlace Laboral RD (Supabase REST)",
        "script": os.path.join(SCRAP_DIR, "Scrap_EnlaceLaboral.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_enlaceaboral.json"),
        "paginas_default": 4
    },
    "talentosrd": {
        "nombre": "TalentosRD (API REST pública)",
        "script": os.path.join(SCRAP_DIR, "Scrap_TalentosRD.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_talentosrd.json"),
        "paginas_default": 5
    },
    "empleosnet": {
        "nombre": "Empleos.Net RD",
        "script": os.path.join(SCRAP_DIR, "Scrap_EmpleosNet.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_empleosnet.json"),
        "paginas_default": 1
    },
    "losclasificadosrd": {
        "nombre": "Los Clasificados RD (WordPress REST)",
        "script": os.path.join(SCRAP_DIR, "Scrap_LosClasificadosRD.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_losclasificadosrd.json"),
        "paginas_default": 4
    },
    "toptrabajos": {
        "nombre": "TopTrabajos RD",
        "script": os.path.join(SCRAP_DIR, "Scrap_TopTrabajos.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_toptrabajos.json"),
        "paginas_default": 5
    },
    "curriculumdo": {
        "nombre": "Curriculum.do Empleos",
        "script": os.path.join(SCRAP_DIR, "Scrap_CurriculumDo.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_curriculumdo.json"),
        "paginas_default": 1
    },
    "kickstartremote": {
        "nombre": "Kickstart Remote (remotos elegibles RD)",
        "script": os.path.join(SCRAP_DIR, "Scrap_KickstartRemote.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_kickstartremote.json"),
        "paginas_default": 3
    },
    "aworkado": {
        "nombre": "Aworkado RD (remotos)",
        "script": os.path.join(SCRAP_DIR, "Scrap_Aworkado.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_aworkado.json"),
        "paginas_default": 5
    },
    "wellfound": {
        "nombre": "Wellfound (startups destacadas)",
        "script": os.path.join(SCRAP_DIR, "Scrap_Wellfound.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_wellfound.json"),
        "paginas_default": 1
    },
    "relomote": {
        "nombre": "ReLomote RD (tras reto Cloudflare)",
        "script": os.path.join(SCRAP_DIR, "Scrap_Relomote.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_relomote.json"),
        "paginas_default": 2
    },
    "ashby": {
        "nombre": "AshbyHQ API (Multi-Empresa RD / LATAM / Global)",
        "script": os.path.join(SCRAP_DIR, "Scrap_Ashby.py"),
        "json": os.path.join(SCRAP_DIR, "vacantes_ashby.json"),
        "paginas_default": 65
    }
}

def ejecutar_scraper(
    portal_key: str,
    dias: int = 30,
    paginas: Optional[int] = None,
    limite: Optional[int] = None,
    con_ai: bool = False,
    insertar_qdrant: bool = False,
    contacto_web: bool = False
) -> Dict[str, Any]:
    cfg = PORTALES[portal_key]
    script_path = cfg["script"]
    num_paginas = paginas or cfg["paginas_default"]

    cmd = [
        PYTHON_BIN, script_path,
        "-d", str(dias),
        "-p", str(num_paginas),
        "--provincia", "todas"
    ]

    if limite is not None and limite > 0:
        cmd.extend(["-l", str(limite)])

    if con_ai:
        cmd.append("--ai")
    else:
        cmd.append("--no-ai")

    if insertar_qdrant:
        cmd.append("--qdrant")
    else:
        cmd.append("--no-qdrant")

    if contacto_web:
        cmd.append("--contacto-web")
    else:
        cmd.append("--no-contacto-web")

    print(f"\n{Colors.BOLD}{Colors.HEADER}==================================================================={Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}▶ Iniciando extracción: {cfg['nombre']}{Colors.RESET}")
    print(f"  Filtro: Todas las áreas | Antigüedad máxima: {dias} días (1 mes)")
    print(f"  Comando: {' '.join(cmd)}")
    print(f"{Colors.BOLD}{Colors.HEADER}==================================================================={Colors.RESET}\n")

    t0 = time.time()
    res = subprocess.run(cmd)
    duracion = time.time() - t0

    total_vacantes = 0
    if os.path.exists(cfg["json"]):
        try:
            with open(cfg["json"], "r", encoding="utf-8") as f:
                data = json.load(f)
                vacs = data.get("vacantes", data if isinstance(data, list) else [])
                total_vacantes = len(vacs)
        except Exception:
            pass

    return {
        "portal": cfg["nombre"],
        "salida_json": cfg["json"],
        "status_code": res.returncode,
        "total_vacantes": total_vacantes,
        "duracion_segundos": round(duracion, 2)
    }

def ejecutar_localizador_ubicacion(
    archivos: List[str],
    limite: Optional[int] = None,
    model: str = "maternion/ling-3.0-tiny:8b"
) -> bool:
    """Ejecuta localizador_ubicacion.py para geolocalizar negocios en Google Maps."""
    if not archivos:
        return False
    script_localizador = os.path.join(SCRAP_DIR, "localizador_ubicacion.py")
    if not os.path.exists(script_localizador):
        log_warning(f"No se encontró el script de geolocalización: {script_localizador}")
        return False

    print(f"\n{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}📍 GEOLOCALIZACIÓN Y BÚSQUEDA DE NEGOCIOS EN GOOGLE MAPS           {Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    log_info(f"Geolocalizando vacantes para {len(archivos)} archivo(s) JSON generados...")

    cmd = [PYTHON_BIN, script_localizador] + archivos
    if limite is not None and limite > 0:
        cmd.extend(["-l", str(limite)])
    if model:
        cmd.extend(["-m", model])

    res = subprocess.run(cmd)
    return res.returncode == 0


def ejecutar_enriquecimiento_contactos(
    archivos: List[str],
    limite: Optional[int] = None
) -> bool:
    """Ejecuta enriquecedor_contacto.py de forma unificada compartiendo caché entre portales."""
    if not archivos:
        return False
    script_contacto = os.path.join(SCRAP_DIR, "enriquecedor_contacto.py")
    if not os.path.exists(script_contacto):
        log_warning(f"No se encontró el script de enriquecimiento de contactos: {script_contacto}")
        return False

    print(f"\n{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}📞 BÚSQUEDA WEB DE CORREOS Y TELÉFONOS DE EMPRESAS                 {Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    log_info(f"Enriqueciendo contactos faltantes en {len(archivos)} archivo(s) JSON...")

    cmd = [PYTHON_BIN, script_contacto] + archivos
    if limite is not None and limite > 0:
        cmd.extend(["-l", str(limite)])

    res = subprocess.run(cmd)
    return res.returncode == 0


def main():
    parser = argparse.ArgumentParser(description="Orquestador de Scrapers de Empleo en República Dominicana")
    parser.add_argument("--portales", nargs="+", default=list(PORTALES.keys()),
                        choices=list(PORTALES.keys()) + ["todos"],
                        help="Portales a procesar (default: todos)")
    parser.add_argument("-d", "--dias", type=int, default=30, help="Antigüedad máxima en días (default: 30 días / 1 mes)")
    parser.add_argument("-p", "--paginas", type=int, default=None, help="Sobrescribir número de páginas para todos los scrapers")
    parser.add_argument("-l", "--limite", type=int, default=None, help="Límite rápido de vacantes por portal para pruebas (ej: 5)")
    parser.add_argument("--ai", dest="ai", action="store_true", default=False, help="Activar normalización profunda y descripciones con IA (Ollama)")
    parser.add_argument("--no-ai", dest="ai", action="store_false", help="Desactivar normalización con IA")
    parser.add_argument("--localizar", dest="localizar", action="store_true", default=True, help="Geolocalizar negocios en Google Maps tras generar los JSONs (default: True)")
    parser.add_argument("--no-localizar", dest="localizar", action="store_false", help="Desactivar geolocalización con Google Maps")
    parser.add_argument("--contacto-web", dest="contacto_web", action="store_true", default=True, help="Buscar en la web correo y teléfono de las empresas cuando falten (default: True)")
    parser.add_argument("--no-contacto-web", dest="contacto_web", action="store_false", help="Desactivar búsqueda web de correo y teléfono")
    parser.add_argument("--qdrant", dest="qdrant", action="store_true", default=True, help="Insertar resultados en la BD vectorial Qdrant (default: True)")
    parser.add_argument("--no-qdrant", dest="qdrant", action="store_false", help="Desactivar inserción en Qdrant")
    parser.add_argument("--recreate", action="store_true", help="Recrear la colección de Qdrant desde cero")
    args = parser.parse_args()

    portales_a_ejecutar = list(PORTALES.keys()) if "todos" in args.portales else args.portales

    print(f"\n{Colors.BOLD}{Colors.GREEN}==================================================================={Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.GREEN}     💼 ORQUESTADOR DE VACANTES RD - TODAS LAS ÁREAS (MÁX 1 MES)   {Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.GREEN}==================================================================={Colors.RESET}")
    log_info(f"Portales seleccionados: {', '.join(portales_a_ejecutar)}")
    log_info(f"Filtro temporal estricto: Vacantes con máximo {args.dias} días de publicación (1 mes)")
    log_info(f"Cobertura sectorial: Todas las áreas y categorías laborales")
    log_info(f"Normalización de campos: Sueldo, Empresa, Ubicación, Distancia, Horario, Teléfono/WhatsApp")

    inicio_global = time.time()
    resumenes = []

    for p_key in portales_a_ejecutar:
        res = ejecutar_scraper(
            portal_key=p_key,
            dias=args.dias,
            paginas=args.paginas,
            limite=args.limite,
            con_ai=args.ai,
            insertar_qdrant=False,  # Se realiza inserción global unificada al final si corresponde
            contacto_web=False      # Se ejecuta de forma unificada tras crear los JSONs para compartir caché
        )
        resumenes.append(res)

    tiempo_total = time.time() - inicio_global

    # Resumen en tabla de la extracción
    print(f"\n{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}                     RESUMEN DE EXTRACCIÓN GLOBAL                  {Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    print(f"{'Portal':<38} | {'Vacantes':<10} | {'Tiempo (s)':<10} | {'Estado'}")
    print("-" * 75)
    total_acumulado = 0
    for r in resumenes:
        estado = f"{Colors.GREEN}Completado{Colors.RESET}" if r["status_code"] == 0 else f"{Colors.RED}Error ({r['status_code']}){Colors.RESET}"
        print(f"{r['portal']:<38} | {r['total_vacantes']:<10} | {r['duracion_segundos']:<10} | {estado}")
        total_acumulado += r["total_vacantes"]
    print("-" * 75)
    print(f"{'TOTAL VACANTES (< 30 DÍAS / 1 MES)':<38} | {Colors.BOLD}{total_acumulado:<10}{Colors.RESET} | {tiempo_total:.2f}s")
    print(f"{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}\n")

    archivos_json = [PORTALES[k]["json"] for k in portales_a_ejecutar if os.path.exists(PORTALES[k]["json"])]

    # Geolocalización en Google Maps con IA tras crear los JSONs
    if args.localizar and total_acumulado > 0 and archivos_json:
        ejecutar_localizador_ubicacion(archivos_json, limite=args.limite)

    # Búsqueda web unificada de correo y teléfono para vacantes con contactos faltantes
    if args.contacto_web and total_acumulado > 0 and archivos_json:
        ejecutar_enriquecimiento_contactos(archivos_json, limite=args.limite)

    # Inserción consolidada en Qdrant (con coordenadas GPS ya enriquecidas)
    if args.qdrant and total_acumulado > 0 and archivos_json:
        log_info("Iniciando indexación vectorial unificada en Qdrant...")
        try:
            sys.path.insert(0, os.path.join(SCRAP_DIR, "Insertar_datos_Qdrant"))
            from Qdrant_fill import insertar_vacantes_en_qdrant
            
            insertados = insertar_vacantes_en_qdrant(
                archivo_json=archivos_json,
                recreate=args.recreate
            )
            log_success(f"¡{insertados} vacantes de todas las áreas indexadas exitosamente en Qdrant!")
        except Exception as e:
            log_error(f"Error durante la inserción en Qdrant: {e}")

if __name__ == "__main__":
    main()
