import io
import os
import re
import json
import time
import logging
import subprocess
import unicodedata
from typing import Dict, Any, List, Optional, Tuple
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Body, Query
from pydantic import BaseModel
import httpx

logger = logging.getLogger("CVParser")

router = APIRouter(tags=["CV Parser"])

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MODEL_NAME = os.getenv("OLLAMA_MODEL", "maternion/ling-3.0-tiny:8b")


def _limpiar_lineas_texto(texto: str) -> str:
    txt = re.sub(r"\r\n|\r", "\n", str(texto or ""))
    lines = [re.sub(r"[ \t]{2,}", "  ", ln.rstrip()) for ln in txt.split("\n")]
    clean = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", clean).strip()


def _extraer_enlaces_pypdf(reader) -> List[str]:
    """Extrae URLs incrustadas en anotaciones /Annots -> /URI dentro de un PDF."""
    urls: List[str] = []
    vistos = set()
    try:
        for page in reader.pages:
            annots = page.get("/Annots")
            if not annots:
                continue
            for annot_ref in annots:
                try:
                    annot = annot_ref.get_object()
                    accion = annot.get("/A")
                    if not accion:
                        continue
                    uri = str(accion.get_object().get("/URI") or "").strip()
                    if uri.startswith("mailto:"):
                        uri = uri[7:].strip()
                    if uri and uri not in vistos:
                        vistos.add(uri)
                        urls.append(uri)
                except Exception:
                    continue
    except Exception:
        pass
    return urls


def _puntuar_calidad_extraccion(texto: str) -> float:
    """Evalúa qué extracción conserva mejor líneas completas y palabras legibles."""
    if not texto or not texto.strip():
        return 0.0
    lines = [l.strip() for l in texto.splitlines() if l.strip()]
    words = re.findall(r"[A-Za-zÁÉÍÓÚáéíóúñÑ0-9]{2,}", texto)
    # Penalizar exceso de saltos por carácter típico de layouts rotos
    line_avg = len(" ".join(words)) / max(1, len(lines))
    score = len(words) + (min(line_avg, 60.0) * 1.5)
    # Penalizar líneas con múltiples columnas pegadas separados por bloques gigantes de espacios
    spaced_cols = sum(1 for l in lines if re.search(r"\S\s{6,}\S", l))
    score -= spaced_cols * 2.5
    return score


def _normalizar_url_cmp(url: Any) -> str:
    s = str(url or "").strip().lower()
    s = re.sub(r"^https?://", "", s)
    s = re.sub(r"^www\.", "", s)
    return s.rstrip("/")


def extract_text_from_pdf(file_bytes: bytes) -> str:
    """Extrae texto y enlaces URI de un PDF combinando pdftotext lineal, -layout y pypdf sin duplicar URLs."""
    candidatos: List[str] = []

    for args in (["pdftotext", "-", "-"], ["pdftotext", "-layout", "-", "-"]):
        try:
            proc = subprocess.run(args, input=file_bytes, capture_output=True, timeout=15)
            if proc.returncode == 0:
                txt = proc.stdout.decode("utf-8", errors="ignore").strip()
                if txt:
                    candidatos.append(txt)
        except Exception as e:
            logger.warning(f"Error con {' '.join(args)}: {e}")

    enlaces_pdf: List[str] = []
    try:
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(file_bytes))
        pages = []
        for page in reader.pages:
            p_text = (page.extract_text() or "").strip()
            if p_text:
                pages.append(p_text)
        txt_pypdf = "\n\n".join(pages).strip()
        if txt_pypdf:
            candidatos.append(txt_pypdf)
        enlaces_pdf = _extraer_enlaces_pypdf(reader)
    except Exception as e:
        logger.warning(f"Error con pypdf: {e}")

    mejor = ""
    if candidatos:
        mejor = max(candidatos, key=_puntuar_calidad_extraccion)

    mejor = _limpiar_lineas_texto(mejor)
    if enlaces_pdf:
        mejor_cmp = re.sub(r"\s+", "", mejor.lower())
        extras = []
        vistos_cmp = set()
        for u in enlaces_pdf:
            u_cmp = _normalizar_url_cmp(u)
            if not u_cmp or u_cmp in vistos_cmp or u_cmp in mejor_cmp:
                continue
            vistos_cmp.add(u_cmp)
            extras.append(u)
        if extras:
            mejor = (mejor + "\n\nENLACES DETECTADOS EN DOCUMENTO:\n" + "\n".join(extras)).strip()
    return mejor


def extract_text_from_docx(file_bytes: bytes) -> str:
    """Extrae texto completo de un DOCX incluyendo párrafos, tablas, encabezados y enlaces."""
    try:
        import docx
        doc = docx.Document(io.BytesIO(file_bytes))
        bloques: List[str] = []
        vistos = set()

        def _agregar(txt: str):
            t = re.sub(r"\s+", " ", str(txt or "")).strip()
            if t and t not in vistos:
                vistos.add(t)
                bloques.append(t)

        # 1. Encabezados y pies de página
        for sec in doc.sections:
            for container in (sec.header, sec.footer):
                for p in container.paragraphs:
                    _agregar(p.text)
                for tbl in container.tables:
                    for row in tbl.rows:
                        row_vals = []
                        seen_cells = set()
                        for cell in row.cells:
                            cid = id(cell._tc)
                            if cid in seen_cells:
                                continue
                            seen_cells.add(cid)
                            ct = " ".join(p.text.strip() for p in cell.paragraphs if p.text.strip())
                            if ct:
                                row_vals.append(ct)
                        if row_vals:
                            _agregar(" | ".join(row_vals))

        # 2. Cuerpo en orden real (párrafos + tablas sin perder columnas)
        body_elems = list(doc.element.body.iterchildren())
        para_map = {p._p: p for p in doc.paragraphs}
        table_map = {t._tbl: t for t in doc.tables}
        for el in body_elems:
            if el in para_map:
                _agregar(para_map[el].text)
            elif el in table_map:
                for row in table_map[el].rows:
                    seen_cells = set()
                    for cell in row.cells:
                        cid = id(cell._tc)
                        if cid in seen_cells:
                            continue
                        seen_cells.add(cid)
                        for cp in cell.paragraphs:
                            _agregar(cp.text)
        if not bloques:
            for p in doc.paragraphs:
                _agregar(p.text)

        # 3. Hipervínculos externos embebidos en relaciones del DOCX (sin repetir los ya visibles)
        enlaces_docx: List[str] = []
        texto_cmp = re.sub(r"\s+", "", " ".join(bloques).lower())
        vistos_enlaces_cmp = set()
        try:
            for rel in doc.part.rels.values():
                if "hyperlink" in str(rel.reltype).lower():
                    tgt = str(rel.target_ref or "").strip()
                    if tgt.startswith("mailto:"):
                        tgt = tgt[7:].strip()
                    tgt_cmp = _normalizar_url_cmp(tgt)
                    if tgt and tgt_cmp and tgt_cmp not in texto_cmp and tgt_cmp not in vistos_enlaces_cmp:
                        vistos_enlaces_cmp.add(tgt_cmp)
                        enlaces_docx.append(tgt)
        except Exception:
            pass
        if enlaces_docx:
            bloques.append("ENLACES DETECTADOS EN DOCUMENTO:")
            for link in enlaces_docx:
                _agregar(link)

        return "\n".join(bloques).strip()
    except Exception as e:
        logger.warning(f"Error con docx: {e}")
        return ""


def clean_think_tags(text: str) -> str:
    """Elimina etiquetas <think>...</think> y bloques de código markdown."""
    if not text:
        return ""
    if "</think>" in text:
        text = text.split("</think>")[-1].strip()
    else:
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()

    if "```json" in text:
        text = text.split("```json")[1].split("```")[0].strip()
    elif "```" in text:
        text = text.split("```")[1].split("```")[0].strip()

    return text.strip()


def repair_json(text: str) -> str:
    """Repara errores sintácticos comunes en JSONs generados por LLMs."""
    text = clean_think_tags(text)
    start = text.find("{")
    if start == -1:
        return text

    sub = text[start:].strip()
    sub = re.sub(r",\s*([\}\]])", r"\1", sub)

    open_sq = sub.count("[")
    close_sq = sub.count("]")
    open_cu = sub.count("{")
    close_cu = sub.count("}")

    if open_sq > close_sq:
        sub += "]" * (open_sq - close_sq)
    if open_cu > close_cu:
        sub += "}" * (open_cu - close_cu)

    return sub


def extract_json_safely(raw_text: str) -> Optional[Dict[str, Any]]:
    """Intenta parsear el JSON de múltiples formas resilientes."""
    cleaned = clean_think_tags(raw_text)

    for candidate in (cleaned, repair_json(cleaned)):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass

    match = re.search(r"(\{.*\})", repair_json(cleaned), re.DOTALL)
    if match:
        try:
            obj = json.loads(match.group(1))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass

    return None


def _extraer_contacto_y_enlaces_regex(raw_text: str) -> Dict[str, Any]:
    """Extrae correo, teléfono, ubicación real y URLs (LinkedIn, GitHub, portafolio) de forma determinística."""
    txt = str(raw_text or "")
    email_m = re.search(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", txt)
    email = email_m.group(0).strip() if email_m else ""

    phone_m = re.search(
        r"(?:\+\d{1,3}[\s\-.]?)?(?:\(?\d{3}\)?[\s\-.]?\d{3}[\s\-.]?\d{4})",
        txt,
    )
    telefono = re.sub(r"\s+", " ", phone_m.group(0)).strip() if phone_m else ""

    # Enlaces (completos o dominio/ruta)
    enlaces = {"linkedin": "", "github": "", "portafolio": ""}
    li_m = re.search(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9\-_%]+/?", txt, re.IGNORECASE)
    if li_m:
        u = li_m.group(0).rstrip(".,;)")
        enlaces["linkedin"] = u if u.startswith("http") else f"https://{u}"

    gh_m = re.search(r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9\-_.]+/?", txt, re.IGNORECASE)
    if gh_m:
        u = gh_m.group(0).rstrip(".,;)")
        enlaces["github"] = u if u.startswith("http") else f"https://{u}"

    for url_m in re.finditer(r"https?://[^\s<>()\"'\]]+", txt, re.IGNORECASE):
        u = url_m.group(0).rstrip(".,;)")
        u_low = u.lower()
        if "linkedin.com" in u_low or "github.com" in u_low:
            continue
        enlaces["portafolio"] = u
        break
    if not enlaces["portafolio"]:
        pm = re.search(r"(?:portafolio|portfolio|web|website)\s*:\s*([A-Za-z0-9.\-]+\.[A-Za-z]{2,}(?:/[^\s]*)?)", txt, re.IGNORECASE)
        if pm:
            val = pm.group(1).rstrip(".,;)")
            enlaces["portafolio"] = val if val.startswith("http") else f"https://{val}"

    ubicacion = ""
    loc_pats = [
        r"(santo domingo(?:\s+(?:este|oeste|norte))?(?:,\s*(?:rep[uú]blica dominicana|r\.?d\.?|dominican republic))?)",
        r"(distrito nacional(?:,\s*(?:rep[uú]blica dominicana|r\.?d\.?))?)",
        r"(santiago(?:\s+de\s+los\s+caballeros)?(?:,\s*(?:rep[uú]blica dominicana|r\.?d\.?))?)",
        r"((?:la romana|punta cana|b[aá]varo|san crist[oó]bal|puerto plata|la vega|san pedro de macor[ií]s|hig[üu]ey)(?:,\s*(?:rep[uú]blica dominicana|r\.?d\.?))?)",
        r"([A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)*,\s*(?:Rep[uú]blica Dominicana|Dominican Republic|R\.?D\.?|España|México|Colombia|Estados Unidos|USA))",
    ]
    for pat in loc_pats:
        lm = re.search(pat, txt, re.IGNORECASE)
        if lm:
            ubicacion = re.sub(r"\s+", " ", lm.group(1)).strip()
            break

    return {
        "email": email,
        "telefono": telefono,
        "ubicacion": ubicacion,
        "enlaces": enlaces,
    }


def _extraer_idiomas_regex(raw_text: str) -> List[Dict[str, str]]:
    """Detecta idiomas y su nivel real (nativo, intermedio, B2, etc.) cuando se mencionan explícitamente."""
    idiomas_conocidos = [
        ("Español", r"\bespa[ñn]ol\b|\bspanish\b"),
        ("Inglés", r"\bingl[eé]s\b|\benglish\b"),
        ("Francés", r"\bfranc[eé]s\b|\bfrench\b"),
        ("Portugués", r"\bportugu[eé]s\b|\bportuguese\b"),
        ("Alemán", r"\balem[aá]n\b|\bgerman\b"),
        ("Italiano", r"\bitaliano\b|\bitalian\b"),
        ("Mandarín", r"\bmandar[ií]n\b|\bchino\b|\bmandarin\b"),
    ]
    salida: List[Dict[str, str]] = []
    lines = [l.strip() for l in str(raw_text or "").splitlines() if l.strip()]
    for line in lines:
        low = line.lower()
        if not any(re.search(pat, low) for _, pat in idiomas_conocidos):
            continue
        # Dividir por comas o barras dentro de líneas de idiomas/habilidades
        for seg in re.split(r"[,;/•|]+", line):
            seg_clean = seg.strip()
            if not seg_clean or len(seg_clean) > 90:
                continue
            for nombre_std, pat in idiomas_conocidos:
                if re.search(pat, seg_clean, re.IGNORECASE):
                    lvl = ""
                    m_par = re.search(r"\(([^)]+)\)", seg_clean)
                    m_sep = re.search(r"[-–:]\s*([A-Za-zÁÉÍÓÚáéíóúñÑ0-9\-\s]{2,35})$", seg_clean)
                    if m_par:
                        lvl = m_par.group(1).strip()
                    elif m_sep:
                        cand = m_sep.group(1).strip()
                        if not re.search(pat, cand, re.IGNORECASE):
                            lvl = cand
                    else:
                        m_lvl = re.search(r"\b(nativo|native|fluido|fluent|biling[uü]e|avanzado|advanced|intermedio(?:-avanzado)?|intermediate|b[aá]sico|basic|[ABC][12])\b", seg_clean, re.IGNORECASE)
                        if m_lvl:
                            lvl = m_lvl.group(1).strip()
                    if not any(x["idioma"].lower() == nombre_std.lower() for x in salida):
                        salida.append({"idioma": nombre_std, "nivel": lvl})
                    break
    return salida


def _detectar_encabezado_seccion(linea: str) -> Optional[str]:
    """Identifica encabezados estándar de CV en español o inglés."""
    limpia = re.sub(r"[:\-\–\|•\*]+", " ", str(linea or "")).strip()
    if not limpia or len(limpia) > 65 or len(limpia.split()) > 6:
        return None
    low = re.sub(r"\s+", " ", limpia.lower())
    low_norm = "".join(c for c in unicodedata.normalize("NFD", low) if unicodedata.category(c) != "Mn")

    reglas = [
        ("resumen", r"^(perfil|perfil profesional|resumen|resumen profesional|sobre mi|acerca de|objetivo|objetivo profesional|profile|professional summary|summary|about me)$"),
        ("experiencia", r"^(experiencia|experiencia laboral|experiencia profesional|historial laboral|trayectoria|work experience|professional experience|experience|employment)$"),
        ("educacion", r"^(educacion|formacion|formacion academica|estudios|academic background|education)$"),
        ("certificaciones", r"^(certificaciones|certificaciones y cursos|cursos|cursos y certificaciones|diplomados|licencias|certifications|licenses|courses)$"),
        ("proyectos", r"^(proyectos|proyectos destacados|portafolio|projects|featured projects|key projects)$"),
        ("habilidades", r"^(habilidades|habilidades y competencias|habilidades tecnicas|competencias|tecnologias|conocimientos|aptitudes|skills|technical skills|core competencies)$"),
        ("idiomas", r"^(idiomas|lenguajes|languages)$"),
        ("enlaces", r"^(enlaces|enlaces profesionales|links|contacto|contact)$"),
    ]
    for nombre, pat in reglas:
        if re.match(pat, low_norm):
            return nombre
    return None


def heuristic_cv_parser(raw_text: str, filename: str) -> Dict[str, Any]:
    """Extractor determinístico multi-sección sin inventar placeholders falsos."""
    lines = [re.sub(r"\s+", " ", line).strip() for line in str(raw_text or "").splitlines() if line.strip()]
    contacto = _extraer_contacto_y_enlaces_regex(raw_text)

    # Dividir documento en bloques por sección
    secciones: Dict[str, List[str]] = {"top": []}
    sec_actual = "top"
    for ln in lines:
        if ln.upper().startswith("ENLACES DETECTADOS EN"):
            sec_actual = "enlaces"
            secciones.setdefault(sec_actual, [])
            continue
        sec_hit = _detectar_encabezado_seccion(ln)
        if sec_hit:
            sec_actual = sec_hit
            secciones.setdefault(sec_actual, [])
        else:
            secciones.setdefault(sec_actual, []).append(ln)

    # 1. Nombre y título profesional en cabecera
    nombre = ""
    profesion = ""
    for ln in secciones.get("top", [])[:8]:
        low = ln.lower()
        if any(tok in low for tok in ("@", "http", "linkedin", "github", "curriculum", "resume", "cv ")):
            continue
        if re.search(r"\d{3}[\s\-]\d{4}", ln):
            continue
        palabras = re.sub(r"[^\wÁÉÍÓÚáéíóúñÑ\s]", "", ln).strip().split()
        if not nombre and 2 <= len(palabras) <= 5 and len(ln) <= 60:
            nombre = ln
        elif nombre and not profesion and 1 <= len(palabras) <= 10 and len(ln) <= 85:
            profesion = ln
            break

    if not nombre:
        base_nom = os.path.splitext(os.path.basename(filename or "Curriculum"))[0]
        base_nom = re.sub(r"[_\-]+", " ", base_nom).strip()
        nombre = base_nom or "Candidato"

    # 2. Resumen
    resumen = " ".join(secciones.get("resumen", [])).strip()

    date_regex = re.compile(
        r"(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre|"
        r"ene|feb|mar|abr|may|jun|jul|ago|sep|oct|nov|dic|"
        r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|"
        r"(?:19|20)\d{2}).*(?:(?:19|20)\d{2}|presente|present|actualidad|actual)|^(?:19|20)\d{2}(?:\s*[-–/]\s*(?:(?:19|20)\d{2}|presente|actualidad))?$",
        re.IGNORECASE,
    )

    def _limpiar_bullet(s: str) -> str:
        return re.sub(r"^[•\-\*\u2022\u25cf\u25aa]+\s*", "", s).strip()

    # 3. Experiencia laboral (pares de cabecera Empresa/Puesto + Período + bullets reales)
    experiencia: List[Dict[str, str]] = []
    exp_lines = secciones.get("experiencia", [])
    current_job: Optional[Dict[str, Any]] = None
    buffer_hdr: List[str] = []

    def _flush_job():
        nonlocal current_job
        if current_job:
            pue = current_job.get("puesto") or ""
            emp = current_job.get("empresa") or ""
            per = current_job.get("periodo") or ""
            buls = current_job.get("bullets") or []
            desc = "\n".join(f"• {b}" for b in buls if b)
            if pue or emp or desc:
                experiencia.append({
                    "puesto": pue,
                    "empresa": emp,
                    "periodo": per,
                    "descripcion": desc,
                })
        current_job = None

    for ln in exp_lines:
        es_bullet = bool(re.match(r"^[•\-\*\u2022\u25cf\u25aa]\s+", ln))
        if not es_bullet and date_regex.search(ln) and len(ln) <= 115:
            # Detectar si la línea anterior ya iniciaba nuevo bloque o sigue cabecera
            if current_job and current_job.get("periodo") and (current_job.get("bullets") or len(buffer_hdr) == 0):
                _flush_job()
            if not current_job:
                current_job = {"puesto": "", "empresa": "", "periodo": "", "bullets": []}
            partes_pipe = [x.strip() for x in re.split(r"\s+\|\s+", ln) if x.strip()]
            if len(partes_pipe) >= 2 and date_regex.search(partes_pipe[-1]):
                current_job["periodo"] = partes_pipe[-1]
                buffer_hdr.extend(partes_pipe[:-1])
            else:
                current_job["periodo"] = ln
            if len(buffer_hdr) >= 2:
                current_job["empresa"] = buffer_hdr[-2]
                current_job["puesto"] = buffer_hdr[-1]
            elif len(buffer_hdr) == 1:
                if current_job["puesto"] and not current_job["empresa"]:
                    current_job["empresa"] = buffer_hdr[0]
                elif not current_job["puesto"]:
                    current_job["puesto"] = buffer_hdr[0]
            buffer_hdr = []
        elif es_bullet:
            if not current_job:
                current_job = {
                    "empresa": buffer_hdr[-2] if len(buffer_hdr) >= 2 else "",
                    "puesto": buffer_hdr[-1] if buffer_hdr else "",
                    "periodo": "",
                    "bullets": [],
                }
                buffer_hdr = []
            current_job["bullets"].append(_limpiar_bullet(ln))
        else:
            if current_job and not current_job.get("bullets") and not current_job.get("puesto") and len(ln) < 90:
                current_job["puesto"] = ln
            elif current_job and current_job.get("bullets") and len(ln) <= 95 and not ln.endswith("."):
                # Probable encabezado del próximo puesto antes de la línea de fecha
                _flush_job()
                buffer_hdr.append(ln)
            elif current_job and current_job.get("bullets"):
                current_job["bullets"].append(ln)
            else:
                buffer_hdr.append(ln)
                if len(buffer_hdr) > 3:
                    buffer_hdr = buffer_hdr[-2:]
    _flush_job()

    # 4. Educación
    educacion: List[Dict[str, str]] = []
    edu_lines = secciones.get("educacion", [])
    buf_edu: List[str] = []
    for ln in edu_lines:
        clean_ln = _limpiar_bullet(ln)
        if date_regex.search(clean_ln) and len(clean_ln) <= 110:
            per = clean_ln
            inst = buf_edu[-2] if len(buf_edu) >= 2 else (buf_edu[0] if len(buf_edu) == 1 else "")
            tit = buf_edu[-1] if len(buf_edu) >= 2 else ""
            if len(buf_edu) == 1:
                tit = buf_edu[0]
                inst = ""
            if tit or inst:
                educacion.append({"titulo": tit, "institucion": inst, "periodo": per})
            elif clean_ln:
                educacion.append({"titulo": clean_ln, "institucion": "", "periodo": ""})
            buf_edu = []
        else:
            buf_edu.append(clean_ln)
            if len(buf_edu) >= 2:
                # Si la línea nueva tiene palabras clave académicas y ya había institución sin fecha
                pass
    if buf_edu:
        for i in range(0, len(buf_edu), 2):
            a = buf_edu[i]
            b = buf_edu[i + 1] if i + 1 < len(buf_edu) else ""
            if any(k in b.lower() for k in ("universidad", "instituto", "college", "school", "academy")):
                educacion.append({"titulo": a, "institucion": b, "periodo": ""})
            elif b:
                educacion.append({"titulo": b, "institucion": a, "periodo": ""})
            else:
                educacion.append({"titulo": a, "institucion": "", "periodo": ""})

    # 5. Certificaciones
    certificaciones: List[Dict[str, str]] = []
    cert_lines = secciones.get("certificaciones", [])
    buf_cert: List[str] = []
    for ln in cert_lines:
        c = _limpiar_bullet(ln)
        if re.match(r"^(?:19|20)\d{2}$", c):
            if buf_cert:
                inst = buf_cert[-2] if len(buf_cert) >= 2 else ""
                tit = buf_cert[-1]
                certificaciones.append({"titulo": tit, "institucion": inst, "periodo": c})
                buf_cert = []
        else:
            m_year = re.search(r"\b((?:19|20)\d{2})\b", c)
            if m_year and len(buf_cert) == 0 and any(s in c for s in ("–", "-", "|", "(")):
                per = m_year.group(1)
                certificaciones.append({"titulo": re.sub(r"[\(\|]?\b(?:19|20)\d{2}\b\)?", "", c).strip(" -–|"), "institucion": "", "periodo": per})
            else:
                buf_cert.append(c)
    for rem in buf_cert:
        certificaciones.append({"titulo": rem, "institucion": "", "periodo": ""})

    # 6. Proyectos
    proyectos: List[Dict[str, str]] = []
    proj_lines = secciones.get("proyectos", [])
    cur_proj: Optional[Dict[str, Any]] = None
    for ln in proj_lines:
        es_b = bool(re.match(r"^[•\-\*\u2022]\s+", ln))
        if es_b:
            if cur_proj:
                cur_proj["bullets"].append(_limpiar_bullet(ln))
        elif date_regex.search(ln) and cur_proj:
            cur_proj["periodo"] = ln
        elif len(ln) <= 85 and not ln.endswith("."):
            if cur_proj:
                proyectos.append({
                    "nombre": cur_proj["nombre"],
                    "rol": cur_proj["rol"],
                    "periodo": cur_proj["periodo"],
                    "descripcion": "\n".join(f"• {x}" for x in cur_proj["bullets"]),
                })
            cur_proj = {"nombre": ln, "rol": "", "periodo": "", "bullets": []}
        elif cur_proj:
            cur_proj["bullets"].append(_limpiar_bullet(ln))
    if cur_proj:
        proyectos.append({
            "nombre": cur_proj["nombre"],
            "rol": cur_proj["rol"],
            "periodo": cur_proj["periodo"],
            "descripcion": "\n".join(f"• {x}" for x in cur_proj["bullets"]),
        })

    # 7. Idiomas y Habilidades reales
    idiomas = _extraer_idiomas_regex(raw_text)
    idiomas_nombres = {x["idioma"].lower() for x in idiomas}

    habilidades: List[str] = []
    seen_sk_norm: List[str] = []
    for ln in secciones.get("habilidades", []):
        # Remover prefijo de categoría tipo "Lenguajes:" o "Frameworks:"
        body_ln = re.sub(r"^[^:]{2,35}:\s*", "", ln) if ":" in ln else ln
        low_pref = ln.split(":", 1)[0].lower() if ":" in ln else ""
        if "idioma" in low_pref or "language" in low_pref:
            continue
        for item in re.split(r"[,;|•\u2022]+", body_ln):
            sk = item.strip(" .-•*")
            if _es_habilidad_redundante_o_ruido(sk, seen_sk_norm, idiomas_nombres):
                continue
            seen_sk_norm.append(_norm_txt(sk))
            habilidades.append(sk)

    experiencia = _deduplicar_experiencia_lista(experiencia)
    proyectos = _deduplicar_proyectos_lista(proyectos, contacto["enlaces"], experiencia)
    educacion, certificaciones = _deduplicar_educacion_y_certificaciones(educacion, certificaciones)
    resumen = _deduplicar_oraciones_texto(resumen)

    return {
        "id": int(time.time() * 1000),
        "nombre": f"CV {nombre}",
        "profesion": " • ".join(habilidades[:3]) if habilidades else profesion,
        "fecha": "Importado con IA",
        "principal": False,
        "formato": "harvard",
        "datos": {
            "nombreCompleto": nombre,
            "profesionTitulo": profesion,
            "email": contacto["email"],
            "telefono": contacto["telefono"],
            "ubicacion": contacto["ubicacion"],
            "resumen": resumen,
            "habilidades": habilidades,
            "experiencia": experiencia,
            "educacion": educacion,
            "certificaciones": certificaciones,
            "idiomas": idiomas,
            "proyectos": proyectos,
            "enlaces": contacto["enlaces"],
        },
    }


_CABECERAS_HABILIDADES_BASURA = {
    "lenguajes", "lenguajes de programacion", "lenguaje de programacion",
    "frameworks", "librerias", "frameworks y librerias",
    "front end", "frontend", "front end frameworks y librerias", "frontend frameworks",
    "back end", "backend", "backend frameworks y librerias", "backend frameworks",
    "base de datos", "bases de datos", "database", "databases",
    "sistemas operativos", "sistema operativo", "operating systems",
    "redes", "redes y sistemas", "sistemas y redes", "infraestructura",
    "herramientas", "tools", "software", "tecnologias", "tecnologias y herramientas",
    "habilidades", "habilidades tecnicas", "habilidades blandas", "competencias",
    "conocimientos", "aptitudes", "idiomas", "languages", "otros", "general",
}


def _deduplicar_vinetas_lista(desc: Any, excluir_textos: Optional[set] = None) -> str:
    """Normaliza viñetas eliminando líneas idénticas, casi duplicadas o enlaces redundantes."""
    if isinstance(desc, list):
        lines = [str(b).strip() for b in desc if str(b).strip()]
    else:
        raw = re.sub(r"\s*[•\u2022]\s+", "\n• ", str(desc or ""))
        lines = [l.strip() for l in raw.splitlines() if l.strip()]
    salida = []
    vistos = set()
    excl = excluir_textos or set()
    for ln in lines:
        limpia = re.sub(r"^[•\-\*\u2022]+\s*", "", ln).strip()
        if not limpia:
            continue
        k = _norm_txt(limpia)
        k_url = _normalizar_url_cmp(limpia)
        if not k or k in vistos or k in excl or (k_url and k_url in excl):
            continue
        vistos.add(k)
        salida.append(f"• {limpia}")
    return "\n".join(salida)


def _normalizar_lista_vinetas_simple(desc: Any) -> str:
    return _deduplicar_vinetas_lista(desc)


def _es_habilidad_redundante_o_ruido(sk: str, skills_existentes_norm: List[str], idiomas_vistos: set) -> bool:
    """Filtra encabezados sueltos, oraciones largas, idiomas repetidos y duplicados aproximados."""
    from difflib import SequenceMatcher

    sk_clean = str(sk or "").strip()
    if not sk_clean or len(sk_clean) < 2 or len(sk_clean) > 48 or len(sk_clean.split()) > 6:
        return True
    # Descartar fragmentos con paréntesis desbalanceados típicos de cortes heurísticos (ej. "Python (Django")
    if sk_clean.count("(") != sk_clean.count(")"):
        return True

    k = _norm_txt(sk_clean)
    if not k or k in _CABECERAS_HABILIDADES_BASURA:
        return True
    if sk_clean.lower().startswith(("http://", "https://", "www.")) or "@" in sk_clean:
        return True
    if any(re.search(r"(?:^|[^a-z0-9])" + re.escape(iv) + r"(?:$|[^a-z0-9])", k) for iv in idiomas_vistos):
        return True

    for ex_n in skills_existentes_norm:
        if k == ex_n:
            return True
        if len(k) >= 5 and len(ex_n) >= 5:
            if SequenceMatcher(None, k, ex_n).ratio() >= 0.88:
                return True
            # Evitar variantes triviales singular/plural ("base de datos" vs "bases de datos")
            if k.rstrip("s") == ex_n.rstrip("s"):
                return True
    return False


def _deduplicar_oraciones_texto(texto: str) -> str:
    """Elimina oraciones o líneas repetidas dentro del resumen."""
    raw = str(texto or "").strip()
    if not raw:
        return ""
    partes = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+", raw) if p.strip()]
    unicas: List[str] = []
    vistas = set()
    for p in partes:
        k = _norm_txt(p)
        if k and k not in vistas:
            vistas.add(k)
            unicas.append(p)
    return " ".join(unicas)


def _deduplicar_experiencia_lista(exp_list: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Fusiona o descarta puestos duplicados por (empresa, puesto, periodo)."""
    unicas: List[Dict[str, str]] = []
    mapa_idx: Dict[str, int] = {}
    for exp in exp_list:
        puesto = str(exp.get("puesto") or "").strip()
        empresa = str(exp.get("empresa") or "").strip()
        periodo = str(exp.get("periodo") or "").strip()
        desc = _deduplicar_vinetas_lista(exp.get("descripcion") or "")
        if not (puesto or empresa or desc):
            continue
        clave = f"{_norm_txt(puesto)}|{_norm_txt(empresa)}|{_norm_txt(periodo)}"
        if clave in mapa_idx:
            i_prev = mapa_idx[clave]
            if len(desc) > len(unicas[i_prev].get("descripcion", "")):
                unicas[i_prev]["descripcion"] = desc
            continue
        mapa_idx[clave] = len(unicas)
        unicas.append({"puesto": puesto, "empresa": empresa, "periodo": periodo, "descripcion": desc})
    return unicas


def _deduplicar_proyectos_lista(
    proj_list: List[Dict[str, str]],
    enlaces_final: Dict[str, str],
    exp_list: List[Dict[str, str]],
) -> List[Dict[str, str]]:
    """Elimina proyectos duplicados, enlaces repetidos de perfil (GitHub/LinkedIn) o solapes con experiencia."""
    enlaces_norm = {_normalizar_url_cmp(v) for v in enlaces_final.values() if v}
    exp_claves = {f"{_norm_txt(e.get('puesto'))}|{_norm_txt(e.get('empresa'))}" for e in exp_list}
    vistos_nom = set()
    vistos_urls = set()
    salida: List[Dict[str, str]] = []

    for pr in proj_list:
        nombre = str(pr.get("nombre") or "").strip()
        rol = str(pr.get("rol") or "").strip()
        periodo = str(pr.get("periodo") or "").strip()
        nom_url = _normalizar_url_cmp(nombre) if re.match(r"^(?:https?://|www\.)", nombre, re.I) else ""
        excluir = set()
        if nombre:
            excluir.add(_norm_txt(nombre))
        if nom_url:
            excluir.add(nom_url)
        desc = _deduplicar_vinetas_lista(pr.get("descripcion") or "", excluir_textos=excluir)

        # Descartar si el proyecto es solo un enlace crudo de perfil (ya va en enlaces) sin aporte real
        if nom_url and nom_url in enlaces_norm and not desc:
            continue
        if nom_url and not desc and (not rol or _norm_txt(rol) in ("repositorio", "repositorio personal", "github", "linkedin", "portafolio")):
            continue
        if not nombre and not desc:
            continue

        nom_k = _norm_txt(nombre)
        if nom_k and nom_k in vistos_nom:
            continue
        if nom_url and nom_url in vistos_urls:
            continue
        if f"{nom_k}|{_norm_txt(rol)}" in exp_claves:
            continue

        if nom_k:
            vistos_nom.add(nom_k)
        if nom_url:
            vistos_urls.add(nom_url)
        salida.append({"nombre": nombre, "rol": rol, "periodo": periodo, "descripcion": desc})
    return salida


def _deduplicar_educacion_y_certificaciones(
    edu_list: List[Dict[str, str]],
    cert_list: List[Dict[str, str]],
) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """Deduplica formación y cursos internamente y evita repetir cursos dentro de educación."""
    certs_clean: List[Dict[str, str]] = []
    certs_vistos = set()
    for c in cert_list:
        tit = str(c.get("titulo") or "").strip()
        inst = str(c.get("institucion") or "").strip()
        per = str(c.get("periodo") or "").strip()
        if not (tit or inst):
            continue
        k = f"{_norm_txt(tit)}|{_norm_txt(inst)}"
        if k in certs_vistos or (_norm_txt(tit) and _norm_txt(tit) in {_norm_txt(x["titulo"]) for x in certs_clean}):
            continue
        certs_vistos.add(k)
        certs_clean.append({"titulo": tit, "institucion": inst, "periodo": per})

    titulos_cert_norm = {_norm_txt(c["titulo"]) for c in certs_clean if c["titulo"]}
    edu_clean: List[Dict[str, str]] = []
    edu_vistos = set()
    for ed in edu_list:
        tit = str(ed.get("titulo") or "").strip()
        inst = str(ed.get("institucion") or "").strip()
        per = str(ed.get("periodo") or "").strip()
        if not (tit or inst):
            continue
        tit_k = _norm_txt(tit)
        k = f"{tit_k}|{_norm_txt(inst)}"
        if k in edu_vistos or (tit_k and tit_k in titulos_cert_norm):
            continue
        if tit_k and any(tit_k == _norm_txt(x["titulo"]) and _norm_txt(inst) == _norm_txt(x["institucion"]) for x in edu_clean):
            continue
        edu_vistos.add(k)
        edu_clean.append({"titulo": tit, "institucion": inst, "periodo": per})
    return edu_clean, certs_clean


def _complementar_extraccion_deterministica(parsed: Dict[str, Any], raw_text: str, filename: str) -> Dict[str, Any]:
    """Combina el JSON del LLM con respaldo determinístico y elimina datos redundantes entre secciones."""
    heur = heuristic_cv_parser(raw_text, filename)
    h_d = heur["datos"]
    d = parsed.get("datos") if isinstance(parsed.get("datos"), dict) else {}
    corpus_low = _norm_txt(raw_text)

    # 1. Datos de contacto y cabecera (deduplicando oraciones del resumen)
    contacto_rx = _extraer_contacto_y_enlaces_regex(raw_text)
    d["nombreCompleto"] = str(d.get("nombreCompleto") or "").strip() or h_d["nombreCompleto"]
    d["profesionTitulo"] = str(d.get("profesionTitulo") or "").strip() or h_d["profesionTitulo"]
    d["email"] = str(d.get("email") or "").strip() or contacto_rx["email"]
    d["telefono"] = str(d.get("telefono") or "").strip() or contacto_rx["telefono"]
    d["ubicacion"] = str(d.get("ubicacion") or "").strip() or contacto_rx["ubicacion"]
    d["resumen"] = _deduplicar_oraciones_texto(str(d.get("resumen") or "").strip() or h_d["resumen"])

    # 2. Enlaces estructurados (deduplicando URLs equivalentes)
    enlaces_ia = d.get("enlaces") if isinstance(d.get("enlaces"), dict) else {}
    enlaces_final = {}
    enlaces_vistos_cmp = set()
    for k in ("linkedin", "github", "portafolio"):
        val_ia = str(enlaces_ia.get(k) or "").strip()
        val_rx = str(contacto_rx["enlaces"].get(k) or "").strip()
        if val_ia and _normalizar_url_cmp(val_ia) in corpus_low.replace(" ", ""):
            cand = val_ia
        else:
            cand = val_rx or val_ia
        cand_cmp = _normalizar_url_cmp(cand)
        if cand and cand_cmp not in enlaces_vistos_cmp:
            enlaces_vistos_cmp.add(cand_cmp)
            enlaces_final[k] = cand
        else:
            enlaces_final[k] = ""
    d["enlaces"] = enlaces_final

    # 3. Experiencia laboral (deduplicando puestos y viñetas repetidas)
    exp_list = []
    if isinstance(d.get("experiencia"), list):
        for exp in d["experiencia"]:
            if not isinstance(exp, dict):
                continue
            puesto = str(exp.get("puesto") or exp.get("cargo") or "").strip()
            empresa = str(exp.get("empresa") or "").strip()
            periodo = str(exp.get("periodo") or "").strip()
            desc = _deduplicar_vinetas_lista(exp.get("descripcion") or "")
            if puesto or empresa or desc:
                exp_list.append({"puesto": puesto, "empresa": empresa, "periodo": periodo, "descripcion": desc})
    if not exp_list and h_d.get("experiencia"):
        exp_list = h_d["experiencia"]
    d["experiencia"] = _deduplicar_experiencia_lista(exp_list)

    # 4. Proyectos (sin repetir enlaces de perfil ni puestos ya listados en experiencia)
    proj_list = []
    if isinstance(d.get("proyectos"), list):
        for pr in d["proyectos"]:
            if not isinstance(pr, dict):
                continue
            nombre = str(pr.get("nombre") or pr.get("titulo") or pr.get("puesto") or "").strip()
            rol = str(pr.get("rol") or pr.get("tecnologias") or pr.get("empresa") or "").strip()
            periodo = str(pr.get("periodo") or "").strip()
            desc = _deduplicar_vinetas_lista(pr.get("descripcion") or "")
            if nombre or desc:
                proj_list.append({"nombre": nombre, "rol": rol, "periodo": periodo, "descripcion": desc})
    if not proj_list and h_d.get("proyectos"):
        proj_list = h_d["proyectos"]
    d["proyectos"] = _deduplicar_proyectos_lista(proj_list, enlaces_final, d["experiencia"])

    # 5 y 6. Educación y Certificaciones (deduplicación interna y cruzada)
    edu_list = []
    if isinstance(d.get("educacion"), list):
        for ed in d["educacion"]:
            if not isinstance(ed, dict):
                continue
            tit = str(ed.get("titulo") or ed.get("grado") or "").strip()
            inst = str(ed.get("institucion") or ed.get("universidad") or "").strip()
            per = str(ed.get("periodo") or "").strip()
            if tit or inst:
                edu_list.append({"titulo": tit, "institucion": inst, "periodo": per})
    if not edu_list and h_d.get("educacion"):
        edu_list = h_d["educacion"]

    cert_list = []
    if isinstance(d.get("certificaciones"), list):
        for cert in d["certificaciones"]:
            if not isinstance(cert, dict):
                continue
            tit = str(cert.get("titulo") or cert.get("nombre") or cert.get("certificacion") or "").strip()
            inst = str(cert.get("institucion") or cert.get("emisor") or cert.get("entidad") or "").strip()
            per = str(cert.get("periodo") or cert.get("fecha") or "").strip()
            if tit or inst:
                cert_list.append({"titulo": tit, "institucion": inst, "periodo": per})
    if not cert_list and h_d.get("certificaciones"):
        cert_list = h_d["certificaciones"]

    d["educacion"], d["certificaciones"] = _deduplicar_educacion_y_certificaciones(edu_list, cert_list)

    # 7. Idiomas (fusionar LLM + regex verificando existencia sin duplicar)
    idiomas_final: List[Dict[str, str]] = []
    idi_vistos = set()
    ia_idiomas = d.get("idiomas") if isinstance(d.get("idiomas"), list) else []
    for item in ia_idiomas + h_d.get("idiomas", []):
        if isinstance(item, str):
            idi_nom = item.strip()
            lvl = ""
        elif isinstance(item, dict):
            idi_nom = str(item.get("idioma") or item.get("nombre") or "").strip()
            lvl = str(item.get("nivel") or "").strip()
        else:
            continue
        if not idi_nom:
            continue
        k = _norm_txt(idi_nom)
        if k not in corpus_low:
            continue
        if k not in idi_vistos:
            idi_vistos.add(k)
            idiomas_final.append({"idioma": idi_nom, "nivel": lvl})
        elif lvl:
            for ex in idiomas_final:
                if _norm_txt(ex["idioma"]) == k and not ex["nivel"]:
                    ex["nivel"] = lvl
    d["idiomas"] = idiomas_final

    # 8. Habilidades: priorizar lista limpia del LLM, filtrar cabeceras/frases/duplicados y completar solo faltantes reales
    skills_final: List[str] = []
    seen_sk_list: List[str] = []
    ia_skills = d.get("habilidades") if isinstance(d.get("habilidades"), list) else []
    for raw_sk in ia_skills:
        sk = str(raw_sk or "").strip()
        if _es_habilidad_redundante_o_ruido(sk, seen_sk_list, idi_vistos):
            continue
        seen_sk_list.append(_norm_txt(sk))
        skills_final.append(sk)

    # Solo usar respaldo heurístico para habilidades atómicas genuinas que no fueron cubiertas ya por el LLM
    for raw_sk in h_d.get("habilidades", []):
        sk = str(raw_sk or "").strip()
        if _es_habilidad_redundante_o_ruido(sk, seen_sk_list, idi_vistos):
            continue
        sk_n = _norm_txt(sk)
        if len(ia_skills) >= 3 and any(sk_n in ex or ex in sk_n for ex in seen_sk_list if len(ex) >= 3):
            continue
        seen_sk_list.append(sk_n)
        skills_final.append(sk)
    d["habilidades"] = skills_final

    # Deduplicar subtítulo de tarjeta (" • ")
    prof_raw = str(parsed.get("profesion") or "").strip()
    if prof_raw:
        partes_p = []
        vistos_p = set()
        for part in re.split(r"\s*[•|/]+\s*", prof_raw):
            pt = part.strip()
            pk = _norm_txt(pt)
            if pt and pk not in vistos_p:
                vistos_p.add(pk)
                partes_p.append(pt)
        prof_final = " • ".join(partes_p[:3])
    else:
        prof_final = " • ".join(skills_final[:3]) if skills_final else d["profesionTitulo"]

    # Metadatos estables
    return {
        "id": int(time.time() * 1000),
        "nombre": str(parsed.get("nombre") or "").strip() or f"CV {d['nombreCompleto']}",
        "profesion": prof_final,
        "fecha": "Importado con IA",
        "principal": False,
        "formato": parsed.get("formato") or "harvard",
        "datos": d,
    }


async def parse_cv_with_qwen(raw_text: str, filename: str) -> Dict[str, Any]:
    """Utiliza el modelo LLM local activo en Ollama para extraer todos los datos reales del CV."""
    clean_text = re.sub(r"\r\n|\r", "\n", raw_text)
    clean_text = re.sub(r"\n{3,}", "\n\n", clean_text).strip()
    truncated_text = clean_text[:28000]

    system_prompt = (
        "Eres un extractor estructurado de currículums de máxima fidelidad.\n"
        "Tu único objetivo es extraer el 100% DE LOS DATOS REALES presentes en el documento sin omitir empleos, estudios, certificaciones, proyectos, habilidades, idiomas ni enlaces.\n"
        "REGLA CRÍTICA: NUNCA inventes ni asumas información ausente. Si un dato no aparece en el texto, déjalo en \"\" o [].\n"
        "Responde ÚNICAMENTE con un objeto JSON válido."
    )

    user_prompt = f"""Extrae absolutamente toda la información real del siguiente currículum en JSON estricto.

REGLAS OBLIGATORIAS (CERO REDUNDANCIA):
1. "experiencia": UN elemento único por cada empleo, cargo, pasantía o trabajo freelance del texto (sin omitir ninguno ni repetir el mismo cargo dos veces). Conserva viñetas únicas en "descripcion" separadas por "\\n" comenzando por "• " sin repetir frases idénticas.
2. "proyectos": Si menciona proyectos personales o portafolio con contenido real, extráelos con keys exactas: "nombre", "rol", "periodo", "descripcion" (viñetas "• "). PROHIBIDO repetir un empleo aquí ni convertir la URL de GitHub/LinkedIn (que ya va en "enlaces") en un proyecto vacío sin descripción propia.
3. "educacion": UN elemento por cada carrera, licenciatura, ingeniería, maestría o formación técnica formal ("titulo", "institucion", "periodo"). No repitas aquí cursos que ya van en "certificaciones".
4. "certificaciones": UN elemento único por cada curso, diplomado, licencia o certificación profesional ("titulo", "institucion", "periodo").
5. "idiomas": Lista [{{"idioma": "...", "nivel": "..."}}] con los idiomas mencionados y su nivel si aparece.
6. "enlaces": URLs únicas de LinkedIn, GitHub y portafolio/web presentes en el texto o en 'ENLACES DETECTADOS'.
7. "habilidades": SOLO habilidades concretas y atómicas (herramientas, tecnologías, software, competencias reales), DEDUPLICADAS y SIN incluir encabezados de categoría (como "Lenguajes de programación", "Base de datos", "Sistemas operativos"), SIN copiar oraciones largas de funciones de la experiencia, y SIN repetir idiomas ni variantes duplicadas.
8. "nombreCompleto", "profesionTitulo", "email", "telefono", "ubicacion", "resumen": Extrae los valores reales exactos sin duplicar líneas ni inventar ejemplos.

SCHEMA JSON EXACTO:
{{
  "nombre": "CV <Nombre Completo>",
  "profesion": "<Máx 3 especialidades reales separadas por •>",
  "datos": {{
    "nombreCompleto": "",
    "profesionTitulo": "",
    "email": "",
    "telefono": "",
    "ubicacion": "",
    "resumen": "",
    "habilidades": [],
    "experiencia": [
      {{"puesto": "", "empresa": "", "periodo": "", "descripcion": "• ..."}}
    ],
    "proyectos": [
      {{"nombre": "", "rol": "", "periodo": "", "descripcion": "• ..."}}
    ],
    "educacion": [
      {{"titulo": "", "institucion": "", "periodo": ""}}
    ],
    "certificaciones": [
      {{"titulo": "", "institucion": "", "periodo": ""}}
    ],
    "idiomas": [
      {{"idioma": "", "nivel": ""}}
    ],
    "enlaces": {{"linkedin": "", "github": "", "portafolio": ""}}
  }}
}}

TEXTO DEL CURRÍCULUM:
\"\"\"
{truncated_text}
\"\"\""""

    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            model_to_use = await _seleccionar_modelo_ollama(client)
            payload = {
                "model": model_to_use,
                "think": False,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "format": "json",
                "stream": False,
                "options": {
                    "temperature": 0.05,
                    "num_predict": 4096,
                    "num_ctx": 16384,
                },
            }
            response = await client.post(OLLAMA_URL, json=payload)
            if response.status_code == 200:
                data = response.json()
                msg = data.get("message", {})
                content = (msg.get("content") or msg.get("thinking") or "").strip()
                parsed = extract_json_safely(content)
                if parsed and "datos" in parsed and isinstance(parsed["datos"], dict):
                    combinado = _complementar_extraccion_deterministica(parsed, clean_text, filename)
                    combinado["_model_used"] = model_to_use
                    d = combinado["datos"]
                    logger.info(
                        f"CV extraído ({model_to_use}): {len(d['experiencia'])} exp, {len(d['educacion'])} edu, "
                        f"{len(d['certificaciones'])} cert, {len(d['proyectos'])} proj, {len(d['habilidades'])} skills"
                    )
                    return combinado
            else:
                logger.warning(f"Ollama ({model_to_use}) respondió HTTP {response.status_code} en upload_cv")
    except Exception as e:
        logger.warning(f"Error procesando CV con Ollama ({e}); usando extractor determinístico")

    return heuristic_cv_parser(clean_text, filename)


@router.post("/api/upload_cv")
@router.post("/api/parse_cv")
async def upload_and_parse_cv(
    file: UploadFile = File(...),
    usuario_id: str = Query("default_user"),
    mejorar_ia: bool = Query(False),
    principal: bool = Query(False),
):
    """Endpoint para subir un archivo de CV (PDF, DOCX, TXT) y extraer todos sus datos reales."""
    filename = file.filename or "cv.pdf"
    content_bytes = await file.read()

    ext = filename.lower().split(".")[-1] if "." in filename else ""
    raw_text = ""

    if ext == "pdf":
        raw_text = extract_text_from_pdf(content_bytes)
    elif ext in ["docx", "doc"]:
        raw_text = extract_text_from_docx(content_bytes)
    elif ext in ["txt", "json"]:
        raw_text = content_bytes.decode("utf-8", errors="ignore")
    else:
        raw_text = content_bytes.decode("utf-8", errors="ignore")

    if not raw_text.strip():
        raise HTTPException(
            status_code=422,
            detail="No se detectó texto seleccionable dentro del archivo. Si es un PDF escaneado como imagen, expórtalo con capa de texto o súbelo en DOCX/TXT.",
        )

    parsed = await parse_cv_with_qwen(raw_text, filename)
    model_used = parsed.pop("_model_used", None) or MODEL_NAME

    if not parsed.get("id"):
        parsed["id"] = int(time.time() * 1000)

    if mejorar_ia:
        try:
            beautified = await beautify_cv_with_ollama(parsed)
            if isinstance(beautified, dict) and isinstance(beautified.get("cv"), dict):
                parsed = beautified["cv"]
        except Exception as e:
            logger.warning(f"No se pudo embellecer automáticamente tras subir CV ({e}); conservando extracción.")

    if principal:
        parsed["principal"] = True

    # Persistir automáticamente en MongoDB Community y vincular al usuario
    try:
        from curriculums_db import db_save_curriculum, db_set_principal_curriculum
        saved_cv = db_save_curriculum(parsed, usuario_id=usuario_id)
        if principal and saved_cv.get("id") is not None:
            db_set_principal_curriculum(saved_cv["id"], usuario_id=usuario_id)
            saved_cv["principal"] = True
        parsed = saved_cv
        try:
            from usuarios_db import db_vincular_curriculum_usuario
            linkedin_cv = ((parsed.get("datos") or {}).get("enlaces") or {}).get("linkedin") or ""
            db_vincular_curriculum_usuario(usuario_id, parsed.get("id"), url_linkedin=linkedin_cv)
        except Exception as link_err:
            logger.warning(f"Aviso vinculando CV al usuario: {link_err}")
    except Exception as e:
        logger.warning(f"Aviso al guardar CV parseado en MongoDB: {e}")

    return {
        "status": "success",
        "model_used": model_used,
        "filename": filename,
        "cv": parsed,
    }


# ==============================================================================
# Embellecimiento de CV con IA local (cero alucinaciones)
# ==============================================================================

OLLAMA_BASE_URL = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
PREFERRED_BEAUTIFY_MODELS = [
    "maternion/ling-3.0-tiny:8b",
    "qwen3.5:4b-q4_K_M",
    "qwen3.8:27b",
]


def _norm_txt(texto: Any) -> str:
    """Normaliza texto removiendo acentos y signos menores para verificación anti-alucinación."""
    s = str(texto or "").strip().lower()
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = re.sub(r"\s+", " ", s)
    return s


def _collect_source_corpus(cv: Dict[str, Any]) -> str:
    """Concatena todo el texto real existente en el currículum original."""
    datos = cv.get("datos") if isinstance(cv.get("datos"), dict) else cv
    partes: List[str] = [
        str(cv.get("nombre") or ""),
        str(cv.get("profesion") or ""),
    ]

    def _walk(val: Any):
        if isinstance(val, str):
            if val.strip():
                partes.append(val.strip())
        elif isinstance(val, list):
            for item in val:
                _walk(item)
        elif isinstance(val, dict):
            for v in val.values():
                _walk(v)

    _walk(datos)
    return "\n".join(partes)


def _tokens_significativos(texto: str) -> List[str]:
    stopwords = {
        "de", "del", "la", "el", "los", "las", "en", "y", "e", "o", "para", "por",
        "con", "sin", "un", "una", "al", "lo", "su", "sus", "a", "the", "and", "of",
        "in", "for", "with", "curso", "certificacion", "certificado", "diplomado",
        "proyecto", "sistema", "herramienta", "area", "profesional", "tecnico",
    }
    norm = _norm_txt(texto)
    tokens = re.findall(r"[a-z0-9\+\#\.]{2,}", norm)
    return [t for t in tokens if t not in stopwords]


def _es_entidad_fundamentada(entidad: str, corpus_norm: str) -> bool:
    """Comprueba si un puesto, empresa, estudio o proyecto tiene respaldo real en el CV original."""
    norm = _norm_txt(entidad)
    if not norm:
        return False
    if norm in corpus_norm:
        return True
    toks = _tokens_significativos(norm)
    if not toks:
        return False
    coincidencias = sum(1 for t in toks if t in corpus_norm)
    return coincidencias >= max(1, (len(toks) + 1) // 2)


def _normalizar_vinetas(desc: Any) -> str:
    if isinstance(desc, list):
        lineas = [str(x).strip() for x in desc if str(x).strip()]
    else:
        texto_raw = str(desc or "")
        # Si la IA devolvió viñetas en una sola línea ("• A • B"), separarlas por salto de línea
        texto_raw = re.sub(r"\s*[•\u2022]\s+", "\n• ", texto_raw)
        lineas = [l.strip() for l in texto_raw.split("\n") if l.strip()]
    salida = []
    for linea in lineas:
        limpia = re.sub(r"^[•\-\*\u2022]+\s*", "", linea).strip()
        if limpia:
            salida.append(f"• {limpia}")
    return "\n".join(salida)


def _extraer_numeros_corpus(corpus_norm: str) -> set:
    """Extrae todas las cantidades numéricas presentes en el corpus original."""
    nums = set()
    for raw in re.findall(r"(?<![a-z0-9])\d+(?:[.,]\d+)?(?![a-z0-9])", corpus_norm or ""):
        clean = raw.strip()
        nums.add(clean)
        nums.add(clean.replace(",", "").replace(".", ""))
        nums.add(clean.replace(",", "."))
    return nums


def _numero_esta_fundamentado(num_raw: str, corpus_norm: str, nums_corpus: set) -> bool:
    clean = _norm_txt(num_raw).rstrip("%").strip()
    if not clean:
        return True
    if clean in nums_corpus or clean.replace(",", "").replace(".", "") in nums_corpus:
        return True
    if clean.replace(",", ".") in nums_corpus:
        return True
    return clean in (corpus_norm or "")


def _detectar_valores_inventados_en_texto(texto_ia: str, corpus_norm: str) -> List[str]:
    """Detecta cifras, años, métricas, URLs, correos o acrónimos técnicos inventados por la IA."""
    texto = str(texto_ia or "").strip()
    if not texto:
        return []
    hallazgos: List[str] = []
    text_norm = _norm_txt(texto)
    corpus_compact = re.sub(r"\s+", "", corpus_norm or "")
    nums_corpus = _extraer_numeros_corpus(corpus_norm)

    # 1. Cualquier porcentaje o cantidad numérica suelta ausente del original
    for num in re.findall(r"(?<![a-z0-9])\d+(?:[.,]\d+)?%?(?![a-z0-9])", text_norm):
        if not _numero_esta_fundamentado(num, corpus_norm, nums_corpus):
            hallazgos.append(num)

    # 2. URLs y correos introducidos sin respaldo
    for url in re.findall(r"(?:https?://|www\.)\S+", texto, flags=re.IGNORECASE):
        u_clean = _norm_txt(re.sub(r"^https?://", "", url).rstrip("/.,;)"))
        if u_clean and u_clean not in corpus_norm and re.sub(r"\s+", "", u_clean) not in corpus_compact:
            hallazgos.append(url)
    for email in re.findall(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", texto):
        if _norm_txt(email) not in corpus_norm:
            hallazgos.append(email)

    # 3. Acrónimos en mayúsculas (>=2 letras) o herramientas CamelCase nuevas no presentes en el original
    ignorar_siglas = {"cv", "ii", "iii", "iv", "vi", "vii", "viii", "ix", "srl", "sas", "sa", "inc", "llc", "ltda"}
    tokens_tec = re.findall(r"\b(?:[A-ZÁÉÍÓÚÑ]{2,}[0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)\b", texto)
    for tok in tokens_tec:
        tok_norm = _norm_txt(tok)
        if not tok_norm or tok_norm in ignorar_siglas:
            continue
        tok_compact = re.sub(r"\s+", "", tok_norm)
        # Permitir si existe como palabra o token compacto en el corpus (ej. "fast api" -> "FastAPI")
        if re.search(r"(?:^|[^a-z0-9])" + re.escape(tok_norm) + r"(?:$|[^a-z0-9])", corpus_norm):
            continue
        if len(tok_compact) >= 3 and tok_compact in corpus_compact:
            continue
        hallazgos.append(tok)

    return hallazgos


def _limpiar_cifras_no_fundamentadas(texto_nuevo: str, corpus_norm: str, texto_original: str) -> str:
    """
    Verifica línea por línea (o párrafo) que el texto embellecido no contenga cifras, métricas,
    herramientas ni acrónimos inventados respecto al CV original.
    """
    nuevo = str(texto_nuevo or "").strip()
    orig = str(texto_original or "").strip()
    if not nuevo:
        return ""

    # Si es lista de viñetas/líneas, filtrar cada viñeta independientemente para no perder mejoras válidas
    if "\n" in nuevo or nuevo.startswith("•"):
        lineas = [l.strip() for l in nuevo.split("\n") if l.strip()]
        lineas_validas = [l for l in lineas if not _detectar_valores_inventados_en_texto(l, corpus_norm)]
        if lineas_validas:
            return "\n".join(lineas_validas)
        return orig

    # Para párrafos (ej. resumen): intentar conservar solo oraciones 100% fundamentadas
    if _detectar_valores_inventados_en_texto(nuevo, corpus_norm):
        oraciones = [s.strip() for s in re.split(r"(?<=[.!?])\s+", nuevo) if s.strip()]
        if len(oraciones) > 1:
            validas = [s for s in oraciones if not _detectar_valores_inventados_en_texto(s, corpus_norm)]
            if validas:
                return " ".join(validas)
        return orig
    return nuevo


def _buscar_item_original(
    item: Dict[str, Any],
    orig_list: List[Dict[str, Any]],
    fallback_idx: int,
    key_pairs: tuple,
) -> Dict[str, Any]:
    """Localiza el elemento original equivalente comparando entidad/puesto/título antes de usar índice."""
    mejor_item: Dict[str, Any] = {}
    mejor_score = 0
    cand_vals = [_norm_txt(item.get(k) or "") for k in key_pairs]

    for orig in orig_list:
        if not isinstance(orig, dict):
            continue
        score = 0
        for idx_k, k in enumerate(key_pairs):
            o_val = _norm_txt(orig.get(k) or "")
            c_val = cand_vals[idx_k]
            if not o_val or not c_val:
                continue
            if o_val == c_val:
                score += 4
            elif o_val in c_val or c_val in o_val:
                score += 2
        if score > mejor_score:
            mejor_score = score
            mejor_item = orig

    if mejor_item:
        return mejor_item
    if 0 <= fallback_idx < len(orig_list) and isinstance(orig_list[fallback_idx], dict):
        return orig_list[fallback_idx]
    return {}


def _sanitizar_y_verificar_cv(
    orig_cv: Dict[str, Any],
    ia_payload: Dict[str, Any],
    extra_corpus_text: str = "",
) -> Dict[str, Any]:
    """
    Aplica las mejoras de redacción y campos adicionales sugeridos por la IA,
    verificando determinísticamente que NO exista ningún dato inventado ni alucinado.
    """
    orig_datos = orig_cv.get("datos") if isinstance(orig_cv.get("datos"), dict) else {}
    ia_datos = ia_payload.get("datos") if isinstance(ia_payload.get("datos"), dict) else ia_payload

    corpus_bruto = _collect_source_corpus(orig_cv)
    if extra_corpus_text:
        corpus_bruto = f"{corpus_bruto}\n{extra_corpus_text}"
    corpus_norm = _norm_txt(corpus_bruto)

    # 1. Datos personales de contacto: preservar estrictamente los reales
    def _campo_fijo(key: str) -> str:
        val_orig = str(orig_datos.get(key) or "").strip()
        return val_orig

    nombre_completo = _campo_fijo("nombreCompleto")
    email = _campo_fijo("email")
    telefono = _campo_fijo("telefono")
    ubicacion = _campo_fijo("ubicacion")

    # Título profesional: mejora permitida solo si mantiene tokens del original y no infla jerarquía ("Senior", "Lead", etc.)
    titulo_orig = str(orig_datos.get("profesionTitulo") or "").strip()
    titulo_ia = str(ia_datos.get("profesionTitulo") or "").strip()
    rangos_jerarquicos = ("senior", "sr", "lead", "principal", "director", "jefe", "gerente", "architect", "arquitecto")
    inflado_jerarquia = any(
        re.search(r"\b" + r + r"\b", _norm_txt(titulo_ia))
        and not re.search(r"\b" + r + r"\b", corpus_norm)
        for r in rangos_jerarquicos
    )
    if titulo_ia and not inflado_jerarquia and not _detectar_valores_inventados_en_texto(titulo_ia, corpus_norm):
        if not titulo_orig or _es_entidad_fundamentada(titulo_ia, corpus_norm):
            profesion_titulo = titulo_ia
        else:
            profesion_titulo = titulo_orig
    else:
        profesion_titulo = titulo_orig

    # 2. Resumen profesional: mejorar estilo sin inventar métricas, años ni tecnologías ausentes
    resumen_orig = str(orig_datos.get("resumen") or "").strip()
    resumen_ia = str(ia_datos.get("resumen") or "").strip()
    if resumen_ia:
        resumen_ia = _limpiar_cifras_no_fundamentadas(resumen_ia, corpus_norm, resumen_orig)
    resumen_final = resumen_ia or resumen_orig

    # 3. Experiencia laboral: pulir bullets y verificar que empresas/puestos/fechas sean reales
    orig_exp = orig_datos.get("experiencia") if isinstance(orig_datos.get("experiencia"), list) else []
    ia_exp = ia_datos.get("experiencia") if isinstance(ia_datos.get("experiencia"), list) else []
    experiencia_final: List[Dict[str, str]] = []
    empresas_cubiertas = set()

    for idx, item in enumerate(ia_exp):
        if not isinstance(item, dict):
            continue
        puesto = str(item.get("puesto") or "").strip()
        empresa = str(item.get("empresa") or "").strip()
        periodo = str(item.get("periodo") or "").strip()
        desc = _normalizar_vinetas(item.get("descripcion") or "")

        # Localizar el empleo original equivalente y verificar que esté respaldado en el original
        base_item = _buscar_item_original(item, orig_exp, idx, ("empresa", "puesto"))
        if not (_es_entidad_fundamentada(empresa, corpus_norm) or _es_entidad_fundamentada(puesto, corpus_norm)):
            continue

        # No permitir inflación de rango ni datos inventados en puesto si difiere mucho del base_item
        if puesto and any(
            re.search(r"\b" + r + r"\b", _norm_txt(puesto)) and not re.search(r"\b" + r + r"\b", corpus_norm)
            for r in rangos_jerarquicos
        ):
            puesto = str(base_item.get("puesto") or "").strip()

        # No permitir fechas inventadas si no estaban en el original
        if periodo and _norm_txt(periodo) not in corpus_norm:
            anios_ia = re.findall(r"\b(?:19|20)\d{2}\b", periodo)
            if any(a not in corpus_norm for a in anios_ia):
                periodo = str(base_item.get("periodo") or "").strip()

        # Si la experiencia original tenía descripción vacía "", prohibido inventarle viñetas
        desc_orig_item = _normalizar_vinetas(base_item.get("descripcion") or "")
        if not desc_orig_item.strip():
            desc_final_item = ""
        else:
            desc_limpia = _limpiar_cifras_no_fundamentadas(desc, corpus_norm, desc_orig_item)
            desc_final_item = desc_limpia or desc_orig_item

        if puesto or empresa or desc_final_item:
            experiencia_final.append({
                "puesto": puesto or str(base_item.get("puesto") or "").strip(),
                "empresa": empresa or str(base_item.get("empresa") or "").strip(),
                "periodo": periodo or str(base_item.get("periodo") or "").strip(),
                "descripcion": desc_final_item,
            })
            if empresa:
                empresas_cubiertas.add(_norm_txt(empresa))

    # Garantizar cero pérdida de empleos reales del CV original
    for orig_item in orig_exp:
        if not isinstance(orig_item, dict):
            continue
        emp_o = str(orig_item.get("empresa") or "").strip()
        pue_o = str(orig_item.get("puesto") or "").strip()
        if not (emp_o or pue_o):
            continue
        ya_incluido = any(
            (_norm_txt(emp_o) and _norm_txt(emp_o) in _norm_txt(e.get("empresa", "")))
            or (_norm_txt(pue_o) and _norm_txt(pue_o) in _norm_txt(e.get("puesto", "")))
            for e in experiencia_final
        )
        if not ya_incluido:
            experiencia_final.append({
                "puesto": pue_o,
                "empresa": emp_o,
                "periodo": str(orig_item.get("periodo") or "").strip(),
                "descripcion": _normalizar_vinetas(orig_item.get("descripcion") or ""),
            })

    # 4. Educación y Certificaciones: separar solo si ambos tienen respaldo literal
    orig_edu = orig_datos.get("educacion") if isinstance(orig_datos.get("educacion"), list) else []
    ia_edu = ia_datos.get("educacion") if isinstance(ia_datos.get("educacion"), list) else []
    educacion_final: List[Dict[str, str]] = []
    for item in ia_edu:
        if not isinstance(item, dict):
            continue
        tit = str(item.get("titulo") or "").strip()
        inst = str(item.get("institucion") or "").strip()
        per = str(item.get("periodo") or "").strip()
        if not (tit or inst):
            continue
        if _es_entidad_fundamentada(tit, corpus_norm) or _es_entidad_fundamentada(inst, corpus_norm):
            if per and any(a not in corpus_norm for a in re.findall(r"\b(?:19|20)\d{2}\b", per)):
                per = ""
            educacion_final.append({"titulo": tit, "institucion": inst, "periodo": per})

    orig_cert = orig_datos.get("certificaciones") if isinstance(orig_datos.get("certificaciones"), list) else []
    ia_cert = ia_datos.get("certificaciones") if isinstance(ia_datos.get("certificaciones"), list) else []
    certificaciones_final: List[Dict[str, str]] = []
    for item in ia_cert:
        if not isinstance(item, dict):
            continue
        tit = str(item.get("titulo") or item.get("nombre") or "").strip()
        inst = str(item.get("institucion") or item.get("emisor") or "").strip()
        per = str(item.get("periodo") or "").strip()
        if not (tit or inst):
            continue
        if _es_entidad_fundamentada(tit, corpus_norm) and (not inst or _es_entidad_fundamentada(inst, corpus_norm)):
            if per and any(a not in corpus_norm for a in re.findall(r"\b(?:19|20)\d{2}\b", per)):
                per = ""
            certificaciones_final.append({"titulo": tit, "institucion": inst, "periodo": per})

    # Preservar cualquier educación/certificación original no incluida
    for orig_item in orig_edu:
        if not isinstance(orig_item, dict):
            continue
        tit_o = str(orig_item.get("titulo") or "").strip()
        inst_o = str(orig_item.get("institucion") or "").strip()
        if not (tit_o or inst_o):
            continue
        cubierto = any(
            (_norm_txt(tit_o) and _norm_txt(tit_o) in _norm_txt(x.get("titulo", "")))
            or (_norm_txt(inst_o) and _norm_txt(inst_o) in _norm_txt(x.get("institucion", "")))
            for x in (educacion_final + certificaciones_final)
        )
        if not cubierto:
            educacion_final.append({
                "titulo": tit_o,
                "institucion": inst_o,
                "periodo": str(orig_item.get("periodo") or "").strip(),
            })

    for orig_c in orig_cert:
        if isinstance(orig_c, dict) and (orig_c.get("titulo") or orig_c.get("institucion")):
            tit_c = str(orig_c.get("titulo") or "").strip()
            if not any(_norm_txt(tit_c) == _norm_txt(x.get("titulo", "")) for x in certificaciones_final):
                certificaciones_final.append({
                    "titulo": tit_c,
                    "institucion": str(orig_c.get("institucion") or "").strip(),
                    "periodo": str(orig_c.get("periodo") or "").strip(),
                })

    # Evitar duplicados entre Educación y Certificaciones (priorizar Certificaciones si ya fue clasificado allí)
    if certificaciones_final:
        titulos_cert = {_norm_txt(c.get("titulo", "")) for c in certificaciones_final if c.get("titulo")}
        educacion_final = [e for e in educacion_final if _norm_txt(e.get("titulo", "")) not in titulos_cert]

    # 5. Idiomas (extraer antes para no re-inyectarlos como habilidades sueltas si se movieron aquí)
    orig_idiomas = orig_datos.get("idiomas") if isinstance(orig_datos.get("idiomas"), list) else []
    ia_idiomas = ia_datos.get("idiomas") if isinstance(ia_datos.get("idiomas"), list) else []
    idiomas_final: List[Dict[str, str]] = []
    idiomas_vistos = set()

    for item in (ia_idiomas + orig_idiomas):
        if isinstance(item, str):
            idioma = item.strip()
            nivel = ""
        elif isinstance(item, dict):
            idioma = str(item.get("idioma") or item.get("nombre") or "").strip()
            nivel = str(item.get("nivel") or "").strip()
        else:
            continue
        if not idioma:
            continue
        id_norm = _norm_txt(idioma)
        if id_norm not in corpus_norm:
            continue
        if nivel and _norm_txt(nivel) not in corpus_norm:
            nivel = ""
        if id_norm not in idiomas_vistos:
            idiomas_vistos.add(id_norm)
            idiomas_final.append({"idioma": idioma, "nivel": nivel})

    # 6. Habilidades: deduplicar, normalizar y garantizar que estén en el CV original
    orig_skills = orig_datos.get("habilidades") if isinstance(orig_datos.get("habilidades"), list) else []
    ia_skills = ia_datos.get("habilidades") if isinstance(ia_datos.get("habilidades"), list) else []
    skills_final: List[str] = []
    skills_vistos = set()

    for s in ia_skills:
        s_str = str(s or "").strip()
        if not s_str:
            continue
        s_norm = _norm_txt(s_str)
        # Evitar repetir idiomas dentro de habilidades si ya pasaron a Idiomas
        if any(re.search(r"(?:^|[^a-z0-9])" + re.escape(id_v) + r"(?:$|[^a-z0-9])", s_norm) for id_v in idiomas_vistos):
            continue
        # Debe coincidir con una skill original o aparecer literalmente como palabra en el corpus real
        es_real = any(s_norm == _norm_txt(os_item) or s_norm in _norm_txt(os_item) for os_item in orig_skills)
        if not es_real:
            patron = r"(?:^|[^a-z0-9])" + re.escape(s_norm) + r"(?:$|[^a-z0-9])"
            es_real = bool(re.search(patron, corpus_norm))
        if es_real and s_norm not in skills_vistos:
            skills_vistos.add(s_norm)
            skills_final.append(s_str)

    for os_item in orig_skills:
        os_str = str(os_item or "").strip()
        if not os_str:
            continue
        os_norm = _norm_txt(os_str)
        # Si ya se extrajo a Idiomas, no duplicarlo en habilidades
        if any(re.search(r"(?:^|[^a-z0-9])" + re.escape(id_v) + r"(?:$|[^a-z0-9])", os_norm) for id_v in idiomas_vistos):
            continue
        # Solo omitir si ya existe exactamente o como palabra/token completo equivalente
        patron_exacto = r"(?:^|[^a-z0-9\+\#])" + re.escape(os_norm) + r"(?:$|[^a-z0-9\+\#])"
        ya_cubierta = any(
            os_norm == sv
            or (len(os_norm) >= 3 and re.search(patron_exacto, sv))
            or (len(sv) >= 3 and re.search(r"(?:^|[^a-z0-9\+\#])" + re.escape(sv) + r"(?:$|[^a-z0-9\+\#])", os_norm))
            for sv in skills_vistos
        )
        if not ya_cubierta:
            skills_vistos.add(os_norm)
            skills_final.append(os_str)

    # 7. Proyectos destacados (campo útil adicional, solo si están en el corpus original)
    orig_proj = orig_datos.get("proyectos") if isinstance(orig_datos.get("proyectos"), list) else []
    ia_proj = ia_datos.get("proyectos") if isinstance(ia_datos.get("proyectos"), list) else []
    proyectos_final: List[Dict[str, str]] = []
    proyectos_vistos = set()

    for idx_p, item in enumerate(ia_proj + orig_proj):
        if not isinstance(item, dict):
            continue
        nombre = str(item.get("nombre") or item.get("titulo") or item.get("puesto") or "").strip()
        rol = str(item.get("rol") or item.get("tecnologias") or "").strip()
        periodo = str(item.get("periodo") or "").strip()
        desc = _normalizar_vinetas(item.get("descripcion") or "")
        if not nombre or not _es_entidad_fundamentada(nombre, corpus_norm):
            continue
        nom_norm = _norm_txt(nombre)
        if nom_norm in proyectos_vistos:
            continue
        base_proj = _buscar_item_original(
            {"nombre": nombre, "rol": rol},
            orig_proj,
            idx_p if idx_p < len(orig_proj) else -1,
            ("nombre", "titulo", "rol"),
        )
        desc_orig_proj = _normalizar_vinetas(base_proj.get("descripcion") or "") if base_proj else ""
        if periodo and any(a not in corpus_norm for a in re.findall(r"\b(?:19|20)\d{2}\b", periodo)):
            periodo = str(base_proj.get("periodo") or "").strip() if base_proj else ""
        proyectos_vistos.add(nom_norm)
        if base_proj and not desc_orig_proj.strip():
            desc_proj_final = ""
        else:
            desc_proj_final = _limpiar_cifras_no_fundamentadas(desc, corpus_norm, desc_orig_proj)
        proyectos_final.append({
            "nombre": nombre,
            "rol": rol if (not rol or _es_entidad_fundamentada(rol, corpus_norm)) else "",
            "periodo": periodo,
            "descripcion": desc_proj_final,
        })

    # 8. Enlaces profesionales (campo útil adicional, solo si URL/usuario aparece literalmente)
    orig_enlaces = orig_datos.get("enlaces") if isinstance(orig_datos.get("enlaces"), dict) else {}
    ia_enlaces = ia_datos.get("enlaces") if isinstance(ia_datos.get("enlaces"), dict) else {}
    enlaces_final: Dict[str, str] = {}
    for k in ("linkedin", "github", "portafolio"):
        val_orig = str(orig_enlaces.get(k) or "").strip()
        val_ia = str(ia_enlaces.get(k) or "").strip()
        if val_orig:
            enlaces_final[k] = val_orig
        elif val_ia and _norm_txt(val_ia.replace("https://", "").replace("http://", "").rstrip("/")) in corpus_norm:
            enlaces_final[k] = val_ia
        else:
            enlaces_final[k] = ""

    # Subtítulo de tarjeta
    profesion_card = str(ia_payload.get("profesion") or "").strip()
    if not profesion_card or _detectar_valores_inventados_en_texto(profesion_card, corpus_norm):
        profesion_card = str(orig_cv.get("profesion") or "").strip() or (
            " • ".join(skills_final[:3]) if skills_final else profesion_titulo
        )

    datos_limpios = dict(orig_datos)
    datos_limpios.update({
        "nombreCompleto": nombre_completo,
        "profesionTitulo": profesion_titulo,
        "email": email,
        "telefono": telefono,
        "ubicacion": ubicacion,
        "resumen": resumen_final,
        "habilidades": skills_final,
        "experiencia": experiencia_final,
        "educacion": educacion_final,
        "certificaciones": certificaciones_final,
        "idiomas": idiomas_final,
        "proyectos": proyectos_final,
        "enlaces": enlaces_final,
    })

    campos_extra_activos = []
    if idiomas_final:
        campos_extra_activos.append("Idiomas")
    if certificaciones_final:
        campos_extra_activos.append("Certificaciones")
    if proyectos_final:
        campos_extra_activos.append("Proyectos")
    if any(enlaces_final.values()):
        campos_extra_activos.append("Enlaces")

    mejoras_realizadas: List[str] = []
    titulo_card_orig = str(orig_cv.get("profesion") or "").strip()
    if profesion_titulo != titulo_orig or profesion_card != titulo_card_orig:
        mejoras_realizadas.append("Titular y encabezado profesional optimizados")

    if resumen_final != resumen_orig:
        if resumen_orig:
            mejoras_realizadas.append("Resumen profesional reestructurado en tono ejecutivo")
        else:
            mejoras_realizadas.append("Resumen profesional sintetizado con tus datos reales")

    orig_exp_descs = [
        _normalizar_vinetas(item.get("descripcion") or "")
        for item in orig_exp
        if isinstance(item, dict)
    ]
    exp_mejoradas = 0
    for idx_e, item_f in enumerate(experiencia_final):
        desc_ant = orig_exp_descs[idx_e] if idx_e < len(orig_exp_descs) else ""
        puesto_ant = str(orig_exp[idx_e].get("puesto") or "").strip() if idx_e < len(orig_exp) and isinstance(orig_exp[idx_e], dict) else ""
        if item_f.get("descripcion") != desc_ant or item_f.get("puesto") != puesto_ant:
            exp_mejoradas += 1
    if exp_mejoradas > 0:
        mejoras_realizadas.append(
            f"Experiencia laboral: viñetas de acción y redacción pulidas en {exp_mejoradas} puesto(s)"
        )

    orig_skills_clean = [str(s or "").strip() for s in orig_skills if str(s or "").strip()]
    if skills_final != orig_skills_clean and skills_final:
        if len(skills_final) < len(orig_skills_clean):
            mejoras_realizadas.append("Habilidades deduplicadas, estandarizadas y ordenadas")
        else:
            mejoras_realizadas.append("Habilidades estandarizadas y organizadas por relevancia")

    if len(certificaciones_final) > len(orig_cert):
        mejoras_realizadas.append(
            f"Certificaciones y cursos organizados en sección propia ({len(certificaciones_final)})"
        )
    elif certificaciones_final != orig_cert or educacion_final != orig_edu:
        mejoras_realizadas.append("Formación académica y certificaciones normalizadas")

    if len(idiomas_final) > len(orig_idiomas):
        mejoras_realizadas.append(f"Idiomas separados y organizados ({len(idiomas_final)})")
    elif idiomas_final != orig_idiomas and idiomas_final:
        mejoras_realizadas.append("Sección de idiomas normalizada")

    if proyectos_final != orig_proj and proyectos_final:
        mejoras_realizadas.append(f"Proyectos destacados reestructurados ({len(proyectos_final)})")

    orig_enlaces_norm = {k: str(orig_enlaces.get(k) or "").strip() for k in ("linkedin", "github", "portafolio")}
    if enlaces_final != orig_enlaces_norm and any(enlaces_final.values()):
        mejoras_realizadas.append("Enlaces profesionales organizados")

    resultado = dict(orig_cv)
    resultado["profesion"] = profesion_card
    resultado["datos"] = datos_limpios
    return {
        "cv": resultado,
        "campos_extra_activos": campos_extra_activos,
        "mejoras_realizadas": mejoras_realizadas,
    }


async def _seleccionar_modelo_ollama(client: httpx.AsyncClient) -> str:
    """Prioriza un modelo ya cargado en VRAM o disponible localmente para evitar latencia innecesaria."""
    try:
        ps_resp = await client.get(f"{OLLAMA_BASE_URL}/api/ps", timeout=3.0)
        if ps_resp.status_code == 200:
            loaded = [m.get("name") for m in ps_resp.json().get("models", []) if "embed" not in (m.get("name") or "").lower()]
            for pref in PREFERRED_BEAUTIFY_MODELS:
                if pref in loaded:
                    return pref
            if loaded:
                return loaded[0]
        tags_resp = await client.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=3.0)
        if tags_resp.status_code == 200:
            avail = [m.get("name") for m in tags_resp.json().get("models", []) if "embed" not in (m.get("name") or "").lower()]
            for pref in PREFERRED_BEAUTIFY_MODELS:
                if pref in avail:
                    return pref
            if avail:
                return avail[0]
    except Exception:
        pass
    return MODEL_NAME


async def beautify_cv_with_ollama(cv_obj: Dict[str, Any]) -> Dict[str, Any]:
    """Reestructura y mejora la redacción profesional del CV con Ollama local sin inventar información."""
    datos = cv_obj.get("datos") if isinstance(cv_obj.get("datos"), dict) else cv_obj
    corpus_minimo = " ".join([
        str(datos.get("nombreCompleto") or ""),
        str(datos.get("profesionTitulo") or ""),
        str(datos.get("resumen") or ""),
        json.dumps(datos.get("habilidades") or [], ensure_ascii=False),
        json.dumps(datos.get("experiencia") or [], ensure_ascii=False),
        json.dumps(datos.get("educacion") or [], ensure_ascii=False),
        json.dumps(datos.get("certificaciones") or [], ensure_ascii=False),
        json.dumps(datos.get("idiomas") or [], ensure_ascii=False),
        json.dumps(datos.get("proyectos") or [], ensure_ascii=False),
    ]).strip()

    if len(re.sub(r'[\[\]\{\}"\'\s,]', "", corpus_minimo)) < 25:
        raise HTTPException(
            status_code=400,
            detail="El currículum casi no tiene contenido real. Agrega primero tu resumen, experiencia, educación o habilidades para que la IA pueda mejorarlo sin inventar datos."
        )

    cv_entrada_json = json.dumps({
        "nombre": cv_obj.get("nombre", ""),
        "profesion": cv_obj.get("profesion", ""),
        "datos": {
            "nombreCompleto": datos.get("nombreCompleto", ""),
            "profesionTitulo": datos.get("profesionTitulo", ""),
            "email": datos.get("email", ""),
            "telefono": datos.get("telefono", ""),
            "ubicacion": datos.get("ubicacion", ""),
            "resumen": datos.get("resumen", ""),
            "habilidades": datos.get("habilidades", []),
            "experiencia": datos.get("experiencia", []),
            "educacion": datos.get("educacion", []),
            "certificaciones": datos.get("certificaciones", []),
            "idiomas": datos.get("idiomas", []),
            "proyectos": datos.get("proyectos", []),
            "enlaces": datos.get("enlaces", {}),
        }
    }, ensure_ascii=False, indent=2)

    system_prompt = (
        "Eres un editor ejecutivo experto en currículums (estándar Harvard / ATS). Redactas con claridad, precisión y alto impacto en el mismo idioma del currículum original (español o inglés).\n"
        "Tu misión es ELEVAR LA CALIDAD EDITORIAL DEL CURRÍCULUM manteniendo fidelidad absoluta a los hechos reales del candidato.\n"
        "REGLAS ESTRICTAS DE VERACIDAD (CERO ALUCINACIONES):\n"
        "1. NUNCA agregues números, años de experiencia (ej. prohibido inventar '5 años' si no dice '5 años'), porcentajes, montos, cantidades de usuarios/proyectos ni métricas que NO estén en el JSON original.\n"
        "2. NUNCA agregues tecnologías, herramientas, certificaciones, grados, idiomas, cargos superiores ('Senior', 'Lead', 'Gerente'), URLs ni empresas que no aparezcan explícitamente en el JSON de entrada.\n"
        "3. NO modifiques datos de contacto (nombreCompleto, email, telefono, ubicacion) ni rellenes campos vacíos inventando información. CRÍTICO: Si una experiencia o proyecto tiene \"descripcion\": \"\" en el original, DÉJALA EN \"\" (NO inventes responsabilidades).\n"
        "4. Qué SÍ debes mejorar activamente:\n"
        "   - Corrige ortografía, tildes, puntuación y mayúsculas técnicas oficiales (ej. 'javascript' -> 'JavaScript', 'fast api' -> 'FastAPI', 'excel' -> 'Microsoft Excel').\n"
        "   - Elimina muletillas, tono informal o primera persona en el resumen ('Soy una persona responsable que busca...' -> síntesis ejecutiva impersonal centrada en formación, rol y herramientas reales).\n"
        "   - Convierte párrafos densos o frases nominales en viñetas paralelas ('• ') iniciadas con verbos de acción concretos en pasado (empleos pasados) o presente (empleo actual), preservando EXACTAMENTE el alcance y los datos reales.\n"
        "   - Clasifica en 'idiomas', 'certificaciones', 'proyectos' o 'enlaces' datos reales que estén mezclados dentro de 'educacion', 'resumen' o 'habilidades', sin duplicarlos ni vaciar 'experiencia'.\n\n"
        "EJEMPLO DE TRANSFORMACIÓN PERMITIDA (sin inventar datos):\n"
        "- Entrada: \"arreglava computadoras, instalava windows y daba soporte a usuarios en la oficina\"\n"
        "- Salida: \"• Diagnostiqué y reparé equipos de cómputo e instalé sistemas operativos Windows.\\n• Brindé soporte técnico presencial a usuarios de oficina en resolución de incidencias.\"\n"
        "- PROHIBIDO hacer esto: añadir \"reduciendo fallos en 35%\" o \"usando Jira y Active Directory\" si eso no estaba en la entrada."
    )

    user_prompt = f"""Reestructura y pule profesionalmente este currículum en JSON estricto, mejorando su redacción ejecutiva SIN inventar ni añadir ningún dato inexistente:

CURRÍCULUM ORIGINAL (ÚNICA FUENTE DE VERDAD):
{cv_entrada_json}

ESPECIFICACIÓN DE SALIDA JSON:
- "profesion": Subtítulo corto fiel al perfil real (máx 3 áreas o tecnologías reales separadas por " • ").
- "datos":
  - "nombreCompleto", "email", "telefono", "ubicacion": Idénticos al original.
  - "profesionTitulo": Título profesional limpio, bien capitalizado y fiel al original (sin inflar seniority).
  - "resumen": Redacción ejecutiva impersonal en 2 a 4 oraciones claras y fluidas (nunca en 1ra persona singular 'Soy...'), usando solo experiencia, estudios y habilidades reales del candidato, sin cifras inventadas (si el resumen original está vacío y hay poca información, mantenlo breve y estrictamente factual).
  - "habilidades": Lista deduplicada, ordenada por relevancia técnica y con capitalización estándar oficial (excluye idiomas movidos a 'idiomas').
  - "experiencia": Lista completa de experiencias reales sin omitir ninguna. Si 'descripcion' tenía texto, devuélvela en viñetas separadas por "\\n• " iniciadas con verbo de acción fuerte y sin relleno. Si 'descripcion' original es "", devuélvela exactamente "".
  - "educacion": ÚNICAMENTE títulos académicos formales reales; traslada cursos, talleres o diplomados cortos a "certificaciones" sin duplicar.
  - "certificaciones": ÚNICAMENTE certificaciones/cursos reales presentes en el CV (o [] si no hay).
  - "idiomas": ÚNICAMENTE idiomas presentes en el CV [{{"idioma": "...", "nivel": "..."}}]; deja "nivel": "" si el original no lo menciona (o [] si no hay).
  - "proyectos": ÚNICAMENTE proyectos explícitos presentes en el CV [{{"nombre": "...", "rol": "...", "periodo": "...", "descripcion": "..."}}] (o [] si no hay).
  - "enlaces": {{"linkedin": "", "github": "", "portafolio": ""}} solo con URLs realmente presentes en el texto.

Devuelve ÚNICAMENTE el objeto JSON válido."""

    async with httpx.AsyncClient(timeout=150.0) as client:
        model_to_use = await _seleccionar_modelo_ollama(client)
        payload = {
            "model": model_to_use,
            "think": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "format": "json",
            "stream": False,
            "options": {
                "temperature": 0.12,
                "num_predict": 4096,
                "num_ctx": 16384,
            },
        }
        try:
            response = await client.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload)
            response.raise_for_status()
            data = response.json()
        except Exception as e:
            logger.error(f"Error consultando Ollama ({model_to_use}) en beautify_cv: {e}")
            raise HTTPException(
                status_code=503,
                detail=f"No se pudo conectar con la IA local de Ollama ({type(e).__name__}). Verifica que Ollama esté ejecutándose."
            )

    msg = data.get("message", {})
    raw_content = (msg.get("content") or msg.get("thinking") or "").strip()
    parsed = extract_json_safely(raw_content)
    if not parsed or not isinstance(parsed, dict):
        raise HTTPException(
            status_code=502,
            detail="La IA local devolvió un formato inesperado al reestructurar el CV. Inténtalo de nuevo."
        )

    verificado = _sanitizar_y_verificar_cv(cv_obj, parsed)
    return {
        "status": "success",
        "model_used": model_to_use,
        "cv": verificado["cv"],
        "campos_extra_activos": verificado["campos_extra_activos"],
        "mejoras_realizadas": verificado.get("mejoras_realizadas", []),
    }


@router.post("/api/beautify_cv")
@router.post("/api/cv/beautify")
async def beautify_cv_endpoint(payload: Dict[str, Any] = Body(...)):
    """Reestructura y embellece un CV con Ollama local garantizando cero datos inventados."""
    cv_obj = payload.get("cv") if isinstance(payload.get("cv"), dict) else payload
    return await beautify_cv_with_ollama(cv_obj)


# ==============================================================================
# Generación de CV personalizado desde entrevista guiada (Wizard + IA local)
# ==============================================================================

class ExperienciaEntrevistaItem(BaseModel):
    puesto: Optional[str] = ""
    empresa: Optional[str] = ""
    periodo: Optional[str] = ""
    descripcion: Optional[str] = ""


class EducacionEntrevistaItem(BaseModel):
    titulo: Optional[str] = ""
    institucion: Optional[str] = ""
    periodo: Optional[str] = ""


class EntrevistaCVRequest(BaseModel):
    usuario_id: str = "default_user"
    nombre_cv: Optional[str] = ""
    marcar_principal: bool = True
    nombre_completo: str
    email: Optional[str] = ""
    telefono: Optional[str] = ""
    ubicacion: Optional[str] = ""
    objetivo_o_profesion: Optional[str] = ""
    resumen_libre: Optional[str] = ""
    linkedin: Optional[str] = ""
    github: Optional[str] = ""
    portafolio: Optional[str] = ""
    sin_experiencia: bool = False
    experiencia_libre: Optional[str] = ""
    experiencias: Optional[List[ExperienciaEntrevistaItem]] = None
    educacion_libre: Optional[str] = ""
    educaciones: Optional[List[EducacionEntrevistaItem]] = None
    certificaciones_libre: Optional[str] = ""
    habilidades_texto: Optional[str] = ""
    idiomas_texto: Optional[str] = ""


def _parsear_lista_texto_libre(texto: str) -> List[str]:
    if not texto or not str(texto).strip():
        return []
    partes = re.split(r"[,;\n•|]+", str(texto))
    limpias = []
    vistas = set()
    for p in partes:
        val = p.strip().strip(".")
        if not val:
            continue
        k = val.lower()
        if k not in vistas:
            vistas.add(k)
            limpias.append(val)
    return limpias


def _parsear_idiomas_texto(texto: str) -> List[Dict[str, str]]:
    items = _parsear_lista_texto_libre(texto)
    salida: List[Dict[str, str]] = []
    for item in items:
        m = re.match(r"^([A-Za-zÁÉÍÓÚáéíóúñÑ\s]+?)(?:\s*[-:(]\s*([^)]+)\)?)?$", item)
        if m:
            idioma = (m.group(1) or "").strip()
            nivel = (m.group(2) or "").strip()
            if idioma:
                salida.append({"idioma": idioma, "nivel": nivel})
        else:
            salida.append({"idioma": item, "nivel": ""})
    return salida


def _construir_cv_base_entrevista(req: EntrevistaCVRequest) -> Tuple[Dict[str, Any], str]:
    """Construye el CV base determinístico y el corpus literal de la entrevista."""
    from datetime import datetime

    nombre_comp = (req.nombre_completo or "").strip()
    objetivo = (req.objetivo_o_profesion or "").strip()
    resumen_raw = (req.resumen_libre or "").strip()

    experiencias_est: List[Dict[str, str]] = []
    if not req.sin_experiencia:
        for item in (req.experiencias or []):
            pue = (item.puesto or "").strip()
            emp = (item.empresa or "").strip()
            per = (item.periodo or "").strip()
            desc = (item.descripcion or "").strip()
            if pue or emp or desc:
                experiencias_est.append({
                    "puesto": pue or "Experiencia Profesional",
                    "empresa": emp,
                    "periodo": per,
                    "descripcion": _normalizar_vinetas(desc) if desc else "",
                })

    educaciones_est: List[Dict[str, str]] = []
    for ed in (req.educaciones or []):
        tit = (ed.titulo or "").strip()
        inst = (ed.institucion or "").strip()
        per = (ed.periodo or "").strip()
        if tit or inst:
            educaciones_est.append({
                "titulo": tit,
                "institucion": inst,
                "periodo": per,
            })

    certs_est: List[Dict[str, str]] = []
    for c_item in _parsear_lista_texto_libre(req.certificaciones_libre or ""):
        certs_est.append({"titulo": c_item, "institucion": "", "periodo": ""})

    habilidades_est = _parsear_lista_texto_libre(req.habilidades_texto or "")
    idiomas_est = _parsear_idiomas_texto(req.idiomas_texto or "")

    enlaces = {
        "linkedin": (req.linkedin or "").strip(),
        "github": (req.github or "").strip(),
        "portafolio": (req.portafolio or "").strip(),
    }

    fecha_hoy = datetime.now().strftime("%d %b %Y")
    profesion_sub = " • ".join(habilidades_est[:3]) if habilidades_est else (objetivo or "Profesional")

    cv_base = {
        "id": int(time.time() * 1000),
        "nombre": (req.nombre_cv or "").strip() or f"CV {nombre_comp}",
        "profesion": profesion_sub[:80],
        "fecha": fecha_hoy,
        "principal": bool(req.marcar_principal),
        "formato": "harvard",
        "datos": {
            "nombreCompleto": nombre_comp,
            "profesionTitulo": objetivo or "Profesional",
            "email": (req.email or "").strip(),
            "telefono": (req.telefono or "").strip(),
            "ubicacion": (req.ubicacion or "").strip(),
            "resumen": resumen_raw or objetivo,
            "habilidades": habilidades_est,
            "experiencia": experiencias_est,
            "educacion": educaciones_est,
            "certificaciones": certs_est,
            "idiomas": idiomas_est,
            "proyectos": [],
            "enlaces": enlaces,
        },
    }

    corpus_extra = "\n".join([
        nombre_comp,
        objetivo,
        resumen_raw,
        (req.experiencia_libre or "").strip(),
        (req.educacion_libre or "").strip(),
        (req.certificaciones_libre or "").strip(),
        (req.habilidades_texto or "").strip(),
        (req.idiomas_texto or "").strip(),
        enlaces["linkedin"],
        enlaces["github"],
        enlaces["portafolio"],
    ])
    return cv_base, corpus_extra


@router.post("/api/cv/generar_desde_entrevista")
async def generar_cv_desde_entrevista_endpoint(req: EntrevistaCVRequest):
    """
    Transforma las respuestas guiadas del wizard en un CV profesional estructurado
    usando Ollama local (con validación anti-alucinación y fallback determinístico),
    lo guarda en MongoDB y lo vincula al usuario.
    """
    if len((req.nombre_completo or "").strip()) < 2:
        raise HTTPException(status_code=400, detail="Ingresa tu nombre completo para generar el currículum.")

    cv_base, corpus_extra = _construir_cv_base_entrevista(req)
    ia_aplicada = False
    model_used: Optional[str] = None
    aviso = ""
    campos_extra_activos: List[str] = []

    entrevista_payload = {
        "datos_personales": {
            "nombreCompleto": cv_base["datos"]["nombreCompleto"],
            "email": cv_base["datos"]["email"],
            "telefono": cv_base["datos"]["telefono"],
            "ubicacion": cv_base["datos"]["ubicacion"],
            "enlaces": cv_base["datos"]["enlaces"],
        },
        "perfil_y_objetivo": {
            "objetivo_o_profesion": (req.objetivo_o_profesion or "").strip(),
            "cuentanos_sobre_ti": (req.resumen_libre or "").strip(),
        },
        "experiencia_laboral": {
            "sin_experiencia": bool(req.sin_experiencia),
            "experiencias_estructuradas": cv_base["datos"]["experiencia"],
            "experiencia_texto_libre": (req.experiencia_libre or "").strip(),
        },
        "educacion_y_certificaciones": {
            "estudios_estructurados": cv_base["datos"]["educacion"],
            "educacion_texto_libre": (req.educacion_libre or "").strip(),
            "certificaciones_texto": (req.certificaciones_libre or "").strip(),
        },
        "habilidades_e_idiomas": {
            "habilidades_texto": (req.habilidades_texto or "").strip(),
            "idiomas_texto": (req.idiomas_texto or "").strip(),
        },
    }

    system_prompt = (
        "Eres un redactor ejecutivo y arquitecto de currículums profesional (estándar Harvard / ATS) en español.\n"
        "El candidato acaba de responder una entrevista guiada con sus propias palabras (algunas respuestas pueden ser informales o en texto libre).\n"
        "Tu objetivo es CREAR un currículum profesional altamente estructurado, claro e impactante usando ÚNICAMENTE la información provista en sus respuestas.\n"
        "REGLAS ESTRICTAS ANTI-ALUCINACIÓN:\n"
        "1. NUNCA inventes empresas, puestos, fechas, años, títulos universitarios, certificaciones, idiomas, porcentajes ni métricas numéricas que no estén en la entrevista.\n"
        "2. Si `sin_experiencia` es true, deja `experiencia: []`.\n"
        "3. Transforma frases cotidianas en redacción ejecutiva profesional (resumen impersonal en tercera persona de 2–4 oraciones y viñetas '\\n• ' iniciadas con verbos de acción en español).\n"
        "4. Preserva exactamente los datos de contacto y URLs reales.\n"
        "5. Responde ÚNICAMENTE con un objeto JSON válido."
    )

    user_prompt = f"""Convierte estas respuestas de entrevista en un currículum profesional JSON con esta estructura exacta:
{{
  "profesion": "Máx 3 especialidades reales separadas por •",
  "datos": {{
    "nombreCompleto": "exacto al original",
    "profesionTitulo": "Título profesional limpio y conciso",
    "email": "exacto",
    "telefono": "exacto",
    "ubicacion": "exacto",
    "resumen": "2 a 4 oraciones profesionales en tercera persona impersonal (ej. 'Profesional especializado en...')",
    "habilidades": ["lista limpia y capitalizada sin repetir idiomas"],
    "experiencia": [{{"puesto": "...", "empresa": "...", "periodo": "...", "descripcion": "• Verbo de acción...\\n• ..."}}],
    "educacion": [{{"titulo": "...", "institucion": "...", "periodo": "..."}}],
    "certificaciones": [{{"titulo": "...", "institucion": "...", "periodo": ""}}],
    "idiomas": [{{"idioma": "...", "nivel": "..."}}],
    "proyectos": [],
    "enlaces": {{"linkedin": "...", "github": "...", "portafolio": "..."}}
  }}
}}

RESPUESTAS DEL CANDIDATO:
{json.dumps(entrevista_payload, ensure_ascii=False, indent=2)}"""

    try:
        async with httpx.AsyncClient(timeout=95.0) as client:
            model_used = await _seleccionar_modelo_ollama(client)
            resp = await client.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={
                    "model": model_used,
                    "think": False,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "format": "json",
                    "stream": False,
                    "options": {
                        "temperature": 0.1,
                        "num_predict": 3500,
                        "num_ctx": 16384,
                    },
                },
            )
            resp.raise_for_status()
            msg = (resp.json() or {}).get("message") or {}
            raw_content = (msg.get("content") or msg.get("thinking") or "").strip()
            parsed = extract_json_safely(raw_content)

            if isinstance(parsed, dict) and parsed:
                verificado = _sanitizar_y_verificar_cv(cv_base, parsed, extra_corpus_text=corpus_extra)
                cv_base = verificado["cv"]
                campos_extra_activos = verificado.get("campos_extra_activos") or []
                ia_aplicada = True
            else:
                aviso = "La IA no devolvió JSON válido; se guardó la estructura base con tus respuestas."
    except Exception as exc:
        logger.warning("Ollama no disponible en generar_cv_desde_entrevista (%s); usando estructura base.", exc)
        aviso = "Ollama no estuvo disponible en este momento; guardamos tu CV estructurado para que puedas editarlo o embellecerlo luego."

    # Si Ollama falló o el usuario solo llenó texto libre de experiencia/educación sin tarjetas
    if not req.sin_experiencia and not cv_base["datos"].get("experiencia") and (req.experiencia_libre or "").strip():
        cv_base["datos"]["experiencia"] = [{
            "puesto": (req.objetivo_o_profesion or "").strip() or "Experiencia Laboral",
            "empresa": "",
            "periodo": "",
            "descripcion": _normalizar_vinetas(req.experiencia_libre or ""),
        }]
    if not cv_base["datos"].get("educacion") and (req.educacion_libre or "").strip():
        cv_base["datos"]["educacion"] = [{
            "titulo": (req.educacion_libre or "").strip(),
            "institucion": "",
            "periodo": "",
        }]

    usuario_id = (req.usuario_id or "default_user").strip() or "default_user"
    try:
        from curriculums_db import db_save_curriculum, db_set_principal_curriculum
        saved_cv = db_save_curriculum(cv_base, usuario_id=usuario_id)
        if req.marcar_principal and saved_cv.get("id") is not None:
            db_set_principal_curriculum(saved_cv["id"], usuario_id=usuario_id)
            saved_cv["principal"] = True
    except Exception as db_err:
        logger.error("Error guardando CV generado en MongoDB: %s", db_err)
        raise HTTPException(status_code=500, detail=f"No se pudo guardar el currículum en MongoDB: {db_err}")

    try:
        from usuarios_db import db_vincular_curriculum_usuario
        db_vincular_curriculum_usuario(
            usuario_id=usuario_id,
            cv_id=saved_cv.get("id"),
            url_linkedin=cv_base["datos"]["enlaces"].get("linkedin") or "",
        )
    except Exception as link_err:
        logger.warning("Aviso vinculando CV al usuario en Usuarios_App: %s", link_err)

    return {
        "status": "success",
        "ia_aplicada": ia_aplicada,
        "model_used": model_used,
        "aviso": aviso,
        "curriculum": saved_cv,
        "campos_extra_activos": campos_extra_activos,
    }
