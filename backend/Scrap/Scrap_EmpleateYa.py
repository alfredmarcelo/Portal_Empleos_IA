#!/usr/bin/env python3
"""
Scraper de Vacantes Recientes en Empléate Ya (Ministerio de Trabajo RD)
======================================================================
Este script extrae las ofertas de empleo recientes del portal oficial del
Ministerio de Trabajo de la República Dominicana:
https://empleateya.mt.gob.do/#/ (RD Trabaja - Empléate Ya)

Conecta directamente con la API REST oficial de Empléate Ya:
1. https://empleateya.mt.gob.do/api/conceptos/regionesFlat (Provincias y Municipios)
2. https://empleateya.mt.gob.do/api/conceptos/flat (Catálogo de jornadas, salarios, contratos)
3. https://empleateya.mt.gob.do/api/puestos (Listado paginado de vacantes)

Estructura los datos obtenidos en un formato JSON limpio y completo,
idéntico al de Scrap_TrabajosDiarios.py y Scrap_TuEmpleoRD.py.
Opcionalmente normaliza con IA (Ollama), busca ubicaciones exactas
e indexa directamente en la base de datos vectorial Qdrant.
"""

import sys
import os
import re
import html
import json
import time
import argparse
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple

try:
    from curl_cffi import requests
except ImportError:
    import requests

from bs4 import BeautifulSoup

try:
    from normalizador_ia import (
        NormalizadorIAVacantes,
        normalizar_sueldo_resumido,
        normalizar_empresa_resumida,
        normalizar_ubicacion_resumida,
        normalizar_horario_resumido,
        normalizar_telefono_resumido
    )
    from localizador_ubicacion import LocalizadorUbicacionIA
    from enriquecedor_contacto import (
        EnriquecedorContactoWeb,
        extraer_emails_validos,
        extraer_telefonos_validos
    )
except ImportError:
    from Scrap.normalizador_ia import (
        NormalizadorIAVacantes,
        normalizar_sueldo_resumido,
        normalizar_empresa_resumida,
        normalizar_ubicacion_resumida,
        normalizar_horario_resumido,
        normalizar_telefono_resumido
    )
    from Scrap.localizador_ubicacion import LocalizadorUbicacionIA
    from Scrap.enriquecedor_contacto import (
        EnriquecedorContactoWeb,
        extraer_emails_validos,
        extraer_telefonos_validos
    )

# Endpoints base de Empléate Ya
BASE_URL = "https://empleateya.mt.gob.do"
PORTAL_WEB_URL = "https://empleateya.mt.gob.do/#/empleo/buscar-empleo"
API_PUESTOS = "https://empleateya.mt.gob.do/api/puestos"
API_REGIONES_FLAT = "https://empleateya.mt.gob.do/api/conceptos/regionesFlat"
API_CONCEPTOS_FLAT = "https://empleateya.mt.gob.do/api/conceptos/flat"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    "Referer": "https://empleateya.mt.gob.do/",
    "Origin": "https://empleateya.mt.gob.do"
}

# Colores para consola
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
    print(f"{Colors.CYAN}ℹ [INFO]{Colors.RESET} {msg}")

def log_success(msg: str):
    print(f"{Colors.GREEN}✔ [ÉXITO]{Colors.RESET} {msg}")

def log_warning(msg: str):
    print(f"{Colors.YELLOW}⚠ [ALERTA]{Colors.RESET} {msg}")

def log_error(msg: str):
    print(f"{Colors.RED}✖ [ERROR]{Colors.RESET} {msg}")


def limpiar_texto(texto: Optional[str]) -> str:
    """Limpia etiquetas HTML, saltos de línea repetidos y caracteres HTML escapados."""
    if not texto:
        return ""
    texto = html.unescape(texto)
    if "<" in texto and ">" in texto:
        soup = BeautifulSoup(texto, "html.parser")
        texto = soup.get_text("\n")
    texto = re.sub(r'\r\n|\r|\n', '\n', texto)
    texto = re.sub(r'[ \t]+', ' ', texto)
    texto = re.sub(r'\n{3,}', '\n\n', texto)
    return texto.strip()


def extraer_telefonos_rd(texto: Optional[str]) -> List[str]:
    """
    Extrae números de teléfono y WhatsApp dominicanos válidos (809, 829, 849).
    """
    if not texto:
        return []

    patron = re.compile(r'(?:(?:\+?1[\s.-]?)?\(?(8[024]9)\)?[\s.-]?(\d{3})[\s.-]?(\d{4}))\b')
    encontrados = []
    vistos = set()

    for match in patron.finditer(texto):
        num = f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
        if num not in vistos:
            vistos.add(num)
            encontrados.append(num)

    return encontrados


def normalizar_slug_provincia(provincia: str) -> str:
    """Convierte el nombre de provincia o municipio a formato slug sin tildes."""
    p = provincia.lower().strip()
    p = p.replace("á", "a").replace("é", "e").replace("í", "i").replace("ó", "o").replace("ú", "u").replace("ñ", "n")
    slug = re.sub(r'[^a-z0-9]+', '-', p).strip('-')
    if slug.startswith("en-"):
        slug = slug[3:]
    return slug


# Mapeo de provincias RD para filtrado por nombre o slug
PROVINCIAS_RD_NOMBRES = {
    "azua": "Azua",
    "baoruco": "Bahoruco",
    "bahoruco": "Bahoruco",
    "barahona": "Barahona",
    "dajabon": "Dajabón",
    "distrito-nacional": "Distrito Nacional",
    "distrito nacional": "Distrito Nacional",
    "dn": "Distrito Nacional",
    "santo-domingo": "Santo Domingo",
    "santo domingo": "Santo Domingo",
    "santo-domingo-este": "Santo Domingo",
    "santo-domingo-oeste": "Santo Domingo",
    "santo-domingo-norte": "Santo Domingo",
    "duarte": "Duarte",
    "san-francisco-de-macoris": "Duarte",
    "el-seibo": "El Seibo",
    "elias-pina": "Elías Piña",
    "espaillat": "Espaillat",
    "moca": "Espaillat",
    "hato-mayor": "Hato Mayor",
    "hermanas-mirabal": "Hermanas Mirabal",
    "independencia": "Independencia",
    "la-altagracia": "La Altagracia",
    "punta-cana": "La Altagracia",
    "higuey": "La Altagracia",
    "la-romana": "La Romana",
    "la-vega": "La Vega",
    "maria-trinidad-sanchez": "María Trinidad Sánchez",
    "monsenor-nouel": "Monseñor Nouel",
    "bonao": "Monseñor Nouel",
    "monte-cristi": "Monte Cristi",
    "monte-plata": "Monte Plata",
    "pedernales": "Pedernales",
    "peravia": "Peravia",
    "bani": "Peravia",
    "puerto-plata": "Puerto Plata",
    "samana": "Samaná",
    "san-cristobal": "San Cristóbal",
    "san-jose-de-ocoa": "San José de Ocoa",
    "san-juan": "San Juan",
    "san-pedro-de-macoris": "San Pedro de Macorís",
    "sanchez-ramirez": "Sánchez Ramírez",
    "santiago": "Santiago",
    "santiago-rodriguez": "Santiago Rodríguez",
    "valverde": "Valverde"
}


# ==============================================================================
# Carga de Catálogos de Conceptos y Regiones
# ==============================================================================

class CatalogoEmpleateYa:
    """Maneja y cachea los catálogos oficiales de Empléate Ya."""

    def __init__(self):
        self.regiones: Dict[str, str] = {}
        self.conceptos: Dict[str, str] = {}
        self._cargado = False

    def cargar(self):
        """Descarga los diccionarios de regiones y conceptos de la API."""
        if self._cargado:
            return

        log_info("Obteniendo catálogos oficiales de regiones y conceptos de Empléate Ya...")

        # 1. Regiones (Provincias y Municipios)
        try:
            res_reg = requests.get(API_REGIONES_FLAT, headers=HEADERS, timeout=15)
            if res_reg.status_code == 200:
                self.regiones = res_reg.json()
                log_success(f"Catálogo de regiones cargado: {len(self.regiones)} entradas.")
            else:
                log_warning(f"Respuesta inesperada al obtener regiones: {res_reg.status_code}")
        except Exception as e:
            log_warning(f"No se pudo descargar catálogo de regiones ({e}). Usando fallback.")

        # 2. Conceptos (Jornadas, Salarios, Requisitos, Contratos)
        try:
            res_con = requests.get(API_CONCEPTOS_FLAT, headers=HEADERS, timeout=15)
            if res_con.status_code == 200:
                self.conceptos = res_con.json()
                log_success(f"Catálogo de conceptos cargado: {len(self.conceptos)} entradas.")
            else:
                log_warning(f"Respuesta inesperada al obtener conceptos: {res_con.status_code}")
        except Exception as e:
            log_warning(f"No se pudo descargar catálogo de conceptos ({e}). Usando fallback.")

        self._cargado = True

    def get_region(self, region_id: Any, default: str = "") -> str:
        if not region_id:
            return default
        return self.regiones.get(str(region_id), default)

    def get_concepto(self, concepto_id: Any, default: str = "") -> str:
        if not concepto_id:
            return default
        return self.conceptos.get(str(concepto_id), default)


# Instancia global del catálogo
CATALOGO = CatalogoEmpleateYa()


# ==============================================================================
# Parseo y Mapeo de Puestos a Formato Unificado
# ==============================================================================

def parsear_sueldo_numerico(salario_texto: str) -> Tuple[int, str]:
    """
    Convierte el rango salarial de Empléate Ya en un valor numérico y texto estandarizado.
    Ejemplos:
      'De RD$ 20,001.00 a RD$ 25,000.00' -> (22500, 'RD$ 20,000 - 25,000')
      'Mas de RD$ 45,000.00' -> (45000, 'RD$ 45,000+')
      'De RD$ 10,001.00 a RD$ 15,000.00' -> (12500, 'RD$ 10,000 - 15,000')
    """
    if not salario_texto or "convenir" in salario_texto.lower() or "no especificado" in salario_texto.lower():
        return 0, "A convenir"

    # Buscar dos números (rango)
    rangos = re.findall(r'RD\$?\s*([0-9,]+(?:\.[0-9]+)?)', salario_texto)
    if len(rangos) >= 2:
        try:
            n1 = float(rangos[0].replace(",", ""))
            n2 = float(rangos[1].replace(",", ""))
            promedio = int((n1 + n2) / 2)
            texto_formateado = f"RD$ {int(n1):,} - {int(n2):,}"
            return promedio, texto_formateado
        except Exception:
            pass

    if len(rangos) == 1:
        try:
            val = int(float(rangos[0].replace(",", "")))
            if "mas" in salario_texto.lower() or "más" in salario_texto.lower():
                return val, f"RD$ {val:,}+"
            return val, f"RD$ {val:,}"
        except Exception:
            pass

    return 0, "A convenir"


def parsear_puesto_a_vacante(puesto_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Convierte un objeto de puesto de Empléate Ya en la estructura unificada de vacante
    del Portal de Empleos IA.
    """
    p = puesto_data.get("puesto", puesto_data)
    id_puesto = str(p.get("id", ""))
    titulo_raw = limpiar_texto(p.get("titulo") or "Puesto no especificado")
    titulo = " ".join(w.capitalize() for w in titulo_raw.split()) if titulo_raw.isupper() else titulo_raw

    # 1. Ubicación (Provincia y Municipio)
    id_prov = p.get("idProvincia")
    id_mun = p.get("idMunicipio")
    nombre_provincia = CATALOGO.get_region(id_prov, "República Dominicana")
    nombre_municipio = CATALOGO.get_region(id_mun, "")

    if nombre_municipio and nombre_provincia and nombre_municipio.lower() != nombre_provincia.lower():
        ubicacion_completa = f"{nombre_municipio}, {nombre_provincia}"
    elif nombre_provincia:
        ubicacion_completa = nombre_provincia
    else:
        ubicacion_completa = "República Dominicana"

    # 2. Modalidad
    desc_lower = (p.get("descripcion") or "").lower()
    if "remoto" in desc_lower or "teletrabajo" in desc_lower:
        modalidad = "Remoto"
    elif "hibrido" in desc_lower or "híbrido" in desc_lower:
        modalidad = "Híbrido"
    else:
        modalidad = "Presencial"

    # 3. Jornada y Horario
    jornada_desc = CATALOGO.get_concepto(p.get("tipoJornada"), "")
    horario_desc = CATALOGO.get_concepto(p.get("disponibilidadHorario"), "")

    if jornada_desc and horario_desc and jornada_desc.lower() != horario_desc.lower():
        horario = f"{jornada_desc} ({horario_desc})"
    elif jornada_desc:
        horario = jornada_desc
    elif horario_desc:
        horario = horario_desc
    else:
        horario = "Tiempo Completo"

    # 4. Salario
    salario_raw = CATALOGO.get_concepto(p.get("salarioOfrecido"), "A convenir")
    periodo_cobro = CATALOGO.get_concepto(p.get("periodoCobro"), "")
    sueldo_num, salario_mostrado = parsear_sueldo_numerico(salario_raw)

    if salario_mostrado != "A convenir" and periodo_cobro:
        salario_mostrado = f"{salario_mostrado} ({periodo_cobro.lower()})"

    # 5. Empresa
    # En Empléate Ya el Ministerio de Trabajo es el intermediario oficial.
    # Si la vacante es de tipo 334 ("Confidencial") o el nombre no se expone públicamente:
    empresa = "Ministerio de Trabajo (Empléate Ya)"
    actividad_econ = CATALOGO.get_concepto(p.get("actividadEconomica"), "")
    if p.get("tipoPuesto") == 334:
        empresa = f"Empresa Confidencial ({actividad_econ})" if actividad_econ else "Empresa Confidencial"

    # 6. Requisitos y competencias
    requisitos: List[str] = []

    req_gen = limpiar_texto(p.get("requisitosGenerales") or "")
    if req_gen:
        # Dividir por líneas o comas si es una lista
        partes = [pt.strip() for pt in re.split(r'[\n,;•\-]+', req_gen) if pt.strip()]
        requisitos.extend(partes)

    nivel_acad = CATALOGO.get_concepto(p.get("nivelAcademico"))
    if nivel_acad:
        requisitos.append(f"Nivel Académico: {nivel_acad}")

    if p.get("conocimientoInformatica"):
        tipo_info = CATALOGO.get_concepto(p.get("tipoConocimientoInformatico"), "")
        grado_info = CATALOGO.get_concepto(p.get("gradoConocimientoInform"), "")
        detalle_info = f" ({tipo_info} - Grado {grado_info})".strip(" -") if (tipo_info or grado_info) else ""
        requisitos.append(f"Conocimientos de informática{detalle_info}")

    req_act = CATALOGO.get_concepto(p.get("requisitosActitudinales"))
    if req_act:
        requisitos.append(f"Competencias actitudinales: {req_act}")

    form_comp = limpiar_texto(p.get("formacionComplementaria") or "")
    if form_comp:
        requisitos.append(f"Formación complementaria: {form_comp}")

    if p.get("poseeLicenciaConducir"):
        tipo_lic = CATALOGO.get_concepto(p.get("tipoLicenciaConducir"), "")
        requisitos.append(f"Licencia de conducir requerida{' (Tipo ' + tipo_lic + ')' if tipo_lic else ''}")

    if p.get("vehiculoPropio"):
        requisitos.append("Disponibilidad de vehículo propio")

    if p.get("viajarAlInterior"):
        requisitos.append("Disponibilidad para viajar al interior del país")

    if p.get("viajarAlExtranjero"):
        requisitos.append("Disponibilidad para viajar al extranjero")

    idiomas = p.get("idiomasRequeridos") or []
    if isinstance(idiomas, list) and idiomas:
        for idm in idiomas:
            if isinstance(idm, dict):
                nom_idm = CATALOGO.get_concepto(idm.get("idIdioma"), "Idioma requerido")
                requisitos.append(nom_idm)
            elif isinstance(idm, str) and idm.strip():
                requisitos.append(idm.strip())

    if not requisitos:
        requisitos.append("Experiencia previa o formación acorde al puesto de trabajo")

    # 7. Beneficios
    beneficios: List[str] = [
        "Beneficios de ley (Seguro Familiar de Salud, TSS, vacaciones y regalía pascual)"
    ]
    ben_gen = limpiar_texto(p.get("beneficiosGenerales") or "")
    if ben_gen:
        beneficios.append(ben_gen)
    if p.get("incluyeAlmuerzo"):
        beneficios.append("Almuerzo provisto por la empresa")
    if p.get("incluyeEstipendioAdicionalAlmuerzo"):
        beneficios.append("Estipendio adicional para almuerzo")
    if p.get("incluyeEstipendioAdicionalTransporte") or p.get("facilidadesTransporte"):
        beneficios.append("Facilidades o estipendio de transporte")

    # 8. Contactos (priorizar campos directos de la API si existen, luego descripción y requisitos)
    desc_texto = limpiar_texto(p.get("descripcion") or "")
    campos_extra_contacto = " ".join(
        str(p.get(k) or "") for k in ("correo", "email", "correoContacto", "telefono", "telefonoContacto", "whatsapp", "celular")
    )
    texto_busqueda_contacto = f"{campos_extra_contacto} {desc_texto} {req_gen}"
    telefonos = extraer_telefonos_validos(texto_busqueda_contacto)
    telefono = telefonos[0] if telefonos else "Sin teléfono"

    emails = extraer_emails_validos(texto_busqueda_contacto)
    email = emails[0] if emails else "No especificado (Aplicación en portal)"

    # 9. Sexo
    sexo_val = CATALOGO.get_concepto(p.get("sexo"), "Indistinto")
    if not sexo_val or sexo_val.lower() in ["indiferente", "no especificado"]:
        sexo_val = "Indistinto"

    # 10. Fecha de publicación
    fecha_pub_str = p.get("fechaPublicacion")
    fecha_dt = None
    if fecha_pub_str:
        try:
            fecha_dt = datetime.fromisoformat(fecha_pub_str)
        except Exception:
            fecha_dt = datetime.now()
    else:
        fecha_dt = datetime.now()

    fecha_publicacion = fecha_dt.strftime("%Y-%m-%d")

    # 11. Descripción detallada y estructurada
    partes_desc = []
    if desc_texto:
        partes_desc.append(desc_texto)
    if actividad_econ:
        partes_desc.append(f"Actividad económica del sector: {actividad_econ}.")
    if jornada_desc:
        partes_desc.append(f"Modalidad de jornada: {jornada_desc}.")
    if salario_mostrado != "A convenir":
        partes_desc.append(f"Compensación: {salario_mostrado}.")
    partes_desc.append(f"Para postularte ingresa a Empléate Ya (Ministerio de Trabajo RD) con el identificador #{id_puesto}.")

    descripcion_completa = "\n\n".join(partes_desc)

    # 12. Palabras clave
    palabras_clave = [titulo]
    if nombre_provincia:
        palabras_clave.append(nombre_provincia)
    if nombre_municipio:
        palabras_clave.append(nombre_municipio)
    if actividad_econ:
        palabras_clave.append(actividad_econ)
    palabras_clave.append("Ministerio de Trabajo RD")

    # 13. URL de oferta
    url_oferta = f"{PORTAL_WEB_URL}?id={id_puesto}"

    # 14. Normalización preliminar compacta de los 6 campos estándar
    sueldo_norm = normalizar_sueldo_resumido(salario_mostrado, num=sueldo_num)
    empresa_norm = normalizar_empresa_resumida(empresa, puesto=titulo)
    ubicacion_norm = normalizar_ubicacion_resumida(ubicacion_completa, ciudad_raw=nombre_municipio)
    horario_norm = normalizar_horario_resumido(horario)
    telefono_norm = normalizar_telefono_resumido(telefono)

    return {
        "id_oferta": id_puesto,
        "puesto": titulo,
        "empresa": empresa,
        "ubicacion": ubicacion_completa,
        "provincia": nombre_provincia or "República Dominicana",
        "ciudad": nombre_municipio or nombre_provincia or "Santo Domingo",
        "pais": "República Dominicana",
        "modalidad": modalidad,
        "horario": horario,
        "salario_mostrado": salario_mostrado,
        "sueldo": sueldo_num,
        "sexo": sexo_val,
        "telefono": telefono,
        "email": email,
        "requisitos": requisitos,
        "beneficios": beneficios,
        "palabras_clave": palabras_clave,
        "descripcion": descripcion_completa,
        "fecha_publicacion": fecha_publicacion,
        "url_oferta": url_oferta,
        "portal": "Empléate Ya (Ministerio de Trabajo RD)",
        "formato_sueldo": sueldo_norm,
        "formato_empresa": empresa_norm,
        "formato_ubicacion": ubicacion_norm,
        "formato_horario": horario_norm,
        "formato_telefono": telefono_norm,
        "formato_distancia": "No calculada",
        "normalizado_con_ia": False
    }


# ==============================================================================
# Flujo Principal de Scraping
# ==============================================================================

def scrape_vacantes_empleateya(
    max_paginas: int = 10,
    page_size: int = 50,
    dias_max: int = 30,
    provincia: Optional[str] = "todas",
    limite: int = 20000
) -> List[Dict[str, Any]]:
    """
    Descarga y parsea las vacantes desde la API oficial de Empléate Ya.
    Aplica filtros de antigüedad temporal y provincia.
    """
    CATALOGO.cargar()

    todas_vacantes: List[Dict[str, Any]] = []
    ids_registrados = set()

    fecha_referencia = datetime.now()
    fecha_limite = fecha_referencia - timedelta(days=dias_max)

    # Normalizar provincia a buscar
    filtro_prov_nombre = None
    if provincia and provincia.lower() not in ["todas", "all", "nacional", "rd", "todo"]:
        slug = normalizar_slug_provincia(provincia)
        filtro_prov_nombre = PROVINCIAS_RD_NOMBRES.get(slug, provincia.strip().title())

    log_info(f"Conectando a {API_PUESTOS}...")
    log_info(f"Ámbito territorial y funcional: {'Toda República Dominicana (Todas las provincias y todas las áreas económicas)' if not filtro_prov_nombre else filtro_prov_nombre + ' (Todas las áreas)'}")
    log_info(f"Parámetros: páginas_máx={max_paginas}, pageSize={page_size}, límite_antigüedad={dias_max} días / 1 mes (desde {fecha_limite.strftime('%Y-%m-%d')})")

    fin_por_antiguedad = False

    for pagina in range(1, max_paginas + 1):
        if fin_por_antiguedad or (limite > 0 and len(todas_vacantes) >= limite):
            break

        url_pagina = f"{API_PUESTOS}?pageIndex={pagina}&pageSize={page_size}"
        print(f"\n{Colors.CYAN}--- Pág {pagina}/{max_paginas} de Empléate Ya ---{Colors.RESET}")

        try:
            res = requests.get(url_pagina, headers=HEADERS, timeout=20)
            if res.status_code != 200:
                log_error(f"Error HTTP {res.status_code} al consultar {url_pagina}")
                break

            data = res.json()
            items = data.get("data", [])
            total_disponibles = data.get("rowCount", len(items))

            if not items:
                log_info("No se recibieron más vacantes en la página actual.")
                break

            nuevas_en_pagina = 0
            viejas_en_pagina = 0

            for it in items:
                puesto_obj = it.get("puesto", it)
                id_oferta = str(puesto_obj.get("id"))

                if id_oferta in ids_registrados:
                    continue

                # Validar fecha de publicación
                fecha_pub_str = puesto_obj.get("fechaPublicacion")
                if fecha_pub_str:
                    try:
                        dt = datetime.fromisoformat(fecha_pub_str)
                        if dt < fecha_limite:
                            viejas_en_pagina += 1
                            continue
                    except Exception:
                        pass

                # Parsear y mapear
                vacante = parsear_puesto_a_vacante(it)

                # Filtrar por provincia si se especificó
                if filtro_prov_nombre:
                    prov_vac = vacante.get("provincia", "").lower()
                    ub_vac = vacante.get("ubicacion", "").lower()
                    filtro_low = filtro_prov_nombre.lower()
                    if filtro_low not in prov_vac and filtro_low not in ub_vac:
                        continue

                ids_registrados.add(id_oferta)
                todas_vacantes.append(vacante)
                nuevas_en_pagina += 1

                if limite > 0 and len(todas_vacantes) >= limite:
                    log_info(f"Límite alcanzado de {limite} vacantes.")
                    break

            log_success(f"  Pág {pagina}: {nuevas_en_pagina} vacantes extraídas. Total acumulado: {len(todas_vacantes)} (de {total_disponibles} activas)")

            if nuevas_en_pagina == 0 and viejas_en_pagina > 0:
                fin_por_antiguedad = True
                log_info(f"Se alcanzó la fecha límite ({fecha_limite.strftime('%Y-%m-%d')}). Finalizando escaneo.")
                break

            page_count = data.get("pageCount", 1)
            if pagina >= page_count:
                break

            time.sleep(0.3)

        except Exception as e:
            log_error(f"Excepción al descargar página {pagina}: {e}")
            break

    return todas_vacantes


# ==============================================================================
# CLI Entrypoint
# ==============================================================================

def main():
    parser = argparse.ArgumentParser(description="Scraper de vacantes recientes en Empléate Ya (Ministerio de Trabajo RD)")
    parser.add_argument("-p", "--paginas", type=int, default=10, help="Número máximo de páginas a escanear para cubrir hasta 1 mes (default: 10)")
    parser.add_argument("-l", "--limite", type=int, default=20000, help="Límite máximo de vacantes a extraer (default: 20000, use 0 para ilimitadas)")
    parser.add_argument("-d", "--dias", type=int, default=30, help="Antigüedad máxima en días (default: 30 días / 1 mes)")
    parser.add_argument("--page-size", type=int, default=50, help="Tamaño de página a consultar en la API (default: 50)")
    parser.add_argument("--provincia", type=str, default="todas", help="Provincia a buscar (default: 'todas' para toda República Dominicana y todas las áreas)")
    parser.add_argument("-o", "--output", type=str, default=None, help="Ruta del archivo JSON de salida")
    parser.add_argument("--qdrant", action="store_true", default=True, help="Insertar automáticamente en Qdrant (default: True)")
    parser.add_argument("--no-qdrant", dest="qdrant", action="store_false", help="Desactivar inserción en Qdrant")
    parser.add_argument("--recreate", action="store_true", help="Recrear la colección en Qdrant antes de insertar")
    parser.add_argument("--ai", dest="ai", action="store_true", default=True, help="Normalizar datos y generar descripciones con IA (default: True)")
    parser.add_argument("--no-ai", dest="ai", action="store_false", help="Desactivar normalización con IA")
    parser.add_argument("--ubicacion-exacta", dest="ubicacion_exacta", action="store_true", default=False, help="Buscar ubicación exacta y coordenadas GPS con IA (default: False)")
    parser.add_argument("--no-ubicacion-exacta", dest="ubicacion_exacta", action="store_false", help="Desactivar búsqueda de ubicación exacta")
    parser.add_argument("--contacto-web", dest="contacto_web", action="store_true", default=True, help="Buscar correo y teléfono de las empresas en la web si faltan (default: True)")
    parser.add_argument("--no-contacto-web", dest="contacto_web", action="store_false", help="Desactivar búsqueda web de correo y teléfono")
    parser.add_argument("--ai-model", type=str, default="maternion/ling-3.0-tiny:8b", help="Modelo de Ollama para normalización (default: maternion/ling-3.0-tiny:8b)")
    parser.add_argument("--ai-host", type=str, default="http://localhost:11434", help="Host de Ollama (default: http://localhost:11434)")
    args = parser.parse_args()

    if not args.output:
        default_dir = os.path.dirname(__file__)
        if args.provincia in ["todas", "all", "nacional", "rd"]:
            args.output = os.path.join(default_dir, "vacantes_empleateya.json")
        else:
            slug = normalizar_slug_provincia(args.provincia).replace("-", "_")
            args.output = os.path.join(default_dir, f"vacantes_empleateya_{slug}.json")

    print(f"\n{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}  💼 SCRAPER DE VACANTES - EMPLÉATE YA (MINISTERIO DE TRABAJO RD)   {Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}\n")

    log_info(f"Iniciando escaneo de hasta {args.paginas} página(s) ({args.page_size} por página)...")
    log_info(f"Filtro temporal: Últimos {args.dias} días")
    log_info(f"Provincia objetivo: {args.provincia}")

    inicio = time.time()
    vacantes = scrape_vacantes_empleateya(
        max_paginas=args.paginas,
        page_size=args.page_size,
        dias_max=args.dias,
        provincia=args.provincia,
        limite=args.limite
    )

    tiempo_scraping = time.time() - inicio
    log_success(f"Fase de extracción completada: {len(vacantes)} vacantes obtenidas en {tiempo_scraping:.2f}s")

    # 1. Normalización con IA y generación de descripción profesional
    if args.ai and vacantes:
        normalizador = NormalizadorIAVacantes(host=args.ai_host, preferred_model=args.ai_model)
        vacantes = normalizador.normalizar_lote(vacantes)

    # 2. Búsqueda de ubicación exacta y geocodificación
    if args.ubicacion_exacta and vacantes:
        localizador = LocalizadorUbicacionIA(host=args.ai_host, model=args.ai_model)
        vacantes = localizador.localizar_lote(vacantes)

    # 3. Enriquecimiento web de correos y teléfonos faltantes
    if args.contacto_web and vacantes:
        enriquecedor = EnriquecedorContactoWeb()
        vacantes = enriquecedor.enriquecer_lote(vacantes)

    tiempo_total = time.time() - inicio
    fecha_hoy = datetime.now()

    resultado = {
        "metadata": {
            "portal": "Empléate Ya (Ministerio de Trabajo República Dominicana)",
            "url_origen": BASE_URL,
            "provincia_busqueda": args.provincia,
            "fecha_extraccion": fecha_hoy.isoformat(),
            "antiguedad_maxima_dias": args.dias,
            "fecha_corte_limite": (fecha_hoy - timedelta(days=args.dias)).strftime('%Y-%m-%d'),
            "paginas_escaneadas": args.paginas,
            "total_vacantes": len(vacantes),
            "normalizado_con_ia": bool(args.ai),
            "modelo_ia": args.ai_model if args.ai else None,
            "geolocalizado_con_ia": bool(args.ubicacion_exacta),
            "fecha_geolocalizacion": fecha_hoy.isoformat() if args.ubicacion_exacta else None,
            "tiempo_segundos": round(tiempo_total, 2)
        },
        "vacantes": vacantes
    }

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(resultado, f, ensure_ascii=False, indent=2)

    print(f"\n{Colors.BOLD}{Colors.GREEN}======================= RESUMEN DE EXTRACCIÓN ======================={Colors.RESET}")
    log_success(f"Total de vacantes estructuradas: {Colors.BOLD}{len(vacantes)}{Colors.RESET}")
    log_success(f"Tiempo de ejecución: {tiempo_total:.2f} segundos")
    log_success(f"Archivo guardado en: {Colors.BOLD}{args.output}{Colors.RESET}")

    # Inserción en Qdrant usando Qdrant_fill
    if args.qdrant and vacantes:
        print(f"\n{Colors.BOLD}{Colors.HEADER}-------------------------------------------------------------------{Colors.RESET}")
        log_info("Iniciando inserción automática en Qdrant mediante Qdrant_fill...")
        try:
            script_qdrant = os.path.abspath(os.path.join(os.path.dirname(__file__), "../Scrap/Insertar_datos_Qdrant"))
            if script_qdrant not in sys.path:
                sys.path.insert(0, script_qdrant)

            from Qdrant_fill import insertar_vacantes_en_qdrant
            total_insertados = insertar_vacantes_en_qdrant(archivo_json=args.output, recreate=args.recreate)
            log_success(f"¡{total_insertados} vacantes indexadas en Qdrant exitosamente!")
        except Exception as e:
            log_error(f"No se pudo completar la inserción en Qdrant: {e}")
            import traceback
            traceback.print_exc()

    print(f"{Colors.BOLD}{Colors.GREEN}====================================================================={Colors.RESET}\n")


if __name__ == "__main__":
    main()

