import { useEffect, useState } from "react";
import {
  getPostulacionesUsuario,
  obtenerJobsAplicacionActivos,
  consultarEstadoJobAplicacion,
} from "./chatTransport.js";

const cacheEstadosUsuario = new Map();
const cacheDisponibilidadVacantes = new Map();
const cacheEjecucionesAuto = new Map();
const pollersLocalesActivos = new Set();
const pollersReanudados = new Set();
const promesasActivosBackend = new Map();
const suscriptoresEstado = new Map();
let versionGlobalEstado = 0;

function notificarCambioEstadoUsuario(usuarioId) {
  versionGlobalEstado += 1;
  const uid = String(usuarioId || "").trim();
  const listeners = suscriptoresEstado.get(uid);
  if (!listeners) return;
  for (const fn of listeners) {
    try {
      fn(versionGlobalEstado);
    } catch {
      // Ignorar listeners desmontados
    }
  }
}

function notificarTodosSuscriptores() {
  versionGlobalEstado += 1;
  for (const listeners of suscriptoresEstado.values()) {
    for (const fn of listeners) {
      try {
        fn(versionGlobalEstado);
      } catch {
        // Ignorar listeners desmontados
      }
    }
  }
}

/**
 * Normaliza los identificadores posibles de una vacante a claves canónicas locales.
 */
export function obtenerClavesVacanteLocal({ idOferta, urlOferta, urlPostular, puesto, empresa }) {
  const claves = [];
  const uAll = `${urlOferta || ""} ${urlPostular || ""}`;
  const esEmpleateYa = /empleateya\.mt\.gob\.do|#\/empleo\/buscar-empleo|mt\.gob\.do/i.test(uAll);
  const pref = esEmpleateYa ? "empleateya:" : "";

  for (const u of [urlOferta, urlPostular]) {
    const s = String(u || "");
    const mEy = s.match(/[?#&]id=(\d+)/);
    if (mEy && /empleateya|mt\.gob\.do|#\/empleo/i.test(s)) {
      claves.push(`empleateya:id:${mEy[1]}`, `empleateya:${mEy[1]}`);
      break;
    }
    const m = s.match(/\/(?:trabajo|candidatos)(?:\/postular)?\/(\d+)/);
    if (m) {
      claves.push(`id:${m[1]}`);
      break;
    }
  }
  const idClean = String(idOferta || "").trim();
  if (idClean && !["none", "null", "undefined"].includes(idClean.toLowerCase())) {
    if (esEmpleateYa) {
      claves.push(`empleateya:id:${idClean}`, `empleateya:${idClean}`);
    } else {
      claves.push(`id:${idClean}`);
    }
  }
  const urlRaw = String(urlOferta || urlPostular || "").trim();
  const urlNorm = (/#\//.test(urlRaw) ? urlRaw : urlRaw.split("#")[0]).replace(/\/+$/, "").toLowerCase();
  if (urlNorm) {
    claves.push(`url:${urlNorm}`);
  }
  if (claves.length === 0) {
    const slug = `${puesto || ""}_${empresa || ""}`
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "_")
      .replace(/^_+|_+$/g, "");
    claves.push(`${pref}titulo:${slug || "sin_id"}`);
  }
  return [...new Set(claves)];
}

/**
 * Extrae el descriptor uniforme de vacante desde cualquier objeto renderizado en Map o detalle.
 */
export function extraerInfoVacanteItem(item) {
  const p = item?.payload || item || {};
  return {
    idOferta: String(p.id_oferta || item?.id || ""),
    urlOferta: p.url_oferta || p.URL || p.url || item?.url_oferta || item?.url || "",
    urlPostular: p.url_postular || item?.url_postular || "",
    puesto: p.Puesto || p.puesto || item?.puesto || "",
    empresa: p.Nombre_Empresa || p.nombre_empresa || p.empresa || p.Empresa || item?.empresa || ""
  };
}

function obtenerMapaUsuarioCache(usuarioId) {
  if (!usuarioId) return null;
  if (!cacheEstadosUsuario.has(usuarioId)) {
    cacheEstadosUsuario.set(usuarioId, {
      cargado: false,
      promesa: null,
      porClave: new Map()
    });
  }
  return cacheEstadosUsuario.get(usuarioId);
}

/**
 * Busca en caché en memoria o en `usuario.vacantes_aplicadas_ids` el estado guardado de una vacante.
 */
export function buscarEstadoLocalVacante(usuario, infoVacante) {
  const uid = usuario?.usuario_id;
  const claves = obtenerClavesVacanteLocal(infoVacante);
  const cacheUsr = obtenerMapaUsuarioCache(uid);
  if (cacheUsr) {
    for (const k of claves) {
      if (cacheUsr.porClave.has(k)) {
        return cacheUsr.porClave.get(k);
      }
    }
  }
  const aplicadasIds = Array.isArray(usuario?.vacantes_aplicadas_ids) ? usuario.vacantes_aplicadas_ids : [];
  const aplicadasSet = new Set(aplicadasIds.map((x) => String(x).trim()));
  for (const k of claves) {
    const raw = k.startsWith("id:") ? k.slice(3) : k;
    if (aplicadasSet.has(raw) || aplicadasSet.has(k)) {
      return {
        vacante_key: k,
        bloqueada: true,
        postulada: true,
        imposible: false,
        intentos_fallidos: 0,
        motivo_codigo: "ya_postulada",
        mensaje: "Ya te postulaste con éxito a esta vacante."
      };
    }
  }
  return null;
}

/**
 * Registra en caché si una vacante dispone de postulación automática y notifica a las tarjetas.
 */
export function registrarDisponibilidadAuto(infoVacante, disponible) {
  const claves = obtenerClavesVacanteLocal(infoVacante || {});
  const val = Boolean(disponible);
  let cambio = false;
  for (const k of claves) {
    if (k && cacheDisponibilidadVacantes.get(k) !== val) {
      cacheDisponibilidadVacantes.set(k, val);
      cambio = true;
    }
  }
  if (cambio) {
    notificarTodosSuscriptores();
  }
}

/**
 * Determina si una vacante pertenece a una plataforma que requiere cédula/documento (ej. Empléate Ya).
 */
export function esPlataformaConCedula(item) {
  if (!item) return false;
  const p = item?.payload || item || {};
  if (typeof p.requiere_cedula === "boolean") {
    return p.requiere_cedula;
  }
  const u = `${p.url_oferta || p.URL || p.url || item.url_oferta || item.url || ""} ${p.url_postular || item.url_postular || ""} ${p.portal || item.portal || ""}`;
  return /empleateya\.mt\.gob\.do|mt\.gob\.do|#\/empleo\/|empleate/i.test(u);
}

/**
 * Indica si el usuario autenticado registró un número de documento o cuenta vinculada en Empléate Ya.
 */
export function usuarioTieneDocumento(usuario) {
  if (!usuario) return false;
  return Boolean(
    usuario.tiene_numero_documento ||
      usuario.numero_documento ||
      usuario.numero_documento_mascara ||
      usuario.plataformas_registradas?.empleateya ||
      usuario.plataformas_cuentas?.empleateya?.registrada
  );
}

/**
 * Devuelve la etiqueta explicativa cuando la automatización sí o no está disponible en una tarjeta.
 */
export function motivoAutomatizacionNoDisponible(item, usuario = null) {
  if (usuario && esPlataformaConCedula(item) && !usuarioTieneDocumento(usuario)) {
    return "No disponible (requiere cédula)";
  }
  return "Automatización no disponible";
}

/**
 * Determina si una vacante soporta postulación automática usando su payload, caché resuelto o enlace del portal.
 */
export function esAutomatizacionDisponible(item, usuario = null) {
  if (!item) return false;
  const p = item?.payload || item || {};
  if (typeof p.disponible_automatizacion === "boolean") {
    return p.disponible_automatizacion;
  }
  if (typeof item.disponible_automatizacion === "boolean") {
    return item.disponible_automatizacion;
  }
  const info = extraerInfoVacanteItem(item);
  for (const k of obtenerClavesVacanteLocal(info)) {
    if (cacheDisponibilidadVacantes.has(k)) {
      return Boolean(cacheDisponibilidadVacantes.get(k));
    }
  }
  const u = `${info.urlPostular || ""} ${info.urlOferta || ""}`;
  return Boolean(
    info.urlPostular ||
      /trabajosdiarios\.com\/(?:trabajo|candidatos)/i.test(u) ||
      (/empleateya\.mt\.gob\.do/i.test(u) && (info.idOferta || /[?#&]id=\d+/i.test(u)))
  );
}

function obtenerMapaEjecucionUsuario(usuarioId) {
  const uid = String(usuarioId || "anon").trim() || "anon";
  if (!cacheEjecucionesAuto.has(uid)) {
    cacheEjecucionesAuto.set(uid, new Map());
  }
  return { uid, mapa: cacheEjecucionesAuto.get(uid) };
}

/**
 * Registra o libera un `job_id` que ya está siendo monitoreado localmente en esta pestaña.
 */
export function registrarJobPollerLocal(jobId) {
  if (jobId) pollersLocalesActivos.add(String(jobId));
}

export function liberarJobPollerLocal(jobId) {
  if (jobId) pollersLocalesActivos.delete(String(jobId));
}

/**
 * Lee el estado de ejecución de automatización (`idle` | `running` | `done` | `error`) de una vacante
 * para que no se pierda al cambiar de vacante en la interfaz.
 */
export function obtenerEstadoEjecucionAuto(usuarioId, infoVacante, _syncVersion = 0) {
  void _syncVersion;
  if (!infoVacante) return null;
  const { mapa } = obtenerMapaEjecucionUsuario(usuarioId);
  const claves = obtenerClavesVacanteLocal(infoVacante);
  for (const k of claves) {
    if (mapa.has(k)) {
      return mapa.get(k);
    }
  }
  return null;
}

/**
 * Guarda/actualiza el estado de ejecución de automatización de una vacante y notifica a tarjetas y vistas.
 */
export function guardarEstadoEjecucionAuto(usuarioId, infoVacante, parcial = {}) {
  if (!infoVacante || !parcial) return null;
  const { uid, mapa } = obtenerMapaEjecucionUsuario(usuarioId);
  const previo = obtenerEstadoEjecucionAuto(uid, infoVacante) || {
    estadoAuto: "idle",
    mensajeAuto: "",
    resultadoAuto: null,
    noCumpleRequisitosInfo: null,
    pideDatosPerfil: false,
    pendienteEnviarReal: false,
    jobId: "",
  };
  const nuevo = {
    ...previo,
    ...parcial,
    infoVacante: { ...(previo.infoVacante || {}), ...infoVacante },
    updatedAt: Date.now(),
  };
  const claves = [
    ...obtenerClavesVacanteLocal(infoVacante),
    ...(parcial.vacante_key ? [String(parcial.vacante_key)] : []),
  ];
  for (const k of claves) {
    if (k) mapa.set(k, nuevo);
  }
  notificarCambioEstadoUsuario(uid);
  notificarTodosSuscriptores();
  return nuevo;
}

/**
 * Indica si una tarjeta/vacante está ejecutando actualmente una postulación automática (`running`).
 */
export function esVacanteAutomatizando(usuario, item, syncVersion = 0) {
  if (!item) return false;
  const est = obtenerEstadoEjecucionAuto(usuario?.usuario_id, extraerInfoVacanteItem(item), syncVersion);
  return Boolean(est?.estadoAuto === "running");
}

async function reanudarPollingJobActivo(usuarioId, infoVac, jobId, preferredBase = "") {
  const jid = String(jobId || "").trim();
  if (!jid || pollersLocalesActivos.has(jid) || pollersReanudados.has(jid)) return;
  pollersReanudados.add(jid);
  const startedAt = Date.now();
  try {
    while (Date.now() - startedAt < 185000) {
      if (pollersLocalesActivos.has(jid)) break;
      await new Promise((r) => setTimeout(r, 900));
      if (pollersLocalesActivos.has(jid)) break;
      const poll = await consultarEstadoJobAplicacion(jid, preferredBase);
      if (poll?.status !== "done") {
        if (poll?.etapa) {
          guardarEstadoEjecucionAuto(usuarioId, infoVac, {
            estadoAuto: "running",
            mensajeAuto: poll.etapa,
            jobId: jid,
          });
        }
        continue;
      }
      const estBd = poll?.estado_vacante_bd || poll?.resultado?.estado_vacante_bd || null;
      if (estBd && usuarioId) {
        guardarEstadoLocalVacante(usuarioId, infoVac, estBd);
      }
      if (poll?.ok && poll?.resultado) {
        const post = poll.resultado.resultado_postulacion || {};
        const fuePostulada = Boolean(post.enviado || post.ya_postulada || estBd?.postulada);
        if (fuePostulada && usuarioId && !estBd) {
          guardarEstadoLocalVacante(usuarioId, infoVac, {
            vacante_key: obtenerClavesVacanteLocal(infoVac)[0],
            id_oferta: infoVac.idOferta || "",
            bloqueada: true,
            postulada: true,
            imposible: false,
            intentos_fallidos: 0,
            motivo_codigo: "ya_postulada",
            mensaje: "Ya te postulaste con éxito a esta vacante.",
          });
        }
        guardarEstadoEjecucionAuto(usuarioId, infoVac, {
          estadoAuto: "done",
          jobId: "",
          mensajeAuto: fuePostulada
            ? `Postulación enviada con éxito para "${post.titulo || infoVac.puesto || "la vacante"}".`
            : `Prueba lista (pre-envío) en "${post.titulo || infoVac.puesto || "la vacante"}".`,
          resultadoAuto: {
            url: poll.url_objetivo || post.vacante_url || infoVac.urlOferta || "",
            enviado: fuePostulada,
            modo: post.modo || "",
            detalle:
              post.motivo_pausa ||
              (fuePostulada
                ? "Postulación enviada con éxito y registrada para evitar duplicados."
                : "Vista previa lista antes del envío."),
          },
        });
      } else {
        guardarEstadoEjecucionAuto(usuarioId, infoVac, {
          estadoAuto: "error",
          jobId: "",
          mensajeAuto:
            estBd?.mensaje || poll?.error || "La automatización no pudo completar la postulación.",
        });
      }
      break;
    }
  } catch {
    // Si el job expiró o hubo error de red al reanudar, liberar el bloqueo visual
    const actual = obtenerEstadoEjecucionAuto(usuarioId, infoVac);
    if (actual?.jobId === jid && actual?.estadoAuto === "running") {
      guardarEstadoEjecucionAuto(usuarioId, infoVac, {
        estadoAuto: "idle",
        jobId: "",
        mensajeAuto: "",
      });
    }
  } finally {
    pollersReanudados.delete(jid);
  }
}

/**
 * Consulta al backend si el usuario tiene automatizaciones en curso (ej. tras recargar página o cambiar vista)
 * para restaurar el botón "Automatizando..." y el indicador de carga en las tarjetas.
 */
export async function sincronizarTrabajosActivosUsuario(usuarioId) {
  const uid = String(usuarioId || "").trim();
  if (!uid) return [];
  if (promesasActivosBackend.has(uid)) {
    return promesasActivosBackend.get(uid);
  }
  const prom = obtenerJobsAplicacionActivos(uid)
    .then((res) => {
      const activos = Array.isArray(res?.activos) ? res.activos : [];
      for (const j of activos) {
        const infoJob = {
          idOferta: String(j.id_oferta || ""),
          urlOferta: j.url_objetivo || "",
          urlPostular: "",
          puesto: j.puesto || "",
          empresa: j.empresa || "",
        };
        guardarEstadoEjecucionAuto(uid, infoJob, {
          vacante_key: j.vacante_key || "",
          estadoAuto: "running",
          mensajeAuto: j.etapa || "Automatizando postulación...",
          jobId: j.job_id || "",
        });
        if (j.job_id && !pollersLocalesActivos.has(j.job_id)) {
          reanudarPollingJobActivo(uid, infoJob, j.job_id, res?.usedBase || "");
        }
      }
      return activos;
    })
    .catch(() => [])
    .finally(() => {
      promesasActivosBackend.delete(uid);
    });
  promesasActivosBackend.set(uid, prom);
  return prom;
}

/**
 * Determina si una tarjeta/vacante ya fue aplicada correctamente por el usuario.
 */
export function esVacanteAplicada(usuario, item, _syncVersion = 0) {
  void _syncVersion;
  if (!item) return false;
  const p = item?.payload || {};
  if (item.postulada === true || item.ya_postulada === true || p.postulada === true || p.ya_postulada === true) {
    return true;
  }
  const est = buscarEstadoLocalVacante(usuario, extraerInfoVacanteItem(item));
  return Boolean(est?.postulada);
}

/**
 * Guarda el estado de una vacante en caché local y notifica a los mapas/tarjetas suscritos.
 */
export function guardarEstadoLocalVacante(usuarioId, infoVacante, estadoObj) {
  if (!usuarioId || !estadoObj) return;
  const cacheUsr = obtenerMapaUsuarioCache(usuarioId);
  const claves = [
    ...obtenerClavesVacanteLocal(infoVacante),
    ...(estadoObj.vacante_key ? [estadoObj.vacante_key] : []),
    ...(estadoObj.id_oferta ? [`id:${estadoObj.id_oferta}`] : [])
  ];
  for (const k of claves) {
    if (k) cacheUsr.porClave.set(k, estadoObj);
  }
  notificarCambioEstadoUsuario(usuarioId);
}

/**
 * Carga una sola vez por sesión el estado completo de postulaciones desde `Postulaciones_App`.
 */
export async function asegurarEstadosUsuarioCargados(usuarioId) {
  if (!usuarioId) return null;
  const cacheUsr = obtenerMapaUsuarioCache(usuarioId);
  if (cacheUsr.cargado) return cacheUsr;
  if (cacheUsr.promesa) return cacheUsr.promesa;

  cacheUsr.promesa = getPostulacionesUsuario(usuarioId)
    .then((data) => {
      const indexarEstado = (k, est) => {
        if (!est) return;
        if (k) cacheUsr.porClave.set(k, est);
        if (est.vacante_key) cacheUsr.porClave.set(est.vacante_key, est);
        if (est.id_oferta) cacheUsr.porClave.set(`id:${est.id_oferta}`, est);
        const urlReg = String(est.registro?.url_oferta || "").trim().split("#")[0].replace(/\/+$/, "").toLowerCase();
        if (urlReg) cacheUsr.porClave.set(`url:${urlReg}`, est);
      };

      const mapa = data?.mapa_estados || {};
      for (const [k, v] of Object.entries(mapa)) {
        indexarEstado(k, v);
      }
      for (const p of data?.postuladas || []) {
        indexarEstado(p?.vacante_key, p);
      }
      cacheUsr.cargado = true;
      notificarCambioEstadoUsuario(usuarioId);
      sincronizarTrabajosActivosUsuario(usuarioId);
      return cacheUsr;
    })
    .catch(() => {
      cacheUsr.promesa = null;
      return cacheUsr;
    });
  return cacheUsr.promesa;
}

/**
 * Sincroniza un componente React con las postulaciones y automatizaciones del usuario en tiempo real.
 * Retorna `version` para invalidar cachés automáticas de React Compiler al cambiar el store externo.
 */
export function useVacantesEstadoSync(usuarioId) {
  const [version, setVersion] = useState(() => versionGlobalEstado);

  useEffect(() => {
    const uid = String(usuarioId || "anon").trim() || "anon";

    const bump = () => setVersion(versionGlobalEstado);
    if (!suscriptoresEstado.has(uid)) {
      suscriptoresEstado.set(uid, new Set());
    }
    suscriptoresEstado.get(uid).add(bump);
    if (uid !== "anon") {
      asegurarEstadosUsuarioCargados(uid);
    }

    return () => {
      const set = suscriptoresEstado.get(uid);
      if (set) {
        set.delete(bump);
        if (set.size === 0) suscriptoresEstado.delete(uid);
      }
    };
  }, [usuarioId]);

  return version;
}
