import { useEffect, useState } from "react";
import {
  getPostulacionesUsuario,
  getVacantesInexistentes,
  obtenerJobsAplicacionActivos,
  consultarEstadoJobAplicacion,
  verificarExistenciaVacante,
  verificarLoteVacantesExistencia,
} from "./chatTransport.js";

const cacheEstadosUsuario = new Map();
const cacheNoExistentesPorClave = new Map();
const cacheDisponibilidadVacantes = new Map();
const cacheEjecucionesAuto = new Map();
const pollersLocalesActivos = new Set();
const pollersReanudados = new Set();
const pollersCancelados = new Set();
const abortControllersActivos = new Map();
const promesasActivosBackend = new Map();
const suscriptoresEstado = new Map();
const verificacionesEnVivoActivas = new Map();
const clavesVerificadasEnVivo = new Set();
let noExistentesCargados = false;
let promesaNoExistentes = null;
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
 * Resuelve el slug canónico de plataforma para el portal origen de la vacante.
 */
const PORTALES_CON_PREFIJO_UI = new Set([
  "empleateya", "chiripas", "computrabajo", "aldaba", "tuempleord",
  "empleosnet", "enlacelaboral", "toptrabajos", "curriculumdo",
  "losclasificadosrd", "aworkado", "kickstartremote", "wellfound",
  "breezy", "teamtailor",
]);

export const NOMBRE_PORTAL_POR_KEY = {
  empleateya: "Empléate Ya",
  chiripas: "Chiripas",
  computrabajo: "Computrabajo",
  aldaba: "Aldaba",
  tuempleord: "Tu Empleo RD",
  empleosnet: "Empleos.Net RD",
  enlacelaboral: "Enlace Laboral RD",
  toptrabajos: "TopTrabajos RD",
  curriculumdo: "Curriculum.do",
  breezy: "BreezyHR",
  teamtailor: "Teamtailor",
  trabajosdiarios: "TrabajosDiarios",
};

const SITIO_ORIGEN_REGLAS = [
  [/empleateya\.mt\.gob\.do|empl[eé]ate\s*ya|empleateya/i, "Empléate Ya"],
  [/trabajosdiarios\.com|trabajos\s*diarios|trabajosdiarios/i, "TrabajosDiarios"],
  [/chiripas\.com|chiripas/i, "Chiripas"],
  [/computrabajo\.com|computrabajo/i, "Computrabajo"],
  [/aldaba\.com|aldaba/i, "Aldaba"],
  [/tuempleord\.do|tu\s*empleo\s*rd|tuempleord/i, "Tu Empleo RD"],
  [/empleos\.net|empleosnet/i, "Empleos.Net RD"],
  [/enlacelaboralrd\.com|enlace\s*laboral|enlacelaboral/i, "Enlace Laboral RD"],
  [/toptrabajos\.com|toptrabajos/i, "TopTrabajos RD"],
  [/curriculum\.do|curriculumdo/i, "Curriculum.do"],
  [/buscojobs\.com|buscojobs/i, "Buscojobs RD"],
  [/corotos\.com|corotos/i, "Corotos"],
  [/losclasificadosrd\.com|los\s*clasificados\s*rd/i, "Los Clasificados RD"],
  [/talentosrd\.com|talentos\s*rd|talentosrd/i, "Talentos RD"],
  [/vacantesrd\.|vacantes\s*rd|vacantesrd/i, "VacantesRD"],
  [/rdtrabaja\.mt\.gob\.do|rd\s*trabaja/i, "RD Trabaja"],
  [/jooble\.org|jooble/i, "Jooble"],
  [/aworkado\.co|aworkado/i, "Aworkado"],
  [/dailyremote\.com|dailyremote/i, "DailyRemote"],
  [/getonbrd\.com|getonbrd/i, "GetOnBrd"],
  [/greenhouse\.io|greenhouse/i, "Greenhouse"],
  [/himalayas\.app|himalayas/i, "Himalayas"],
  [/jobicy\.com|jobicy/i, "Jobicy"],
  [/kickstartremote\.com|kickstart\s*remote/i, "Kickstart Remote"],
  [/relomote\.com|relomote/i, "ReLomote"],
  [/remotejobify\.app|remotejobify/i, "RemoteJobify"],
  [/remotejobs\.lat|remotejobs/i, "RemoteJobs.lat"],
  [/remoteok\.com|remoteok/i, "RemoteOK"],
  [/remotive\.com|remotive/i, "Remotive"],
  [/remotojob\.com|remotojob/i, "RemotoJob"],
  [/weremoto\.com|weremoto/i, "WeRemoto"],
  [/weworkremotely\.com|weworkremotely|we\s*work\s*remotely/i, "WeWorkRemotely"],
  [/wellfound\.com|wellfound/i, "Wellfound"],
  [/workingnomads\.com|workingnomads|working\s*nomads/i, "WorkingNomads"],
  [/breezy\.hr|breezyhr/i, "BreezyHR"],
  [/teamtailor\.com|teamtailor/i, "Teamtailor"],
  [/multitrabajos\.com|multitrabajos/i, "Multitrabajos"],
  [/indeed\.com|indeed/i, "Indeed"],
  [/linkedin\.com|linkedin/i, "LinkedIn"],
];

/**
 * Resuelve únicamente el nombre limpio del sitio original donde se publicó la vacante.
 */
export function resolverNombreSitioVacante(info = {}) {
  const portalRaw = String(
    info.portal || info.nombrePortal || info.nombre_portal || info.fuente || info.Fuente || ""
  ).trim();
  const urlPrimary = String(info.urlOferta || info.URL || info.url || "").trim();
  const urlSecondary = String(info.urlPostular || "").trim();

  for (const fuente of [portalRaw, urlPrimary, urlSecondary]) {
    if (!fuente) continue;
    for (const [regex, nombre] of SITIO_ORIGEN_REGLAS) {
      if (regex.test(fuente)) return nombre;
    }
  }

  if (portalRaw) {
    const limpio = portalRaw
      .replace(/\s*\([^)]*\)\s*/g, " ")
      .replace(/\s+Rep[uú]blica Dominicana$/i, "")
      .replace(/\s+/g, " ")
      .trim();
    if (limpio) return limpio;
  }

  for (const u of [urlPrimary, urlSecondary]) {
    if (!/^https?:\/\//i.test(u)) continue;
    try {
      const host = new URL(u).hostname.replace(/^(?:www\.|do\.)/i, "");
      if (host) return host;
    } catch {
      // Ignorar URL inválida
    }
  }

  return "";
}

export function resolverPlataformaVacante(info = {}) {
  const txt = `${info.urlOferta || info.URL || info.url || ""} ${info.urlPostular || ""} ${info.portal || ""} ${info.nombrePortal || info.nombre_portal || ""} ${info.vacante_key || ""}`;
  if (/empleateya\.mt\.gob\.do|mt\.gob\.do|#\/empleo\/|empl[eé]ate\s*ya|empleateya/i.test(txt)) {
    return "empleateya";
  }
  if (/chiripas\.com|chiripas/i.test(txt)) {
    return "chiripas";
  }
  if (/computrabajo\.com|computrabajo/i.test(txt)) {
    return "computrabajo";
  }
  if (/aldaba\.com|aldaba/i.test(txt)) {
    return "aldaba";
  }
  if (/tuempleord\.do|tu\s*empleo\s*rd|tuempleord/i.test(txt)) {
    return "tuempleord";
  }
  if (/empleos\.net|empleosnet/i.test(txt)) {
    return "empleosnet";
  }
  if (/enlacelaboralrd\.com|enlace\s*laboral|enlacelaboral/i.test(txt)) {
    return "enlacelaboral";
  }
  if (/toptrabajos\.com|toptrabajos/i.test(txt)) {
    return "toptrabajos";
  }
  if (/curriculum\.do|curriculumdo/i.test(txt)) {
    return "curriculumdo";
  }
  if (/breezy\.hr|breezyhr/i.test(txt)) {
    return "breezy";
  }
  if (/teamtailor\.com|teamtailor/i.test(txt)) {
    return "teamtailor";
  }
  return "trabajosdiarios";
}

function clavesIdConPrefijo(plat, idClean) {
  if (!idClean) return [];
  if (PORTALES_CON_PREFIJO_UI.has(plat)) return [`${plat}:id:${idClean}`, `${plat}:${idClean}`];
  return [`id:${idClean}`];
}

/**
 * Normaliza los identificadores posibles de una vacante a claves canónicas locales.
 */
export function obtenerClavesVacanteLocal({ idOferta, urlOferta, urlPostular, puesto, empresa, portal, nombrePortal }) {
  const claves = [];
  const plat = resolverPlataformaVacante({ urlOferta, urlPostular, portal, nombrePortal });
  const pref = plat === "trabajosdiarios" ? "" : `${plat}:`;

  for (const u of [urlOferta, urlPostular]) {
    const s = String(u || "");
    const mEy = s.match(/[?#&]id=(\d+)/);
    if (mEy && /empleateya|mt\.gob\.do|#\/empleo/i.test(s)) {
      claves.push(...clavesIdConPrefijo("empleateya", mEy[1]));
      break;
    }
    const mCh = s.match(/\/empleo\/[^?#]+\/(\d+)(?:[/?#]|$)/);
    if (mCh && /chiripas\.com/i.test(s)) {
      claves.push(...clavesIdConPrefijo("chiripas", mCh[1]));
      break;
    }
    if (/computrabajo\.com/i.test(s)) {
      const mCtOi = s.match(/[?#&]oi=([A-Fa-f0-9]{16,40})\b/);
      if (mCtOi) {
        claves.push(...clavesIdConPrefijo("computrabajo", mCtOi[1].toUpperCase()));
        break;
      }
      const mCtSlug = s.match(/-([A-Fa-f0-9]{20,40})(?:[?#]|$)/);
      if (mCtSlug) {
        claves.push(...clavesIdConPrefijo("computrabajo", mCtSlug[1].toUpperCase()));
        break;
      }
    }
    const mAl = s.match(/[?#&]oferta=(\d+)/i);
    if (mAl && /aldaba\.com/i.test(s)) {
      claves.push(...clavesIdConPrefijo("aldaba", mAl[1]));
      break;
    }
    const mEn = s.match(/(?:\/puesto\/|IdNumPuesto=)(\d+)/i);
    if (mEn && /empleos\.net/i.test(s)) {
      claves.push(...clavesIdConPrefijo("empleosnet", mEn[1]));
      break;
    }
    const mEl = s.match(/\/vacantes\/([0-9a-f-]{32,36})(?:[/?#]|$)/i);
    if (mEl && /enlacelaboralrd\.com/i.test(s)) {
      claves.push(...clavesIdConPrefijo("enlacelaboral", mEl[1]));
      break;
    }
    const mTt = s.match(/\/do\/empleos\/[^?#]+-([A-Za-z0-9]{6,16})(?:[/?#]|$)/);
    if (mTt && /toptrabajos\.com/i.test(s)) {
      claves.push(...clavesIdConPrefijo("toptrabajos", mTt[1]));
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
    claves.push(...clavesIdConPrefijo(plat, idClean));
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
    idOferta: String(p.id_oferta_portal || p.id_oferta || item?.id || ""),
    urlOferta: p.url_oferta || p.URL || p.url || item?.url_oferta || item?.url || "",
    urlPostular: p.url_postular || item?.url_postular || "",
    puesto: p.Puesto || p.puesto || item?.puesto || "",
    empresa: p.Nombre_Empresa || p.nombre_empresa || p.empresa || p.Empresa || item?.empresa || "",
    portal: p.portal || item?.portal || p.nombre_portal || item?.nombre_portal || "",
    email: p.email || item?.email || ""
  };
}

function obtenerMapaUsuarioCache(usuarioId) {
  if (!usuarioId) return null;
  if (!cacheEstadosUsuario.has(usuarioId)) {
    cacheEstadosUsuario.set(usuarioId, {
      cargado: false,
      promesa: null,
      porClave: new Map(),
      postuladasLista: []
    });
  }
  return cacheEstadosUsuario.get(usuarioId);
}

function normalizarEstadoPostuladaItem(raw, fallbackInfo = null) {
  if (!raw || typeof raw !== "object") return null;
  const reg = raw.registro && typeof raw.registro === "object" ? raw.registro : {};
  const vac = raw.vacante && typeof raw.vacante === "object" ? raw.vacante : {};
  const payload = {
    ...vac,
    id_oferta: vac.id_oferta || raw.id_oferta || reg.id_oferta || fallbackInfo?.idOferta || "",
    Puesto: vac.Puesto || reg.puesto || fallbackInfo?.puesto || "Vacante postulada",
    Nombre_Empresa: vac.Nombre_Empresa || reg.empresa || fallbackInfo?.empresa || "Empresa Confidencial",
    Modalidad: vac.Modalidad || reg.modalidad || fallbackInfo?.modalidad || "Presencial",
    Ubicacion: vac.Ubicacion || reg.ubicacion || fallbackInfo?.ubicacion || "República Dominicana",
    Sueldo: vac.Sueldo || reg.sueldo || fallbackInfo?.sueldo || "A convenir",
    URL: vac.URL || vac.url_oferta || reg.url_oferta || fallbackInfo?.urlOferta || "",
    url_oferta: vac.url_oferta || vac.URL || reg.url_oferta || fallbackInfo?.urlOferta || "",
    url_postular: vac.url_postular || reg.url_postular || fallbackInfo?.urlPostular || "",
    portal: vac.portal || raw.nombre_portal || reg.nombre_portal || fallbackInfo?.portal || "TrabajosDiarios",
    fecha_publicacion: vac.fecha_publicacion || (raw.fecha || reg.updated_at || "").slice(0, 10) || "Reciente",
  };
  const vkey = String(raw.vacante_key || reg.vacante_key || fallbackInfo?.vacante_key || payload.id_oferta || "").trim();
  const seg = String(raw.estado_seguimiento || reg.estado_seguimiento || "sin_respuesta").trim().toLowerCase();
  return {
    ...raw,
    id: vkey || payload.id_oferta,
    vacante_key: vkey,
    puesto: payload.Puesto,
    empresa: payload.Nombre_Empresa,
    portal: payload.portal,
    modalidad: payload.Modalidad,
    ubicacion: payload.Ubicacion,
    sueldo: payload.Sueldo,
    fecha: payload.fecha_publicacion,
    fechaEnvio: raw.fecha || reg.updated_at || reg.created_at || "",
    correoUsado: reg.correo_usado || "",
    modo: reg.modo || "",
    urlOferta: payload.url_oferta,
    urlConfirmacion: reg.url_confirmacion || "",
    cvId: reg.cv_id || "",
    cvNombre: reg.cv_nombre || "",
    notaSeguimiento: reg.nota_seguimiento || "",
    estadoSeguimiento: seg === "aprobada" || seg === "rechazada" ? seg : "sin_respuesta",
    registro: reg,
    vacante: vac,
    payload,
  };
}

function upsertPostuladaEnCache(cacheUsr, itemRaw, fallbackInfo = null) {
  if (!cacheUsr) return;
  const item = normalizarEstadoPostuladaItem(itemRaw, fallbackInfo);
  if (!item || !item.vacante_key) return;
  const lista = Array.isArray(cacheUsr.postuladasLista) ? [...cacheUsr.postuladasLista] : [];
  const idx = lista.findIndex(
    (x) =>
      x?.vacante_key === item.vacante_key ||
      (item.id_oferta && x?.id_oferta && String(x.id_oferta) === String(item.id_oferta) && x?.portal === item.portal)
  );
  if (idx >= 0) {
    lista[idx] = { ...lista[idx], ...item };
  } else {
    lista.unshift(item);
  }
  cacheUsr.postuladasLista = lista;
}

function indexarEstadoEnMapa(mapaPorClave, clave, est) {
  if (!mapaPorClave || !est) return;
  if (clave) mapaPorClave.set(clave, est);
  if (est.vacante_key) mapaPorClave.set(est.vacante_key, est);
  if (est.id_oferta) {
    const platEst = resolverPlataformaVacante({
      nombrePortal: est.nombre_portal || "",
      vacante_key: est.vacante_key || clave || "",
      urlOferta: est.registro?.url_oferta || est.url_oferta || "",
    });
    for (const cid of clavesIdConPrefijo(platEst, String(est.id_oferta).trim())) {
      mapaPorClave.set(cid, est);
    }
  }
  const urlRaw = String(est.registro?.url_oferta || est.url_oferta || "").trim();
  const urlReg = (/#\//.test(urlRaw) ? urlRaw : urlRaw.split("#")[0]).replace(/\/+$/, "").toLowerCase();
  if (urlReg) mapaPorClave.set(`url:${urlReg}`, est);
}

/**
 * Busca en caché en memoria, en bloqueo global `Vacantes_Inexistentes` o en `usuario.vacantes_aplicadas_ids`.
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
  for (const k of claves) {
    if (cacheNoExistentesPorClave.has(k)) {
      return cacheNoExistentesPorClave.get(k);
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
        no_existe: false,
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
  return /empleateya\.mt\.gob\.do|mt\.gob\.do|#\/empleo\/|empleate|empleos\.net|empleosnet/i.test(u);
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
  const emailVal = String(info.email || p.email || "").trim();
  const tieneEmail =
    /mailto:/i.test(u) ||
    (emailVal.includes("@") && !/no especificado/i.test(emailVal));
  if (/buscojobs|corotos\.com|relomote|remotojob|ashbyhq\.com|greenhouse\.io|workable\.com|lever\.co|getonbrd\.com/i.test(u) && !tieneEmail) {
    return false;
  }
  return Boolean(
    tieneEmail ||
      /breezy\.hr|teamtailor\.com/i.test(u) ||
      /trabajosdiarios\.com\/(?:trabajo|candidatos)/i.test(u) ||
      /chiripas\.com\/empleo\//i.test(u) ||
      /chiripas/i.test(String(info.portal || "")) ||
      /computrabajo\.com\/ofertas-de-trabajo\//i.test(u) ||
      /computrabajo/i.test(String(info.portal || "")) ||
      /aldaba\.com\/(?:detalle_of|enviar_cv_login)\.php/i.test(u) ||
      /aldaba/i.test(String(info.portal || "")) ||
      /tuempleord\.do\/empleo\//i.test(u) ||
      /tu\s*empleo\s*rd|tuempleord/i.test(String(info.portal || "")) ||
      /empleos\.net\/puesto\//i.test(u) ||
      /empleos\.net|empleosnet/i.test(String(info.portal || "")) ||
      /enlacelaboralrd\.com\/vacantes\//i.test(u) ||
      /enlace\s*laboral|enlacelaboral/i.test(String(info.portal || "")) ||
      /toptrabajos\.com\/do\/empleos\//i.test(u) ||
      /toptrabajos/i.test(String(info.portal || "")) ||
      /curriculum\.do\/empleos\//i.test(u) ||
      /curriculum\.do|curriculumdo/i.test(String(info.portal || "")) ||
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

function obtenerClavesCompuestasAuto(usuarioId, infoVacante) {
  const uid = String(usuarioId || "anon").trim() || "anon";
  return obtenerClavesVacanteLocal(infoVacante || {})
    .filter(Boolean)
    .map((k) => `${uid}|${k}`);
}

/**
 * Registra un AbortController para permitir interrumpir inmediatamente una automatización en curso.
 */
export function registrarAbortControllerAuto(usuarioId, infoVacante, controller) {
  const compKeys = obtenerClavesCompuestasAuto(usuarioId, infoVacante);
  for (const ck of compKeys) {
    pollersCancelados.delete(ck);
    if (controller) abortControllersActivos.set(ck, controller);
  }
}

export function liberarAbortControllerAuto(usuarioId, infoVacante, controller = null) {
  for (const ck of obtenerClavesCompuestasAuto(usuarioId, infoVacante)) {
    const actual = abortControllersActivos.get(ck);
    if (!controller || actual === controller) {
      abortControllersActivos.delete(ck);
    }
  }
}

export function estaAutomatizacionCancelada(usuarioId, infoVacante, jobId = "") {
  const jid = String(jobId || "").trim();
  if (jid && pollersCancelados.has(jid)) return true;
  return obtenerClavesCompuestasAuto(usuarioId, infoVacante).some((ck) => pollersCancelados.has(ck));
}

/**
 * Detiene de forma inmediata el polling local, aborta fetches pendientes y restablece el estado visual.
 */
export function interrumpirEjecucionAuto(usuarioId, infoVacante, jobId = "", mensaje = "Automatización interrumpida por el usuario.") {
  const uid = String(usuarioId || "anon").trim() || "anon";
  const ejecAct = obtenerEstadoEjecucionAuto(uid, infoVacante);
  const jid = String(jobId || ejecAct?.jobId || "").trim();
  if (jid) {
    pollersCancelados.add(jid);
    pollersLocalesActivos.delete(jid);
    pollersReanudados.delete(jid);
  }
  for (const ck of obtenerClavesCompuestasAuto(uid, infoVacante)) {
    pollersCancelados.add(ck);
    const ctrl = abortControllersActivos.get(ck);
    if (ctrl) {
      try {
        ctrl.abort();
      } catch {
        // Ignorar errores de AbortController
      }
      abortControllersActivos.delete(ck);
    }
  }
  if (ejecAct?.vacante_key) {
    pollersCancelados.add(`${uid}|${ejecAct.vacante_key}`);
  }
  return guardarEstadoEjecucionAuto(uid, infoVacante, {
    estadoAuto: "cancelled",
    jobId: "",
    mensajeAuto: mensaje,
    resultadoAuto: null,
    noCumpleRequisitosInfo: null,
    requiereAccesoManual: null,
    pideDatosPerfil: false,
  });
}

/**
 * Lee el estado de ejecución de automatización (`idle` | `running` | `done` | `error`) de una vacante
 * para que no se pierda al cambiar de vacante en la interfaz.
 */
export function obtenerEstadoEjecucionAuto(usuarioId, infoVacante, _syncVersion = 0) {
  void _syncVersion;
  if (!infoVacante) return null;
  const { mapa } = obtenerMapaEjecucionUsuario(usuarioId);
  const claves = [...obtenerClavesVacanteLocal(infoVacante)];
  if (infoVacante.vacante_key) claves.push(String(infoVacante.vacante_key));
  for (const k of claves) {
    if (k && mapa.has(k)) {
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
  const now = Date.now();
  const previoRef = obtenerEstadoEjecucionAuto(uid, {
    ...infoVacante,
    ...(parcial.vacante_key ? { vacante_key: parcial.vacante_key } : {}),
  });
  const previo = previoRef || {
    estadoAuto: "idle",
    mensajeAuto: "",
    resultadoAuto: null,
    noCumpleRequisitosInfo: null,
    requiereAccesoManual: null,
    pideDatosPerfil: false,
    pendienteEnviarReal: false,
    jobId: "",
    vacante_key: "",
    startedAt: now,
    origen: "panel",
  };
  const vacKeyFinal = String(parcial.vacante_key || previo.vacante_key || infoVacante?.vacante_key || "").trim();
  const nuevo = {
    ...previo,
    ...parcial,
    vacante_key: vacKeyFinal,
    infoVacante: { ...(previo.infoVacante || {}), ...infoVacante },
    startedAt: parcial.startedAt ?? previo.startedAt ?? now,
    origen: parcial.origen ?? previo.origen ?? "panel",
    updatedAt: now,
  };
  const clavesSet = new Set([
    ...obtenerClavesVacanteLocal(infoVacante),
    ...(previo.infoVacante ? obtenerClavesVacanteLocal(previo.infoVacante) : []),
  ]);
  if (vacKeyFinal) clavesSet.add(vacKeyFinal);
  if (previoRef) {
    for (const [kExist, vExist] of mapa.entries()) {
      if (vExist === previoRef) {
        clavesSet.add(kExist);
      }
    }
  }
  for (const k of clavesSet) {
    if (k) mapa.set(k, nuevo);
  }
  notificarCambioEstadoUsuario(uid);
  notificarTodosSuscriptores();
  return nuevo;
}

/**
 * Lista todas las ejecuciones de automatización visibles para el usuario sin duplicar por alias de clave.
 */
export function listarEjecucionesAutoUsuario(usuarioId, _syncVersion = 0, { incluirChatLote = false } = {}) {
  void _syncVersion;
  const { mapa } = obtenerMapaEjecucionUsuario(usuarioId);
  const vistas = new Set();
  const seenCanon = new Set();
  const resultado = [];
  for (const [claveMapa, est] of mapa.entries()) {
    if (!est || vistas.has(est)) continue;
    vistas.add(est);
    if (!est.estadoAuto || est.estadoAuto === "idle") continue;
    if (!incluirChatLote && est.origen === "chat_lote") continue;
    const info = est.infoVacante || {};
    const keyCanon =
      String(est.vacante_key || "").trim() ||
      obtenerClavesVacanteLocal(info)[0] ||
      String(claveMapa);
    if (seenCanon.has(keyCanon)) continue;
    seenCanon.add(keyCanon);
    const portalKey = resolverPlataformaVacante(info);
    const nombrePortalUi = NOMBRE_PORTAL_POR_KEY[portalKey] || String(info.portal || "TrabajosDiarios");
    resultado.push({
      ...est,
      key: keyCanon,
      portalKey,
      nombrePortalUi,
    });
  }
  resultado.sort((a, b) => Number(a.startedAt || a.updatedAt || 0) - Number(b.startedAt || b.updatedAt || 0));
  return resultado;
}

/**
 * Elimina de la lista visual una ejecución finalizada o todas las que no estén en ejecución (`running`).
 */
export function limpiarEjecucionesAutoUsuario(usuarioId, targetKey = null) {
  const { uid, mapa } = obtenerMapaEjecucionUsuario(usuarioId);
  const aBorrar = [];
  for (const [claveMapa, est] of mapa.entries()) {
    if (!est || est.estadoAuto === "running") continue;
    const info = est.infoVacante || {};
    const keyCanon =
      String(est.vacante_key || "").trim() ||
      obtenerClavesVacanteLocal(info)[0] ||
      String(claveMapa);
    if (!targetKey || keyCanon === targetKey) {
      aBorrar.push(claveMapa);
    }
  }
  if (aBorrar.length === 0) return 0;
  for (const k of aBorrar) {
    mapa.delete(k);
  }
  notificarCambioEstadoUsuario(uid);
  notificarTodosSuscriptores();
  return aBorrar.length;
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
      if (pollersLocalesActivos.has(jid) || estaAutomatizacionCancelada(usuarioId, infoVac, jid)) break;
      await new Promise((r) => setTimeout(r, 900));
      if (pollersLocalesActivos.has(jid) || estaAutomatizacionCancelada(usuarioId, infoVac, jid)) break;
      const poll = await consultarEstadoJobAplicacion(jid, preferredBase);
      if (pollersLocalesActivos.has(jid) || estaAutomatizacionCancelada(usuarioId, infoVac, jid)) break;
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
      if (poll?.cancelado) {
        interrumpirEjecucionAuto(usuarioId, infoVac, jid, poll?.error || "Automatización interrumpida por el usuario.");
        break;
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
          portal: j.nombre_portal || "",
        };
        if (estaAutomatizacionCancelada(uid, infoJob, j.job_id || "")) {
          continue;
        }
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
 * Retorna el estado de bloqueo global si la vacante ya no existe/cerró en su portal (o `null`).
 */
export function obtenerEstadoNoExisteVacante(usuario, item, _syncVersion = 0) {
  void _syncVersion;
  if (!item) return null;
  if (esVacanteAplicada(usuario, item, _syncVersion)) return null;
  const info = extraerInfoVacanteItem(item);
  const claves = obtenerClavesVacanteLocal(info);
  for (const k of claves) {
    const estGlobal = cacheNoExistentesPorClave.get(k);
    if (estGlobal && (estGlobal.no_existe || estGlobal.motivo_codigo === "no_existe")) {
      return estGlobal;
    }
  }
  const estLocal = buscarEstadoLocalVacante(usuario, info);
  if (estLocal && !estLocal.postulada && (estLocal.no_existe || estLocal.motivo_codigo === "no_existe")) {
    return estLocal;
  }
  const p = item?.payload || item || {};
  if (item?.no_existe === true || p?.no_existe === true || p?.motivo_codigo === "no_existe") {
    return {
      vacante_key: claves[0] || "",
      id_oferta: info.idOferta || "",
      bloqueada: true,
      postulada: false,
      imposible: true,
      no_existe: true,
      motivo_codigo: "no_existe",
      mensaje: p?.motivo_no_existe || item?.motivo_no_existe || "Esta vacante ya no existe o cerró en el portal.",
    };
  }
  return null;
}

/**
 * Indica si una tarjeta/vacante está bloqueada por no existir ya en su portal de origen.
 */
export function esVacanteNoExiste(usuario, item, syncVersion = 0) {
  return Boolean(obtenerEstadoNoExisteVacante(usuario, item, syncVersion));
}

/**
 * Guarda el estado de una vacante en caché local y notifica a las tarjetas y mapas suscritos.
 */
export function guardarEstadoLocalVacante(usuarioId, infoVacante, estadoObj) {
  if (!estadoObj) return;
  const uid = String(usuarioId || "").trim();
  const platEst = resolverPlataformaVacante({
    ...(infoVacante || {}),
    nombrePortal: estadoObj.nombre_portal || infoVacante?.portal || "",
    vacante_key: estadoObj.vacante_key || "",
    urlOferta: estadoObj.registro?.url_oferta || infoVacante?.urlOferta || "",
  });
  const claves = [
    ...obtenerClavesVacanteLocal(infoVacante),
    ...(estadoObj.vacante_key ? [estadoObj.vacante_key] : []),
    ...clavesIdConPrefijo(platEst, estadoObj.id_oferta ? String(estadoObj.id_oferta).trim() : "")
  ];

  if (estadoObj.no_existe || estadoObj.motivo_codigo === "no_existe") {
    for (const k of claves) {
      if (k) cacheNoExistentesPorClave.set(k, estadoObj);
    }
    if (claves[0]) {
      registrarDisponibilidadAuto(infoVacante, false);
    }
  }

  if (uid && uid !== "anon" && uid !== "default_user") {
    const cacheUsr = obtenerMapaUsuarioCache(uid);
    for (const k of claves) {
      if (k) cacheUsr.porClave.set(k, estadoObj);
    }
    if (estadoObj.postulada) {
      upsertPostuladaEnCache(cacheUsr, estadoObj, infoVacante);
    }
    notificarCambioEstadoUsuario(uid);
  }
  notificarTodosSuscriptores();
}

/**
 * Devuelve la lista cacheada de todas las vacantes a las que el usuario envió CV.
 */
export function obtenerPostuladasUsuarioCache(usuarioId, _syncVersion = 0) {
  void _syncVersion;
  const uid = String(usuarioId || "").trim();
  if (!uid || uid === "anon" || uid === "default_user") return [];
  const cacheUsr = obtenerMapaUsuarioCache(uid);
  return Array.isArray(cacheUsr?.postuladasLista) ? cacheUsr.postuladasLista : [];
}

/**
 * Actualiza localmente el estado de seguimiento de un CV enviado y notifica a las vistas.
 */
export function actualizarSeguimientoLocalPostulada(usuarioId, itemActualizado) {
  const uid = String(usuarioId || "").trim();
  if (!uid || uid === "anon" || uid === "default_user" || !itemActualizado) return;
  const cacheUsr = obtenerMapaUsuarioCache(uid);
  upsertPostuladaEnCache(cacheUsr, itemActualizado);
  indexarEstadoEnMapa(cacheUsr.porClave, itemActualizado.vacante_key, itemActualizado);
  notificarCambioEstadoUsuario(uid);
  notificarTodosSuscriptores();
}

/**
 * Carga una sola vez por sesión el catálogo global de vacantes ya no existentes (útil también sin login).
 */
export async function asegurarNoExistentesCargados() {
  if (noExistentesCargados) return cacheNoExistentesPorClave;
  if (promesaNoExistentes) return promesaNoExistentes;

  promesaNoExistentes = getVacantesInexistentes()
    .then((data) => {
      const lista = Array.isArray(data?.no_existentes) ? data.no_existentes : [];
      for (const item of lista) {
        indexarEstadoEnMapa(cacheNoExistentesPorClave, item?.vacante_key, item);
      }
      const mapa = data?.mapa_estados || {};
      for (const [k, v] of Object.entries(mapa)) {
        indexarEstadoEnMapa(cacheNoExistentesPorClave, k, v);
      }
      noExistentesCargados = true;
      notificarTodosSuscriptores();
      return cacheNoExistentesPorClave;
    })
    .catch(() => {
      promesaNoExistentes = null;
      return cacheNoExistentesPorClave;
    });
  return promesaNoExistentes;
}

/**
 * Verifica en vivo una vacante individual y bloquea en caché/UI si expiró, cerró o dio 404/410.
 */
export async function verificarExistenciaVacanteEnVivo(usuarioId, item, { forzar = false } = {}) {
  if (!item) return null;
  const info = extraerInfoVacanteItem(item);
  if (!info.urlOferta && !info.urlPostular && !info.idOferta) return null;
  const plat = resolverPlataformaVacante(info);
  if (plat !== "empleateya" && !/^https?:\/\//i.test(info.urlOferta || info.urlPostular || "")) {
    return null;
  }

  const clavePrincipal = obtenerClavesVacanteLocal(info)[0] || "";
  if (!clavePrincipal) return null;
  if (!forzar && clavesVerificadasEnVivo.has(clavePrincipal)) {
    return obtenerEstadoNoExisteVacante({ usuario_id: usuarioId }, item);
  }
  if (verificacionesEnVivoActivas.has(clavePrincipal)) {
    return verificacionesEnVivoActivas.get(clavePrincipal);
  }

  const prom = verificarExistenciaVacante({
    id_oferta: info.idOferta || undefined,
    url_oferta: info.urlOferta || "",
    url_postular: info.urlPostular || "",
    puesto: info.puesto || "",
    empresa: info.empresa || "",
    portal: info.portal || "",
    usuario_id: usuarioId || "default_user",
    forzar,
  })
    .then((res) => {
      clavesVerificadasEnVivo.add(clavePrincipal);
      if (res?.no_existe) {
        const est = res.estado_vacante || {
          vacante_key: res.vacante_key || clavePrincipal,
          id_oferta: info.idOferta || "",
          bloqueada: true,
          postulada: false,
          imposible: true,
          no_existe: true,
          motivo_codigo: "no_existe",
          mensaje: res.motivo || "Esta vacante ya no existe o cerró en el portal.",
        };
        guardarEstadoLocalVacante(usuarioId || "anon", info, est);
        return est;
      }
      return null;
    })
    .catch(() => null)
    .finally(() => {
      verificacionesEnVivoActivas.delete(clavePrincipal);
    });

  verificacionesEnVivoActivas.set(clavePrincipal, prom);
  return prom;
}

/**
 * Verifica en segundo plano (sin bloquear UI y respetando límites) las vacantes visibles tras una búsqueda.
 */
export async function verificarExistenciaListaVisible(usuarioId, items = []) {
  if (!Array.isArray(items) || items.length === 0) return [];
  const pendientes = [];
  for (const item of items) {
    const info = extraerInfoVacanteItem(item);
    const plat = resolverPlataformaVacante(info);
    if (plat === "chiripas") continue;
    if (plat !== "empleateya" && !/^https?:\/\//i.test(info.urlOferta || info.urlPostular || "")) continue;
    const clave = obtenerClavesVacanteLocal(info)[0] || "";
    if (!clave || clavesVerificadasEnVivo.has(clave) || cacheNoExistentesPorClave.has(clave)) continue;
    clavesVerificadasEnVivo.add(clave);
    pendientes.push(item);
    if (pendientes.length >= 18) break;
  }
  if (pendientes.length === 0) return [];

  try {
    const res = await verificarLoteVacantesExistencia(pendientes, usuarioId || "default_user");
    const inexList = Array.isArray(res?.no_existentes) ? res.no_existentes : [];
    for (const est of inexList) {
      if (!est) continue;
      indexarEstadoEnMapa(cacheNoExistentesPorClave, est.vacante_key, est);
      if (usuarioId && usuarioId !== "anon" && usuarioId !== "default_user") {
        const cacheUsr = obtenerMapaUsuarioCache(usuarioId);
        if (cacheUsr) indexarEstadoEnMapa(cacheUsr.porClave, est.vacante_key, est);
      }
    }
    if (inexList.length > 0) {
      notificarCambioEstadoUsuario(usuarioId);
      notificarTodosSuscriptores();
    }
    return inexList;
  } catch {
    return [];
  }
}

/**
 * Carga el estado completo de postulaciones desde `Postulaciones_App` (permite forzar recarga).
 */
export async function asegurarEstadosUsuarioCargados(usuarioId, { forzar = false } = {}) {
  if (!usuarioId) return null;
  const cacheUsr = obtenerMapaUsuarioCache(usuarioId);
  if (!forzar && cacheUsr.cargado) return cacheUsr;
  if (!forzar && cacheUsr.promesa) return cacheUsr.promesa;
  if (forzar) {
    cacheUsr.cargado = false;
    cacheUsr.promesa = null;
  }

  cacheUsr.promesa = getPostulacionesUsuario(usuarioId)
    .then((data) => {
      const mapa = data?.mapa_estados || {};
      for (const [k, v] of Object.entries(mapa)) {
        indexarEstadoEnMapa(cacheUsr.porClave, k, v);
        if (v && (v.no_existe || v.motivo_codigo === "no_existe")) {
          indexarEstadoEnMapa(cacheNoExistentesPorClave, k, v);
        }
      }
      for (const nx of data?.no_existentes || []) {
        indexarEstadoEnMapa(cacheNoExistentesPorClave, nx?.vacante_key, nx);
        if (nx?.vacante_key && !cacheUsr.porClave.has(nx.vacante_key)) {
          indexarEstadoEnMapa(cacheUsr.porClave, nx.vacante_key, nx);
        }
      }
      const listaNorm = [];
      for (const p of data?.postuladas || []) {
        indexarEstadoEnMapa(cacheUsr.porClave, p?.vacante_key, p);
        const norm = normalizarEstadoPostuladaItem(p);
        if (norm) listaNorm.push(norm);
      }
      cacheUsr.postuladasLista = listaNorm;
      noExistentesCargados = true;
      cacheUsr.cargado = true;
      notificarCambioEstadoUsuario(usuarioId);
      notificarTodosSuscriptores();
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
 * Sincroniza un componente React con las postulaciones, bloqueos globales y automatizaciones en tiempo real.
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
    } else {
      asegurarNoExistentesCargados();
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
