#!/usr/bin/env python3
"""
Scraper de Vacantes Recientes en Computrabajo República Dominicana (do.computrabajo.com)
========================================================================================
Extrae ofertas recientes desde https://do.computrabajo.com/ofertas-de-trabajo/?by=publicationtime
(y listados provinciales de Computrabajo RD), recorre tarjetas `article.box_offer` y
consulta la ficha individual para obtener JSON-LD (`JobPosting`), salario, contrato,
modalidad, horario, descripción completa, requerimientos, conocimientos y `validThrough`.

Estructura un JSON homogéneo compatible con `Scrap_Chiripas.py`, `Scrap_TrabajosDiarios.py`,
`Scrap_TuEmpleoRD.py`, `localizador_ubicacion.py`, `enriquecedor_contacto.py` y `Qdrant_fill.py`.
"""

import argparse
import html
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

try:
    from curl_cffi import requests
    _USA_CURL_CFFI = True
except ImportError:
    import requests
    _USA_CURL_CFFI = False

from bs4 import BeautifulSoup

try:
    from normalizador_ia import (
        NormalizadorIAVacantes,
        normalizar_empresa_resumida,
        normalizar_horario_resumido,
        normalizar_sueldo_resumido,
        normalizar_telefono_resumido,
        normalizar_ubicacion_resumida,
    )
    from localizador_ubicacion import LocalizadorUbicacionIA
    from enriquecedor_contacto import (
        EnriquecedorContactoWeb,
        extraer_emails_validos,
        extraer_telefonos_validos,
    )
except ImportError:
    from Scrap.normalizador_ia import (
        NormalizadorIAVacantes,
        normalizar_empresa_resumida,
        normalizar_horario_resumido,
        normalizar_sueldo_resumido,
        normalizar_telefono_resumido,
        normalizar_ubicacion_resumida,
    )
    from Scrap.localizador_ubicacion import LocalizadorUbicacionIA
    from Scrap.enriquecedor_contacto import (
        EnriquecedorContactoWeb,
        extraer_emails_validos,
        extraer_telefonos_validos,
    )


BASE_URL = "https://do.computrabajo.com"
OFERTAS_URL = f"{BASE_URL}/ofertas-de-trabajo/?by=publicationtime"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "es-DO,es;q=0.9,en;q=0.8",
    "Referer": f"{BASE_URL}/",
}

COMPUTRABAJO_UBICACIONES: Dict[str, str] = {
    "todas": OFERTAS_URL,
    "distrito-nacional": f"{BASE_URL}/empleos-en-distrito-nacional?by=publicationtime",
    "santo-domingo": f"{BASE_URL}/empleos-en-santo-domingo?by=publicationtime",
    "santo-domingo-este": f"{BASE_URL}/empleos-en-santo-domingo-en-santo-domingo-este?by=publicationtime",
    "santo-domingo-oeste": f"{BASE_URL}/empleos-en-santo-domingo-en-santo-domingo-oeste?by=publicationtime",
    "santo-domingo-norte": f"{BASE_URL}/empleos-en-santo-domingo-en-santo-domingo-norte?by=publicationtime",
    "santiago": f"{BASE_URL}/empleos-en-santiago?by=publicationtime",
    "la-altagracia": f"{BASE_URL}/empleos-en-la-altagracia?by=publicationtime",
    "la-vega": f"{BASE_URL}/empleos-en-la-vega?by=publicationtime",
    "la-romana": f"{BASE_URL}/empleos-en-la-romana?by=publicationtime",
    "san-cristobal": f"{BASE_URL}/empleos-en-san-cristobal?by=publicationtime",
    "puerto-plata": f"{BASE_URL}/empleos-en-puerto-plata?by=publicationtime",
    "san-pedro-de-macoris": f"{BASE_URL}/empleos-en-san-pedro-de-macoris?by=publicationtime",
    "monsenor-nouel": f"{BASE_URL}/empleos-en-monsenor-nouel?by=publicationtime",
    "samana": f"{BASE_URL}/empleos-en-samana?by=publicationtime",
    "maria-trinidad-sanchez": f"{BASE_URL}/empleos-en-maria-trinidad-sanchez?by=publicationtime",
    "barahona": f"{BASE_URL}/empleos-en-barahona?by=publicationtime",
    "duarte": f"{BASE_URL}/empleos-en-duarte?by=publicationtime",
    "valverde": f"{BASE_URL}/empleos-en-valverde?by=publicationtime",
    "azua": f"{BASE_URL}/empleos-en-azua?by=publicationtime",
    "el-seibo": f"{BASE_URL}/empleos-en-el-seibo?by=publicationtime",
    "espaillat": f"{BASE_URL}/empleos-en-espaillat?by=publicationtime",
    "san-juan": f"{BASE_URL}/empleos-en-san-juan?by=publicationtime",
    "montecristi": f"{BASE_URL}/empleos-en-montecristi?by=publicationtime",
    "monte-plata": f"{BASE_URL}/empleos-en-monte-plata?by=publicationtime",
    "peravia": f"{BASE_URL}/empleos-en-peravia?by=publicationtime",
    "santiago-rodriguez": f"{BASE_URL}/empleos-en-santiago-rodriguez?by=publicationtime",
    "san-jose-de-ocoa": f"{BASE_URL}/empleos-en-san-jose-de-ocoa?by=publicationtime",
    "pedernales": f"{BASE_URL}/empleos-en-pedernales?by=publicationtime",
    "sanchez-ramirez": f"{BASE_URL}/empleos-en-sanchez-ramirez?by=publicationtime",
}

PROVINCIAS_PRINCIPALES_COMPUTRABAJO: List[str] = [
    "distrito-nacional",
    "santo-domingo",
    "santiago",
    "la-altagracia",
    "la-vega",
    "la-romana",
    "san-cristobal",
    "puerto-plata",
    "san-pedro-de-macoris",
    "duarte",
    "monsenor-nouel",
    "espaillat",
    "peravia",
    "san-juan",
    "barahona",
]

MESES_ES: Dict[str, int] = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}


class Colors:
    HEADER = "\033[95m"
    CYAN = "\033[96m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    RESET = "\033[0m"


def log_info(msg: str) -> None:
    print(f"{Colors.CYAN}ℹ [INFO]{Colors.RESET} {msg}")


def log_success(msg: str) -> None:
    print(f"{Colors.GREEN}✔ [ÉXITO]{Colors.RESET} {msg}")


def log_warning(msg: str) -> None:
    print(f"{Colors.YELLOW}⚠ [ALERTA]{Colors.RESET} {msg}")


def log_error(msg: str) -> None:
    print(f"{Colors.RED}✖ [ERROR]{Colors.RESET} {msg}")


def _sin_acentos(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def limpiar_texto(texto: Optional[str]) -> str:
    """Limpia etiquetas HTML, saltos de línea repetidos y entidades HTML."""
    if not texto:
        return ""
    limpio = html.unescape(texto)
    if "<" in limpio and ">" in limpio:
        limpio = re.sub(r"<br\s*/?>", "\n", limpio, flags=re.IGNORECASE)
        limpio = BeautifulSoup(limpio, "html.parser").get_text("\n")
    limpio = re.sub(r"\r\n|\r", "\n", limpio)
    limpio = re.sub(r"[ \t]+", " ", limpio)
    limpio = re.sub(r"\n[ \t]+", "\n", limpio)
    limpio = re.sub(r"\n{3,}", "\n\n", limpio)
    return limpio.strip()


def normalizar_slug_provincia(provincia: Optional[str]) -> str:
    """Convierte variantes comunes de provincia/ciudad RD a claves de `COMPUTRABAJO_UBICACIONES`."""
    raw = _sin_acentos((provincia or "").strip().lower())
    raw = re.sub(r"[\s_]+", "-", raw)
    if not raw or raw in ("todas", "all", "nacional", "rd", "todo"):
        return "todas"
    aliases = {
        "dn": "distrito-nacional",
        "santo-domingo-de-guzman": "distrito-nacional",
        "sd": "santo-domingo",
        "sde": "santo-domingo-este",
        "sdo": "santo-domingo-oeste",
        "sdn": "santo-domingo-norte",
        "punta-cana": "la-altagracia",
        "bavaro": "la-altagracia",
        "higuey": "la-altagracia",
        "sfm": "duarte",
        "san-francisco-de-macoris": "duarte",
        "bonao": "monsenor-nouel",
        "bani": "peravia",
        "mao": "valverde",
        "spm": "san-pedro-de-macoris",
        "sjm": "san-juan",
        "cotui": "sanchez-ramirez",
        "moca": "espaillat",
        "nagua": "maria-trinidad-sanchez",
    }
    slug = aliases.get(raw, raw)
    return slug if slug in COMPUTRABAJO_UBICACIONES else "todas"


_HTTP_SESSION = None


def _get_http_session():
    """Retorna una sesión HTTP reutilizable (preferentemente `curl_cffi` con perfil Chrome)."""
    global _HTTP_SESSION
    if _HTTP_SESSION is None:
        if _USA_CURL_CFFI:
            _HTTP_SESSION = requests.Session(impersonate="chrome")
        else:
            _HTTP_SESSION = requests.Session()
    return _HTTP_SESSION


def _http_get(url: str, timeout: int = 20, reintentos: int = 2):
    """Ejecuta GET HTTP usando sesión reutilizable con impersonación Chrome cuando está disponible."""
    sess = _get_http_session()
    ultimo_err = None
    for intento in range(reintentos + 1):
        try:
            kwargs: Dict[str, Any] = {
                "headers": HEADERS,
                "timeout": timeout,
                "allow_redirects": True,
            }
            if _USA_CURL_CFFI:
                kwargs["impersonate"] = "chrome"
            resp = sess.get(url, **kwargs)
            if resp.status_code in (403, 429, 500, 502, 503, 504) and intento < reintentos:
                time.sleep(1.5 * (intento + 1))
                continue
            return resp
        except Exception as exc:
            ultimo_err = exc
            if intento < reintentos:
                time.sleep(1.0 * (intento + 1))
    raise ultimo_err if ultimo_err else RuntimeError(f"No se pudo consultar {url}")


def parsear_fecha_computrabajo(texto: Optional[str], fecha_referencia: datetime) -> Optional[datetime]:
    """
    Convierte fechas de Computrabajo a `datetime`:
      - ISO ('2026-12-10', '2026-12-10T...')
      - Relativas ('Hace 55 minutos', 'Hace 2 horas', 'Hoy', 'Ayer', 'Hace 3 días')
      - Calendario en español ('21 de noviembre', '18 de noviembre de 2026')
    """
    if not texto:
        return None
    s = re.sub(r"\s+", " ", str(texto).strip().lower())
    s_clean = s.replace("(actualizada)", "").strip()

    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s_clean)
    if m_iso:
        try:
            return datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            pass

    if "hoy" in s_clean or any(k in s_clean for k in ("segundo", "minuto", "hora")):
        return fecha_referencia
    if "ayer" in s_clean:
        return fecha_referencia - timedelta(days=1)

    m_dias = re.search(r"hace\s+(\d+)\s+d[ií]a", s_clean)
    if m_dias:
        return fecha_referencia - timedelta(days=int(m_dias.group(1)))
    m_sem = re.search(r"hace\s+(\d+)\s+semana", s_clean)
    if m_sem:
        return fecha_referencia - timedelta(days=7 * int(m_sem.group(1)))
    m_mes = re.search(r"hace\s+(\d+)\s+mes", s_clean)
    if m_mes:
        return fecha_referencia - timedelta(days=30 * int(m_mes.group(1)))

    m_cal = re.search(r"(\d{1,2})\s+de\s+([a-záéíóú]+)(?:\s+de\s+(\d{4}))?", s_clean)
    if m_cal:
        dia = int(m_cal.group(1))
        mes_txt = _sin_acentos(m_cal.group(2))
        mes = MESES_ES.get(mes_txt)
        if mes:
            anio = int(m_cal.group(3)) if m_cal.group(3) else fecha_referencia.year
            try:
                dt = datetime(anio, mes, dia)
                if not m_cal.group(3) and (dt - fecha_referencia).days > 14:
                    dt = datetime(anio - 1, mes, dia)
                return dt
            except ValueError:
                return None

    return None


def parsear_sueldo_computrabajo(
    salario_raw: Optional[str],
    base_salary_ld: Optional[Dict[str, Any]] = None,
) -> Tuple[int, str]:
    """
    Normaliza salarios de Computrabajo RD ('30,000.00 $ (Mensual)', 'A convenir', etc.).
    En `do.computrabajo.com` el símbolo '$' representa RD$, salvo mención explícita de USD/US$.
    """
    txt = re.sub(r"\s+", " ", (salario_raw or "").strip())
    if not txt or any(k in txt.lower() for k in ("convenir", "discutir", "no especificado", "acordar")):
        # Respaldo con JSON-LD solo si trae valor numérico positivo
        if isinstance(base_salary_ld, dict):
            val_obj = base_salary_ld.get("value")
            if isinstance(val_obj, dict):
                num_ld = val_obj.get("value") or val_obj.get("minValue") or 0
                try:
                    n = int(float(num_ld))
                    if n >= 1000:
                        return n, f"RD$ {n:,}"
                except (TypeError, ValueError):
                    pass
        return 0, "A convenir"

    es_usd = bool(re.search(r"\b(?:usd|us\$|d[oó]lares?)\b", txt, flags=re.IGNORECASE))
    prefijo = "US$" if es_usd else "RD$"

    nums_str = re.findall(r"\b\d+(?:[.,]\d{3})*(?:\.\d{1,2})?\b", txt)
    valores: List[int] = []
    for raw_n in nums_str:
        clean_n = raw_n.replace(",", "")
        try:
            v = int(round(float(clean_n)))
            if v >= 500 or (es_usd and v >= 100):
                valores.append(v)
        except ValueError:
            pass

    comision = " + Comisiones" if "comision" in _sin_acentos(txt.lower()) else ""
    if len(valores) >= 2:
        n1, n2 = valores[0], valores[1]
        prom = int((n1 + n2) / 2)
        return prom, f"{prefijo} {n1:,} - {n2:,}{comision}"
    if len(valores) == 1:
        n = valores[0]
        return n, f"{prefijo} {n:,}{comision}"

    return 0, "A convenir"


def normalizar_ubicacion_computrabajo(
    ubicacion_raw: str,
    job_loc_ld: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str, str]:
    """Extrae `(ubicacion_completa, provincia, ciudad)` a partir del formato `Ciudad, Provincia` de Computrabajo."""
    ciudad = ""
    provincia = ""
    if isinstance(job_loc_ld, dict):
        addr = job_loc_ld.get("address") or {}
        if isinstance(addr, dict):
            ciudad = str(addr.get("addressLocality") or "").strip()
            provincia = str(addr.get("addressRegion") or "").strip()

    ub = re.sub(r"\s+", " ", (ubicacion_raw or "").strip())
    if "," in ub:
        partes = [p.strip() for p in ub.split(",") if p.strip()]
        if not ciudad and partes:
            ciudad = partes[0]
        if not provincia and len(partes) > 1:
            provincia = partes[1]

    ciudad = ciudad or provincia or "Santo Domingo"
    provincia = provincia or ciudad or "Santo Domingo"

    low_all = _sin_acentos(f"{ciudad} {provincia}".lower())
    if "santo domingo de guzman" in low_all or "distrito nacional" in low_all:
        provincia = "Distrito Nacional"
        ciudad = "Santo Domingo de Guzmán"
    elif "santo domingo este" in low_all:
        provincia = "Santo Domingo"
        ciudad = "Santo Domingo Este"
    elif "santo domingo oeste" in low_all:
        provincia = "Santo Domingo"
        ciudad = "Santo Domingo Oeste"
    elif "santo domingo norte" in low_all:
        provincia = "Santo Domingo"
        ciudad = "Santo Domingo Norte"

    ubicacion_fmt = f"{ciudad}, {provincia}" if ciudad.lower() != provincia.lower() else f"{ciudad}, República Dominicana"
    return ubicacion_fmt, provincia, ciudad


def normalizar_modalidad_computrabajo(texto: str) -> str:
    low = _sin_acentos((texto or "").lower())
    if "presencial y remoto" in low or "hibrid" in low or "semipresencial" in low:
        return "Híbrido"
    if "remoto" in low or "teletrabajo" in low or "desde casa" in low:
        return "Remoto"
    return "Presencial"


def normalizar_horario_computrabajo(texto: str, employment_type: str = "") -> str:
    low = _sin_acentos(f"{texto} {employment_type}".lower())
    if "medio tiempo" in low or "part_time" in low or "part time" in low:
        return "Medio Tiempo"
    if "por horas" in low:
        return "Por Horas"
    if "pasantia" in low or "aprendizaje" in low or "intern" in low:
        return "Pasantía"
    if "freelance" in low or "tempor" in low or "obra" in low:
        return "Temporal / Proyecto"
    return "Tiempo Completo"


def extraer_id_computrabajo(url_oferta: str, data_id: str = "") -> str:
    """Obtiene el ID hexadecimal de 32 caracteres de Computrabajo o un slug estable."""
    if data_id and re.match(r"^[A-Fa-f0-9]{16,40}$", data_id.strip()):
        return data_id.strip().upper()
    m = re.search(r"-([A-Fa-f0-9]{20,40})(?:[?#]|$)", str(url_oferta or ""))
    if m:
        return m.group(1).upper()
    return (data_id or str(abs(hash(url_oferta)))).strip()


def _extraer_jobposting_jsonld(soup: BeautifulSoup) -> Dict[str, Any]:
    """Extrae el nodo `@type: JobPosting` desde los scripts JSON-LD de la ficha."""
    for sc in soup.select('script[type="application/ld+json"]'):
        raw = sc.string or sc.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        nodos = data.get("@graph", [data]) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for nodo in nodos:
            if isinstance(nodo, dict) and nodo.get("@type") == "JobPosting":
                return nodo
    return {}


def _localizar_bloque_principal_oferta(soup: BeautifulSoup):
    """Selecciona el bloque principal de la oferta (`div[div-link='oferta']`), evitando banners ocultos y 'Ofertas similares'."""
    direct = soup.select_one("div[div-link='oferta']")
    if direct:
        return direct

    for container in soup.select("div[description-offer], div.box_detail"):
        if container.has_attr("already-applied-box-info"):
            continue
        for blk in container.select("div.mb40.pb40.bb1, div[div-link='oferta'], div[div-link='offer']"):
            if blk.select_one("p.mbB, ul.disc, span.tag.base.mb10"):
                return blk
        if container.select_one("p.mbB, ul.disc, span.tag.base.mb10"):
            return container
    return soup


def _extraer_ubicacion_detalle_soup(soup: BeautifulSoup) -> str:
    """Extrae ubicación (`Ciudad, Provincia`) desde la cabecera o barra lateral cuando el listado/JSON-LD no la trae."""
    res = soup.select_one("div.box_resume")
    if res:
        for p in res.select("p.fs16"):
            txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True))
            if "," in txt and not txt.lower().startswith("importante empresa"):
                return txt
    h1 = soup.select_one("h1")
    if h1:
        p_hdr = h1.find_next_sibling("p")
        if p_hdr:
            txt_hdr = re.sub(r"\s+", " ", p_hdr.get_text(" ", strip=True))
            if " - " in txt_hdr and "," in txt_hdr.rsplit(" - ", 1)[-1]:
                return txt_hdr.rsplit(" - ", 1)[-1].strip()
    return ""


def _extraer_beneficios_de_texto(texto: str) -> List[str]:
    """Extrae una lista breve de beneficios cuando la descripción incluye sección 'Ofrecemos:' o 'Beneficios:'."""
    if not texto:
        return []
    lineas = [ln.strip() for ln in texto.splitlines() if ln.strip()]
    capturando = False
    vio_bullets = False
    beneficios: List[str] = []
    for ln in lineas:
        low = _sin_acentos(ln.lower()).rstrip(":")
        if re.match(r"^(ofrecemos|beneficios|lo que ofrecemos|te ofrecemos)$", low):
            capturando = True
            vio_bullets = False
            continue
        if low.startswith(("ofrecemos:", "beneficios:", "te ofrecemos:")):
            capturando = True
            vio_bullets = False
            cola = ln.split(":", 1)[1].strip()
            if cola:
                for p in re.split(r"[•;\n]+", cola):
                    p = re.sub(r"^[-*•·\s]+", "", p).strip(" .")
                    if 3 <= len(p) <= 140 and p not in beneficios:
                        beneficios.append(p)
            continue
        if capturando:
            es_bullet = bool(re.match(r"^[-*•·]|^\d+[.)]\s", ln))
            if es_bullet:
                vio_bullets = True
            elif vio_bullets:
                break
            item = re.sub(r"^[-*•·\d.)\s]+", "", ln).strip(" .")
            item_low = _sin_acentos(item.lower())
            if re.match(r"^(requisitos|requerimientos|funciones|como aplicar|interesados|ubicacion)\b", item_low):
                break
            if re.match(r"^horario\b", item_low):
                continue
            if 3 <= len(item) <= 140 and item not in beneficios:
                beneficios.append(item)
            if len(beneficios) >= 8:
                break
    return beneficios


def _extraer_requisitos_de_texto(texto: str) -> List[str]:
    """Respaldo para extraer requerimientos desde descripción si el bloque HTML no trajo `ul.disc`."""
    if not texto or "-Requerimientos-" not in texto:
        return []
    parte = texto.split("-Requerimientos-", 1)[1]
    reqs: List[str] = []
    for ln in parte.splitlines():
        item = re.sub(r"^[-*•·\s]+", "", ln).strip()
        if item and item not in reqs:
            reqs.append(item)
    return reqs


def extraer_detalles_oferta(url_oferta: str) -> Dict[str, Any]:
    """Visita la ficha de una oferta en Computrabajo RD y extrae todos los metadatos verificables."""
    detalles: Dict[str, Any] = {
        "descripcion": "",
        "empresa": "",
        "ubicacion_raw": "",
        "salario_raw": "",
        "contrato": "",
        "horario_raw": "",
        "modalidad_raw": "",
        "requisitos": [],
        "conocimientos": [],
        "beneficios": [],
        "palabras_clave": [],
        "fecha_posted_iso": "",
        "fecha_expiracion": "",
        "industria": "",
        "employment_type": "",
        "base_salary": None,
        "job_location": None,
        "url_postular": "",
        "telefono": "",
        "email": "",
    }
    try:
        resp = _http_get(url_oferta, timeout=20)
        if resp.status_code != 200:
            log_warning(f"HTTP {resp.status_code} al consultar detalle de {url_oferta}")
            return detalles

        soup = BeautifulSoup(resp.text, "html.parser")
        jp = _extraer_jobposting_jsonld(soup)

        if jp:
            detalles["fecha_posted_iso"] = str(jp.get("datePosted") or "").strip()
            detalles["fecha_expiracion"] = str(jp.get("validThrough") or "").strip()
            detalles["industria"] = str(jp.get("industry") or "").strip()
            emp_t = jp.get("employmentType")
            detalles["employment_type"] = ", ".join(emp_t) if isinstance(emp_t, list) else str(emp_t or "").strip()
            detalles["base_salary"] = jp.get("baseSalary") if isinstance(jp.get("baseSalary"), dict) else None
            detalles["job_location"] = jp.get("jobLocation") if isinstance(jp.get("jobLocation"), dict) else None
            org = jp.get("hiringOrganization")
            if isinstance(org, dict) and org.get("name"):
                detalles["empresa"] = limpiar_texto(str(org["name"]))

        detalles["ubicacion_raw"] = _extraer_ubicacion_detalle_soup(soup)
        blk = _localizar_bloque_principal_oferta(soup)

        # Tags principales (salario, contrato, horario, modalidad) del bloque principal
        for tag in blk.select("span.tag.base.mb10"):
            t = limpiar_texto(tag.get_text(" ", strip=True))
            if not t:
                continue
            low = _sin_acentos(t.lower())
            if "$" in t or "convenir" in low or "mensual" in low or "anual" in low or "usd" in low:
                if not detalles["salario_raw"]:
                    detalles["salario_raw"] = t
            elif "contrato" in low:
                detalles["contrato"] = t
            elif any(k in low for k in ("tiempo completo", "medio tiempo", "por horas", "pasant", "freelance", "temporal")):
                detalles["horario_raw"] = t
            elif any(k in low for k in ("presencial", "remoto", "hibrid", "teletrabajo")):
                detalles["modalidad_raw"] = t

        # Conocimientos / aptitudes (chips)
        chips: List[str] = []
        for chip in blk.select("span.tag.bg_brand_light"):
            c_txt = limpiar_texto(chip.get_text(" ", strip=True))
            if c_txt and c_txt not in chips:
                chips.append(c_txt)
        detalles["conocimientos"] = chips

        # Requerimientos estructurados (`ul.disc li`)
        reqs: List[str] = []
        for li in blk.select("ul.disc li"):
            r_txt = limpiar_texto(li.get_text(" ", strip=True))
            if r_txt and r_txt not in reqs:
                reqs.append(r_txt)
                if not chips and _sin_acentos(r_txt.lower()).startswith("conocimientos:"):
                    for k_item in r_txt.split(":", 1)[1].split(","):
                        k_clean = k_item.strip()
                        if k_clean and k_clean not in detalles["conocimientos"]:
                            detalles["conocimientos"].append(k_clean)
        detalles["requisitos"] = reqs

        # Palabras clave
        for aux_p in blk.select("p.fc_aux"):
            txt_p = limpiar_texto(aux_p.get_text(" ", strip=True))
            if txt_p.lower().startswith("palabras clave:"):
                kws = txt_p.split(":", 1)[1]
                detalles["palabras_clave"] = [k.strip() for k in kws.split(",") if k.strip()]

        # Descripción limpia del cuerpo (excluyendo p.fc_aux de palabras clave/fecha)
        desc_parts: List[str] = []
        for p_desc in blk.select("p.mbB"):
            clases_p = p_desc.get("class") or []
            if "fc_aux" in clases_p:
                continue
            p_txt = limpiar_texto(str(p_desc))
            if p_txt and not p_txt.lower().startswith("palabras clave:"):
                desc_parts.append(p_txt)
        desc_html_txt = "\n\n".join(desc_parts)
        desc_ld_txt = limpiar_texto(str(jp.get("description") or "")) if jp else ""

        if desc_html_txt and (not desc_ld_txt or len(desc_html_txt) >= 60):
            detalles["descripcion"] = desc_html_txt
        else:
            detalles["descripcion"] = desc_ld_txt or desc_html_txt

        if not detalles["requisitos"] and desc_ld_txt:
            detalles["requisitos"] = _extraer_requisitos_de_texto(desc_ld_txt)

        detalles["beneficios"] = _extraer_beneficios_de_texto(detalles["descripcion"])

        # Enlace directo de postulación del portal si viene en el botón
        btn_apply = soup.select_one("[data-href-offer-apply], [data-href-access]")
        if btn_apply:
            href_ap = str(btn_apply.get("data-href-offer-apply") or btn_apply.get("data-href-access") or "").strip()
            if href_ap:
                detalles["url_postular"] = href_ap

        # Contactos válidos si la empresa los publicó en la descripción
        txt_contacto = f"{detalles['descripcion']}\n" + "\n".join(detalles["requisitos"])
        emails = extraer_emails_validos(txt_contacto)
        tels = extraer_telefonos_validos(txt_contacto)
        if emails:
            detalles["email"] = emails[0]
        if tels:
            detalles["telefono"] = tels[0]

    except Exception as exc:
        log_warning(f"No se pudo leer detalle de {url_oferta}: {exc}")

    return detalles


def extraer_vacantes_de_html(
    html_content: str,
    fetch_details: bool = True,
    fecha_referencia: Optional[datetime] = None,
    fecha_limite: Optional[datetime] = None,
    max_vacantes: int = 0,
) -> Tuple[List[Dict[str, Any]], bool]:
    """Parsea las tarjetas `article.box_offer` de una página de listado en `do.computrabajo.com`."""
    if fecha_referencia is None:
        fecha_referencia = datetime.now()

    soup = BeautifulSoup(html_content, "html.parser")
    tarjetas = soup.select("article.box_offer")
    vacantes: List[Dict[str, Any]] = []
    tarjetas_viejas = 0

    for art in tarjetas:
        if max_vacantes > 0 and len(vacantes) >= max_vacantes:
            break
        link_el = art.select_one("a.js-o-link")
        if not link_el or not link_el.get("href"):
            continue

        href = str(link_el["href"]).split("#")[0].strip()
        url_oferta = urljoin(BASE_URL, href)
        id_oferta = extraer_id_computrabajo(url_oferta, str(art.get("data-id") or art.get("id") or ""))
        puesto = limpiar_texto(link_el.get_text(" ", strip=True))
        if not puesto:
            continue

        # Fecha temprana desde tarjeta para cortar rápidamente si supera `dias_max`
        fecha_card_el = art.select_one("p.fs13.fc_aux")
        fecha_card_txt = limpiar_texto(fecha_card_el.get_text(" ", strip=True)) if fecha_card_el else ""
        dt_card = parsear_fecha_computrabajo(fecha_card_txt, fecha_referencia)
        if fecha_limite and dt_card and dt_card < fecha_limite:
            tarjetas_viejas += 1
            continue

        # Empresa desde tarjeta
        emp_el = art.select_one("a[offer-grid-article-company-url]")
        empresa_card = limpiar_texto(emp_el.get_text(" ", strip=True)) if emp_el else ""
        if not empresa_card:
            p_emp = art.select_one("p.dFlex.vm_fx.fs16")
            if p_emp:
                empresa_card = limpiar_texto(p_emp.get_text(" ", strip=True))

        # Ubicación desde tarjeta (excluye p.dFlex de empresa)
        ubicacion_card = ""
        salario_card = ""
        modalidad_card = ""
        for p_item in art.select("p.fs16.fc_base"):
            clases_p = p_item.get("class") or []
            if "dFlex" in clases_p or p_item.select_one("a[offer-grid-article-company-url]"):
                continue
            txt_p = limpiar_texto(p_item.get_text(" ", strip=True))
            if not txt_p:
                continue
            low_p = _sin_acentos(txt_p.lower())
            if "$" in txt_p or "convenir" in low_p:
                salario_card = txt_p
            elif any(k in low_p for k in ("presencial y remoto", "remoto", "hibrido")):
                modalidad_card = txt_p
            elif not ubicacion_card:
                ubicacion_card = txt_p

        # Salario y modalidad desde <div class="fs13 mt15"><span class="dIB mr10">...
        for tag_card in art.select("div.fs13 span.dIB, div.fs13 > span"):
            txt_t = limpiar_texto(tag_card.get_text(" ", strip=True))
            if not txt_t:
                continue
            low_t = _sin_acentos(txt_t.lower())
            if tag_card.select_one(".i_salary") or "$" in txt_t or "convenir" in low_t or "mensual" in low_t or "anual" in low_t:
                if not salario_card:
                    salario_card = txt_t
            elif tag_card.select_one(".i_home_office") or any(k in low_t for k in ("presencial y remoto", "remoto", "hibrid", "teletrabajo")):
                if not modalidad_card:
                    modalidad_card = txt_t

        apply_card_el = art.select_one("[data-href-offer-apply]")
        url_postular = str(apply_card_el.get("data-href-offer-apply") or "").strip() if apply_card_el else ""

        detalles_ext = extraer_detalles_oferta(url_oferta) if fetch_details else {}
        if fetch_details:
            time.sleep(0.15)

        dt_posted = parsear_fecha_computrabajo(detalles_ext.get("fecha_posted_iso"), fecha_referencia) or dt_card
        if fecha_limite and dt_posted and dt_posted < fecha_limite:
            tarjetas_viejas += 1
            continue

        fecha_pub_iso = dt_posted.strftime("%Y-%m-%d") if dt_posted else fecha_referencia.strftime("%Y-%m-%d")
        empresa_det = (detalles_ext.get("empresa") or "").strip()
        empresa_raw = empresa_det or empresa_card or "Confidencial"
        if empresa_det.lower().startswith("importante empresa") and empresa_card and not empresa_card.lower().startswith("importante empresa"):
            empresa_raw = empresa_card
        empresa_final = normalizar_empresa_resumida(
            empresa_raw,
            puesto=puesto,
        )
        ubicacion_completa, provincia_final, ciudad_final = normalizar_ubicacion_computrabajo(
            ubicacion_card or detalles_ext.get("ubicacion_raw") or "",
            detalles_ext.get("job_location"),
        )
        sueldo_num, salario_mostrado = parsear_sueldo_computrabajo(
            detalles_ext.get("salario_raw") or salario_card,
            detalles_ext.get("base_salary"),
        )
        modalidad_final = normalizar_modalidad_computrabajo(
            detalles_ext.get("modalidad_raw") or modalidad_card
        )
        horario_final = normalizar_horario_computrabajo(
            detalles_ext.get("horario_raw") or "",
            detalles_ext.get("employment_type") or "",
        )

        reqs_list = detalles_ext.get("requisitos") or []
        requisitos_txt = "\n".join(f"- {r}" for r in reqs_list) if reqs_list else ""
        descripcion_final = detalles_ext.get("descripcion") or requisitos_txt or f"{puesto} en {empresa_final} ({ubicacion_completa})."
        resumen_corto = re.sub(r"\s+", " ", descripcion_final)[:260].strip()

        conocimientos = detalles_ext.get("conocimientos") or []
        beneficios_ext = detalles_ext.get("beneficios") or []
        palabras_clave = list(
            dict.fromkeys(
                (detalles_ext.get("palabras_clave") or [])
                + conocimientos
                + [modalidad_final, horario_final]
            )
        )
        etiquetas = list(dict.fromkeys(conocimientos + ([detalles_ext["contrato"]] if detalles_ext.get("contrato") else [])))

        telefono_raw = detalles_ext.get("telefono") or ""
        email_final = detalles_ext.get("email") or "No especificado (Aplicación en portal)"

        sueldo_norm = normalizar_sueldo_resumido(salario_mostrado, num=sueldo_num)
        empresa_norm = normalizar_empresa_resumida(empresa_final, puesto=puesto)
        ubicacion_norm = normalizar_ubicacion_resumida(ubicacion_completa, ciudad_raw=ciudad_final)
        horario_norm = normalizar_horario_resumido(horario_final)
        telefono_norm = normalizar_telefono_resumido(telefono_raw)

        vacante: Dict[str, Any] = {
            "id_oferta": id_oferta,
            "puesto": puesto,
            "empresa": empresa_final,
            "ubicacion": ubicacion_completa,
            "provincia": provincia_final,
            "ciudad": ciudad_final,
            "pais": "República Dominicana",
            "modalidad": modalidad_final,
            "horario": horario_final,
            "salario_mostrado": salario_mostrado,
            "sueldo": sueldo_num,
            "sexo": "No especificado",
            "telefono": telefono_norm,
            "email": email_final,
            "requisitos": reqs_list,
            "beneficios": beneficios_ext,
            "etiquetas": etiquetas,
            "palabras_clave": palabras_clave,
            "resumen_corto": resumen_corto,
            "descripcion": descripcion_final,
            "fecha_publicacion": fecha_pub_iso,
            "url_oferta": url_oferta,
            "url_postular": "",
            "portal": "Computrabajo (do.computrabajo.com)",
            "detalles": {
                "fecha_expiracion": detalles_ext.get("fecha_expiracion") or "",
                "url_postular_portal": detalles_ext.get("url_postular") or url_postular,
                "descripcion_completa": descripcion_final,
                "contrato": detalles_ext.get("contrato") or "",
                "industria": detalles_ext.get("industria") or "",
                "requisitos_educativos": "; ".join(reqs_list),
            },
            "formato_sueldo": sueldo_norm,
            "formato_empresa": empresa_norm,
            "formato_ubicacion": ubicacion_norm,
            "formato_horario": horario_norm,
            "formato_telefono": telefono_norm,
            "formato_distancia": "No calculada",
            "normalizado_con_ia": False,
        }
        vacantes.append(vacante)

    fin_por_antiguedad = (len(tarjetas) > 0 and len(vacantes) == 0 and tarjetas_viejas > 0)
    return vacantes, fin_por_antiguedad


def scrape_vacantes_computrabajo(
    max_paginas: int = 25,
    dias_max: int = 30,
    provincia: Optional[str] = "todas",
    fetch_details: bool = True,
    limite: int = 20000,
) -> List[Dict[str, Any]]:
    """Extrae vacantes recientes de Computrabajo RD paginando cronológicamente (`?by=publicationtime`)."""
    todas_vacantes: List[Dict[str, Any]] = []
    ids_registrados = set()

    fecha_referencia = datetime.now()
    fecha_limite = fecha_referencia - timedelta(days=dias_max)

    slug_prov = normalizar_slug_provincia(provincia)
    url_base = COMPUTRABAJO_UBICACIONES.get(slug_prov, OFERTAS_URL)
    ambito = "Toda República Dominicana" if slug_prov == "todas" else slug_prov

    log_info(f"Conectando a {url_base}...")
    log_info(f"Ámbito: {ambito} | Antigüedad máx: {dias_max} días (desde {fecha_limite.strftime('%Y-%m-%d')})")

    paginas_viejas_consecutivas = 0

    for pagina in range(1, max_paginas + 1):
        if limite > 0 and len(todas_vacantes) >= limite:
            break

        sep = "&" if "?" in url_base else "?"
        url_pagina = f"{url_base}{sep}p={pagina}" if pagina > 1 else url_base
        print(f"\n{Colors.CYAN}--- Pág {pagina}/{max_paginas} de Computrabajo RD ({url_pagina}) ---{Colors.RESET}")

        try:
            resp = _http_get(url_pagina, timeout=20)
            if resp.status_code != 200:
                log_error(f"Error HTTP {resp.status_code} al consultar {url_pagina}")
                break

            restante = max(0, limite - len(todas_vacantes)) if limite > 0 else 0
            vacantes_pag, fin_ant = extraer_vacantes_de_html(
                html_content=resp.text,
                fetch_details=fetch_details,
                fecha_referencia=fecha_referencia,
                fecha_limite=fecha_limite,
                max_vacantes=restante,
            )

            if fin_ant:
                paginas_viejas_consecutivas += 1
                log_info(
                    f"  Pág {pagina}: todas las ofertas superan {dias_max} días "
                    f"({paginas_viejas_consecutivas}/2)."
                )
                if paginas_viejas_consecutivas >= 2:
                    break
                continue

            if not vacantes_pag:
                log_info("No se encontraron más ofertas en la página actual.")
                break

            paginas_viejas_consecutivas = 0
            nuevas = 0
            for v in vacantes_pag:
                vid = v["id_oferta"]
                if vid not in ids_registrados:
                    ids_registrados.add(vid)
                    todas_vacantes.append(v)
                    nuevas += 1
                    if limite > 0 and len(todas_vacantes) >= limite:
                        break

            log_success(f"  Pág {pagina}: {nuevas} vacantes nuevas. Total acumulado: {len(todas_vacantes)}")
            time.sleep(0.35)

        except Exception as exc:
            log_error(f"Excepción al descargar página {pagina}: {exc}")
            break

    return todas_vacantes


def scrape_vacantes_todas_provincias(
    max_paginas_por_provincia: int = 2,
    dias_max: int = 30,
    fetch_details: bool = True,
    limite: int = 20000,
) -> List[Dict[str, Any]]:
    """Recorre todas las provincias principales configuradas en `PROVINCIAS_PRINCIPALES_COMPUTRABAJO`."""
    todas: List[Dict[str, Any]] = []
    ids_vistos = set()

    for idx, prov in enumerate(PROVINCIAS_PRINCIPALES_COMPUTRABAJO, start=1):
        if limite > 0 and len(todas) >= limite:
            break
        restante = (limite - len(todas)) if limite > 0 else 0
        print(f"\n{Colors.CYAN}=== [{idx}/{len(PROVINCIAS_PRINCIPALES_COMPUTRABAJO)}] Provincia: {Colors.BOLD}{prov}{Colors.RESET} ==={Colors.RESET}")
        vacs = scrape_vacantes_computrabajo(
            max_paginas=max_paginas_por_provincia,
            dias_max=dias_max,
            provincia=prov,
            fetch_details=fetch_details,
            limite=restante,
        )
        for v in vacs:
            if v["id_oferta"] not in ids_vistos:
                ids_vistos.add(v["id_oferta"])
                todas.append(v)

    return todas


def main() -> None:
    parser = argparse.ArgumentParser(description="Scraper de vacantes recientes en Computrabajo RD (do.computrabajo.com)")
    parser.add_argument("-p", "--paginas", type=int, default=25, help="Número máximo de páginas a escanear (default: 25)")
    parser.add_argument("-l", "--limite", type=int, default=20000, help="Límite máximo de vacantes (default: 20000, 0 sin límite)")
    parser.add_argument("-d", "--dias", type=int, default=30, help="Antigüedad máxima en días (default: 30)")
    parser.add_argument("--provincia", type=str, default="todas", help="Provincia/demarcación o 'todas' (default: todas)")
    parser.add_argument("--todas-provincias", action="store_true", help="Recorrer cada provincia principal por separado")
    parser.add_argument("-o", "--output", type=str, default=None, help="Ruta del archivo JSON de salida")
    parser.add_argument("--sin-detalles", action="store_true", help="Omitir descarga individual de cada vacante")
    parser.add_argument("--qdrant", action="store_true", default=True, help="Insertar en Qdrant al finalizar (default: True)")
    parser.add_argument("--no-qdrant", dest="qdrant", action="store_false", help="Desactivar inserción en Qdrant")
    parser.add_argument("--recreate", action="store_true", help="Recrear colección en Qdrant antes de insertar")
    parser.add_argument("--ai", dest="ai", action="store_true", default=True, help="Normalizar datos con IA local (default: True)")
    parser.add_argument("--no-ai", dest="ai", action="store_false", help="Desactivar normalización con IA")
    parser.add_argument("--ubicacion-exacta", dest="ubicacion_exacta", action="store_true", default=False, help="Geocodificar con Google Maps e IA")
    parser.add_argument("--no-ubicacion-exacta", dest="ubicacion_exacta", action="store_false", help="Desactivar geolocalización")
    parser.add_argument("--contacto-web", dest="contacto_web", action="store_true", default=True, help="Enriquecer contactos web faltantes (default: True)")
    parser.add_argument("--no-contacto-web", dest="contacto_web", action="store_false", help="Desactivar enriquecimiento de contactos")
    parser.add_argument("--ai-model", type=str, default="maternion/ling-3.0-tiny:8b", help="Modelo de Ollama")
    parser.add_argument("--ai-host", type=str, default="http://localhost:11434", help="Host de Ollama")
    args = parser.parse_args()

    if not args.output:
        default_dir = os.path.dirname(os.path.abspath(__file__))
        if args.todas_provincias:
            args.output = os.path.join(default_dir, "vacantes_computrabajo_todas_provincias.json")
        elif normalizar_slug_provincia(args.provincia) == "todas":
            args.output = os.path.join(default_dir, "vacantes_computrabajo.json")
        else:
            slug = normalizar_slug_provincia(args.provincia).replace("-", "_")
            args.output = os.path.join(default_dir, f"vacantes_computrabajo_{slug}.json")

    print(f"\n{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}  💼 SCRAPER DE VACANTES - COMPUTRABAJO RD (do.computrabajo.com)   {Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}\n")

    fetch_details = not args.sin_detalles
    inicio = time.time()

    if args.todas_provincias:
        vacantes = scrape_vacantes_todas_provincias(
            max_paginas_por_provincia=args.paginas,
            dias_max=args.dias,
            fetch_details=fetch_details,
            limite=args.limite,
        )
        url_usada = f"{OFERTAS_URL} (Crawl por {len(PROVINCIAS_PRINCIPALES_COMPUTRABAJO)} provincias)"
        ambito_guardado = "todas_provincias"
    else:
        vacantes = scrape_vacantes_computrabajo(
            max_paginas=args.paginas,
            dias_max=args.dias,
            provincia=args.provincia,
            fetch_details=fetch_details,
            limite=args.limite,
        )
        url_usada = COMPUTRABAJO_UBICACIONES.get(normalizar_slug_provincia(args.provincia), OFERTAS_URL)
        ambito_guardado = args.provincia

    log_success(f"Extracción completada: {len(vacantes)} vacantes obtenidas en {time.time() - inicio:.2f}s")

    if args.ai and vacantes:
        normalizador = NormalizadorIAVacantes(host=args.ai_host, preferred_model=args.ai_model)
        vacantes = normalizador.normalizar_lote(vacantes)

    if args.ubicacion_exacta and vacantes:
        localizador = LocalizadorUbicacionIA(host=args.ai_host, model=args.ai_model)
        vacantes = localizador.localizar_lote(vacantes)

    if args.contacto_web and vacantes:
        enriquecedor = EnriquecedorContactoWeb()
        vacantes = enriquecedor.enriquecer_lote(vacantes)

    tiempo_total = time.time() - inicio
    fecha_hoy = datetime.now()

    resultado = {
        "metadata": {
            "portal": "Computrabajo República Dominicana",
            "url_origen": url_usada,
            "provincia_busqueda": ambito_guardado,
            "fecha_extraccion": fecha_hoy.isoformat(),
            "antiguedad_maxima_dias": args.dias,
            "fecha_corte_limite": (fecha_hoy - timedelta(days=args.dias)).strftime("%Y-%m-%d"),
            "paginas_escaneadas": args.paginas,
            "total_vacantes": len(vacantes),
            "normalizado_con_ia": bool(args.ai),
            "modelo_ia": args.ai_model if args.ai else None,
            "geolocalizado_con_ia": bool(args.ubicacion_exacta),
            "fecha_geolocalizacion": fecha_hoy.isoformat() if args.ubicacion_exacta else None,
            "tiempo_segundos": round(tiempo_total, 2),
        },
        "vacantes": vacantes,
    }

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(resultado, f, ensure_ascii=False, indent=2)

    print(f"\n{Colors.BOLD}{Colors.GREEN}======================= RESUMEN DE EXTRACCIÓN ======================={Colors.RESET}")
    log_success(f"Total de vacantes estructuradas: {Colors.BOLD}{len(vacantes)}{Colors.RESET}")
    log_success(f"Tiempo de ejecución: {tiempo_total:.2f} segundos")
    log_success(f"Archivo guardado en: {Colors.BOLD}{args.output}{Colors.RESET}")

    if args.qdrant and vacantes:
        log_info("Iniciando inserción automática en Qdrant mediante Qdrant_fill...")
        try:
            script_qdrant = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Insertar_datos_Qdrant")
            if script_qdrant not in sys.path:
                sys.path.insert(0, script_qdrant)
            from Qdrant_fill import insertar_vacantes_en_qdrant

            total_insertados = insertar_vacantes_en_qdrant(archivo_json=args.output, recreate=args.recreate)
            log_success(f"¡{total_insertados} vacantes indexadas en Qdrant exitosamente!")
        except Exception as exc:
            log_error(f"No se pudo completar la inserción en Qdrant: {exc}")

    print(f"{Colors.BOLD}{Colors.GREEN}====================================================================={Colors.RESET}\n")


if __name__ == "__main__":
    main()
