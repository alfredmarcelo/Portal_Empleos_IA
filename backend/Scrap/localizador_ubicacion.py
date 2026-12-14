#!/usr/bin/env python3
"""
Módulo de Geolocalización y Búsqueda de Ubicación Exacta con IA
===============================================================
Este módulo actúa como proceso independiente o post-proceso tras el scraping:
1. Utiliza la IA de Ollama para analizar la vacante, el nombre de la empresa,
   sucursales, plazas, avenidas y zonas industriales en República Dominicana.
2. Deduce la dirección física exacta o la zona/sector más preciso donde opera el negocio.
3. Consulta Google Maps para obtener coordenadas GPS exactas (latitud y longitud),
   permitiendo la visualización precisa en mapas y cálculo de distancia.
"""

import os
import sys
import re
import io
import csv
import json
import time
import uuid
import unicodedata
import subprocess
import argparse
from typing import List, Dict, Any, Optional, Tuple

GOOGLE_PLACES_API_KEY_DEFAULT = "AIzaSyB3u3ZLOtZCZsALXd5Hc8b3wzlTJz1e50w"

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
    print(f"{Colors.CYAN}📍 [INFO UBICACIÓN]{Colors.RESET} {msg}")


def log_success(msg: str):
    print(f"{Colors.GREEN}✔ [ÉXITO UBICACIÓN]{Colors.RESET} {msg}")


def log_warning(msg: str):
    print(f"{Colors.YELLOW}⚠ [ALERTA UBICACIÓN]{Colors.RESET} {msg}")


def log_error(msg: str):
    print(f"{Colors.RED}✖ [ERROR UBICACIÓN]{Colors.RESET} {msg}")


class LocalizadorUbicacionIA:
    """Identifica la dirección física exacta de un negocio con IA y obtiene sus coordenadas GPS."""

    def __init__(
        self,
        host: str = "http://localhost:11434",
        model: str = "maternion/ling-3.0-tiny:8b",
        searxng_url: Optional[str] = None,
        gmaps_url: Optional[str] = None,
        docker_container: str = "silly_sanderson",
        places_api_key: Optional[str] = None
    ):
        self.host = host.rstrip('/')
        self.model = model
        self.searxng_url = (searxng_url or os.getenv("SEARXNG_URL", "http://localhost:8080")).rstrip('/')
        self.gmaps_url = (gmaps_url or os.getenv("GOOGLE_MAPS_URL", "http://localhost:8085")).rstrip('/')
        self.docker_container = docker_container or os.getenv("GOOGLE_MAPS_CONTAINER", "silly_sanderson")
        self.places_api_key = (
            places_api_key
            or os.getenv("GOOGLE_PLACES_API_KEY")
            or os.getenv("GOOGLE_MAPS_API_KEY")
            or GOOGLE_PLACES_API_KEY_DEFAULT
        )
        self.places_api_agotada = False
        self.geo_cache: Dict[str, Tuple[Optional[float], Optional[float], str]] = {}
        self.empresa_cache: Dict[str, Dict[str, Any]] = {}
        self.contacto_places_cache: Dict[str, Dict[str, str]] = {}

    def _limpiar_json(self, raw_text: str) -> str:
        """Extrae el bloque JSON limpio descartando reflexiones <think>."""
        if not raw_text:
            return "{}"
        if "</think>" in raw_text:
            raw_text = raw_text.split("</think>")[-1].strip()
        else:
            raw_text = re.sub(r'<think>.*?</think>', '', raw_text, flags=re.DOTALL).strip()

        match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', raw_text, flags=re.DOTALL)
        if match:
            return match.group(1).strip()

        inicio = raw_text.find('{')
        fin = raw_text.rfind('}')
        if inicio != -1 and fin != -1 and fin > inicio:
            return raw_text[inicio:fin + 1].strip()

        return raw_text.strip()

    def buscar_searxng(self, query: str, max_results: int = 4) -> List[Dict[str, Any]]:
        """Consulta la API de SearXNG para extraer resultados web estructurados."""
        if not query or not query.strip():
            return []
        try:
            url = f"{self.searxng_url}/search"
            params = {
                "q": query.strip(),
                "format": "json",
                "language": "es"
            }
            res = requests.get(url, params=params, timeout=7)
            if res.status_code == 200:
                data = res.json()
                results = data.get("results", [])
                return results[:max_results]
        except Exception as e:
            log_warning(f"Error consultando SearXNG para '{query}': {e}")
        return []

    def buscar_info_empresa_web(self, empresa: str, ubicacion_gen: str = "") -> Tuple[str, str]:
        """
        Busca información de localización física del negocio.
        Prioridad 1: UbícaloRD (directorio comercial dominicano site:ubicalord.com).
        Prioridad 2: Si no aparece en UbícaloRD, busca en toda la web en República Dominicana.
        Retorna (texto_snippets, fuente_utilizada).
        """
        if not empresa or empresa.lower() in ["confidencial", "desconocido", "none", "", "anonima", "anónima"]:
            return "", "ninguna"

        # 1. Prioridad: UbícaloRD
        q_ubicalo = f"site:ubicalord.com {empresa}"
        resultados_ubicalo = self.buscar_searxng(q_ubicalo, max_results=3)

        if resultados_ubicalo:
            snippets = []
            for item in resultados_ubicalo:
                title = item.get("title", "")
                content = item.get("content", "")
                url = item.get("url", "")
                if content or title:
                    snippets.append(f"- UbícaloRD: {title} | {content} (URL: {url})")
            if snippets:
                log_info(f"Encontrada información en UbícaloRD para '{empresa}'.")
                return "\n".join(snippets), "ubicalord.com"

        # 2. Prioridad: Toda la web (República Dominicana)
        log_info(f"'{empresa}' no encontrada en UbícaloRD. Buscando en toda la web...")
        q_web = f'"{empresa}" direccion sucursal "Republica Dominicana"'
        if ubicacion_gen and ubicacion_gen.lower() not in ["república dominicana", "rd", "confidencial"]:
            q_web += f' "{ubicacion_gen}"'

        resultados_web = self.buscar_searxng(q_web, max_results=4)
        if resultados_web:
            snippets = []
            for item in resultados_web:
                title = item.get("title", "")
                content = item.get("content", "")
                url = item.get("url", "")
                if content or title:
                    snippets.append(f"- Web: {title} | {content} (URL: {url})")
            if snippets:
                return "\n".join(snippets), "web"

        return "", "ninguna"

    def _seleccionar_mejor_candidato(
        self,
        candidatos: List[Tuple[float, float, str, str, Optional[List[str]]]],
        nombre_negocio: Optional[str] = None
    ) -> Tuple[Optional[float], Optional[float], str]:
        """
        Evalúa candidatos (lat, lng, title, address, types) dentro de República Dominicana
        y retorna el de mejor coincidencia cuando se busca por nombre de negocio.
        """
        mejor: Optional[Tuple[float, float, float, str]] = None
        tipos_geo = {"locality", "administrative_area_level_1", "administrative_area_level_2", "country"}

        for lat_f, lng_f, title, address, types in candidatos:
            # Verificar límites geográficos aproximados de República Dominicana
            if not (17.3 <= lat_f <= 20.1 and -72.2 <= lng_f <= -68.1):
                continue

            if nombre_negocio:
                score = self._puntuar_coincidencia_lugar(nombre_negocio, title, types)
                if score < 0.7:
                    continue
            else:
                if types and set(types).issubset(tipos_geo | {"political"}):
                    continue
                score = 1.0

            display = f"{title} - {address}".strip(" -")
            if mejor is None or score > mejor[0]:
                mejor = (score, lat_f, lng_f, display)

        if mejor is not None:
            return mejor[1], mejor[2], mejor[3]
        return None, None, ""

    def _geocodificar_google_maps_api(
        self,
        query: str,
        nombre_negocio: Optional[str] = None,
        timeout: int = 30
    ) -> Tuple[Tuple[Optional[float], Optional[float], str], bool]:
        """
        Consulta la API REST de gosom/google-maps-scraper en localhost:8085 (contenedor silly_sanderson):
        - POST /api/v1/jobs (crea tarea de scraping)
        - GET /api/v1/jobs/{id} (espera hasta Status == 'ok')
        - GET /api/v1/jobs/{id}/download (descarga CSV de resultados)
        - DELETE /api/v1/jobs/{id} (elimina la tarea)
        Retorna ((lat, lon, display), api_disponible).
        """
        if not self.gmaps_url:
            return (None, None, ""), False

        clean_query = query.strip()
        payload = {
            "name": f"loc_{clean_query[:25]}",
            "keywords": [clean_query],
            "lang": "es",
            "zoom": 15,
            "lat": "18.4861",
            "lon": "-69.9312",
            "depth": 1,
            "fast_mode": False,
            "max_time": timeout
        }

        job_id = None
        try:
            url_jobs = f"{self.gmaps_url}/api/v1/jobs"
            res = requests.post(url_jobs, json=payload, timeout=7)
            if res.status_code != 201:
                log_warning(f"Error al crear job en silly_sanderson ({res.status_code}): {res.text}")
                return (None, None, ""), False

            data_job = res.json()
            job_id = data_job.get("id") or data_job.get("ID")
            if not job_id:
                return (None, None, ""), False

            # Esperar a que el job finalice (status == 'ok')
            t0 = time.time()
            job_exitoso = False
            while time.time() - t0 < timeout:
                time.sleep(0.7)
                try:
                    st_res = requests.get(f"{self.gmaps_url}/api/v1/jobs/{job_id}", timeout=5)
                    if st_res.status_code == 200:
                        st = st_res.json()
                        status = (st.get("Status") or st.get("status") or "").lower()
                        if status in ["ok", "completed", "done"]:
                            job_exitoso = True
                            break
                        elif status in ["error", "failed"]:
                            log_warning(f"Job {job_id} falló con estado: {status}")
                            break
                except Exception:
                    pass

            if not job_exitoso:
                return (None, None, ""), False

            # Descargar resultados en CSV y evaluar candidatos
            dl_res = requests.get(f"{self.gmaps_url}/api/v1/jobs/{job_id}/download", timeout=7)
            if dl_res.status_code == 200 and dl_res.content:
                texto_csv = dl_res.content.decode("utf-8", errors="replace")
                reader = csv.DictReader(io.StringIO(texto_csv))
                candidatos = []
                for row in reader:
                    lat = row.get("latitude")
                    lng = row.get("longitude") or row.get("longtitude")
                    if not lat or not lng:
                        continue
                    try:
                        candidatos.append((
                            float(lat),
                            float(lng),
                            (row.get("title") or "").strip(),
                            (row.get("address") or "").strip(),
                            None
                        ))
                    except (ValueError, TypeError):
                        continue
                return self._seleccionar_mejor_candidato(candidatos, nombre_negocio=nombre_negocio), True

            return (None, None, ""), True

        except Exception as e:
            log_warning(f"Error consultando silly_sanderson REST API en {self.gmaps_url} ({query}): {e}")
            return (None, None, ""), False

        finally:
            if job_id:
                try:
                    requests.delete(f"{self.gmaps_url}/api/v1/jobs/{job_id}", timeout=4)
                except Exception:
                    pass

    def _geocodificar_google_maps_docker(
        self,
        query: str,
        nombre_negocio: Optional[str] = None,
        timeout: int = 25
    ) -> Tuple[Optional[float], Optional[float], str]:
        """
        Ejecución directa por CLI Docker al contenedor gosom/google-maps-scraper ('silly_sanderson' o 'GoogleMaps').
        """
        for container in list(dict.fromkeys([self.docker_container, "silly_sanderson", "GoogleMaps"])):
            try:
                check = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", container],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=2)
                if check.stdout.decode().strip() != "true":
                    continue

                tmp_id = uuid.uuid4().hex[:8]
                in_file = f"/tmp/q_{tmp_id}.txt"
                out_file = f"/tmp/out_{tmp_id}.json"

                # Escribir consulta en el contenedor usando stdin para evitar problemas con comillas
                write_cmd = ["docker", "exec", "-i", container, "sh", "-c", f"cat > {in_file}"]
                subprocess.run(write_cmd, input=(query.strip() + "\n").encode("utf-8"), check=True, timeout=5)

                # Ejecutar google-maps-scraper con coordenadas base de República Dominicana
                scrape_cmd = [
                    "docker", "exec", container, "google-maps-scraper",
                    "-input", in_file,
                    "-c", "4",
                    "-pages-per-browser", "4",
                    "-depth", "1",
                    "-geo", "18.4861,-69.9312",
                    "-json",
                    "-results", out_file
                ]
                subprocess.run(scrape_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)

                read_cmd = ["docker", "exec", container, "cat", out_file]
                cat_res = subprocess.run(read_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)

                cleanup_cmd = ["docker", "exec", container, "rm", "-f", in_file, out_file]
                subprocess.run(cleanup_cmd, timeout=5)

                out_str = cat_res.stdout.decode("utf-8", errors="ignore").strip()
                if not out_str:
                    continue

                candidatos = []
                for line in out_str.split("\n"):
                    line = line.strip()
                    if line.startswith("{") and line.endswith("}"):
                        data = json.loads(line)
                        lat = data.get("latitude")
                        lng = data.get("longitude") or data.get("longtitude")
                        if lat is None or lng is None:
                            continue
                        candidatos.append((
                            float(lat),
                            float(lng),
                            (data.get("title") or "").strip(),
                            (data.get("address") or "").strip(),
                            data.get("categories") if isinstance(data.get("categories"), list) else None
                        ))
                res_sel = self._seleccionar_mejor_candidato(candidatos, nombre_negocio=nombre_negocio)
                if res_sel[0] is not None:
                    return res_sel
                return None, None, ""
            except Exception as e:
                log_warning(f"Error consultando GoogleMaps en Docker {container} ({query}): {e}")
                continue

        return None, None, ""

    @staticmethod
    def _normalizar_nombre_negocio(texto: str) -> Tuple[str, set]:
        """Normaliza nombres de empresas eliminando tildes, razones sociales, sufijos pegados y conectores."""
        limpio = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode("ascii").lower()
        limpio = re.sub(r"\s*&\s*", "", limpio)
        limpio = re.sub(r"\b(s\.?\s*a\.?|s\.?\s*r\.?\s*l\.?|c\.?\s*por\s*a\.?)\b", " ", limpio)
        pegados = (
            r"(abogados|comercial|consulting|consultores|servicios|soluciones|solutions|"
            r"importadora|reposteria|dominicana|hospitality|security|group|grupo|hotel|rd)"
        )
        limpio = re.sub(rf"([a-z0-9]{{4,}}){pegados}\b", r"\1 \2", limpio)
        limpio = re.sub(r"[^a-z0-9\s]", " ", limpio)
        stopwords = {
            "sa", "srl", "cxa", "inc", "corp", "llc", "ltd", "do", "rd",
            "dominicana", "republica", "de", "del", "la", "el", "los", "las",
            "y", "e", "en", "con", "para", "por"
        }
        tokens = [t for t in limpio.split() if t not in stopwords and len(t) > 1]
        return " ".join(tokens), set(tokens)

    @classmethod
    def _puntuar_coincidencia_lugar(
        cls,
        empresa: str,
        place_name: str,
        place_types: Optional[List[str]] = None
    ) -> float:
        """Evalúa si un resultado de Google Places/Maps corresponde realmente al negocio buscado."""
        tipos_geo = {
            "locality", "administrative_area_level_1", "administrative_area_level_2",
            "country", "postal_code", "sublocality", "neighborhood", "route"
        }
        if place_types and set(place_types).issubset(tipos_geo | {"political"}):
            return 0.0

        emp_norm, emp_tokens = cls._normalizar_nombre_negocio(empresa)
        plc_norm, plc_tokens = cls._normalizar_nombre_negocio(place_name)
        if not emp_tokens or not plc_tokens:
            return 0.0

        genericas = {
            "grupo", "group", "empresa", "comercial", "servicios", "soluciones",
            "solutions", "consulting", "consultores", "inversiones", "centro",
            "tienda", "plaza", "banco", "hotel", "restaurant", "restaurante",
            "industria", "industrial", "constructora", "tecnologia", "technology",
            "santo", "domingo", "santiago", "abogados", "legales", "hospitality",
            "solution", "importadora", "reposteria", "bpo"
        }
        emp_sig = emp_tokens - genericas
        if not emp_sig:
            return 0.0

        if emp_norm == plc_norm:
            return 1.0
        if emp_norm in plc_norm and len(emp_norm) >= 4:
            return 0.95

        inter = emp_tokens & plc_tokens
        inter_sig = inter - genericas
        if not inter_sig:
            plc_sig = plc_tokens - genericas
            for et in emp_sig:
                for pt in plc_sig:
                    if min(len(et), len(pt)) >= 4 and (et.startswith(pt) or pt.startswith(et)):
                        inter_sig.add(et)
                        inter.add(et)
            if not inter_sig:
                return 0.0

        ratio_emp = len(inter) / len(emp_tokens)
        ratio_sig = len(inter_sig) / len(emp_sig)
        if ratio_emp >= 0.7 or ratio_sig >= 0.8:
            return 0.5 + 0.4 * min(ratio_emp, ratio_sig)
        return 0.0

    def _buscar_places_api(
        self,
        query: str,
        nombre_negocio: Optional[str] = None,
        timeout: int = 10
    ) -> Tuple[Optional[float], Optional[float], str]:
        """
        Consulta Google Maps Places API (New) en 2 pasos para ahorrar cuota:
        1. `places:searchText` solicitando solo `places.id` (Text Search IDs Only).
        2. `GET /v1/places/{id}` para obtener coordenadas, dirección, tipos y nombre.
        """
        if not self.places_api_key or self.places_api_agotada or not query or not query.strip():
            return None, None, ""

        cache_id = f"places|{query.strip().lower()}|{(nombre_negocio or '').strip().lower()}"
        if cache_id in self.geo_cache:
            return self.geo_cache[cache_id]

        try:
            url_search = "https://places.googleapis.com/v1/places:searchText"
            headers_search = {
                "Content-Type": "application/json",
                "X-Goog-Api-Key": self.places_api_key,
                "X-Goog-FieldMask": "places.id"
            }
            payload = {
                "textQuery": query.strip(),
                "languageCode": "es",
                "regionCode": "DO",
                "pageSize": 3
            }
            res = requests.post(url_search, headers=headers_search, json=payload, timeout=timeout)
            if res.status_code in (429, 403):
                log_warning(f"Places API sin cuota/bloqueada ({res.status_code}). Se usará silly_sanderson en Docker para las búsquedas.")
                self.places_api_agotada = True
                return None, None, ""
            if res.status_code != 200:
                log_warning(f"Places API respondió {res.status_code} para '{query}': {res.text[:200]}")
                return None, None, ""

            candidatos = []
            for place_ref in res.json().get("places", []):
                place_id = place_ref.get("id")
                if not place_id:
                    continue

                det_res = requests.get(
                    f"https://places.googleapis.com/v1/places/{place_id}",
                    headers={
                        "X-Goog-Api-Key": self.places_api_key,
                        "X-Goog-FieldMask": "displayName,formattedAddress,location,types,nationalPhoneNumber,internationalPhoneNumber,websiteUri"
                    },
                    timeout=timeout
                )
                if det_res.status_code in (429, 403):
                    log_warning(f"Place Details sin cuota/bloqueada ({det_res.status_code}). Se usará silly_sanderson en Docker.")
                    self.places_api_agotada = True
                    break
                if det_res.status_code != 200:
                    continue

                place = det_res.json()
                loc = place.get("location") or {}
                lat = loc.get("latitude")
                lng = loc.get("longitude")
                if lat is None or lng is None:
                    continue

                title = ((place.get("displayName") or {}).get("text") or "").strip()
                address = (place.get("formattedAddress") or "").strip()
                types = place.get("types") or []
                phone_gp = (place.get("nationalPhoneNumber") or place.get("internationalPhoneNumber") or "").strip()
                web_gp = (place.get("websiteUri") or "").strip()
                if nombre_negocio and title and (phone_gp or web_gp) and self._puntuar_coincidencia_lugar(nombre_negocio, title, types) >= 0.7:
                    if not hasattr(self, "contacto_places_cache"):
                        self.contacto_places_cache = {}
                    self.contacto_places_cache[nombre_negocio.strip().lower()] = {
                        "telefono": phone_gp,
                        "website": web_gp
                    }
                candidatos.append((float(lat), float(lng), title, address, types))

                # Si ya encontramos una coincidencia exacta, evitar llamadas extra de Place Details
                if not nombre_negocio or self._puntuar_coincidencia_lugar(nombre_negocio, title, types) >= 0.9:
                    break

            resultado = self._seleccionar_mejor_candidato(candidatos, nombre_negocio=nombre_negocio)
            self.geo_cache[cache_id] = resultado
            return resultado

        except Exception as e:
            log_warning(f"Error consultando Google Places API para '{query}': {e}")

        self.geo_cache[cache_id] = (None, None, "")
        return None, None, ""

    def _geocodificar_google_api(self, query: str, api_key: str) -> Tuple[Optional[float], Optional[float], str]:
        """Consulta la API oficial de Google Maps Geocoding si está habilitada."""
        try:
            url = "https://maps.googleapis.com/maps/api/geocode/json"
            params = {
                "address": query,
                "key": api_key,
                "components": "country:DO"
            }
            res = requests.get(url, params=params, timeout=7)
            if res.status_code == 200:
                data = res.json()
                results = data.get("results", [])
                if results:
                    loc = results[0]["geometry"]["location"]
                    lat = float(loc["lat"])
                    lng = float(loc["lng"])
                    formatted = results[0].get("formatted_address", "")
                    return lat, lng, formatted
        except Exception as e:
            log_warning(f"Error en Google Geocoding API: {e}")
        return None, None, ""

    def geocodificar(
        self,
        query: str,
        nombre_negocio: Optional[str] = None
    ) -> Tuple[Optional[float], Optional[float], str]:
        """
        Obtiene latitud y longitud de Google Maps con caché en memoria.
        Prioridad 1: Google Maps Places API (New) si tiene cuota disponible.
        Prioridad 2: Contenedor Docker silly_sanderson (API REST en localhost:8085 o CLI docker exec).
        Prioridad 3: Google Maps Geocoding API (solo para direcciones sin nombre_negocio).
        """
        if not query or not query.strip():
            return None, None, ""

        cache_id = f"geo|{query.strip().lower()}|{(nombre_negocio or '').strip().lower()}"
        if cache_id in self.geo_cache:
            return self.geo_cache[cache_id]

        lat, lon, display = None, None, ""

        # 1. Google Maps Places API (New)
        if self.places_api_key and not self.places_api_agotada:
            lat, lon, display = self._buscar_places_api(query, nombre_negocio=nombre_negocio)

        # 2. Contenedor Docker silly_sanderson (API REST localhost:8085 o fallback Docker CLI)
        if lat is None:
            (lat, lon, display), api_ok = self._geocodificar_google_maps_api(query, nombre_negocio=nombre_negocio)
            if lat is None and not api_ok:
                lat, lon, display = self._geocodificar_google_maps_docker(query, nombre_negocio=nombre_negocio)

        # 3. Google Geocoding API (solo para direcciones exactas)
        if lat is None and not nombre_negocio and self.places_api_key:
            lat, lon, display = self._geocodificar_google_api(query, self.places_api_key)

        if lat is not None and lon is not None:
            self.geo_cache[cache_id] = (lat, lon, display)
            return lat, lon, display

        self.geo_cache[cache_id] = (None, None, "")
        return None, None, ""

    @staticmethod
    def _es_empresa_sin_nombre_o_confidencial(empresa: str, puesto: str = "") -> bool:
        """Determina si la empresa no tiene nombre real o es confidencial para omitir búsquedas."""
        emp_clean = (empresa or "").lower().strip()
        if not emp_clean or len(emp_clean) < 3:
            return True

        palabras_confidenciales = [
            "confidencial", "anonim", "anónim", "importante empresa", "empresa lider",
            "empresa líder", "reconocida empresa", "prestigiosa empresa",
            "desconocido", "desconocida", "none", "null", "no especificada", "no especificado",
            "sin especificar", "sin nombre", "no disponible", "ninguna", "ninguno",
            "proveedor publico", "proveedor público", "privado", "privada",
            "vacantes", "vacante", "empleo", "oferta", "reclutamiento",
            "empresa", "ministerio de trabajo (empléate ya)", "ministerio de trabajo (empleate ya)"
        ]
        exactos_invalidos = {"n/a", "na", "info", "rd", "s/n", "confidencial"}
        terminos_cargo = [
            "camarero", "chofer", "choferes", "vendedor", "vendedores", "cajero", "cajeros",
            "asistente", "secretaria", "mantenimiento", "auxiliar", "contable", "conserje",
            "operador", "operadores", "asesor", "asesores", "almacen", "almacén", "seguridad",
            "oficial", "tecnico", "técnico", "gerente", "supervisor", "analista", "recepcionista",
            "abogado", "ingeniero", "diseñador", "ejecutivo", "encargada", "encargado",
            "facturador", "gestor", "manicurista", "mercaderista", "optometra", "optómetra",
            "repostero", "cocinero", "mensajero"
        ]

        puesto_limpio = (puesto or "").lower().replace("puesto para", "").replace("vacante de", "").strip()
        es_cargo = emp_clean in terminos_cargo or (len(emp_clean) > 3 and emp_clean == puesto_limpio)

        return (
            emp_clean in exactos_invalidos
            or any(p in emp_clean for p in palabras_confidenciales)
            or es_cargo
        )

    def _asignar_sin_ubicacion(self, vacante: Dict[str, Any], cache_key: Optional[str] = None) -> Dict[str, Any]:
        """Marca la vacante sin coordenadas sin inventar datos geográficos."""
        vacante["latitud"] = None
        vacante["longitud"] = None
        vacante["ubicacion_exacta"] = False
        vacante["info_ubicacion"] = "No se encontraron coordenadas del sitio"
        if cache_key:
            self.empresa_cache[cache_key] = {
                "latitud": None,
                "longitud": None,
                "ubicacion_exacta": False,
                "info_ubicacion": "No se encontraron coordenadas del sitio",
                "sector": ""
            }
        return vacante

    def buscar_ubicacion_negocio(self, vacante: Dict[str, Any], timeout: int = 40) -> Dict[str, Any]:
        """
        Busca la ubicación física exacta del negocio:
        1. Si el negocio no tiene nombre o es confidencial, omite Places API y demás búsquedas.
        2. Consulta Google Maps Places API usando el nombre del negocio y su zona.
        3. Si no se confirma por nombre, analiza la oferta y web (UbícaloRD/SearXNG + IA) y geocodifica.
        """
        empresa = (vacante.get("empresa") or vacante.get("Nombre_Empresa") or "Confidencial").strip()
        puesto = (vacante.get("puesto") or vacante.get("Puesto") or "Puesto de empleo").strip()
        ubicacion_gen = (vacante.get("ubicacion") or vacante.get("Ubicacion") or vacante.get("ciudad") or "República Dominicana").strip()
        modalidad_txt = str(vacante.get("modalidad") or "").strip().lower()
        pais_txt = str(vacante.get("pais") or "").strip().lower()

        # Clave para memoización por empresa y zona
        cache_key = f"{empresa.lower()}|{ubicacion_gen.lower()}"

        # Vacantes remotas internacionales no tienen sucursal física en RD para geocodificar en Google Maps
        es_remota_intl = (
            ("remoto" in modalidad_txt or "remoto" in ubicacion_gen.lower() or "remote" in ubicacion_gen.lower())
            and pais_txt not in ("república dominicana", "republica dominicana", "rd", "do", "")
        ) or any(
            k in ubicacion_gen.lower()
            for k in ("worldwide", "latam", "anywhere", "ee. uu", "usa", "americas", "global", "remoto")
        ) and not any(
            rd_city in ubicacion_gen.lower()
            for rd_city in ("santo domingo", "santiago", "punta cana", "bávaro", "la romana", "puerto plata", "san cristóbal")
        )
        if es_remota_intl:
            return self._asignar_sin_ubicacion(vacante, cache_key)
        if cache_key in self.empresa_cache:
            cached = self.empresa_cache[cache_key]
            vacante["latitud"] = cached["latitud"]
            vacante["longitud"] = cached["longitud"]
            vacante["ubicacion_exacta"] = cached["ubicacion_exacta"]
            vacante["info_ubicacion"] = cached["info_ubicacion"]
            if cached.get("sector"):
                vacante["sector"] = cached["sector"]
            if cached.get("website_empresa") and not vacante.get("website_empresa"):
                vacante["website_empresa"] = cached["website_empresa"]
            if cached.get("telefono") and str(vacante.get("telefono") or "").lower() in ("", "sin teléfono", "sin telefono", "no especificado"):
                vacante["telefono"] = cached["telefono"]
                vacante["formato_telefono"] = cached["telefono"]
            return vacante

        # Si el negocio no tiene nombre o es confidencial, saltarse Places API y demás pasos
        if self._es_empresa_sin_nombre_o_confidencial(empresa, puesto):
            log_info(f"Empresa confidencial o sin nombre ('{empresa}'). Saltando Places API y búsqueda.")
            return self._asignar_sin_ubicacion(vacante, cache_key)

        # Paso 1: Búsqueda directa por nombre en Google Maps (Places API + silly_sanderson en Docker)
        zonas_genericas = {"república dominicana", "republica dominicana", "rd", "cualquier ciudad", "todas", "confidencial"}
        queries_negocio = []
        if ubicacion_gen and ubicacion_gen.lower() not in zonas_genericas:
            queries_negocio.append(f"{empresa}, {ubicacion_gen}, República Dominicana")
        queries_negocio.append(f"{empresa}, República Dominicana")

        for q_negocio in queries_negocio:
            lat_p, lon_p, display_p = self.geocodificar(q_negocio, nombre_negocio=empresa)
            if lat_p is not None and lon_p is not None:
                vacante["latitud"] = lat_p
                vacante["longitud"] = lon_p
                vacante["ubicacion_exacta"] = True
                vacante["info_ubicacion"] = display_p or empresa
                c_places = self.contacto_places_cache.get(empresa.strip().lower(), {})
                if c_places.get("website") and not vacante.get("website_empresa"):
                    vacante["website_empresa"] = c_places["website"]
                if c_places.get("telefono") and str(vacante.get("telefono") or "").lower() in ("", "sin teléfono", "sin telefono", "no especificado"):
                    vacante["telefono"] = c_places["telefono"]
                    vacante["formato_telefono"] = c_places["telefono"]
                self.empresa_cache[cache_key] = {
                    "latitud": lat_p,
                    "longitud": lon_p,
                    "ubicacion_exacta": True,
                    "info_ubicacion": vacante["info_ubicacion"],
                    "sector": vacante.get("sector", ""),
                    "website_empresa": vacante.get("website_empresa", ""),
                    "telefono": vacante.get("telefono", "")
                }
                log_success(f"Ubicación en Google Maps encontrada para '{empresa}': {vacante['info_ubicacion']} (GPS: {lat_p:.4f}, {lon_p:.4f})")
                return vacante

        detalles = vacante.get("detalles", {})
        texto_vacante = (
            vacante.get("descripcion")
            or vacante.get("Descripcion")
            or detalles.get("descripcion_completa")
            or vacante.get("resumen_corto")
            or ""
        )

        # Paso 2: Búsqueda en SearXNG: Prioridad 1 UbícaloRD, Prioridad 2 Toda la web
        web_snippets, fuente = self.buscar_info_empresa_web(empresa, ubicacion_gen)

        prompt = (
            "Eres un experto en geolocalización, urbanismo y empresas en República Dominicana.\n"
            "Tu objetivo es determinar si existe una UBICACIÓN FÍSICA EXACTA Y REAL del negocio o sucursal de trabajo.\n\n"
            f"- Empresa: {empresa}\n"
            f"- Puesto: {puesto}\n"
            f"- Ubicación general mencionada: {ubicacion_gen}\n"
            f"- Contenido de la oferta laboral:\n'''\n{texto_vacante[:1800]}\n'''\n\n"
            f"- Información web encontrada (Fuente: {fuente}):\n'''\n{web_snippets[:1800] if web_snippets else 'No se encontraron resultados web específicos.'}\n'''\n\n"
            "Instrucciones:\n"
            "1. NO INVENTES DIRECCIONES NI COORDENADAS.\n"
            "2. Para considerar que hay una ubicación exacta (ubicacion_exacta_encontrada: true), debe existir o deducirse una calle, "
            "avenida, plaza comercial (ej: BlueMall, Ágora, Sambil, Galería 360), parque industrial, zona franca o local/sucursal verificable en República Dominicana.\n"
            "3. Si solo se conoce el país o la provincia/ciudad de manera genérica ('Santo Domingo', 'Santiago') sin calle ni local ni sector exacto, "
            "marca 'ubicacion_exacta_encontrada': false.\n\n"
            "Responde ÚNICAMENTE con un JSON válido con este formato:\n"
            "{\n"
            '  "ubicacion_exacta_encontrada": true,\n'
            '  "direccion_exacta": "Calle, avenida, plaza, sector y ciudad (solo si es true)",\n'
            '  "sector": "Nombre del sector o barrio (ej: Piantini, Bella Vista, Naco)",\n'
            '  "ciudad": "Municipio o ciudad",\n'
            '  "provincia": "Provincia",\n'
            '  "referencia": "Punto de referencia si existe"\n'
            "}"
        )

        url = f"{self.host}/api/generate"
        payload = {
            "model": self.model,
            "prompt": prompt,
            "format": "json",
            "stream": False,
            "think": False,
            "options": {"temperature": 0.1}
        }

        try:
            res = requests.post(url, json=payload, timeout=timeout)
            res.raise_for_status()
            res_data = res.json()
            raw = res_data.get("response") or res_data.get("thinking") or ""
            data_loc = json.loads(self._limpiar_json(raw))

            encontrada = bool(data_loc.get("ubicacion_exacta_encontrada"))
            dir_exacta = (data_loc.get("direccion_exacta") or "").strip()
            sector = (data_loc.get("sector") or "").strip()
            ciudad = (data_loc.get("ciudad") or "").strip()

            # Palabras clave de calles/lugares físicos que ratifican una ubicación exacta
            terminos_viales = ["av", "avenida", "calle", "plaza", "mall", "esq", "esquina", "km", "carretera", "autopista", "parque industrial", "zona franca"]
            tiene_calle_o_plaza = any(t in dir_exacta.lower() for t in terminos_viales)

            if not (encontrada or tiene_calle_o_plaza) or not dir_exacta or dir_exacta.lower() in ["desconocido", "desconocida", "no especificado", "none", "null"]:
                log_info(f"No se encontró ubicación física exacta para '{empresa}'.")
                return self._asignar_sin_ubicacion(vacante, cache_key)

            # Geocodificar en Google Maps
            lat, lon, display = None, None, ""

            # Intento 1: Nombre de empresa + dirección/sucursal
            if empresa and empresa.lower() not in ["confidencial", "empresa", "desconocido"]:
                query_1 = f"{empresa} {dir_exacta}".strip()
                lat, lon, display = self.geocodificar(query_1)

            # Intento 2: Solo dirección exacta en República Dominicana
            if lat is None and dir_exacta:
                query_2 = f"{dir_exacta}, República Dominicana"
                lat, lon, display = self.geocodificar(query_2)

            # Intento 3: Nombre de empresa y ciudad en República Dominicana
            if lat is None and empresa and empresa.lower() not in ["confidencial", "empresa", "desconocido"]:
                query_3 = f"{empresa}, {ciudad or 'Santo Domingo'}, República Dominicana"
                lat, lon, display = self.geocodificar(query_3)

            if lat is not None and lon is not None:
                vacante["latitud"] = lat
                vacante["longitud"] = lon
                vacante["ubicacion_exacta"] = True
                vacante["info_ubicacion"] = display or dir_exacta
                if sector and sector.lower() not in ["desconocido", "none"]:
                    vacante["sector"] = sector
                log_success(f"Ubicación en Google Maps encontrada para '{empresa}': {display or dir_exacta} (GPS: {lat:.4f}, {lon:.4f})")
            else:
                log_warning(f"No se encontraron coordenadas en Google Maps para '{empresa}' ({dir_exacta}). Sin mapa.")
                return self._asignar_sin_ubicacion(vacante, cache_key)

            self.empresa_cache[cache_key] = {
                "latitud": vacante.get("latitud"),
                "longitud": vacante.get("longitud"),
                "ubicacion_exacta": vacante.get("ubicacion_exacta", False),
                "info_ubicacion": vacante.get("info_ubicacion", "No se encontraron coordenadas del sitio"),
                "sector": vacante.get("sector", "")
            }
            return vacante

        except Exception as e:
            log_warning(f"Fallo en la resolución de ubicación para '{empresa}': {e}")
            return self._asignar_sin_ubicacion(vacante, cache_key)

    def localizar_lote(
        self,
        vacantes: List[Dict[str, Any]],
        max_items: Optional[int] = None,
        archivo_salida: Optional[str] = None,
        datos_archivo: Optional[Dict[str, Any]] = None,
        intervalo_guardado: int = 10
    ) -> List[Dict[str, Any]]:
        """Procesa la ubicación exacta de un lote de vacantes con guardado incremental."""
        total = len(vacantes) if max_items is None else min(len(vacantes), max_items)
        if total == 0:
            return vacantes

        print(f"\n{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
        print(f"{Colors.BOLD}{Colors.CYAN}  📍 GEOLOCALIZACIÓN Y BÚSQUEDA DE UBICACIÓN EXACTA DE NEGOCIOS     {Colors.RESET}")
        print(f"{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
        log_info(f"Localizando dirección exacta y coordenadas para {Colors.BOLD}{total}{Colors.RESET} negocios...")

        t_inicio = time.time()
        exactas_count = 0
        sin_coords_count = 0

        for idx, vacante in enumerate(vacantes[:total], start=1):
            empresa = vacante.get("empresa") or "Empresa"
            ub_previa = vacante.get("ubicacion") or "RD"
            print(f"  [{idx}/{total}] Localizando negocio: {Colors.BOLD}{empresa[:35]}{Colors.RESET} ({ub_previa})...")

            self.buscar_ubicacion_negocio(vacante)
            lat = vacante.get("latitud")
            lon = vacante.get("longitud")
            sector = vacante.get("sector") or vacante.get("ubicacion", "")

            if lat is not None and lon is not None and vacante.get("ubicacion_exacta"):
                exactas_count += 1
                coords_str = f"(GPS: {lat:.4f}, {lon:.4f})"
                print(f"       ✔ Ubicación: {Colors.GREEN}{sector}{Colors.RESET} {coords_str}")
            else:
                sin_coords_count += 1
                print(f"       ✖ Ubicación: {Colors.YELLOW}Sin coordenadas exactas del sitio{Colors.RESET}")

            # Guardado incremental periódico
            if archivo_salida and (idx % intervalo_guardado == 0 or idx == total):
                try:
                    self._guardar_archivo(archivo_salida, vacantes, datos_archivo)
                    log_info(f"Progreso guardado ({idx}/{total} vacantes) en {archivo_salida}")
                except Exception as e:
                    log_warning(f"Error al guardar progreso intermedio: {e}")

            time.sleep(0.1)

        t_total = time.time() - t_inicio
        print(f"{Colors.BOLD}{Colors.GREEN}-------------------------------------------------------------------{Colors.RESET}")
        log_success(f"Geolocalización completada: {exactas_count} exactas en Google Maps, {sin_coords_count} sin coordenadas ({t_total:.1f}s)")
        print(f"{Colors.BOLD}{Colors.GREEN}==================================================================={Colors.RESET}\n")

        return vacantes

    def _guardar_archivo(self, ruta: str, vacantes: List[Dict[str, Any]], datos_archivo: Optional[Dict[str, Any]] = None):
        """Guarda los datos en disco preservando metadata."""
        if isinstance(datos_archivo, dict) and "vacantes" in datos_archivo:
            datos_archivo["vacantes"] = vacantes
            datos_archivo["metadata"] = datos_archivo.get("metadata", {})
            datos_archivo["metadata"]["geolocalizado_con_ia"] = True
            datos_archivo["metadata"]["fecha_geolocalizacion"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            datos_archivo["metadata"]["coordenadas_exactas_encontradas"] = sum(1 for v in vacantes if v.get("ubicacion_exacta"))
            datos_archivo["metadata"]["sin_coordenadas"] = sum(1 for v in vacantes if not v.get("ubicacion_exacta"))
            a_guardar = datos_archivo
        else:
            a_guardar = vacantes

        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(a_guardar, f, ensure_ascii=False, indent=2)


ARCHIVOS_POR_DEFECTO = [
    "backend/Scrap/vacantes_aldaba.json",
    "backend/Scrap/vacantes_computrabajo.json",
    "backend/Scrap/vacantes_chiripas.json",
    "backend/Scrap/vacantes_tuempleord.json",
    "backend/Scrap/vacantes_empleateya.json",
    "backend/Scrap/vacantes_trabajosdiarios.json",
    "backend/Scrap/vacantes_buscojobs.json",
    "backend/Scrap/vacantes_vacantesrd.json",
    "backend/Scrap/vacantes_corotos.json",
    "backend/Scrap/vacantes_remotejobslat.json",
    "backend/Scrap/vacantes_remotejobify.json",
    "backend/Scrap/vacantes_weremoto.json",
    "backend/Scrap/vacantes_remotos_web.json",
    "backend/Scrap/vacantes_remotos_api.json",
]


def main():
    parser = argparse.ArgumentParser(description="Proceso independiente de búsqueda de ubicación exacta y geocodificación con IA")
    parser.add_argument("archivos", nargs="*", default=[], help="Ruta(s) a los archivos JSON de vacantes (por defecto todos los extraídos)")
    parser.add_argument("-o", "--output", type=str, default=None, help="Ruta de salida (solo si se procesa 1 archivo)")
    parser.add_argument("-m", "--model", type=str, default="maternion/ling-3.0-tiny:8b", help="Modelo de Ollama")
    parser.add_argument("--host", type=str, default="http://localhost:11434", help="Host de Ollama")
    parser.add_argument("--searxng", type=str, default=None, help="Host de SearXNG (por defecto http://localhost:8080)")
    parser.add_argument("--gmaps-url", type=str, default=None, help="URL de la API de Google Maps Scraper (por defecto http://localhost:8085)")
    parser.add_argument("--gmaps-container", type=str, default="silly_sanderson", help="Nombre del contenedor Docker de Google Maps (por defecto silly_sanderson)")
    parser.add_argument("--places-api-key", type=str, default=None, help="API Key de Google Maps Places API")
    parser.add_argument("-l", "--limite", type=int, default=20000, help="Límite de vacantes a geolocalizar por archivo")
    args = parser.parse_args()

    rutas = args.archivos if args.archivos else ARCHIVOS_POR_DEFECTO

    rutas_validas = []
    for r in rutas:
        if os.path.exists(r):
            rutas_validas.append(r)
        else:
            log_warning(f"Archivo no encontrado: {r}")

    if not rutas_validas:
        log_error("No se encontraron archivos válidos para procesar.")
        sys.exit(1)

    log_info(f"Iniciando geolocalización con Google Maps para {len(rutas_validas)} archivo(s)...")

    localizador = LocalizadorUbicacionIA(
        host=args.host,
        model=args.model,
        searxng_url=args.searxng,
        gmaps_url=args.gmaps_url,
        docker_container=args.gmaps_container,
        places_api_key=args.places_api_key
    )

    resumen_global = []

    for idx_f, archivo in enumerate(rutas_validas, start=1):
        print(f"\n{Colors.HEADER}{Colors.BOLD}>>> [{idx_f}/{len(rutas_validas)}] PROCESANDO ARCHIVO: {archivo}{Colors.RESET}")
        try:
            with open(archivo, "r", encoding="utf-8") as f:
                data = json.load(f)

            vacantes = data.get("vacantes", data if isinstance(data, list) else [])
            salida = args.output if (args.output and len(rutas_validas) == 1) else archivo

            localizadas = localizador.localizar_lote(
                vacantes=vacantes,
                max_items=args.limite,
                archivo_salida=salida,
                datos_archivo=data if isinstance(data, dict) else None,
                intervalo_guardado=10
            )

            # Guardado final garantizado
            localizador._guardar_archivo(salida, localizadas, data if isinstance(data, dict) else None)
            log_success(f"Archivo geolocalizado guardado exitosamente en: {salida}")

            total_v = len(localizadas)
            exactas = sum(1 for v in localizadas if v.get("ubicacion_exacta"))
            sin_coords = total_v - exactas
            resumen_global.append({
                "archivo": archivo,
                "total": total_v,
                "exactas": exactas,
                "sin_coords": sin_coords
            })

        except Exception as e:
            log_error(f"Error procesando {archivo}: {e}")

    # Tabla resumen final
    print(f"\n{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}  📊 RESUMEN FINAL DE GEOLOCALIZACIÓN EN GOOGLE MAPS                {Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}==================================================================={Colors.RESET}")
    total_gral = sum(r["total"] for r in resumen_global)
    exactas_gral = sum(r["exactas"] for r in resumen_global)
    sin_coords_gral = sum(r["sin_coords"] for r in resumen_global)

    for r in resumen_global:
        nombre_base = os.path.basename(r["archivo"])
        print(f"  • {Colors.BOLD}{nombre_base:<30}{Colors.RESET}: {r['total']} vacantes | {Colors.GREEN}{r['exactas']} en Google Maps{Colors.RESET} | {Colors.YELLOW}{r['sin_coords']} sin coords{Colors.RESET}")

    print(f"{Colors.BOLD}{Colors.GREEN}-------------------------------------------------------------------{Colors.RESET}")
    print(f"  TOTAL GLOBAL: {total_gral} vacantes | {Colors.GREEN}{exactas_gral} con GPS en Google Maps{Colors.RESET} | {Colors.YELLOW}{sin_coords_gral} sin coordenadas{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.GREEN}==================================================================={Colors.RESET}\n")


if __name__ == "__main__":
    main()
