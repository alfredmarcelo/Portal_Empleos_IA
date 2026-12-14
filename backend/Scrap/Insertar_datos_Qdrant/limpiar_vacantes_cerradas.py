#!/usr/bin/env python3
"""
Verificación diaria y eliminación automática de vacantes cerradas/inexistentes.

Funcionalidades:
1. Elimina de Qdrant (`vacantes_prueba`) y de los catálogos JSON (`backend/Scrap/vacantes_*.json`)
   toda vacante confirmada como cerrada, expirada, eliminada o 404/410 en su portal origen.
2. Mantiene registro histórico en MongoDB (`Postulaciones_App.Vacantes_Inexistentes` y
   `Postulaciones_App.Limpieza_Diaria_Logs`) para impedir re-indexación accidental y auditar
   cuándo se ejecutó la verificación diaria a primera hora (06:00 AM).
3. Ejecutable directamente desde línea de comandos / crontab o invocado por el scheduler
   diario integrado en `uvicorn_server.py`.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import glob
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

CURRENT_DIR = os.path.abspath(os.path.dirname(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

BASE_BACKEND_DIR = os.path.abspath(os.path.join(CURRENT_DIR, "..", ".."))
SCRAP_DIR = os.path.join(BASE_BACKEND_DIR, "Scrap")
ROOT_DIR = os.path.abspath(os.path.join(BASE_BACKEND_DIR, ".."))
LOGS_DIR = os.path.join(ROOT_DIR, "logs")
LOCK_FILE_PATH = "/tmp/autoempleo_limpieza_vacantes.lock"
LOG_FILE_PATH = os.path.join(LOGS_DIR, "limpieza_vacantes_diaria.log")

QDRANT_HOST = os.getenv("QDRANT_HOST", "localhost")
QDRANT_PORT = int(os.getenv("QDRANT_PORT", "6333"))
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "vacantes_prueba")
LIMPIEZA_LOGS_COLLECTION = "Limpieza_Diaria_Logs"
HORA_DIARIA = 6
MINUTO_DIARIO = 0

from postulaciones_db import (  # noqa: E402
    _normalizar_url,
    db_listar_mapa_vacantes_inexistentes,
    detectar_plataforma_url,
    extraer_id_numerico_vacante,
    get_inexistentes_collection,
    get_postulaciones_db,
    resolver_nombre_portal_vacante,
    resolver_vacante_key,
)


def _rutas_json_catalogos() -> List[str]:
    candidatos = [
        os.path.join(SCRAP_DIR, "vacantes_aldaba.json"),
        os.path.join(SCRAP_DIR, "vacantes_chiripas.json"),
        os.path.join(SCRAP_DIR, "vacantes_computrabajo.json"),
        os.path.join(SCRAP_DIR, "vacantes_empleateya.json"),
        os.path.join(SCRAP_DIR, "vacantes_trabajosdiarios.json"),
        os.path.join(SCRAP_DIR, "vacantes_tuempleord.json"),
    ]
    for extra in sorted(glob.glob(os.path.join(SCRAP_DIR, "vacantes_*.json"))):
        if extra not in candidatos:
            candidatos.append(extra)
    return [r for r in candidatos if os.path.isfile(r)]


def _extraer_claves_descriptor(
    id_oferta: Any = None,
    url_oferta: str = "",
    url_postular: str = "",
    puesto: str = "",
    empresa: str = "",
    nombre_portal: str = "",
) -> Set[str]:
    """Construye el conjunto completo de claves normalizadas de una vacante sin colisión entre portales."""
    claves: Set[str] = set()
    url_obj = str(url_oferta or url_postular or "").strip()
    portal_nom = resolver_nombre_portal_vacante(url_obj, url_postular, nombre_portal)
    plat = detectar_plataforma_url(url_obj, url_postular, portal_nom)
    id_norm = extraer_id_numerico_vacante(
        id_oferta=id_oferta, url_oferta=url_obj, url_postular=url_postular
    )
    vkey = resolver_vacante_key(
        id_oferta=id_norm or id_oferta,
        url_oferta=url_obj,
        url_postular=url_postular,
        puesto=puesto,
        empresa=empresa,
        nombre_portal=portal_nom,
    )
    if vkey:
        claves.add(vkey)
    if id_norm:
        if plat in ("empleateya", "chiripas", "computrabajo", "aldaba", "tuempleord"):
            claves.add(f"{plat}:id:{id_norm}")
        else:
            claves.add(f"id:{id_norm}")
    url_n = _normalizar_url(url_obj).lower()
    if url_n:
        claves.add(f"url:{url_n}")
    return claves


def _claves_desde_payload(item: Dict[str, Any], point_id: Any = None) -> Set[str]:
    p = item.get("payload") if isinstance(item.get("payload"), dict) else item
    return _extraer_claves_descriptor(
        id_oferta=p.get("id_oferta_portal") or p.get("id_oferta") or item.get("id") or point_id,
        url_oferta=p.get("url_oferta") or p.get("URL") or p.get("url") or item.get("url_oferta") or "",
        url_postular=p.get("url_postular") or item.get("url_postular") or "",
        puesto=p.get("Puesto") or p.get("puesto") or item.get("puesto") or "",
        empresa=p.get("Nombre_Empresa") or p.get("empresa") or item.get("empresa") or "",
        nombre_portal=p.get("portal") or item.get("portal") or "",
    )


def eliminar_vacantes_de_qdrant(
    claves_objetivo: Set[str],
    collection_name: str = QDRANT_COLLECTION,
    qdrant_host: str = QDRANT_HOST,
    qdrant_port: int = QDRANT_PORT,
) -> int:
    """Elimina de Qdrant todos los puntos cuyas claves coincidan con `claves_objetivo`."""
    if not claves_objetivo:
        return 0
    try:
        from qdrant_client import QdrantClient
        from qdrant_client.models import PointIdsList

        cliente = QdrantClient(host=qdrant_host, port=qdrant_port, timeout=12)
        if not cliente.collection_exists(collection_name):
            return 0

        ids_borrar: List[Any] = []
        offset = None
        while True:
            pts, next_offset = cliente.scroll(
                collection_name=collection_name,
                offset=offset,
                limit=500,
                with_payload=True,
                with_vectors=False,
            )
            for pt in pts:
                claves_pt = _claves_desde_payload(pt.payload or {}, point_id=pt.id)
                if claves_pt & claves_objetivo:
                    ids_borrar.append(pt.id)
            if next_offset is None:
                break
            offset = next_offset

        if not ids_borrar:
            return 0

        for i in range(0, len(ids_borrar), 200):
            batch = ids_borrar[i : i + 200]
            cliente.delete(
                collection_name=collection_name,
                points_selector=PointIdsList(points=batch),
                wait=True,
            )
        return len(ids_borrar)
    except Exception as exc:
        print(f"⚠ Error eliminando puntos en Qdrant: {exc}")
        return 0


def eliminar_vacantes_de_catalogos_json(claves_objetivo: Set[str]) -> Dict[str, int]:
    """Remueve de `backend/Scrap/vacantes_*.json` las vacantes que coincidan con `claves_objetivo`."""
    resumen: Dict[str, int] = {}
    if not claves_objetivo:
        return resumen

    for ruta in _rutas_json_catalogos():
        nombre = os.path.basename(ruta)
        lock_json = f"{ruta}.lock"
        try:
            with open(lock_json, "w", encoding="utf-8") as lf:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
                with open(ruta, "r", encoding="utf-8") as f:
                    raw = json.load(f)

                if isinstance(raw, dict):
                    clave_arr = next(
                        (k for k in ("vacantes", "ofertas", "oferta") if isinstance(raw.get(k), list)),
                        None,
                    )
                    if clave_arr is None:
                        continue
                    arr = raw[clave_arr]
                elif isinstance(raw, list):
                    clave_arr = None
                    arr = raw
                else:
                    continue

                nuevas = []
                eliminadas = 0
                for item in arr:
                    if not isinstance(item, dict):
                        nuevas.append(item)
                        continue
                    claves_item = _claves_desde_payload(item)
                    if claves_item & claves_objetivo:
                        eliminadas += 1
                    else:
                        nuevas.append(item)

                if eliminadas > 0:
                    if isinstance(raw, dict) and clave_arr is not None:
                        raw[clave_arr] = nuevas
                        if isinstance(raw.get("metadata"), dict):
                            raw["metadata"]["total_vacantes"] = len(nuevas)
                            raw["metadata"]["ultima_limpieza"] = datetime.now().isoformat()
                        data_out = raw
                    else:
                        data_out = nuevas

                    tmp_ruta = f"{ruta}.tmp.{os.getpid()}"
                    with open(tmp_ruta, "w", encoding="utf-8") as wf:
                        json.dump(data_out, wf, ensure_ascii=False, indent=2)
                    os.replace(tmp_ruta, ruta)
                    resumen[nombre] = eliminadas
        except Exception as exc:
            print(f"⚠ Error actualizando catálogo {nombre}: {exc}")

    # Invalidar caché en memoria de catálogos si el módulo está cargado
    pav_mod = sys.modules.get("Pruebas_aplicar_vacantes")
    if pav_mod is not None and hasattr(pav_mod, "_VACANTES_CACHE"):
        try:
            pav_mod._VACANTES_CACHE.clear()
        except Exception:
            pass

    return resumen


def purgar_vacante_de_qdrant_y_json(
    id_oferta: Any = None,
    url_oferta: str = "",
    url_postular: str = "",
    puesto: str = "",
    empresa: str = "",
    nombre_portal: str = "",
) -> Dict[str, Any]:
    """Elimina de inmediato una vacante cerrada de Qdrant y los JSON locales y marca auditoría en MongoDB."""
    claves = _extraer_claves_descriptor(
        id_oferta=id_oferta,
        url_oferta=url_oferta,
        url_postular=url_postular,
        puesto=puesto,
        empresa=empresa,
        nombre_portal=nombre_portal,
    )
    qdrant_del = eliminar_vacantes_de_qdrant(claves)
    json_del = eliminar_vacantes_de_catalogos_json(claves)
    try:
        coll_inex = get_inexistentes_collection()
        vkey_princ = next((c for c in claves if not c.startswith("url:")), next(iter(claves), ""))
        if vkey_princ:
            coll_inex.update_one(
                {"vacante_key": vkey_princ},
                {
                    "$set": {
                        "eliminada_qdrant": True,
                        "eliminada_json": True,
                        "fecha_eliminacion": datetime.now(timezone.utc).isoformat(),
                    }
                },
            )
    except Exception:
        pass
    return {
        "claves": sorted(claves),
        "eliminadas_qdrant": qdrant_del,
        "eliminadas_json": json_del,
    }


def _registrar_log_limpieza(resumen: Dict[str, Any]) -> None:
    try:
        db = get_postulaciones_db()
        coll = db[LIMPIEZA_LOGS_COLLECTION]
        coll.create_index("started_at")
        coll.create_index("fecha_local")
        coll.insert_one(dict(resumen))
    except Exception as exc:
        print(f"⚠ No se pudo guardar log de limpieza en MongoDB: {exc}")


def calcular_proxima_ejecucion_0600(ahora: Optional[datetime] = None) -> datetime:
    ref = ahora or datetime.now()
    objetivo = ref.replace(hour=HORA_DIARIA, minute=MINUTO_DIARIO, second=0, microsecond=0)
    if ref >= objetivo:
        objetivo += timedelta(days=1)
    return objetivo


def limpieza_ejecutada_hoy(ahora: Optional[datetime] = None) -> bool:
    """Indica si ya existe una ejecución diaria exitosa registrada en la fecha local actual."""
    ref = ahora or datetime.now()
    fecha_hoy = ref.strftime("%Y-%m-%d")
    try:
        db = get_postulaciones_db()
        doc = db[LIMPIEZA_LOGS_COLLECTION].find_one(
            {"fecha_local": fecha_hoy, "ok": True, "dry_run": {"$ne": True}}
        )
        return doc is not None
    except Exception:
        return False


def obtener_estado_limpieza_diaria() -> Dict[str, Any]:
    """Devuelve resumen de la última limpieza diaria, próxima ejecución 06:00 y estado de cron."""
    ultima = None
    try:
        db = get_postulaciones_db()
        doc = db[LIMPIEZA_LOGS_COLLECTION].find_one(
            {"dry_run": {"$ne": True}},
            sort=[("started_at", -1)],
        )
        if doc:
            doc["_id"] = str(doc["_id"])
            ultima = doc
    except Exception:
        pass

    cron_activo = False
    try:
        cr = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=3)
        if cr.returncode == 0 and "limpiar_vacantes_cerradas.py" in (cr.stdout or ""):
            cron_activo = True
    except Exception:
        pass

    ahora_local = datetime.now()
    prox = calcular_proxima_ejecucion_0600(ahora_local)
    _, mapa_inex = db_listar_mapa_vacantes_inexistentes()
    total_registradas = len({v.get("vacante_key") for v in mapa_inex.values() if v.get("vacante_key")})

    return {
        "ok": True,
        "hora_programada": f"{HORA_DIARIA:02d}:{MINUTO_DIARIO:02d}",
        "zona_horaria": "America/Santo_Domingo",
        "ejecutada_hoy": limpieza_ejecutada_hoy(ahora_local),
        "proxima_ejecucion": prox.isoformat(),
        "cron_configurado": cron_activo,
        "historico_inexistentes_bloqueadas": total_registradas,
        "ultima_limpieza": ultima,
    }


def _recolectar_vacantes_unicas() -> List[Dict[str, Any]]:
    """Recopila todas las vacantes únicas presentes en Qdrant y los JSON locales."""
    vistas: Set[str] = set()
    candidatas: List[Dict[str, Any]] = []

    def _agregar(item_raw: Dict[str, Any], origen: str) -> None:
        p = item_raw.get("payload") if isinstance(item_raw.get("payload"), dict) else item_raw
        url_of = str(p.get("url_oferta") or p.get("URL") or p.get("url") or "").strip()
        url_post = str(p.get("url_postular") or "").strip()
        portal_nom = resolver_nombre_portal_vacante(url_of, url_post, str(p.get("portal") or ""))
        id_of = p.get("id_oferta_portal") or p.get("id_oferta") or item_raw.get("id")
        vkey = resolver_vacante_key(
            id_oferta=id_of,
            url_oferta=url_of,
            url_postular=url_post,
            puesto=str(p.get("Puesto") or p.get("puesto") or ""),
            empresa=str(p.get("Nombre_Empresa") or p.get("empresa") or ""),
            nombre_portal=portal_nom,
        )
        if not vkey or vkey in vistas:
            return
        vistas.add(vkey)
        candidatas.append({
            "vacante_key": vkey,
            "id_oferta": str(extraer_id_numerico_vacante(id_oferta=id_of, url_oferta=url_of, url_postular=url_post) or id_of or ""),
            "url_oferta": url_of,
            "url_postular": url_post,
            "puesto": str(p.get("Puesto") or p.get("puesto") or ""),
            "empresa": str(p.get("Nombre_Empresa") or p.get("empresa") or ""),
            "portal": portal_nom,
            "plataforma": detectar_plataforma_url(url_of, url_post, portal_nom),
            "origen": origen,
        })

    # 1. Qdrant
    try:
        from qdrant_client import QdrantClient

        cliente = QdrantClient(host=QDRANT_HOST, port=QDRANT_PORT, timeout=12)
        if cliente.collection_exists(QDRANT_COLLECTION):
            offset = None
            while True:
                pts, next_offset = cliente.scroll(
                    collection_name=QDRANT_COLLECTION,
                    offset=offset,
                    limit=500,
                    with_payload=True,
                    with_vectors=False,
                )
                for pt in pts:
                    _agregar({"id": pt.id, "payload": pt.payload or {}}, "qdrant")
                if next_offset is None:
                    break
                offset = next_offset
    except Exception as exc:
        print(f"⚠ Error leyendo Qdrant durante limpieza: {exc}")

    # 2. Catálogos JSON
    for ruta in _rutas_json_catalogos():
        try:
            with open(ruta, "r", encoding="utf-8") as f:
                raw = json.load(f)
            arr = (
                raw.get("vacantes") or raw.get("ofertas") or raw.get("oferta") or []
                if isinstance(raw, dict)
                else (raw if isinstance(raw, list) else [])
            )
            for item in arr:
                if isinstance(item, dict):
                    _agregar(item, os.path.basename(ruta))
        except Exception as exc:
            print(f"⚠ Error leyendo {os.path.basename(ruta)}: {exc}")

    return candidatas


async def ejecutar_limpieza_diaria(
    modo: str = "manual",
    incluir_chiripas: bool = True,
    dry_run: bool = False,
    solo_portal: Optional[str] = None,
    delay_chiripas_seg: float = 2.0,
) -> Dict[str, Any]:
    """
    Audita en vivo todas las vacantes indexadas y elimina de Qdrant y JSON
    las que ya cerraron, expiraron o devolvieron 404/410.
    """
    import httpx
    from verificador_vacantes import _HEADERS_HTTP, verificar_existencia_vacante_en_portal

    os.makedirs(LOGS_DIR, exist_ok=True)
    lock_fh = open(LOCK_FILE_PATH, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock_fh.close()
        return {"ok": False, "en_curso": True, "mensaje": "Ya hay una limpieza de vacantes en ejecución."}

    t0 = time.monotonic()
    ahora_local = datetime.now()
    started_iso = datetime.now(timezone.utc).isoformat()
    por_portal_detectadas: Dict[str, int] = {}
    claves_a_eliminar: Set[str] = set()
    chiripas_rate_limited = False

    try:
        # Incluir claves ya conocidas en Vacantes_Inexistentes para purgar remanentes en Qdrant/JSON
        lista_inex, _ = db_listar_mapa_vacantes_inexistentes()
        for nx in lista_inex:
            reg = nx.get("registro") or {}
            claves_a_eliminar.update(
                _extraer_claves_descriptor(
                    id_oferta=nx.get("id_oferta"),
                    url_oferta=reg.get("url_oferta") or "",
                    url_postular=reg.get("url_postular") or "",
                    puesto=reg.get("puesto") or "",
                    empresa=reg.get("empresa") or "",
                    nombre_portal=nx.get("nombre_portal") or "",
                )
            )

        candidatas = _recolectar_vacantes_unicas()
        if solo_portal:
            sp_low = solo_portal.strip().lower()
            candidatas = [c for c in candidatas if c["plataforma"] == sp_low]

        no_chiripas = [c for c in candidatas if c["plataforma"] != "chiripas"]
        de_chiripas = [c for c in candidatas if c["plataforma"] == "chiripas"] if incluir_chiripas else []

        sem = asyncio.Semaphore(8)
        async with httpx.AsyncClient(headers=_HEADERS_HTTP, timeout=8.0, follow_redirects=True) as client:
            async def _eval_item(c: Dict[str, Any]) -> None:
                async with sem:
                    res = await verificar_existencia_vacante_en_portal(
                        id_oferta=c["id_oferta"],
                        url_oferta=c["url_oferta"],
                        url_postular=c["url_postular"],
                        puesto=c["puesto"],
                        empresa=c["empresa"],
                        nombre_portal=c["portal"],
                        usuario_id="default_user",
                        forzar=True,
                        en_lote_pasivo=False,
                        purgar_inmediato=False,
                        client=client,
                    )
                if res.get("no_existe"):
                    plat_nom = c["portal"]
                    por_portal_detectadas[plat_nom] = por_portal_detectadas.get(plat_nom, 0) + 1
                    claves_a_eliminar.update(
                        _extraer_claves_descriptor(
                            id_oferta=c["id_oferta"],
                            url_oferta=c["url_oferta"],
                            url_postular=c["url_postular"],
                            puesto=c["puesto"],
                            empresa=c["empresa"],
                            nombre_portal=plat_nom,
                        )
                    )

            await asyncio.gather(*(_eval_item(c) for c in no_chiripas))

            # Chiripas secuencial con pausa respetuosa y corte inmediato ante rate-limit/429
            for idx_ch, c in enumerate(de_chiripas):
                res_ch = await verificar_existencia_vacante_en_portal(
                    id_oferta=c["id_oferta"],
                    url_oferta=c["url_oferta"],
                    url_postular=c["url_postular"],
                    puesto=c["puesto"],
                    empresa=c["empresa"],
                    nombre_portal=c["portal"],
                    usuario_id="default_user",
                    forzar=True,
                    en_lote_pasivo=False,
                    purgar_inmediato=False,
                    client=client,
                )
                cod_http = res_ch.get("codigo_http")
                if cod_http == 429 or res_ch.get("rate_limited"):
                    chiripas_rate_limited = True
                    print("⚠ Rate-limit (429/pausa) en Chiripas; deteniendo verificación de Chiripas por hoy.")
                    break
                if res_ch.get("no_existe"):
                    plat_nom = c["portal"]
                    por_portal_detectadas[plat_nom] = por_portal_detectadas.get(plat_nom, 0) + 1
                    claves_a_eliminar.update(
                        _extraer_claves_descriptor(
                            id_oferta=c["id_oferta"],
                            url_oferta=c["url_oferta"],
                            url_postular=c["url_postular"],
                            puesto=c["puesto"],
                            empresa=c["empresa"],
                            nombre_portal=plat_nom,
                        )
                    )
                if idx_ch + 1 < len(de_chiripas) and delay_chiripas_seg > 0:
                    await asyncio.sleep(delay_chiripas_seg)

        elim_qdrant = 0
        elim_json: Dict[str, int] = {}
        if not dry_run and claves_a_eliminar:
            elim_qdrant = eliminar_vacantes_de_qdrant(claves_a_eliminar)
            elim_json = eliminar_vacantes_de_catalogos_json(claves_a_eliminar)
            try:
                get_inexistentes_collection().update_many(
                    {"activa": {"$ne": False}},
                    {
                        "$set": {
                            "eliminada_qdrant": True,
                            "eliminada_json": True,
                            "fecha_eliminacion": datetime.now(timezone.utc).isoformat(),
                        }
                    },
                )
            except Exception:
                pass

        resumen = {
            "ok": True,
            "modo": modo,
            "dry_run": dry_run,
            "fecha_local": ahora_local.strftime("%Y-%m-%d"),
            "started_at": started_iso,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "duracion_seg": round(time.monotonic() - t0, 2),
            "total_evaluadas": len(no_chiripas) + len(de_chiripas),
            "chiripas_verificadas": len(de_chiripas),
            "chiripas_rate_limited": chiripas_rate_limited,
            "total_detectadas_cerradas": sum(por_portal_detectadas.values()),
            "por_portal_detectadas": por_portal_detectadas,
            "eliminadas_qdrant": elim_qdrant,
            "eliminadas_json": elim_json,
            "total_eliminadas_json": sum(elim_json.values()),
        }
        _registrar_log_limpieza(resumen)
        print(
            f"[{ahora_local.strftime('%Y-%m-%d %H:%M:%S')}] Limpieza diaria ({modo}): "
            f"evaluadas={resumen['total_evaluadas']}, cerradas_detectadas={resumen['total_detectadas_cerradas']}, "
            f"eliminadas_qdrant={elim_qdrant}, eliminadas_json={resumen['total_eliminadas_json']} ({elim_json})"
        )
        return resumen
    except Exception as exc:
        err_doc = {
            "ok": False,
            "modo": modo,
            "dry_run": dry_run,
            "fecha_local": ahora_local.strftime("%Y-%m-%d"),
            "started_at": started_iso,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "duracion_seg": round(time.monotonic() - t0, 2),
            "error": str(exc),
        }
        _registrar_log_limpieza(err_doc)
        print(f"✖ Error en limpieza diaria: {exc}")
        return err_doc
    finally:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            lock_fh.close()
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Verificación y eliminación de vacantes cerradas.")
    parser.add_argument("--modo", default="cron_diario_0600", help="Etiqueta del origen de ejecución")
    parser.add_argument("--sin-chiripas", action="store_true", help="Omitir verificación de Chiripas")
    parser.add_argument("--dry-run", action="store_true", help="Solo detectar sin eliminar")
    parser.add_argument("--portal", default=None, help="Filtrar por slug de portal")
    parser.add_argument("--delay-chiripas", type=float, default=1.6, help="Pausa en segundos entre URLs de Chiripas")
    args = parser.parse_args()

    res = asyncio.run(
        ejecutar_limpieza_diaria(
            modo=args.modo,
            incluir_chiripas=not args.sin_chiripas,
            dry_run=args.dry_run,
            solo_portal=args.portal,
            delay_chiripas_seg=args.delay_chiripas,
        )
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    sys.exit(0 if res.get("ok") else 1)


if __name__ == "__main__":
    main()
