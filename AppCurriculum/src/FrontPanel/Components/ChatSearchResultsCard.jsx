import React from "react";
import { FiCheck, FiExternalLink, FiList, FiMapPin, FiSearch, FiZap } from "react-icons/fi";
import { normalizarVacantesBackend } from "./normalizadorFormatos";

/**
 * Renderiza en el Chat IA las vacantes encontradas tras una búsqueda conversacional,
 * permitiendo abrir cada oferta o recargar el lote completo en la lista y mapa.
 */
export default function ChatSearchResultsCard({
  action,
  onSeleccionarVacante,
  onCargarResultados,
}) {
  if (!action || action.tipo !== "resultados_busqueda") return null;

  const destacadas = Array.isArray(action.vacantes_destacadas) ? action.vacantes_destacadas : [];
  const panelRaw = Array.isArray(action.vacantes_panel) ? action.vacantes_panel : [];
  if (destacadas.length === 0 && panelRaw.length === 0) return null;

  const normalizadasPanel = normalizarVacantesBackend(panelRaw);
  const total = Number(action.total || normalizadasPanel.length || destacadas.length);

  const resolverVacanteParaAbrir = (item) => {
    const crudo = item?.vacante_obj || item;
    const matchEnPanel = normalizadasPanel.find(
      (v) =>
        (item?.id_oferta && String(v.payload?.id_oferta) === String(item.id_oferta)) ||
        (item?.url_oferta && v.payload?.url_oferta === item.url_oferta)
    );
    return matchEnPanel || normalizarVacantesBackend([crudo])[0] || crudo;
  };

  return (
    <div className="ia-search-card">
      <div className="ia-search-header">
        <span className="ia-search-title">
          <FiSearch size={13} />
          <span>{`Vacantes encontradas (${total})`}</span>
        </span>
        {(action.query || action.cv_usado) && (
          <span className="ia-search-badge" title={action.query || action.cv_usado}>
            {action.cv_usado || action.query}
          </span>
        )}
      </div>

      <div className="ia-search-list">
        {destacadas.map((item, idx) => {
          const vacNormalizada = resolverVacanteParaAbrir(item);
          const pl = vacNormalizada?.payload || {};
          const metaPartes = [
            pl.Nombre_Empresa || item.empresa || "Confidencial",
            pl.portal || item.portal || "",
            pl.Sueldo || item.sueldo || "A convenir",
          ].filter(Boolean);

          return (
            <div
              key={`${item.id_oferta || idx}-${idx}`}
              className="ia-search-item"
              onClick={() => onSeleccionarVacante && onSeleccionarVacante(vacNormalizada)}
              title="Abrir detalle de esta vacante"
            >
              <div className="ia-search-item-top">
                <span className="ia-search-item-title">{pl.Puesto || item.puesto || "Vacante"}</span>
                <FiExternalLink size={11} className="ia-search-item-link" />
              </div>

              <div className="ia-search-item-meta">
                <span>{metaPartes.join(" · ")}</span>
              </div>

              <div className="ia-search-item-tags">
                <span className="ia-search-mini-chip">
                  <FiMapPin size={10} />
                  <span>{`${pl.Modalidad || item.modalidad || "Presencial"} · ${pl.Ubicacion || item.ubicacion || "RD"}`}</span>
                </span>
                {item.disponible_automatizacion && (
                  <span className="ia-search-mini-chip is-auto">
                    <FiZap size={10} />
                    <span>Auto</span>
                  </span>
                )}
                {item.postulada && (
                  <span className="ia-search-mini-chip is-applied">
                    <FiCheck size={10} />
                    <span>Aplicada</span>
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {normalizadasPanel.length > 0 && onCargarResultados && (
        <div className="ia-search-footer">
          <button
            type="button"
            className="ia-auto-pill-btn is-primary"
            onClick={() => onCargarResultados(normalizadasPanel, action)}
          >
            <FiList size={12} />
            <span>{`Cargar las ${normalizadasPanel.length} en la lista`}</span>
          </button>
        </div>
      )}
    </div>
  );
}
