import React, { useMemo, useState } from "react";
import { FiChevronDown, FiCheckCircle, FiAlertCircle, FiArrowRight } from "react-icons/fi";
import { IoBulbOutline, IoAnalyticsOutline } from "react-icons/io5";
import { analizarCalidadCv, GUIA_BUEN_CV, VERBOS_SUGERIDOS } from "./cvCalidad";

/**
 * Panel de calidad del CV: puntaje en vivo, diagnóstico accionable y guía de buenas prácticas.
 */
export default function CV_Calidad_Panel({ datos, paginas = 1, onIrSeccion }) {
    const [abierto, setAbierto] = useState(false);
    const [tab, setTab] = useState("diagnostico");
    const [mostrarCumplidos, setMostrarCumplidos] = useState(false);

    const analisis = useMemo(() => analizarCalidadCv(datos, { paginas }), [datos, paginas]);
    const { puntaje, nivel, categorias, pendientes } = analisis;

    const radio = 20;
    const circ = 2 * Math.PI * radio;
    const offset = circ * (1 - puntaje / 100);

    return (
        <section className={`cv-calidad-panel nivel-${nivel.id} ${abierto ? "is-open" : ""}`}>
            <button
                type="button"
                className="cv-calidad-header"
                onClick={() => setAbierto((v) => !v)}
                aria-expanded={abierto}
                title="Ver diagnóstico y guía para un buen currículum"
            >
                <span className="cv-calidad-ring" aria-hidden="true">
                    <svg width="50" height="50" viewBox="0 0 50 50">
                        <circle className="cv-calidad-ring-bg" cx="25" cy="25" r={radio} />
                        <circle
                            className="cv-calidad-ring-fg"
                            cx="25"
                            cy="25"
                            r={radio}
                            strokeDasharray={circ}
                            strokeDashoffset={offset}
                        />
                    </svg>
                    <span className="cv-calidad-ring-num">{puntaje}</span>
                </span>
                <span className="cv-calidad-header-text">
                    <span className="cv-calidad-title">Calidad del CV</span>
                    <span className="cv-calidad-sub">
                        <span className="cv-calidad-nivel">{nivel.texto}</span>
                        <span className="cv-calidad-sep">·</span>
                        {pendientes.length === 0
                            ? "Cumple todas las buenas prácticas"
                            : `${pendientes.length} ${pendientes.length === 1 ? "mejora sugerida" : "mejoras sugeridas"}`}
                    </span>
                </span>
                <FiChevronDown size={16} className="cv-calidad-chevron" />
            </button>

            {abierto && (
                <div className="cv-calidad-body">
                    <div className="cv-calidad-tabs" role="tablist">
                        <button
                            type="button"
                            role="tab"
                            aria-selected={tab === "diagnostico"}
                            className={`cv-calidad-tab ${tab === "diagnostico" ? "active" : ""}`}
                            onClick={() => setTab("diagnostico")}
                        >
                            <IoAnalyticsOutline size={13} /> Diagnóstico
                        </button>
                        <button
                            type="button"
                            role="tab"
                            aria-selected={tab === "guia"}
                            className={`cv-calidad-tab ${tab === "guia" ? "active" : ""}`}
                            onClick={() => setTab("guia")}
                        >
                            <IoBulbOutline size={13} /> Guía de un buen CV
                        </button>
                    </div>

                    {tab === "diagnostico" ? (
                        <div className="cv-calidad-diag">
                            <div className="cv-calidad-cats">
                                {categorias.map((cat) => {
                                    const pct = cat.max ? Math.round((cat.puntos / cat.max) * 100) : 0;
                                    return (
                                        <div className="cv-calidad-cat" key={cat.id}>
                                            <div className="cv-calidad-cat-row">
                                                <span>{cat.titulo}</span>
                                                <span className="cv-calidad-cat-pts">{cat.puntos}/{cat.max}</span>
                                            </div>
                                            <div className="cv-calidad-bar">
                                                <span
                                                    className={`cv-calidad-bar-fill ${pct >= 85 ? "ok" : pct >= 50 ? "mid" : "low"}`}
                                                    style={{ width: `${pct}%` }}
                                                />
                                            </div>
                                        </div>
                                    );
                                })}
                            </div>

                            {pendientes.length > 0 ? (
                                <ul className="cv-calidad-list">
                                    {pendientes.map((p) => (
                                        <li key={p.id} className={`cv-calidad-item sev-${p.severidad}`}>
                                            <FiAlertCircle size={14} className="cv-calidad-item-icon" />
                                            <div className="cv-calidad-item-text">
                                                <span className="cv-calidad-item-msg">{p.mensaje}</span>
                                                <span className="cv-calidad-item-tip">{p.consejo}</span>
                                            </div>
                                            {onIrSeccion && p.seccion && p.seccion !== "formato" && (
                                                <button
                                                    type="button"
                                                    className="cv-calidad-item-go"
                                                    onClick={() => onIrSeccion(p.seccion)}
                                                    title="Ir a la sección"
                                                >
                                                    <FiArrowRight size={13} />
                                                </button>
                                            )}
                                        </li>
                                    ))}
                                </ul>
                            ) : (
                                <div className="cv-calidad-empty">
                                    <FiCheckCircle size={16} /> Tu CV cumple con las buenas prácticas evaluadas.
                                </div>
                            )}

                            <button
                                type="button"
                                className="cv-calidad-toggle-ok"
                                onClick={() => setMostrarCumplidos((v) => !v)}
                            >
                                {mostrarCumplidos ? "Ocultar criterios cumplidos" : "Ver criterios cumplidos"}
                            </button>
                            {mostrarCumplidos && (
                                <ul className="cv-calidad-list cv-calidad-list-ok">
                                    {categorias.flatMap((cat) => cat.checks.filter((c) => c.ok)).map((c) => (
                                        <li key={c.id} className="cv-calidad-item is-ok">
                                            <FiCheckCircle size={14} className="cv-calidad-item-icon" />
                                            <span className="cv-calidad-item-msg">{c.mensaje}</span>
                                        </li>
                                    ))}
                                </ul>
                            )}
                            <p className="cv-calidad-note">
                                Evaluación automática basada en criterios de reclutadores y sistemas ATS. No reemplaza la revisión humana: usa solo datos reales.
                            </p>
                        </div>
                    ) : (
                        <div className="cv-calidad-guia">
                            {GUIA_BUEN_CV.map((g) => (
                                <article className="cv-guia-card" key={g.id}>
                                    <h4 className="cv-guia-title">{g.titulo}</h4>
                                    <p className="cv-guia-text">{g.texto}</p>
                                    {g.ejemplo && (
                                        <div className="cv-guia-ejemplo">
                                            <div className="cv-guia-ej-row antes">
                                                <span className="cv-guia-ej-label">Antes</span>
                                                <span>{g.ejemplo.antes}</span>
                                            </div>
                                            <div className="cv-guia-ej-row despues">
                                                <span className="cv-guia-ej-label">Después</span>
                                                <span>{g.ejemplo.despues}</span>
                                            </div>
                                        </div>
                                    )}
                                    {Array.isArray(g.puntos) && (
                                        <ul className="cv-guia-list">
                                            {g.puntos.map((pt, i) => <li key={i}>{pt}</li>)}
                                        </ul>
                                    )}
                                    {g.id === "xyz" && (
                                        <div className="cv-guia-verbos">
                                            {VERBOS_SUGERIDOS.map((v) => (
                                                <span className="cv-guia-verbo" key={v}>{v}</span>
                                            ))}
                                        </div>
                                    )}
                                </article>
                            ))}
                            <p className="cv-calidad-note">
                                Fuentes: estudio de eye-tracking de The Ladders, fórmula XYZ de Laszlo Bock (Google) y guías de reclutamiento y ATS de Indeed, Adecco y especialistas en CV.
                            </p>
                        </div>
                    )}
                </div>
            )}
        </section>
    );
}
