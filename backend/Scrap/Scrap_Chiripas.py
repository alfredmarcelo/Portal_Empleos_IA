#!/usr/bin/env python3
"""
Scraper de Vacantes Recientes en Chiripas (chiripas.com)
======================================================
Este script extrae las ofertas de empleo recientes del portal Chiripas RD:
https://chiripas.com/empleos

Recorre el listado paginado de vacantes, extrae la información básica
de las tarjetas y visita cada oferta individual para obtener los metadatos
estructurados oficiales schema.org (JobPosting), descripción completa,
requisitos académicos/técnicos, beneficios, horario, salarios y contactos.

Estructura los datos obtenidos en un formato JSON limpio y completo,
idéntico al de Scrap_TrabajosDiarios.py, Scrap_TuEmpleoRD.py y Scrap_EmpleateYa.py.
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

BASE_URL = "https://chiripas.com"
EMPLEOS_URL = "https://chiripas.com/empleos"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    "Referer": "https://chiripas.com/empleos"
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


def extraer_telefonos_rd(texto: Optional[str], soup: Optional[BeautifulSoup] = None) -> List[str]:
    """
    Extrae números de teléfono y WhatsApp dominicanos válidos (809, 829, 849).
    Soporta formatos: +1 (809) 123-4567, 809-123-4567, 809 123 4567, 8091234567,
    enlaces tel: y enlaces de WhatsApp (wa.me, api.whatsapp.com).
    Descarta números ficticios (809-555-1234) o de soporte de la plataforma (809-777-3211).
    """
    if not texto and not soup:
        return []

    patron = re.compile(r'(?:(?:\+?1[\s.-]?)?\(?(8[024]9)\)?[\s.-]?(\d{3})[\s.-]?(\d{4}))\b')
    encontrados = []
    vistos = set()
    telefonos_descartados = {"809-555-1234", "809-777-3211", "809-000-0000"}

    # 1. Enlaces tel: o wa.me en HTML
    if soup:
        for a in soup.find_all("a", href=True):
            href = a.get("href", "")
            if href.startswith("tel:") or ("wa.me" in href and "text=" not in href) or ("whatsapp.com" in href and "send?phone=" in href):
                for match in patron.finditer(href):
                    num = f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
                    if num not in vistos and num not in telefonos_descartados:
                        vistos.add(num)
                        encontrados.append(num)

    # 2. Búsqueda en el texto
    if texto:
        for match in patron.finditer(texto):
            num = f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
            if num not in vistos and num not in telefonos_descartados:
                vistos.add(num)
                encontrados.append(num)

    return encontrados


# Mapeo de demarcaciones en Chiripas
CHIRIPAS_UBICACIONES = {
    "todas": "https://chiripas.com/empleos",
    "dn": "https://chiripas.com/trabajos/dn/",
    "distrito-nacional": "https://chiripas.com/trabajos/dn/",
    "santo-domingo": "https://chiripas.com/trabajos/santo-domingo/",
    "santo-domingo-este": "https://chiripas.com/trabajos/sde/",
    "sde": "https://chiripas.com/trabajos/sde/",
    "santo-domingo-oeste": "https://chiripas.com/trabajos/sdo/",
    "sdo": "https://chiripas.com/trabajos/sdo/",
    "santo-domingo-norte": "https://chiripas.com/trabajos/sdn/",
    "sdn": "https://chiripas.com/trabajos/sdn/",
    "santiago": "https://chiripas.com/trabajos/santiago/",
    "san-cristobal": "https://chiripas.com/trabajos/san-cristobal/",
    "bavaro": "https://chiripas.com/trabajos/bavaro/",
    "punta-cana": "https://chiripas.com/trabajos/bavaro/",
    "puerto-plata": "https://chiripas.com/trabajos/puerto-plata/",
    "san-pedro-de-macoris": "https://chiripas.com/trabajos/spm/",
    "spm": "https://chiripas.com/trabajos/spm/",
    "haina": "https://chiripas.com/trabajos/haina/",
    "higuey": "https://chiripas.com/trabajos/higuey/",
    "la-vega": "https://chiripas.com/trabajos/vega/",
    "vega": "https://chiripas.com/trabajos/vega/",
    "san-francisco-de-macoris": "https://chiripas.com/trabajos/sfm/",
    "sfm": "https://chiripas.com/trabajos/sfm/",
    "san-juan": "https://chiripas.com/trabajos/sjm/",
    "sjm": "https://chiripas.com/trabajos/sjm/",
    "monte-cristi": "https://chiripas.com/trabajos/monte-cristi/",
    "pedro-brand": "https://chiripas.com/trabajos/pedro-brand/",
    "veron": "https://chiripas.com/trabajos/veron/"
}

DEMARCACIONES_PRINCIPALES_CHIRIPAS = [
    "dn", "sdo", "sde", "sdn", "santo-domingo", "santiago",
    "san-cristobal", "bavaro", "puerto-plata", "spm",
    "haina", "higuey", "vega", "sfm", "sjm"
]


def normalizar_slug_provincia(provincia: str) -> str:
    """Convierte el nombre de provincia o municipio a formato slug sin tildes."""
    p = provincia.lower().strip()
    p = p.replace("á", "a").replace("é", "e").replace("í", "i").replace("ó", "o").replace("ú", "u").replace("ñ", "n")
    slug = re.sub(r'[^a-z0-9]+', '-', p).strip('-')
    if slug.startswith("en-"):
        slug = slug[3:]
    return slug


def normalizar_provincia_y_ciudad_rd(ubicacion_raw: str) -> Tuple[str, str, str]:
    """
    Convierte una cadena de ubicación de Chiripas (ej: 'Distrito Nacional', 'Santo Domingo Este', 'Santiago')
    en una tupla de (ubicación_completa, provincia, ciudad).
    """
    ub = (ubicacion_raw or "").strip()
    if not ub:
        return "Santo Domingo, República Dominicana", "Santo Domingo", "Santo Domingo"

    ub_low = ub.lower()
    if "distrito nacional" in ub_low or ub_low == "dn":
        return "Distrito Nacional, Santo Domingo", "Distrito Nacional", "Santo Domingo de Guzmán"
    elif "santo domingo este" in ub_low or ub_low == "sde":
        return "Santo Domingo Este, Santo Domingo", "Santo Domingo", "Santo Domingo Este"
    elif "santo domingo oeste" in ub_low or ub_low == "sdo":
        return "Santo Domingo Oeste, Santo Domingo", "Santo Domingo", "Santo Domingo Oeste"
    elif "santo domingo norte" in ub_low or ub_low == "sdn":
        return "Santo Domingo Norte, Santo Domingo", "Santo Domingo", "Santo Domingo Norte"
    elif "santo domingo" in ub_low:
        return "Santo Domingo, República Dominicana", "Santo Domingo", "Santo Domingo"
    elif "santiago" in ub_low:
        return "Santiago de los Caballeros, Santiago", "Santiago", "Santiago de los Caballeros"
    elif "san cristóbal" in ub_low or "san cristobal" in ub_low:
        return "San Cristóbal, San Cristóbal", "San Cristóbal", "San Cristóbal"
    elif "haina" in ub_low:
        return "Bajos de Haina, San Cristóbal", "San Cristóbal", "Bajos de Haina"
    elif "bávaro" in ub_low or "bavaro" in ub_low or "punta cana" in ub_low:
        return "Bávaro, Punta Cana, La Altagracia", "La Altagracia", "Punta Cana"
    elif "higüey" in ub_low or "higuey" in ub_low:
        return "Higüey, La Altagracia", "La Altagracia", "Higüey"
    elif "puerto plata" in ub_low:
        return "Puerto Plata, Puerto Plata", "Puerto Plata", "Puerto Plata"
    elif "la vega" in ub_low or ub_low == "vega":
        return "La Vega, La Vega", "La Vega", "La Vega"
    elif "san francisco" in ub_low or ub_low == "sfm":
        return "San Francisco de Macorís, Duarte", "Duarte", "San Francisco de Macorís"
    elif "san pedro" in ub_low or ub_low == "spm":
        return "San Pedro de Macorís, San Pedro de Macorís", "San Pedro de Macorís", "San Pedro de Macorís"
    elif "san juan" in ub_low or ub_low == "sjm":
        return "San Juan de la Maguana, San Juan", "San Juan", "San Juan de la Maguana"

    return f"{ub}, República Dominicana", ub, ub


def parsear_sueldo_chiripas(salario_raw: str) -> Tuple[int, str]:
    """
    Convierte el salario o rango salarial de Chiripas en un valor numérico y texto formateado.
    Ejemplos:
      'RD$30,000 – RD$34,999' -> (32499, 'RD$ 30,000 - 34,999')
      '40000' -> (40000, 'RD$ 40,000')
      'A discutir' -> (0, 'A convenir')
    """
    if not salario_raw or any(k in salario_raw.lower() for k in ["discutir", "convenir", "no especificado", "a acordar"]):
        return 0, "A convenir"

    clean = salario_raw.replace("RD$", " ").replace("RD", " ").replace("$", " ").replace("–", "-").replace("—", "-")
    nums = re.findall(r'\b\d+(?:,\d{3})*(?:\.\d+)?\b', clean)
    parsed_nums = []
    for n in nums:
        try:
            val = float(n.replace(",", ""))
            if val >= 1000:
                parsed_nums.append(int(val))
        except ValueError:
            pass

    if len(parsed_nums) >= 2:
        n1, n2 = parsed_nums[0], parsed_nums[1]
        prom = int((n1 + n2) / 2)
        return prom, f"RD$ {n1:,} - {n2:,}"
    elif len(parsed_nums) == 1:
        n = parsed_nums[0]
        return n, f"RD$ {n:,}"

    return 0, "A convenir"


def parsear_fecha_relativa(s: str, fecha_referencia: datetime) -> Optional[datetime]:
    """Interpreta textos como 'Hace 2 días', 'Hoy', 'Hace 1 semana' a objeto datetime."""
    if not s:
        return None
    s = s.lower().strip()

    if "hoy" in s or any(k in s for k in ["segundo", "minuto", "hora"]):
        return fecha_referencia
    if "ayer" in s:
        return fecha_referencia - timedelta(days=1)

    m_dias = re.search(r'hace\s+(\d+)\s+d[íi]a', s)
    if m_dias:
        return fecha_referencia - timedelta(days=int(m_dias.group(1)))

    m_sem = re.search(r'hace\s+(\d+)\s+semana', s)
    if m_sem:
        return fecha_referencia - timedelta(weeks=int(m_sem.group(1)))

    m_mes = re.search(r'hace\s+(\d+)\s+mes', s)
    if m_mes:
        return fecha_referencia - timedelta(days=int(m_mes.group(1)) * 30)

    return None


def extraer_secciones_de_descripcion_html(desc_html: str) -> Dict[str, str]:
    """
    Parsea las secciones estructuradas por etiquetas <b>Campo:</b> presentes
    en la descripción oficial de Chiripas.
    """
    if not desc_html:
        return {}

    desc_soup = BeautifulSoup(desc_html, "html.parser")
    sections: Dict[str, str] = {}

    for b in desc_soup.find_all("b"):
        key = b.get_text(strip=True).rstrip(":")
        content = []
        curr = b.next_sibling
        while curr and getattr(curr, "name", None) != "b":
            if isinstance(curr, str):
                t = curr.strip()
                if t:
                    content.append(t)
            elif getattr(curr, "name", None) not in ["br", "p"]:
                t = curr.get_text(" ", strip=True)
                if t:
                    content.append(t)
            elif getattr(curr, "name", None) == "p":
                t = curr.get_text(" ", strip=True)
                if t:
                    content.append(t)
            curr = curr.next_sibling

        texto_seccion = " ".join(content).strip()
        if texto_seccion:
            sections[key] = texto_seccion

    return sections


# ==============================================================================
# Extracción de Detalles de Vacante Individual
# ==============================================================================

def extraer_metadatos_detalle(url_vacante: str) -> Dict[str, Any]:
    """
    Visita la página individual de la vacante para extraer el objeto
    oficial de schema.org (JobPosting), descripción detallada, requisitos y beneficios.
    """
    datos: Dict[str, Any] = {}
    try:
        res = requests.get(url_vacante, headers=HEADERS, timeout=15)
        if res.status_code != 200:
            return datos

        soup = BeautifulSoup(res.text, "html.parser")

        # 1. Extraer objeto schema.org (JobPosting)
        for s in soup.find_all("script", type="application/ld+json"):
            try:
                schema_json = json.loads(s.string)
                if schema_json.get("@type") == "JobPosting":
                    datos["schema_org"] = schema_json
                    break
            except Exception:
                pass

        schema = datos.get("schema_org", {})

        # 2. Parsear secciones estructuradas del HTML de descripción
        desc_html = schema.get("description", "")
        secciones = extraer_secciones_de_descripcion_html(desc_html)
        datos["secciones"] = secciones

        # 3. Fecha oficial ISO
        date_posted = schema.get("datePosted")
        if date_posted:
            try:
                dt_iso = datetime.fromisoformat(date_posted)
                if dt_iso.tzinfo is not None:
                    dt_iso = dt_iso.replace(tzinfo=None)
                datos["fecha_publicacion_dt"] = dt_iso
            except Exception:
                pass

        # 4. Salario desde schema
        base_salary = schema.get("baseSalary")
        if isinstance(base_salary, dict):
            val_obj = base_salary.get("value", {})
            if isinstance(val_obj, dict):
                min_v = val_obj.get("minValue")
                max_v = val_obj.get("maxValue")
                exact_v = val_obj.get("value")
                if min_v is not None and max_v is not None:
                    prom = int((float(min_v) + float(max_v)) / 2)
                    datos["sueldo"] = prom
                    datos["salario_mostrado"] = f"RD$ {int(min_v):,} - {int(max_v):,}"
                elif exact_v is not None:
                    v = int(float(exact_v))
                    datos["sueldo"] = v
                    datos["salario_mostrado"] = f"RD$ {v:,}"
            elif isinstance(val_obj, (int, float)):
                v = int(val_obj)
                datos["sueldo"] = v
                datos["salario_mostrado"] = f"RD$ {v:,}"

        # 5. Skills y Requisitos
        requisitos: List[str] = []
        skills_str = schema.get("skills")
        if skills_str:
            for sk in skills_str.split(","):
                sk = sk.strip()
                if sk and sk not in requisitos:
                    requisitos.append(sk)

        hab_deseadas = secciones.get("Habilidades Deseadas", "")
        if hab_deseadas:
            partes = [p.strip().lstrip("•").strip() for p in re.split(r'[•\n]+', hab_deseadas) if p.strip()]
            for p in partes:
                if p and p not in requisitos:
                    requisitos.append(p)

        nivel_acad = secciones.get("Nivel Académico Mínimo")
        if nivel_acad:
            requisitos.append(f"Nivel Académico: {nivel_acad}")

        exp_min = secciones.get("Experiencia Mínima")
        if exp_min:
            requisitos.append(f"Experiencia: {exp_min}")

        ingles = secciones.get("Nivel de Inglés Deseado")
        if ingles and ingles.lower() not in ["no requerido", "ninguno"]:
            requisitos.append(f"Inglés: {ingles}")

        datos["requisitos"] = requisitos

        # 6. Beneficios
        beneficios: List[str] = []
        ben_str = secciones.get("Beneficios", "")
        if ben_str:
            partes = [p.strip().lstrip("•").strip() for p in re.split(r'[•\n]+', ben_str) if p.strip()]
            for p in partes:
                if p and p not in beneficios:
                    beneficios.append(p)

        if not beneficios:
            beneficios = ["Beneficios de ley (Seguro Familiar de Salud, TSS, vacaciones y regalía pascual)"]

        datos["beneficios"] = beneficios

        # 7. Horario y Modalidad
        horario = secciones.get("Horario de Trabajo") or secciones.get("Jornada Laboral")
        if horario:
            datos["horario"] = horario

        modalidad = secciones.get("Modalidad")
        if modalidad:
            datos["modalidad"] = modalidad

        # 8. Ubicación desde schema o secciones
        loc_schema = schema.get("jobLocation", {}).get("address", {})
        loc_name = loc_schema.get("addressLocality") or loc_schema.get("addressRegion") or secciones.get("Ubicación")
        if loc_name:
            datos["ubicacion"] = loc_name

        # 9. Descripción del puesto pura
        desc_puesto = secciones.get("Descripción del Puesto", "")
        if not desc_puesto and desc_html:
            desc_puesto = limpiar_texto(desc_html)

        datos["descripcion_puesto"] = desc_puesto

        # 10. Contactos (teléfonos dominicanos, WhatsApp, tel:/mailto: y correos) en el HTML/texto de la vacante
        texto_vacante = f"{desc_puesto} {desc_html}"
        telefonos = extraer_telefonos_validos(texto_vacante, soup=soup)
        if telefonos:
            datos["telefono"] = telefonos[0]

        emails_validos = extraer_emails_validos(texto_vacante, soup=soup)
        if emails_validos:
            datos["email"] = emails_validos[0]

    except Exception as e:
        log_warning(f"No se pudieron extraer detalles completos de {url_vacante}: {e}")

    return datos


# ==============================================================================
# Extracción de Tarjetas en Listado HTML
# ==============================================================================

def extraer_vacantes_de_html(
    html_content: str,
    fetch_details: bool = True,
    fecha_referencia: Optional[datetime] = None,
    fecha_limite: Optional[datetime] = None
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Parsea los elementos <article class="cp-jc"> de una página de Chiripas.
    Retorna la lista de vacantes parseadas y un booleano indicando si se alcanzó la fecha límite.
    """
    if not html_content:
        return [], False

    if fecha_referencia is None:
        fecha_referencia = datetime.now()

    soup = BeautifulSoup(html_content, "html.parser")
    cards = soup.find_all("article", class_="cp-jc")

    vacantes = []
    tarjetas_viejas = 0

    for card in cards:
        # 1. Enlace y Título
        link_el = card.find("a", class_="cp-jc__link")
        if not link_el:
            continue

        href = link_el.get("href", "").strip()
        url_oferta = href if href.startswith("http") else f"{BASE_URL}{href}"
        titulo_raw = limpiar_texto(link_el.get_text(strip=True))
        titulo = " ".join(w.capitalize() for w in titulo_raw.split()) if titulo_raw.isupper() else titulo_raw

        # 2. ID de la oferta
        id_oferta = card.get("data-cp-fav") or ""
        if not id_oferta:
            m_id = re.search(r'/(\d+)(?:[/?#]|$)', href)
            id_oferta = m_id.group(1) if m_id else str(abs(hash(url_oferta)) % 10000000)

        # 3. Empresa
        empresa_el = card.find("span", class_="cp-jc__company-name")
        empresa = limpiar_texto(empresa_el.get_text(strip=True)) if empresa_el else "Empresa Confidencial"

        # 4. Hechos de la tarjeta (Ubicación, Jornada)
        facts = card.find("ul", class_="cp-jc__facts")
        ubicacion_card = "Santo Domingo"
        horario_card = "Tiempo Completo"
        if facts:
            lis = facts.find_all("li")
            for li in lis:
                t = limpiar_texto(li.get_text(strip=True))
                if any(k in t.lower() for k in ["tiempo", "jornada", "rotativ", "parcial", "flexible"]):
                    horario_card = t
                else:
                    ubicacion_card = t

        # 5. Salario y Fecha en pie de tarjeta
        salary_el = card.find("span", class_="cp-jc__salary")
        salario_card_raw = limpiar_texto(salary_el.get_text(strip=True)) if salary_el else "A convenir"
        sueldo_num, salario_mostrado = parsear_sueldo_chiripas(salario_card_raw)

        date_el = card.find("span", class_="cp-jc__date")
        fecha_rel_str = limpiar_texto(date_el.get_text(strip=True)) if date_el else ""
        fecha_dt = parsear_fecha_relativa(fecha_rel_str, fecha_referencia) or fecha_referencia

        # Descripción breve de la tarjeta
        desc_card_el = card.find("p", class_="cp-jc__desc")
        desc_card = limpiar_texto(desc_card_el.get_text(strip=True)) if desc_card_el else ""

        # 6. Extracción profunda de detalles si está activado
        detalles = {}
        if fetch_details and url_oferta:
            detalles = extraer_metadatos_detalle(url_oferta)
            time.sleep(0.2)

        # Si se extrajo fecha precisa del detalle, usarla
        if detalles.get("fecha_publicacion_dt"):
            fecha_dt = detalles["fecha_publicacion_dt"]

        if getattr(fecha_dt, "tzinfo", None) is not None:
            fecha_dt = fecha_dt.replace(tzinfo=None)

        # Validar antigüedad máxima (máximo 1 mes)
        if fecha_limite and fecha_dt < fecha_limite:
            tarjetas_viejas += 1
            continue

        fecha_publicacion = fecha_dt.strftime("%Y-%m-%d")

        # Sobrescribir con datos más ricos del detalle si existen
        if detalles.get("sueldo") is not None and detalles.get("sueldo") > 0:
            sueldo_num = detalles["sueldo"]
            salario_mostrado = detalles.get("salario_mostrado", salario_mostrado)

        if detalles.get("horario"):
            horario_card = detalles["horario"]

        modalidad = detalles.get("modalidad", "Presencial")
        if not modalidad:
            desc_total = (desc_card + " " + detalles.get("descripcion_puesto", "")).lower()
            if "remoto" in desc_total or "teletrabajo" in desc_total:
                modalidad = "Remoto"
            elif "hibrido" in desc_total or "híbrido" in desc_total:
                modalidad = "Híbrido"
            else:
                modalidad = "Presencial"

        ubicacion_raw = detalles.get("ubicacion") or ubicacion_card
        ubicacion_completa, provincia_nom, ciudad_nom = normalizar_provincia_y_ciudad_rd(ubicacion_raw)

        requisitos = detalles.get("requisitos") or [
            "Experiencia laboral o conocimientos afines a las funciones del puesto",
            "Responsabilidad, puntualidad y compromiso"
        ]

        beneficios = detalles.get("beneficios") or [
            "Beneficios de ley (Seguro Familiar de Salud, TSS, vacaciones y regalía pascual)"
        ]

        telefono = detalles.get("telefono") or "Sin teléfono"
        email = detalles.get("email") or "No especificado (Aplicación en portal)"

        # Descripción estructurada
        descripcion_final = detalles.get("descripcion_puesto") or desc_card or f"Oferta de empleo para el puesto de {titulo} en {empresa}."

        palabras_clave = [titulo, empresa, ciudad_nom, provincia_nom, "Chiripas RD"]

        # Normalización preliminar compacta de los 6 campos estándar
        sueldo_norm = normalizar_sueldo_resumido(salario_mostrado, num=sueldo_num)
        empresa_norm = normalizar_empresa_resumida(empresa, puesto=titulo)
        ubicacion_norm = normalizar_ubicacion_resumida(ubicacion_completa, ciudad_raw=ciudad_nom)
        horario_norm = normalizar_horario_resumido(horario_card)
        telefono_norm = normalizar_telefono_resumido(telefono)

        vacante = {
            "id_oferta": id_oferta,
            "puesto": titulo,
            "empresa": empresa,
            "ubicacion": ubicacion_completa,
            "provincia": provincia_nom,
            "ciudad": ciudad_nom,
            "pais": "República Dominicana",
            "modalidad": modalidad,
            "horario": horario_card,
            "salario_mostrado": salario_mostrado,
            "sueldo": sueldo_num,
            "sexo": "Indistinto",
            "telefono": telefono,
            "email": email,
            "requisitos": requisitos,
            "beneficios": beneficios,
            "palabras_clave": palabras_clave,
            "descripcion": descripcion_final,
            "fecha_publicacion": fecha_publicacion,
            "url_oferta": url_oferta,
            "portal": "Chiripas (chiripas.com)",
            "formato_sueldo": sueldo_norm,
            "formato_empresa": empresa_norm,
            "formato_ubicacion": ubicacion_norm,
            "formato_horario": horario_norm,
            "formato_telefono": telefono_norm,
            "formato_distancia": "No calculada",
            "normalizado_con_ia": False
        }
        vacantes.append(vacante)

    fin_por_antiguedad = (len(vacantes) == 0 and tarjetas_viejas > 0)
    return vacantes, fin_por_antiguedad


# ==============================================================================
# Flujo Principal de Scraping
# ==============================================================================

def scrape_vacantes_chiripas(
    max_paginas: int = 20,
    dias_max: int = 30,
    provincia: Optional[str] = "todas",
    fetch_details: bool = True,
    limite: int = 20000
) -> List[Dict[str, Any]]:
    """
    Rastrea las ofertas de empleo de Chiripas aplicando filtros temporales y de demarcación.
    """
    todas_vacantes: List[Dict[str, Any]] = []
    ids_registrados = set()

    fecha_referencia = datetime.now()
    fecha_limite = fecha_referencia - timedelta(days=dias_max)

    # Determinar URL base según provincia
    url_base = EMPLEOS_URL
    if provincia and provincia.lower() not in ["todas", "all", "nacional", "rd", "todo"]:
        slug = normalizar_slug_provincia(provincia)
        url_base = CHIRIPAS_UBICACIONES.get(slug, EMPLEOS_URL)

    ambito_str = "Toda República Dominicana (Todas las demarcaciones y todas las áreas laborales)" if not provincia or provincia.lower() in ["todas", "all", "nacional", "rd", "todo"] else f"Demarcación: {provincia} (Todas las áreas)"
    log_info(f"Conectando a {url_base}...")
    log_info(f"Ámbito territorial y funcional: {ambito_str}")
    log_info(f"Parámetros: páginas_máx={max_paginas}, límite_antigüedad={dias_max} días / 1 mes (desde {fecha_limite.strftime('%Y-%m-%d')})")

    fin_por_antiguedad = False

    for pagina in range(1, max_paginas + 1):
        if fin_por_antiguedad or (limite > 0 and len(todas_vacantes) >= limite):
            break

        separator = "&" if "?" in url_base else "?"
        url_pagina = f"{url_base}{separator}p={pagina}" if pagina > 1 else url_base
        print(f"\n{Colors.CYAN}--- Pág {pagina}/{max_paginas} de Chiripas ({url_pagina}) ---{Colors.RESET}")

        try:
            res = requests.get(url_pagina, headers=HEADERS, timeout=20)
            if res.status_code != 200:
                log_error(f"Error HTTP {res.status_code} al consultar {url_pagina}")
                break

            vacantes_pag, fin_ant = extraer_vacantes_de_html(
                html_content=res.text,
                fetch_details=fetch_details,
                fecha_referencia=fecha_referencia,
                fecha_limite=fecha_limite
            )

            if not vacantes_pag:
                log_info("No se encontraron más vacantes en la página actual.")
                break

            nuevas_en_pagina = 0
            for v in vacantes_pag:
                vid = v["id_oferta"]
                if vid not in ids_registrados:
                    ids_registrados.add(vid)
                    todas_vacantes.append(v)
                    nuevas_en_pagina += 1
                    if limite > 0 and len(todas_vacantes) >= limite:
                        break

            log_success(f"  Pág {pagina}: {nuevas_en_pagina} vacantes extraídas. Total acumulado: {len(todas_vacantes)}")

            if fin_ant:
                log_info(f"Se alcanzó la fecha límite ({fecha_limite.strftime('%Y-%m-%d')}). Finalizando escaneo.")
                fin_por_antiguedad = True
                break

            time.sleep(0.3)

        except Exception as e:
            log_error(f"Excepción al descargar página {pagina}: {e}")
            break

    return todas_vacantes


def scrape_vacantes_todas_demarcaciones(
    max_paginas_por_demarcacion: int = 1,
    dias_max: int = 30,
    fetch_details: bool = True
) -> List[Dict[str, Any]]:
    """
    Rastrea exhaustivamente cada demarcación de Chiripas combinando los resultados.
    """
    todas_vacantes: List[Dict[str, Any]] = []
    ids_registrados = set()

    for idx, dem in enumerate(DEMARCACIONES_PRINCIPALES_CHIRIPAS, start=1):
        print(f"\n{Colors.CYAN}=== [{idx}/{len(DEMARCACIONES_PRINCIPALES_CHIRIPAS)}] Demarcación: {Colors.BOLD}{dem}{Colors.RESET} ==={Colors.RESET}")
        vacs = scrape_vacantes_chiripas(
            max_paginas=max_paginas_por_demarcacion,
            dias_max=dias_max,
            provincia=dem,
            fetch_details=fetch_details
        )
        for v in vacs:
            if v["id_oferta"] not in ids_registrados:
                ids_registrados.add(v["id_oferta"])
                todas_vacantes.append(v)

    return todas_vacantes


# ==============================================================================
# CLI Entrypoint
# ==============================================================================

def main():
    parser = argparse.ArgumentParser(description="Scraper de vacantes recientes en Chiripas (chiripas.com)")
    parser.add_argument("-p", "--paginas", type=int, default=20, help="Número máximo de páginas a escanear para cubrir hasta 1 mes (default: 20)")
    parser.add_argument("-l", "--limite", type=int, default=20000, help="Límite máximo de vacantes a extraer (default: 20000, use 0 para ilimitadas)")
    parser.add_argument("-d", "--dias", type=int, default=30, help="Antigüedad máxima en días (default: 30 días / 1 mes)")
    parser.add_argument("--provincia", type=str, default="todas", help="Demarcación a buscar (default: 'todas' para toda República Dominicana y todas las áreas)")
    parser.add_argument("--todas-provincias", action="store_true", help="Recorrer cada demarcación de RD en Chiripas")
    parser.add_argument("-o", "--output", type=str, default=None, help="Ruta del archivo JSON de salida")
    parser.add_argument("--sin-detalles", action="store_true", help="No visitar las páginas individuales para extraer descripción completa")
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
        if args.todas_provincias:
            args.output = os.path.join(default_dir, "vacantes_chiripas_todas_provincias.json")
        elif args.provincia in ["todas", "all", "nacional", "rd"]:
            args.output = os.path.join(default_dir, "vacantes_chiripas.json")
        else:
            slug = normalizar_slug_provincia(args.provincia).replace("-", "_")
            args.output = os.path.join(default_dir, f"vacantes_chiripas_{slug}.json")

    print(f"\n{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}  💼 SCRAPER DE VACANTES - CHIRIPAS RD (CHIRIPAS.COM)                {Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}\n")

    fetch_details = not args.sin_detalles
    log_info(f"Iniciando escaneo de hasta {args.paginas} página(s)...")
    log_info(f"Filtro temporal: Últimos {args.dias} días")
    log_info(f"Extracción profunda de descripción y requisitos: {'Activada' if fetch_details else 'Desactivada'}")

    inicio = time.time()
    if args.todas_provincias:
        vacantes = scrape_vacantes_todas_demarcaciones(
            max_paginas_por_demarcacion=args.paginas,
            dias_max=args.dias,
            fetch_details=fetch_details
        )
        url_usada = f"{EMPLEOS_URL} (Crawl por {len(DEMARCACIONES_PRINCIPALES_CHIRIPAS)} demarcaciones)"
        ambito_guardado = "todas_demarcaciones"
    else:
        vacantes = scrape_vacantes_chiripas(
            max_paginas=args.paginas,
            dias_max=args.dias,
            provincia=args.provincia,
            fetch_details=fetch_details,
            limite=args.limite
        )
        url_usada = CHIRIPAS_UBICACIONES.get(normalizar_slug_provincia(args.provincia), EMPLEOS_URL)
        ambito_guardado = args.provincia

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
            "portal": "Chiripas República Dominicana",
            "url_origen": url_usada,
            "provincia_busqueda": ambito_guardado,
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
