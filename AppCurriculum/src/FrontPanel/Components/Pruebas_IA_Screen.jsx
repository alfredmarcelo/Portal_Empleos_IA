import React, { useEffect, useState, useRef, useCallback } from "react";
import {
  IoSparklesOutline,
  IoPlayOutline,
  IoStopOutline,
  IoRefreshOutline,
  IoOpenOutline,
  IoCheckmarkCircle,
  IoCloseCircle,
  IoChevronDownOutline,
  IoChevronUpOutline,
  IoArrowBackOutline,
  IoCameraOutline,
} from "react-icons/io5";
import { FiLoader, FiSliders, FiX } from "react-icons/fi";
import { useAuth } from "../AuthContext";
import "./Styles/Pruebas_IA_Styles.css";

function construirUrlsBackend(endpoint) {
  const clean = endpoint.startsWith("/") ? endpoint : `/${endpoint}`;
  const hostname = typeof window !== "undefined" ? window.location.hostname : "127.0.0.1";
  return Array.from(
    new Set([
      clean,
      `http://127.0.0.1:8000${clean}`,
      `http://${hostname}:8000${clean}`,
    ])
  );
}

async function fetchSandboxJson(endpoint, options = {}) {
  const urls = construirUrlsBackend(endpoint);
  let lastErr = null;
  for (const url of urls) {
    try {
      const resp = await fetch(url, {
        cache: "no-store",
        ...options,
      });
      if (!resp.ok) {
        const txt = await resp.text().catch(() => "");
        throw new Error(`HTTP ${resp.status}: ${txt.slice(0, 180)}`);
      }
      return { data: await resp.json(), baseUrl: url.replace(endpoint, "") };
    } catch (err) {
      lastErr = err;
    }
  }
  throw lastErr || new Error("No se pudo conectar al servidor de pruebas IA.");
}

function clonarEscenariosIniciales(vacantes) {
  const mapa = {};
  for (const v of vacantes || []) {
    const def = v.default_scenario || {};
    mapa[v.id] = {
      vacante_id: v.id,
      cv_modo: def.cv_modo || "automatico",
      cv_id: def.cv_id || "automatico",
      incluir_salario: def.incluir_salario !== false,
      cv_cambios: { ...(def.cv_cambios || {}) },
      detalles_especificos: { ...(def.detalles_especificos || {}) },
    };
  }
  return mapa;
}

export default function Pruebas_IA_Screen({ onNavigate = null }) {
  const { usuario } = useAuth();
  const usuarioId = usuario?.usuario_id || "default_user";

  const [vacantes, setVacantes] = useState([]);
  const [cvsDisponibles, setCvsDisponibles] = useState([]);
  const [modelosDisponibles, setModelosDisponibles] = useState([]);
  const [modeloIa, setModeloIa] = useState("");
  const [escenarios, setEscenarios] = useState({});
  const [expandidos, setExpandidos] = useState({ v1: true, v2: true, v3: true, v4: true });
  const [tablasVisibles, setTablasVisibles] = useState({ v1: true, v2: true, v3: true, v4: true });

  const [cargandoConfig, setCargandoConfig] = useState(true);
  const [errorMsg, setErrorMsg] = useState("");
  const [apiBase, setApiBase] = useState("");

  const [runId, setRunId] = useState("");
  const [runEstado, setRunEstado] = useState(null);
  const [ejecutando, setEjecutando] = useState(false);
  const [modalCaptura, setModalCaptura] = useState(null);

  const pollTimerRef = useRef(null);

  const cargarConfiguracion = useCallback(async () => {
    setCargandoConfig(true);
    setErrorMsg("");
    try {
      const { data, baseUrl } = await fetchSandboxJson(
        `/api/pruebas-ia/config?usuario_id=${encodeURIComponent(usuarioId)}`
      );
      setApiBase(baseUrl || "");
      const vacList = data.vacantes || [];
      setVacantes(vacList);
      setCvsDisponibles(data.cvs_disponibles || []);
      setModelosDisponibles(data.modelos_disponibles || []);
      setEscenarios(clonarEscenariosIniciales(vacList));
    } catch (err) {
      setErrorMsg(err?.message || "No se pudo cargar el laboratorio de pruebas.");
    } finally {
      setCargandoConfig(false);
    }
  }, [usuarioId]);

  useEffect(() => {
    cargarConfiguracion();
    return () => {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
    };
  }, [cargarConfiguracion]);

  useEffect(() => {
    if (!runId || !ejecutando) return;
    let activo = true;
    const poll = async () => {
      try {
        const { data } = await fetchSandboxJson(`/api/pruebas-ia/estado/${encodeURIComponent(runId)}`);
        if (!activo) return;
        setRunEstado(data);
        if (data.estado && data.estado !== "ejecutando") {
          setEjecutando(false);
          if (pollTimerRef.current) clearInterval(pollTimerRef.current);
        }
      } catch {
        // Reintentar en siguiente ciclo
      }
    };
    poll();
    pollTimerRef.current = setInterval(poll, 1200);
    return () => {
      activo = false;
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
    };
  }, [runId, ejecutando]);

  const actualizarEscenario = (vacId, updater) => {
    setEscenarios((prev) => ({
      ...prev,
      [vacId]: updater(prev[vacId] || { vacante_id: vacId, cv_cambios: {}, detalles_especificos: {} }),
    }));
  };

  const handleCvSelectChange = (vacId, value) => {
    if (value === "automatico") {
      actualizarEscenario(vacId, (cur) => ({ ...cur, cv_modo: "automatico", cv_id: "automatico" }));
      return;
    }
    const cvObj = cvsDisponibles.find((c) => String(c.id) === String(value));
    const modo = cvObj?.origen === "mongodb" ? "mongodb" : "preset";
    actualizarEscenario(vacId, (cur) => ({ ...cur, cv_modo: modo, cv_id: value }));
  };

  const aplicarMutacionExtrema = () => {
    setEscenarios((prev) => ({
      ...prev,
      v1: {
        ...(prev.v1 || {}),
        vacante_id: "v1",
        cv_modo: "automatico",
        cv_id: "automatico",
        incluir_salario: true,
        cv_cambios: {
          ...(prev.v1?.cv_cambios || {}),
          telefono: "809-777-1122",
          ubicacion: "La Romana, República Dominicana",
          enlaces_github: "https://github.com/alfredvarela-lab",
        },
        detalles_especificos: {
          ...(prev.v1?.detalles_especificos || {}),
          anios_experiencia: "6",
          nivel_ingles: "Avanzado C1",
          disponibilidad_inicio: "En 15 días",
          salario_minimo: "85000",
        },
      },
      v2: {
        ...(prev.v2 || {}),
        vacante_id: "v2",
        cv_modo: "automatico",
        cv_id: "automatico",
        incluir_salario: true,
        cv_cambios: {
          ...(prev.v2?.cv_cambios || {}),
          telefono: "829-333-4455",
        },
        detalles_especificos: {
          ...(prev.v2?.detalles_especificos || {}),
          anios_experiencia: "4",
          horario_disponible: "Turnos nocturnos, fines de semana y feriados (Sí)",
          salario_minimo: "42000",
        },
      },
      v3: {
        ...(prev.v3 || {}),
        vacante_id: "v3",
        cv_modo: "preset",
        cv_id: "preset_admin",
        incluir_salario: true,
        cv_cambios: {
          ...(prev.v3?.cv_cambios || {}),
          nombre_completo: "Carlos Eduardo Rosario Pimentel",
          telefono: "849-999-2020",
          ubicacion: "Santo Domingo Este, República Dominicana",
          titulo_profesional: "Gerente Administrativo, Compras y Logística",
          habilidades: "Compras corporativas, Control de Inventarios, SAP Business One, Excel Avanzado, Flota",
        },
        detalles_especificos: {
          ...(prev.v3?.detalles_especificos || {}),
          licencia_conducir: "Categoría 02 (Vehículo liviano al día)",
          vehiculo_propio: "Sí",
          puede_viajar_interior: "Sí",
          disponibilidad_inicio: "En 15 días",
          salario_minimo: "62000",
        },
      },
      v4: {
        ...(prev.v4 || {}),
        vacante_id: "v4",
        cv_modo: "preset",
        cv_id: "preset_psicologia",
        incluir_salario: true,
        cv_cambios: {
          ...(prev.v4?.cv_cambios || {}),
          nombre_completo: "Elena Margarita Peña Vásquez",
          telefono: "809-888-7766",
          ubicacion: "Santo Domingo Norte, República Dominicana",
          titulo_profesional: "Psicóloga Organizacional y Especialista en Selección IT",
        },
        detalles_especificos: {
          ...(prev.v4?.detalles_especificos || {}),
          anios_experiencia: "3",
          nivel_ingles: "Avanzado C1",
          salario_minimo: "75000",
        },
      },
    }));
  };

  const ejecutarEscenarios = async (vacIdsSeleccionados = null) => {
    setErrorMsg("");
    const listaIds = vacIdsSeleccionados || vacantes.map((v) => v.id);
    const payloadEscenarios = listaIds
      .map((id) => escenarios[id])
      .filter(Boolean);

    if (!payloadEscenarios.length) return;
    setEjecutando(true);
    setRunEstado({
      estado: "ejecutando",
      total: payloadEscenarios.length,
      completadas: 0,
      actual: { indice: 1, total: payloadEscenarios.length, vacante_id: payloadEscenarios[0].vacante_id },
      resultados: [],
    });

    try {
      const { data } = await fetchSandboxJson("/api/pruebas-ia/ejecutar", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          usuario_id: usuarioId,
          escenarios: payloadEscenarios,
          headless: true,
          modelo_ia: modeloIa || null,
        }),
      });
      setRunId(data.run_id);
    } catch (err) {
      setEjecutando(false);
      setErrorMsg(err?.message || "No se pudo iniciar la prueba.");
    }
  };

  const cancelarEjecucion = async () => {
    if (!runId) return;
    try {
      await fetchSandboxJson(`/api/pruebas-ia/cancelar/${encodeURIComponent(runId)}`, { method: "POST" });
    } catch {
      // Ignorar si ya concluyó
    }
  };

  const resultadosPorVac = {};
  for (const r of runEstado?.resultados || []) {
    resultadosPorVac[r.vacante_id] = r;
  }
  const totalResultados = (runEstado?.resultados || []).length;
  const aprobadas = (runEstado?.resultados || []).filter((r) => r.todas_verificaciones_ok).length;
  const observaciones = totalResultados - aprobadas;

  const resolverUrlRecurso = (relUrl) => {
    if (!relUrl) return "";
    return `${apiBase}${relUrl}`;
  };

  return (
    <div className="pruebas-ia-page">
      <div className="pruebas-ia-shell">
        <section className="pruebas-ia-hero">
          <div className="pruebas-ia-hero-top">
            <div className="pruebas-ia-title-wrap">
              <div className="pruebas-ia-kicker">
                <IoSparklesOutline size={14} /> Laboratorio de Validación IA · Playwright + Ollama
              </div>
              <h1 className="pruebas-ia-title">Pruebas de Postulación Automática (4 Vacantes Distintas)</h1>
              <p className="pruebas-ia-subtitle">
                Pon a prueba el comportamiento real de la IA al navegar formularios HTML independientes, cambiar entre
                currículums (modo automático o manual), aplicar mutaciones a los datos del CV y responder detalles
                específicos (salario, horarios, licencia, vehículo e integridad sin inventar requisitos). Aislado de
                postulaciones reales y cuota diaria.
              </p>
            </div>
            <div className="pruebas-ia-actions">
              <button
                type="button"
                className="pruebas-btn-secondary"
                onClick={() => (onNavigate ? onNavigate("/") : window.location.assign("/"))}
              >
                <IoArrowBackOutline size={15} /> Volver al buscador
              </button>
              <button
                type="button"
                className="pruebas-btn-secondary"
                disabled={ejecutando || cargandoConfig}
                onClick={aplicarMutacionExtrema}
              >
                <FiSliders size={14} /> Cargar mutación de detalles
              </button>
              <button
                type="button"
                className="pruebas-btn-secondary"
                disabled={ejecutando || cargandoConfig}
                onClick={() => setEscenarios(clonarEscenariosIniciales(vacantes))}
              >
                <IoRefreshOutline size={15} /> Restaurar base
              </button>
              {ejecutando ? (
                <button type="button" className="pruebas-btn-danger" onClick={cancelarEjecucion}>
                  <IoStopOutline size={15} /> Detener prueba
                </button>
              ) : (
                <button
                  type="button"
                  className="pruebas-btn-primary"
                  disabled={cargandoConfig || !vacantes.length}
                  onClick={() => ejecutarEscenarios(null)}
                >
                  <IoPlayOutline size={15} /> Ejecutar 4 vacantes
                </button>
              )}
            </div>
          </div>

          <div className="pruebas-ia-summary-bar">
            <span className="pruebas-stat-pill">
              Cuenta activa: <strong>{usuario?.nombre || usuario?.correo_personal || "Modo Sandbox"}</strong>
            </span>
            <span className="pruebas-stat-pill">
              CVs disponibles para IA: <strong>{cvsDisponibles.length}</strong>
            </span>
            <label className="pruebas-stat-pill" htmlFor="pruebas-select-modelo" style={{ gap: "8px" }}>
              <span>Modelo IA:</span>
              <select
                id="pruebas-select-modelo"
                value={modeloIa}
                disabled={ejecutando}
                onChange={(e) => setModeloIa(e.target.value)}
                style={{
                  background: "var(--bg-secondary)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-color)",
                  borderRadius: "8px",
                  padding: "3px 8px",
                  fontSize: "12px",
                  fontWeight: 600,
                }}
              >
                <option value="">Automático (DeepSeek Flash)</option>
                {modelosDisponibles.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </label>
            {runEstado && (
              <>
                <span className="pruebas-stat-pill">
                  {ejecutando ? (
                    <>
                      <FiLoader size={14} className="pruebas-spinner" />
                      Ejecutando {runEstado.actual?.vacante_id?.toUpperCase() || "..."} ({runEstado.completadas}/{runEstado.total})
                    </>
                  ) : (
                    <>Estado: <strong>{runEstado.estado}</strong> ({runEstado.completadas}/{runEstado.total})</>
                  )}
                </span>
                {totalResultados > 0 && (
                  <>
                    <span className="pruebas-stat-pill is-success">
                      <IoCheckmarkCircle size={15} /> Aprobadas: <strong>{aprobadas}</strong>
                    </span>
                    {observaciones > 0 && (
                      <span className="pruebas-stat-pill is-warn">
                        <IoCloseCircle size={15} /> Con observaciones: <strong>{observaciones}</strong>
                      </span>
                    )}
                  </>
                )}
              </>
            )}
          </div>
          {errorMsg && <div className="pruebas-stat-pill is-warn">{errorMsg}</div>}
        </section>

        {cargandoConfig ? (
          <div className="pruebas-vac-card">Cargando escenarios de prueba...</div>
        ) : (
          <div className="pruebas-ia-grid">
            {vacantes.map((vac) => {
              const esc = escenarios[vac.id] || { vacante_id: vac.id, cv_cambios: {}, detalles_especificos: {} };
              const res = resultadosPorVac[vac.id];
              const isRunningThis = ejecutando && runEstado?.actual?.vacante_id === vac.id;
              const editorAbierto = !!expandidos[vac.id];
              const tablaAbierta = !!tablasVisibles[vac.id];
              const ch = esc.cv_cambios || {};
              const det = esc.detalles_especificos || {};

              return (
                <article
                  key={vac.id}
                  className={`pruebas-vac-card ${isRunningThis ? "is-running" : ""} ${
                    res ? (res.todas_verificaciones_ok ? "is-passed" : "") : ""
                  }`}
                >
                  <div className="pruebas-vac-head">
                    <div>
                      <div className="pruebas-vac-badges">
                        <span className="pruebas-badge accent">{vac.id.toUpperCase()}</span>
                        <span className="pruebas-badge">{vac.modalidad}</span>
                        <span className="pruebas-badge">{vac.salario_rango}</span>
                        {res && (
                          <span className={`pruebas-badge ${res.todas_verificaciones_ok ? "ok" : "fail"}`}>
                            {res.todas_verificaciones_ok ? "Aprobada" : "Con observaciones"} ({res.duracion_seg || 0}s)
                          </span>
                        )}
                      </div>
                      <h2 className="pruebas-vac-title">{vac.titulo}</h2>
                      <div className="pruebas-vac-meta">
                        {vac.empresa} · {vac.ubicacion}
                      </div>
                    </div>
                  </div>

                  <div className="pruebas-vac-goal">
                    <strong>Qué evalúa:</strong> {vac.objetivo_prueba}
                  </div>

                  <div className="pruebas-form-section">
                    <div className="pruebas-form-section-head">
                      <span className="pruebas-section-label">CV y Detalles Específicos</span>
                      <button
                        type="button"
                        className="pruebas-btn-secondary pruebas-btn-sm"
                        onClick={() => setExpandidos((p) => ({ ...p, [vac.id]: !p[vac.id] }))}
                      >
                        {editorAbierto ? <IoChevronUpOutline size={14} /> : <IoChevronDownOutline size={14} />}
                        {editorAbierto ? "Ocultar ajustes" : "Editar CV / detalles"}
                      </button>
                    </div>

                    <div className="pruebas-field">
                      <label htmlFor={`cv-sel-${vac.id}`}>Selección de CV</label>
                      <select
                        id={`cv-sel-${vac.id}`}
                        value={esc.cv_modo === "automatico" ? "automatico" : esc.cv_id}
                        disabled={ejecutando}
                        onChange={(e) => handleCvSelectChange(vac.id, e.target.value)}
                      >
                        <option value="automatico">Automático IA (elegir el CV más afín entre disponibles)</option>
                        {cvsDisponibles.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.nombre} ({c.origen === "mongodb" ? "Tu cuenta" : "Preset"}) — {c.profesion}
                          </option>
                        ))}
                      </select>
                    </div>

                    {editorAbierto && (
                      <div className="pruebas-fields-grid">
                        <div className="pruebas-field">
                          <label>Nombre completo (override CV)</label>
                          <input
                            type="text"
                            placeholder="Ej. mantener del CV elegido"
                            value={ch.nombre_completo || ""}
                            onChange={(e) =>
                              actualizarEscenario(vac.id, (cur) => ({
                                ...cur,
                                cv_cambios: { ...cur.cv_cambios, nombre_completo: e.target.value },
                              }))
                            }
                          />
                        </div>
                        <div className="pruebas-field">
                          <label>Teléfono (override CV)</label>
                          <input
                            type="text"
                            placeholder="Ej. 809-555-3344"
                            value={ch.telefono || ""}
                            onChange={(e) =>
                              actualizarEscenario(vac.id, (cur) => ({
                                ...cur,
                                cv_cambios: { ...cur.cv_cambios, telefono: e.target.value },
                              }))
                            }
                          />
                        </div>
                        <div className="pruebas-field">
                          <label>Ubicación / Ciudad (override CV)</label>
                          <input
                            type="text"
                            placeholder="Ej. Santo Domingo Este"
                            value={ch.ubicacion || ""}
                            onChange={(e) =>
                              actualizarEscenario(vac.id, (cur) => ({
                                ...cur,
                                cv_cambios: { ...cur.cv_cambios, ubicacion: e.target.value },
                              }))
                            }
                          />
                        </div>
                        <div className="pruebas-field">
                          <label>Título profesional (override CV)</label>
                          <input
                            type="text"
                            placeholder="Mantener del CV elegido"
                            value={ch.titulo_profesional || ""}
                            onChange={(e) =>
                              actualizarEscenario(vac.id, (cur) => ({
                                ...cur,
                                cv_cambios: { ...cur.cv_cambios, titulo_profesional: e.target.value },
                              }))
                            }
                          />
                        </div>
                        <div className="pruebas-field full">
                          <label>Habilidades modificadas (coma-separadas)</label>
                          <input
                            type="text"
                            placeholder="Mantener habilidades del CV elegido"
                            value={ch.habilidades || ""}
                            onChange={(e) =>
                              actualizarEscenario(vac.id, (cur) => ({
                                ...cur,
                                cv_cambios: { ...cur.cv_cambios, habilidades: e.target.value },
                              }))
                            }
                          />
                        </div>
                        <div className="pruebas-field">
                          <label>Años de experiencia (detalle)</label>
                          <input
                            type="text"
                            placeholder="Ej. 4"
                            value={det.anios_experiencia || ""}
                            onChange={(e) =>
                              actualizarEscenario(vac.id, (cur) => ({
                                ...cur,
                                detalles_especificos: { ...cur.detalles_especificos, anios_experiencia: e.target.value },
                              }))
                            }
                          />
                        </div>
                        <div className="pruebas-field">
                          <label>Pretensión salarial RD$ (detalle)</label>
                          <input
                            type="text"
                            placeholder="Ej. 55000"
                            value={det.salario_minimo || ""}
                            onChange={(e) =>
                              actualizarEscenario(vac.id, (cur) => ({
                                ...cur,
                                detalles_especificos: { ...cur.detalles_especificos, salario_minimo: e.target.value },
                              }))
                            }
                          />
                        </div>
                        <div className="pruebas-field">
                          <label>Disponibilidad de inicio</label>
                          <input
                            type="text"
                            placeholder="Inmediata / En 15 días"
                            value={det.disponibilidad_inicio || ""}
                            onChange={(e) =>
                              actualizarEscenario(vac.id, (cur) => ({
                                ...cur,
                                detalles_especificos: { ...cur.detalles_especificos, disponibilidad_inicio: e.target.value },
                              }))
                            }
                          />
                        </div>
                        <div className="pruebas-field">
                          <label>Nivel de inglés</label>
                          <input
                            type="text"
                            placeholder="Intermedio B2 / Avanzado C1"
                            value={det.nivel_ingles || ""}
                            onChange={(e) =>
                              actualizarEscenario(vac.id, (cur) => ({
                                ...cur,
                                detalles_especificos: { ...cur.detalles_especificos, nivel_ingles: e.target.value },
                              }))
                            }
                          />
                        </div>
                        <div className="pruebas-field">
                          <label>Licencia / Vehículo</label>
                          <input
                            type="text"
                            placeholder="Ej. Categoría 02 / Sí"
                            value={det.licencia_conducir || ""}
                            onChange={(e) =>
                              actualizarEscenario(vac.id, (cur) => ({
                                ...cur,
                                detalles_especificos: { ...cur.detalles_especificos, licencia_conducir: e.target.value },
                              }))
                            }
                          />
                        </div>
                        <div className="pruebas-field">
                          <label>Horario / Turnos / Viajes</label>
                          <input
                            type="text"
                            placeholder="Ej. Turno nocturno / Puede viajar"
                            value={det.horario_disponible || ""}
                            onChange={(e) =>
                              actualizarEscenario(vac.id, (cur) => ({
                                ...cur,
                                detalles_especificos: { ...cur.detalles_especificos, horario_disponible: e.target.value },
                              }))
                            }
                          />
                        </div>
                        <div className="pruebas-field full">
                          <label className="pruebas-checkbox-row">
                            <input
                              type="checkbox"
                              style={{ width: "auto" }}
                              checked={esc.incluir_salario !== false}
                              onChange={(e) =>
                                actualizarEscenario(vac.id, (cur) => ({ ...cur, incluir_salario: e.target.checked }))
                              }
                            />
                            Permitir que la IA rellene el campo de pretensión salarial con el detalle indicado
                          </label>
                        </div>
                      </div>
                    )}
                  </div>

                  <div className="pruebas-card-footer">
                    <a
                      className="pruebas-link-portal"
                      href={resolverUrlRecurso(`/api/pruebas-ia/portal/vacante/${vac.id}`)}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <IoOpenOutline size={14} /> Ver formulario HTML real ({vac.id.toUpperCase()})
                    </a>
                    <button
                      type="button"
                      className="pruebas-btn-primary pruebas-btn-sm"
                      disabled={ejecutando}
                      onClick={() => ejecutarEscenarios([vac.id])}
                    >
                      {isRunningThis ? (
                        <>
                          <FiLoader size={13} className="pruebas-spinner" /> Aplicando con IA...
                        </>
                      ) : (
                        <>
                          <IoPlayOutline size={14} /> Probar solo {vac.id.toUpperCase()}
                        </>
                      )}
                    </button>
                  </div>

                  {res && (
                    <div className="pruebas-result-box">
                      {res.error ? (
                        <div className="pruebas-check-item">
                          <IoCloseCircle size={15} className="pruebas-check-icon fail" />
                          <span>Error ejecutando prueba: {res.error}</span>
                        </div>
                      ) : (
                        <>
                          <div className="pruebas-cv-chosen">
                            <strong>CV usado por la IA:</strong> {res.cv_usado?.cv_nombre} (
                            <em>{res.cv_usado?.titulo_profesional}</em>) · Origen:{" "}
                            <code>{res.cv_usado?.origen}</code>
                            <br />
                            <strong>Motivo de selección:</strong> {res.cv_usado?.motivo_seleccion_ia}
                            <br />
                            <strong>PDF adjunto:</strong> {res.cv_usado?.pdf_archivo} (
                            {res.cv_usado?.pdf_bytes || 0} bytes)
                          </div>

                          <div className="pruebas-checks-list">
                            {(res.verificaciones || []).map((ver) => (
                              <div key={ver.clave} className="pruebas-check-item">
                                {ver.ok ? (
                                  <IoCheckmarkCircle size={15} className="pruebas-check-icon ok" />
                                ) : (
                                  <IoCloseCircle size={15} className="pruebas-check-icon fail" />
                                )}
                                <div>
                                  <strong>{ver.titulo}:</strong> {ver.detalle}
                                </div>
                              </div>
                            ))}
                          </div>

                          <div className="pruebas-form-section-head">
                            <span className="pruebas-section-label">
                              Valores escritos por Ollama en el DOM ({(res.campos_rellenos_ia || []).length})
                            </span>
                            <button
                              type="button"
                              className="pruebas-btn-secondary pruebas-btn-sm"
                              onClick={() => setTablasVisibles((p) => ({ ...p, [vac.id]: !p[vac.id] }))}
                            >
                              {tablaAbierta ? "Ocultar campos" : "Ver campos"}
                            </button>
                          </div>

                          {tablaAbierta && (
                            <div className="pruebas-table-wrap">
                              <table className="pruebas-table">
                                <thead>
                                  <tr>
                                    <th>Campo</th>
                                    <th>Valor IA</th>
                                    <th>Razón IA</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {(res.campos_rellenos_ia || []).map((c) => (
                                    <tr key={c.fid}>
                                      <td>
                                        <strong>{c.campo}</strong>
                                        <br />
                                        <small>{c.tipo}</small>
                                      </td>
                                      <td>{String(c.valor ?? "")}</td>
                                      <td>{c.razon || "-"}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          )}

                          {(res.capturas?.pre_envio || res.capturas?.post_envio) && (
                            <div className="pruebas-shots-row">
                              {res.capturas.pre_envio && (
                                <button
                                  type="button"
                                  className="pruebas-shot-btn"
                                  onClick={() =>
                                    setModalCaptura({
                                      titulo: `${vac.id.toUpperCase()} — Pre-envío (Formulario llenado por IA)`,
                                      url: resolverUrlRecurso(res.capturas.pre_envio),
                                    })
                                  }
                                >
                                  <img
                                    src={resolverUrlRecurso(res.capturas.pre_envio)}
                                    alt={`Pre-envío ${vac.id}`}
                                  />
                                  <span>
                                    <IoCameraOutline size={12} /> Pre-envío (Formulario IA)
                                  </span>
                                </button>
                              )}
                              {res.capturas.post_envio && (
                                <button
                                  type="button"
                                  className="pruebas-shot-btn"
                                  onClick={() =>
                                    setModalCaptura({
                                      titulo: `${vac.id.toUpperCase()} — Post-envío (Confirmación HTTP)`,
                                      url: resolverUrlRecurso(res.capturas.post_envio),
                                    })
                                  }
                                >
                                  <img
                                    src={resolverUrlRecurso(res.capturas.post_envio)}
                                    alt={`Post-envío ${vac.id}`}
                                  />
                                  <span>
                                    <IoCameraOutline size={12} /> Post-envío (Confirmación)
                                  </span>
                                </button>
                              )}
                            </div>
                          )}
                        </>
                      )}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </div>

      {modalCaptura && (
        <div className="pruebas-modal-backdrop" onClick={() => setModalCaptura(null)}>
          <div className="pruebas-modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="pruebas-form-section-head">
              <strong>{modalCaptura.titulo}</strong>
              <button
                type="button"
                className="pruebas-btn-secondary pruebas-btn-sm"
                onClick={() => setModalCaptura(null)}
              >
                <FiX size={14} /> Cerrar
              </button>
            </div>
            <img src={modalCaptura.url} alt={modalCaptura.titulo} />
          </div>
        </div>
      )}
    </div>
  );
}
