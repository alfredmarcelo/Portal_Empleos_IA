"""
Automatización con Playwright e IA local (Ollama) para Chiripas (`https://chiripas.com/`).

Soporta:
1. Reutilización de sesión Playwright (`storage_state` por usuario y plataforma).
2. Registro completo de candidato en `/registro-candidatos` usando datos reales del usuario y su CV.
3. Inicio de sesión directo en `/inicio-candidatos` cuando `plataformas_registradas.chiripas` es True
   o cuando la cuenta ya existe.
4. Verificación automática de correo vía Gmail OAuth si Chiripas solicita confirmar el email.
5. Postulación a vacantes (`/empleo/<slug>/<id>`) diferenciando vacantes con modal `#cp-apply-modal`
   de vacantes únicamente con contacto directo (`Ver Contacto`).
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

import sys
_CH_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_CH_QDRANT_DIR = os.path.join(_CH_BASE_DIR, "backend", "Scrap", "Insertar_datos_Qdrant")
for _p in (_CH_BASE_DIR, _CH_QDRANT_DIR):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import Prueba_registrar_usuario as pru

try:
    from usuarios_db import db_obtener_usuario_por_id
except Exception:
    try:
        from backend.Scrap.Insertar_datos_Qdrant.usuarios_db import db_obtener_usuario_por_id
    except Exception:
        db_obtener_usuario_por_id = None


CHIRIPAS_WEB = "https://chiripas.com"
CHIRIPAS_REGISTRO_URL = f"{CHIRIPAS_WEB}/registro-candidatos"
CHIRIPAS_LOGIN_URL = f"{CHIRIPAS_WEB}/inicio-candidatos"
CHIRIPAS_EMPLEOS_URL = f"{CHIRIPAS_WEB}/empleos"

# Catálogo oficial de opciones extraído del DOM real de `/registro-candidatos` en chiripas.com
CHIRIPAS_CIUDADES: Dict[str, str] = {
    "0": "Sin Especificar",
    "111": "Azua",
    "130": "Baní",
    "113": "Barahona",
    "146": "Bávaro",
    "108": "Boca Chica",
    "126": "Bonao",
    "150": "Constanza",
    "137": "Cotuí",
    "114": "Dajabón",
    "77": "Distrito Nacional",
    "117": "El Seibo",
    "116": "Elías Piña",
    "142": "Haina",
    "119": "Hato Mayor",
    "122": "Higuey",
    "121": "Jimaní",
    "123": "La Romana",
    "124": "La Vega",
    "107": "Los Alcarrizos",
    "140": "Mao",
    "118": "Moca",
    "127": "Monte Cristi",
    "128": "Monte Plata",
    "125": "Nagua",
    "112": "Neiba",
    "148": "Nigua",
    "134": "Ocoa",
    "141": "Otra Ciudad",
    "129": "Pedernales",
    "109": "Pedro Brand",
    "131": "Puerto Plata",
    "147": "Punta Cana",
    "149": "Punta Caucedo",
    "151": "Rio San Juan",
    "120": "Salcedo",
    "132": "Samaná",
    "110": "San Antonio de Guerra",
    "133": "San Cristóbal",
    "115": "San Francisco M.",
    "135": "San Juan de la Maguana",
    "136": "San Pedro de Macorís",
    "138": "Santiago",
    "139": "Santiago Rodríguez",
    "152": "Santo Domingo",
    "74": "Sto Dgo Norte",
    "82": "Sto. Dgo. Este",
    "83": "Sto. Dgo. Oeste",
    "153": "Verón",
    "145": "Villa Altagracia",
}

CHIRIPAS_AREAS: Dict[str, str] = {
    "0": "Sin Especificar",
    "106": "Administración / Gerencia",
    "103": "Agricultura / Agronomía",
    "5": "Alimentos / Bebidas",
    "101": "Almacén / Despacho",
    "149": "Arquitectura / Diseño Interiores",
    "504": "Artes / Cultura",
    "500": "Auditoría / Tesorería",
    "514": "Automatización / Robótica",
    "142": "Belleza / Estética",
    "509": "Bienes Raíces / Adm. Propiedades",
    "522": "Bioanálisis / Laboratorio",
    "3": "Caja / Cobros",
    "108": "Call Center / Telemercadeo",
    "132": "Carpintería / Ebanistería",
    "503": "Ciencia de Datos / BI",
    "111": "Comercio / Negocios",
    "115": "Compras / Planificación",
    "166": "Comunicación / Medios",
    "202": "Confección / Sastrería",
    "153": "Conserjería / Limpieza",
    "148": "Construcción / Ing. Civil",
    "118": "Contabilidad / Finanzas",
    "505": "Control Interno / Gestión de Riesgos",
    "507": "Costos / Gestión de Operaciones",
    "122": "Derecho / Leyes",
    "519": "Desabolladura / Pintura",
    "125": "Digitación / Documentación",
    "517": "Economía / Estadística",
    "134": "Educación / Docencia",
    "160": "Electricidad / Electrónica",
    "521": "Farmacia / Cosmética",
    "518": "Fitness / Bienestar",
    "497": "Fumigación / Control de Plagas",
    "515": "Gastronomía / Carnicería",
    "506": "Higienización / Sanitización",
    "195": "Hostelería / Turismo",
    "508": "IA / Machine Learning",
    "144": "Idiomas / Traducción",
    "150": "Ing. Industrial / Calidad",
    "512": "Ing. Software / Programación",
    "496": "Inventario / Supply Chain",
    "498": "Mantenimiento / Facilidades",
    "151": "Manufactura / Producción",
    "511": "Masoterapia / Spa",
    "204": "Mecánica / Electromecánica",
    "192": "Mensajería / Delivery",
    "516": "Panadería / Repostería",
    "510": "Peluquería / Barbería",
    "520": "Plomería / Albañilería",
    "165": "Publicidad / Diseño Gráfico",
    "168": "Química / Biología",
    "499": "Redes / Telecomunicaciones",
    "174": "Refrigeración / Climatización",
    "513": "Relaciones Públicas / Eventos",
    "171": "RRHH / Reclutamiento",
    "176": "Salud / Medicina",
    "179": "Seguridad / Vigilancia",
    "182": "Serv. Cliente / Recepción",
    "185": "Serv. Doméstico / Hogar",
    "112": "Sin Clasificar / Oficios Varios",
    "188": "Tecnología / Informática",
    "191": "Transporte / Logística",
    "163": "Ventas / Mercadeo",
}

CHIRIPAS_NIVEL_EDUCATIVO: Dict[str, str] = {
    "1": "Selecciona un nivel académico",
    "2": "Sin Estudios",
    "3": "Educación Inicial",
    "4": "Educación Primaria",
    "7": "Educación Secundaria",
    "12": "Bachiller",
    "8": "Est. Universitario",
    "9": "Técnico Superior",
    "10": "Grado",
    "11": "Posgrado",
}

CHIRIPAS_MODALIDAD: Dict[str, str] = {
    "cualquiera": "Cualquiera",
    "presencial": "Presencial",
    "remoto": "Remoto",
    "hibrido": "Híbrido",
}

CHIRIPAS_EXPERIENCIA: Dict[str, str] = {
    "0": "Selecciona tus años de experiencia",
    "1": "Sin experiencia",
    "2": "0 - 1 año",
    "3": "1 - 2 años",
    "9": "2 - 3 años",
    "4": "3 - 5 años",
    "5": "5 - 7 años",
    "6": "7 - 10 años",
    "7": "10 - 15 años",
    "8": "Más de 15 años",
}

CHIRIPAS_INGLES: Dict[str, str] = {
    "1": "No hablo inglés",
    "2": "A1 - Principiante",
    "3": "A2 - Elemental",
    "4": "B1 - Intermedio",
    "5": "B2 - Intermedio alto",
    "6": "C1 - Avanzado",
    "7": "C2 - Dominio",
}

CHIRIPAS_SALARIO: Dict[str, str] = {
    "0": "Sin expectativas",
    "1": "RD$1000 – RD$9,999",
    "2": "RD$10,000 – RD$14,999",
    "30": "RD$15,000 – RD$19,999",
    "3": "RD$20,000 – RD$24,999",
    "26": "RD$25,000 – RD$29,999",
    "4": "RD$30,000 – RD$34,999",
    "29": "RD$35,000 – RD$39,999",
    "27": "RD$40,000 – RD$44,999",
    "5": "RD$45,000 – RD$49,999",
    "28": "RD$50,000 – RD$59,999",
    "6": "RD$60,000 – RD$69,999",
    "31": "RD$70,000 – RD$79,999",
    "7": "RD$80,000 – RD$89,999",
    "8": "RD$90,000 – RD$99,999",
    "9": "RD$100,000 – RD$134,999",
    "16": "RD$135,000 – RD$159,999",
    "17": "RD$160,000 – RD$184,999",
    "18": "RD$185,000 – RD$209,999",
    "19": "RD$210,000 – RD$239,999",
    "20": "RD$240,000 – RD$269,999",
    "21": "RD$270,000 – RD$299,999",
    "22": "RD$300,000 – RD$399,999",
    "23": "RD$400,000 – RD$499,999",
    "24": "RD$500,000 – RD$599,999",
    "25": "RD$600,000 – RD$1,000,000+",
}

_AREA_KEYWORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("512", ("software", "programador", "desarrollador", "developer", "fullstack", "full-stack", "backend", "frontend", "python", "react", "java", "devops")),
    ("508", ("inteligencia artificial", "machine learning", "llm", "ai ", "deep learning")),
    ("503", ("ciencia de datos", "data scientist", "data analyst", "analista de datos", "power bi", "business intelligence", "bi")),
    ("499", ("redes", "telecomunicaciones", "ccna", "sysadmin", "linux", "soporte tecnico", "infraestructura")),
    ("188", ("tecnologia", "informatica", "sistemas", "ti ", "it ", "help desk", "soporte ti")),
    ("118", ("contabilidad", "contador", "finanzas", "auditor", "cxc", "cxp", "impuestos", "fiscal")),
    ("500", ("auditoria", "tesoreria", "control financiero")),
    ("106", ("administracion", "administrativo", "asistente administrativo", "gerencia", "oficina", "secretaria")),
    ("171", ("recursos humanos", "rrhh", "reclutamiento", "seleccion", "psicologia organizacional", "talento humano")),
    ("182", ("servicio al cliente", "atencion al cliente", "recepcionista", "recepcion", "soporte al cliente")),
    ("108", ("call center", "telemercadeo", "bpo", "teleoperador")),
    ("163", ("ventas", "vendedor", "mercadeo", "marketing", "comercial", "ejecutivo de ventas", "impulsador")),
    ("3", ("caja", "cajero", "cajera", "cobros", "facturacion")),
    ("101", ("almacen", "despacho", "bodega", "inventario", "montacargas")),
    ("496", ("supply chain", "cadena de suministro", "abastecimiento")),
    ("191", ("transporte", "chofer", "logistica", "conductor", "mensajero", "licencia categoria")),
    ("192", ("mensajeria", "delivery", "motorista")),
    ("150", ("ingenieria industrial", "calidad", "qa", "procesos industriales")),
    ("151", ("manufactura", "produccion", "operario", "planta", "zona franca")),
    ("148", ("construccion", "ingeniero civil", "maestro constructor", "autocad")),
    ("149", ("arquitectura", "diseno de interiores", "interiores")),
    ("165", ("diseno grafico", "publicidad", "illustrator", "photoshop", "community manager", "social media")),
    ("122", ("derecho", "abogado", "legal", "leyes")),
    ("134", ("educacion", "docente", "profesor", "maestro", "tutor")),
    ("176", ("salud", "medico", "medicina", "enfermeria", "psicologia clinica", "odontolog")),
    ("522", ("bioanalisis", "laboratorio clinico")),
    ("521", ("farmacia", "visitador a medico", "cosmetica")),
    ("195", ("hoteleria", "turismo", "camarero", "camarera", "chef", "cocina", "bartender")),
    ("5", ("alimentos", "bebidas", "restaurante", "barista")),
    ("516", ("panaderia", "reposteria", "pasteleria")),
    ("115", ("compras", "procura", "planificacion")),
    ("125", ("digitacion", "digitador", "documentacion", "archivo")),
    ("160", ("electricidad", "electricista", "electronica", "tecnico electrico")),
    ("204", ("mecanica", "mecanico", "electromecanica", "mantenimiento industrial")),
    ("174", ("refrigeracion", "climatizacion", "aire acondicionado", "hvac")),
    ("498", ("mantenimiento", "facilidades", "conserje", "todero")),
    ("153", ("conserjeria", "limpieza", "aseo")),
    ("179", ("seguridad", "vigilante", "guardia")),
)


_TEXTOS_VERIFICACION_CHIRIPAS: Tuple[str, ...] = (
    "accion requerida",
    "le hemos enviado un correo",
    "confirmar su cuenta",
    "confirmacion de su cuenta",
    "enlace de confirmacion",
    "enviamos el enlace de confirmacion",
    "enviarme el enlace otra vez",
    "revisa tu correo",
    "revise su correo",
    "confirma tu correo",
    "verificar tu correo",
    "enlace de activacion",
    "enviamos un correo",
)


def _norm(texto: Any) -> str:
    """Normaliza texto en minúsculas y sin acentos para comparaciones determinísticas."""
    return re.sub(r"\s+", " ", pru._quitar_acentos(str(texto or "")).lower()).strip()


def _es_mensaje_verificacion_chiripas(texto_norm: str) -> bool:
    """Indica si el texto normalizado corresponde a solicitud de confirmación de correo en Chiripas."""
    return any(k in texto_norm for k in _TEXTOS_VERIFICACION_CHIRIPAS)


def _detectar_cuenta_en_pausa_chiripas(texto_norm: str) -> Tuple[bool, str]:
    """Detecta aviso de pausa temporal anti-saturación en Chiripas y extrae la fecha/hora si aparece."""
    if not texto_norm:
        return False, ""
    es_pausa = any(
        k in texto_norm
        for k in (
            "tu cuenta esta en pausa",
            "cuenta esta en pausa",
            "se abrieron demasiadas paginas",
            "podras seguir usandola desde",
        )
    )
    if not es_pausa:
        return False, ""
    m = re.search(r"(\d{2}/\d{2}/\d{4}\s+\d{1,2}:\d{2}\s*(?:am|pm)?)", texto_norm, flags=re.IGNORECASE)
    return True, (m.group(1).upper() if m else "")


_CHIRIPAS_PROFILE_ASYNC_LOCKS: Dict[str, asyncio.Lock] = {}
_CHIRIPAS_DISK_CACHE_BYTES = 104857600  # 100 MB máx. de caché de disco para el perfil persistente de Chiripas


def obtener_profile_dir_chiripas(usuario_id: str = "default_user", state_path: Optional[str] = None) -> str:
    """Devuelve el directorio aislado de perfil Chromium persistente exclusivamente para Chiripas."""
    uid = (usuario_id or "default_user").strip() or "default_user"
    base_state = state_path or pru.obtener_paths_plataforma_usuario(uid, plataforma="chiripas")[0]
    stem = os.path.splitext(base_state)[0]
    if stem.endswith("_state"):
        stem = stem[:-6]
    return f"{stem}_chrome_profile"


def _limpiar_singleton_lock_huerfano(profile_dir: str) -> None:
    """Elimina `Singleton*` huérfanos únicamente si el PID propietario ya no existe."""
    lock_link = os.path.join(profile_dir, "SingletonLock")
    if not os.path.lexists(lock_link):
        return
    try:
        target = os.readlink(lock_link)
        m = re.search(r"-(\d+)$", target)
        if m:
            pid = int(m.group(1))
            try:
                os.kill(pid, 0)
                return  # El proceso propietario sigue vivo
            except ProcessLookupError:
                pass
            except PermissionError:
                return
    except OSError:
        pass
    for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        p = os.path.join(profile_dir, name)
        try:
            if os.path.lexists(p):
                os.unlink(p)
        except OSError:
            pass


async def _adquirir_lock_perfil_chiripas(profile_dir: str, timeout_seg: float = 45.0) -> Tuple[asyncio.Lock, Any]:
    """Serializa el acceso al `user_data_dir` de Chiripas entre corrutinas y procesos Python."""
    real_dir = os.path.realpath(profile_dir)
    os.makedirs(os.path.dirname(real_dir), exist_ok=True)
    async_lock = _CHIRIPAS_PROFILE_ASYNC_LOCKS.setdefault(real_dir, asyncio.Lock())
    await async_lock.acquire()

    lock_file_path = f"{real_dir}.lock"
    fd = open(lock_file_path, "w", encoding="utf-8")
    deadline = time.monotonic() + timeout_seg
    try:
        while True:
            try:
                fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fd.write(f"{os.getpid()}\n")
                fd.flush()
                return async_lock, fd
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "Ya hay otra automatización de Chiripas usando el perfil del navegador para este usuario."
                    )
                await asyncio.sleep(0.25)
    except Exception:
        try:
            fd.close()
        except Exception:
            pass
        if async_lock.locked():
            async_lock.release()
        raise


def _liberar_lock_perfil_chiripas(lock_handle: Optional[Tuple[asyncio.Lock, Any]]) -> None:
    """Libera de forma segura el lock de archivo y el lock asyncio del perfil."""
    if not lock_handle:
        return
    async_lock, fd = lock_handle
    try:
        fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        fd.close()
    except Exception:
        pass
    try:
        if async_lock.locked():
            async_lock.release()
    except Exception:
        pass


async def _guardar_estado_sesion_chiripas(context, state_path: Optional[str]) -> None:
    """Respalda `storage_state` completo (`indexed_db=True` y `credentials=True`) junto al perfil en disco."""
    if not context or not state_path:
        return
    os.makedirs(os.path.dirname(os.path.abspath(state_path)), exist_ok=True)
    try:
        await context.storage_state(path=state_path, indexed_db=True, credentials=True)
    except TypeError:
        await context.storage_state(path=state_path)
    try:
        os.chmod(state_path, 0o600)
    except Exception:
        pass


async def _abrir_contexto_persistente_chiripas(
    pw_ctx,
    profile_dir: str,
    headless: bool = True,
    seed_state: Optional[Dict[str, Any]] = None,
):
    """Abre un contexto Chromium persistente (`launch_persistent_context`) aislado exclusivamente para Chiripas."""
    perfil_nuevo = not os.path.exists(os.path.join(profile_dir, "Default", "Cookies"))
    os.makedirs(profile_dir, mode=0o700, exist_ok=True)
    try:
        os.chmod(profile_dir, 0o700)
    except Exception:
        pass
    _limpiar_singleton_lock_huerfano(profile_dir)

    kwargs: Dict[str, Any] = {
        "headless": headless,
        "viewport": {"width": 1366, "height": 900},
        "accept_downloads": False,
        "args": [f"--disk-cache-size={_CHIRIPAS_DISK_CACHE_BYTES}"],
    }
    ctx = None
    try:
        ctx = await pw_ctx.chromium.launch_persistent_context(profile_dir, **kwargs)
    except Exception:
        last_err = None
        for extra in ({"channel": "chrome"}, {"channel": "chromium"}, {"executable_path": "/usr/bin/google-chrome"}):
            try:
                ctx = await pw_ctx.chromium.launch_persistent_context(profile_dir, **{**kwargs, **extra})
                break
            except Exception as exc:
                last_err = exc
        if ctx is None and last_err is not None:
            raise last_err

    if isinstance(seed_state, dict) and seed_state.get("cookies"):
        try:
            if perfil_nuevo:
                await ctx.add_cookies(seed_state["cookies"])
            else:
                existentes = {
                    (c.get("name"), c.get("domain"), c.get("path"))
                    for c in await ctx.cookies()
                }
                faltantes = [
                    c
                    for c in seed_state["cookies"]
                    if (c.get("name"), c.get("domain"), c.get("path")) not in existentes
                ]
                if faltantes:
                    await ctx.add_cookies(faltantes)
        except Exception:
            pass
    return ctx


def extraer_id_chiripas_url(url: Optional[str]) -> str:
    """Extrae el ID numérico desde una URL de vacante en chiripas.com (`/empleo/<slug>/<id>`)."""
    if not url:
        return ""
    s = str(url).strip()
    m = re.search(r"/empleo/[^?#]+/(\d+)(?:[/?#]|$)", s)
    if m:
        return m.group(1)
    m2 = re.search(r"/(\d+)(?:[/?#]|$)", s)
    return m2.group(1) if m2 else ""


async def _lanzar_chromium_chiripas(pw_ctx, headless: bool = True):
    """Lanza Chromium de Playwright o Chrome del sistema si falta la caché de ms-playwright."""
    try:
        return await pw_ctx.chromium.launch(headless=headless)
    except Exception:
        for kw in ({"channel": "chrome"}, {"channel": "chromium"}, {"executable_path": "/usr/bin/google-chrome"}):
            try:
                return await pw_ctx.chromium.launch(headless=headless, **kw)
            except Exception:
                continue
        raise


def _preparar_storage_state_chiripas(state_path: Optional[str]) -> Optional[Dict[str, Any]]:
    """Valida el JSON de `storage_state` en disco para evitar fallos al inicializar Playwright."""
    if not state_path or not os.path.exists(state_path):
        return None
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        cookies = data.get("cookies") if isinstance(data.get("cookies"), list) else []
        origins = data.get("origins") if isinstance(data.get("origins"), list) else []
        if not cookies and not origins:
            return None
        return {"cookies": cookies, "origins": origins}
    except Exception:
        return None


def _extraer_nombre_completo_perfil(
    perfil: Dict[str, Any],
    usuario_doc: Optional[Dict[str, Any]] = None,
) -> str:
    for cand in (
        perfil.get("nombre_completo"),
        " ".join(x for x in [str(perfil.get("nombres") or "").strip(), str(perfil.get("apellidos") or "").strip()] if x),
        perfil.get("nombre"),
        (usuario_doc or {}).get("nombre_completo"),
        (usuario_doc or {}).get("nombre"),
    ):
        txt = re.sub(r"\s+", " ", str(cand or "").strip())
        if txt:
            return txt[:80]
    return "Candidato"


def _resolver_ciudad_chiripas(ubicacion: str) -> str:
    """Mapea una ubicación textual al value numérico oficial de `#city_select` en Chiripas."""
    u = _norm(ubicacion)
    if not u:
        return "152"  # Santo Domingo por defecto en RD
    reglas_prioritarias = (
        (("santo domingo este", "sto dgo este", "sto. dgo. este", "zona oriental"), "82"),
        (("santo domingo oeste", "sto dgo oeste", "sto. dgo. oeste"), "83"),
        (("santo domingo norte", "sto dgo norte", "villa mella"), "74"),
        (("distrito nacional", "dn", "piantini", "naco", "evaristo morales", "bella vista", "gazcue"), "77"),
        (("bavaro",), "146"),
        (("punta cana",), "147"),
        (("punta caucedo", "las americas"), "149"),
        (("higuey", "salvaleon"), "122"),
        (("los alcarrizos",), "107"),
        (("boca chica",), "108"),
        (("pedro brand",), "109"),
        (("san antonio de guerra", "guerra"), "110"),
        (("san francisco", "macoris"), "115"),
        (("san pedro",), "136"),
        (("san cristobal",), "133"),
        (("san juan",), "135"),
        (("santiago rodriguez",), "139"),
        (("santiago",), "138"),
        (("la vega",), "124"),
        (("la romana",), "123"),
        (("puerto plata",), "131"),
        (("santo domingo", "republica dominicana"), "152"),
    )
    for kws, cid in reglas_prioritarias:
        if any(k in u for k in kws):
            return cid
    for cid, label in CHIRIPAS_CIUDADES.items():
        if cid in ("0", "141"):
            continue
        if _norm(label) in u or u in _norm(label):
            return cid
    return "152" if "dominicana" in u else "141"


def _resolver_educacion_chiripas(perfil: Dict[str, Any]) -> str:
    """Devuelve el código oficial de `#education_level_select` basado estrictamente en el CV."""
    trozos: List[str] = [str(perfil.get("titulo_profesional") or ""), str(perfil.get("resumen") or "")]
    for ed in (perfil.get("educacion") or []):
        if isinstance(ed, dict):
            trozos.extend(str(ed.get(k) or "") for k in ("nivel", "titulo", "grado", "carrera", "institucion", "descripcion"))
        elif isinstance(ed, str):
            trozos.append(ed)
    txt = _norm(" ".join(trozos))
    if not txt:
        return "1"
    if any(k in txt for k in ("posgrado", "postgrado", "maestria", "master", "mba", "doctorado", "phd", "especialidad")):
        return "11"
    if any(k in txt for k in ("licenciad", "licenciatura", "ingenier", "bachelor", "grado universitario", "titulo universitario", "graduado")):
        return "10"
    if any(k in txt for k in ("tecnico superior", "tecnologo", "tsu", "associate")):
        return "9"
    if any(k in txt for k in ("estudiante universitario", "est. universitario", "cursando", "universidad", "semestre", "cuatrimestre")):
        return "8"
    if any(k in txt for k in ("bachiller", "secundaria", "preparatoria", "high school")):
        return "12"
    if any(k in txt for k in ("primaria", "basica")):
        return "4"
    return "1"


def _resolver_experiencia_chiripas(perfil: Dict[str, Any]) -> str:
    """Estima el rango oficial de `#experience_level_select` a partir de la experiencia real del CV."""
    exp_list = perfil.get("experiencia") or perfil.get("experiencia_laboral") or []
    txt_global = _norm(f"{perfil.get('resumen') or ''} {perfil.get('titulo_profesional') or ''}")

    m_anos = re.search(r"(\d{1,2})\s*\+?\s*ano", txt_global)
    anos_total: Optional[float] = float(m_anos.group(1)) if m_anos else None

    if anos_total is None and isinstance(exp_list, list) and exp_list:
        current_year = datetime.now().year
        total_meses = 0
        fechas_encontradas = 0
        for item in exp_list:
            if not isinstance(item, dict):
                continue
            linea = _norm(
                f"{item.get('periodo') or ''} {item.get('fecha_inicio') or ''} {item.get('fecha_fin') or ''} {item.get('fechas') or ''}"
            )
            years = [int(y) for y in re.findall(r"(?:19|20)\d{2}", linea)]
            if len(years) >= 2:
                total_meses += max(1, (years[1] - years[0]) * 12)
                fechas_encontradas += 1
            elif len(years) == 1:
                end_y = current_year if any(w in linea for w in ("actual", "presente", "vigente", "hoy")) else years[0] + 1
                total_meses += max(6, (end_y - years[0]) * 12)
                fechas_encontradas += 1
        if fechas_encontradas > 0:
            anos_total = round(total_meses / 12.0, 1)
        else:
            anos_total = float(min(len(exp_list), 3))

    if anos_total is None or anos_total <= 0:
        return "1"  # Sin experiencia
    if anos_total <= 1.0:
        return "2"  # 0 - 1 año
    if anos_total <= 2.0:
        return "3"  # 1 - 2 años
    if anos_total <= 3.0:
        return "9"  # 2 - 3 años
    if anos_total <= 5.0:
        return "4"  # 3 - 5 años
    if anos_total <= 7.0:
        return "5"  # 5 - 7 años
    if anos_total <= 10.0:
        return "6"  # 7 - 10 años
    if anos_total <= 15.0:
        return "7"  # 10 - 15 años
    return "8"      # Más de 15 años


def _resolver_ingles_chiripas(perfil: Dict[str, Any]) -> str:
    """Mapea nivel de inglés del CV al value requerido en `#english_level_select`."""
    trozos: List[str] = []
    for lang in (perfil.get("idiomas") or []):
        if isinstance(lang, dict):
            trozos.append(f"{lang.get('idioma') or lang.get('nombre') or ''} {lang.get('nivel') or ''}")
        elif isinstance(lang, str):
            trozos.append(lang)
    for sk in (perfil.get("habilidades") or []):
        trozos.append(str(sk.get("nombre") if isinstance(sk, dict) else sk))
    trozos.append(str(perfil.get("resumen") or ""))
    txt = _norm(" ".join(trozos))

    if not any(k in txt for k in ("ingles", "english", "toefl", "ielts")):
        return "1"  # No hablo inglés
    if re.search(r"\bc2\b|nativo|bilingue|dominio", txt):
        return "7"
    if re.search(r"\bc1\b|avanzado|fluent|advanced", txt):
        return "6"
    if re.search(r"\bb2\b|intermedio alto|upper", txt):
        return "5"
    if re.search(r"\bb1\b|intermedio|intermediate", txt):
        return "4"
    if re.search(r"\ba2\b|basico|elemental", txt):
        return "3"
    if re.search(r"\ba1\b|principiante", txt):
        return "2"
    return "4"  # Inglés mencionado sin CEFR -> intermedio conservador


def _resolver_areas_chiripas(
    perfil: Dict[str, Any],
    puesto_objetivo: str = "",
) -> Tuple[str, str]:
    """Determina la primera y segunda área laboral en `CHIRIPAS_AREAS` según CV y puesto."""
    fuentes = [
        puesto_objetivo or "",
        str(perfil.get("titulo_profesional") or ""),
        str(perfil.get("resumen") or ""),
        " ".join(str(s.get("nombre") if isinstance(s, dict) else s) for s in (perfil.get("habilidades") or [])),
    ]
    for exp in (perfil.get("experiencia") or []):
        if isinstance(exp, dict):
            fuentes.append(f"{exp.get('puesto') or exp.get('cargo') or ''} {exp.get('descripcion') or ''}")
    txt = f" {_norm(' '.join(fuentes))} "

    scores: Dict[str, int] = {}
    for code, kws in _AREA_KEYWORDS:
        hits = 0
        for kw in kws:
            if kw in txt:
                hits += 2 if kw.strip() in _norm(f"{puesto_objetivo} {perfil.get('titulo_profesional')}") else 1
        if hits > 0:
            scores[code] = scores.get(code, 0) + hits

    orden = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    area1 = orden[0][0] if orden else "106"
    area2 = orden[1][0] if len(orden) > 1 and orden[1][0] != area1 else "0"
    return area1, area2


def _extraer_habilidades_chiripas(perfil: Dict[str, Any]) -> List[str]:
    """Extrae una lista limpia de hasta 8 habilidades reales para `.taggle_input`."""
    skills: List[str] = []
    vistos = set()
    for item in (perfil.get("habilidades") or []):
        raw = item.get("nombre") if isinstance(item, dict) else item
        txt = re.sub(r"\s+", " ", str(raw or "").strip())
        if not txt or len(txt) < 2 or len(txt) > 36:
            continue
        k = txt.lower()
        if k in vistos:
            continue
        vistos.add(k)
        skills.append(txt)
        if len(skills) >= 8:
            break
    return skills


def _construir_presentacion_chiripas(
    perfil: Dict[str, Any],
    ocupacion: str,
    habilidades: List[str],
    puesto_objetivo: str = "",
) -> str:
    """Construye un resumen veraz (<= 480 caracteres para `maxlength=500` de `#apply_msg`)."""
    resumen = re.sub(r"\s+", " ", str(perfil.get("resumen") or "").strip())
    if resumen:
        base = resumen
    else:
        partes = [f"Profesional en {ocupacion}."]
        if habilidades:
            partes.append(f"Experiencia y dominio en {', '.join(habilidades[:5])}.")
        if puesto_objetivo:
            partes.append(f"Interesado en aportar valor en el puesto de {puesto_objetivo}.")
        base = " ".join(partes)
    if len(base) > 480:
        base = base[:477].rsplit(" ", 1)[0].rstrip(".,;:") + "."
    return base


def _mapear_perfil_chiripas_ia_local(
    perfil: Dict[str, Any],
    puesto_objetivo: str = "",
) -> Dict[str, str]:
    """
    Usa la IA local (Ollama) de forma acotada para afinar área laboral y resumen breve <= 470 chars,
    cayendo inmediatamente a mapeo determinístico si Ollama no responde rápido.
    """
    area1_det, area2_det = _resolver_areas_chiripas(perfil, puesto_objetivo=puesto_objetivo)
    ocupacion_det = (
        str(perfil.get("titulo_profesional") or "").strip()
        or str((perfil.get("experiencia") or [{}])[0].get("puesto") if isinstance((perfil.get("experiencia") or []), list) and perfil.get("experiencia") and isinstance(perfil.get("experiencia")[0], dict) else "")
        or "Profesional"
    )[:90]
    habilidades = _extraer_habilidades_chiripas(perfil)
    presentacion_det = _construir_presentacion_chiripas(perfil, ocupacion_det, habilidades, puesto_objetivo)

    catalogo_txt = ", ".join(f"{k}:{v}" for k, v in CHIRIPAS_AREAS.items() if k != "0")
    prompt = (
        "Devuelve SOLO JSON válido con claves exactas: area_1, area_2, ocupacion, presentacion.\n"
        "- area_1 y area_2 deben ser códigos numéricos exactos del catálogo (o '0' en area_2).\n"
        "- No inventes estudios, años ni habilidades que no estén en los datos.\n"
        "- presentacion máximo 420 caracteres en español.\n"
        f"Catálogo áreas: {catalogo_txt}\n"
        f"Título CV: {ocupacion_det}\n"
        f"Habilidades: {', '.join(habilidades)}\n"
        f"Resumen CV: {presentacion_det[:380]}\n"
        f"Vacante objetivo: {puesto_objetivo or 'General'}\n"
    )
    try:
        from deepseek_client import deepseek_json_sync

        parsed = deepseek_json_sync(
            "Eres un asistente de perfil laboral para República Dominicana. Responde únicamente JSON válido.",
            prompt,
            timeout=12.0,
            temperature=0.1,
            max_tokens=260,
        )
        if parsed:
            a1 = str(parsed.get("area_1") or "").strip()
            a2 = str(parsed.get("area_2") or "").strip()
            oc = re.sub(r"\s+", " ", str(parsed.get("ocupacion") or "").strip())
            pr = re.sub(r"\s+", " ", str(parsed.get("presentacion") or "").strip())
            return {
                "area_1": a1 if a1 in CHIRIPAS_AREAS and a1 != "0" else area1_det,
                "area_2": a2 if a2 in CHIRIPAS_AREAS and a2 != a1 else area2_det,
                "ocupacion": oc[:90] if 3 <= len(oc) <= 90 else ocupacion_det,
                "presentacion": pr[:475] if 25 <= len(pr) <= 485 else presentacion_det,
            }
    except Exception:
        pass
    return {"area_1": area1_det, "area_2": area2_det, "ocupacion": ocupacion_det, "presentacion": presentacion_det}


def preparar_datos_registro_chiripas(
    perfil: Dict[str, Any],
    email_objetivo: str,
    usuario_doc: Optional[Dict[str, Any]] = None,
    puesto_objetivo: str = "",
    usar_ia_local: bool = True,
) -> Dict[str, Any]:
    """Compila el perfil completo listo para llenar `/registro-candidatos` en Chiripas."""
    nombre = _extraer_nombre_completo_perfil(perfil, usuario_doc)
    telefono_raw = str(
        perfil.get("telefono")
        or (usuario_doc or {}).get("telefono")
        or (usuario_doc or {}).get("telefono_whatsapp")
        or ""
    ).strip()
    telefono = re.sub(r"[^\d+\-\s()]", "", telefono_raw).strip()[:30]
    ubicacion_raw = str(
        perfil.get("ubicacion")
        or (usuario_doc or {}).get("ubicacion")
        or f"{(usuario_doc or {}).get('ciudad') or ''} {(usuario_doc or {}).get('provincia') or ''}".strip()
        or ""
    ).strip()

    if usar_ia_local:
        ia_res = _mapear_perfil_chiripas_ia_local(perfil, puesto_objetivo=puesto_objetivo)
    else:
        a1, a2 = _resolver_areas_chiripas(perfil, puesto_objetivo=puesto_objetivo)
        oc = str(perfil.get("titulo_profesional") or "Profesional").strip()[:90]
        habs = _extraer_habilidades_chiripas(perfil)
        ia_res = {
            "area_1": a1,
            "area_2": a2,
            "ocupacion": oc,
            "presentacion": _construir_presentacion_chiripas(perfil, oc, habs, puesto_objetivo),
        }

    return {
        "nombre": nombre,
        "email": email_objetivo.strip().lower(),
        "telefono": telefono,
        "ciudad_id": _resolver_ciudad_chiripas(ubicacion_raw),
        "area_1_id": ia_res["area_1"],
        "area_2_id": ia_res["area_2"],
        "ocupacion": ia_res["ocupacion"],
        "educacion_id": _resolver_educacion_chiripas(perfil),
        "modalidad": "cualquiera",
        "experiencia_id": _resolver_experiencia_chiripas(perfil),
        "ingles_id": _resolver_ingles_chiripas(perfil),
        "salario_id": "0",
        "habilidades": _extraer_habilidades_chiripas(perfil),
        "presentacion": ia_res["presentacion"],
    }


async def verificar_sesion_activa_chiripas(page, esperar_ms: int = 1200) -> bool:
    """Detecta de forma estricta si el navegador posee sesión autenticada de candidato en Chiripas."""
    if esperar_ms > 0:
        await page.wait_for_timeout(esperar_ms)
    try:
        info = await page.evaluate(
            """() => {
                const url = (window.location.href || '').toLowerCase();
                const hasLoginForm = !!document.querySelector('#login-form #signin_email');
                const hasRegForm = !!document.querySelector('#candidate-register-form #apply_email');
                const bodyText = (document.body ? document.body.innerText : '').toLowerCase();
                const links = Array.from(document.querySelectorAll('a, button')).map(el => ({
                    txt: (el.innerText || '').trim().toLowerCase(),
                    href: (el.getAttribute('href') || '').toLowerCase(),
                    vis: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length)
                }));
                const isGuestHref = (h) =>
                    h.includes('/inicio-candidatos') || h.includes('/registro-candidatos') ||
                    h.includes('/inicio-empleadores') || h.includes('/registro-empleadores') ||
                    h === '/registro';
                const hasLogoutLink = links.some(l => l.vis && !isGuestHref(l.href) && (
                    l.href.includes('logout') || l.href.includes('salir') || l.href.includes('cerrar') ||
                    l.txt.includes('cerrar sesión') || l.txt.includes('cerrar sesion') || l.txt === 'salir'
                ));
                const hasCandidateDash = links.some(l => l.vis && !isGuestHref(l.href) && (
                    l.href.includes('/mi-perfil') || l.href.includes('/mis-aplicaciones') ||
                    l.href.includes('/candidato') || l.txt === 'mi perfil' || l.txt.includes('mis aplicaciones')
                ));
                const hasGuestChooser = links.some(l => l.vis && (
                    l.href.includes('/inicio-candidatos') || l.href.includes('/registro-candidatos') ||
                    l.txt === 'iniciar sesión' || l.txt === 'iniciar sesion' || l.txt === 'regístrate'
                ));
                const alreadyApplied = bodyText.includes('ya aplicaste') || bodyText.includes('ya te postulaste');
                return { url, hasLoginForm, hasRegForm, hasLogoutLink, hasCandidateDash, hasGuestChooser, alreadyApplied };
            }"""
        )
    except Exception:
        return False

    if info.get("hasLoginForm") or info.get("hasRegForm") or info.get("hasGuestChooser"):
        return False
    if info.get("hasLogoutLink") or info.get("hasCandidateDash"):
        return True
    if (
        "/mi-perfil" in info.get("url", "")
        or "/mis-aplicaciones" in info.get("url", "")
        or info.get("alreadyApplied")
    ):
        return True
    return False


async def _intentar_login_chiripas(
    page,
    email: str,
    password: str,
    reporte: Dict[str, Any],
) -> Tuple[bool, str, str]:
    """
    Inicia sesión en `https://chiripas.com/inicio-candidatos`.
    Retorna `(autenticado, mensaje_error, codigo_error)`.
    """
    try:
        await page.goto(CHIRIPAS_LOGIN_URL, wait_until="domcontentloaded", timeout=35000)
        await page.wait_for_timeout(1200)
    except Exception as e:
        return False, f"No se pudo abrir {CHIRIPAS_LOGIN_URL}: {e}", "red"

    bloqueo = await pru.detectar_bloqueo_antibot(page)
    if bloqueo:
        return False, f"Bloqueo antibot detectado en login Chiripas: {bloqueo}", "antibot"

    # Si Chiripas redirige fuera de /inicio-candidatos con sesión activa, ya estaba logueado
    if "/inicio-candidatos" not in (page.url or "").lower() and await verificar_sesion_activa_chiripas(page, esperar_ms=600):
        return True, "", ""

    try:
        await page.wait_for_selector("#signin_email", timeout=10000)
        await page.locator("#signin_email").fill("")
        await page.locator("#signin_email").fill(email)
        await page.locator("#signin_pass").fill("")
        await page.locator("#signin_pass").fill(password)
        await page.wait_for_timeout(600)

        # Nota verificada en el DOM: button#submit vive fuera de #login-form y llama a SimpleJobScript.loginFormValidation
        btn = page.locator("button#submit, #login-form button[type='submit']").first
        if await btn.count() > 0:
            await btn.click()
        else:
            await page.locator("#signin_pass").press("Enter")

        await page.wait_for_timeout(2200)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=12000)
        except Exception:
            pass
    except Exception as e:
        return False, f"Error interactuando con formulario login Chiripas: {e}", "interaccion"

    await pru._capturar(page, "chiripas_post_login.png", reporte)

    if await verificar_sesion_activa_chiripas(page, esperar_ms=800):
        return True, "", ""

    err_info = await page.evaluate(
        """() => {
            const parts = [];
            const codes = [];
            ['#err-login-email:not([hidden])', '#err-login-pass:not([hidden])', '.cp-login-ferr:not([hidden])',
             '#cp-login-msg', '.negative-feedback:not(.displayNone)', '.alert-danger', '.cp-ferr:not([hidden])'].forEach(sel => {
                document.querySelectorAll(sel).forEach(el => {
                    const t = (el.innerText || '').trim();
                    if (t && !parts.includes(t)) parts.push(t);
                    const c = (el.getAttribute('data-cp-login-err') || '').trim();
                    if (c && !codes.includes(c)) codes.push(c);
                });
            });
            const hasLoginForm = !!document.querySelector('#login-form #signin_email');
            const bodyTxt = (document.body ? document.body.innerText : '').slice(0, 1200);
            return { errTxt: parts.join(' | '), codes, hasLoginForm, bodyTxt, url: (window.location.href || '').toLowerCase() };
        }"""
    )

    err_txt = err_info.get("errTxt") or ""
    err_codes = err_info.get("codes") or []
    cur_url = err_info.get("url") or ""
    body_low = _norm(err_info.get("bodyTxt") or "")

    en_pausa, hasta_pausa = _detectar_cuenta_en_pausa_chiripas(body_low)
    if en_pausa:
        msg_pausa = (
            f"Chiripas pausó temporalmente esta cuenta hasta {hasta_pausa}."
            if hasta_pausa
            else "Chiripas pausó temporalmente esta cuenta por límite de actividad."
        )
        return False, msg_pausa, "cuenta_en_pausa"

    if _es_mensaje_verificacion_chiripas(body_low):
        return (
            False,
            f"La cuenta en Chiripas ({email}) aún requiere confirmar el correo de activación enviado.",
            "correo_no_verificado",
        )

    # Confirmar por URL únicamente si NO hay formulario de login, ni aviso de verificación, ni URL de login/auth
    if not err_txt and not err_info.get("hasLoginForm") and "/inicio-candidatos" not in cur_url and "/login-applicant" not in cur_url:
        try:
            await page.goto(CHIRIPAS_LOGIN_URL, wait_until="domcontentloaded", timeout=20000)
            await page.wait_for_timeout(800)
            cur_post = (page.url or "").lower()
            if "/inicio-candidatos" not in cur_post and "/login-applicant" not in cur_post and await page.locator("#login-form #signin_email").count() == 0:
                return True, "", ""
        except Exception:
            pass

    low = _norm(err_txt)
    texto_rate = f"{low} {body_low}".strip()
    if any(k in texto_rate for k in ("demasiados intentos fallidos", "volver a intentarlo en", "el proximo intento sera posible", "espera unos minutos", "bloqueo temporal")):
        m_wait = re.search(r"(demasiados intentos fallidos[^.\n]*(?:\.[^.\n]*)?)", body_low, flags=re.I)
        msg_wait = err_txt or (m_wait.group(1).strip().capitalize() if m_wait else "Chiripas aplicó una espera temporal por intentos previos fallidos.")
        return False, msg_wait, "rate_limit_login"
    if "no_account" in err_codes or any(k in low for k in ("no existe", "no encontramos", "no hay ninguna cuenta", "no esta registrado", "no registrada", "not found")):
        return False, err_txt or "La cuenta no existe en Chiripas.", "cuenta_no_existe"
    if _es_mensaje_verificacion_chiripas(low) or any(k in low for k in ("verifica", "confirm", "activar", "activada", "pendiente")):
        return False, err_txt or "La cuenta requiere verificación de correo.", "correo_no_verificado"
    if any(k in low for k in ("empleador", "empresa", "recruiter")):
        return False, err_txt or "El correo pertenece a una cuenta de empleador.", "es_empleador"
    return False, err_txt or "No se pudo autenticar en Chiripas con ese correo y contraseña.", "credenciales_invalidas"


async def llenar_formulario_registro_chiripas(
    page,
    datos_reg: Dict[str, Any],
    password_final: str,
    pdf_cv_path: Optional[str],
    reporte: Dict[str, Any],
    solo_validar_formulario: bool = False,
) -> Dict[str, Any]:
    """
    Rellena `https://chiripas.com/registro-candidatos` respetando las validaciones JS reales
    (`#apply_email2` sin paste, AJAX `/candidate_email_check_ajax.php`, honeypot `cp_website` vacío,
    `#cv`, `#cvdb_consent`, `.tos` checkbox, Taggle skills, `maxlength=500` en `#apply_msg`).
    """
    resultado: Dict[str, Any] = {
        "ok": False,
        "registrada": False,
        "ya_existia": False,
        "requiere_verificacion": False,
        "solo_validacion_formulario": solo_validar_formulario,
        "errores": [],
        "mensaje_pagina": "",
    }

    await page.goto(CHIRIPAS_REGISTRO_URL, wait_until="domcontentloaded", timeout=35000)
    await page.wait_for_selector("#candidate-register-form #apply_email", timeout=15000)
    inicio_dwell = time.monotonic()

    bloqueo = await pru.detectar_bloqueo_antibot(page)
    if bloqueo:
        resultado["errores"].append(f"Bloqueo antibot detectado: {bloqueo}")
        return resultado

    # 1. Correo + espera AJAX `/candidate_email_check_ajax.php` (debounce JS de 900ms)
    email = datos_reg["email"]
    await page.locator("#apply_email").fill("")
    await page.locator("#apply_email").fill(email)
    await page.locator("#apply_email").dispatch_event("blur")
    await page.wait_for_timeout(1250)

    # Descartar sugerencia automática de typo si apareciera para nuestro correo exacto
    no_typo_btn = page.locator(".cp-email-check__no:visible")
    if await no_typo_btn.count() > 0:
        try:
            await no_typo_btn.first.click()
            await page.wait_for_timeout(200)
        except Exception:
            pass

    # Repetir correo escribiendo tecla a tecla porque cp-email-check.js bloquea paste/drop
    email2 = page.locator("#apply_email2")
    await email2.click()
    await email2.fill("")
    await email2.press_sequentially(email, delay=12)
    await email2.dispatch_event("blur")

    # 2. Datos básicos y credenciales
    await page.locator("#apply_name").fill(datos_reg["nombre"])
    await page.locator("#pass1").fill(password_final)
    await page.locator("#pass2").fill(password_final)
    if datos_reg.get("telefono"):
        await page.locator("#apply_phone").fill(datos_reg["telefono"])

    # 3. Selectores del perfil
    select_map = [
        ("#city_select", datos_reg.get("ciudad_id", "152")),
        ("#preferred_category_select", datos_reg.get("area_1_id", "106")),
        ("#education_level_select", datos_reg.get("educacion_id", "1")),
        ("#modalidad_select", datos_reg.get("modalidad", "cualquiera")),
        ("#experience_level_select", datos_reg.get("experiencia_id", "1")),
        ("#english_level_select", datos_reg.get("ingles_id", "1")),
        ("#salary_range_select", datos_reg.get("salario_id", "0")),
    ]
    for sel_css, val in select_map:
        loc = page.locator(sel_css)
        if await loc.count() > 0:
            try:
                await loc.select_option(value=str(val))
            except Exception:
                pass

    cat2 = page.locator("#preferred_category_select_2")
    if await cat2.count() > 0 and await cat2.is_visible() and datos_reg.get("area_2_id") not in (None, "", "0"):
        try:
            await cat2.select_option(value=str(datos_reg["area_2_id"]))
        except Exception:
            pass

    await page.locator("#occupation").fill(datos_reg.get("ocupacion") or "Profesional")

    # 4. Habilidades en Taggle
    taggle_input = page.locator("#candidate-register-form .taggle_input:visible").first
    if await taggle_input.count() > 0 and datos_reg.get("habilidades"):
        for sk in datos_reg["habilidades"][:8]:
            try:
                await taggle_input.click()
                await taggle_input.fill(sk)
                await page.wait_for_timeout(120)
                await taggle_input.press("Enter")
                await page.wait_for_timeout(120)
            except Exception:
                break
        try:
            await taggle_input.press("Escape")
        except Exception:
            pass

    # 5. Presentación <= 500 chars
    await page.locator("#apply_msg").fill(datos_reg.get("presentacion") or "")
    await page.locator("#apply_msg").dispatch_event("keyup")

    # 6. Currículum PDF requerido (máx. 4 MB)
    if pdf_cv_path and os.path.exists(pdf_cv_path):
        await page.locator("#candidate-register-form input#cv[type='file']").set_input_files(pdf_cv_path)
    else:
        resultado["errores"].append("No se encontró archivo PDF de currículum válido para subir a #cv.")

    # 7. Consentimientos obligatorios (sin tocar jamás el honeypot cp_website)
    consent = page.locator("#cvdb_consent")
    if await consent.count() > 0 and not await consent.is_checked():
        await consent.check(force=True)
    tos = page.locator(
        "#candidate-register-form .tos input[type='checkbox'], "
        "#candidate-register-form input.checkbox-custom, "
        "#candidate-register-form label:has-text('Términos') input[type='checkbox']"
    ).first
    if await tos.count() > 0 and not await tos.is_checked():
        await tos.check(force=True)

    # Asegurar >= 2.2s de permanencia antes de validar/enviar por cp_form_token
    elapsed = time.monotonic() - inicio_dwell
    if elapsed < 2.2:
        await page.wait_for_timeout(int((2.2 - elapsed) * 1000))

    await pru._capturar(page, "chiripas_registro_llenado.png", reporte)

    validacion = await page.evaluate(
        """() => {
            const form = document.getElementById('candidate-register-form');
            const hp = form ? form.querySelector('input[name="cp_website"]') : null;
            const invalidos = [];
            if (form) {
                form.querySelectorAll('input, select, textarea').forEach(el => {
                    if (el.name === 'cp_website' || el.type === 'hidden') return;
                    if (!el.checkValidity()) {
                        invalidos.push({
                            id: el.id || '',
                            name: el.name || '',
                            msg: el.validationMessage || 'invalid'
                        });
                    }
                });
            }
            const emailErr = document.querySelector('.cp-email-check');
            const passErr = document.getElementById('feedback-err');
            return {
                formValid: form ? form.checkValidity() : false,
                honeypotEmpty: hp ? (hp.value === '') : true,
                invalidos,
                emailCheckMsg: emailErr && emailErr.style.display !== 'none' ? emailErr.innerText.trim() : '',
                passErrMsg: passErr && !passErr.classList.contains('displayNone') ? passErr.innerText.trim() : '',
                cvFilesCount: (document.getElementById('cv')?.files || []).length
            };
        }"""
    )
    resultado["validacion_dom"] = validacion
    if solo_validar_formulario:
        resultado["ok"] = bool(validacion.get("formValid") and not resultado["errores"])
        return resultado

    if resultado["errores"] or not validacion.get("formValid"):
        invs = ", ".join(f"{x.get('id') or x.get('name')}: {x.get('msg')}" for x in validacion.get("invalidos") or [])
        if invs:
            resultado["errores"].append(f"Campos inválidos antes de enviar registro: {invs}")
        return resultado

    # Enviar registro real
    await page.locator("button#arsbtn").click()
    await page.wait_for_timeout(3000)
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass

    await pru._capturar(page, "chiripas_registro_post_envio.png", reporte)

    if await verificar_sesion_activa_chiripas(page, esperar_ms=800):
        resultado["ok"] = True
        resultado["registrada"] = True
        return resultado

    # Analizar mensajes de respuesta del servidor
    msg_srv = await page.evaluate(
        """() => {
            const texts = [];
            document.querySelectorAll('.alert, .negative-feedback:not(.displayNone), .positive-feedback:not(.displayNone), .cp-ferr:not([hidden]), .cp-email-check, main, .container').forEach(el => {
                const t = (el.innerText || '').trim();
                if (t && texts.length < 4) texts.push(t.slice(0, 600));
            });
            return texts.join('\\n');
        }"""
    )
    low = _norm(msg_srv)
    resultado["mensaje_pagina"] = msg_srv[:600]

    if any(k in low for k in ("ya esta registrado", "ya se encuentra registrado", "correo ya existe", "already registered", "already exists", "ya existe una cuenta")):
        resultado["ya_existia"] = True
        return resultado

    es_verif = _es_mensaje_verificacion_chiripas(low)
    if es_verif or any(k in low for k in ("cuenta creada", "registro exitoso")):
        resultado["ok"] = True
        resultado["registrada"] = True
        resultado["requiere_verificacion"] = es_verif
        return resultado

    return resultado


def _diagnosticar_oauth_correo(email_objetivo: str) -> str:
    """Verifica brevemente el estado del token OAuth para explicar con exactitud fallos como `invalid_grant`."""
    token_path = pru.resolver_token_oauth_correo(email_objetivo)
    if not token_path or not os.path.exists(token_path):
        return "no_token"
    try:
        import correos_pruebas as cp
        oauth = cp.GmailOAuthClient(token_path=token_path)
        oauth.obtener_access_token()
        return "ok"
    except Exception as e:
        msg = str(e).lower()
        if "invalid_grant" in msg or "expired" in msg or "revoked" in msg:
            return "expired"
        return "error"


def _mensaje_pendiente_confirmacion_chiripas(email_objetivo: str) -> str:
    """Genera un mensaje claro indicando si el correo espera verificación y el estado real del token OAuth."""
    st = _diagnosticar_oauth_correo(email_objetivo)
    if st == "expired":
        return (
            f"La cuenta en Chiripas ({email_objetivo}) está registrada y pendiente de confirmación, pero el token "
            f"Gmail OAuth de {email_objetivo} expiró/fue revocado ('invalid_grant'). Reconecta el correo en la app "
            f"o confirma el enlace enviado a {email_objetivo}."
        )
    if st == "no_token":
        return (
            f"La cuenta en Chiripas ({email_objetivo}) está registrada y pendiente de confirmación, pero no hay "
            f"token OAuth autorizado para leer {email_objetivo}."
        )
    return (
        f"La cuenta en Chiripas ({email_objetivo}) está registrada, pero pendiente de confirmar el enlace "
        f"de activación enviado a {email_objetivo}."
    )


async def _intentar_confirmar_y_relogin_chiripas(
    page,
    email_objetivo: str,
    password_final: str,
    reporte: Dict[str, Any],
    ids_previos: Optional[set] = None,
    intentos: int = 4,
    espera_seg: int = 4,
) -> bool:
    """Busca enlace de confirmación en Gmail OAuth para Chiripas y reintenta login si lo encuentra."""
    enlace = pru.buscar_enlace_validacion_gmail_oauth(
        email_objetivo,
        intentos=intentos,
        espera_seg=espera_seg,
        ids_previos=ids_previos,
        claves_requeridas=("chiripas", "verif", "confirm", "activ", "token"),
        remitentes_permitidos=("chiripas.com",),
        query_gmail="in:anywhere chiripas",
    )
    if enlace:
        await page.goto(enlace, wait_until="domcontentloaded", timeout=25000)
        await page.wait_for_timeout(1500)
        reporte["validada_correo"] = True
        reporte["correo_validado"] = True
        ok_l, _, _ = await _intentar_login_chiripas(page, email_objetivo, password_final, reporte)
        if ok_l:
            return True
    return False


async def _intentar_recuperar_contrasena_chiripas(
    page,
    email_objetivo: str,
    password_final: str,
    reporte: Dict[str, Any],
) -> Tuple[bool, str]:
    """
    Restablece la contraseña de Chiripas mediante `#recuperar` + enlace de Gmail OAuth
    y vuelve a iniciar sesión con `password_final`.
    """
    st_oauth = _diagnosticar_oauth_correo(email_objetivo)
    if st_oauth != "ok":
        return False, (
            f"La contraseña guardada para Chiripas ({email_objetivo}) no coincide y no se pudo acceder a Gmail OAuth ({st_oauth}) para restablecerla automáticamente."
        )

    ids_previos = pru.obtener_ids_previos_td_oauth(
        email_objetivo,
        remitentes_permitidos=("chiripas.com",),
        query_gmail="in:anywhere chiripas",
    )
    try:
        await page.goto(f"{CHIRIPAS_LOGIN_URL}#recuperar", wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(1000)
        inp_rc = page.locator("#cp-rc-email")
        if await inp_rc.count() == 0 or not await inp_rc.is_visible():
            lnk_open = page.locator("[data-cp-recovery-open], a[href='#recuperar']").first
            if await lnk_open.count() > 0:
                await lnk_open.click()
                await page.wait_for_timeout(500)
        await inp_rc.wait_for(state="visible", timeout=8000)
        await inp_rc.fill("")
        await inp_rc.fill(email_objetivo)
        btn_sub = page.locator("button[data-cp-rc-submit], .cp-rc__form button[type='submit']").first
        await btn_sub.click()
        await page.wait_for_timeout(2500)
    except Exception as exc:
        return False, f"Error solicitando recuperación de contraseña en Chiripas: {exc}"

    await pru._capturar(page, "chiripas_recuperacion_solicitada.png", reporte)
    estado_panel = await page.evaluate(
        """() => {
            const sent = document.querySelector('[data-cp-rc-view="sent"]');
            const msg = document.querySelector('[data-cp-rc-msg]');
            return {
                enviadoVisible: !!(sent && !sent.hidden),
                msgVisible: !!(msg && !msg.hidden),
                msgTxt: (msg?.innerText || '').trim(),
            };
        }"""
    )
    if not estado_panel.get("enviadoVisible") and estado_panel.get("msgTxt"):
        return False, f"Chiripas no permitió solicitar el restablecimiento ahora: {estado_panel['msgTxt']}"

    enlace = pru.buscar_enlace_validacion_gmail_oauth(
        email_objetivo,
        intentos=10,
        espera_seg=4,
        ids_previos=ids_previos,
        claves_requeridas=("restablecer", "recuperar", "reset", "pass", "clave", "token", "nueva", "cambio"),
        remitentes_permitidos=("chiripas.com",),
        query_gmail="in:anywhere chiripas",
    )
    if not enlace:
        return False, (
            f"Se solicitó el enlace de recuperación en Chiripas para {email_objetivo}, pero aún no llegó a Gmail OAuth."
        )

    try:
        await page.goto(enlace, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(1500)
    except Exception as exc:
        return False, f"No se pudo abrir el enlace de recuperación de Chiripas ({enlace}): {exc}"

    await pru._capturar(page, "chiripas_recuperacion_form.png", reporte)
    body_reset = _norm(await page.locator("body").inner_text())
    en_pausa, hasta_pausa = _detectar_cuenta_en_pausa_chiripas(body_reset)
    if en_pausa:
        return False, f"Chiripas pausó temporalmente la cuenta hasta {hasta_pausa}." if hasta_pausa else "Cuenta en pausa."

    pass_inputs = page.locator("input[type='password']:visible")
    num_pw = await pass_inputs.count()
    if num_pw == 0:
        return False, "El enlace de recuperación de Chiripas no mostró campos de contraseña (pudo haber expirado)."

    email_inp = page.locator("input[type='email']:visible")
    if await email_inp.count() > 0 and not (await email_inp.first.input_value()).strip():
        await email_inp.first.fill(email_objetivo)
    for idx in range(num_pw):
        await pass_inputs.nth(idx).fill("")
        await pass_inputs.nth(idx).fill(password_final)

    btn_guardar = page.locator(
        "form:has(input[type='password']:visible) button[type='submit'], "
        "form:has(input[type='password']:visible) input[type='submit'], "
        "button#submit:visible"
    ).first
    if await btn_guardar.count() > 0:
        await btn_guardar.click()
    else:
        await pass_inputs.last.press("Enter")
    await page.wait_for_timeout(2800)
    await pru._capturar(page, "chiripas_recuperacion_confirmada.png", reporte)

    if await verificar_sesion_activa_chiripas(page, esperar_ms=600):
        return True, ""
    ok_relogin, err_relogin, _ = await _intentar_login_chiripas(page, email_objetivo, password_final, reporte)
    if ok_relogin:
        return True, ""
    return False, err_relogin or "Se restableció la contraseña en Chiripas, pero el re-login no confirmó sesión."


async def asegurar_cuenta_y_sesion_chiripas(
    email: Optional[str] = None,
    password: Optional[str] = None,
    headless: bool = False,
    storage_state_path: Optional[str] = None,
    usuario_id: str = "default_user",
    usuario_doc: Optional[Dict[str, Any]] = None,
    solo_validar_formulario: bool = False,
    puesto_objetivo: Optional[str] = None,
    cv_id: Optional[str] = None,
    pdf_cv_path: Optional[str] = None,
    context_externo: Any = None,
    page_externa: Any = None,
    url_verificacion_sesion: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Reutiliza perfil Chromium persistente en `chiripas.com` (aislado por usuario), inicia sesión en
    `/inicio-candidatos` si la cuenta ya está registrada en MongoDB (`plataformas_registradas.chiripas`),
    o registra al usuario por primera vez en `/registro-candidatos` y persiste estado y sesión.
    """
    uid = (usuario_id or "default_user").strip() or "default_user"
    if usuario_doc is None and uid != "default_user" and db_obtener_usuario_por_id is not None:
        try:
            usuario_doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True)
        except TypeError:
            usuario_doc = db_obtener_usuario_por_id(uid)
        except Exception:
            usuario_doc = None

    email_objetivo = (
        email
        or (usuario_doc or {}).get("correo_vacantes")
        or (usuario_doc or {}).get("email")
        or pru.DEFAULT_EMAIL
    ).strip().lower()

    default_state_path, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma="chiripas")
    state_path_final = storage_state_path or default_state_path
    os.makedirs(os.path.dirname(state_path_final), exist_ok=True)
    profile_dir_final = obtener_profile_dir_chiripas(uid, state_path=state_path_final)

    password_final = pru.obtener_o_crear_credencial_plataforma(
        uid,
        email_objetivo,
        password_explicita=password,
        plataforma="chiripas",
        usuario_doc=usuario_doc,
    )

    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get("chiripas") or {}
    plat_regs = (usuario_doc or {}).get("plataformas_registradas") or {}
    correo_guardado = (plat_guardada.get("correo_usado") or "").strip().lower()
    mismo_correo = (not correo_guardado) or (correo_guardado == email_objetivo)
    cuenta_en_bd = bool(
        mismo_correo and (bool(plat_regs.get("chiripas")) or bool(plat_guardada.get("registrada")))
    )

    reporte: Dict[str, Any] = {
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "plataforma": "chiripas",
        "base_url": CHIRIPAS_WEB,
        "usuario_id": uid,
        "email": email_objetivo,
        "correo_usado": email_objetivo,
        "candidato": "",
        "estado": "pendiente",
        "detalle": "",
        "registrada": False,
        "ya_existia": cuenta_en_bd,
        "ya_registrado": cuenta_en_bd,
        "cuenta_creada": False,
        "correo_validado": bool(plat_guardada.get("correo_validado") or plat_guardada.get("validada_correo")),
        "validada_correo": bool(plat_guardada.get("correo_validado") or plat_guardada.get("validada_correo")),
        "perfil_plataforma_completo": bool(plat_guardada.get("perfil_plataforma_completo")),
        "reutilizo_estado_guardado": False,
        "sesion_activa": False,
        "sesion_reutilizada": False,
        "storage_state": state_path_final,
        "browser_profile_dir": profile_dir_final,
        "capturas": [],
        "errores": [],
    }

    perfil = pru.cargar_perfil_cv(
        email=email_objetivo,
        usuario_id=uid,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto_objetivo,
        cv_id=cv_id,
    )
    datos_reg = preparar_datos_registro_chiripas(
        perfil,
        email_objetivo=email_objetivo,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto_objetivo or "",
    )
    reporte["candidato"] = datos_reg.get("nombre") or ""

    state_limpio = _preparar_storage_state_chiripas(state_path_final) if mismo_correo else None
    if not mismo_correo and os.path.isdir(profile_dir_final) and not solo_validar_formulario:
        try:
            shutil.rmtree(profile_dir_final, ignore_errors=True)
        except Exception:
            pass
    perfil_persistente_existia = os.path.exists(os.path.join(profile_dir_final, "Default", "Cookies"))

    pw_ctx = None
    browser = None
    lock_handle = None
    context = context_externo
    page = page_externa

    try:
        if context is None:
            pw_ctx = await async_playwright().start()
            if solo_validar_formulario:
                browser = await _lanzar_chromium_chiripas(pw_ctx, headless=headless)
                context = await browser.new_context(viewport={"width": 1366, "height": 900})
                page = await context.new_page()
            else:
                lock_handle = await _adquirir_lock_perfil_chiripas(profile_dir_final)
                context = await _abrir_contexto_persistente_chiripas(
                    pw_ctx,
                    profile_dir=profile_dir_final,
                    headless=headless,
                    seed_state=state_limpio,
                )
                page = context.pages[0] if context.pages else await context.new_page()
        elif page is None:
            page = context.pages[0] if context.pages else await context.new_page()

        # Fase 1: Verificar si el perfil persistente / storage_state ya tiene la sesión iniciada
        if not solo_validar_formulario and (perfil_persistente_existia or state_limpio is not None):
            try:
                url_probe = url_verificacion_sesion or CHIRIPAS_EMPLEOS_URL
                await page.goto(url_probe, wait_until="domcontentloaded", timeout=30000)
                body_probe = _norm(await page.locator("body").inner_text())
                en_pausa, hasta_pausa = _detectar_cuenta_en_pausa_chiripas(body_probe)
                if en_pausa:
                    msg_pausa = (
                        f"Chiripas pausó temporalmente esta cuenta hasta {hasta_pausa}."
                        if hasta_pausa
                        else "Chiripas pausó temporalmente esta cuenta por límite de actividad."
                    )
                    reporte["estado"] = "cuenta_en_pausa"
                    reporte["detalle"] = msg_pausa
                    reporte["errores"].append(msg_pausa)
                    return reporte
                if await verificar_sesion_activa_chiripas(page, esperar_ms=900):
                    reporte["sesion_activa"] = True
                    reporte["sesion_reutilizada"] = True
                    reporte["reutilizo_estado_guardado"] = True
                    reporte["registrada"] = True
                    reporte["ya_existia"] = True
                    reporte["ya_registrado"] = True
                    reporte["correo_validado"] = True
                    reporte["perfil_plataforma_completo"] = True
                    reporte["estado"] = "cuenta_existente_reutilizada"
                    await _guardar_estado_sesion_chiripas(context, state_path_final)
                    pru._guardar_estado_plataforma_mongodb(
                        uid,
                        "chiripas",
                        reporte,
                        email_objetivo,
                        CHIRIPAS_WEB,
                        state_path_final,
                        clave_usada=password_final,
                        nombre_portal="Chiripas",
                    )
                    return reporte
            except Exception:
                pass

        # Fase 2: Si ya sabemos por MongoDB que existe en Chiripas, pasar directo a Login
        intentar_registro = True
        if cuenta_en_bd and not solo_validar_formulario:
            ok_login, err_login, cod_login = await _intentar_login_chiripas(page, email_objetivo, password_final, reporte)
            if ok_login:
                reporte["sesion_activa"] = True
                reporte["registrada"] = True
                reporte["ya_existia"] = True
                reporte["ya_registrado"] = True
                reporte["correo_validado"] = True
                reporte["perfil_plataforma_completo"] = True
                reporte["estado"] = "cuenta_existente_autenticada"
                await _guardar_estado_sesion_chiripas(context, state_path_final)
                pru._guardar_estado_plataforma_mongodb(
                    uid,
                    "chiripas",
                    reporte,
                    email_objetivo,
                    CHIRIPAS_WEB,
                    state_path_final,
                    clave_usada=password_final,
                    nombre_portal="Chiripas",
                )
                return reporte
            if cod_login != "cuenta_no_existe":
                if cod_login == "cuenta_en_pausa":
                    reporte["estado"] = "cuenta_en_pausa"
                    reporte["detalle"] = err_login
                    reporte["errores"].append(err_login)
                    return reporte
                if cod_login == "correo_no_verificado":
                    reporte["registrada"] = True
                    reporte["ya_registrado"] = True
                    if await _intentar_confirmar_y_relogin_chiripas(page, email_objetivo, password_final, reporte, intentos=3, espera_seg=3):
                        reporte["errores"] = []
                        reporte["sesion_activa"] = True
                        reporte["correo_validado"] = True
                        reporte["perfil_plataforma_completo"] = True
                        reporte["estado"] = "cuenta_existente_autenticada"
                        await _guardar_estado_sesion_chiripas(context, state_path_final)
                    else:
                        msg_val = _mensaje_pendiente_confirmacion_chiripas(email_objetivo)
                        reporte["estado"] = "pendiente_validacion_correo"
                        reporte["detalle"] = msg_val
                        reporte["errores"].append(msg_val)
                    pru._guardar_estado_plataforma_mongodb(
                        uid,
                        "chiripas",
                        reporte,
                        email_objetivo,
                        CHIRIPAS_WEB,
                        state_path_final,
                        clave_usada=password_final,
                        nombre_portal="Chiripas",
                    )
                    return reporte
                elif cod_login == "rate_limit_login":
                    reporte["estado"] = "cuenta_en_espera_seguridad"
                    reporte["detalle"] = err_login
                    reporte["errores"].append(err_login)
                    return reporte
                elif cod_login == "credenciales_invalidas":
                    ok_rec, err_rec = await _intentar_recuperar_contrasena_chiripas(
                        page, email_objetivo, password_final, reporte
                    )
                    if ok_rec:
                        reporte["sesion_activa"] = True
                        reporte["registrada"] = True
                        reporte["ya_existia"] = True
                        reporte["ya_registrado"] = True
                        reporte["correo_validado"] = True
                        reporte["perfil_plataforma_completo"] = True
                        reporte["recupero_contrasena"] = True
                        reporte["estado"] = "cuenta_existente_autenticada"
                        await _guardar_estado_sesion_chiripas(context, state_path_final)
                        pru._guardar_estado_plataforma_mongodb(
                            uid,
                            "chiripas",
                            reporte,
                            email_objetivo,
                            CHIRIPAS_WEB,
                            state_path_final,
                            clave_usada=password_final,
                            nombre_portal="Chiripas",
                        )
                        return reporte
                    reporte["estado"] = "cuenta_existente_requiere_clave"
                    reporte["detalle"] = err_rec or err_login
                    reporte["errores"].append(err_rec or err_login)
                    return reporte
                reporte["errores"].append(err_login)
                return reporte
            # Si cod_login == "cuenta_no_existe", continuar al registro

        # Fase 3: Asegurar PDF del currículum para el formulario de registro
        ruta_pdf_usar = pdf_cv_path
        if not ruta_pdf_usar or not os.path.exists(ruta_pdf_usar):
            try:
                import Pruebas_aplicar_vacantes as pav
                cv_dir = os.path.join(os.path.dirname(state_path_final), "cv_exportado")
                os.makedirs(cv_dir, exist_ok=True)
                ruta_pdf_usar = os.path.join(cv_dir, f"cv_chiripas_{pru._slug_seguro(uid)}.pdf")
                cv_para_pdf = perfil.get("cv_completo") or perfil
                await pav.exportar_cv_principal_app_pdf(context, cv_para_pdf, ruta_pdf_usar, reporte, usuario_id=uid)
            except Exception as e:
                reporte["errores"].append(f"No se pudo generar el PDF del currículum para registro Chiripas: {e}")

        if intentar_registro:
            ids_previos = (
                pru.obtener_ids_previos_td_oauth(
                    email_objetivo,
                    remitentes_permitidos=("chiripas.com",),
                    query_gmail="in:anywhere chiripas",
                )
                if not solo_validar_formulario
                else set()
            )
            res_reg = await llenar_formulario_registro_chiripas(
                page,
                datos_reg=datos_reg,
                password_final=password_final,
                pdf_cv_path=ruta_pdf_usar,
                reporte=reporte,
                solo_validar_formulario=solo_validar_formulario,
            )
            reporte["registro_detalle"] = res_reg
            if solo_validar_formulario:
                reporte["solo_validacion_formulario"] = True
                return reporte

            if res_reg.get("errores"):
                reporte["errores"].extend(res_reg["errores"])

            # Si ya existía en Chiripas, intentar login inmediato
            if res_reg.get("ya_existia"):
                reporte["ya_existia"] = True
                reporte["ya_registrado"] = True
                ok_login, err_login, cod_login = await _intentar_login_chiripas(page, email_objetivo, password_final, reporte)
                if ok_login:
                    reporte["sesion_activa"] = True
                    reporte["registrada"] = True
                    reporte["correo_validado"] = True
                    reporte["perfil_plataforma_completo"] = True
                    reporte["estado"] = "cuenta_existente_autenticada"
                    await _guardar_estado_sesion_chiripas(context, state_path_final)
                elif cod_login == "cuenta_en_pausa":
                    reporte["estado"] = "cuenta_en_pausa"
                    reporte["detalle"] = err_login
                    reporte["errores"].append(err_login)
                elif cod_login == "correo_no_verificado":
                    reporte["registrada"] = True
                    if await _intentar_confirmar_y_relogin_chiripas(page, email_objetivo, password_final, reporte, ids_previos=ids_previos, intentos=4, espera_seg=3):
                        reporte["sesion_activa"] = True
                        reporte["correo_validado"] = True
                        reporte["perfil_plataforma_completo"] = True
                        reporte["estado"] = "cuenta_existente_autenticada"
                        await _guardar_estado_sesion_chiripas(context, state_path_final)
                    else:
                        msg_val = _mensaje_pendiente_confirmacion_chiripas(email_objetivo)
                        reporte["estado"] = "pendiente_validacion_correo"
                        reporte["detalle"] = msg_val
                        reporte["errores"].append(msg_val)
                elif cod_login == "rate_limit_login":
                    reporte["estado"] = "cuenta_en_espera_seguridad"
                    reporte["detalle"] = err_login
                    reporte["errores"].append(err_login)
                elif cod_login == "credenciales_invalidas":
                    ok_rec, err_rec = await _intentar_recuperar_contrasena_chiripas(
                        page, email_objetivo, password_final, reporte
                    )
                    if ok_rec:
                        reporte["sesion_activa"] = True
                        reporte["registrada"] = True
                        reporte["correo_validado"] = True
                        reporte["perfil_plataforma_completo"] = True
                        reporte["recupero_contrasena"] = True
                        reporte["estado"] = "cuenta_existente_autenticada"
                        await _guardar_estado_sesion_chiripas(context, state_path_final)
                    else:
                        reporte["estado"] = "cuenta_existente_detectada_en_registro"
                        reporte["detalle"] = err_rec or err_login
                        reporte["errores"].append(err_rec or err_login)
                else:
                    reporte["estado"] = "cuenta_existente_detectada_en_registro"
                    reporte["detalle"] = err_login
                    reporte["errores"].append(err_login)
            elif res_reg.get("registrada"):
                reporte["registrada"] = True
                reporte["cuenta_creada"] = True
                if await verificar_sesion_activa_chiripas(page, esperar_ms=500):
                    reporte["sesion_activa"] = True
                    reporte["correo_validado"] = True
                    reporte["perfil_plataforma_completo"] = True
                    reporte["estado"] = "cuenta_creada_y_verificada"
                else:
                    confirmado = False
                    if res_reg.get("requiere_verificacion"):
                        confirmado = await _intentar_confirmar_y_relogin_chiripas(
                            page, email_objetivo, password_final, reporte, ids_previos=ids_previos, intentos=6, espera_seg=4
                        )
                    if confirmado:
                        reporte["sesion_activa"] = True
                        reporte["correo_validado"] = True
                        reporte["perfil_plataforma_completo"] = True
                        reporte["estado"] = "cuenta_creada_y_verificada"
                    else:
                        ok_l, err_l, cod_l = await _intentar_login_chiripas(page, email_objetivo, password_final, reporte)
                        if ok_l:
                            reporte["sesion_activa"] = True
                            reporte["correo_validado"] = True
                            reporte["perfil_plataforma_completo"] = True
                            reporte["estado"] = "cuenta_creada_y_verificada"
                        elif res_reg.get("requiere_verificacion") or cod_l == "correo_no_verificado":
                            msg_val = _mensaje_pendiente_confirmacion_chiripas(email_objetivo)
                            reporte["estado"] = "pendiente_validacion_correo"
                            reporte["detalle"] = msg_val
                            reporte["errores"].append(msg_val)
                        else:
                            reporte["estado"] = "error"
                            if err_l and err_l not in reporte["errores"]:
                                reporte["errores"].append(err_l)

                if reporte["sesion_activa"]:
                    await _guardar_estado_sesion_chiripas(context, state_path_final)

        if reporte["registrada"] or reporte["sesion_activa"]:
            pru._guardar_estado_plataforma_mongodb(
                uid,
                "chiripas",
                reporte,
                email_objetivo,
                CHIRIPAS_WEB,
                state_path_final,
                clave_usada=password_final,
                nombre_portal="Chiripas",
            )
    finally:
        if context_externo is None:
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass
            elif context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
            _liberar_lock_perfil_chiripas(lock_handle)
            if pw_ctx is not None:
                try:
                    await pw_ctx.stop()
                except Exception:
                    pass

    return reporte


async def _detectar_contacto_directo_chiripas(page) -> Dict[str, Any]:
    """Extrae correo, teléfono o enlace de WhatsApp cuando una vacante en Chiripas usa `Ver Contacto`."""
    try:
        return await page.evaluate(
            """() => {
                const bodyText = document.body ? document.body.innerText : '';
                const hasVerContacto = Array.from(document.querySelectorAll('a, button')).some(
                    el => /ver\\s+contacto/i.test(el.innerText || '') || (el.getAttribute('data-cp-click') || '').includes('register_contact_view')
                );
                const hasBtnApply = Array.from(document.querySelectorAll('button.btn-apply, a.btn-apply')).some(
                    el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length)
                );
                const mailtos = Array.from(document.querySelectorAll('a[href^="mailto:"]')).map(a => a.getAttribute('href').replace(/^mailto:/i, '').split('?')[0].trim());
                const was = Array.from(document.querySelectorAll('a[href*="wa.me"], a[href*="whatsapp.com"]')).map(a => a.href);
                const tels = Array.from(document.querySelectorAll('a[href^="tel:"]')).map(a => a.getAttribute('href').replace(/^tel:/i, '').trim());
                return {
                    hasVerContacto,
                    hasBtnApply,
                    mailtos: [...new Set(mailtos)].filter(Boolean),
                    whatsapps: [...new Set(was)].filter(Boolean),
                    tels: [...new Set(tels)].filter(Boolean),
                    snippet: bodyText.slice(0, 800)
                };
            }"""
        )
    except Exception:
        return {"hasVerContacto": False, "hasBtnApply": False, "mailtos": [], "whatsapps": [], "tels": []}


async def _obtener_estado_modal_aplicar(page) -> Dict[str, Any]:
    """Inspecciona el paso activo dentro de `#cp-apply-modal`."""
    return await page.evaluate(
        """() => {
            const modal = document.getElementById('cp-apply-modal');
            if (!modal || !modal.classList.contains('show')) {
                return { abierto: false };
            }
            const vis = (sel) => {
                const el = modal.querySelector(sel);
                return !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
            };
            const bodyTxt = (modal.innerText || '').trim();
            return {
                abierto: true,
                stepChoose: vis('section[data-cp-am-step="choose"]'),
                btnGoAccount: vis('[data-cp-am-go="account"]'),
                formAccount: vis('#cp-am-account-form #apply_email_existing'),
                formGuest: vis('#cp-am-guest-form #apply_email'),
                applyMsgVis: vis('#apply_msg'),
                submitAccountVis: vis('button#arsbtn2, button[form="cp-am-account-form"]'),
                submitAnyVis: vis('button[type="submit"]'),
                texto: bodyTxt.slice(0, 600),
            };
        }"""
    )


async def aplicar_vacante_chiripas(
    usuario_id: str = "default_user",
    email: Optional[str] = None,
    password: Optional[str] = None,
    id_oferta: Optional[str] = None,
    url_vacante: Optional[str] = None,
    puesto_objetivo: Optional[str] = None,
    empresa_objetivo: Optional[str] = None,
    enviar: bool = False,
    headless: bool = True,
    perfil_cv: Optional[Dict[str, Any]] = None,
    pdf_cv_path: Optional[str] = None,
    cv_id: Optional[str] = None,
    usuario_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Flujo completo de postulación a una vacante de `chiripas.com`:
    - Restaura sesión o registra/autentica al candidato.
    - Abre `/empleo/<slug>/<id>` y detecta expiradas, ya aplicadas o de solo contacto directo (`Ver Contacto`).
    - Abre `#cp-apply-modal`, resuelve formulario autenticado o `#cp-am-account-form`.
    - Se detiene en `pre_envio` si `enviar=False`, o envía y confirma si `enviar=True`.
    """
    uid = (usuario_id or "default_user").strip() or "default_user"
    if usuario_doc is None and uid != "default_user" and db_obtener_usuario_por_id is not None:
        try:
            usuario_doc = db_obtener_usuario_por_id(uid, incluir_credenciales_plataforma=True)
        except TypeError:
            usuario_doc = db_obtener_usuario_por_id(uid)
        except Exception:
            usuario_doc = None

    email_objetivo = (
        email
        or (usuario_doc or {}).get("correo_vacantes")
        or (usuario_doc or {}).get("email")
        or pru.DEFAULT_EMAIL
    ).strip().lower()

    url_objetivo = str(url_vacante or "").strip()
    if url_objetivo and not url_objetivo.startswith("http"):
        url_objetivo = urljoin(CHIRIPAS_WEB, url_objetivo)
    id_target = str(id_oferta or "").strip() or extraer_id_chiripas_url(url_objetivo)

    state_path, _ = pru.obtener_paths_plataforma_usuario(uid, plataforma="chiripas")
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    profile_dir = obtener_profile_dir_chiripas(uid, state_path=state_path)
    password_final = pru.obtener_o_crear_credencial_plataforma(
        uid,
        email_objetivo,
        password_explicita=password,
        plataforma="chiripas",
        usuario_doc=usuario_doc,
    )

    reporte: Dict[str, Any] = {
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "plataforma": "chiripas",
        "usuario_id": uid,
        "email": email_objetivo,
        "vacante_id": id_target,
        "vacante_url": url_objetivo,
        "titulo": puesto_objetivo or "",
        "empresa": empresa_objetivo or "",
        "browser_profile_dir": profile_dir,
        "enviado": False,
        "ya_postulada": False,
        "imposible": False,
        "modo": "pre_envio" if not enviar else "pendiente",
        "motivo_pausa": "",
        "motivo_imposible": "",
        "capturas": [],
        "errores": [],
    }

    if not url_objetivo or "chiripas.com" not in url_objetivo.lower():
        reporte["errores"].append("URL de vacante de Chiripas inválida o faltante.")
        return reporte

    perfil = perfil_cv or pru.cargar_perfil_cv(
        email=email_objetivo,
        usuario_id=uid,
        usuario_doc=usuario_doc,
        puesto_objetivo=puesto_objetivo,
        cv_id=cv_id,
    )

    plat_guardada = ((usuario_doc or {}).get("plataformas_cuentas") or {}).get("chiripas") or {}
    correo_guardado = (plat_guardada.get("correo_usado") or "").strip().lower()
    mismo_correo = (not correo_guardado) or (correo_guardado == email_objetivo)
    state_limpio = _preparar_storage_state_chiripas(state_path) if mismo_correo else None
    if not mismo_correo and os.path.isdir(profile_dir):
        try:
            shutil.rmtree(profile_dir, ignore_errors=True)
        except Exception:
            pass

    lock_handle = await _adquirir_lock_perfil_chiripas(profile_dir)
    try:
        async with async_playwright() as p:
            context = await _abrir_contexto_persistente_chiripas(
                p,
                profile_dir=profile_dir,
                headless=headless,
                seed_state=state_limpio,
            )
            page = context.pages[0] if context.pages else await context.new_page()

            try:
                # 1. Asegurar PDF listo si aún no existe
                ruta_pdf_usar = pdf_cv_path
                if not ruta_pdf_usar or not os.path.exists(ruta_pdf_usar):
                    try:
                        import Pruebas_aplicar_vacantes as pav
                        cv_dir = os.path.join(os.path.dirname(state_path), "cv_exportado")
                        os.makedirs(cv_dir, exist_ok=True)
                        ruta_pdf_usar = os.path.join(cv_dir, f"cv_chiripas_{pru._slug_seguro(uid)}.pdf")
                        await pav.exportar_cv_principal_app_pdf(
                            context,
                            perfil.get("cv_completo") or perfil,
                            ruta_pdf_usar,
                            reporte,
                            usuario_id=uid,
                        )
                        reporte["pdf_cv_generado"] = ruta_pdf_usar
                    except Exception as e:
                        reporte["errores"].append(f"Error generando PDF del currículum: {e}")

                # 2. Garantizar cuenta y sesión en Chiripas antes de abrir la oferta (evitando recarga doble si Fase 1 ya abrió la vacante)
                res_auth = await asegurar_cuenta_y_sesion_chiripas(
                    email=email_objetivo,
                    password=password_final,
                    headless=headless,
                    storage_state_path=state_path,
                    usuario_id=uid,
                    usuario_doc=usuario_doc,
                    puesto_objetivo=puesto_objetivo,
                    cv_id=cv_id,
                    pdf_cv_path=ruta_pdf_usar,
                    context_externo=context,
                    page_externa=page,
                    url_verificacion_sesion=url_objetivo,
                )
                reporte["auth"] = {
                    "registrada": res_auth.get("registrada"),
                    "ya_existia": res_auth.get("ya_existia"),
                    "cuenta_creada": res_auth.get("cuenta_creada"),
                    "correo_validado": res_auth.get("correo_validado"),
                    "correo_usado": res_auth.get("correo_usado"),
                    "perfil_plataforma_completo": res_auth.get("perfil_plataforma_completo"),
                    "reutilizo_estado_guardado": res_auth.get("reutilizo_estado_guardado"),
                    "sesion_activa": res_auth.get("sesion_activa"),
                    "sesion_reutilizada": res_auth.get("sesion_reutilizada"),
                }
                if not res_auth.get("sesion_activa"):
                    if res_auth.get("estado") in ("pendiente_validacion_correo", "cuenta_en_pausa", "cuenta_existente_requiere_clave"):
                        reporte["estado"] = res_auth["estado"]
                    if res_auth.get("errores"):
                        reporte["errores"].extend(res_auth["errores"])
                    elif res_auth.get("detalle"):
                        reporte["errores"].append(res_auth["detalle"])
                    return reporte

                # 3. Abrir ficha de la vacante (solo si Fase 1 no quedó ya sobre ella)
                resp_ch_vac = None
                if url_objetivo.rstrip("/") not in (page.url or "").rstrip("/"):
                    resp_ch_vac = await page.goto(url_objetivo, wait_until="domcontentloaded", timeout=35000)
                    await page.wait_for_timeout(1500)
                await pru._capturar(page, "chiripas_vacante_detalle.png", reporte)

                if resp_ch_vac is not None and getattr(resp_ch_vac, "status", None) in (404, 410):
                    reporte["imposible"] = True
                    reporte["no_existe"] = True
                    reporte["motivo_imposible"] = f"La vacante ya no existe en Chiripas (HTTP {resp_ch_vac.status})."
                    reporte["errores"].append(reporte["motivo_imposible"])
                    return reporte

                if "/empleo/" in url_objetivo.lower() and "/empleo/" not in (page.url or "").lower() and "/empleos" in (page.url or "").lower():
                    reporte["imposible"] = True
                    reporte["no_existe"] = True
                    reporte["motivo_imposible"] = "La vacante expiró o fue eliminada en Chiripas (redirigió al listado general)."
                    reporte["errores"].append(reporte["motivo_imposible"])
                    return reporte

                titulo_dom = ""
                try:
                    h1 = page.locator("h1").first
                    if await h1.count() > 0:
                        titulo_dom = (await h1.inner_text()).strip()
                        if titulo_dom and not reporte["titulo"]:
                            reporte["titulo"] = titulo_dom
                except Exception:
                    pass

                body_low = _norm(await page.locator("body").inner_text())
                en_pausa_vac, hasta_pausa_vac = _detectar_cuenta_en_pausa_chiripas(body_low)
                if en_pausa_vac:
                    reporte["estado"] = "cuenta_en_pausa"
                    reporte["errores"].append(
                        f"Chiripas pausó temporalmente esta cuenta hasta {hasta_pausa_vac}."
                        if hasta_pausa_vac
                        else "Chiripas pausó temporalmente esta cuenta por límite de actividad."
                    )
                    return reporte

                if any(
                    k in body_low
                    for k in (
                        "esta oferta ha expirado",
                        "oferta expirada",
                        "ya no esta disponible",
                        "empleo no encontrado",
                        "pagina no encontrada",
                        "oferta eliminada",
                        "vacante cerrada",
                    )
                ):
                    reporte["imposible"] = True
                    reporte["no_existe"] = True
                    reporte["motivo_imposible"] = "La vacante expiró o ya no está disponible en Chiripas."
                    reporte["errores"].append(reporte["motivo_imposible"])
                    return reporte

                if any(k in body_low for k in ("ya aplicaste a este empleo", "ya aplicaste", "ya te postulaste")):
                    reporte["ya_postulada"] = True
                    reporte["enviado"] = True
                    reporte["modo"] = "ya_postulada"
                    await _guardar_estado_sesion_chiripas(context, state_path)
                    return reporte

                # 4. Diferenciar vacantes con botón `Aplicar` vs vacantes con `Ver Contacto`
                contacto_info = await _detectar_contacto_directo_chiripas(page)
                if not contacto_info.get("hasBtnApply"):
                    canales = []
                    if contacto_info.get("mailtos"):
                        canales.append(f"email: {', '.join(contacto_info['mailtos'])}")
                    if contacto_info.get("whatsapps"):
                        canales.append(f"WhatsApp: {', '.join(contacto_info['whatsapps'])}")
                    if contacto_info.get("tels"):
                        canales.append(f"tel: {', '.join(contacto_info['tels'])}")
                    resumen_canal = f" ({'; '.join(canales)})" if canales else ""
                    reporte["contacto_directo"] = contacto_info
                    reporte["imposible"] = True
                    reporte["motivo_imposible"] = (
                        "Esta vacante en Chiripas no tiene formulario de postulación en el portal (usa 'Ver Contacto' directo con la empresa)"
                        + resumen_canal
                        + "."
                    )
                    reporte["errores"].append(reporte["motivo_imposible"])
                    return reporte

                # 5. Abrir modal `#cp-apply-modal`
                btn_apply = page.locator("button.btn-apply, a.btn-apply").first
                await btn_apply.scroll_into_view_if_needed()
                await btn_apply.click()
                await page.wait_for_timeout(1200)
                await pru._capturar(page, "chiripas_modal_aplicar.png", reporte)

                estado_modal = await _obtener_estado_modal_aplicar(page)
                if not estado_modal.get("abierto"):
                    # En sesión autenticada algunas ofertas pueden aplicar con un clic y redirigir
                    post_body = _norm(await page.locator("body").inner_text())
                    if any(k in post_body for k in ("tu solicitud fue enviada", "gracias por aplicar", "ya aplicaste", "aplicacion enviada")):
                        reporte["enviado"] = True
                        reporte["modo"] = "enviado"
                        await _guardar_estado_sesion_chiripas(context, state_path)
                        return reporte
                    reporte["errores"].append("No se abrió el modal `#cp-apply-modal` tras hacer clic en Aplicar.")
                    return reporte

                # Si muestra selector "Tengo una cuenta" / "No tengo cuenta", seleccionar cuenta existente
                if estado_modal.get("stepChoose") and estado_modal.get("btnGoAccount"):
                    await page.locator("#cp-apply-modal [data-cp-am-go='account']").first.click()
                    await page.wait_for_timeout(800)
                    estado_modal = await _obtener_estado_modal_aplicar(page)

                submit_locator = None
                inicio_modal = time.monotonic()

                if estado_modal.get("formAccount"):
                    await page.locator("#apply_email_existing").fill(email_objetivo)
                    await page.locator("#apply_pass_existing").fill(password_final)
                    submit_locator = page.locator("button#arsbtn2, button[form='cp-am-account-form']").first
                else:
                    # Variante de modal autenticado / confirmación directa dentro de #cp-apply-modal
                    msg_loc = page.locator("#cp-apply-modal textarea#apply_msg:visible")
                    if await msg_loc.count() > 0:
                        actual = (await msg_loc.first.input_value()).strip()
                        if not actual:
                            datos_msg = preparar_datos_registro_chiripas(
                                perfil, email_objetivo=email_objetivo, usuario_doc=usuario_doc, puesto_objetivo=puesto_objetivo or "", usar_ia_local=False
                            )
                            await msg_loc.first.fill(datos_msg["presentacion"])
                    cv_modal = page.locator("#cp-apply-modal input[type='file']#cv:visible")
                    if await cv_modal.count() > 0 and ruta_pdf_usar and os.path.exists(ruta_pdf_usar):
                        await cv_modal.first.set_input_files(ruta_pdf_usar)

                    cand_sub = page.locator("#cp-apply-modal button[type='submit']:visible, button[form='cp-am-account-form']:visible")
                    if await cand_sub.count() > 0:
                        submit_locator = cand_sub.first

                elapsed_m = time.monotonic() - inicio_modal
                if elapsed_m < 1.8:
                    await page.wait_for_timeout(int((1.8 - elapsed_m) * 1000))

                await pru._capturar(page, "chiripas_pre_envio.png", reporte)

                if not enviar:
                    reporte["enviado"] = False
                    reporte["modo"] = "pre_envio"
                    reporte["motivo_pausa"] = (
                        "Prueba controlada en Chiripas lista justo antes de enviar la postulación (enviar=False)."
                    )
                    return reporte

                if submit_locator is None or await submit_locator.count() == 0:
                    reporte["errores"].append("No se encontró el botón de envío dentro de `#cp-apply-modal`.")
                    return reporte

                await submit_locator.click()
                await page.wait_for_timeout(3200)
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception:
                    pass

                await pru._capturar(page, "chiripas_post_envio.png", reporte)

                resp_info = await page.evaluate(
                    """() => {
                        const bodyTxt = (document.body ? document.body.innerText : '').trim();
                        const errParts = [];
                        ['#err-existing-pass:not(.displayNone)', '.alert-danger', '.negative-feedback:not(.displayNone)', '.cp-ferr:not([hidden])'].forEach(sel => {
                            document.querySelectorAll(sel).forEach(el => {
                                const t = (el.innerText || '').trim();
                                if (t) errParts.push(t);
                            });
                        });
                        const modalOpen = !!document.querySelector('#cp-apply-modal.show');
                        return { bodyTxt: bodyTxt.slice(0, 1500), errTxt: errParts.join(' | '), modalOpen };
                    }"""
                )
                low_resp = _norm(resp_info.get("bodyTxt"))
                if resp_info.get("errTxt"):
                    reporte["errores"].append(resp_info["errTxt"])
                    return reporte

                en_pausa_post, hasta_pausa_post = _detectar_cuenta_en_pausa_chiripas(low_resp)
                if en_pausa_post:
                    reporte["estado"] = "cuenta_en_pausa"
                    reporte["errores"].append(
                        f"Chiripas pausó temporalmente esta cuenta hasta {hasta_pausa_post}."
                        if hasta_pausa_post
                        else "Chiripas pausó temporalmente esta cuenta por límite de actividad."
                    )
                    return reporte

                if (
                    any(k in low_resp for k in ("tu solicitud fue enviada", "gracias por aplicar", "aplicacion enviada", "ya aplicaste", "postulacion enviada", "exitosamente"))
                    or ("/aplicar" in (page.url or "").lower() and not resp_info.get("modalOpen"))
                    or not resp_info.get("modalOpen")
                ):
                    reporte["enviado"] = True
                    reporte["modo"] = "enviado"
                    reporte["url_confirmacion"] = page.url
                    await _guardar_estado_sesion_chiripas(context, state_path)
                    return reporte

                reporte["errores"].append("El modal de Chiripas permaneció abierto sin confirmación clara tras el envío.")
            except PlaywrightTimeoutError as e:
                reporte["errores"].append(f"Timeout automatizando Chiripas: {e}")
            except Exception as e:
                reporte["errores"].append(f"Error automatizando Chiripas: {e}")
            finally:
                if reporte.get("auth", {}).get("sesion_activa") or reporte.get("enviado"):
                    try:
                        await _guardar_estado_sesion_chiripas(context, state_path)
                    except Exception:
                        pass
                try:
                    await context.close()
                except Exception:
                    pass
    finally:
        _liberar_lock_perfil_chiripas(lock_handle)

    return reporte
