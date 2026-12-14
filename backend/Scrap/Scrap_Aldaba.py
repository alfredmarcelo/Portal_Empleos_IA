#!/usr/bin/env python3
"""
Scraper de Vacantes Recientes en Aldaba República Dominicana (www.aldaba.com)
=============================================================================
Extrae ofertas recientes de República Dominicana desde
`https://www.aldaba.com/ver_ofertas.php?pais=Rep%FAblica%20Dominicana&oby=dt&lang=es`
(y listados por ciudad/provincia), recorre bloques `<tbody onclick="...detalle_of.php...">`
y consulta `detalle_of.php?oferta=<ID>&lang=es` para extraer JSON-LD (`JobPosting`),
tabla de condiciones laborales, habilidades sugeridas, requisitos indispensables y beneficios.

Estructura un JSON homogéneo compatible con `Scrap_Chiripas.py`, `Scrap_TrabajosDiarios.py`,
`Scrap_Computrabajo.py`, `localizador_ubicacion.py`, `enriquecedor_contacto.py` y `Qdrant_fill.py`.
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
from urllib.parse import quote, urljoin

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


BASE_URL = "https://www.aldaba.com"
PAIS_RD_ISO = quote("República Dominicana", encoding="iso-8859-1")
OFERTAS_URL = f"{BASE_URL}/ver_ofertas.php?pais={PAIS_RD_ISO}&oby=dt&lang=es"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "es-DO,es;q=0.9,en;q=0.8",
    "Referer": f"{BASE_URL}/",
}

# Ciudades/demarcaciones de RD verificadas en est_ofertas_geo.php de Aldaba
ALDABA_CIUDADES_RD: Dict[str, str] = {
    "todas": "",
    "distrito-nacional": "Santo Domingo",
    "santo-domingo": "Santo Domingo",
    "santo-domingo-este": "Santo Domingo Este",
    "santo-domingo-oeste": "Santo Domingo Oeste",
    "santo-domingo-norte": "Santo Domingo Norte",
    "boca-chica": "Boca Chica",
    "pedro-brand": "Pedro Brand",
    "santiago": "Santiago de los Caballeros",
    "la-altagracia": "Punta Cana",
    "punta-cana": "Punta Cana",
    "bavaro": "Bávaro",
    "higuey": "Higüey",
    "la-romana": "La Romana",
    "la-vega": "La Vega",
    "constanza": "Constanza",
    "jarabacoa": "Jarabacoa",
    "san-cristobal": "San Cristóbal",
    "puerto-plata": "Puerto Plata",
    "sosua": "Sosúa",
    "san-pedro-de-macoris": "San Pedro de Macorís",
    "monsenor-nouel": "Bonao",
    "bonao": "Bonao",
    "samana": "Samaná",
    "las-terrenas": "Las Terrenas",
    "maria-trinidad-sanchez": "Nagua",
    "nagua": "Nagua",
    "barahona": "Barahona",
    "duarte": "San Francisco de Macorís",
    "san-francisco-de-macoris": "San Francisco de Macorís",
    "azua": "Azua",
    "el-seibo": "El Seibo",
    "espaillat": "Moca",
    "moca": "Moca",
    "hato-mayor": "Hato Mayor",
    "montecristi": "Monte Cristi",
    "monte-plata": "Monte Plata",
    "peravia": "Baní",
    "bani": "Baní",
    "pedernales": "Pedernales",
    "hermanas-mirabal": "Salcedo",
    "baoruco": "Neiba",
    "independencia": "Jimaní",
    "dajabon": "Dajabón",
    "valverde": "Mao",
}

PROVINCIAS_PRINCIPALES_ALDABA: List[str] = [
    "distrito-nacional",
    "santo-domingo-este",
    "santo-domingo-oeste",
    "santiago",
    "punta-cana",
    "bavaro",
    "la-romana",
    "san-pedro-de-macoris",
    "la-vega",
    "puerto-plata",
    "san-cristobal",
    "san-francisco-de-macoris",
]

TELEFONOS_SOPORTE_ALDABA = {"8299561202", "18299561202", "34910059609", "541152541365", "525594357415"}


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
    """Limpia etiquetas HTML, saltos de línea repetidos y entidades HTML preservando spans/enlaces en línea."""
    if not texto:
        return ""
    limpio = html.unescape(texto)
    if "<" in limpio and ">" in limpio:
        limpio = re.sub(r"<br\s*/?>", "\n", limpio, flags=re.IGNORECASE)
        limpio = re.sub(r"</(?:p|div|li|tr|h[1-6])>", "\n", limpio, flags=re.IGNORECASE)
        limpio = BeautifulSoup(limpio, "html.parser").get_text("")
    limpio = re.sub(r"\r\n|\r", "\n", limpio)
    limpio = re.sub(r"[ \t]+", " ", limpio)
    limpio = re.sub(r"\n[ \t]+", "\n", limpio)
    limpio = re.sub(r"\n{3,}", "\n\n", limpio)
    return limpio.strip()


def _decodificar_html_aldaba(resp) -> str:
    """Aldaba sirve HTML en Windows-1252 / ISO-8859-1; decodifica bytes preservando tildes y guiones."""
    raw_bytes = getattr(resp, "content", b"") or b""
    head_low = raw_bytes[:1500].decode("ascii", errors="ignore").lower()
    if "charset=utf-8" in head_low or 'charset="utf-8"' in head_low:
        return raw_bytes.decode("utf-8", errors="replace")
    return raw_bytes.decode("cp1252", errors="replace")


_HTTP_SESSION = None
_SESION_ES_LISTA = False


def _get_http_session():
    """Retorna una sesión HTTP reutilizable (preferentemente `curl_cffi` impersonando Chrome)."""
    global _HTTP_SESSION, _SESION_ES_LISTA
    if _HTTP_SESSION is None:
        if _USA_CURL_CFFI:
            _HTTP_SESSION = requests.Session(impersonate="chrome")
        else:
            _HTTP_SESSION = requests.Session()
        _SESION_ES_LISTA = False
    return _HTTP_SESSION


def _http_get(url: str, timeout: int = 20, reintentos: int = 2):
    """Ejecuta GET HTTP sobre Aldaba manteniendo sesión en español."""
    global _SESION_ES_LISTA
    sess = _get_http_session()
    if not _SESION_ES_LISTA:
        _SESION_ES_LISTA = True
        try:
            kw_init: Dict[str, Any] = {"headers": HEADERS, "timeout": timeout, "allow_redirects": True}
            if _USA_CURL_CFFI:
                kw_init["impersonate"] = "chrome"
            sess.get(f"{BASE_URL}/index.php?lang=es&newg={PAIS_RD_ISO}", **kw_init)
        except Exception:
            pass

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


def normalizar_slug_provincia(provincia: Optional[str]) -> str:
    """Convierte variantes comunes de provincia/ciudad RD a claves de `ALDABA_CIUDADES_RD`."""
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
        "sfm": "san-francisco-de-macoris",
        "spm": "san-pedro-de-macoris",
        "santiago-de-los-caballeros": "santiago",
        "higuey": "higuey",
    }
    slug = aliases.get(raw, raw)
    return slug if slug in ALDABA_CIUDADES_RD else "todas"


def construir_url_listado_aldaba(provincia: Optional[str] = "todas", offset: int = 0) -> str:
    """Construye la URL cronológica (`oby=dt`) de `ver_ofertas.php` en Aldaba RD."""
    slug = normalizar_slug_provincia(provincia)
    ciudad_real = ALDABA_CIUDADES_RD.get(slug, "")
    if ciudad_real:
        ciudad_iso = quote(ciudad_real, encoding="iso-8859-1")
        base = f"{BASE_URL}/ver_ofertas.php?ciudad={ciudad_iso}&pais={PAIS_RD_ISO}&pais_id=do&oby=dt&lang=es"
    else:
        base = OFERTAS_URL
    return f"{base}&offset={offset}" if offset > 0 else base


def parsear_fecha_aldaba(texto: Optional[str], fecha_referencia: datetime) -> Optional[datetime]:
    """
    Convierte fechas de Aldaba a `datetime`:
      - DD-MM-YYYY ('11-12-2026', '11-12-2026 Republicado')
      - ISO ('2026-12-11T...')
    """
    if not texto:
        return None
    s = re.sub(r"\s+", " ", str(texto).strip())
    m_dmy = re.search(r"\b(\d{2})-(\d{2})-(\d{4})\b", s)
    if m_dmy:
        try:
            return datetime(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
        except ValueError:
            pass
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m_iso:
        try:
            return datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            pass
    low = _sin_acentos(s.lower())
    if "hoy" in low:
        return fecha_referencia
    if "ayer" in low:
        return fecha_referencia - timedelta(days=1)
    return None


def parsear_sueldo_aldaba(
    salario_raw: Optional[str],
    base_salary_ld: Optional[Dict[str, Any]] = None,
    desglose_raw: Optional[str] = None,
) -> Tuple[int, str]:
    """
    Normaliza salarios de Aldaba RD:
      - 'Mínimo 18,421 DOP, máximo 29,900 DOP' -> (24160, 'RD$ 18,421 - 29,900')
      - 'Mínimo 25,000 DOP, máximo 30 DOP' -> (25000, 'RD$ 25,000') [protege contra errores de tipeo en máximo < 500]
      - 'A discutir en entrevista' -> (0, 'A convenir')
    """
    txt = re.sub(r"\s+", " ", (salario_raw or "").strip())
    desglose_low = _sin_acentos((desglose_raw or "").lower())
    tiene_comision = "variable" in desglose_low or "comision" in _sin_acentos(txt.lower())

    if not txt or any(k in _sin_acentos(txt.lower()) for k in ("discutir", "convenir", "acordar", "no especificado")):
        if isinstance(base_salary_ld, dict):
            val_obj = base_salary_ld.get("value")
            if isinstance(val_obj, dict):
                v_min = val_obj.get("minValue") or val_obj.get("value")
                v_max = val_obj.get("maxValue")
                try:
                    n_min = int(float(v_min)) if v_min is not None and str(v_min).replace(".", "", 1).isdigit() else 0
                    n_max = int(float(v_max)) if v_max is not None and str(v_max).replace(".", "", 1).isdigit() else 0
                    if n_min >= 500 and n_max > n_min:
                        return int((n_min + n_max) / 2), f"RD$ {n_min:,} - {n_max:,}"
                    if n_min >= 500:
                        return n_min, f"RD$ {n_min:,}"
                except (TypeError, ValueError):
                    pass
        if "variable" in desglose_low:
            return 0, "A convenir + Comisiones"
        return 0, "A convenir"

    es_usd = bool(re.search(r"\b(?:usd|us\$|d[oó]lares?)\b", txt, flags=re.IGNORECASE))
    prefijo = "US$" if es_usd else "RD$"

    nums_str = re.findall(r"\b\d+(?:,\d{3})*(?:\.\d{1,2})?\b", txt)
    valores: List[int] = []
    umbral_min = 100 if es_usd else 500
    for raw_n in nums_str:
        clean_n = raw_n.replace(",", "")
        try:
            v = int(round(float(clean_n)))
            if v >= umbral_min:
                valores.append(v)
        except ValueError:
            pass

    sufijo = " + Comisiones" if tiene_comision else ""
    if len(valores) >= 2 and valores[1] > valores[0]:
        n1, n2 = valores[0], valores[1]
        return int((n1 + n2) / 2), f"{prefijo} {n1:,} - {n2:,}{sufijo}"
    if valores:
        n = valores[0]
        return n, f"{prefijo} {n:,}{sufijo}"

    return 0, ("A convenir + Comisiones" if tiene_comision else "A convenir")


def normalizar_ubicacion_aldaba(
    ubicacion_raw: str,
    job_loc_ld: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str, str]:
    """Limpia cadenas de ubicación de Aldaba ('Distrito Nacional y provincia Santo Domingo', 'Punta Cana y otras ciudades', etc.)."""
    raw = re.sub(r"\s+", " ", (ubicacion_raw or "").strip())
    if not raw and isinstance(job_loc_ld, dict):
        addr = job_loc_ld.get("address") or {}
        if isinstance(addr, dict):
            raw = str(addr.get("addressLocality") or addr.get("addressRegion") or "").strip()

    limpia = re.sub(r"\b(?:y\s+otras\s+ciudades|y\s+provincia(?:\s+santo\s+domingo)?)\b", "", raw, flags=re.IGNORECASE)
    limpia = re.sub(r"\s+", " ", limpia).strip(" ,;-/")

    low = _sin_acentos(limpia.lower())
    if not limpia or "todas" in low or "cualquiera" in low or "remoto" in low:
        return "República Dominicana", "Distrito Nacional", "Santo Domingo"

    # Mapeo explícito de ciudades turísticas/provinciales frecuentes en Aldaba
    ciudad_a_provincia = {
        "punta cana": ("La Altagracia", "Punta Cana"),
        "bavaro": ("La Altagracia", "Bávaro"),
        "higuey": ("La Altagracia", "Higüey"),
        "distrito nacional": ("Distrito Nacional", "Santo Domingo de Guzmán"),
        "santo domingo de guzman": ("Distrito Nacional", "Santo Domingo de Guzmán"),
        "santo domingo este": ("Santo Domingo", "Santo Domingo Este"),
        "santo domingo oeste": ("Santo Domingo", "Santo Domingo Oeste"),
        "santo domingo norte": ("Santo Domingo", "Santo Domingo Norte"),
        "boca chica": ("Santo Domingo", "Boca Chica"),
        "pedro brand": ("Santo Domingo", "Pedro Brand"),
        "los alcarrizos": ("Santo Domingo", "Los Alcarrizos"),
        "santiago": ("Santiago", "Santiago de los Caballeros"),
        "la romana": ("La Romana", "La Romana"),
        "san pedro de macoris": ("San Pedro de Macorís", "San Pedro de Macorís"),
        "puerto plata": ("Puerto Plata", "Puerto Plata"),
        "sosua": ("Puerto Plata", "Sosúa"),
        "la vega": ("La Vega", "La Vega"),
        "jarabacoa": ("La Vega", "Jarabacoa"),
        "constanza": ("La Vega", "Constanza"),
        "san cristobal": ("San Cristóbal", "San Cristóbal"),
        "haina": ("San Cristóbal", "Haina"),
        "san francisco de macoris": ("Duarte", "San Francisco de Macorís"),
        "bonao": ("Monseñor Nouel", "Bonao"),
        "bani": ("Peravia", "Baní"),
        "moca": ("Espaillat", "Moca"),
        "nagua": ("María Trinidad Sánchez", "Nagua"),
        "las terrenas": ("Samaná", "Las Terrenas"),
        "samana": ("Samaná", "Samaná"),
        "barahona": ("Barahona", "Barahona"),
        "azua": ("Azua", "Azua"),
        "mao": ("Valverde", "Mao"),
        "cotui": ("Sánchez Ramírez", "Cotuí"),
        "hato mayor": ("Hato Mayor", "Hato Mayor"),
        "el seibo": ("El Seibo", "El Seibo"),
        "monte plata": ("Monte Plata", "Monte Plata"),
        "dajabon": ("Dajabón", "Dajabón"),
        "salcedo": ("Hermanas Mirabal", "Salcedo"),
    }
    for clave, (prov, ciu) in ciudad_a_provincia.items():
        if clave in low:
            fmt = f"{ciu}, {prov}" if ciu.lower() != prov.lower() else f"{ciu}, República Dominicana"
            return fmt, prov, ciu

    if "," in limpia:
        partes = [p.strip() for p in limpia.split(",") if p.strip()]
        ciudad = partes[0]
        provincia = partes[1] if len(partes) > 1 else ciudad
    else:
        ciudad = limpia
        provincia = limpia

    fmt = f"{ciudad}, {provincia}" if ciudad.lower() != provincia.lower() else f"{ciudad}, República Dominicana"
    return fmt, provincia, ciudad


def normalizar_modalidad_aldaba(texto: str) -> str:
    low = _sin_acentos((texto or "").lower())
    if any(k in low for k in ("semipresencial", "mixed", "hibrid", "presencial y remoto")):
        return "Híbrido"
    if any(k in low for k in ("teletrabajo", "remoto", "remote", "desde casa")):
        return "Remoto"
    return "Presencial"


def normalizar_horario_aldaba(jornada: str, horario: str = "", employment_type: str = "") -> str:
    low = _sin_acentos(f"{jornada} {horario} {employment_type}".lower())
    if any(k in low for k in ("parcial", "medio tiempo", "part_time", "part time")):
        return "Medio Tiempo"
    if "rotativ" in low:
        return "Horario Rotativo"
    if "por horas" in low:
        return "Por Horas"
    if "indiferente" in low and not any(k in low for k in ("completa", "full_time", "lunes")):
        return "Horario Flexible"
    if any(k in low for k in ("pasant", "aprendiz", "intern")):
        return "Pasantía"
    if any(k in low for k in ("tempor", "freelance", "autonomo", "obra")):
        return "Temporal / Proyecto"
    return "Tiempo Completo"


def _extraer_jobposting_jsonld(soup: BeautifulSoup) -> Dict[str, Any]:
    """Extrae el objeto `@type: JobPosting` desde los scripts JSON-LD de `detalle_of.php`."""
    for sc in soup.select('script[type="application/ld+json"]'):
        raw = sc.string or sc.get_text() or ""
        if not raw.strip() or "JobPosting" not in raw:
            continue
        try:
            data = json.loads(raw, strict=False)
        except Exception:
            continue
        nodos = data.get("@graph", [data]) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for nodo in nodos:
            if isinstance(nodo, dict) and nodo.get("@type") == "JobPosting":
                return nodo
    return {}


def _limpiar_bullets(texto: str, max_items: int = 12) -> List[str]:
    """Divide texto con viñetas/saltos en lista limpia sin mutilar números de años de experiencia."""
    if not texto:
        return []
    items: List[str] = []
    for ln in re.split(r"[\n•]+", texto):
        clean = re.sub(r"^(?:[-*•·]+|\d+[.)])\s*", "", ln.strip()).strip(" .")
        clean = re.sub(r"\s+", " ", clean)
        low = _sin_acentos(clean.lower())
        if len(clean) < 3:
            continue
        if low.startswith(("responder, en el formulario de envio", "requiere residencia actual en")):
            continue
        if clean not in items:
            items.append(clean)
        if len(items) >= max_items:
            break
    return items


def extraer_detalles_oferta(url_oferta: str) -> Dict[str, Any]:
    """Visita `detalle_of.php?oferta=<ID>&lang=es` y extrae todos los metadatos de la vacante."""
    detalles: Dict[str, Any] = {
        "descripcion": "",
        "requisitos": [],
        "indispensable": [],
        "beneficios": [],
        "habilidades": [],
        "empresa": "",
        "persona_contacto": "",
        "direccion": "",
        "ciudad_raw": "",
        "area": "",
        "actividad": "",
        "contrato": "",
        "jornada": "",
        "horario_texto": "",
        "modalidad_raw": "",
        "salario_raw": "",
        "desglose_salarial": "",
        "fecha_html": "",
        "fecha_posted_iso": "",
        "fecha_expiracion": "",
        "employment_type": "",
        "base_salary": None,
        "job_location": None,
        "url_postular_portal": "",
        "telefono": "",
        "email": "",
    }
    try:
        resp = _http_get(url_oferta, timeout=20)
        if resp.status_code != 200:
            log_warning(f"HTTP {resp.status_code} al consultar detalle de {url_oferta}")
            return detalles

        html_txt = _decodificar_html_aldaba(resp)
        soup = BeautifulSoup(html_txt, "html.parser")
        jp = _extraer_jobposting_jsonld(soup)

        if jp:
            detalles["fecha_posted_iso"] = str(jp.get("datePosted") or "").strip()
            detalles["fecha_expiracion"] = str(jp.get("validThrough") or "").strip()
            emp_t = jp.get("employmentType")
            detalles["employment_type"] = ", ".join(emp_t) if isinstance(emp_t, list) else str(emp_t or "").strip()
            detalles["base_salary"] = jp.get("baseSalary") if isinstance(jp.get("baseSalary"), dict) else None
            detalles["job_location"] = jp.get("jobLocation") if isinstance(jp.get("jobLocation"), dict) else None
            org = jp.get("hiringOrganization")
            if isinstance(org, dict) and org.get("name"):
                detalles["empresa"] = limpiar_texto(str(org["name"]))

        # Parsear filas clave-valor de la tabla principal (<td>Label</td><td>&nbsp;</td><td>Valor</td>)
        kv: Dict[str, str] = {}
        kv_raw_html: Dict[str, str] = {}
        for tr in soup.select("tr"):
            tds = tr.find_all(["td", "th"], recursive=False)
            if len(tds) < 3:
                continue
            clave_raw = limpiar_texto(tds[0].get_text(" ", strip=True))
            if not clave_raw or len(clave_raw) > 40:
                continue
            val_td = tds[2]
            clave_norm = _sin_acentos(clave_raw.lower()).rstrip(":")
            val_txt = limpiar_texto(str(val_td))
            if clave_norm and val_txt and clave_norm not in kv:
                kv[clave_norm] = val_txt
                kv_raw_html[clave_norm] = str(val_td)

        detalles["fecha_html"] = kv.get("fecha") or kv.get("date") or ""
        detalles["empresa"] = kv.get("empresa") or kv.get("company") or detalles["empresa"]
        detalles["actividad"] = kv.get("actividad") or kv.get("activity") or ""
        detalles["direccion"] = kv.get("direccion") or kv.get("address") or ""
        detalles["persona_contacto"] = kv.get("persona contacto") or kv.get("contact person") or ""
        detalles["ciudad_raw"] = kv.get("ciudad") or kv.get("city") or ""
        area_p = kv.get("area principal") or kv.get("main area") or ""
        otras_a = kv.get("otras areas") or kv.get("other areas") or ""
        detalles["area"] = area_p or otras_a
        detalles["contrato"] = kv.get("contrato") or kv.get("contratos") or kv.get("contract") or ""
        detalles["jornada"] = kv.get("jornada") or kv.get("workday") or ""
        detalles["horario_texto"] = kv.get("horario") or kv.get("schedule") or ""
        detalles["modalidad_raw"] = kv.get("modalidad") or kv.get("mode") or ""
        detalles["salario_raw"] = kv.get("sueldo") or kv.get("salario") or kv.get("salary") or ""
        detalles["desglose_salarial"] = kv.get("desglose") or kv.get("breakdown") or ""

        desc_txt = kv.get("descripcion") or kv.get("description") or ""
        req_txt = kv.get("requisitos") or kv.get("requirements") or ""
        indisp_txt = kv.get("indispensable") or ""
        benef_txt = kv.get("beneficios") or kv.get("benefits") or ""

        detalles["requisitos"] = _limpiar_bullets(req_txt) + [
            r for r in _limpiar_bullets(indisp_txt) if r not in _limpiar_bullets(req_txt)
        ]
        detalles["indispensable"] = _limpiar_bullets(indisp_txt)
        detalles["beneficios"] = _limpiar_bullets(benef_txt)

        desc_ld = limpiar_texto(str(jp.get("description") or "")) if jp else ""
        if desc_txt and req_txt and req_txt not in desc_txt:
            detalles["descripcion"] = f"{desc_txt}\n\nRequisitos:\n{req_txt}"
        else:
            detalles["descripcion"] = desc_txt or desc_ld

        # Habilidades sugeridas (`<span class='tag tagm'>Habilidad <small>9/10</small></span>`)
        habs: List[str] = []
        for sp_tag in soup.select("span.tag.tagm"):
            copia = BeautifulSoup(str(sp_tag), "html.parser")
            for sm in copia.select("small"):
                sm.decompose()
            hab_txt = limpiar_texto(copia.get_text(" ", strip=True))
            if hab_txt and hab_txt not in habs:
                habs.append(hab_txt)
        detalles["habilidades"] = habs

        # Enlace directo de envío de CV en Aldaba
        m_env = re.search(r"enviar_cv_login\.php\?oferta=\d+[^'\"\s]*", html_txt)
        if m_env:
            detalles["url_postular_portal"] = urljoin(f"{BASE_URL}/", m_env.group(0))

        # Contactos publicados únicamente dentro del contenido de la vacante (nunca soporte del footer)
        txt_cuerpo = f"{detalles['descripcion']}\n{req_txt}\n{indisp_txt}\n{benef_txt}"
        for em in extraer_emails_validos(txt_cuerpo):
            if "aldaba.com" not in em.lower():
                detalles["email"] = em
                break
        for tel in extraer_telefonos_validos(txt_cuerpo):
            dig = re.sub(r"\D", "", tel)
            if dig not in TELEFONOS_SOPORTE_ALDABA:
                detalles["telefono"] = tel
                break

    except Exception as exc:
        log_warning(f"No se pudo leer detalle de {url_oferta}: {exc}")

    return detalles


def extraer_vacantes_de_html(
    html_content: str,
    fetch_details: bool = True,
    fecha_referencia: Optional[datetime] = None,
    fecha_limite: Optional[datetime] = None,
    max_vacantes: int = 0,
) -> Tuple[List[Dict[str, Any]], bool, int]:
    """
    Parsea los bloques `<tbody onclick="...detalle_of.php...">` de `ver_ofertas.php`.
    Retorna `(vacantes, fin_por_antiguedad, total_tarjetas_en_pagina)`.
    """
    if fecha_referencia is None:
        fecha_referencia = datetime.now()

    soup = BeautifulSoup(html_content, "html.parser")
    tarjetas = [tb for tb in soup.select("tbody") if "detalle_of.php" in str(tb.get("onclick") or "")]
    if not tarjetas:
        # Respaldo si alguna vista lista filas <tr class="lista">
        tarjetas = [tr for tr in soup.select("tr.lista") if "detalle_of.php" in str(tr.get("onclick") or "")]

    vacantes: List[Dict[str, Any]] = []
    tarjetas_viejas = 0

    for tb in tarjetas:
        if max_vacantes > 0 and len(vacantes) >= max_vacantes:
            break

        m_id = re.search(r"oferta=(\d+)", str(tb.get("onclick") or ""))
        a_tit = tb.select_one("a.ficha[href*='detalle_of.php']")
        if not m_id and a_tit:
            m_id = re.search(r"oferta=(\d+)", str(a_tit.get("href") or ""))
        if not m_id:
            continue

        id_oferta = m_id.group(1)
        url_oferta = f"{BASE_URL}/detalle_of.php?oferta={id_oferta}"
        url_detalle_es = f"{url_oferta}&lang=es"

        puesto = limpiar_texto(a_tit.get_text(" ", strip=True)) if a_tit else ""
        if not puesto:
            h1_card = tb.select_one("h1")
            puesto = limpiar_texto(h1_card.get_text(" ", strip=True)) if h1_card else ""
        if not puesto:
            continue

        # Datos preliminares desde la tarjeta de listado
        empresa_card = ""
        ubicacion_card = ""
        jornada_card = ""
        area_card = ""
        tr_tit = tb.select_one("tr.titulo")
        if tr_tit:
            h3_emp = tr_tit.select_one("h3")
            empresa_card = limpiar_texto(h3_emp.get_text(" ", strip=True)) if h3_emp else ""
            h2_ubi = tr_tit.select_one("h2")
            ubicacion_card = limpiar_texto(h2_ubi.get_text(" ", strip=True)) if h2_ubi else ""
            tds_t = tr_tit.find_all("td", recursive=False)
            if len(tds_t) >= 4:
                jornada_card = limpiar_texto(tds_t[3].get_text(" ", strip=True))
            if len(tds_t) >= 5:
                area_card = limpiar_texto(tds_t[4].get_text(" ", strip=True))

        txt_card = tb.get_text(" ", strip=True)
        m_fecha = re.search(r"\b(\d{2}-\d{2}-\d{4})\b", txt_card)
        dt_card = parsear_fecha_aldaba(m_fecha.group(1), fecha_referencia) if m_fecha else None
        if fecha_limite and dt_card and dt_card < fecha_limite:
            tarjetas_viejas += 1
            continue

        detalles_ext = extraer_detalles_oferta(url_detalle_es) if fetch_details else {}
        if fetch_details:
            time.sleep(0.12)

        dt_detalle = parsear_fecha_aldaba(detalles_ext.get("fecha_html"), fecha_referencia) or parsear_fecha_aldaba(
            detalles_ext.get("fecha_posted_iso"), fecha_referencia
        )
        dt_posted = dt_card or dt_detalle
        if fecha_limite and dt_posted and dt_posted < fecha_limite:
            tarjetas_viejas += 1
            continue

        fecha_pub_iso = dt_posted.strftime("%Y-%m-%d") if dt_posted else fecha_referencia.strftime("%Y-%m-%d")

        empresa_raw = detalles_ext.get("empresa") or empresa_card or "Confidencial"
        if empresa_raw.lower() == "confidencial" and empresa_card and empresa_card.lower() != "confidencial":
            empresa_raw = empresa_card
        empresa_final = normalizar_empresa_resumida(empresa_raw, puesto=puesto)

        ubicacion_completa, provincia_final, ciudad_final = normalizar_ubicacion_aldaba(
            detalles_ext.get("ciudad_raw") or ubicacion_card,
            detalles_ext.get("job_location"),
        )
        sueldo_num, salario_mostrado = parsear_sueldo_aldaba(
            detalles_ext.get("salario_raw"),
            detalles_ext.get("base_salary"),
            detalles_ext.get("desglose_salarial"),
        )
        modalidad_final = normalizar_modalidad_aldaba(detalles_ext.get("modalidad_raw") or "")
        horario_final = normalizar_horario_aldaba(
            detalles_ext.get("jornada") or jornada_card,
            detalles_ext.get("horario_texto") or "",
            detalles_ext.get("employment_type") or "",
        )

        reqs_list = detalles_ext.get("requisitos") or []
        beneficios_list = detalles_ext.get("beneficios") or []
        habilidades = detalles_ext.get("habilidades") or []
        area_final = detalles_ext.get("area") or area_card or ""

        desc_fallback = f"{puesto} en {empresa_final} ({ubicacion_completa})."
        descripcion_final = detalles_ext.get("descripcion") or desc_fallback
        resumen_corto = re.sub(r"\s+", " ", descripcion_final)[:260].strip()

        etiquetas = list(
            dict.fromkeys(
                habilidades
                + ([detalles_ext["contrato"]] if detalles_ext.get("contrato") else [])
                + ([area_final] if area_final else [])
            )
        )
        palabras_clave = list(
            dict.fromkeys(habilidades + ([area_final] if area_final else []) + [modalidad_final, horario_final])
        )

        telefono_norm = normalizar_telefono_resumido(detalles_ext.get("telefono") or "")
        email_final = detalles_ext.get("email") or "No especificado (Aplicación en portal)"

        sueldo_norm = normalizar_sueldo_resumido(salario_mostrado, num=sueldo_num)
        empresa_norm = normalizar_empresa_resumida(empresa_final, puesto=puesto)
        ubicacion_norm = normalizar_ubicacion_resumida(ubicacion_completa, ciudad_raw=ciudad_final)
        horario_norm = normalizar_horario_resumido(detalles_ext.get("horario_texto") or horario_final)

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
            "beneficios": beneficios_list,
            "etiquetas": etiquetas,
            "palabras_clave": palabras_clave,
            "resumen_corto": resumen_corto,
            "descripcion": descripcion_final,
            "fecha_publicacion": fecha_pub_iso,
            "url_oferta": url_oferta,
            "url_postular": "",
            "portal": "Aldaba (aldaba.com)",
            "detalles": {
                "fecha_expiracion": detalles_ext.get("fecha_expiracion") or "",
                "url_postular_portal": detalles_ext.get("url_postular_portal") or f"{BASE_URL}/enviar_cv_login.php?oferta={id_oferta}&f=1",
                "descripcion_completa": descripcion_final,
                "contrato": detalles_ext.get("contrato") or "",
                "industria": detalles_ext.get("actividad") or "",
                "area": area_final,
                "direccion": detalles_ext.get("direccion") or "",
                "persona_contacto": detalles_ext.get("persona_contacto") or "",
                "desglose_salarial": detalles_ext.get("desglose_salarial") or "",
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
    return vacantes, fin_por_antiguedad, len(tarjetas)


def scrape_vacantes_aldaba(
    max_paginas: int = 30,
    dias_max: int = 30,
    provincia: Optional[str] = "todas",
    fetch_details: bool = True,
    limite: int = 20000,
) -> List[Dict[str, Any]]:
    """Extrae vacantes recientes de Aldaba RD paginando por `offset` cronológico (`oby=dt`)."""
    todas_vacantes: List[Dict[str, Any]] = []
    ids_registrados = set()

    fecha_referencia = datetime.now()
    fecha_limite = fecha_referencia - timedelta(days=dias_max)
    slug_prov = normalizar_slug_provincia(provincia)
    ambito = "Toda República Dominicana" if slug_prov == "todas" else ALDABA_CIUDADES_RD.get(slug_prov, slug_prov)

    log_info(f"Conectando a {construir_url_listado_aldaba(slug_prov, 0)}...")
    log_info(f"Ámbito: {ambito} | Antigüedad máx: {dias_max} días (desde {fecha_limite.strftime('%Y-%m-%d')})")

    offset = 0
    paginas_viejas_consecutivas = 0

    for pagina in range(1, max_paginas + 1):
        if limite > 0 and len(todas_vacantes) >= limite:
            break

        url_pagina = construir_url_listado_aldaba(slug_prov, offset=offset)
        print(f"\n{Colors.CYAN}--- Pág {pagina}/{max_paginas} de Aldaba RD (offset={offset}) ---{Colors.RESET}")

        try:
            resp = _http_get(url_pagina, timeout=25)
            if resp.status_code != 200:
                log_error(f"Error HTTP {resp.status_code} al consultar {url_pagina}")
                break

            html_txt = _decodificar_html_aldaba(resp)
            restante = max(0, limite - len(todas_vacantes)) if limite > 0 else 0
            vacantes_pag, fin_ant, total_cards = extraer_vacantes_de_html(
                html_content=html_txt,
                fetch_details=fetch_details,
                fecha_referencia=fecha_referencia,
                fecha_limite=fecha_limite,
                max_vacantes=restante,
            )

            if total_cards == 0:
                log_info("No se encontraron más ofertas en la página actual.")
                break

            if fin_ant:
                paginas_viejas_consecutivas += 1
                log_info(f"  Pág {pagina}: todas las ofertas superan {dias_max} días ({paginas_viejas_consecutivas}/2).")
                if paginas_viejas_consecutivas >= 2:
                    break
                offset += total_cards
                continue

            if not vacantes_pag:
                log_info("No se extrajeron ofertas nuevas en la página actual.")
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
            offset += total_cards
            time.sleep(0.25)

        except Exception as exc:
            log_error(f"Excepción al descargar página {pagina}: {exc}")
            break

    return todas_vacantes


def scrape_vacantes_todas_provincias(
    max_paginas_por_provincia: int = 3,
    dias_max: int = 30,
    fetch_details: bool = True,
    limite: int = 20000,
) -> List[Dict[str, Any]]:
    """Recorre todas las demarcaciones principales de RD en `PROVINCIAS_PRINCIPALES_ALDABA`."""
    todas: List[Dict[str, Any]] = []
    ids_vistos = set()

    for idx, prov in enumerate(PROVINCIAS_PRINCIPALES_ALDABA, start=1):
        if limite > 0 and len(todas) >= limite:
            break
        restante = (limite - len(todas)) if limite > 0 else 0
        print(f"\n{Colors.CYAN}=== [{idx}/{len(PROVINCIAS_PRINCIPALES_ALDABA)}] Ciudad/Provincia: {Colors.BOLD}{prov}{Colors.RESET} ==={Colors.RESET}")
        vacs = scrape_vacantes_aldaba(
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
    parser = argparse.ArgumentParser(description="Scraper de vacantes recientes en Aldaba RD (www.aldaba.com)")
    parser.add_argument("-p", "--paginas", type=int, default=30, help="Número máximo de páginas a escanear (default: 30, ~7 ofertas/pág)")
    parser.add_argument("-l", "--limite", type=int, default=20000, help="Límite máximo de vacantes (default: 20000, 0 sin límite)")
    parser.add_argument("-d", "--dias", type=int, default=30, help="Antigüedad máxima en días (default: 30)")
    parser.add_argument("--provincia", type=str, default="todas", help="Provincia/ciudad RD o 'todas' (default: todas)")
    parser.add_argument("--todas-provincias", action="store_true", help="Recorrer cada ciudad/provincia principal por separado")
    parser.add_argument("-o", "--output", type=str, default=None, help="Ruta del archivo JSON de salida")
    parser.add_argument("--sin-detalles", action="store_true", help="Omitir descarga individual de `detalle_of.php`")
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
            args.output = os.path.join(default_dir, "vacantes_aldaba_todas_provincias.json")
        elif normalizar_slug_provincia(args.provincia) == "todas":
            args.output = os.path.join(default_dir, "vacantes_aldaba.json")
        else:
            slug = normalizar_slug_provincia(args.provincia).replace("-", "_")
            args.output = os.path.join(default_dir, f"vacantes_aldaba_{slug}.json")

    print(f"\n{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}     💼 SCRAPER DE VACANTES - ALDABA RD (www.aldaba.com)           {Colors.RESET}")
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
        url_usada = f"{OFERTAS_URL} (Crawl por {len(PROVINCIAS_PRINCIPALES_ALDABA)} demarcaciones)"
        ambito_guardado = "todas_provincias"
    else:
        vacantes = scrape_vacantes_aldaba(
            max_paginas=args.paginas,
            dias_max=args.dias,
            provincia=args.provincia,
            fetch_details=fetch_details,
            limite=args.limite,
        )
        url_usada = construir_url_listado_aldaba(args.provincia, 0)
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
            "portal": "Aldaba República Dominicana",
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
