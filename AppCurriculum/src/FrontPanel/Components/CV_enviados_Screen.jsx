import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  FiCheckCircle,
  FiClock,
  FiExternalLink,
  FiFileText,
  FiMail,
  FiMapPin,
  FiRefreshCw,
  FiSearch,
  FiXCircle,
} from "react-icons/fi";
import { FaMoneyBill } from "react-icons/fa";
import { IoIosBusiness } from "react-icons/io";
import { useAuth } from "../AuthContext";
import { actualizarSeguimientoPostulacion } from "../chatTransport";
import {
  actualizarSeguimientoLocalPostulada,
  asegurarEstadosUsuarioCargados,
  obtenerPostuladasUsuarioCache,
  useVacantesEstadoSync,
} from "../vacantesEstadoCache";
import Map_Vacantes_Seleccionadas_Retiradas from "./Map_Vacantes_Seleccionadas_Retiradas.jsx";
import "./Styles/CV_enviados_styles.css";

const ESTADOS_META = {
  aprobada: { label: "Aprobada", className: "is-aprobada" },
  rechazada: { label: "Rechazada", className: "is-rechazada" },
  sin_respuesta: { label: "Sin respuesta", className: "is-sin-respuesta" },
};

const MODOS_LABEL = {
  postulacion_directa_completada: "Postulación automática en portal",
  campos_extra_post_click: "Postulación completada (formulario extra)",
  enviado_real: "Postulación confirmada en portal",
  enviado: "CV enviado automáticamente",
  ya_postulada: "Postulación verificada en portal",
};

function clavePostulada(item) {
  return String(item?.vacante_key || item?.payload?.id_oferta || item?.id || "");
}

function formatearFechaEnvio(raw) {
  if (!raw) return "Fecha reciente";
  const d = new Date(raw);
  if (Number.isNaN(d.getTime())) return String(raw).slice(0, 16);
  try {
    return d.toLocaleString("es-DO", {
      day: "numeric",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return String(raw).slice(0, 16);
  }
}

function limpiarDescripcionParrafos(raw) {
  if (!raw) return [];
  const txt = String(raw)
    .replace(/<li[^>]*>/gi, "\n• ")
    .replace(/<\/?(?:p|div|ul|ol|li|br|h[1-6])[^>]*>/gi, "\n")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&quot;/gi, '"');
  return txt
    .split(/\n+/)
    .map((line) => line.replace(/\s+/g, " ").trim())
    .filter(Boolean);
}

/**
 * Vista de seguimiento de todos los CVs enviados por el usuario (Aprobadas, Rechazadas, Sin respuestas)
 * con filtrado, inspección detallada y actualización persistente del estado en MongoDB.
 */
export default function CV_enviados_Screen() {
  const { usuario } = useAuth();
  const usuarioId = usuario?.usuario_id || "";
  const syncVersion = useVacantesEstadoSync(usuarioId);

  const [cargando, setCargando] = useState(true);
  const [guardandoSeg, setGuardandoSeg] = useState(false);
  const [busqueda, setBusqueda] = useState("");
  const [filtroPortal, setFiltroPortal] = useState("todos");
  const [filtroVista, setFiltroVista] = useState("todos");
  const [selectedKey, setSelectedKey] = useState(null);
  const [notaDraft, setNotaDraft] = useState("");
  const [feedbackSeg, setFeedbackSeg] = useState(null);
  const viewerRef = useRef(null);

  useEffect(() => {
    let activo = true;
    if (!usuarioId) {
      setCargando(false);
      return;
    }
    setCargando(true);
    asegurarEstadosUsuarioCargados(usuarioId, { forzar: true }).finally(() => {
      if (activo) setCargando(false);
    });
    return () => {
      activo = false;
    };
  }, [usuarioId]);

  const todasPostuladas = useMemo(() => {
    const lista = obtenerPostuladasUsuarioCache(usuarioId, syncVersion);
    return [...lista].sort((a, b) => {
      const ta = Date.parse(a?.fechaEnvio || a?.fecha || "") || 0;
      const tb = Date.parse(b?.fechaEnvio || b?.fecha || "") || 0;
      return tb - ta;
    });
  }, [usuarioId, syncVersion]);

  const portalesDisponibles = useMemo(() => {
    const setPort = new Set();
    for (const item of todasPostuladas) {
      const p = String(item?.portal || "").trim();
      if (p) setPort.add(p);
    }
    return Array.from(setPort).sort();
  }, [todasPostuladas]);

  const filtradas = useMemo(() => {
    const q = busqueda.trim().toLowerCase();
    return todasPostuladas.filter((item) => {
      if (filtroPortal !== "todos" && String(item?.portal || "") !== filtroPortal) {
        return false;
      }
      if (!q) return true;
      const blob = `${item?.puesto || ""} ${item?.empresa || ""} ${item?.portal || ""} ${item?.ubicacion || ""} ${item?.cvNombre || ""}`.toLowerCase();
      return blob.includes(q);
    });
  }, [todasPostuladas, busqueda, filtroPortal]);

  const aprobadas = useMemo(
    () => filtradas.filter((x) => x.estadoSeguimiento === "aprobada"),
    [filtradas]
  );
  const rechazadas = useMemo(
    () => filtradas.filter((x) => x.estadoSeguimiento === "rechazada"),
    [filtradas]
  );
  const sinRespuestas = useMemo(
    () => filtradas.filter((x) => x.estadoSeguimiento !== "aprobada" && x.estadoSeguimiento !== "rechazada"),
    [filtradas]
  );

  const seleccionActual = useMemo(() => {
    if (filtradas.length === 0) return null;
    const encontrada = filtradas.find((x) => clavePostulada(x) === String(selectedKey || ""));
    return encontrada || aprobadas[0] || sinRespuestas[0] || rechazadas[0] || filtradas[0];
  }, [filtradas, selectedKey, aprobadas, sinRespuestas, rechazadas]);

  useEffect(() => {
    if (seleccionActual) {
      setNotaDraft(seleccionActual.notaSeguimiento || "");
    } else {
      setNotaDraft("");
    }
    setFeedbackSeg(null);
  }, [seleccionActual?.vacante_key]);

  const handleRecargar = async () => {
    if (!usuarioId || cargando) return;
    setCargando(true);
    try {
      await asegurarEstadosUsuarioCargados(usuarioId, { forzar: true });
    } finally {
      setCargando(false);
    }
  };

  const handleActualizarSeguimiento = async (nuevoEstado, notaOpcional = undefined) => {
    if (!usuarioId || !seleccionActual || guardandoSeg) return;
    setGuardandoSeg(true);
    setFeedbackSeg(null);
    try {
      const res = await actualizarSeguimientoPostulacion({
        usuarioId,
        vacanteKey: seleccionActual.vacante_key || "",
        idOferta: seleccionActual.payload?.id_oferta || seleccionActual.id_oferta || "",
        estadoSeguimiento: nuevoEstado,
        notaSeguimiento: notaOpcional !== undefined ? notaOpcional : notaDraft,
      });
      if (res?.ok && res?.item) {
        actualizarSeguimientoLocalPostulada(usuarioId, res.item);
        setSelectedKey(clavePostulada(res.item));
        setFeedbackSeg({
          texto: `Marcada como "${ESTADOS_META[nuevoEstado]?.label || nuevoEstado}".`,
          ok: true,
        });
      }
    } catch (err) {
      setFeedbackSeg({
        texto: err?.message || "No se pudo actualizar el seguimiento.",
        ok: false,
      });
    } finally {
      setGuardandoSeg(false);
    }
  };

  const handleSeleccionarTarjeta = (_, k) => {
    setSelectedKey(k);
    if (typeof window !== "undefined" && window.matchMedia("(max-width: 820px)").matches) {
      viewerRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  };

  const plSel = seleccionActual?.payload || {};
  const parrafosDesc = useMemo(
    () => limpiarDescripcionParrafos(plSel.Descripcion || plSel.descripcion || ""),
    [plSel.Descripcion, plSel.descripcion]
  );
  const reqLista = useMemo(() => {
    const raw = plSel.Requisitos || plSel.requisitos;
    if (Array.isArray(raw)) return raw.filter((r) => String(r || "").trim());
    if (typeof raw === "string" && raw.trim()) {
      return raw.split(/\r?\n/).map((r) => r.trim()).filter(Boolean);
    }
    return [];
  }, [plSel.Requisitos, plSel.requisitos]);

  const mostrarColAprobadas = filtroVista === "todos" || filtroVista === "aprobada";
  const mostrarColRechazadas = filtroVista === "todos" || filtroVista === "rechazada";
  const mostrarColSinResp = filtroVista === "todos" || filtroVista === "sin_respuesta";
  const modoUnaColumna = filtroVista !== "todos";

  return (
    <div id="CVs_Container">
      <div className="CV-Top-Bar">
        <div className="CV-Top-Left">
          <h2 className="CV-Screen-Title">CVs enviados</h2>
          <span className="CV-Total-Badge" title="Total de postulaciones registradas">
            {todasPostuladas.length} {todasPostuladas.length === 1 ? "enviado" : "enviados"}
          </span>
        </div>

        <div className="CV-Filter-Tabs" role="tablist" aria-label="Filtrar CVs enviados por estado">
          <button
            type="button"
            className={`CV-Tab-Pill ${filtroVista === "todos" ? "is-active" : ""}`}
            onClick={() => setFiltroVista("todos")}
          >
            Todos ({filtradas.length})
          </button>
          <button
            type="button"
            className={`CV-Tab-Pill is-aprobada ${filtroVista === "aprobada" ? "is-active" : ""}`}
            onClick={() => setFiltroVista("aprobada")}
          >
            Aprobadas ({aprobadas.length})
          </button>
          <button
            type="button"
            className={`CV-Tab-Pill is-rechazada ${filtroVista === "rechazada" ? "is-active" : ""}`}
            onClick={() => setFiltroVista("rechazada")}
          >
            Rechazadas ({rechazadas.length})
          </button>
          <button
            type="button"
            className={`CV-Tab-Pill is-sin-respuesta ${filtroVista === "sin_respuesta" ? "is-active" : ""}`}
            onClick={() => setFiltroVista("sin_respuesta")}
          >
            Sin respuestas ({sinRespuestas.length})
          </button>
        </div>

        <div className="CV-Search-Controls">
          <div className="CV-Search-Box">
            <FiSearch size={14} className="CV-Search-Icon" />
            <input
              type="text"
              className="CV-Search-Input"
              value={busqueda}
              onChange={(e) => setBusqueda(e.target.value)}
              placeholder="Buscar puesto, empresa..."
              aria-label="Buscar CVs enviados"
            />
          </div>

          <select
            className="CV-Portal-Select"
            value={filtroPortal}
            onChange={(e) => setFiltroPortal(e.target.value)}
            aria-label="Filtrar por portal"
          >
            <option value="todos">Todos los portales</option>
            {portalesDisponibles.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>

          <button
            type="button"
            className="CV-Refresh-Btn"
            onClick={handleRecargar}
            disabled={cargando}
            title="Actualizar lista de CVs enviados"
            aria-label="Actualizar CVs enviados"
          >
            <FiRefreshCw size={14} className={cargando ? "cv-spin" : ""} />
          </button>
        </div>
      </div>

      <div className="CV-Main-Split">
        <div
          id="CV_Maps_Container"
          className={modoUnaColumna ? "is-single-col" : ""}
        >
          {mostrarColAprobadas && (
            <div
              id="CV_enviados_container_aprobadas"
              className="CV_enviados_container"
            >
              <div className="CV-Col-Header is-aprobada">
                <span>Aprobadas</span>
                <span className="CV-Col-Count">{aprobadas.length}</span>
              </div>
              <Map_Vacantes_Seleccionadas_Retiradas
                datos={aprobadas}
                selectedKey={seleccionActual ? clavePostulada(seleccionActual) : null}
                emptyText={cargando ? "Cargando..." : "Aún no hay postulaciones aprobadas."}
                onClick={handleSeleccionarTarjeta}
              />
            </div>
          )}

          {mostrarColRechazadas && (
            <div
              id="CV_enviados_container_rechazadas"
              className="CV_enviados_container"
            >
              <div className="CV-Col-Header is-rechazada">
                <span>Rechazadas</span>
                <span className="CV-Col-Count">{rechazadas.length}</span>
              </div>
              <Map_Vacantes_Seleccionadas_Retiradas
                datos={rechazadas}
                selectedKey={seleccionActual ? clavePostulada(seleccionActual) : null}
                emptyText={cargando ? "Cargando..." : "Sin postulaciones rechazadas."}
                onClick={handleSeleccionarTarjeta}
              />
            </div>
          )}

          {mostrarColSinResp && (
            <div
              id="CV_enviados_container_sin_respuesta"
              className="CV_enviados_container"
            >
              <div className="CV-Col-Header is-sin-respuesta">
                <span>Sin respuestas</span>
                <span className="CV-Col-Count">{sinRespuestas.length}</span>
              </div>
              <Map_Vacantes_Seleccionadas_Retiradas
                datos={sinRespuestas}
                selectedKey={seleccionActual ? clavePostulada(seleccionActual) : null}
                emptyText={cargando ? "Cargando tus postulaciones..." : "No hay envíos pendientes por responder."}
                onClick={handleSeleccionarTarjeta}
              />
            </div>
          )}
        </div>

        <div id="CV_ScreenViewer" ref={viewerRef}>
          {!seleccionActual ? (
            <div className="CV-Viewer-Empty">
              <FiFileText size={40} className="CV-Viewer-Empty-Icon" />
              <h3>{cargando ? "Cargando CVs enviados..." : "Ningún CV seleccionado"}</h3>
              <p>
                {todasPostuladas.length === 0 && !cargando
                  ? "Cuando te postules a vacantes manualmente o desde el asistente de IA aparecerán todas aquí."
                  : "Selecciona cualquiera de las postulaciones en la lista para consultar sus detalles y actualizar su estado."}
              </p>
            </div>
          ) : (
            <div className="CV-Viewer-Card">
              <div className="CV-Viewer-Header">
                <div className="CV-Viewer-TitleGroup">
                  <div className="CV-Viewer-Badges">
                    <span className="CV-Portal-Badge">{seleccionActual.portal}</span>
                    <span className={`CV-Status-Badge ${ESTADOS_META[seleccionActual.estadoSeguimiento]?.className || "is-sin-respuesta"}`}>
                      {ESTADOS_META[seleccionActual.estadoSeguimiento]?.label || "Sin respuesta"}
                    </span>
                  </div>
                  <h3 className="CV-Viewer-Title">{seleccionActual.puesto}</h3>
                  <div className="CV-Viewer-Company">
                    <IoIosBusiness size={15} />
                    <span>{seleccionActual.empresa}</span>
                  </div>
                </div>
              </div>

              <div className="CV-Viewer-MetaGrid">
                <div className="CV-Meta-Box">
                  <span className="CV-Meta-Label">
                    <FiClock size={12} /> Fecha de envío
                  </span>
                  <span className="CV-Meta-Value">{formatearFechaEnvio(seleccionActual.fechaEnvio)}</span>
                </div>
                <div className="CV-Meta-Box">
                  <span className="CV-Meta-Label">
                    <FiMapPin size={12} /> Ubicación y modalidad
                  </span>
                  <span className="CV-Meta-Value">
                    {`${seleccionActual.modalidad || "Presencial"} · ${seleccionActual.ubicacion || "RD"}`}
                  </span>
                </div>
                <div className="CV-Meta-Box">
                  <span className="CV-Meta-Label">
                    <FaMoneyBill size={12} /> Sueldo y método
                  </span>
                  <span className="CV-Meta-Value">
                    {`${seleccionActual.sueldo || "A convenir"} · ${MODOS_LABEL[seleccionActual.modo] || "Enviado"}`}
                  </span>
                </div>
                <div className="CV-Meta-Box">
                  <span className="CV-Meta-Label">
                    <FiMail size={12} /> Correo / CV
                  </span>
                  <span className="CV-Meta-Value" title={`${seleccionActual.correoUsado || ""} ${seleccionActual.cvNombre || ""}`.trim()}>
                    {seleccionActual.cvNombre
                      ? `${seleccionActual.cvNombre} (${seleccionActual.correoUsado || "cuenta"})`
                      : (seleccionActual.correoUsado || "Correo configurado")}
                  </span>
                </div>
              </div>

              <div className="CV-Seguimiento-Panel">
                <div className="CV-Seguimiento-Top">
                  <span className="CV-Section-Title">Estado de seguimiento</span>
                  {feedbackSeg && (
                    <span className={`CV-Seguimiento-Feedback ${feedbackSeg.ok ? "" : "is-error"}`.trim()}>
                      {feedbackSeg.texto}
                    </span>
                  )}
                </div>
                <div className="CV-Seguimiento-Btns">
                  <button
                    type="button"
                    disabled={guardandoSeg}
                    className={`CV-Seg-Btn is-aprobada ${seleccionActual.estadoSeguimiento === "aprobada" ? "is-active" : ""}`}
                    onClick={() => handleActualizarSeguimiento("aprobada")}
                  >
                    <FiCheckCircle size={14} /> Aprobada
                  </button>
                  <button
                    type="button"
                    disabled={guardandoSeg}
                    className={`CV-Seg-Btn is-sin-respuesta ${seleccionActual.estadoSeguimiento === "sin_respuesta" ? "is-active" : ""}`}
                    onClick={() => handleActualizarSeguimiento("sin_respuesta")}
                  >
                    <FiClock size={14} /> Sin respuesta
                  </button>
                  <button
                    type="button"
                    disabled={guardandoSeg}
                    className={`CV-Seg-Btn is-rechazada ${seleccionActual.estadoSeguimiento === "rechazada" ? "is-active" : ""}`}
                    onClick={() => handleActualizarSeguimiento("rechazada")}
                  >
                    <FiXCircle size={14} /> Rechazada
                  </button>
                </div>

                <div className="CV-Nota-Row">
                  <input
                    type="text"
                    className="CV-Nota-Input"
                    value={notaDraft}
                    onChange={(e) => setNotaDraft(e.target.value)}
                    placeholder="Agregar nota (ej. entrevista el martes, llamaron, etc.)"
                    aria-label="Nota de seguimiento"
                  />
                  <button
                    type="button"
                    className="CV-Nota-SaveBtn"
                    disabled={guardandoSeg}
                    onClick={() => handleActualizarSeguimiento(seleccionActual.estadoSeguimiento, notaDraft)}
                  >
                    Guardar nota
                  </button>
                </div>
              </div>

              {(parrafosDesc.length > 0 || reqLista.length > 0) && (
                <div className="CV-Viewer-Body">
                  {parrafosDesc.length > 0 && (
                    <div className="CV-Viewer-Section">
                      <span className="CV-Section-Title">Descripción del puesto</span>
                      <div className="CV-Desc-Text">
                        {parrafosDesc.map((p, idx) => (
                          <p key={idx}>{p}</p>
                        ))}
                      </div>
                    </div>
                  )}

                  {reqLista.length > 0 && (
                    <div className="CV-Viewer-Section">
                      <span className="CV-Section-Title">Requisitos</span>
                      <ul className="CV-Req-List">
                        {reqLista.map((r, idx) => (
                          <li key={idx}>{r}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}

              <div className="CV-Viewer-Footer">
                {seleccionActual.urlOferta && (
                  <a
                    href={seleccionActual.urlOferta}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="CV-Action-Btn is-primary"
                  >
                    <FiExternalLink size={14} />
                    <span>Ver oferta en {seleccionActual.portal}</span>
                  </a>
                )}
                {seleccionActual.urlConfirmacion && (
                  <a
                    href={seleccionActual.urlConfirmacion}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="CV-Action-Btn is-secondary"
                  >
                    <FiCheckCircle size={14} />
                    <span>Confirmación del portal</span>
                  </a>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
