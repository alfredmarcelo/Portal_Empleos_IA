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
async function requestJsonWithFallback(endpoint, { method = "POST", bodyData = null, maxRounds = 4, onStatusChange = null, preferredBase = "" } = {}) {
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
            ...(bodyData !== null ? { "Content-Type": "application/json" } : {})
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
    preferBackendStage = false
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
 * Ejecuta Pruebas_aplicar_vacantes.py en segundo plano apuntando al link de la vacante seleccionada.
 */
export async function postAplicarAutomatizacion(vacanteInfo, onStatusChange) {
  const { data, usedBase } = await runAsyncJobWithPolling(
    "/api/aplicar_automatico/start",
    "/api/aplicar_automatico/status",
    vacanteInfo,
    onStatusChange,
    {
      pollIntervalMs: 800,
      maxWaitMs: 120000,
      getProgressMessage: (elapsedSec) => {
        if (elapsedSec >= 12) return "Inspeccionando formulario de postulación y generando captura...";
        if (elapsedSec >= 4) return "Abriendo vacante en Playwright con sesión guardada...";
        return "Conectando con el enlace de la vacante...";
      }
    }
  );
  return { ...data, usedBase };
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
      maxWaitMs: 90000,
      preferBackendStage: true
    }
  );
  return data;
}
