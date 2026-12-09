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
MODEL_NAME = "qwen3.5:4b-q4_K_M"

def extract_text_from_pdf(file_bytes: bytes) -> str:
    """Extrae texto de un archivo PDF usando pdftotext -layout y pypdf para máxima cobertura."""
    text_poppler = ""
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", "-", "-"],
            input=file_bytes,
            capture_output=True,
            timeout=15
        )
        if proc.returncode == 0:
            text_poppler = proc.stdout.decode("utf-8", errors="ignore").strip()
    except Exception as e:
        logger.warning(f"Error con pdftotext layout: {e}")

    text_pypdf = ""
    try:
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(file_bytes))
        pages = []
        for i, page in enumerate(reader.pages):
            p_text = page.extract_text() or ""
            if p_text.strip():
                pages.append(p_text.strip())
        text_pypdf = "\n\n".join(pages).strip()
    except Exception as e:
        logger.warning(f"Error con pypdf: {e}")

    # Seleccionar la extracción más completa y rica
    if len(text_poppler) >= len(text_pypdf) and len(text_poppler) > 50:
        return text_poppler
    elif len(text_pypdf) > 50:
        return text_pypdf
    return text_poppler or text_pypdf

def extract_text_from_docx(file_bytes: bytes) -> str:
    """Extrae texto de un archivo DOCX usando python-docx."""
    try:
        import docx
        doc = docx.Document(io.BytesIO(file_bytes))
        return "\n".join([p.text for p in doc.paragraphs if p.text.strip()]).strip()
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
    
    # Limpiar bloques markdown ```json ... ```
    if "```json" in text:
        text = text.split("```json")[1].split("```")[0].strip()
    elif "```" in text:
        text = text.split("```")[1].split("```")[0].strip()
        
    return text.strip()

def repair_json(text: str) -> str:
    """Repara errores sintácticos comunes en JSONs generados por LLMs (comas sueltas, llaves abiertas)."""
    text = clean_think_tags(text)
    start = text.find("{")
    if start == -1:
        return text
    
    sub = text[start:].strip()
    # 1. Remover comas antes de cierres de llave o corchete (trailing commas)
    sub = re.sub(r",\s*([\}\]])", r"\1", sub)
    
    # 2. Si el texto se truncó al final, balancear corchetes y llaves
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
    """Intenta parsear el JSON de múltiples formas ultra-resilientes."""
    cleaned = clean_think_tags(raw_text)
    
    # Intento 1: json.loads directo
    try:
        return json.loads(cleaned)
    except Exception:
        pass
        
    # Intento 2: Reparación de comas y balanceo
    repaired = repair_json(cleaned)
    try:
        return json.loads(repaired)
    except Exception:
        pass
        
    # Intento 3: Extracción regex del bloque { ... } más externo
    match = re.search(r"(\{.*\})", repaired, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except Exception:
            pass

    return None

def heuristic_cv_parser(raw_text: str, filename: str) -> Dict[str, Any]:
    """Extractor heurístico de respaldo que extrae TODOS los empleos y estudios encontrados."""
    lines = [line.strip() for line in raw_text.split("\n") if line.strip()]
    
    # Nombre
    nombre = "Candidato"
    if lines:
        for line in lines[:5]:
            clean_l = re.sub(r"[^\w\s]", "", line).strip()
            words = clean_l.split()
            if 2 <= len(words) <= 5 and not any(w in line.lower() for w in ["curriculum", "resume", "cv", "perfil", "profile", "telefono", "email"]):
                nombre = line.strip()
                break
    
    # Contacto
    email_match = re.search(r"[\w\.-]+@[\w\.-]+\.\w+", raw_text)
    email = email_match.group(0) if email_match else ""
    
    phone_match = re.search(r"(?:\+?1[-.\s]?)?\(?[0-9]{3}\)?[-.\s]?[0-9]{3}[-.\s]?[0-9]{4}", raw_text)
    telefono = phone_match.group(0) if phone_match else ""
    
    ubicacion = "Santo Domingo, R.D."
    for loc in ["santo domingo", "santiago", "distrito nacional", "la romana", "bavaro", "punta cana", "san cristobal", "republica dominicana", "méxico", "colombia", "españa"]:
        if loc in raw_text.lower():
            ubicacion = loc.title() + (", R.D." if "r.d." not in loc.lower() and "republica" in loc.lower() else "")
            break

    # Profesión
    profesion = "Profesional Especializado"
    for p in ["desarrollador", "ingeniero", "diseñador", "administrador", "soporte", "analista", "coordinador", "gerente", "asistente", "técnico", "programador", "developer", "architect", "lead"]:
        for line in lines[:10]:
            if p in line.lower() and len(line) < 70:
                profesion = line.strip()
                break
        if profesion != "Profesional Especializado":
            break

    # Habilidades completas
    skills_vocab = [
        "React", "Node.js", "Python", "JavaScript", "TypeScript", "HTML5", "CSS3", "SQL",
        "PostgreSQL", "MySQL", "AWS", "Docker", "Kubernetes", "Git", "Figma", "Linux", "Cisco",
        "Windows Server", "TailwindCSS", "Next.js", "FastAPI", "Terraform", "CI/CD", "Redis",
        "MongoDB", "Qdrant", "Scrum", "Inglés", "Español", "Vue.js", "Angular", "Express",
        "C#", ".NET", "Java", "Spring Boot", "Jira", "Vitest", "Jest", "Storybook", "Shopify"
    ]
    detected_skills = []
    for s in skills_vocab:
        if re.search(r"\b" + re.escape(s) + r"\b", raw_text, re.IGNORECASE):
            if s not in detected_skills:
                detected_skills.append(s)

    if not detected_skills:
        detected_skills = ["Gestión de Proyectos", "Trabajo en Equipo", "Resolución de Problemas"]

    # Resumen
    resumen = ""
    for i, line in enumerate(lines[:15]):
        if any(w in line.lower() for w in ["resumen", "perfil", "sobre mí", "acerca de", "profile", "summary"]):
            resumen = " ".join(lines[i+1:i+6])
            break
    if not resumen and len(lines) > 2:
        resumen = f"Profesional enfocado en {profesion} con sólida trayectoria técnica y orientación al logro de resultados medibles."

    # EXPERIENCIA: Extraer múltiples empleos buscando patrones de fechas y puestos
    experiencia = []
    date_regex = re.compile(r"(?:19|20)\d{2}|presente|present|actualidad", re.IGNORECASE)
    
    current_job = None
    in_exp = False
    
    for line in lines:
        l_lower = line.lower()
        if any(h in l_lower for h in ["experiencia laboral", "experiencia profesional", "historial", "work experience", "employment"]):
            in_exp = True
            continue
        elif any(h in l_lower for h in ["educación", "educacion", "formación", "estudios", "education", "certificaciones", "habilidades", "skills"]):
            in_exp = False
            continue
            
        if in_exp:
            if date_regex.search(line) and len(line) < 100:
                if current_job:
                    experiencia.append(current_job)
                current_job = {
                    "puesto": "Puesto Profesional",
                    "empresa": line[:60],
                    "periodo": line[:40],
                    "descripcion": ""
                }
            elif current_job:
                if line.startswith(("•", "-", "*")):
                    clean_b = line.lstrip("•-* ").strip()
                    if current_job["descripcion"]:
                        current_job["descripcion"] += f"\n• {clean_b}"
                    else:
                        current_job["descripcion"] = f"• {clean_b}"
                elif len(line) < 60 and current_job["puesto"] == "Puesto Profesional":
                    current_job["puesto"] = line
                elif len(line) > 20:
                    clean_b = line.lstrip("•-* ").strip()
                    if current_job["descripcion"]:
                        current_job["descripcion"] += f"\n• {clean_b}"
                    else:
                        current_job["descripcion"] = f"• {clean_b}"
                        
    if current_job:
        experiencia.append(current_job)
        
    if not experiencia:
        experiencia.append({
            "puesto": profesion,
            "empresa": "Empresa del Sector",
            "periodo": "2022 – Presente",
            "descripcion": f"• Lideró iniciativas estratégicas y proyectos técnicos clave en el área de {profesion}.\n• Optimizó procesos operativos logrando mejoras de productividad medibles."
        })

    # EDUCACIÓN: Extraer múltiples grados o certificaciones
    educacion = []
    for line in lines:
        l_lower = line.lower()
        if any(term in l_lower for term in ["ingeniería", "licenciatura", "técnico", "maestría", "master", "universidad", "instituto", "certificate", "certificación", "pucmm", "intec", "uasd", "aws certified", "scrum"]):
            date_match = date_regex.search(line)
            periodo = date_match.group(0) if date_match else "Graduado"
            educacion.append({
                "titulo": line[:70],
                "institucion": "Institución Educativa / Emisora",
                "periodo": periodo
            })
            
    if not educacion:
        educacion.append({
            "titulo": f"Licenciatura / Ingeniería en {profesion}",
            "institucion": "Universidad / Institución Técnica",
            "periodo": "2018 – 2022"
        })

    return {
        "nombre": f"CV {nombre}",
        "profesion": " • ".join(detected_skills[:3]) if detected_skills else profesion,
        "fecha": "Importado con IA",
        "principal": False,
        "datos": {
            "nombreCompleto": nombre,
            "profesionTitulo": profesion,
            "email": email,
            "telefono": telefono,
            "ubicacion": ubicacion,
            "resumen": resumen,
            "habilidades": detected_skills,
            "experiencia": experiencia,
            "educacion": educacion
        }
    }

async def parse_cv_with_qwen(raw_text: str, filename: str) -> Dict[str, Any]:
    """Utiliza el modelo LLM local para estructurar absolutamente todos los datos del CV en Formato Harvard."""
    
    clean_text = re.sub(r"\r\n|\r", "\n", raw_text)
    clean_text = re.sub(r"\n{3,}", "\n\n", clean_text)
    clean_text = clean_text.strip()
    truncated_text = clean_text[:20000]

    system_prompt = (
        "You are an elite HR resume analyst and structured data extraction engine following the Official Harvard Resume Standard (Harvard FAS / Mignone Center for Career Success).\n"
        "You MUST NOT engage in internal monologue, reasoning, or long explanations.\n"
        "Your sole purpose is to extract 100% OF THE INFORMATION in the CV without omitting a single job position, company, university degree, diploma, course, certification, or skill.\n"
        "Return ONLY a valid, well-formed JSON object strictly conforming to the requested schema."
    )

    user_prompt = f"""Extrae absolutamente toda la información del siguiente currículum en formato JSON estricto siguiendo el Estándar Harvard.

REGLAS OBLIGATORIAS DE EXTRACCIÓN TOTAL (CERO OMISIÓN):

1. SECCIÓN EXPERIENCIA LABORAL ("experiencia"):
   - DEBES CREAR UN ELEMENTO SEPARADO POR CADA EMPLEO, EMPRESA, CARGO, PASANTÍA O ROL QUE APAREZCA EN EL CV.
   - Si el candidato tiene 3, 4, 5 o más empleos en su historia laboral, "experiencia" DEBE CONTENER TODOS LOS ELEMENTOS.
   - NUNCA omitas empleos antiguos, pasantías, voluntariados ni trabajos freelance.
   - NUNCA agrupes múltiples empleos en uno solo.
   - "puesto": Cargo exacto.
   - "empresa": Nombre oficial de la empresa o entidad.
   - "periodo": Rango de fechas exacto (ej: "Marzo 2023 – Presente", "2018 – 2020").
   - "descripcion": TODAS las funciones y logros de ese puesto, formateadas obligatoriamente como viñetas separadas por "\\n", donde CADA viñeta comienza con "• ". Extrae cada una de las viñetas originales; no resumas ni elimines logros ni métricas.

2. SECCIÓN PROYECTOS ("proyectos"):
   - Si el currículum lista proyectos independientes, freelance, aplicaciones creadas o portafolio, extráelos en la lista "proyectos":
     * "puesto": Rol en el proyecto o título del proyecto.
     * "empresa": Nombre del cliente, producto o "Proyecto Independiente".
     * "periodo": Fecha o año.
     * "descripcion": Viñetas con "• " describiendo el proyecto y tecnologías.

3. SECCIÓN EDUCACIÓN ACADÉMICA ("educacion"):
   - DEBES CREAR UN ELEMENTO SEPARADO POR CADA GRADO UNIVERSITARIO, LICENCIATURA, INGENIERÍA, TÉCNICO, BACHILLERATO, MAESTRÍA O DOCTORADO.
   - "institucion": Nombre completo de la universidad o instituto.
   - "titulo": Grado o titulación académica obtenida, con honores o distinciones si existen (ej: "Ingeniería Telemática (Cum Laude)").
   - "periodo": Año de graduación o rango (ej: "2014 – 2018").

4. SECCIÓN CERTIFICACIONES Y CURSOS ("certificaciones"):
   - DEBES CREAR UN ELEMENTO SEPARADO POR CADA CERTIFICACIÓN PROFESIONAL, DIPLOMADO, LICENCIA O CURSO TÉCNICO RELEVANTE (ej: AWS, Scrum Master, Google, Cisco, Coursera, etc.).
   - "titulo": Nombre completo de la certificación o diploma.
   - "institucion": Entidad emisora o plataforma (ej: "Amazon Web Services", "Scrum.org", "Meta / Coursera").
   - "periodo": Año de expedición o fecha (ej: "2023", "2022").

5. SECCIÓN HABILIDADES ("habilidades"):
   - Extrae TODAS las habilidades técnicas, lenguajes, frameworks, herramientas, metodologías, habilidades blandas e idiomas como elementos independientes en la lista ["React", "TypeScript", "Next.js", ...].

6. DATOS PERSONALES Y RESUMEN ("datos"):
   - "nombreCompleto": Nombre y apellidos completos.
   - "profesionTitulo": Título profesional principal o especialidad.
   - "email": Correo electrónico.
   - "telefono": Teléfono con código de área.
   - "ubicacion": Ciudad, Provincia/Estado y País.
   - "resumen": Resumen profesional de alto impacto en formato Harvard (2-4 oraciones).

ESTRUCTURA EXACTA REQUERIDA (debes extraer todos los elementos que aparezcan en el texto):
{{
  "nombre": "CV Nombre",
  "profesion": "Skill1 • Skill2 • Skill3",
  "fecha": "Importado con IA",
  "principal": false,
  "datos": {{
    "nombreCompleto": "Nombre Completo",
    "profesionTitulo": "Título Profesional",
    "email": "correo@ejemplo.com",
    "telefono": "+1 (809) 000-0000",
    "ubicacion": "Ciudad, País",
    "resumen": "Resumen profesional de alto impacto...",
    "habilidades": ["Habilidad1", "Habilidad2", "Habilidad3", "Habilidad4", "..."],
    "experiencia": [
      {{
        "puesto": "Cargo 1",
        "empresa": "Empresa 1",
        "periodo": "2023 – Presente",
        "descripcion": "• Logro 1 con métricas\\n• Logro 2 con herramientas"
      }},
      {{
        "puesto": "Cargo 2",
        "empresa": "Empresa 2",
        "periodo": "2021 – 2023",
        "descripcion": "• Logro 1 de este empleo\\n• Logro 2 de este empleo"
      }},
      {{
        "puesto": "Cargo 3",
        "empresa": "Empresa 3",
        "periodo": "2018 – 2020",
        "descripcion": "• Logro 1 de este empleo\\n• Logro 2 de este empleo"
      }}
    ],
    "proyectos": [
      {{
        "puesto": "Rol / Nombre del Proyecto",
        "empresa": "Cliente / Producto",
        "periodo": "2022",
        "descripcion": "• Descripción y tecnologías del proyecto"
      }}
    ],
    "educacion": [
      {{
        "titulo": "Grado Universitario 1 (Honores si aplica)",
        "institucion": "Universidad Principal",
        "periodo": "2014 – 2018"
      }},
      {{
        "titulo": "Técnico o Grado Anterior",
        "institucion": "Instituto Técnico",
        "periodo": "2010 – 2014"
      }}
    ],
    "certificaciones": [
      {{
        "titulo": "Certificación Profesional 1",
        "institucion": "Entidad Certificadora 1",
        "periodo": "2023"
      }},
      {{
        "titulo": "Certificación Profesional 2",
        "institucion": "Entidad Certificadora 2",
        "periodo": "2022"
      }}
    ]
  }}
}}

TEXTO DEL CURRICULUM A EXTRAER EN SU TOTALIDAD:
\"\"\"
{truncated_text}
\"\"\"

Genera ÚNICAMENTE el JSON válido con el 100% de los datos:"""

    payload = {
        "model": MODEL_NAME,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": "</think>"}
        ],
        "format": "json",
        "stream": False,
        "options": {
            "temperature": 0.1,
            "num_predict": 4000,
            "num_ctx": 16384
        }
    }

    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(OLLAMA_URL, json=payload)
            if response.status_code == 200:
                data = response.json()
                msg = data.get("message", {})
                content = msg.get("content", "").strip()
                thinking = msg.get("thinking", "").strip()

                if not content and thinking:
                    content = thinking

                parsed = extract_json_safely(content)

                # Validar y normalizar al estándar Harvard
                if parsed and "datos" in parsed and isinstance(parsed["datos"], dict):
                    d = parsed["datos"]
                    d["nombreCompleto"] = d.get("nombreCompleto") or "Candidato"
                    d["profesionTitulo"] = d.get("profesionTitulo") or "Profesional"
                    d["email"] = d.get("email") or ""
                    d["telefono"] = d.get("telefono") or ""
                    d["ubicacion"] = d.get("ubicacion") or "Santo Domingo, R.D."
                    d["resumen"] = d.get("resumen") or ""
                    d["habilidades"] = d.get("habilidades") if isinstance(d.get("habilidades"), list) else []

                    # 1. Normalizar experiencia laboral
                    if isinstance(d.get("experiencia"), list):
                        for exp in d["experiencia"]:
                            desc = exp.get("descripcion", "")
                            if isinstance(desc, list):
                                exp["descripcion"] = "\n".join(f"• {b.lstrip('•-* ')}" for b in desc)
                            elif isinstance(desc, str) and desc:
                                lines = [line.strip() for line in desc.split("\n") if line.strip()]
                                exp["descripcion"] = "\n".join(
                                    line if line.startswith("•") else f"• {line.lstrip('•-* ')}"
                                    for line in lines
                                )
                    else:
                        d["experiencia"] = []

                    # 2. Unificar proyectos dentro de experiencia para que nada se pierda
                    if isinstance(d.get("proyectos"), list) and d["proyectos"]:
                        for proj in d["proyectos"]:
                            puesto = proj.get("puesto") or proj.get("titulo") or "Proyecto Profesional"
                            empresa = proj.get("empresa") or proj.get("cliente") or "Proyecto Independiente"
                            if not any(exp.get("puesto") == puesto and exp.get("empresa") == empresa for exp in d["experiencia"]):
                                desc = proj.get("descripcion") or "• Desarrollo y ejecución técnica del proyecto."
                                if isinstance(desc, list):
                                    desc_str = "\n".join(f"• {b.lstrip('•-* ')}" for b in desc)
                                else:
                                    lines = [line.strip() for line in desc.split("\n") if line.strip()]
                                    desc_str = "\n".join(line if line.startswith("•") else f"• {line.lstrip('•-* ')}" for line in lines)
                                d["experiencia"].append({
                                    "puesto": puesto,
                                    "empresa": empresa,
                                    "periodo": proj.get("periodo") or "Reciente",
                                    "descripcion": desc_str
                                })

                    # 3. Normalizar educación
                    if not isinstance(d.get("educacion"), list):
                        d["educacion"] = []

                    # 4. Unificar certificaciones dentro de educación (estándar Harvard)
                    if isinstance(d.get("certificaciones"), list) and d["certificaciones"]:
                        for cert in d["certificaciones"]:
                            titulo = cert.get("titulo") or cert.get("nombre") or cert.get("certificacion") or "Certificación"
                            institucion = cert.get("institucion") or cert.get("emisor") or cert.get("entidad") or "Entidad Certificadora"
                            if not any(edu.get("titulo") == titulo and edu.get("institucion") == institucion for edu in d["educacion"]):
                                d["educacion"].append({
                                    "titulo": titulo,
                                    "institucion": institucion,
                                    "periodo": cert.get("periodo") or cert.get("fecha") or "Certificado"
                                })

                    # Metadatos del objeto CV para el portal
                    parsed["id"] = int(re.sub(r"\D", "", str(filename))) if any(c.isdigit() for c in filename) else None
                    parsed["nombre"] = parsed.get("nombre") or f"CV {d['nombreCompleto']}"
                    if not parsed.get("profesion"):
                        parsed["profesion"] = " • ".join(d["habilidades"][:3]) if d["habilidades"] else d["profesionTitulo"]
                    parsed["fecha"] = "Importado con IA"
                    parsed["principal"] = False
                    
                    logger.info(f"CV extraído exitosamente: {len(d['experiencia'])} experiencias, {len(d['educacion'])} educaciones, {len(d['habilidades'])} habilidades")
                    return parsed
    except Exception as e:
        logger.warning(f"Error procesando CV con {MODEL_NAME} ({e}), ejecutando parser heurístico de respaldo")

    # Si el LLM falla o expira, el parser heurístico multielemento garantiza respuesta
    return heuristic_cv_parser(raw_text, filename)

@router.post("/api/upload_cv")
@router.post("/api/parse_cv")
async def upload_and_parse_cv(
    file: UploadFile = File(...),
    usuario_id: str = Query("default_user"),
    mejorar_ia: bool = Query(False),
    principal: bool = Query(False),
):
    """Endpoint para subir un archivo de CV (PDF, DOCX, TXT) y procesarlo con el LLM."""
    filename = file.filename or "cv.pdf"
    content_bytes = await file.read()
    
    ext = filename.lower().split(".")[-1]
    raw_text = ""
    
    if ext == "pdf":
        raw_text = extract_text_from_pdf(content_bytes)
    elif ext in ["docx", "doc"]:
        raw_text = extract_text_from_docx(content_bytes)
    elif ext in ["txt", "json"]:
        raw_text = content_bytes.decode("utf-8", errors="ignore")
    else:
        # Intentar extraer como texto directo
        raw_text = content_bytes.decode("utf-8", errors="ignore")

    if not raw_text.strip():
        # Si no se pudo extraer texto directamente, generar plantilla basada en nombre
        parsed = heuristic_cv_parser(filename, filename)
    else:
        parsed = await parse_cv_with_qwen(raw_text, filename)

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
        "model_used": MODEL_NAME,
        "filename": filename,
        "cv": parsed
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


def _limpiar_cifras_no_fundamentadas(texto_nuevo: str, corpus_norm: str, texto_original: str) -> str:
    """Elimina porcentajes o métricas numéricas inventadas que no existan en el CV original."""
    if not texto_nuevo:
        return ""
    pcts_nuevos = re.findall(r"\b\d+(?:[.,]\d+)?\s*%", texto_nuevo)
    for pct in pcts_nuevos:
        pct_norm = _norm_txt(pct).replace(" ", "")
        if pct_norm not in corpus_norm.replace(" ", ""):
            return texto_original or re.sub(r"[,;]?\s*(?:en\s+|hasta\s+|un\s+)?\b\d+(?:[.,]\d+)?\s*%", "", texto_nuevo).strip()
    return texto_nuevo


def _detectar_valores_inventados_en_texto(texto_ia: str, corpus_norm: str) -> List[str]:
    """Detecta porcentajes o URLs introducidas por la IA que no existen en el texto original."""
    hallazgos = []
    for pct in re.findall(r"\b\d+(?:[.,]\d+)?\s*%", texto_ia or ""):
        if _norm_txt(pct).replace(" ", "") not in corpus_norm.replace(" ", ""):
            hallazgos.append(pct)
    return hallazgos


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

    # Título profesional: mejora permitida solo si mantiene tokens del original o está basado en el corpus
    titulo_orig = str(orig_datos.get("profesionTitulo") or "").strip()
    titulo_ia = str(ia_datos.get("profesionTitulo") or "").strip()
    if titulo_ia and not _detectar_valores_inventados_en_texto(titulo_ia, corpus_norm):
        if not titulo_orig or _es_entidad_fundamentada(titulo_ia, corpus_norm):
            profesion_titulo = titulo_ia
        else:
            profesion_titulo = titulo_orig
    else:
        profesion_titulo = titulo_orig

    # 2. Resumen profesional: mejorar estilo sin inventar métricas ni tecnologías ausentes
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

        # Verificar que el empleo esté realmente respaldado en el original
        base_item = orig_exp[idx] if idx < len(orig_exp) and isinstance(orig_exp[idx], dict) else {}
        if not (_es_entidad_fundamentada(empresa, corpus_norm) or _es_entidad_fundamentada(puesto, corpus_norm)):
            continue

        # No permitir fechas inventadas si no estaban en el original
        if periodo and _norm_txt(periodo) not in corpus_norm:
            anios_ia = re.findall(r"\b(?:19|20)\d{2}\b", periodo)
            if any(a not in corpus_norm for a in anios_ia):
                periodo = str(base_item.get("periodo") or "").strip()

        # Verificar bullets sin porcentajes inventados
        desc_orig_item = _normalizar_vinetas(base_item.get("descripcion") or "")
        desc_limpia = _limpiar_cifras_no_fundamentadas(desc, corpus_norm, desc_orig_item)

        if puesto or empresa or desc_limpia:
            experiencia_final.append({
                "puesto": puesto or str(base_item.get("puesto") or "").strip(),
                "empresa": empresa or str(base_item.get("empresa") or "").strip(),
                "periodo": periodo or str(base_item.get("periodo") or "").strip(),
                "descripcion": desc_limpia or desc_orig_item,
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

    for item in (ia_proj + orig_proj):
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
        if periodo and any(a not in corpus_norm for a in re.findall(r"\b(?:19|20)\d{2}\b", periodo)):
            periodo = ""
        proyectos_vistos.add(nom_norm)
        proyectos_final.append({
            "nombre": nombre,
            "rol": rol if (not rol or _es_entidad_fundamentada(rol, corpus_norm)) else "",
            "periodo": periodo,
            "descripcion": _limpiar_cifras_no_fundamentadas(desc, corpus_norm, desc),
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

    resultado = dict(orig_cv)
    resultado["profesion"] = profesion_card
    resultado["datos"] = datos_limpios
    return {"cv": resultado, "campos_extra_activos": campos_extra_activos}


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
        "Eres un editor ejecutivo experto en currículums (estándar Harvard / ATS) que redacta exclusivamente en español profesional.\n"
        "Tu misión es REESTRUCTURAR activamente todo el texto del currículum para darle un tono ejecutivo, claro, uniforme e impactante.\n"
        "REGLAS INQUEBRANTABLES ANTI-ALUCINACIÓN:\n"
        "1. NUNCA inventes datos, empresas, puestos, fechas, porcentajes, cifras, títulos académicos, certificaciones, idiomas, enlaces ni habilidades que NO aparezcan explícitamente en el JSON de entrada.\n"
        "2. NO inventes métricas numéricas (ej. prohibido inventar 'redujo costos un 30%' o 'atendió 200 usuarios') si esos números exactos no están en el original.\n"
        "3. NO modifiques los datos de contacto (nombreCompleto, email, telefono, ubicacion) ni rellenes campos vacíos con suposiciones (si un campo no tiene evidencia real en el CV, déjalo en \"\" o []).\n"
        "4. Transforma activamente la redacción: convierte párrafos sueltos o frases nominales ('Desarrollo de...', 'Administrador de...', 'arreglaba computadoras') en viñetas profesionales ('• ') iniciadas con verbos de acción conjugados ('Desarrollé...', 'Administré...', 'Implementé...', 'Optimicé...'), corrige ortografía, tildes y capitalización técnica (ej. PyTorch, NumPy, JavaScript, FastAPI).\n"
        "5. Revisa todo el texto (resumen, experiencia, educación, habilidades) para detectar y estructurar en los campos adicionales ('idiomas', 'certificaciones', 'proyectos', 'enlaces') y en 'habilidades' cualquier dato real que ya esté escrito en el CV original, sin inventar nada ni duplicar o vaciar la experiencia laboral."
    )

    user_prompt = f"""Reestructura y embellece profesionalmente este currículum en formato JSON estricto, elevando su redacción sin inventar absolutamente ningún dato:

CURRÍCULUM ORIGINAL (ÚNICA FUENTE DE VERDAD):
{cv_entrada_json}

INSTRUCCIONES DE SALIDA JSON:
- "profesion": Subtítulo corto para tarjeta (máx 3 especialidades o habilidades reales separadas por " • ").
- "datos":
  - "nombreCompleto", "email", "telefono", "ubicacion": Idénticos al original.
  - "profesionTitulo": Título profesional limpio, conciso y bien redactado fiel al original.
  - "resumen": Reescribe el perfil en 2 a 4 oraciones en tercera persona / estilo ejecutivo impersonal (ej. "Desarrollador Web especializado en...", NUNCA "Soy..."), mejorando fluidez y estructura usando solo hechos y áreas reales del candidato, sin cifras inventadas.
  - "habilidades": Lista limpia, deduplicada y bien capitalizada de las tecnologías, herramientas y competencias reales presentes en 'habilidades', 'resumen' o 'experiencia' (no incluyas aquí idiomas si ya los mueves a 'idiomas').
  - "experiencia": Lista de experiencias reales con su puesto/empresa/período real y "descripcion" reestructurada en viñetas separadas por salto de línea ("\\n• "), iniciadas con verbos de acción profesionales en español (ej. "Desarrollé...\\n• Implementé...").
  - "educacion": ÚNICAMENTE estudios académicos formales reales (grados universitarios, técnicos). Mueve cursos o diplomados a "certificaciones" sin repetirlos aquí.
  - "certificaciones": Extrae aquí únicamente cursos, diplomados o certificaciones ya mencionados en 'educacion', 'resumen' o 'experiencia' (si no hay ninguno en el original, devolver []).
  - "idiomas": Lista [{{"idioma": "...", "nivel": "..."}}] únicamente si hay idiomas mencionados en cualquier parte del CV; si no especifica nivel en el original, deja "nivel": "" (si no hay idiomas, []).
  - "proyectos": Lista [{{"nombre": "...", "rol": "...", "periodo": "...", "descripcion": "• ..."}}] únicamente si hay proyectos nombrados explícitamente fuera de tareas ordinarias (si no hay, []).
  - "enlaces": {{"linkedin": "", "github": "", "portafolio": ""}} extrayendo únicamente URLs reales presentes en el texto original.

Responde ÚNICAMENTE con el objeto JSON válido."""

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
                "temperature": 0.1,
                "num_predict": 4000,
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
