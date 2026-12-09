/**
 * Construye la lista deduplicada de URLs candidatas (proxy Vite primero, luego backend directo).
 */
function buildCandidateUrls(endpoint, preferredBase = "") {
  const cleanEndpoint = endpoint.startsWith("/") ? endpoint : `/${endpoint}`;
  const isBrowser = typeof window !== "undefined";
  const hostname = isBrowser ? window.location.hostname : "127.0.0.1";

  const bases = [
    preferredBase,
    "",
    "http://127.0.0.1:8000",
    `http://${hostname}:8000`
  ];

  const seen = new Set();
  const urls = [];
  for (const base of bases) {
    if (base === null || base === undefined) continue;
    const fullUrl = `${base}${cleanEndpoint}`;
    if (!seen.has(fullUrl)) {
      seen.add(fullUrl);
      urls.push({ base, url: fullUrl });
    }
  }
  return urls;
}

/**
 * Ejecuta una petición JSON resiliente contra las URLs candidatas sin usar keepalive (evita límite de 64 KiB).
 */
async function requestJsonWithFallback(endpoint, { method = "POST", bodyData = null, maxRounds = 4, onStatusChange = null, preferredBase = "", extraHeaders = {} } = {}) {
  const candidates = buildCandidateUrls(endpoint, preferredBase);
  let lastError = null;

  for (let round = 1; round <= maxRounds; round++) {
    for (const { base, url } of candidates) {
      try {
        if (round > 1 && onStatusChange) {
          onStatusChange(`Esperando respuesta de la IA (procesando consulta, ronda ${round})...`);
        }

        const options = {
          method,
          headers: {
            Accept: "application/json",
            ...(bodyData !== null ? { "Content-Type": "application/json" } : {}),
            ...extraHeaders
          },
          cache: "no-store"
        };
        if (bodyData !== null) {
          options.body = JSON.stringify(bodyData);
        }

        const res = await fetch(url, options);
        if (res.ok) {
          return { data: await res.json(), usedBase: base };
        }

        let errorDetail = `HTTP ${res.status}: ${res.statusText}`;
        try {
          const errJson = await res.json();
          if (errJson.output || errJson.response || errJson.message || errJson.IA_text) {
            return { data: errJson, usedBase: base };
          }
          if (errJson.detail) {
            errorDetail = typeof errJson.detail === "string" ? errJson.detail : JSON.stringify(errJson.detail);
          }
        } catch (_) { }

        const httpErr = new Error(errorDetail);
        httpErr.status = res.status;
        if (res.status >= 400 && res.status < 500) {
          throw httpErr;
        }
        lastError = httpErr;
      } catch (err) {
        lastError = err;
        console.warn(`[Portal IA] Intento a ${url} (ronda ${round}):`, err.message);
        if (err.status >= 400 && err.status < 500) {
          throw err;
        }
      }
    }

    if (round < maxRounds) {
      await new Promise(r => setTimeout(r, 1200));
    }
  }

  throw lastError || new Error("Tiempo de espera agotado.");
}

/**
 * Envía un POST corto/resiliente al backend.
 */
export async function postToBackend(endpoint, bodyData, onStatusChange) {
  const { data } = await requestJsonWithFallback(endpoint, {
    method: "POST",
    bodyData,
    maxRounds: 4,
    onStatusChange
  });
  return data;
}

/**
 * Ejecuta un trabajo asíncrono con endpoint /start y polling en /status/{jobId}.
 */
async function runAsyncJobWithPolling(
  startEndpoint,
  statusBaseEndpoint,
  bodyData,
  onStatusChange,
  {
    pollIntervalMs = 700,
    maxWaitMs = 180000,
    fallbackDirectEndpoint = null,
    getProgressMessage = null,
    isImmediateDone = null,
    preferBackendStage = false,
    onJobStarted = null
  } = {}
) {
  try {
    const startRes = await requestJsonWithFallback(startEndpoint, {
      method: "POST",
      bodyData,
      maxRounds: 3,
      onStatusChange
    });

    const startData = startRes.data;
    if (isImmediateDone ? isImmediateDone(startData) : startData?.status === "done") {
      return { data: startData, usedBase: startRes.usedBase };
    }

    const jobId = startData?.job_id;
    if (!jobId) {
      if (fallbackDirectEndpoint) {
        return { data: await postToBackend(fallbackDirectEndpoint, bodyData, onStatusChange), usedBase: startRes.usedBase };
      }
      throw new Error("El servidor no devolvió job_id.");
    }
    if (typeof onJobStarted === "function") {
      try {
        onJobStarted(startData, startRes.usedBase);
      } catch {
        // Ignorar errores en callback informativo
      }
    }

    const startedAt = Date.now();
    let consecutiveErrors = 0;

    while (Date.now() - startedAt < maxWaitMs) {
      await new Promise(r => setTimeout(r, pollIntervalMs));
      const elapsedSec = Math.floor((Date.now() - startedAt) / 1000);

      if (onStatusChange && getProgressMessage) {
        const msg = getProgressMessage(elapsedSec, null);
        if (msg) onStatusChange(msg);
      }

      try {
        const pollRes = await requestJsonWithFallback(`${statusBaseEndpoint}/${jobId}`, {
          method: "GET",
          maxRounds: 1,
          preferredBase: startRes.usedBase
        });
        consecutiveErrors = 0;

        if (preferBackendStage && onStatusChange && pollRes.data?.etapa && pollRes.data?.status !== "done") {
          onStatusChange(pollRes.data.etapa);
        }

        if (pollRes.data?.status === "done") {
          return { data: pollRes.data, usedBase: startRes.usedBase };
        }
      } catch (err) {
        consecutiveErrors += 1;
        if (err.status === 404 || consecutiveErrors >= 6) {
          throw err;
        }
      }
    }

    throw new Error("Tiempo de espera agotado esperando la respuesta del servidor.");
  } catch (err) {
    if (err.status === 404 && fallbackDirectEndpoint) {
      return { data: await postToBackend(fallbackDirectEndpoint, bodyData, onStatusChange), usedBase: "" };
    }
    throw err;
  }
}

/**
 * Envía una consulta al chat IA mediante trabajo asíncrono + polling corto (<50ms por HTTP)
 * para evitar cortes de conexión o NetworkError en navegadores como Firefox ante búsquedas largas.
 */
export async function postChatPrompt(bodyData, onStatusChange, { pollIntervalMs = 700, maxWaitMs = 180000 } = {}) {
  const { data } = await runAsyncJobWithPolling(
    "/users/Chat_llm/start",
    "/users/Chat_llm/status",
    bodyData,
    onStatusChange,
    {
      pollIntervalMs,
      maxWaitMs,
      fallbackDirectEndpoint: "/users/Chat_llm/",
      isImmediateDone: (d) => Boolean(d?.status === "done" || d?.output || d?.response || d?.message?.content),
      getProgressMessage: (elapsedSec) => {
        if (elapsedSec >= 18) return "Analizando resultados y redactando respuesta...";
        if (elapsedSec >= 6) return "Buscando información en la web y analizando...";
        return null;
      }
    }
  );
  return data;
}

/**
 * Resuelve el enlace de una vacante contra backend/Scrap/vacantes_trabajosdiarios.json.
 */
export async function resolverVacanteJson(vacanteInfo) {
  return await postToBackend("/api/aplicar_automatico/resolver", vacanteInfo);
}

/**
 * Obtiene el mapa cacheable de vacantes ya postuladas con éxito y bloqueadas de un usuario.
 */
export async function getPostulacionesUsuario(usuarioId) {
  const { data } = await requestJsonWithFallback(
    `/api/postulaciones/usuario/${encodeURIComponent(usuarioId)}`,
    {
      method: "GET",
      maxRounds: 2
    }
  );
  return data;
}

/**
 * Ejecuta Pruebas_aplicar_vacantes.py en segundo plano apuntando al link de la vacante seleccionada.
 */
export async function postAplicarAutomatizacion(vacanteInfo, onStatusChange, { onJobStarted = null } = {}) {
  const { data, usedBase } = await runAsyncJobWithPolling(
    "/api/aplicar_automatico/start",
    "/api/aplicar_automatico/status",
    vacanteInfo,
    onStatusChange,
    {
      pollIntervalMs: 800,
      maxWaitMs: 180000,
      preferBackendStage: true,
      onJobStarted,
      getProgressMessage: (elapsedSec) => {
        if (elapsedSec >= 18) return "Inspeccionando formulario de postulación y generando captura...";
        if (elapsedSec >= 6) return "Verificando cuenta y abriendo vacante en Playwright...";
        return "Conectando con el enlace de la vacante...";
      }
    }
  );
  return { ...data, usedBase };
}

/**
 * Consulta las automatizaciones actualmente en cola o ejecución para un usuario autenticado.
 */
export async function obtenerJobsAplicacionActivos(usuarioId) {
  if (!usuarioId) return { ok: true, activos: [] };
  const { data, usedBase } = await requestJsonWithFallback(
    `/api/aplicar_automatico/activos/${encodeURIComponent(usuarioId)}`,
    {
      method: "GET",
      maxRounds: 1
    }
  );
  return { ...(data || {}), usedBase };
}

/**
 * Consulta el estado puntual de un trabajo asíncrono de postulación automática.
 */
export async function consultarEstadoJobAplicacion(jobId, preferredBase = "") {
  const { data, usedBase } = await requestJsonWithFallback(
    `/api/aplicar_automatico/status/${encodeURIComponent(jobId)}`,
    {
      method: "GET",
      maxRounds: 1,
      preferredBase
    }
  );
  return { ...(data || {}), usedBase };
}

/**
 * Solicita al backend verificar acceso al correo para vacantes usando Playwright + IA (Ollama).
 */
export async function postVerificarCorreoVacantes({ correo, password, headless = true }, onStatusChange) {
  const { data } = await runAsyncJobWithPolling(
    "/api/correo_vacantes/verificar/start",
    "/api/correo_vacantes/verificar/status",
    { correo, password, headless },
    onStatusChange,
    {
      pollIntervalMs: 800,
      maxWaitMs: 170000,
      preferBackendStage: true
    }
  );
  return data;
}

/**
 * Consulta qué proveedores OAuth (Google / Microsoft) están configurados en el backend.
 */
export async function getProveedoresOAuth() {
  const { data } = await requestJsonWithFallback("/api/correo_vacantes/oauth/providers", {
    method: "GET",
    maxRounds: 2
  });
  return data;
}

/**
 * Inicia un flujo OAuth 2.0 PKCE en backend y devuelve { flow_id, auth_url, redirect_uri }.
 */
export async function iniciarOAuthCorreoVacantes({ proveedor = "google", correoPersonal, correoSugerido = "" }) {
  const { data, usedBase } = await requestJsonWithFallback("/api/correo_vacantes/oauth/start", {
    method: "POST",
    bodyData: {
      proveedor,
      correo_personal: correoPersonal,
      correo_sugerido: correoSugerido
    },
    maxRounds: 2
  });
  return { ...data, usedBase };
}

/**
 * Consulta el estado de un flujo OAuth activo.
 */
export async function consultarEstadoOAuthCorreo(flowId, preferredBase = "") {
  const { data } = await requestJsonWithFallback(`/api/correo_vacantes/oauth/status/${encodeURIComponent(flowId)}`, {
    method: "GET",
    maxRounds: 1,
    preferredBase
  });
  return data;
}

/**
 * Cancela un flujo OAuth pendiente si el usuario cerró la ventana de autorización.
 */
export async function cancelarOAuthCorreo(flowId, preferredBase = "") {
  const { data } = await requestJsonWithFallback(`/api/correo_vacantes/oauth/cancel/${encodeURIComponent(flowId)}`, {
    method: "POST",
    maxRounds: 1,
    preferredBase
  });
  return data;
}

/**
 * Verifica disponibilidad de nombre_usuario y correo_personal en MongoDB Usuarios_App.
 */
export async function verificarDisponibilidadUsuario({ nombreUsuario, correoPersonal }) {
  const { data } = await requestJsonWithFallback("/api/usuarios/disponibilidad", {
    method: "POST",
    bodyData: {
      nombre_usuario: nombreUsuario,
      correo_personal: correoPersonal
    },
    maxRounds: 2
  });
  return data;
}

/**
 * Guarda el usuario registrado en la colección Usuarios de MongoDB (Usuarios_App).
 */
export async function registrarUsuarioMongo({
  nombreUsuario,
  nombres = "",
  apellidos = "",
  correoPersonal,
  password,
  correoVacantes,
  telefonoWhatsapp = "",
  urlLinkedin = "",
  genero = "",
  fechaNacimiento = "",
  tipoDocumento = "",
  numeroDocumento = "",
  nacionalidad = "",
  provincia = "",
  ciudad = "",
  categoriasInteres = [],
  oauthProveedor = "",
  oauthFlowId = ""
}) {
  const { data } = await requestJsonWithFallback("/api/usuarios/registro", {
    method: "POST",
    bodyData: {
      nombre_usuario: nombreUsuario,
      nombres,
      apellidos,
      correo_personal: correoPersonal,
      password,
      correo_vacantes: correoVacantes,
      telefono_whatsapp: telefonoWhatsapp,
      url_linkedin: urlLinkedin,
      genero,
      fecha_nacimiento: fechaNacimiento,
      tipo_documento: tipoDocumento,
      numero_documento: numeroDocumento,
      nacionalidad,
      provincia,
      ciudad,
      categorias_interes: Array.isArray(categoriasInteres) ? categoriasInteres : [],
      oauth_proveedor: oauthProveedor,
      oauth_flow_id: oauthFlowId
    },
    maxRounds: 2
  });
  return data;
}

/**
 * Actualiza nombres, género, fecha de nacimiento, ubicación o categorías del usuario en MongoDB.
 */
export async function actualizarPerfilDatosUsuario(
  usuarioId,
  {
    nombres,
    apellidos,
    genero,
    fechaNacimiento,
    tipoDocumento,
    numeroDocumento,
    nacionalidad,
    provincia,
    ciudad,
    categoriasInteres,
    telefonoWhatsapp,
    urlLinkedin
  }
) {
  const { data } = await requestJsonWithFallback(
    `/api/usuarios/${encodeURIComponent(usuarioId)}/perfil_datos`,
    {
      method: "PUT",
      bodyData: {
        ...(nombres !== undefined ? { nombres } : {}),
        ...(apellidos !== undefined ? { apellidos } : {}),
        ...(genero !== undefined ? { genero } : {}),
        ...(fechaNacimiento !== undefined ? { fecha_nacimiento: fechaNacimiento } : {}),
        ...(tipoDocumento !== undefined ? { tipo_documento: tipoDocumento } : {}),
        ...(numeroDocumento !== undefined ? { numero_documento: numeroDocumento } : {}),
        ...(nacionalidad !== undefined ? { nacionalidad } : {}),
        ...(provincia !== undefined ? { provincia } : {}),
        ...(ciudad !== undefined ? { ciudad } : {}),
        ...(categoriasInteres !== undefined ? { categorias_interes: categoriasInteres } : {}),
        ...(telefonoWhatsapp !== undefined ? { telefono_whatsapp: telefonoWhatsapp } : {}),
        ...(urlLinkedin !== undefined ? { url_linkedin: urlLinkedin } : {})
      },
      maxRounds: 2
    }
  );
  return data;
}

/**
 * Actualiza el correo para vacantes de un usuario ya registrado en MongoDB.
 */
export async function actualizarCorreoVacantesUsuario(
  usuarioId,
  { correoVacantes, oauthProveedor = "", oauthFlowId = "" }
) {
  const { data } = await requestJsonWithFallback(
    `/api/usuarios/${encodeURIComponent(usuarioId)}/correo_vacantes`,
    {
      method: "PUT",
      bodyData: {
        correo_vacantes: correoVacantes,
        oauth_proveedor: oauthProveedor,
        oauth_flow_id: oauthFlowId
      },
      maxRounds: 2
    }
  );
  return data;
}

/**
 * Inicia sesión verificando email y contraseña en MongoDB Usuarios_App.
 */
export async function loginUsuarioMongo({ email, password }) {
  const { data } = await requestJsonWithFallback("/api/usuarios/login", {
    method: "POST",
    bodyData: { email, password },
    maxRounds: 2
  });
  return data;
}

/**
 * Valida un token de sesión contra MongoDB y devuelve los datos vigentes del usuario.
 */
export async function obtenerUsuarioActual(token) {
  const { data } = await requestJsonWithFallback("/api/usuarios/me", {
    method: "GET",
    maxRounds: 1,
    extraHeaders: {
      Authorization: `Bearer ${token}`
    }
  });
  return data;
}

/**
 * Inicia un flujo OAuth 2.0 de Google exclusivo para iniciar sesión.
 */
export async function iniciarLoginGoogleOAuth() {
  const { data, usedBase } = await requestJsonWithFallback("/api/correo_vacantes/oauth/login/start", {
    method: "POST",
    maxRounds: 2
  });
  return { ...data, usedBase };
}

/**
 * Envía las respuestas del wizard guiado para generar y guardar el CV con Ollama en MongoDB.
 */
export async function generarCurriculumDesdeEntrevista(payload) {
  const { data } = await requestJsonWithFallback("/api/cv/generar_desde_entrevista", {
    method: "POST",
    bodyData: payload,
    maxRounds: 2
  });
  return data;
}

/**
 * Sube un archivo de CV propio (.pdf, .doc, .docx, .txt) para extracción y guardado en MongoDB.
 */
export async function subirCurriculumUsuario(
  usuarioId,
  file,
  { mejorarIa = true, principal = true } = {}
) {
  const uid = encodeURIComponent(usuarioId || "default_user");
  const endpoint = `/api/upload_cv?usuario_id=${uid}&mejorar_ia=${mejorarIa ? "true" : "false"}&principal=${principal ? "true" : "false"}`;
  const candidates = buildCandidateUrls(endpoint);
  let lastError = null;

  for (const { url } of candidates) {
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch(url, {
        method: "POST",
        body: formData
      });
      if (res.ok) {
        return await res.json();
      }
      let detail = `HTTP ${res.status}: ${res.statusText}`;
      try {
        const errJson = await res.json();
        if (errJson?.detail) detail = errJson.detail;
      } catch (_) {}
      const httpErr = new Error(detail);
      httpErr.status = res.status;
      if (res.status >= 400 && res.status < 500) {
        throw httpErr;
      }
      lastError = httpErr;
    } catch (err) {
      lastError = err;
      if (err?.status >= 400 && err?.status < 500) {
        throw err;
      }
    }
  }

  throw lastError || new Error("No se pudo subir el currículum al servidor.");
}

/**
 * Obtiene el estado de plataformas y banderas de datos requeridos del usuario en MongoDB.
 */
export async function obtenerEstadoPlataformasUsuario(usuarioId) {
  const { data } = await requestJsonWithFallback(
    `/api/usuarios/${encodeURIComponent(usuarioId)}/plataformas`,
    {
      method: "GET",
      maxRounds: 1
    }
  );
  return data;
}

/**
 * Obtiene la lista de currículums almacenados del usuario desde MongoDB.
 */
export async function obtenerCurriculumsUsuario(usuarioId = "default_user") {
  const uid = encodeURIComponent((usuarioId || "default_user").trim() || "default_user");
  const { data } = await requestJsonWithFallback(`/api/curriculums?usuario_id=${uid}`, {
    method: "GET",
    maxRounds: 2
  });
  return data;
}
