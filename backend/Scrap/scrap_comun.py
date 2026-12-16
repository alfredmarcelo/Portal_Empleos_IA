"""
Utilidades compartidas para scrapers de empleos (RD locales y remotos US/LATAM/Worldwide).

Centraliza:
- Sesión HTTP estándar con reintentos corteses (respetando bloqueos anti-bot sin evadirlos)
- Parseo de fechas ISO / UNIX / RFC-2822 / relativas en español e inglés
- Extracción limpia de HTML y bloques schema.org `JobPosting` (JSON-LD)
- Validación de elegibilidad para candidatos en República Dominicana (vacantes remotas)
- Normalización uniforme de sueldo (RD$ / US$), ubicación, horario, teléfonos y formato JSON
- Escritura atómica, deduplicación, CLI estándar y puente opcional `--ai` / `--qdrant`
"""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import html as html_lib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

SCRAP_DIR = os.path.dirname(os.path.abspath(__file__))
QDRANT_FILL_DIR = os.path.join(SCRAP_DIR, "Insertar_datos_Qdrant")
for _ruta in (SCRAP_DIR, QDRANT_FILL_DIR):
    if _ruta not in sys.path:
        sys.path.insert(0, _ruta)

from normalizador_ia import (
    NormalizadorIAVacantes,
    extraer_telefonos_rd,
    normalizar_empresa_resumida,
    normalizar_horario_resumido,
    normalizar_sueldo_resumido,
    normalizar_telefono_resumido,
    normalizar_ubicacion_resumida,
)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-DO,es;q=0.9,en-US;q=0.8,en;q=0.7",
}

_ANTI_BOT_MARCADORES = (
    "just a moment",
    "verify you are human",
    "verifica que eres humano",
    "challenges.cloudflare.com",
    "cf-turnstile",
    "attention required! | cloudflare",
    "verificación de seguridad en curso",
)

PROVINCIAS_RD = [
    ("Distrito Nacional", ("distrito nacional", "piantini", "naco", "bella vista", "gazcue", "evaristo morales", "serralles", "zona colonial", "mirador sur", "los cacicazgos", "arroyo hondo", "ensanche julieta", "villa juana", "ensanche la fe")),
    ("Santo Domingo", ("santo domingo", "santo domingo este", "santo domingo oeste", "santo domingo norte", "los alcarrizos", "boca chica", "pedro brand", "guerra", "villa mella", "los mina", "herrera")),
    ("Santiago", ("santiago de los caballeros", "santiago", "tamboril", "villa gonzalez", "licey", "navarrete", "janico")),
    ("La Altagracia", ("higuey", "higüey", "punta cana", "bavaro", "bávaro", "veron", "verón", "la altagracia", "cap cana", "uvero alto")),
    ("La Romana", ("la romana", "casa de campo", "villa hermosa")),
    ("Puerto Plata", ("puerto plata", "sosua", "sosúa", "cabarete", "montellano", "luperon")),
    ("San Cristóbal", ("san cristobal", "san cristóbal", "haina", "bajos de haina", "nigua", "villa altagracia")),
    ("San Pedro de Macorís", ("san pedro de macoris", "san pedro de macorís", "juan dolio", "guayacanes")),
    ("La Vega", ("la vega", "constanza", "jarabacoa")),
    ("Duarte", ("san francisco de macoris", "san francisco de macorís", "duarte", "pimentel", "arenoso")),
    ("Monseñor Nouel", ("bonao", "monsenor nouel", "monseñor nouel", "maimon", "piedra blanca")),
    ("Espaillat", ("moca", "espaillat", "gaspar hernandez")),
    ("Peravia", ("bani", "baní", "peravia")),
    ("Azua", ("azua",)),
    ("Barahona", ("barahona",)),
    ("San Juan", ("san juan", "san juan de la maguana")),
    ("Valverde", ("mao", "valverde", "esperanza")),
    ("Samaná", ("samana", "samaná", "las terrenas", "sanchez")),
    ("Sánchez Ramírez", ("cotui", "cotuí", "sanchez ramirez", "sánchez ramírez")),
    ("Monte Cristi", ("monte cristi", "montecristi", "guayubin")),
    ("María Trinidad Sánchez", ("nagua", "maria trinidad sanchez", "maría trinidad sánchez", "cabrera")),
    ("Monte Plata", ("monte plata", "yamasa", "bayaguana")),
    ("Hato Mayor", ("hato mayor",)),
    ("El Seibo", ("el seibo", "miches")),
    ("Hermanas Mirabal", ("salcedo", "tenares", "hermanas mirabal")),
    ("Dajabón", ("dajabon", "dajabón")),
    ("Santiago Rodríguez", ("sabaneta", "santiago rodriguez", "santiago rodríguez")),
    ("San José de Ocoa", ("ocoa", "san jose de ocoa", "san josé de ocoa")),
    ("Bahoruco", ("neiba", "bahoruco", "baoruco")),
    ("Independencia", ("jimani", "jimaní", "independencia")),
    ("Pedernales", ("pedernales",)),
    ("Elías Piña", ("elias pina", "elías piña", "comendador")),
]

_REMOTO_EXCLUSIONES_ESTRICTAS = (
    "us citizen",
    "u.s. citizen",
    "us residents only",
    "us-only",
    "us only",
    "united states only",
    "must reside in the us",
    "must live in the us",
    "authorized to work in the us",
    "work authorization in the united states",
    "uk only",
    "united kingdom only",
    "eu only",
    "europe only",
    "european union only",
    "emea only",
    "apac only",
    "canada only",
    "spain only",
    "españa",
    "australia only",
    "germany only",
    "india only",
    "philippines only",
    "mexico only",
    "solo méxico",
    "brazil only",
    "colombia only",
    "argentina only",
    "chile only",
)

_REMOTO_INCLUSIONES_RD = (
    "dominican republic",
    "republica dominicana",
    "república dominicana",
    "santo domingo",
    "worldwide",
    "anywhere",
    "global",
    "everywhere",
    "work from anywhere",
    "latam",
    "latin america",
    "latinoamérica",
    "latinoamerica",
    "south america",
    "central america",
    "caribbean",
    "americas",
    "north & south america",
    "remote (global)",
    "remote worldwide",
    "remote latam",
    "en todo el mundo",
    "utc-4",
    "utc-5",
    "est timezone",
)


def crear_sesion(timeout: int = 20, headers_extra: Optional[Dict[str, str]] = None) -> requests.Session:
    """Crea una sesión `requests` reutilizable con timeout y cabeceras estándar."""
    s = requests.Session()
    s.headers.update(DEFAULT_HEADERS)
    if headers_extra:
        s.headers.update(headers_extra)
    s.request_timeout = timeout  # type: ignore[attr-defined]
    return s


def _tiene_bloqueo_antibot(status_code: int, text: str) -> bool:
    if status_code == 403:
        return True
    low = (text or "")[:6000].lower()
    return any(m in low for m in _ANTI_BOT_MARCADORES)


def fetch_text(
    session: requests.Session,
    url: str,
    timeout: Optional[int] = None,
    reintentos: int = 2,
) -> Optional[str]:
    """Obtiene texto HTML/XML/RSS; ante 403 o reto anti-bot se detiene sin evadir."""
    t_out = timeout or getattr(session, "request_timeout", 20)
    for intento in range(reintentos + 1):
        try:
            resp = session.get(url, timeout=t_out)
            if _tiene_bloqueo_antibot(resp.status_code, resp.text):
                print(f"  [!] Acceso bloqueado o reto de seguridad en {url} (HTTP {resp.status_code}). Omitiendo.")
                return None
            if resp.status_code == 404:
                return None
            if resp.status_code in (429, 500, 502, 503, 504) and intento < reintentos:
                time.sleep(1.5 * (intento + 1))
                continue
            resp.raise_for_status()
            return resp.text
        except requests.RequestException as exc:
            if intento >= reintentos:
                print(f"  [!] Error de red en {url}: {exc}")
                return None
            time.sleep(1.2 * (intento + 1))
    return None


def fetch_json(
    session: requests.Session,
    url: str,
    timeout: Optional[int] = None,
    reintentos: int = 2,
) -> Any:
    """Obtiene JSON remoto manejando límites de tasa corteses y errores transitorios."""
    t_out = timeout or getattr(session, "request_timeout", 20)
    for intento in range(reintentos + 1):
        try:
            resp = session.get(url, timeout=t_out, headers={"Accept": "application/json,*/*;q=0.8"})
            if _tiene_bloqueo_antibot(resp.status_code, resp.text):
                print(f"  [!] API protegida o bloqueada en {url} (HTTP {resp.status_code}). Omitiendo.")
                return None
            if resp.status_code in (429, 500, 502, 503, 504) and intento < reintentos:
                time.sleep(1.8 * (intento + 1))
                continue
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as exc:
            if intento >= reintentos:
                print(f"  [!] Error JSON en {url}: {exc}")
                return None
            time.sleep(1.2 * (intento + 1))
    return None


def limpiar_html_texto(raw_html: Any) -> str:
    """Convierte HTML en texto plano legible preservando saltos de párrafo y viñetas."""
    if not raw_html:
        return ""
    s = html_lib.unescape(str(raw_html))
    if "<" not in s and ">" not in s:
        return re.sub(r"\n{3,}", "\n\n", s).strip()
    soup = BeautifulSoup(s, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for li in soup.find_all("li"):
        txt = li.get_text(" ", strip=True)
        if txt:
            li.replace_with(f"\n• {txt}")
    texto = soup.get_text("\n")
    lineas = [re.sub(r"[ \t]+", " ", ln).strip() for ln in texto.splitlines()]
    limpio = "\n".join(ln for ln in lineas if ln)
    return re.sub(r"\n{3,}", "\n\n", limpio).strip()


def limpiar_titulo_puesto(titulo: Any) -> str:
    """Limpia emojis decorativos excesivos y espacios en títulos de vacantes."""
    s = html_lib.unescape(str(titulo or "")).strip()
    s = re.sub(r"^[\W_]+(?=[A-Za-zÁÉÍÓÚÑáéíóúñ0-9])", "", s).strip()
    s = re.sub(r"\s+", " ", s)
    return s or "Puesto de empleo"


def parsear_fecha_iso(raw: Any) -> Tuple[str, Optional[datetime]]:
    """Parsea fechas ISO8601, epoch (segundos/ms), RFC-2822 o relativas -> ('YYYY-MM-DD', dt)."""
    if raw is None or raw == "":
        hoy = datetime.now()
        return hoy.strftime("%Y-%m-%d"), None

    if isinstance(raw, (int, float)) or (isinstance(raw, str) and raw.strip().isdigit()):
        try:
            ts = float(raw)
            if ts > 1e12:
                ts /= 1000.0
            dt = datetime.fromtimestamp(ts)
            return dt.strftime("%Y-%m-%d"), dt
        except (ValueError, OSError, OverflowError):
            pass

    s = str(raw).strip()
    low = s.lower()

    # Relativas en español o inglés
    if low in ("hoy", "today", "just now", "ahora"):
        dt = datetime.now()
        return dt.strftime("%Y-%m-%d"), dt
    if low in ("ayer", "yesterday"):
        dt = datetime.now() - timedelta(days=1)
        return dt.strftime("%Y-%m-%d"), dt
    m_rel = re.search(r"(\d+)\s*(?:h|hora|horas|hour|hours|d|dia|días|dias|day|days|sem|semana|semanas|week|weeks)", low)
    if "hace" in low or "ago" in low:
        if m_rel:
            cant = int(m_rel.group(1))
            u = m_rel.group(0)
            if any(k in u for k in ("sem", "week")):
                dt = datetime.now() - timedelta(days=cant * 7)
            elif any(k in u for k in ("d", "dia", "día", "day")):
                dt = datetime.now() - timedelta(days=cant)
            else:
                dt = datetime.now() - timedelta(hours=cant)
            return dt.strftime("%Y-%m-%d"), dt

    # ISO estándar
    iso_cand = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso_cand)
        dt_naive = dt.replace(tzinfo=None)
        return dt_naive.strftime("%Y-%m-%d"), dt_naive
    except ValueError:
        pass

    m_ymd = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m_ymd:
        try:
            dt = datetime(int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3)))
            return dt.strftime("%Y-%m-%d"), dt
        except ValueError:
            pass

    # RFC-2822 (RSS)
    try:
        dt_rfc = email.utils.parsedate_to_datetime(s)
        if dt_rfc:
            dt_naive = dt_rfc.replace(tzinfo=None)
            return dt_naive.strftime("%Y-%m-%d"), dt_naive
    except Exception:
        pass

    return datetime.now().strftime("%Y-%m-%d"), None


def es_fecha_en_rango(dt: Optional[datetime], dias_max: int) -> bool:
    """Retorna True si no hay fecha explícita o si su antigüedad es <= dias_max."""
    if dt is None or dias_max <= 0:
        return True
    diff = (datetime.now() - dt).days
    return diff <= dias_max


def extraer_email(texto: str) -> str:
    """Extrae el primer correo electrónico válido evitando dominios de ejemplo o imágenes."""
    if not texto:
        return ""
    for m in re.finditer(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", texto):
        em = m.group(0).strip().rstrip(".,;:")
        if not any(b in em.lower() for b in ("example.com", "sentry.io", "wixpress.com", ".png", ".jpg")):
            return em
    return ""


def extraer_telefono_o_wa(texto: str) -> str:
    """Extrae teléfonos RD (809/829/849) desde texto libre o enlaces de WhatsApp."""
    if not texto:
        return ""
    rd_nums = extraer_telefonos_rd(texto)
    if rd_nums:
        return " / ".join(dict.fromkeys(rd_nums[:2]))
    m_wa = re.search(r"(?:wa\.me/|api\.whatsapp\.com/send\?phone=)(\+?[\d]{10,15})", texto, re.IGNORECASE)
    if m_wa:
        dig = re.sub(r"\D", "", m_wa.group(1))
        if len(dig) == 11 and dig.startswith("1") and dig[1:4] in ("809", "829", "849"):
            return f"{dig[1:4]}-{dig[4:7]}-{dig[7:]}"
        if len(dig) == 10 and dig[:3] in ("809", "829", "849"):
            return f"{dig[:3]}-{dig[3:6]}-{dig[6:]}"
        return dig
    return ""


def extraer_json_ld_job_postings(html: str) -> List[Dict[str, Any]]:
    """Extrae todos los bloques JSON-LD con `@type == 'JobPosting'` (incluyendo @graph)."""
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    resultados: List[Dict[str, Any]] = []

    def _recolectar(nodo: Any) -> None:
        if isinstance(nodo, list):
            for el in nodo:
                _recolectar(el)
        elif isinstance(nodo, dict):
            tipo = nodo.get("@type")
            tipos = tipo if isinstance(tipo, list) else [tipo]
            if any(str(t).lower() == "jobposting" for t in tipos if t):
                resultados.append(nodo)
            if "@graph" in nodo:
                _recolectar(nodo["@graph"])

    for sc in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = sc.string or sc.get_text()
        if not raw:
            continue
        try:
            _recolectar(json.loads(raw.strip()))
        except Exception:
            continue
    return resultados


def inferir_provincia_ciudad_rd(texto_ubicacion: str) -> Tuple[str, str]:
    """Determina (provincia, ciudad) de República Dominicana desde una cadena de ubicación."""
    s = str(texto_ubicacion or "").strip()
    low = s.lower()
    for prov, tokens in PROVINCIAS_RD:
        if any(t in low for t in tokens):
            ciudad = s.split(",")[0].strip() if s else prov
            if ciudad.lower() in ("república dominicana", "republica dominicana", "rd", ""):
                ciudad = prov
            return prov, ciudad
    ciudad_clean = re.sub(r",?\s*(Rep[uú]blica\s+Dominicana|RD).*$", "", s, flags=re.I).strip() or "Santo Domingo"
    return "Distrito Nacional" if "distrito" in low else "Santo Domingo", ciudad_clean


_PAISES_EXCLUSIVOS_TITULO = (
    "colombia", "mexico", "méxico", "argentina", "chile", "brazil", "brasil",
    "peru", "perú", "ecuador", "uruguay", "costa rica", "panama", "panamá",
    "guatemala", "el salvador", "honduras", "spain", "españa", "canada",
    "canadá", "uk", "united kingdom", "germany", "france", "india", "poland",
    "philippines", "australia", "us only", "usa only", "united states only",
)


_PAISES_SOLO_EU = (
    "ukraine", "poland", "romania", "bulgaria", "czech", "latvia", "lithuania",
    "estonia", "serbia", "croatia", "albania", "greece", "spain", "españa",
    "portugal", "italy", "france", "germany", "austria", "switzerland", "belgium",
    "netherlands", "sweden", "norway", "finland", "denmark", "ireland",
    "united kingdom", "uk", "hungary", "slovakia", "slovenia", "bosnia",
    "montenegro", "moldova", "armenia", "georgia", "turkey", "türkiye",
    "malta", "kosovo", "luxembourg", "iceland", "cyprus",
)


def es_elegible_para_rd_remoto(
    ubicaciones_texto: str = "",
    applicant_locations: Optional[Iterable[Any]] = None,
    timezone_text: str = "",
    titulo: str = "",
    descripcion: str = "",
) -> Tuple[bool, str]:
    """
    Evalúa si una oferta remota acepta candidatos desde República Dominicana.
    Retorna `(True, etiqueta_ubicacion)` o `(False, '')`.
    """
    locs_lista: List[str] = []
    if applicant_locations:
        for item in applicant_locations:
            if isinstance(item, dict):
                val = item.get("name") or item.get("addressCountry") or ""
            else:
                val = str(item or "")
            val = val.strip()
            if val:
                locs_lista.append(val)

    locs_blob = f"{ubicaciones_texto} {' '.join(locs_lista)} {timezone_text}".lower()
    titulo_low = (titulo or "").lower()
    cabecera = f"{titulo_low} {ubicaciones_texto} {' '.join(locs_lista[:8])}".lower()
    desc_head = (descripcion or "")[:1200].lower()

    tiene_rd = bool(
        re.search(r"\b(dominican republic|rep[uú]blica dominicana|santo domingo|dominicana)\b", f"{locs_blob} {titulo_low}")
        or any(x.upper() == "DO" for x in locs_lista)
    )
    if tiene_rd:
        return True, "Remoto (RD)"

    # Rechazar si el título explícitamente restringe a un único país distinto de RD (ej. "(Colombia, remote)")
    if not re.search(r"\b(latam|latin america|worldwide|global|anywhere)\b", titulo_low):
        for p_excl in _PAISES_EXCLUSIVOS_TITULO:
            if re.search(rf"\b{re.escape(p_excl)}\b", titulo_low):
                return False, ""

    # Regiones amplias que cubren explícitamente a República Dominicana / Americas / UTC-4
    locs_low_items = {x.lower() for x in locs_lista}
    n_eu_o_us = sum(
        1
        for x in locs_lista
        if (
            x.lower().startswith("remote - ")
            or "united states" in x.lower()
            or any(p in x.lower() for p in _PAISES_SOLO_EU)
        )
    )
    locs_solo_us_o_eu = bool(
        re.search(r"\b(europe|european union|emea|united states|u\.s\.|us only|us-only)\b", f"{ubicaciones_texto} {titulo_low}".lower())
        or (len(locs_lista) >= 8 and n_eu_o_us >= (len(locs_lista) * 3) // 4)
    ) and not any(k in locs_blob for k in ("worldwide", "global", "anywhere", "latam", "latin america", "americas"))

    sin_loc_especifica = (
        (not locs_lista or locs_low_items <= {"remote", "remoto", "remote work"})
        and not re.search(r"\b(us|usa|united states|uk|united kingdom|canada|europe|eu|emea|apac)\b", locs_blob)
    )
    es_global = (
        any(k in locs_blob for k in ("worldwide", "anywhere", "global", "everywhere", "work from anywhere"))
        or (len(locs_lista) >= 20 and not locs_solo_us_o_eu)
        or (sin_loc_especifica and any(k in titulo_low for k in ("worldwide", "anywhere", "work from anywhere", "global")))
    )
    es_amer = bool(re.search(r"\bamer\b", locs_blob)) and not re.search(
        r"\b(namer|us only|u\.s\. only|united states only)\b", locs_blob
    )
    es_tz_est = (
        ("eastern time" in locs_blob or "est timezone" in locs_blob or "utc-4" in locs_blob)
        and not any(ex in desc_head for ex in _REMOTO_EXCLUSIONES_ESTRICTAS[:12])
    )
    es_latam = (
        any(k in locs_blob for k in ("latam", "latin america", "latinoamérica", "latinoamerica", "south america", "caribbean", "americas", "north & south america", "utc-4", "est timezone"))
        or es_amer
        or es_tz_est
        or "remoto" in locs_low_items
        or bool(locs_low_items & {"latam", "americas"})
        or (sin_loc_especifica and any(k in titulo_low for k in ("latam", "latin america", "americas")))
    )

    # Rechazar restricciones exclusivas de otro país o región cuando no haya etiqueta RD/Global/LATAM
    if not (es_global or es_latam):
        if any(ex in cabecera for ex in _REMOTO_EXCLUSIONES_ESTRICTAS) or any(ex in desc_head for ex in _REMOTO_EXCLUSIONES_ESTRICTAS[:12]):
            return False, ""
        if locs_lista:
            return False, ""
        if re.search(r"\b(usa|united states|us|ee\.\s*uu\.|canada|uk|united kingdom|europe|spain|españa|germany|france|brazil|mexico|argentina|colombia|chile|india|poland)\b", locs_blob):
            return False, ""
        if not any(k in f"{locs_blob} {titulo_low}" for k in _REMOTO_INCLUSIONES_RD):
            return False, ""

    # Incluso con "remote", verificar candados en descripción inicial (ej. "Must live in the US")
    if not es_latam and any(ex in desc_head for ex in ("us citizen", "u.s. citizen", "must reside in the us", "must be located in the united states", "authorized to work in the united states without")):
        return False, ""

    if es_latam and (
        re.search(r"\b(us|usa|united states|north america|americas|amer)\b", locs_blob)
        or "ee. uu." in locs_blob
    ):
        return True, "Remoto (EE. UU. / LATAM)"
    if es_latam:
        return True, "Remoto (LATAM)"
    if es_global:
        return True, "Remoto (Worldwide)"
    return True, "Remoto (Internacional)"


def construir_salario_estandar(
    min_val: Any = None,
    max_val: Any = None,
    currency: str = "USD",
    unit: str = "",
    texto_raw: str = "",
) -> Tuple[str, int]:
    """Construye `(salario_mostrado, sueldo_int)` preservando divisa (`US$` o `RD$`)."""
    cur = str(currency or "USD").strip().upper()
    pref = "US$" if cur in ("USD", "US$", "US", "") else ("RD$" if cur in ("DOP", "RD$", "RD") else f"{cur}")

    def _to_int(v: Any) -> int:
        if v is None or v == "":
            return 0
        try:
            n = int(round(float(str(v).replace(",", "").strip())))
            return n if n > 0 else 0
        except (ValueError, TypeError):
            return 0

    n_min = _to_int(min_val)
    n_max = _to_int(max_val)

    # Si solo vino texto crudo (ej: "$60k - $80k", "RD$ 35,000", "$2,500 USD")
    if n_min == 0 and n_max == 0 and texto_raw:
        raw = str(texto_raw).strip()
        es_dop = bool(re.search(r"\b(rd\$|dop|pesos)\b|rd\$", raw, re.I))
        es_usd_exp = bool(re.search(r"(us\$|\busd\b|d[oó]lares)", raw, re.I))
        if es_dop:
            pref = "RD$"
        elif es_usd_exp:
            pref = "US$"
        elif pref != "RD$" and "$" in raw:
            pref = "US$"
        # Expandir sufijo 'k' ($60k -> 60000)
        expanded = re.sub(
            r"(\d+(?:\.\d+)?)\s*[kK]\b",
            lambda m: str(int(round(float(m.group(1)) * 1000))),
            raw,
        )
        nums = [int(float(x.replace(",", ""))) for x in re.findall(r"\b\d[\d,]*(?:\.\d+)?\b", expanded)]
        # Filtrar años calendarios o cifras inverosímiles (ej. teléfonos pegados)
        tope = 400000 if pref == "RD$" else 500000
        nums = [x for x in nums if x not in (2024, 2025, 2026, 2027) and 10 <= x <= tope]
        if len(nums) >= 2 and nums[1] >= nums[0]:
            n_min, n_max = nums[0], nums[1]
        elif nums:
            n_min = nums[0]

    # Descartar cifras anómalas (ej. RNC/teléfonos > 500k sin año explícito)
    u_low = str(unit or "").strip().lower()
    es_anual = "year" in u_low or "ano" in str(texto_raw).lower() or "año" in str(texto_raw).lower()
    if not es_anual:
        if n_min > 500000:
            n_min = 0
        if n_max > 500000:
            n_max = 0
    if n_min == 0 and n_max == 0:
        return "A convenir", 0

    if n_min > 0 and n_max > n_min:
        sueldo_num = n_max
        if "hour" in u_low or "/h" in str(texto_raw).lower():
            return f"{pref} {n_min:,} - {n_max:,}/h", sueldo_num
        return f"{pref} {n_min:,} - {n_max:,}", sueldo_num

    val = n_max or n_min
    if ("hour" in u_low or "/h" in str(texto_raw).lower()) and val <= 250:
        return f"{pref} {val:,}/h", val
    return f"{pref} {val:,}", val


def normalizar_horario_estandar(raw_type: Any) -> str:
    """Convierte tipos JSON-LD/API (`FULL_TIME`, `CONTRACTOR`, etc.) a formato de AutoEmpleo."""
    if isinstance(raw_type, list):
        raw_type = " ".join(str(x) for x in raw_type)
    t = str(raw_type or "").strip()
    tl = t.lower().replace("_", " ").replace("-", " ")
    if not tl:
        return "Tiempo Completo"
    if any(k in tl for k in ("part time", "medio tiempo", "media jornada")):
        return "Medio Tiempo"
    if any(k in tl for k in ("intern", "pasantia", "pasantía", "temporary", "temporal", "freelance", "contractor", "contract")):
        return "Tiempo Completo"
    return normalizar_horario_resumido(t)


def inferir_requisitos_basicos(descripcion: str, limite: int = 8) -> List[str]:
    """Extrae viñetas de requisitos clave de la descripción cuando el portal no los separa."""
    if not descripcion:
        return []
    reqs: List[str] = []
    vistos = set()
    for ln in descripcion.splitlines():
        s = re.sub(r"^[\-\*•✅📍💼🔹▪︎]+\s*", "", ln).strip()
        if 12 <= len(s) <= 180 and s.lower() not in vistos:
            if any(k in ln or k in s.lower() for k in ("•", "experiencia", "conocimiento", "ingles", "inglés", "english", "grado", "bachiller", "licencia", "habilidad", "dominio", "years", "experience", "fluent")):
                vistos.add(s.lower())
                reqs.append(s)
                if len(reqs) >= limite:
                    break
    return reqs


def generar_id_estable(prefijo: str, url: str, id_nativo: Any = None) -> str:
    """Genera un identificador único determinista para vacantes de cualquier fuente."""
    if id_nativo is not None and str(id_nativo).strip() not in ("", "None", "null"):
        clean = re.sub(r"[^A-Za-z0-9_-]", "", str(id_nativo).strip())
        if clean:
            return f"{prefijo}_{clean}" if not clean.lower().startswith(prefijo.lower()) else clean
    h = hashlib.md5(str(url).encode("utf-8")).hexdigest()[:10]
    return f"{prefijo}_{h}"


def construir_vacante_estandar(
    *,
    id_oferta: Any,
    puesto: str,
    empresa: str,
    ubicacion: str,
    provincia: str,
    ciudad: str,
    pais: str,
    modalidad: str,
    horario: str,
    salario_mostrado: str,
    sueldo: int,
    descripcion: str,
    fecha_publicacion: str,
    url_oferta: str,
    portal: str,
    url_postular: str = "",
    telefono: str = "",
    email: str = "",
    requisitos: Optional[List[str]] = None,
    beneficios: Optional[List[str]] = None,
    etiquetas: Optional[List[str]] = None,
    palabras_clave: Optional[List[str]] = None,
    fecha_expiracion: str = "",
    contrato: str = "",
    industria: str = "",
    area: str = "",
    requisitos_educativos: str = "",
    sexo: str = "No especificado",
) -> Dict[str, Any]:
    """Construye el diccionario canónico compatible con `vacantes_*.json`, Qdrant y Frontend."""
    puesto_limpio = limpiar_titulo_puesto(puesto)
    empresa_limpia = str(empresa or "").strip() or "Confidencial"
    desc_limpia = limpiar_html_texto(descripcion)
    if not desc_limpia:
        desc_limpia = f"Oportunidad laboral para el puesto de {puesto_limpio} en {empresa_limpia}."

    email_final = email or extraer_email(desc_limpia) or "No especificado"
    tel_final = telefono or extraer_telefono_o_wa(desc_limpia) or "No especificado"

    req_list = [r.strip() for r in (requisitos or []) if r and str(r).strip()]
    if not req_list:
        req_list = inferir_requisitos_basicos(desc_limpia)

    resumen = re.sub(r"\s+", " ", desc_limpia).strip()
    if len(resumen) > 320:
        resumen = resumen[:317].rstrip() + "..."

    tags = list(dict.fromkeys([str(t).strip() for t in (etiquetas or []) if t and str(t).strip()]))
    kws = list(dict.fromkeys([str(k).strip().lower() for k in (palabras_clave or tags) if k and str(k).strip()]))

    fmt_sueldo = normalizar_sueldo_resumido(salario_mostrado, sueldo)
    fmt_empresa = normalizar_empresa_resumida(empresa_limpia, email=email_final, puesto=puesto_limpio)
    fmt_ubicacion = normalizar_ubicacion_resumida(ubicacion, ciudad_raw=ciudad, provincia_raw=provincia)
    fmt_horario = normalizar_horario_resumido(horario)
    fmt_tel = normalizar_telefono_resumido(tel_final)

    return {
        "id_oferta": str(id_oferta),
        "puesto": puesto_limpio,
        "empresa": empresa_limpia,
        "ubicacion": ubicacion or ciudad or provincia or "Santo Domingo",
        "provincia": provincia or "N/A",
        "ciudad": ciudad or "N/A",
        "pais": pais or "República Dominicana",
        "modalidad": modalidad or "Presencial",
        "horario": horario or "Tiempo Completo",
        "salario_mostrado": salario_mostrado or "A convenir",
        "sueldo": int(sueldo or 0),
        "sexo": sexo or "No especificado",
        "telefono": tel_final,
        "email": email_final,
        "requisitos": req_list[:12],
        "beneficios": [str(b).strip() for b in (beneficios or []) if b and str(b).strip()][:10],
        "etiquetas": tags[:10],
        "palabras_clave": kws[:10],
        "resumen_corto": resumen,
        "descripcion": desc_limpia,
        "fecha_publicacion": fecha_publicacion,
        "url_oferta": url_oferta,
        "url_postular": url_postular or url_oferta,
        "portal": portal,
        "detalles": {
            "fecha_expiracion": fecha_expiracion or "No especificada",
            "url_postular_portal": url_postular or url_oferta,
            "descripcion_completa": desc_limpia,
            "contrato": contrato or horario or "Tiempo Completo",
            "industria": industria or "General",
            "area": area or "General",
            "direccion": ubicacion or ciudad or "No especificada",
            "persona_contacto": "No especificado",
            "desglose_salarial": salario_mostrado or "A convenir",
            "requisitos_educativos": requisitos_educativos or "No especificado",
        },
        "formato_sueldo": fmt_sueldo,
        "formato_empresa": fmt_empresa,
        "formato_ubicacion": fmt_ubicacion,
        "formato_horario": fmt_horario,
        "formato_telefono": fmt_tel,
        "formato_distancia": "En línea" if "remoto" in str(modalidad).lower() else "Desconocida",
        "normalizado_con_ia": False,
    }


def enriquecer_con_ia_si_aplica(vacantes: List[Dict[str, Any]], usar_ai: bool) -> List[Dict[str, Any]]:
    """Aplica `NormalizadorIAVacantes` únicamente cuando el usuario solicita `--ai`."""
    if not usar_ai or not vacantes:
        return vacantes
    try:
        norm = NormalizadorIAVacantes()
        for v in vacantes:
            norm.normalizar_vacante(v)
    except Exception as exc:
        print(f"  [!] Aviso: normalización con IA omitida ({exc}).")
    return vacantes


def deduplicar_vacantes(vacantes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Elimina duplicados por `id_oferta` y `url_oferta` preservando el orden."""
    vistas_id = set()
    vistas_url = set()
    resultado: List[Dict[str, Any]] = []
    for v in vacantes:
        vid = str(v.get("id_oferta") or "").strip().lower()
        vurl = str(v.get("url_oferta") or "").strip().rstrip("/").lower()
        if (vid and vid in vistas_id) or (vurl and vurl in vistas_url):
            continue
        if vid:
            vistas_id.add(vid)
        if vurl:
            vistas_url.add(vurl)
        resultado.append(v)
    return resultado


def guardar_vacantes_atomico(
    output_path: str,
    vacantes: List[Dict[str, Any]],
    portal_nombre: str,
    url_origen: str,
    filtros_extra: Optional[Dict[str, Any]] = None,
) -> None:
    """Guarda JSON con estructura estándar `{'metadata': ..., 'vacantes': [...]}` atómicamente."""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    limpias = deduplicar_vacantes(vacantes)
    payload = {
        "metadata": {
            "portal": portal_nombre,
            "url_origen": url_origen,
            "fecha_scraping": datetime.now().isoformat(),
            "total_vacantes": len(limpias),
            "filtros": filtros_extra or {},
        },
        "vacantes": limpias,
    }
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_scrap_", suffix=".json", dir=os.path.dirname(os.path.abspath(output_path)))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, output_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def ejecutar_qdrant_si_aplica(output_path: str, usar_qdrant: bool) -> None:
    """Ejecuta `Qdrant_fill.py` sobre el JSON generado únicamente cuando `--qdrant` está activo."""
    if not usar_qdrant or not os.path.exists(output_path):
        return
    qdrant_script = os.path.join(QDRANT_FILL_DIR, "Qdrant_fill.py")
    if not os.path.exists(qdrant_script):
        print(f"  [!] No se encontró Qdrant_fill.py en {qdrant_script}")
        return
    try:
        subprocess.run([sys.executable, qdrant_script, "-j", output_path], check=False)
    except Exception as exc:
        print(f"  [!] Error invocando Qdrant_fill.py: {exc}")


def normalizar_provincia_filtro(provincia: Optional[str]) -> Optional[str]:
    """Normaliza `--provincia`; ignora valores sentinela como 'todas' o 'all'."""
    if not provincia:
        return None
    s = str(provincia).strip()
    if not s or s.lower() in ("todas", "all", "cualquiera", "ninguna", "none", "null"):
        return None
    return s


def coincide_provincia_filtro(vacante: Dict[str, Any], provincia_filtro: Optional[str]) -> bool:
    """Verifica si una vacante coincide con el filtro `--provincia`, tratando 'todas' como sin filtro."""
    filtro = normalizar_provincia_filtro(provincia_filtro)
    if not filtro:
        return True
    blob = f"{vacante.get('provincia', '')} {vacante.get('ciudad', '')} {vacante.get('ubicacion', '')} {vacante.get('pais', '')}".lower()
    return filtro.lower() in blob


def crear_parser_scraper(
    descripcion: str,
    output_default: str,
    paginas_default: int = 5,
) -> argparse.ArgumentParser:
    """Construye parser CLI uniforme compatible con `ejecutar_todos_los_scraps.py`."""
    parser = argparse.ArgumentParser(description=descripcion)
    parser.add_argument("-d", "--dias", type=int, default=30, help="Máximo días de antigüedad (default: 30)")
    parser.add_argument("-p", "--paginas", type=int, default=paginas_default, help=f"Páginas máximas por fuente (default: {paginas_default})")
    parser.add_argument("-l", "--limite", type=int, default=0, help="Límite máximo de vacantes a extraer (0 = sin límite)")
    parser.add_argument("--provincia", type=str, default=None, help="Filtrar por provincia/zona (opcional)")
    parser.add_argument("--ai", dest="ai", action="store_true", help="Activar normalización extra con Ollama")
    parser.add_argument("--no-ai", dest="ai", action="store_false", help="Desactivar normalización IA (default rápido)")
    parser.set_defaults(ai=False)
    parser.add_argument("--qdrant", dest="qdrant", action="store_true", help="Insertar en Qdrant al finalizar")
    parser.add_argument("--no-qdrant", dest="qdrant", action="store_false", help="No insertar automáticamente en Qdrant")
    parser.set_defaults(qdrant=False)
    parser.add_argument("--contacto-web", dest="contacto_web", action="store_true", help="Compatibilidad CLI")
    parser.add_argument("--no-contacto-web", dest="contacto_web", action="store_false", help="Compatibilidad CLI")
    parser.set_defaults(contacto_web=False)
    parser.add_argument("-o", "--output", type=str, default=output_default, help=f"Ruta archivo JSON (default: {output_default})")
    return parser
