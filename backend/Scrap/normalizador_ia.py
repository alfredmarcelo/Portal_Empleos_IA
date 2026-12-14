#!/usr/bin/env python3
"""
Módulo de Normalización de Vacantes con Inteligencia Artificial (Ollama)
========================================================================
Este módulo toma las vacantes extraídas por los scrapers (TrabajosDiarios, TuEmpleoRD, etc.),
utiliza un modelo de lenguaje en Ollama local (por ejemplo, 'maternion/ling-3.0-tiny:8b' o
'lfm2.5-thinking:latest') para:
  1. Normalizar y estandarizar todos los campos (puesto, empresa, ubicación,
     modalidad, horario, salario, sexo, contactos, requisitos y beneficios).
  2. Redactar una descripción profesional, rica y estructurada creada por la IA
     acorde a lo que expone la vacante.
"""

import os
import sys
import re
import json
import time
import argparse
from typing import List, Dict, Any, Optional

try:
    from curl_cffi import requests
except ImportError:
    import requests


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
    print(f"{Colors.CYAN}ℹ [INFO IA]{Colors.RESET} {msg}")


def log_success(msg: str):
    print(f"{Colors.GREEN}✔ [ÉXITO IA]{Colors.RESET} {msg}")


def log_warning(msg: str):
    print(f"{Colors.YELLOW}⚠ [ALERTA IA]{Colors.RESET} {msg}")


def log_error(msg: str):
    print(f"{Colors.RED}✖ [ERROR IA]{Colors.RESET} {msg}")


def extraer_empresa_de_dominio_email(email: str) -> Optional[str]:
    """
    Analiza el correo electrónico y su dominio para identificar el nombre de la empresa contratante.
    Descarta proveedores públicos genéricos (gmail, hotmail, etc.).
    Ejemplos:
      'contabilidad@almonteyco.com' -> 'Almonteyco'
      'rrhh@cepm.com.do' -> 'CEPM'
      'empleos@bhd.com.do' -> 'BHD'
      'talento@grupomarca.do' -> 'Grupomarca'
      'contacto@hotel-colonial.com' -> 'Hotel Colonial'
    """
    if not email or "@" not in email:
        return None

    email = email.strip()
    partes = email.split("@")
    if len(partes) != 2:
        return None

    usuario, dominio = partes[0].lower(), partes[1].lower()

    dominios_genericos = {
        "gmail.com", "hotmail.com", "yahoo.com", "outlook.com", "live.com",
        "icloud.com", "protonmail.com", "mail.com", "zoho.com", "aol.com",
        "yandex.com", "gmx.com", "tuempleord.do", "trabajosdiarios.com",
        "empleos.com", "interbank.com"
    }

    if dominio in dominios_genericos:
        return None

    # Quitar extensiones de dominio comunes
    d_limpio = re.sub(r'\.(com|org|net|edu|gob)?(\.do|\.es|\.co|\.mx|\.us|\.io)?$', '', dominio)
    d_partes = d_limpio.split(".")
    
    # Descartar subdominios genéricos
    subdominios_a_ignorar = {"mail", "rrhh", "webmail", "reclutamiento", "jobs", "portal", "empleos", "talent", "talento"}
    d_partes = [p for p in d_partes if p not in subdominios_a_ignorar]
    
    if not d_partes:
        return None

    nombre_crudo = d_partes[-1]

    # Si es muy corto (acrónimo como BHD, CGM, CEPM), poner en mayúsculas
    if len(nombre_crudo) <= 4 and nombre_crudo.isalpha():
        return nombre_crudo.upper()

    # Si contiene separadores como guiones
    if "-" in nombre_crudo or "_" in nombre_crudo:
        palabras = re.split(r'[-_]', nombre_crudo)
        return " ".join(p.capitalize() for p in palabras if p)

    return nombre_crudo.capitalize()


def extraer_telefonos_rd(texto: Optional[str]) -> List[str]:
    """
    Extrae números de teléfono y WhatsApp dominicanos válidos (809, 829, 849).
    Soporta formatos: +1 (809) 123-4567, 809-123-4567, 809 123 4567, 8091234567,
    y enlaces de WhatsApp (wa.me, api.whatsapp.com).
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


def normalizar_sueldo_resumido(texto: Any, num: Any = 0) -> str:
    """Normaliza el sueldo a formato compacto consistente ('RD$ 25,000', 'US$ 2,500', o 'A convenir')."""
    s = str(texto or "").strip()
    try:
        val_num = int(float(num)) if num is not None else 0
    except (ValueError, TypeError):
        val_num = 0

    es_usd = bool(re.search(r'(?:us\$|\busd\b)', s, re.IGNORECASE))
    pref = "US$" if es_usd else "RD$"
    min_umbral = 100 if es_usd else 1000

    if s.lower() in ["", "no especificado", "desconocido", "none", "null", "0", "0 dop", "0 usd", "a convenir", "a discutir"]:
        if val_num >= 1000:
            return f"{pref} {val_num:,}"
        return "A convenir"

    # Tarifa por hora explícita en USD (ej. US$ 15/h o US$ 40 - 60/h)
    if es_usd and re.search(r'(?:/\s*hr?\b|an?\s+hour|por\s+hora|hourly)', s, re.IGNORECASE):
        m_hr_r = re.search(
            r'(\d+(?:\.\d{1,2})?)\s*(?:-|–|a|hasta)\s*(?:us\$|\busd\b|\$)?\s*(\d+(?:\.\d{1,2})?)',
            s,
            re.IGNORECASE,
        )
        if m_hr_r:
            return f"US$ {m_hr_r.group(1)} - {m_hr_r.group(2)}/h"
        m_hr = re.search(r'(\d+(?:\.\d{1,2})?)', s)
        if m_hr:
            return f"US$ {m_hr.group(1)}/h"

    # Rango salarial (ej. 20,000 a 35,000 o US$ 1,500 - 3,000)
    m_range = re.search(r'(?:(?:RD|DOP|US)?\$|USD)?\s*([\d,]+)\s*(?:a|-|hasta|–)\s*(?:(?:RD|DOP|US)?\$|USD)?\s*([\d,]+)', s, re.IGNORECASE)
    if m_range:
        try:
            n1 = int(m_range.group(1).replace(',', ''))
            n2 = int(m_range.group(2).replace(',', ''))
            if n1 >= min_umbral and n2 >= min_umbral:
                return f"{pref} {n1:,} - {n2:,}"
        except ValueError:
            pass

    # Monto numérico único
    m_num = re.search(r'(?:(?:RD|DOP|US)?\$|USD)?\s*([\d,]{3,}(?:\.\d{2})?)', s, re.IGNORECASE)
    if m_num:
        try:
            n = int(float(m_num.group(1).replace(',', '')))
            if n >= min_umbral:
                return f"{pref} {n:,}"
        except ValueError:
            pass

    if val_num >= min_umbral:
        return f"{pref} {val_num:,}"

    return "A convenir"


def normalizar_empresa_resumida(empresa_raw: Any, email: str = "", puesto: str = "") -> str:
    """Normaliza el nombre de la empresa a un formato limpio y breve, o 'Confidencial'."""
    if not empresa_raw:
        return "Confidencial"

    e = str(empresa_raw).strip()

    # Quitar extensiones de dominio web
    e = re.sub(r'\.(com|org|net|edu|gob)?(\.do|\.es|\.co|\.mx)?$', '', e, flags=re.IGNORECASE).strip()

    # Quitar sufijos legales societarios
    e_limpio = re.sub(r'[\s,]+(S\.?R\.?L\.?|S\.?A\.?S\.?|S\.?A\.?|INC\.?|C\.?\s*POR\s*A\.?|E\.?I\.?R\.?L\.?)\.?$', '', e, flags=re.IGNORECASE).strip()
    if len(e_limpio) >= 2:
        e = e_limpio

    genericos = {
        "", "confidencial", "empresa confidencial", "no especificado", "no especificada",
        "desconocido", "desconocida", "none", "null", "n/a", "empresa", "empresa de servicios",
        "importante empresa", "reconocida empresa", "prestigiosa empresa"
    }
    el = e.lower()
    if el in genericos or any(k in el for k in ["proveedor público", "proveedor publico", "no disponible", "ninguna (", "ninguno ("]):
        return "Confidencial"

    if puesto and e.lower() == str(puesto).strip().lower():
        return "Confidencial"

    # Formatear mayúsculas y minúsculas prolijas
    palabras = e.split()
    conectores = {"de", "del", "la", "el", "en", "y", "e", "o", "por", "para"}
    partes_formateadas = []
    for i, p in enumerate(palabras):
        p_clean = p.strip()
        if not p_clean:
            continue
        if len(p_clean) <= 4 and p_clean.isalpha() and p_clean.isupper():
            partes_formateadas.append(p_clean)
        elif i > 0 and p_clean.lower() in conectores:
            partes_formateadas.append(p_clean.lower())
        else:
            partes_formateadas.append(p_clean.capitalize())

    return " ".join(partes_formateadas) if partes_formateadas else "Confidencial"


def normalizar_ubicacion_resumida(ubicacion_raw: Any, ciudad_raw: str = "", provincia_raw: str = "") -> str:
    """Normaliza la ubicación al formato resumido: '[Sector], [Ciudad]' o preserva etiquetas 'Remoto (...)'."""
    u = str(ubicacion_raw or ciudad_raw or provincia_raw or "Santo Domingo").strip()

    # Preservar ubicaciones remotas / internacionales sin forzar Santo Domingo ni alterar siglas
    if re.search(r'\b(remoto|remote|latam|latin\s*america|worldwide|anywhere|americas|ee\.?\s*uu|usa|united\s*states|global)\b', u, re.IGNORECASE):
        u_clean = re.sub(r'\s+', ' ', u).strip(" ,.-")
        siglas = {"latam": "LATAM", "usa": "USA", "rd": "RD", "ee.": "EE.", "uu.": "UU.", "ee.uu.": "EE.UU.", "uk": "UK"}
        conectores = {"de", "del", "la", "el", "en", "y", "o", "/"}
        palabras_fmt = []
        for idx, tok in enumerate(u_clean.split()):
            low = tok.lower()
            inner = low.strip("()")
            if inner in siglas:
                tok_fmt = tok.upper() if "(" not in tok else tok.replace(tok.strip("()"), siglas[inner])
            elif idx > 0 and low in conectores:
                tok_fmt = low
            elif tok.startswith("(") and len(tok) > 1:
                sub = tok[1:].strip(")")
                suf = ")" if tok.endswith(")") else ""
                sub_fmt = siglas.get(sub.lower(), sub.capitalize())
                tok_fmt = f"({sub_fmt}{suf}"
            else:
                tok_fmt = tok.capitalize()
            palabras_fmt.append(tok_fmt)
        return " ".join(palabras_fmt) or "Remoto"

    # Eliminar mención de país
    u = re.sub(r'[\s,]+(Rep[uú]blica\s+Dominicana|Rep\.?\s*Dom\.?|R\.?D\.?)\.?$', '', u, flags=re.IGNORECASE).strip()
    u = re.sub(r'^(Rep[uú]blica\s+Dominicana|Rep\.?\s*Dom\.?|R\.?D\.?)[\s,]+', '', u, flags=re.IGNORECASE).strip()

    # Quitar palabras innecesarias al inicio
    u = re.sub(r'^(Sector|Barrio|Zona|En|Ubicad[oa]\s*en)\s+', '', u, flags=re.IGNORECASE).strip()

    if u.lower() in ["", "desconocido", "desconocida", "no especificado", "no especificada", "none", "null", "república dominicana", "republica dominicana", "rd"]:
        return "Santo Domingo"

    # Limpiar duplicidades y simplificar zonas de Santo Domingo / Santiago
    u = re.sub(r'santo\s+domingo\s+de\s+guzm[aá]n', 'Distrito Nacional', u, flags=re.IGNORECASE)
    u = re.sub(r'distrito\s+nacional,\s*santo\s+domingo', 'Distrito Nacional', u, flags=re.IGNORECASE)
    u = re.sub(r'santiago\s+de\s+los\s+caballeros', 'Santiago', u, flags=re.IGNORECASE)

    partes = [p.strip() for p in u.split(",") if p.strip()]
    if len(partes) >= 2:
        if partes[0].lower() in partes[1].lower():
            partes = [partes[1]]
        elif partes[1].lower() in partes[0].lower():
            partes = [partes[0]]
        elif len(partes) > 2:
            partes = [partes[0], partes[-1]]

    u_final = ", ".join(partes) if partes else "Santo Domingo"
    return " ".join(w.capitalize() if w.lower() not in {"de", "del", "la", "el", "en", "y"} else w.lower() for w in u_final.split())


def normalizar_horario_resumido(horario_raw: Any) -> str:
    """Normaliza el horario a términos compactos estándar: 'Tiempo Completo', 'Medio Tiempo', 'Lunes a Viernes', 'Turnos Rotativos'."""
    h = str(horario_raw or "").strip()
    if not h or h.lower() in ["no especificado", "desconocido", "none", "null", "indefinido", "a convenir"]:
        return "Tiempo Completo"

    hl = h.lower()

    if any(k in hl for k in ["medio tiempo", "part time", "part-time", "media jornada", "medio-tiempo"]):
        return "Medio Tiempo"
    if any(k in hl for k in ["rotativo", "turnos rotativos", "rotativos"]):
        return "Turnos Rotativos"
    if any(k in hl for k in ["fin de semana", "fines de semana", "sabados y domingos"]):
        return "Fines de Semana"
    if any(k in hl for k in ["lunes a viernes", "lun a vie", "lunes-viernes"]):
        m_horas = re.search(r'(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s*(?:a|-)\s*(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)', hl)
        if m_horas:
            return f"Lun-Vie ({m_horas.group(1).replace(' ', '')}-{m_horas.group(2).replace(' ', '')})"
        return "Lunes a Viernes"
    if any(k in hl for k in ["tiempo completo", "full time", "full-time", "completo", "jornada completa"]):
        m_horas = re.search(r'(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s*(?:a|-)\s*(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)', hl)
        if m_horas:
            return f"Completo ({m_horas.group(1).replace(' ', '')}-{m_horas.group(2).replace(' ', '')})"
        return "Tiempo Completo"

    return "Tiempo Completo"


def normalizar_telefono_resumido(tel_raw: Any) -> str:
    """Normaliza teléfonos dominicanos (809/829/849) y preserva teléfonos explícitos válidos internacionales."""
    if not tel_raw:
        return "Sin teléfono"
    s = str(tel_raw).strip()
    if s.lower() in ["", "no especificado", "desconocido", "none", "null", "sin telefono", "sin teléfono"]:
        return "Sin teléfono"

    matches = extraer_telefonos_rd(s)
    if matches:
        return " / ".join(dict.fromkeys(matches[:2]))

    # Preservar teléfono internacional corto explícito (evitando extraer números sueltos de párrafos largos)
    if len(s) <= 45 and re.fullmatch(r"[\d\s+().\-/]+", s):
        digitos = re.sub(r"\D", "", s)
        if 10 <= len(digitos) <= 15:
            return s

    return "Sin teléfono"


class NormalizadorIAVacantes:
    """Gestiona la normalización de vacantes y generación de descripciones usando Ollama local."""

    def __init__(
        self,
        host: str = "http://localhost:11434",
        preferred_model: Optional[str] = "maternion/ling-3.0-tiny:8b"
    ):
        self.host = host.rstrip('/')
        self.preferred_model = preferred_model
        self.model = self._select_model(preferred_model)

    def _select_model(self, preferred: Optional[str] = None) -> str:
        """Detecta modelos instalados en Ollama y selecciona el más apto para razonamiento."""
        try:
            res = requests.get(f"{self.host}/api/tags", timeout=6)
            res.raise_for_status()
            data = res.json()
            models = [m['name'] for m in data.get('models', [])]

            if not models:
                log_warning("No se encontraron modelos instalados en Ollama. Verifica 'ollama list'.")
                return preferred or "maternion/ling-3.0-tiny:8b"

            if preferred:
                for m in models:
                    if preferred in m or m.startswith(preferred):
                        log_info(f"Usando modelo de IA: {Colors.BOLD}{m}{Colors.RESET}")
                        return m

            # Buscar modelo que no sea de embeddings
            for m in models:
                if "embed" not in m.lower():
                    log_info(f"Modelo de IA detectado automáticamente: {Colors.BOLD}{m}{Colors.RESET}")
                    return m

            return models[0]
        except Exception as e:
            log_warning(f"No se pudo consultar lista de modelos de Ollama en {self.host}: {e}")
            return preferred or "maternion/ling-3.0-tiny:8b"

    def _limpiar_respuesta_llm(self, raw_text: str) -> str:
        """Limpia etiquetas de pensamiento <think>...</think> o markdown redundante."""
        if not raw_text:
            return ""
        
        # Eliminar bloques think
        if "</think>" in raw_text:
            raw_text = raw_text.split("</think>")[-1].strip()
        else:
            raw_text = re.sub(r'<think>.*?</think>', '', raw_text, flags=re.DOTALL).strip()

        # Si viene envuelto en bloque ```json ... ```
        match_block = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', raw_text, flags=re.DOTALL)
        if match_block:
            return match_block.group(1).strip()

        # Si contiene JSON en cualquier parte
        inicio = raw_text.find('{')
        fin = raw_text.rfind('}')
        if inicio != -1 and fin != -1 and fin > inicio:
            return raw_text[inicio:fin + 1].strip()

        return raw_text.strip()

    def normalizar_vacante(self, vacante: Dict[str, Any], timeout: int = 120) -> Dict[str, Any]:
        """
        Envía los datos de la vacante a la IA para normalizar todos sus campos
        y generar una descripción profesional coherente.
        """
        # Extraer información actual disponible
        puesto_orig = vacante.get("puesto") or vacante.get("titulo") or "Vacante no especificada"
        empresa_orig = vacante.get("empresa") or "Confidencial"
        ubicacion_orig = vacante.get("ubicacion") or vacante.get("ciudad") or "República Dominicana"
        salario_orig = vacante.get("salario_mostrado") or ""
        resumen_orig = vacante.get("resumen_corto") or ""
        
        detalles = vacante.get("detalles", {})
        desc_cruda = (
            detalles.get("descripcion_completa")
            or vacante.get("descripcion")
            or resumen_orig
            or ""
        )
        req_orig = detalles.get("requisitos_educativos") or ""
        modalidad_orig = vacante.get("modalidad") or ""
        horario_orig = vacante.get("horario") or ""

        # Detección y análisis del correo electrónico
        email_vacante = (vacante.get("email") or "").strip()
        if not email_vacante or email_vacante.lower() in ["no especificado", "desconocido", "none", "null"]:
            m_email = re.search(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+', desc_cruda)
            if m_email:
                email_vacante = m_email.group(0).strip()
                vacante["email"] = email_vacante

        # Analizar si el dominio del email indica la empresa
        empresa_sugerida_email = extraer_empresa_de_dominio_email(email_vacante)

        # Detección de teléfono preliminar (en campos existentes o texto crudo)
        tel_vacante = (vacante.get("telefono") or "").strip()
        if not tel_vacante or tel_vacante.lower() in ["no especificado", "desconocido", "none", "null", "sin telefono"]:
            tels_detectados = extraer_telefonos_rd(desc_cruda)
            if tels_detectados:
                tel_vacante = ", ".join(tels_detectados)
                vacante["telefono"] = tel_vacante

        contactos_previos = f"Teléfono/WhatsApp: {tel_vacante or 'No indicado'} | Email: {email_vacante or vacante.get('email', '')}"

        # ─────────────────────────────────────────────────────────────────
        # PROMPT ULTRA-PRECISO: Cero Alucinación, Solo Datos del Texto
        # ─────────────────────────────────────────────────────────────────
        prompt = (
            "Eres un analista senior de Recursos Humanos especializado en el mercado laboral de República Dominicana.\n"
            "Tu ÚNICA tarea es LEER el texto de la vacante y extraer/normalizar los datos que REALMENTE aparecen.\n\n"
            
            "═══════════════════════════════════════════════════════════════\n"
            "REGLAS ABSOLUTAS (VIOLARLAS ES INACEPTABLE):\n"
            "═══════════════════════════════════════════════════════════════\n\n"
            
            "▶ REGLA 1 - CERO INVENCIÓN: Si un dato NO aparece en el texto, escribe EXACTAMENTE 'Desconocido'. "
            "NUNCA inventes nombres, direcciones, salarios, empresas ni teléfonos.\n\n"
            
            "▶ REGLA 2 - PUESTO: Copia el cargo TAL CUAL aparece en la oferta, solo limpiando formato. "
            "Ejemplos correctos: 'Camarero', 'Chofer Categoría 3', 'Asistente Contable'. "
            "PROHIBIDO agregar prefijos como 'Encargado de', 'Gerente de', 'Director de' si NO están en el texto original.\n\n"
            
            "▶ REGLA 3 - EMPRESA: Nombre comercial conciso y formal del negocio (ej: 'Banco BHD', 'Grupo Ramos', 'Hotel Colonial').\n"
            "  * REVISA EL CORREO: Si el correo tiene dominio corporativo (ej: 'contabilidad@almonteyco.com', 'rrhh@cepm.com.do'), usa el nombre del dominio ('Almonteyco', 'CEPM').\n"
            "  * Omite sufijos societarios innecesarios como 'S.R.L.', 'S.A.S.' o '.com'.\n"
            "  * Si NO hay empresa real en el texto ni en el correo → escribe EXACTAMENTE 'Confidencial'. NUNCA uses el nombre del puesto como empresa.\n\n"
            
            "▶ REGLA 4 - UBICACIÓN: Muy resumida y concreta en formato '[Sector], [Ciudad]' o '[Ciudad]' (ej: 'Renacimiento, Santo Domingo', 'Distrito Nacional', 'Santiago', 'Bávaro, Punta Cana').\n"
            "  * PROHIBIDO incluir 'República Dominicana' o 'RD' en el campo 'ubicacion'.\n"
            "  * Si no hay ubicación específica → escribe 'Santo Domingo'.\n\n"
            
            "▶ REGLA 5 - MODALIDAD: Solo 3 valores posibles: 'Presencial', 'Remoto' o 'Híbrido'. Si no se indica → 'Presencial'.\n\n"
            
            "▶ REGLA 6 - SALARIO: Si hay cifras explícitas en el texto, usa el formato estándar 'RD$ XX,XXX' (ej: 'RD$ 25,000') o rango 'RD$ XX,XXX - XX,XXX' (o 'US$ X,XXX').\n"
            "  * Si NO hay monto o salario específico en el texto → escribe EXACTAMENTE 'A convenir' y sueldo_num=0. NUNCA inventes números.\n\n"
            
            "▶ REGLA 7 - CONTACTOS (TELÉFONO / WHATSAPP / CORREO):\n"
            "  * TELÉFONO O WHATSAPP: Busca activamente cualquier número dominicano (809, 829, 849 o enlace wa.me) y devuélvelo en formato '809-XXX-XXXX'. Si hay varios sepáralos con ' / '.\n"
            "  * Si NO hay ningún teléfono ni WhatsApp → escribe EXACTAMENTE 'Sin teléfono'. NUNCA inventes teléfonos.\n"
            "  * CORREO: Extrae el correo electrónico si aparece en el texto o usa el detectado. Si no hay → 'No especificado'.\n\n"
            
            "▶ REGLA 8 - HORARIO: Término estándar y conciso: 'Tiempo Completo', 'Medio Tiempo', 'Lunes a Viernes', o 'Turnos Rotativos' (si hay horario breve: 'Lun-Vie (8am-5pm)').\n\n"
            
            "▶ REGLA 9 - DESCRIPCIÓN: Redacta una descripción profesional y atractiva basada FIELMENTE en lo que dice la oferta. "
            "Incluye: responsabilidades, perfil buscado, condiciones laborales y beneficios mencionados. Mínimo 3-4 oraciones.\n\n"
            
            "═══════════════════════════════════════════════════════════════\n"
            "DATOS CRUDOS DE LA VACANTE A NORMALIZAR:\n"
            "═══════════════════════════════════════════════════════════════\n"
            f"Puesto detectado: {puesto_orig}\n"
            f"Empresa detectada: {empresa_orig}\n"
            f"Ubicación detectada: {ubicacion_orig}\n"
            f"Salario detectado: {salario_orig or 'No indicado'}\n"
            f"Modalidad detectada: {modalidad_orig or 'No indicada'}\n"
            f"Horario detectado: {horario_orig or 'No indicado'}\n"
            f"Teléfono / WhatsApp detectado: {tel_vacante or 'No indicado'}\n"
            f"Email de contacto: {email_vacante or 'No indicado'}\n"
            f"Empresa sugerida por dominio de email: {empresa_sugerida_email or 'Ninguna (proveedor público o no disponible)'}\n"
            f"Requisitos previos: {req_orig or 'No indicados'}\n"
            f"Texto completo de la oferta:\n<<<\n{desc_cruda[:2500]}\n>>>\n\n"
            
            "═══════════════════════════════════════════════════════════════\n"
            "Responde SOLO con un JSON válido (sin texto adicional) con esta estructura:\n"
            "{\n"
            '  "puesto": "Cargo limpio y formal",\n'
            '  "empresa": "Nombre real del negocio o Confidencial",\n'
            '  "ubicacion": "Sector/Barrio, Ciudad lo más preciso posible",\n'
            '  "provincia": "Provincia de RD",\n'
            '  "ciudad": "Municipio o ciudad",\n'
            '  "modalidad": "Presencial | Remoto | Híbrido",\n'
            '  "horario": "Horario de trabajo",\n'
            '  "salario_mostrado": "Monto textual o No especificado",\n'
            '  "sueldo_num": 0,\n'
            '  "sexo": "Masculino | Femenino | Indistinto",\n'
            '  "telefono": "Número de teléfono/WhatsApp o No especificado",\n'
            '  "email": "Email o No especificado",\n'
            '  "requisitos": ["requisito1", "requisito2"],\n'
            '  "beneficios": ["beneficio1", "beneficio2"],\n'
            '  "palabras_clave": ["palabra1", "palabra2"],\n'
            '  "descripcion": "Descripción profesional redactada por ti"\n'
            "}"
        )

        url = f"{self.host}/api/generate"
        payload = {
            "model": self.model,
            "prompt": prompt,
            "format": "json",
            "stream": False,
            "think": False,
            "options": {
                "temperature": 0.05  # Mínima creatividad para máxima precisión
            }
        }

        try:
            res = requests.post(url, json=payload, timeout=timeout)
            res.raise_for_status()
            res_data = res.json()
            raw_response = res_data.get("response") or res_data.get("thinking") or ""
            cleaned_json_text = self._limpiar_respuesta_llm(raw_response)

            data_ia = json.loads(cleaned_json_text)

            # ─── POST-PROCESAMIENTO: Sanitización de datos de la IA ───

            # 1. PUESTO: evitar prefijos inventados
            puesto_norm = (data_ia.get("puesto") or puesto_orig).strip()
            prefijos_prohibidos = ["encargado de ", "gerente de ", "director de ", "jefe de "]
            for prefijo in prefijos_prohibidos:
                if puesto_norm.lower().startswith(prefijo) and prefijo.split()[0] not in puesto_orig.lower():
                    puesto_norm = puesto_norm[len(prefijo):].strip().capitalize()
                    break

            # 2. EMPRESA: Protección contra alucinaciones y análisis de dominio de correo
            empresa_norm = (data_ia.get("empresa") or "").strip()
            # Limpiar extensiones de dominio si la IA devolvió el dominio literal (ej: almonteyco.com -> Almonteyco)
            if empresa_norm.lower().endswith((".com", ".do", ".net", ".org", ".com.do")):
                empresa_norm = re.sub(r'\.(com|org|net|edu|gob)?(\.do|\.es|\.co|\.mx)?$', '', empresa_norm, flags=re.IGNORECASE).strip().capitalize()

            empresa_lower = empresa_norm.lower()

            terminos_cargo = [
                "camarero", "camarera", "camareros", "camareras", "chofer", "chófer", "choferes",
                "vendedor", "vendedora", "vendedores", "cajero", "cajera", "cajeros", "asistente",
                "secretaria", "secretario", "mantenimiento", "steward", "empleado", "empleada",
                "cocinero", "cocinera", "analista", "asesor", "asesora", "consultor",
                "consultora", "pasante", "gerente", "supervisor", "supervisora", "operador",
                "operadora", "recepcionista", "mensajero", "repartidor", "conserje",
                "vigilante", "guardia", "limpieza", "bartender", "barista", "mesero",
                "mesera", "auxiliar", "auxiliares", "técnico", "tecnico", "mecánico", "mecanico",
                "electricista", "plomero", "pintor", "albañil", "albanil",
                "encargado", "encargada", "ayudante", "subgerente", "coordinador", "coordinadora",
                "ejecutivo", "ejecutiva", "despachador", "despachadora", "operario", "operaria",
                "puesto", "cargo", "empleo", "vacante", "profesional", "especialista",
                "empresa de servicios", "empresa", "no especificado", "no especificada",
                "none", "null", "desconocido", "desconocida", "n/a", "confidencial"
            ]

            palabras_puesto = [w.lower() for w in re.findall(r'\b\w+\b', puesto_norm)]
            es_cargo = (
                empresa_lower == puesto_norm.lower()
                or any(empresa_lower == t for t in terminos_cargo)
                or any(empresa_lower.startswith(t + " ") for t in terminos_cargo)
                or any(empresa_lower.endswith(" " + t) for t in terminos_cargo)
                or (len(palabras_puesto) > 0 and empresa_lower == palabras_puesto[0])
                or (len(palabras_puesto) > 1 and empresa_lower == f"{palabras_puesto[0]} {palabras_puesto[1]}")
                or empresa_lower in ["", "no especificado", "desconocido", "none", "null"]
            )

            if es_cargo:
                # 1ro: Si el correo tiene un dominio corporativo identificado, usarlo
                if empresa_sugerida_email:
                    empresa_norm = empresa_sugerida_email
                    log_info(f"Empresa inferida por dominio de email corporativo: '{empresa_norm}' ({email_vacante})")
                # 2do: Intentar recuperar desde datos originales del scraper
                elif empresa_orig and empresa_orig.lower() not in ["", "confidencial", "no especificado", "desconocido"] \
                        and not any(empresa_orig.lower() == t for t in terminos_cargo) \
                        and empresa_orig.lower() != puesto_norm.lower():
                    empresa_norm = empresa_orig
                else:
                    empresa_norm = "Confidencial"
            elif empresa_norm.lower() in ["confidencial", "desconocido", "no especificado", "none", "null", ""] and empresa_sugerida_email:
                empresa_norm = empresa_sugerida_email
                log_info(f"Empresa inferida por dominio de email corporativo: '{empresa_norm}' ({email_vacante})")

            # Normalización estricta y compacta de Empresa
            empresa_norm = normalizar_empresa_resumida(empresa_norm, email=email_vacante, puesto=puesto_norm)

            # 3. UBICACIÓN, PROVINCIA, CIUDAD
            ubicacion_cruda = (data_ia.get("ubicacion") or ubicacion_orig or "Santo Domingo").strip()
            provincia_norm = (data_ia.get("provincia") or vacante.get("provincia") or ubicacion_cruda).strip()
            ciudad_norm = (data_ia.get("ciudad") or vacante.get("ciudad") or ubicacion_cruda).strip()
            ubicacion_norm = normalizar_ubicacion_resumida(ubicacion_cruda, ciudad_raw=ciudad_norm, provincia_raw=provincia_norm)

            # 4. MODALIDAD (estricta)
            modalidad_norm = (data_ia.get("modalidad") or modalidad_orig or "Presencial").strip()
            if modalidad_norm not in ["Presencial", "Remoto", "Híbrido"]:
                modalidad_norm = "Presencial"

            # 5. HORARIO (compacto y estándar)
            horario_norm = normalizar_horario_resumido(data_ia.get("horario") or horario_orig)

            # 6. SALARIO (formato uniforme 'RD$ XX,XXX' o 'A convenir')
            sueldo_num = data_ia.get("sueldo_num", 0)
            if not isinstance(sueldo_num, (int, float)) or sueldo_num <= 0:
                sueldo_num = vacante.get("sueldo", 0)
            salario_norm = normalizar_sueldo_resumido(data_ia.get("salario_mostrado") or salario_orig, num=sueldo_num)

            # 7. SEXO
            sexo_norm = (data_ia.get("sexo") or vacante.get("sexo", "Indistinto")).strip()
            if sexo_norm.lower() in ["", "null", "none", "no especificado", "desconocido"]:
                sexo_norm = "Indistinto"

            # 8. CONTACTOS: priorizar y validar datos reales del scraper y de la IA
            tel_norm = (data_ia.get("telefono") or "").strip()
            if not tel_norm or tel_norm.lower() in ["no especificado", "desconocido", "none", "null", "sin telefono", ""]:
                tel_norm = tel_vacante or vacante.get("telefono", "Sin teléfono")
            
            # Formatear y validar teléfonos dominicanos compactos
            tel_norm = normalizar_telefono_resumido(tel_norm)
            if tel_norm == "Sin teléfono" and desc_cruda:
                tel_norm = normalizar_telefono_resumido(desc_cruda)

            email_norm = (data_ia.get("email") or "").strip()
            if not email_norm or email_norm.lower() in ["no especificado", "desconocido", "none", "null", ""]:
                email_norm = email_vacante or vacante.get("email", "No especificado")
            if email_norm == "No especificado" and vacante.get("email") and "@" in str(vacante.get("email", "")):
                email_norm = vacante["email"]

            # 9. LISTAS (Limpieza, filtrado de vacíos y deduplicación)
            valores_invalidos = {"no especificado", "no especificada", "desconocido", "desconocida", "ninguno", "ninguna", "n/a", "none", "null", "...", "no aplica"}

            requisitos_norm = data_ia.get("requisitos") or []
            if isinstance(requisitos_norm, str):
                requisitos_norm = [r.strip() for r in requisitos_norm.split("\n") if r.strip()]
            req_limpios = []
            for r in requisitos_norm:
                r_str = str(r).strip()
                if r_str and r_str.lower() not in valores_invalidos and r_str not in req_limpios:
                    req_limpios.append(r_str)
            requisitos_norm = req_limpios

            beneficios_norm = data_ia.get("beneficios") or []
            if isinstance(beneficios_norm, str):
                beneficios_norm = [b.strip() for b in beneficios_norm.split("\n") if b.strip()]
            ben_limpios = []
            for b in beneficios_norm:
                b_str = str(b).strip()
                if b_str and b_str.lower() not in valores_invalidos and b_str not in ben_limpios:
                    ben_limpios.append(b_str)
            beneficios_norm = ben_limpios

            palabras_clave_norm = data_ia.get("palabras_clave") or vacante.get("etiquetas", [])
            if isinstance(palabras_clave_norm, str):
                palabras_clave_norm = [p.strip() for p in palabras_clave_norm.split(",") if p.strip()]
            kw_limpios = []
            kw_vistas = set()
            for p in palabras_clave_norm:
                p_str = str(p).strip()
                if p_str and p_str.lower() not in valores_invalidos and p_str.lower() not in kw_vistas:
                    kw_vistas.add(p_str.lower())
                    kw_limpios.append(p_str)
            palabras_clave_norm = kw_limpios

            # 10. DESCRIPCIÓN creada por la IA
            descripcion_ia = (data_ia.get("descripcion") or "").strip()
            if not descripcion_ia or len(descripcion_ia) < 40:
                descripcion_ia = desc_cruda if desc_cruda else puesto_norm

            # ─── CONSTRUIR VACANTE LIMPIA (solo datos normalizados) ───
            # Formatos normalizados compactos para mantener correlación estándar
            fmt_sueldo = normalizar_sueldo_resumido(salario_norm, num=sueldo_num)
            fmt_empresa = normalizar_empresa_resumida(empresa_norm, puesto=puesto_norm)
            fmt_ubicacion = normalizar_ubicacion_resumida(ubicacion_norm, ciudad_raw=ciudad_norm, provincia_raw=provincia_norm)
            fmt_horario = normalizar_horario_resumido(horario_norm)
            fmt_telefono = normalizar_telefono_resumido(tel_norm)
            fmt_distancia = vacante.get("formato_distancia") or "No calculada"

            # Preservar ID y URLs originales
            vacante_limpia = {
                "id_oferta": vacante.get("id_oferta"),
                "puesto": puesto_norm,
                "empresa": empresa_norm,
                "ubicacion": ubicacion_norm,
                "provincia": provincia_norm,
                "ciudad": ciudad_norm,
                "pais": vacante.get("pais", "República Dominicana"),
                "modalidad": modalidad_norm,
                "horario": horario_norm,
                "salario_mostrado": salario_norm,
                "sueldo": int(sueldo_num) if sueldo_num else 0,
                "sexo": sexo_norm,
                "telefono": tel_norm,
                "email": email_norm,
                "requisitos": requisitos_norm,
                "beneficios": beneficios_norm,
                "palabras_clave": palabras_clave_norm,
                "descripcion": descripcion_ia,
                "fecha_publicacion": vacante.get("fecha_publicacion", ""),
                "url_oferta": vacante.get("url_oferta", ""),
                "url_postular": vacante.get("url_postular", ""),
                "formato_sueldo": fmt_sueldo,
                "formato_empresa": fmt_empresa,
                "formato_ubicacion": fmt_ubicacion,
                "formato_horario": fmt_horario,
                "formato_telefono": fmt_telefono,
                "formato_distancia": fmt_distancia,
                "normalizado_con_ia": True
            }

            # Conservar logo si existe
            if vacante.get("logo_empresa"):
                vacante_limpia["logo_empresa"] = vacante["logo_empresa"]

            # Actualizar el diccionario original in-place para compatibilidad
            vacante.clear()
            vacante.update(vacante_limpia)
            return vacante

        except Exception as e:
            log_warning(f"No se pudo normalizar vacante '{puesto_orig}' con IA ({e}). Se conservan datos heurísticos.")
            vacante["normalizado_con_ia"] = False
            if not vacante.get("descripcion"):
                vacante["descripcion"] = desc_cruda or puesto_orig
            return vacante

    def normalizar_lote(
        self, 
        vacantes: List[Dict[str, Any]], 
        max_items: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """Normaliza secuencialmente una lista de vacantes mostrando progreso en consola."""
        total = len(vacantes) if max_items is None else min(len(vacantes), max_items)
        if total == 0:
            log_info("No hay vacantes para normalizar.")
            return vacantes

        print(f"\n{Colors.BOLD}{Colors.HEADER}==================================================================={Colors.RESET}")
        print(f"{Colors.BOLD}{Colors.HEADER}  🤖 NORMALIZACIÓN CON IA Y GENERACIÓN DE DESCRIPCIONES (OLLAMA)   {Colors.RESET}")
        print(f"{Colors.BOLD}{Colors.HEADER}==================================================================={Colors.RESET}")
        log_info(f"Total a procesar: {Colors.BOLD}{total}{Colors.RESET} vacantes")
        log_info(f"Modelo activo: {Colors.BOLD}{self.model}{Colors.RESET}")

        t_inicio = time.time()
        exitosos = 0

        for idx, vacante in enumerate(vacantes[:total], start=1):
            puesto_prev = vacante.get("puesto") or vacante.get("titulo") or f"Vacante #{idx}"
            print(f"\n{Colors.CYAN}[{idx}/{total}]{Colors.RESET} Procesando con IA: {Colors.BOLD}{puesto_prev[:50]}{Colors.RESET}...")

            t0 = time.time()
            self.normalizar_vacante(vacante)
            duracion = time.time() - t0

            if vacante.get("normalizado_con_ia"):
                exitosos += 1
                desc_prev = vacante.get("descripcion", "")[:90].replace("\n", " ")
                print(f"  {Colors.GREEN}✔ Puesto normalizado:{Colors.RESET} {vacante.get('puesto')} | {vacante.get('empresa')}")
                print(f"  {Colors.GREEN}✔ Ubicación/Modalidad:{Colors.RESET} {vacante.get('ubicacion')} ({vacante.get('modalidad')}) | Salario: {vacante.get('salario_mostrado')}")
                print(f"  {Colors.GREEN}✔ Descripción IA generada:{Colors.RESET} \"{desc_prev}...\" ({duracion:.1f}s)")
            else:
                print(f"  {Colors.YELLOW}⚠ Usando datos originales (Fallo IA o timeout){Colors.RESET}")

        t_total = time.time() - t_inicio
        print(f"\n{Colors.BOLD}{Colors.GREEN}-------------------------------------------------------------------{Colors.RESET}")
        log_success(f"Normalización finalizada: {exitosos}/{total} vacantes enriquecidas con IA en {t_total:.1f}s")
        print(f"{Colors.BOLD}{Colors.GREEN}==================================================================={Colors.RESET}\n")

        return vacantes


def main():
    parser = argparse.ArgumentParser(description="Normalizar vacantes en archivo JSON con IA de Ollama")
    parser.add_argument("archivo", type=str, help="Ruta al archivo JSON con vacantes")
    parser.add_argument("-o", "--output", type=str, default=None, help="Ruta de guardado (sobrescribe si no se indica)")
    parser.add_argument("-m", "--model", type=str, default="maternion/ling-3.0-tiny:8b", help="Modelo de Ollama")
    parser.add_argument("--host", type=str, default="http://localhost:11434", help="Host de Ollama")
    parser.add_argument("--limit", type=int, default=None, help="Límite máximo de vacantes a normalizar")
    args = parser.parse_args()

    if not os.path.exists(args.archivo):
        log_error(f"Archivo no encontrado: {args.archivo}")
        sys.exit(1)

    with open(args.archivo, "r", encoding="utf-8") as f:
        data = json.load(f)

    vacantes = data.get("vacantes", data if isinstance(data, list) else [])
    normalizador = NormalizadorIAVacantes(host=args.host, preferred_model=args.model)
    normalizadas = normalizador.normalizar_lote(vacantes, max_items=args.limit)

    output_path = args.output or args.archivo
    if isinstance(data, dict) and "vacantes" in data:
        data["vacantes"] = normalizadas
        data["metadata"] = data.get("metadata", {})
        data["metadata"]["normalizado_con_ia"] = True
        data["metadata"]["modelo_ia"] = normalizador.model
        data["metadata"]["fecha_normalizacion"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        a_guardar = data
    else:
        a_guardar = normalizadas

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(a_guardar, f, ensure_ascii=False, indent=2)

    log_success(f"Archivo guardado exitosamente en: {output_path}")


if __name__ == "__main__":
    main()
