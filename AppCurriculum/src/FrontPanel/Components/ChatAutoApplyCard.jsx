import React, { useEffect } from "react";
import { FiAlertCircle, FiCheck, FiExternalLink, FiLoader, FiZap } from "react-icons/fi";
import { IoDocumentTextOutline } from "react-icons/io5";
import { consultarEstadoJobAplicacion } from "../chatTransport";
import { guardarEstadoEjecucionAuto, guardarEstadoLocalVacante } from "../vacantesEstadoCache";

export function useLoteAutoChatPolling(lotesAutoChat, setLotesAutoChat, usuarioId) {
  useEffect(() => {
    const pendientes = Object.values(lotesAutoChat || {}).filter(
      (j) => j && (j.status === "queued" || j.status === "running") && j.job_id
    );
    if (pendientes.length === 0) return;

    let cancelado = false;
    const timer = setTimeout(async () => {
      const resultados = await Promise.allSettled(
        pendientes.map((j) => consultarEstadoJobAplicacion(j.job_id))
      );
      if (cancelado) return;

      setLotesAutoChat((prev) => {
        const next = { ...prev };
        resultados.forEach((resItem, idx) => {
          const orig = pendientes[idx];
          if (resItem.status !== "fulfilled" || !resItem.value) return;
          const poll = resItem.value;
          next[orig.job_id] = { ...orig, ...poll };

          const infoVac = {
            idOferta: orig.id_oferta,
            urlOferta: orig.url_oferta,
            urlPostular: orig.url_postular || "",
            puesto: orig.puesto,
            empresa: orig.empresa,
            portal: orig.nombre_portal,
          };
          if (poll.status !== "done") {
            guardarEstadoEjecucionAuto(usuarioId, infoVac, {
              estadoAuto: "running",
              jobId: orig.job_id,
              vacante_key: orig.vacante_key || "",
              mensajeAuto: poll.etapa || "Automatizando...",
              origen: "chat_lote",
            });
          } else {
            const estBd = poll.estado_vacante_bd || poll.resultado?.estado_vacante_bd || null;
            if (estBd && usuarioId) {
              guardarEstadoLocalVacante(usuarioId, infoVac, estBd);
            }
            const post = poll.resultado?.resultado_postulacion || {};
            const fuePost = Boolean(post.enviado || post.ya_postulada || estBd?.postulada);
            guardarEstadoEjecucionAuto(usuarioId, infoVac, {
              estadoAuto: poll.ok ? "done" : "error",
              jobId: "",
              origen: "chat_lote",
              mensajeAuto: poll.ok
                ? fuePost
                  ? `Postulación enviada para "${orig.puesto}".`
                  : `Vista previa lista para "${orig.puesto}".`
                : estBd?.mensaje || poll.error || "No se pudo completar la postulación.",
            });
          }
        });
        return next;
      });
    }, 1300);

    return () => {
      cancelado = true;
      clearTimeout(timer);
    };
  }, [lotesAutoChat, setLotesAutoChat, usuarioId]);
}

function resolverEstadoVisualJob(job, liveState) {
  const st = liveState || job || {};
  const status = st.status || "queued";
  if (status === "queued" || status === "running") {
    return {
      clase: "is-running",
      etiqueta: st.etapa || (status === "queued" ? "En cola..." : "Automatizando..."),
      icono: "running",
    };
  }
  const post = st.resultado?.resultado_postulacion || {};
  const estBd = st.estado_vacante_bd || st.resultado?.estado_vacante_bd || {};
  const cod = st.codigo_estado || st.resultado?.estado || "";
  if (st.ok) {
    const enviada = Boolean(post.enviado || post.ya_postulada || estBd.postulada);
    return {
      clase: "is-ok",
      etiqueta: enviada ? "Postulación enviada" : "Pre-envío listo",
      icono: "ok",
    };
  }
  if (
    st.requiere_acceso_manual ||
    ["pendiente_validacion_correo", "captcha_registro_requerido", "cuenta_existente_requiere_clave", "perfil_en_uso", "no_cumple_requisitos", "perfil_plataforma_pendiente", "cuenta_en_pausa"].includes(cod)
  ) {
    return {
      clase: "is-warn",
      etiqueta: st.error || st.resultado?.detalle || "Requiere acción",
      icono: "warn",
    };
  }
  return {
    clase: "is-error",
    etiqueta: st.error || st.resultado?.detalle || "No completada",
    icono: "error",
  };
}

export default function ChatAutoApplyCard({
  action,
  lotesEstado = {},
  disabled = false,
  onElegirAlcanceTodos,
  onElegirUnCv,
  onSeleccionarVacante,
}) {
  if (!action || !action.tipo) return null;

  if (action.tipo === "preguntar_alcance_cv") {
    const cvs = Array.isArray(action.cvs) ? action.cvs : [];
    const yaRespondido = Boolean(action.respondido);

    return (
      <div className="ia-auto-actions">
        {!action.solo_elegir_uno && (
          <button
            type="button"
            className="ia-auto-pill-btn is-primary"
            disabled={disabled || yaRespondido}
            onClick={() => onElegirAlcanceTodos && onElegirAlcanceTodos(action)}
          >
            <FiZap size={12} />
            <span>{`Todos mis CVs (${cvs.length})`}</span>
          </button>
        )}
        {cvs.map((cv) => (
          <button
            key={String(cv.id)}
            type="button"
            className="ia-auto-pill-btn"
            disabled={disabled || yaRespondido}
            onClick={() => onElegirUnCv && onElegirUnCv(cv, action)}
            title={cv.profesion || cv.nombre}
          >
            <IoDocumentTextOutline size={12} />
            <span>{`Solo: ${cv.nombre}${cv.principal ? " ★" : ""}`}</span>
          </button>
        ))}
      </div>
    );
  }

  if (action.tipo === "lote_iniciado") {
    const jobs = Array.isArray(action.jobs) ? action.jobs : [];
    const dist = Array.isArray(action.distribucion) ? action.distribucion : [];
    const completados = jobs.filter((j) => {
      const live = lotesEstado[j.job_id];
      return (live?.status || j.status) === "done";
    }).length;

    return (
      <div className="ia-lote-card">
        <div className="ia-lote-header">
          <span className="ia-lote-title">
            <FiZap size={13} />
            <span>{`Lote automático (${completados}/${jobs.length})`}</span>
          </span>
          <span className="ia-lote-badge">
            {completados < jobs.length ? "En curso" : "Finalizado"}
          </span>
        </div>

        {dist.length > 0 && (
          <div className="ia-lote-dist">
            {dist.map((d) => (
              <span key={String(d.cv_id)} className="ia-lote-dist-chip">
                {`${d.cantidad} · ${d.cv_nombre}`}
              </span>
            ))}
          </div>
        )}

        <div className="ia-lote-list">
          {jobs.map((job) => {
            const live = lotesEstado[job.job_id];
            const infoVis = resolverEstadoVisualJob(job, live);
            return (
              <div
                key={job.job_id}
                className="ia-lote-item"
                onClick={() => job.vacante_obj && onSeleccionarVacante && onSeleccionarVacante(job.vacante_obj)}
                title={job.vacante_obj ? "Abrir detalle de esta vacante" : job.puesto}
              >
                <div className="ia-lote-item-top">
                  <span className="ia-lote-item-title">{job.puesto || "Vacante"}</span>
                  {job.vacante_obj && <FiExternalLink size={11} className="ia-lote-item-link" />}
                </div>
                <div className="ia-lote-item-meta">
                  <span>{`${job.nombre_portal || "Portal"} · ${job.cv_nombre || "CV"}${job.afinidad_pct ? ` · ${job.afinidad_pct}%` : ""}`}</span>
                </div>
                <div className={`ia-lote-item-status ${infoVis.clase}`}>
                  {infoVis.icono === "running" && <FiLoader size={12} className="spinner-ruedita" />}
                  {infoVis.icono === "ok" && <FiCheck size={12} />}
                  {(infoVis.icono === "warn" || infoVis.icono === "error") && <FiAlertCircle size={12} />}
                  <span>{infoVis.etiqueta}</span>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  return null;
}
