import React, { useEffect, useRef, useState } from "react";
import {
  FiAlertCircle,
  FiCheck,
  FiChevronDown,
  FiExternalLink,
  FiLoader,
  FiLock,
  FiMail,
  FiRefreshCw,
  FiSend,
  FiSlash,
  FiZap,
} from "react-icons/fi";
import { HiOutlineX } from "react-icons/hi";
import { IoDocumentTextOutline } from "react-icons/io5";
import { useAuth } from "../AuthContext";
import {
  listarEjecucionesAutoUsuario,
  limpiarEjecucionesAutoUsuario,
  useVacantesEstadoSync,
} from "../vacantesEstadoCache";
import {
  abrirChromeManualVacante,
  ejecutarAutomatizacionVacante,
  guardarDatosPerfilYReintentarVacante,
  interrumpirAutomatizacionVacante,
  reconectarOAuthVacante,
} from "../autoApplyRunner";

function PerfilPendienteForm({ ejecucion, usuario, onSubmitPerfil, busy }) {
  const [genero, setGenero] = useState(() => usuario?.genero || "");
  const [fechaNac, setFechaNac] = useState(() => usuario?.fecha_nacimiento || "");
  const [tipoDoc, setTipoDoc] = useState(() => usuario?.tipo_documento || "Cédula");
  const [numeroDoc, setNumeroDoc] = useState("");
  const [nacionalidad, setNacionalidad] = useState(() => usuario?.nacionalidad || "DOMINICANA");
  const esEmpleateYa = ejecucion.portalKey === "empleateya";

  const handleSubmit = (e) => {
    e.preventDefault();
    onSubmitPerfil({
      genero,
      fechaNacimiento: fechaNac,
      tipoDocumento: tipoDoc,
      numeroDocumento: numeroDoc,
      nacionalidad,
    });
  };

  return (
    <form className="ia-auto-status-form" onSubmit={handleSubmit}>
      <select
        aria-label="Género"
        value={genero}
        onChange={(e) => setGenero(e.target.value)}
        required
      >
        <option value="">Género...</option>
        <option value="Masculino">Masculino</option>
        <option value="Femenino">Femenino</option>
      </select>
      <input
        aria-label="Fecha de nacimiento"
        type="date"
        min="1955-01-01"
        max="2010-12-31"
        value={fechaNac}
        onChange={(e) => setFechaNac(e.target.value)}
        required
      />
      {esEmpleateYa && (
        <>
          <select
            aria-label="Tipo de documento"
            value={tipoDoc}
            onChange={(e) => setTipoDoc(e.target.value)}
            required
          >
            <option value="Cédula">Cédula</option>
            <option value="Pasaporte">Pasaporte</option>
          </select>
          <input
            aria-label="Número de documento"
            type="text"
            placeholder={
              usuario?.tiene_numero_documento
                ? `Guardado (${usuario.numero_documento_mascara || "***"})`
                : "Número sin guiones"
            }
            maxLength={30}
            value={numeroDoc}
            onChange={(e) => setNumeroDoc(e.target.value.replace(/[\s-]+/g, ""))}
            required={!usuario?.tiene_numero_documento}
          />
          <input
            aria-label="Nacionalidad"
            type="text"
            placeholder="Nacionalidad (ej. DOMINICANA)"
            maxLength={100}
            value={nacionalidad}
            onChange={(e) => setNacionalidad(e.target.value.toUpperCase())}
            required
          />
        </>
      )}
      <button
        type="submit"
        className="ia-auto-pill-btn is-primary"
        disabled={busy}
      >
        <FiCheck size={12} />
        <span>{busy ? "Guardando..." : "Guardar y continuar"}</span>
      </button>
    </form>
  );
}

function resolverMetaEstadoTab(ej) {
  const estado = ej.estadoAuto || "idle";
  if (estado === "running") {
    return { clase: "is-running", bannerClase: "", etiqueta: "En curso" };
  }
  if (estado === "done") {
    const enviado = Boolean(ej.resultadoAuto?.enviado);
    return {
      clase: "is-ok",
      bannerClase: "status-ok",
      etiqueta: enviado ? "Enviada" : "Pre-envío",
    };
  }
  if (estado === "cancelled") {
    return {
      clase: "is-cancelled",
      bannerClase: "status-cancelled",
      etiqueta: "Detenida",
    };
  }
  return {
    clase: "is-error",
    bannerClase: "status-error",
    etiqueta: "Error",
  };
}

function renderIconoEstado(estado, size = 12) {
  if (estado === "running") return <FiLoader size={size} className="spinner-ruedita" />;
  if (estado === "done") return <FiCheck size={size} color="#10b981" />;
  if (estado === "cancelled") return <FiSlash size={size} color="#ef4444" />;
  return <FiAlertCircle size={size} color="#ef4444" />;
}

/**
 * Muestra dentro del Chat IA el estado en vivo de las postulaciones automáticas (`Vacantes-Auto-Status`),
 * agrupándolas en botones cuando se ejecutan múltiples vacantes simultáneamente y desplegando el
 * detalle/error en forma de pestaña al hacer clic en cada botón.
 */
export default function ChatVacanteStatusCard({
  cvSeleccionado = "automatico",
  onSeleccionarVacante = null,
}) {
  const { usuario, setUsuario, refrescarUsuario } = useAuth();
  const usuarioId = usuario?.usuario_id || "";
  const syncVersion = useVacantesEstadoSync(usuarioId);
  const ejecuciones = listarEjecucionesAutoUsuario(usuarioId, syncVersion);

  const [expandedKey, setExpandedKey] = useState(null);
  const [singleClosedKey, setSingleClosedKey] = useState(null);
  const [busyActions, setBusyActions] = useState({});
  const prevLenRef = useRef(0);
  const tabItemRefs = useRef(new Map());

  useEffect(() => {
    const prevLen = prevLenRef.current;
    if (prevLen <= 1 && ejecuciones.length >= 2) {
      setExpandedKey(null);
      setSingleClosedKey(null);
    } else if (ejecuciones.length === 1) {
      setExpandedKey(null);
    } else if (ejecuciones.length === 0) {
      setExpandedKey(null);
      setSingleClosedKey(null);
    }
    prevLenRef.current = ejecuciones.length;
  }, [ejecuciones.length]);

  useEffect(() => {
    if (expandedKey && !ejecuciones.some((e) => e.key === expandedKey)) {
      setExpandedKey(null);
    }
    if (singleClosedKey && !ejecuciones.some((e) => e.key === singleClosedKey)) {
      setSingleClosedKey(null);
    }
  }, [ejecuciones, expandedKey, singleClosedKey]);

  if (ejecuciones.length === 0) return null;

  const esAgrupadoMultiple = ejecuciones.length >= 2;
  const conteoRun = ejecuciones.filter((e) => e.estadoAuto === "running").length;
  const conteoErr = ejecuciones.filter((e) => e.estadoAuto === "error").length;
  const conteoOk = ejecuciones.filter((e) => e.estadoAuto === "done").length;
  const hayFinalizadas = ejecuciones.some((e) => e.estadoAuto !== "running");

  const setBusy = (key, flag) => {
    setBusyActions((prev) => ({ ...prev, [key]: flag }));
  };

  const handleToggleTab = (key) => {
    const scrollTarget = () => {
      const el = tabItemRefs.current.get(key);
      if (el && typeof el.scrollIntoView === "function") {
        setTimeout(() => {
          el.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }, 40);
      }
    };
    if (!esAgrupadoMultiple) {
      setSingleClosedKey((prev) => {
        const next = prev === key ? null : key;
        if (next === null) scrollTarget();
        return next;
      });
      return;
    }
    setExpandedKey((prev) => {
      const next = prev === key ? null : key;
      if (next === key) scrollTarget();
      return next;
    });
  };

  const resumenBadge =
    conteoRun > 0
      ? `${conteoRun} en curso`
      : conteoErr > 0
        ? ejecuciones.length > 1
          ? `${conteoErr} con error`
          : "Error"
        : conteoOk > 0
          ? ejecuciones.length > 1
            ? `${conteoOk} completadas`
            : "Completada"
          : "Detenida";

  const claseBadge =
    conteoErr > 0 ? "is-error" : conteoRun > 0 ? "is-running" : conteoOk > 0 ? "is-ok" : "is-cancelled";

  return (
    <div id="Chat-Vacantes-Auto-Status" className="ia-lote-card ia-auto-status-card">
      <div className="ia-lote-header">
        <span className="ia-lote-title">
          <FiZap size={13} />
          <span>
            {esAgrupadoMultiple
              ? `Automatizaciones (${ejecuciones.length})`
              : "Estado de automatización"}
          </span>
        </span>
        <div className="ia-auto-status-header-right">
          <span className={`ia-lote-badge ${claseBadge}`}>{resumenBadge}</span>
          {hayFinalizadas && (
            <button
              type="button"
              className="ia-auto-status-clear-btn"
              onClick={() => limpiarEjecucionesAutoUsuario(usuarioId)}
              title="Limpiar estados finalizados"
              aria-label="Limpiar estados finalizados"
            >
              <HiOutlineX size={12} />
            </button>
          )}
        </div>
      </div>

      <div className="ia-auto-status-tabs">
        {ejecuciones.map((ej) => {
          const meta = resolverMetaEstadoTab(ej);
          const abierta = esAgrupadoMultiple ? expandedKey === ej.key : singleClosedKey !== ej.key;
          const puestoTxt = ej.infoVacante?.puesto || "Vacante seleccionada";
          const empresaTxt = ej.infoVacante?.empresa || "";
          const subtitlePartes = [ej.nombrePortalUi, empresaTxt].filter(Boolean);
          const isBusy = Boolean(busyActions[ej.key]);

          return (
            <div
              key={ej.key}
              ref={(el) => {
                if (el) tabItemRefs.current.set(ej.key, el);
                else tabItemRefs.current.delete(ej.key);
              }}
              className={`ia-auto-tab-item ${abierta ? "is-open" : ""} ${meta.clase}`}
            >
              <button
                type="button"
                className={`ia-auto-tab-btn ${abierta ? "is-open" : ""} ${meta.clase}`}
                onClick={() => handleToggleTab(ej.key)}
                aria-expanded={abierta}
                title={puestoTxt}
              >
                <div className="ia-auto-tab-btn-top">
                  <div className="ia-auto-tab-btn-left">
                    <span className="ia-auto-tab-icon">{renderIconoEstado(ej.estadoAuto, 12)}</span>
                    <span className="ia-auto-tab-title">{puestoTxt}</span>
                  </div>
                  <div className="ia-auto-tab-btn-right">
                    <span className={`ia-auto-tab-pill ${meta.clase}`}>{meta.etiqueta}</span>
                    <FiChevronDown
                      size={13}
                      className={`ia-auto-tab-chevron ${abierta ? "is-rotated" : ""}`}
                    />
                  </div>
                </div>
                <div className="ia-auto-tab-btn-meta">
                  <span>
                    {subtitlePartes.join(" · ")}
                    {!abierta && ej.estadoAuto === "error" ? " · Clic para ver el error" : ""}
                  </span>
                </div>
              </button>

              {abierta && (
                <div className={`Vacantes-Auto-Status ia-auto-tab-panel ${meta.bannerClase}`}>
                  <div className="Vacantes-Auto-Status-Header">
                    {renderIconoEstado(ej.estadoAuto, 14)}
                    <span>{ej.mensajeAuto}</span>
                  </div>

                  {ej.resultadoAuto?.cuentaInfo && (
                    <span style={{ color: "var(--accent-color)", fontSize: "11.5px", fontWeight: 500 }}>
                      {ej.resultadoAuto.cuentaInfo}
                    </span>
                  )}

                  {ej.resultadoAuto?.cvUsado?.cv_nombre && (
                    <span style={{ color: "var(--text-secondary)", fontSize: "11.5px" }}>
                      {ej.resultadoAuto.cvUsado.cv_alternativo_seleccionado
                        ? `CV afín elegido por IA: ${ej.resultadoAuto.cvUsado.cv_nombre}`
                        : `CV usado: ${ej.resultadoAuto.cvUsado.cv_nombre}`}
                    </span>
                  )}

                  {ej.resultadoAuto?.correoPreview?.para && (
                    <span style={{ color: "var(--text-secondary)", fontSize: "11.5px" }}>
                      {`Correo ${ej.resultadoAuto.correoPreview.enviado ? "enviado" : "preparado"} para ${ej.resultadoAuto.correoPreview.para} | Asunto: "${ej.resultadoAuto.correoPreview.asunto}" | Adjunto: ${ej.resultadoAuto.correoPreview.adjunto_pdf}`}
                    </span>
                  )}

                  {ej.resultadoAuto?.detalle && (
                    <span style={{ color: "var(--text-secondary)", fontSize: "11.5px" }}>
                      {ej.resultadoAuto.detalle}
                    </span>
                  )}

                  {ej.requiereAccesoManual && (
                    <div className="ia-auto-status-subbox">
                      <div className="ia-auto-status-subbox-title">
                        <FiLock size={13} color="var(--accent-color)" />
                        <span>
                          {ej.requiereAccesoManual.codigo === "perfil_en_uso"
                            ? "Ventana manual de Chrome en uso"
                            : ej.requiereAccesoManual.portalKey === "tuempleord" &&
                                ej.requiereAccesoManual.codigo === "pendiente_validacion_correo"
                              ? "Autoriza Gmail OAuth para enviar tu CV"
                              : `Activar sesión manual en ${ej.requiereAccesoManual.portal || "el portal"}`}
                        </span>
                      </div>
                      <span className="ia-auto-status-subbox-text">
                        {ej.requiereAccesoManual.aviso ||
                          (ej.requiereAccesoManual.codigo === "perfil_en_uso"
                            ? "Completa tu registro/inicio de sesión en Chrome, ciérralo al finalizar y pulsa Reintentar."
                            : ej.requiereAccesoManual.portalKey === "tuempleord" &&
                                ej.requiereAccesoManual.codigo === "pendiente_validacion_correo"
                              ? `Conecta Gmail OAuth con ${ej.requiereAccesoManual.correo || "tu correo"} para enviar tu CV en PDF.`
                              : `Abre Chrome en ${ej.requiereAccesoManual.portal || "el portal"}, completa la verificación manualmente y ciérralo.`)}
                      </span>
                      <div className="ia-auto-status-actions">
                        {ej.requiereAccesoManual.codigo === "pendiente_validacion_correo" && (
                          <button
                            type="button"
                            className="ia-auto-pill-btn is-primary"
                            disabled={isBusy}
                            onClick={async () => {
                              setBusy(ej.key, true);
                              try {
                                await reconectarOAuthVacante({
                                  infoVac: ej.infoVacante,
                                  ofertaObj: ej.ofertaObj || null,
                                  requiereAccesoManual: ej.requiereAccesoManual,
                                  usuario,
                                  setUsuario,
                                  refrescarUsuario,
                                  cvSeleccionado,
                                });
                              } finally {
                                setBusy(ej.key, false);
                              }
                            }}
                          >
                            <FiMail size={12} />
                            <span>{isBusy ? "Autorizando..." : "Reconectar Gmail OAuth"}</span>
                          </button>
                        )}
                        {ej.requiereAccesoManual.portalKey !== "tuempleord" && (
                          <button
                            type="button"
                            className="ia-auto-pill-btn is-primary"
                            disabled={isBusy}
                            onClick={async () => {
                              setBusy(ej.key, true);
                              try {
                                await abrirChromeManualVacante({
                                  infoVac: ej.infoVacante,
                                  requiereAccesoManual: ej.requiereAccesoManual,
                                  usuario,
                                });
                              } finally {
                                setBusy(ej.key, false);
                              }
                            }}
                          >
                            <FiExternalLink size={12} />
                            <span>{`Abrir Chrome (${ej.requiereAccesoManual.portal || ej.nombrePortalUi})`}</span>
                          </button>
                        )}
                        <button
                          type="button"
                          className="ia-auto-pill-btn"
                          disabled={isBusy}
                          onClick={() =>
                            ejecutarAutomatizacionVacante({
                              infoVac: ej.infoVacante,
                              ofertaObj: ej.ofertaObj || null,
                              usuario,
                              setUsuario,
                              refrescarUsuario,
                              cvSeleccionado,
                              enviarReal: Boolean(ej.requiereAccesoManual.pendienteEnviarReal ?? true),
                            })
                          }
                        >
                          <FiRefreshCw size={12} />
                          <span>Reintentar</span>
                        </button>
                      </div>
                    </div>
                  )}

                  {ej.noCumpleRequisitosInfo && (
                    <div className="ia-auto-status-subbox">
                      <div className="ia-auto-status-subbox-title">
                        <IoDocumentTextOutline size={14} color="var(--accent-color)" />
                        <span>Se requiere un currículum afín</span>
                      </div>
                      <span className="ia-auto-status-subbox-text">
                        {`Si ya tienes un CV acorde a esta área, al reintentar la IA actualizará tu perfil en ${ej.nombrePortalUi}.`}
                        {ej.noCumpleRequisitosInfo.cvUsado?.cv_nombre
                          ? ` (Evaluado: ${ej.noCumpleRequisitosInfo.cvUsado.cv_nombre})`
                          : ""}
                      </span>
                      {Array.isArray(ej.noCumpleRequisitosInfo.requisitosFaltantes) &&
                        ej.noCumpleRequisitosInfo.requisitosFaltantes.length > 0 && (
                          <ul className="ia-auto-status-req-list">
                            {ej.noCumpleRequisitosInfo.requisitosFaltantes.map((reqItem, rIdx) => (
                              <li key={rIdx}>{reqItem}</li>
                            ))}
                          </ul>
                        )}
                      <div className="ia-auto-status-actions">
                        <button
                          type="button"
                          className="ia-auto-pill-btn is-primary"
                          onClick={() =>
                            window.dispatchEvent(
                              new CustomEvent("autoempleo:open-section", { detail: { section: "curriculum" } })
                            )
                          }
                        >
                          <IoDocumentTextOutline size={12} />
                          <span>Crear / elegir CV</span>
                        </button>
                        <button
                          type="button"
                          className="ia-auto-pill-btn"
                          onClick={() =>
                            ejecutarAutomatizacionVacante({
                              infoVac: ej.infoVacante,
                              ofertaObj: ej.ofertaObj || null,
                              usuario,
                              setUsuario,
                              refrescarUsuario,
                              cvSeleccionado,
                              enviarReal: true,
                            })
                          }
                        >
                          <FiRefreshCw size={12} />
                          <span>Reintentar</span>
                        </button>
                      </div>
                    </div>
                  )}

                  {ej.pideDatosPerfil && (
                    <PerfilPendienteForm
                      ejecucion={ej}
                      usuario={usuario}
                      busy={isBusy}
                      onSubmitPerfil={async (formData) => {
                        setBusy(ej.key, true);
                        try {
                          await guardarDatosPerfilYReintentarVacante({
                            infoVac: ej.infoVacante,
                            ofertaObj: ej.ofertaObj || null,
                            usuario,
                            setUsuario,
                            refrescarUsuario,
                            cvSeleccionado,
                            enviarReal: Boolean(ej.pendienteEnviarReal ?? true),
                            ...formData,
                          });
                        } finally {
                          setBusy(ej.key, false);
                        }
                      }}
                    />
                  )}

                  {ej.estadoAuto === "done" && ej.resultadoAuto && !ej.resultadoAuto.enviado && (
                    <div className="ia-auto-status-actions">
                      <button
                        type="button"
                        className="ia-auto-pill-btn is-primary"
                        onClick={() =>
                          ejecutarAutomatizacionVacante({
                            infoVac: ej.infoVacante,
                            ofertaObj: ej.ofertaObj || null,
                            usuario,
                            setUsuario,
                            refrescarUsuario,
                            cvSeleccionado,
                            enviarReal: true,
                          })
                        }
                      >
                        <FiSend size={12} />
                        <span>Confirmar envío real</span>
                      </button>
                    </div>
                  )}

                  {(ej.resultadoAuto?.url ||
                    ej.resultadoAuto?.capturaUrl ||
                    ej.estadoAuto === "running" ||
                    ej.ofertaObj ||
                    ej.estadoAuto !== "running") && (
                    <div className="ia-auto-status-footer">
                      <div className="Vacantes-Auto-Links">
                        {ej.resultadoAuto?.url && (
                          <a href={ej.resultadoAuto.url} target="_blank" rel="noopener noreferrer">
                            <span>Abrir vacante</span>
                            <FiExternalLink size={11} />
                          </a>
                        )}
                        {ej.resultadoAuto?.capturaUrl && (
                          <a
                            href={ej.resultadoAuto.capturaUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            <span>
                              {ej.resultadoAuto.enviado && ej.portalKey !== "tuempleord"
                                ? "Captura confirmación"
                                : "Captura pre-envío"}
                            </span>
                            <FiExternalLink size={11} />
                          </a>
                        )}
                      </div>
                      <div className="ia-auto-status-footer-btns">
                        {ej.ofertaObj && typeof onSeleccionarVacante === "function" && (
                          <button
                            type="button"
                            className="ia-auto-pill-btn"
                            onClick={() => onSeleccionarVacante(ej.ofertaObj)}
                          >
                            <span>Ver vacante</span>
                          </button>
                        )}
                        {ej.estadoAuto === "running" ? (
                          <button
                            type="button"
                            className="ia-auto-pill-btn is-danger"
                            onClick={() =>
                              interrumpirAutomatizacionVacante({
                                infoVac: ej.infoVacante,
                                usuario,
                                ejecAct: ej,
                              })
                            }
                          >
                            <FiSlash size={11} />
                            <span>Detener</span>
                          </button>
                        ) : (
                          esAgrupadoMultiple && (
                            <button
                              type="button"
                              className="ia-auto-pill-btn"
                              onClick={() => limpiarEjecucionesAutoUsuario(usuarioId, ej.key)}
                              title="Ocultar esta pestaña"
                            >
                              <HiOutlineX size={11} />
                              <span>Quitar</span>
                            </button>
                          )
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
