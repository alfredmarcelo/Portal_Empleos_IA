import React, { useState, useRef, useEffect, useLayoutEffect } from "react";
import "./Styles/Curriculum_Styles.css";
import { useAuth } from "../AuthContext";
import { IoDocumentTextOutline, IoPersonOutline, IoMailOutline, IoCallOutline, IoLocationOutline, IoBriefcaseOutline, IoSchoolOutline, IoSparklesOutline, IoStarOutline, IoStar, IoLanguageOutline, IoRibbonOutline, IoCodeSlashOutline, IoLinkOutline } from "react-icons/io5";
import { FiPlus, FiTrash2, FiCopy, FiDownload, FiCheck, FiX, FiUploadCloud, FiSave, FiRotateCcw } from "react-icons/fi";
import { SiMongodb } from "react-icons/si";
import { CgSpinner } from "react-icons/cg";
import CV_Calidad_Panel from "./CV_Calidad_Panel";
import { resumenVinetas, VERBOS_SUGERIDOS } from "./cvCalidad";


async function apiFetch(path, options = {}) {
    const isBrowser = typeof window !== "undefined";
    const hostname = isBrowser ? window.location.hostname : "127.0.0.1";
    const cleanPath = path.startsWith("/") ? path : `/${path}`;
    const endpoints = [
        cleanPath,
        `http://127.0.0.1:8000${cleanPath}`,
        `http://${hostname}:8000${cleanPath}`
    ];
    for (const ep of endpoints) {
        try {
            const res = await fetch(ep, options);
            if (res.ok) {
                return await res.json();
            }
        } catch (err) {
            // Continúa al siguiente endpoint de respaldo
        }
    }
    return null;
}

function calcularMejorasBeautify(antesCv, despuesCv) {
    const mejoras = [];
    const a = antesCv?.datos || {};
    const d = despuesCv?.datos || {};
    if (String(d.profesionTitulo || "").trim() !== String(a.profesionTitulo || "").trim() ||
        String(despuesCv?.profesion || "").trim() !== String(antesCv?.profesion || "").trim()) {
        mejoras.push("Titular y encabezado profesional optimizados");
    }
    if (String(d.resumen || "").trim() !== String(a.resumen || "").trim()) {
        mejoras.push("Resumen profesional reestructurado y pulido");
    }
    const expA = Array.isArray(a.experiencia) ? a.experiencia : [];
    const expD = Array.isArray(d.experiencia) ? d.experiencia : [];
    const expEditadas = expD.filter((it, idx) =>
        String(it?.descripcion || "").trim() !== String(expA[idx]?.descripcion || "").trim() ||
        String(it?.puesto || "").trim() !== String(expA[idx]?.puesto || "").trim()
    ).length;
    if (expEditadas > 0) {
        mejoras.push(`Experiencia laboral mejorada en ${expEditadas} puesto(s)`);
    }
    const habA = JSON.stringify((a.habilidades || []).map(x => String(x || "").trim()));
    const habD = JSON.stringify((d.habilidades || []).map(x => String(x || "").trim()));
    if (habA !== habD) {
        mejoras.push("Habilidades estandarizadas y deduplicadas");
    }
    if ((d.certificaciones || []).length > (a.certificaciones || []).length) {
        mejoras.push("Certificaciones y cursos organizados en su sección");
    }
    if ((d.idiomas || []).length > (a.idiomas || []).length) {
        mejoras.push("Idiomas extraídos y organizados");
    }
    if (JSON.stringify(d.proyectos || []) !== JSON.stringify(a.proyectos || []) && (d.proyectos || []).length > 0) {
        mejoras.push("Proyectos destacados reestructurados");
    }
    if (JSON.stringify(d.enlaces || {}) !== JSON.stringify(a.enlaces || {})) {
        mejoras.push("Enlaces profesionales organizados");
    }
    return mejoras;
}

function generarCvVacio() {
    return {
        id: Date.now(),
        nombre: "Nuevo Curriculum",
        profesion: "Sin definir",
        fecha: new Date().toLocaleDateString("es-DO", { day: "numeric", month: "short", year: "numeric" }),
        principal: false,
        formato: "harvard",
        datos: {
            nombreCompleto: "",
            profesionTitulo: "",
            email: "",
            telefono: "",
            ubicacion: "",
            resumen: "",
            habilidades: [],
            experiencia: [{ puesto: "", empresa: "", periodo: "", descripcion: "" }],
            educacion: [{ titulo: "", institucion: "", periodo: "" }],
            certificaciones: [],
            idiomas: [],
            proyectos: [],
            enlaces: { linkedin: "", github: "", portafolio: "" }
        }
    };
}

function parsearAnioFin(periodo) {
    if (!periodo || typeof periodo !== "string") return 0;
    const str = periodo.toLowerCase().trim();
    if (str.includes("presente") || str.includes("actual") || str.includes("currently")) {
        return 9999;
    }
    const matches = str.match(/\b(19\d{2}|20\d{2})\b/g);
    if (!matches || matches.length === 0) return 0;
    return parseInt(matches[matches.length - 1], 10);
}

function ordenarCronologicoInverso(lista) {
    if (!Array.isArray(lista)) return [];
    return [...lista].sort((a, b) => {
        const anioA = parsearAnioFin(a?.periodo);
        const anioB = parsearAnioFin(b?.periodo);
        return anioB - anioA;
    });
}

function normalizarCvRecibido(raw, fallbackId) {
    const base = generarCvVacio();
    if (!raw || typeof raw !== "object") return base;
    const d = raw.datos && typeof raw.datos === "object" ? raw.datos : {};
    const enlaces = d.enlaces && typeof d.enlaces === "object" ? d.enlaces : {};
    const exp = Array.isArray(d.experiencia)
        ? d.experiencia.map((e) => ({
            puesto: String(e?.puesto || "").trim(),
            empresa: String(e?.empresa || "").trim(),
            periodo: String(e?.periodo || "").trim(),
            descripcion: String(e?.descripcion || "").trim(),
        })).filter((e) => e.puesto || e.empresa || e.descripcion || e.periodo)
        : [];
    const edu = Array.isArray(d.educacion)
        ? d.educacion.map((ed) => ({
            titulo: String(ed?.titulo || "").trim(),
            institucion: String(ed?.institucion || "").trim(),
            periodo: String(ed?.periodo || "").trim(),
        })).filter((ed) => ed.titulo || ed.institucion || ed.periodo)
        : [];
    const certs = Array.isArray(d.certificaciones)
        ? d.certificaciones.map((c) => ({
            titulo: String(c?.titulo || c?.nombre || "").trim(),
            institucion: String(c?.institucion || c?.emisor || "").trim(),
            periodo: String(c?.periodo || "").trim(),
        })).filter((c) => c.titulo || c.institucion)
        : [];
    const idiomas = Array.isArray(d.idiomas)
        ? d.idiomas.map((i) => (typeof i === "string"
            ? { idioma: i.trim(), nivel: "" }
            : { idioma: String(i?.idioma || i?.nombre || "").trim(), nivel: String(i?.nivel || "").trim() }
        )).filter((i) => i.idioma)
        : [];
    const proyectos = Array.isArray(d.proyectos)
        ? d.proyectos.map((p) => ({
            nombre: String(p?.nombre || p?.titulo || "").trim(),
            rol: String(p?.rol || p?.tecnologias || "").trim(),
            periodo: String(p?.periodo || "").trim(),
            descripcion: String(p?.descripcion || "").trim(),
        })).filter((p) => p.nombre || p.descripcion)
        : [];
    const habilidades = Array.isArray(d.habilidades)
        ? d.habilidades.map((h) => String(h || "").trim()).filter(Boolean)
        : [];

    return {
        ...base,
        ...raw,
        id: raw.id || fallbackId || Date.now(),
        nombre: String(raw.nombre || base.nombre).trim(),
        profesion: String(raw.profesion || d.profesionTitulo || "Profesional").trim(),
        fecha: raw.fecha || base.fecha,
        principal: Boolean(raw.principal),
        formato: raw.formato || "harvard",
        datos: {
            nombreCompleto: String(d.nombreCompleto || "").trim(),
            profesionTitulo: String(d.profesionTitulo || "").trim(),
            email: String(d.email || "").trim(),
            telefono: String(d.telefono || "").trim(),
            ubicacion: String(d.ubicacion || "").trim(),
            resumen: String(d.resumen || "").trim(),
            habilidades,
            experiencia: exp.length > 0 ? exp : [{ puesto: "", empresa: "", periodo: "", descripcion: "" }],
            educacion: edu.length > 0 ? edu : [{ titulo: "", institucion: "", periodo: "" }],
            certificaciones: certs,
            idiomas,
            proyectos,
            enlaces: {
                linkedin: String(enlaces.linkedin || "").trim(),
                github: String(enlaces.github || "").trim(),
                portafolio: String(enlaces.portafolio || "").trim(),
            },
        },
    };
}

function dividirBulletsEntrada(descripcion) {
    const bullets = descripcion
        ? String(descripcion)
            .split("\n")
            .map((l) => l.replace(/^[•\-\*]\s*/, "").trim())
            .filter(Boolean)
        : [];
    if (bullets.length <= 4) {
        return { headBullets: bullets, extraChunks: [] };
    }
    const extraChunks = [];
    for (let idx = 3; idx < bullets.length; idx += 3) {
        extraChunks.push(bullets.slice(idx, idx + 3));
    }
    return { headBullets: bullets.slice(0, 3), extraChunks };
}

function construirCssExportacion(formato) {
    const isCrono = formato === "cronologico";
    const isFuncional = formato === "funcional";
    const sheetPrintRules = `
@page {
    size: letter portrait;
    margin: 12mm 14mm;
}
*, *::before, *::after {
    box-sizing: border-box;
}
.cv-sheet-wrapper {
    display: block;
    width: 100%;
    margin: 0;
    padding: 0;
}
.cv-sheet-wrapper:not(:last-child) {
    page-break-after: always;
    break-after: page;
}
.cv-sheet {
    display: block;
    width: 100%;
    max-width: 100%;
    min-height: 0 !important;
    height: auto !important;
    padding: 0;
    margin: 0;
    border: 0;
    box-shadow: none;
    background: #ffffff;
}
.cv-sheet-content {
    display: flex;
    flex-direction: column;
    gap: 0;
    width: 100%;
}
.cv-block { width: 100%; }
.cv-block-header { margin-bottom: 8pt; }
.cv-block-section { margin-top: 8pt; }
.cv-block-cont { margin-top: 0; }
.cv-sheet-content > .cv-block:first-child { margin-top: 0; }
.cv-sheet-page-label { display: none !important; }
`;

    if (isCrono) {
        return `${sheetPrintRules}
html, body {
    margin: 0;
    padding: 0;
    background: #ffffff;
    color: #0f172a;
    font-family: var(--font-body);
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
}
.cronologico-doc { width: 100%; max-width: 100%; margin: 0 auto; padding: 0; }
.crono-header { border-bottom: 1.5pt solid #cbd5e1; padding-bottom: 6pt; margin-bottom: 4pt; }
.crono-name { font-size: 20pt; font-weight: 800; letter-spacing: -0.3pt; color: #0f172a; margin: 0 0 2pt 0; line-height: 1.15; }
.crono-subheading { font-size: 11.5pt; font-weight: 600; color: #2563eb; margin: 0 0 3pt 0; }
.crono-contact { display: flex; flex-wrap: wrap; align-items: center; gap: 8pt; font-size: 10pt; color: #475569; margin-top: 3pt; }
.crono-contact-item { display: inline-flex; align-items: center; gap: 3pt; color: #475569; }
.crono-section { margin: 0; }
.crono-section-header { display: flex; align-items: center; gap: 5pt; border-bottom: 1pt solid #cbd5e1; padding-bottom: 2pt; margin-bottom: 5pt; }
.crono-section-bar { width: 3pt; height: 11pt; background-color: #2563eb; border-radius: 1pt; display: inline-block; }
.crono-section-title { font-size: 11.5pt; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5pt; color: #0f172a; margin: 0; }
.crono-summary { font-size: 10.5pt; line-height: 1.38; color: #334155; margin: 0; text-align: justify; }
.crono-timeline { padding-left: 11pt; border-left: 1.5pt solid #cbd5e1; margin-left: 3pt; display: flex; flex-direction: column; gap: 0; }
.crono-entry { page-break-inside: avoid; break-inside: avoid; position: relative; padding-bottom: 6pt; }
.crono-entry::before { content: ""; position: absolute; left: -15.5pt; top: 3.5pt; width: 6pt; height: 6pt; border-radius: 50%; background-color: #2563eb; border: 1pt solid #ffffff; }
.crono-entry.crono-entry-cont::before { display: none; }
.crono-entry-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 6pt; }
.crono-entry-titles { display: flex; flex-direction: column; gap: 1pt; }
.crono-entry-role { font-size: 10.5pt; font-weight: 700; color: #0f172a; }
.crono-entry-company { font-size: 10pt; font-weight: 600; color: #475569; }
.crono-date-badge { padding: 1.5pt 6pt; border-radius: 3pt; background-color: #f1f5f9; border: 0.5pt solid #cbd5e1; font-size: 9.5pt; font-weight: 600; color: #1e293b; white-space: nowrap; }
.crono-bullets { margin: 2pt 0 0 0; padding-left: 13pt; list-style-type: disc; }
.crono-bullets li { font-size: 10.5pt; line-height: 1.36; color: #334155; margin-bottom: 2pt; text-align: justify; }
.crono-skills-container { display: flex; flex-wrap: wrap; gap: 4pt; margin-top: 2pt; }
.crono-skill-pill { padding: 2pt 7pt; border: 0.5pt solid #cbd5e1; background-color: #f8fafc; border-radius: 10pt; font-size: 9.5pt; font-weight: 500; color: #1e293b; }
`;
    }

    if (isFuncional) {
        return `${sheetPrintRules}
html, body {
    margin: 0;
    padding: 0;
    background: #ffffff;
    color: #0f172a;
    font-family: var(--font-body);
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
}
.funcional-doc { width: 100%; max-width: 100%; margin: 0 auto; padding: 0; }
.funcional-header { border-bottom: 2pt solid #0284c7; padding-bottom: 6pt; margin-bottom: 4pt; }
.funcional-name { font-size: 20pt; font-weight: 800; letter-spacing: -0.3pt; color: #0f172a; margin: 0 0 2pt 0; line-height: 1.15; }
.funcional-subheading { font-size: 11.5pt; font-weight: 600; color: #0284c7; margin: 0 0 3pt 0; }
.funcional-contact-bar { display: flex; flex-wrap: wrap; gap: 8pt; font-size: 10pt; color: #475569; margin-top: 2pt; }
.funcional-contact-item { display: inline-flex; align-items: center; gap: 3pt; }
.funcional-section { margin: 0; }
.funcional-section-header { border-bottom: 1pt solid #cbd5e1; padding-bottom: 2pt; margin-bottom: 5pt; }
.funcional-section-title { font-size: 11.5pt; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5pt; color: #0f172a; border-left: 2.5pt solid #0284c7; padding-left: 5pt; margin: 0; }
.funcional-summary { font-size: 10.5pt; line-height: 1.38; color: #334155; margin: 0; text-align: justify; }
.funcional-skills-grid { display: flex; flex-wrap: wrap; gap: 4pt; margin-top: 2pt; }
.funcional-skill-card { display: inline-flex; align-items: center; gap: 3pt; padding: 2pt 7pt; background-color: #f0f9ff; border: 0.5pt solid #bae6fd; border-radius: 3pt; font-size: 9.5pt; font-weight: 600; color: #0369a1; }
.funcional-skill-bullet { color: #0284c7; font-size: 6.5pt; }
.funcional-experience-list { display: flex; flex-direction: column; gap: 5pt; }
.funcional-entry { page-break-inside: avoid; break-inside: avoid; padding-bottom: 6pt; }
.funcional-entry-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 6pt; }
.funcional-entry-title-wrap { display: flex; flex-direction: column; gap: 1pt; }
.funcional-entry-role { font-size: 10.5pt; font-weight: 700; color: #0f172a; }
.funcional-entry-company { font-size: 10pt; font-weight: 600; color: #475569; }
.funcional-date { padding: 1.5pt 6pt; border-radius: 3pt; background-color: #f8fafc; border: 0.5pt solid #cbd5e1; font-size: 9.5pt; font-weight: 600; color: #334155; white-space: nowrap; }
.funcional-bullets { margin: 2pt 0 0 0; padding-left: 13pt; list-style-type: disc; }
.funcional-bullets li { font-size: 10.5pt; line-height: 1.36; color: #334155; margin-bottom: 2pt; text-align: justify; }
.funcional-edu-grid { display: flex; flex-direction: column; gap: 4pt; }
.funcional-edu-item { display: flex; justify-content: space-between; align-items: baseline; font-size: 10.5pt; padding-bottom: 4pt; }
.funcional-edu-degree { font-weight: 700; color: #0f172a; }
.funcional-edu-school { color: #475569; font-size: 9.5pt; margin-left: 4pt; }
.funcional-edu-date { font-style: italic; color: #64748b; font-size: 9.5pt; }
`;
    }

    return `${sheetPrintRules}
html, body {
    margin: 0;
    padding: 0;
    background: #ffffff;
    color: #000000;
    font-family: "Times New Roman", Times, "Georgia", Garamond, serif;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
}
.harvard-doc { width: 100%; max-width: 100%; margin: 0 auto; padding: 0; font-family: "Times New Roman", Times, "Georgia", Garamond, serif; }
.harvard-header { text-align: center; margin-bottom: 4pt; }
.harvard-name { font-family: "Times New Roman", Times, "Georgia", Garamond, serif; font-size: 20pt; font-weight: 700; text-transform: uppercase; letter-spacing: 0.6pt; color: #000000; margin: 0 0 3pt 0; line-height: 1.15; }
.harvard-subheading { font-size: 11.5pt; font-style: italic; color: #222222; margin-bottom: 3pt; line-height: 1.25; }
.harvard-contact { font-size: 10pt; color: #000000; display: flex; justify-content: center; align-items: center; flex-wrap: wrap; gap: 4pt; line-height: 1.3; margin: 0; }
.harvard-sep { font-weight: bold; color: #000000; margin: 0 2pt; }
.harvard-section { margin: 0; }
.harvard-section-title { font-family: "Times New Roman", Times, "Georgia", Garamond, serif; font-size: 11.5pt; font-weight: 700; text-transform: uppercase; letter-spacing: 0.6pt; color: #000000; border-bottom: 1pt solid #000000; padding-bottom: 1.5pt; margin: 0 0 4pt 0; }
.harvard-summary { font-size: 10.5pt; line-height: 1.38; color: #000000; margin: 2pt 0 0 0; text-align: justify; }
.harvard-entry { margin-bottom: 5pt; page-break-inside: avoid; break-inside: avoid; }
.harvard-entry-row { display: flex; justify-content: space-between; align-items: baseline; font-size: 10.5pt; line-height: 1.34; width: 100%; }
.harvard-org { font-weight: 700; color: #000000; }
.harvard-loc { font-weight: 700; color: #000000; text-align: right; white-space: nowrap; }
.harvard-sub { font-style: italic; color: #000000; }
.harvard-date { font-style: italic; color: #000000; text-align: right; white-space: nowrap; }
.harvard-bullets { margin: 2pt 0 0 0; padding-left: 14pt; list-style-type: disc; }
.harvard-bullets li { font-size: 10.5pt; line-height: 1.36; color: #000000; margin-bottom: 2pt; text-align: justify; }
.harvard-skills-block { margin-top: 2.5pt; }
.harvard-skill-line { font-size: 10.5pt; line-height: 1.36; color: #000000; margin: 0; }
.harvard-bold { font-weight: 700; color: #000000; }
`;
}

function construirBloquesCv({ formato, datos, listaEnlaces, tieneProyectos, tieneCertificaciones, tieneIdiomas }) {
    const expValida = (Array.isArray(datos.experiencia) ? datos.experiencia : []).filter((e) => e?.puesto || e?.empresa);
    const eduValida = (Array.isArray(datos.educacion) ? datos.educacion : []).filter((e) => e?.titulo || e?.institucion);
    const projValidos = (Array.isArray(datos.proyectos) ? datos.proyectos : []).filter((p) => p?.nombre || p?.descripcion);
    const certValidas = (Array.isArray(datos.certificaciones) ? datos.certificaciones : []).filter((c) => c?.titulo || c?.institucion);
    const idiomasValidos = (Array.isArray(datos.idiomas) ? datos.idiomas : []).filter((l) => l?.idioma);
    const habilidades = Array.isArray(datos.habilidades) ? datos.habilidades : [];

    if (formato === "cronologico") {
        const bloques = [
            {
                id: "crono-hdr",
                blockKind: "header",
                node: (
                    <header className="crono-header">
                        <h1 className="crono-name">{datos.nombreCompleto || "NOMBRE COMPLETO"}</h1>
                        {datos.profesionTitulo && <div className="crono-subheading">{datos.profesionTitulo}</div>}
                        <div className="crono-contact">
                            {datos.email && (
                                <span className="crono-contact-item"><IoMailOutline size={14} /><span>{datos.email}</span></span>
                            )}
                            {datos.telefono && (
                                <span className="crono-contact-item"><IoCallOutline size={14} /><span>{datos.telefono}</span></span>
                            )}
                            {datos.ubicacion && (
                                <span className="crono-contact-item"><IoLocationOutline size={14} /><span>{datos.ubicacion}</span></span>
                            )}
                            {listaEnlaces.map((url, li) => (
                                <span className="crono-contact-item" key={li}><IoLinkOutline size={14} /><span>{url}</span></span>
                            ))}
                        </div>
                    </header>
                ),
            },
        ];

        if (datos.resumen) {
            bloques.push({
                id: "crono-resumen",
                blockKind: "section",
                node: (
                    <section className="crono-section">
                        <div className="crono-section-header">
                            <span className="crono-section-bar"></span>
                            <h2 className="crono-section-title">Perfil Profesional</h2>
                        </div>
                        <p className="crono-summary">{datos.resumen}</p>
                    </section>
                ),
            });
        }

        if (expValida.length > 0) {
            ordenarCronologicoInverso(expValida).forEach((exp, i) => {
                const { headBullets, extraChunks } = dividirBulletsEntrada(exp.descripcion);
                bloques.push({
                    id: `crono-exp-${i}`,
                    blockKind: i === 0 ? "section" : "cont",
                    node: (
                        <section className="crono-section">
                            {i === 0 && (
                                <div className="crono-section-header">
                                    <span className="crono-section-bar"></span>
                                    <h2 className="crono-section-title">Experiencia Laboral</h2>
                                </div>
                            )}
                            <div className="crono-timeline">
                                <div className="crono-entry">
                                    <div className="crono-entry-header">
                                        <div className="crono-entry-titles">
                                            <span className="crono-entry-role">{exp.puesto || "Cargo"}</span>
                                            <span className="crono-entry-company">
                                                {exp.empresa || "Empresa"}
                                                {datos.ubicacion && <span> • {datos.ubicacion}</span>}
                                            </span>
                                        </div>
                                        {exp.periodo && <span className="crono-date-badge">{exp.periodo}</span>}
                                    </div>
                                    {headBullets.length > 0 && (
                                        <ul className="crono-bullets">
                                            {headBullets.map((b, bi) => <li key={bi}>{b}</li>)}
                                        </ul>
                                    )}
                                </div>
                            </div>
                        </section>
                    ),
                });
                extraChunks.forEach((chunk, ci) => {
                    bloques.push({
                        id: `crono-exp-${i}-cont-${ci}`,
                        blockKind: "cont",
                        node: (
                            <section className="crono-section">
                                <div className="crono-timeline">
                                    <div className="crono-entry crono-entry-cont">
                                        <ul className="crono-bullets">
                                            {chunk.map((b, bi) => <li key={bi}>{b}</li>)}
                                        </ul>
                                    </div>
                                </div>
                            </section>
                        ),
                    });
                });
            });
        }

        if (eduValida.length > 0) {
            ordenarCronologicoInverso(eduValida).forEach((edu, i) => {
                bloques.push({
                    id: `crono-edu-${i}`,
                    blockKind: i === 0 ? "section" : "cont",
                    node: (
                        <section className="crono-section">
                            {i === 0 && (
                                <div className="crono-section-header">
                                    <span className="crono-section-bar"></span>
                                    <h2 className="crono-section-title">Educación</h2>
                                </div>
                            )}
                            <div className="crono-timeline">
                                <div className="crono-entry">
                                    <div className="crono-entry-header">
                                        <div className="crono-entry-titles">
                                            <span className="crono-entry-role">{edu.titulo || "Título / Grado"}</span>
                                            <span className="crono-entry-company">{edu.institucion || "Institución"}</span>
                                        </div>
                                        {edu.periodo && <span className="crono-date-badge">{edu.periodo}</span>}
                                    </div>
                                </div>
                            </div>
                        </section>
                    ),
                });
            });
        }

        if (habilidades.length > 0) {
            bloques.push({
                id: "crono-hab",
                blockKind: "section",
                node: (
                    <section className="crono-section">
                        <div className="crono-section-header">
                            <span className="crono-section-bar"></span>
                            <h2 className="crono-section-title">Habilidades y Tecnologías</h2>
                        </div>
                        <div className="crono-skills-container">
                            {habilidades.map((hab, hi) => <span className="crono-skill-pill" key={hi}>{hab}</span>)}
                        </div>
                    </section>
                ),
            });
        }

        if (tieneProyectos && projValidos.length > 0) {
            projValidos.forEach((proj, pi) => {
                const { headBullets, extraChunks } = dividirBulletsEntrada(proj.descripcion);
                bloques.push({
                    id: `crono-proj-${pi}`,
                    blockKind: pi === 0 ? "section" : "cont",
                    node: (
                        <section className="crono-section">
                            {pi === 0 && (
                                <div className="crono-section-header">
                                    <span className="crono-section-bar"></span>
                                    <h2 className="crono-section-title">Proyectos Destacados</h2>
                                </div>
                            )}
                            <div className="crono-timeline">
                                <div className="crono-entry">
                                    <div className="crono-entry-header">
                                        <div className="crono-entry-titles">
                                            <span className="crono-entry-role">{proj.nombre || "Proyecto"}</span>
                                            {proj.rol && <span className="crono-entry-company">{proj.rol}</span>}
                                        </div>
                                        {proj.periodo && <span className="crono-date-badge">{proj.periodo}</span>}
                                    </div>
                                    {headBullets.length > 0 && (
                                        <ul className="crono-bullets">
                                            {headBullets.map((b, bi) => <li key={bi}>{b}</li>)}
                                        </ul>
                                    )}
                                </div>
                            </div>
                        </section>
                    ),
                });
                extraChunks.forEach((chunk, ci) => {
                    bloques.push({
                        id: `crono-proj-${pi}-cont-${ci}`,
                        blockKind: "cont",
                        node: (
                            <section className="crono-section">
                                <div className="crono-timeline">
                                    <div className="crono-entry crono-entry-cont">
                                        <ul className="crono-bullets">
                                            {chunk.map((b, bi) => <li key={bi}>{b}</li>)}
                                        </ul>
                                    </div>
                                </div>
                            </section>
                        ),
                    });
                });
            });
        }

        if (tieneCertificaciones && certValidas.length > 0) {
            certValidas.forEach((cert, ci) => {
                bloques.push({
                    id: `crono-cert-${ci}`,
                    blockKind: ci === 0 ? "section" : "cont",
                    node: (
                        <section className="crono-section">
                            {ci === 0 && (
                                <div className="crono-section-header">
                                    <span className="crono-section-bar"></span>
                                    <h2 className="crono-section-title">Certificaciones y Cursos</h2>
                                </div>
                            )}
                            <div className="crono-timeline">
                                <div className="crono-entry">
                                    <div className="crono-entry-header">
                                        <div className="crono-entry-titles">
                                            <span className="crono-entry-role">{cert.titulo || "Certificación"}</span>
                                            {cert.institucion && <span className="crono-entry-company">{cert.institucion}</span>}
                                        </div>
                                        {cert.periodo && <span className="crono-date-badge">{cert.periodo}</span>}
                                    </div>
                                </div>
                            </div>
                        </section>
                    ),
                });
            });
        }

        if (tieneIdiomas && idiomasValidos.length > 0) {
            bloques.push({
                id: "crono-idiomas",
                blockKind: "section",
                node: (
                    <section className="crono-section">
                        <div className="crono-section-header">
                            <span className="crono-section-bar"></span>
                            <h2 className="crono-section-title">Idiomas</h2>
                        </div>
                        <div className="crono-skills-container">
                            {idiomasValidos.map((idi, li) => (
                                <span className="crono-skill-pill" key={li}>
                                    {idi.idioma}{idi.nivel ? ` — ${idi.nivel}` : ""}
                                </span>
                            ))}
                        </div>
                    </section>
                ),
            });
        }

        return { docClass: "cronologico-doc", bloques };
    }

    if (formato === "funcional") {
        const bloques = [
            {
                id: "func-hdr",
                blockKind: "header",
                node: (
                    <header className="funcional-header">
                        <div className="funcional-header-main">
                            <h1 className="funcional-name">{datos.nombreCompleto || "NOMBRE COMPLETO"}</h1>
                            {datos.profesionTitulo && <div className="funcional-subheading">{datos.profesionTitulo}</div>}
                        </div>
                        <div className="funcional-contact-bar">
                            {datos.email && (
                                <span className="funcional-contact-item"><IoMailOutline size={14} /><span>{datos.email}</span></span>
                            )}
                            {datos.telefono && (
                                <span className="funcional-contact-item"><IoCallOutline size={14} /><span>{datos.telefono}</span></span>
                            )}
                            {datos.ubicacion && (
                                <span className="funcional-contact-item"><IoLocationOutline size={14} /><span>{datos.ubicacion}</span></span>
                            )}
                            {listaEnlaces.map((url, li) => (
                                <span className="funcional-contact-item" key={li}><IoLinkOutline size={14} /><span>{url}</span></span>
                            ))}
                        </div>
                    </header>
                ),
            },
        ];

        if (datos.resumen) {
            bloques.push({
                id: "func-resumen",
                blockKind: "section",
                node: (
                    <section className="funcional-section">
                        <div className="funcional-section-header">
                            <h2 className="funcional-section-title">Perfil y Enfoque Profesional</h2>
                        </div>
                        <p className="funcional-summary">{datos.resumen}</p>
                    </section>
                ),
            });
        }

        if (habilidades.length > 0) {
            bloques.push({
                id: "func-hab",
                blockKind: "section",
                node: (
                    <section className="funcional-section">
                        <div className="funcional-section-header">
                            <h2 className="funcional-section-title">Competencias Clave y Especialidades</h2>
                        </div>
                        <div className="funcional-skills-grid">
                            {habilidades.map((hab, idx) => (
                                <div className="funcional-skill-card" key={idx}>
                                    <span className="funcional-skill-bullet">◆</span>
                                    <span className="funcional-skill-text">{hab}</span>
                                </div>
                            ))}
                        </div>
                    </section>
                ),
            });
        }

        if (expValida.length > 0) {
            ordenarCronologicoInverso(expValida).forEach((exp, i) => {
                const { headBullets, extraChunks } = dividirBulletsEntrada(exp.descripcion);
                bloques.push({
                    id: `func-exp-${i}`,
                    blockKind: i === 0 ? "section" : "cont",
                    node: (
                        <section className="funcional-section">
                            {i === 0 && (
                                <div className="funcional-section-header">
                                    <h2 className="funcional-section-title">Experiencia y Logros Funcionales</h2>
                                </div>
                            )}
                            <div className="funcional-entry">
                                <div className="funcional-entry-header">
                                    <div className="funcional-entry-title-wrap">
                                        <span className="funcional-entry-role">{exp.puesto || "Cargo"}</span>
                                        <span className="funcional-entry-company">
                                            {exp.empresa || "Empresa"}
                                            {datos.ubicacion && <span> — {datos.ubicacion}</span>}
                                        </span>
                                    </div>
                                    {exp.periodo && <span className="funcional-date">{exp.periodo}</span>}
                                </div>
                                {headBullets.length > 0 && (
                                    <ul className="funcional-bullets">
                                        {headBullets.map((b, bi) => <li key={bi}>{b}</li>)}
                                    </ul>
                                )}
                            </div>
                        </section>
                    ),
                });
                extraChunks.forEach((chunk, ci) => {
                    bloques.push({
                        id: `func-exp-${i}-cont-${ci}`,
                        blockKind: "cont",
                        node: (
                            <section className="funcional-section">
                                <div className="funcional-entry">
                                    <ul className="funcional-bullets">
                                        {chunk.map((b, bi) => <li key={bi}>{b}</li>)}
                                    </ul>
                                </div>
                            </section>
                        ),
                    });
                });
            });
        }

        if (eduValida.length > 0) {
            ordenarCronologicoInverso(eduValida).forEach((edu, i) => {
                bloques.push({
                    id: `func-edu-${i}`,
                    blockKind: i === 0 ? "section" : "cont",
                    node: (
                        <section className="funcional-section">
                            {i === 0 && (
                                <div className="funcional-section-header">
                                    <h2 className="funcional-section-title">Educación y Credenciales</h2>
                                </div>
                            )}
                            <div className="funcional-edu-item">
                                <div className="funcional-edu-main">
                                    <span className="funcional-edu-degree">{edu.titulo || "Título / Grado"}</span>
                                    <span className="funcional-edu-school">{edu.institucion || "Institución"}</span>
                                </div>
                                {edu.periodo && <span className="funcional-edu-date">{edu.periodo}</span>}
                            </div>
                        </section>
                    ),
                });
            });
        }

        if (tieneProyectos && projValidos.length > 0) {
            projValidos.forEach((proj, pi) => {
                const { headBullets, extraChunks } = dividirBulletsEntrada(proj.descripcion);
                bloques.push({
                    id: `func-proj-${pi}`,
                    blockKind: pi === 0 ? "section" : "cont",
                    node: (
                        <section className="funcional-section">
                            {pi === 0 && (
                                <div className="funcional-section-header">
                                    <h2 className="funcional-section-title">Proyectos Destacados</h2>
                                </div>
                            )}
                            <div className="funcional-entry">
                                <div className="funcional-entry-header">
                                    <div className="funcional-entry-title-wrap">
                                        <span className="funcional-entry-role">{proj.nombre || "Proyecto"}</span>
                                        {proj.rol && <span className="funcional-entry-company">{proj.rol}</span>}
                                    </div>
                                    {proj.periodo && <span className="funcional-date">{proj.periodo}</span>}
                                </div>
                                {headBullets.length > 0 && (
                                    <ul className="funcional-bullets">
                                        {headBullets.map((b, bi) => <li key={bi}>{b}</li>)}
                                    </ul>
                                )}
                            </div>
                        </section>
                    ),
                });
                extraChunks.forEach((chunk, ci) => {
                    bloques.push({
                        id: `func-proj-${pi}-cont-${ci}`,
                        blockKind: "cont",
                        node: (
                            <section className="funcional-section">
                                <div className="funcional-entry">
                                    <ul className="funcional-bullets">
                                        {chunk.map((b, bi) => <li key={bi}>{b}</li>)}
                                    </ul>
                                </div>
                            </section>
                        ),
                    });
                });
            });
        }

        if (tieneCertificaciones && certValidas.length > 0) {
            certValidas.forEach((cert, ci) => {
                bloques.push({
                    id: `func-cert-${ci}`,
                    blockKind: ci === 0 ? "section" : "cont",
                    node: (
                        <section className="funcional-section">
                            {ci === 0 && (
                                <div className="funcional-section-header">
                                    <h2 className="funcional-section-title">Certificaciones y Cursos</h2>
                                </div>
                            )}
                            <div className="funcional-edu-item">
                                <div className="funcional-edu-main">
                                    <span className="funcional-edu-degree">{cert.titulo || "Certificación"}</span>
                                    {cert.institucion && <span className="funcional-edu-school">{cert.institucion}</span>}
                                </div>
                                {cert.periodo && <span className="funcional-edu-date">{cert.periodo}</span>}
                            </div>
                        </section>
                    ),
                });
            });
        }

        if (tieneIdiomas && idiomasValidos.length > 0) {
            bloques.push({
                id: "func-idiomas",
                blockKind: "section",
                node: (
                    <section className="funcional-section">
                        <div className="funcional-section-header">
                            <h2 className="funcional-section-title">Idiomas</h2>
                        </div>
                        <div className="funcional-skills-grid">
                            {idiomasValidos.map((idi, li) => (
                                <div className="funcional-skill-card" key={li}>
                                    <span className="funcional-skill-bullet">◆</span>
                                    <span className="funcional-skill-text">
                                        {idi.idioma}{idi.nivel ? ` (${idi.nivel})` : ""}
                                    </span>
                                </div>
                            ))}
                        </div>
                    </section>
                ),
            });
        }

        return { docClass: "funcional-doc", bloques };
    }

    // Formato Harvard por defecto
    const harvContactItems = [datos.ubicacion, datos.telefono, datos.email, ...listaEnlaces].filter(Boolean);
    const bloques = [
        {
            id: "harv-hdr",
            blockKind: "header",
            node: (
                <header className="harvard-header">
                    <h1 className="harvard-name">{datos.nombreCompleto || "NOMBRE COMPLETO"}</h1>
                    {datos.profesionTitulo && <div className="harvard-subheading">{datos.profesionTitulo}</div>}
                    <div className="harvard-contact">
                        {harvContactItems.map((item, idx) => (
                            <React.Fragment key={idx}>
                                <span>{item}</span>
                                {idx < harvContactItems.length - 1 && <span className="harvard-sep">•</span>}
                            </React.Fragment>
                        ))}
                    </div>
                </header>
            ),
        },
    ];

    if (datos.resumen) {
        bloques.push({
            id: "harv-resumen",
            blockKind: "section",
            node: (
                <section className="harvard-section">
                    <h2 className="harvard-section-title">Resumen Profesional</h2>
                    <p className="harvard-summary">{datos.resumen}</p>
                </section>
            ),
        });
    }

    if (eduValida.length > 0) {
        ordenarCronologicoInverso(eduValida).forEach((edu, i) => {
            bloques.push({
                id: `harv-edu-${i}`,
                blockKind: i === 0 ? "section" : "cont",
                node: (
                    <section className="harvard-section">
                        {i === 0 && <h2 className="harvard-section-title">Educación</h2>}
                        <div className="harvard-entry">
                            <div className="harvard-entry-row">
                                <span className="harvard-org">{edu.institucion || "Institución"}</span>
                                <span className="harvard-loc">{datos.ubicacion || ""}</span>
                            </div>
                            <div className="harvard-entry-row">
                                <span className="harvard-sub">{edu.titulo || "Título / Grado"}</span>
                                <span className="harvard-date">{edu.periodo || ""}</span>
                            </div>
                        </div>
                    </section>
                ),
            });
        });
    }

    if (expValida.length > 0) {
        ordenarCronologicoInverso(expValida).forEach((exp, i) => {
            const { headBullets, extraChunks } = dividirBulletsEntrada(exp.descripcion);
            bloques.push({
                id: `harv-exp-${i}`,
                blockKind: i === 0 ? "section" : "cont",
                node: (
                    <section className="harvard-section">
                        {i === 0 && <h2 className="harvard-section-title">Experiencia Laboral</h2>}
                        <div className="harvard-entry">
                            <div className="harvard-entry-row">
                                <span className="harvard-org">{exp.empresa || "Empresa"}</span>
                                <span className="harvard-loc">{datos.ubicacion || ""}</span>
                            </div>
                            <div className="harvard-entry-row">
                                <span className="harvard-sub">{exp.puesto || "Cargo"}</span>
                                <span className="harvard-date">{exp.periodo || ""}</span>
                            </div>
                            {headBullets.length > 0 && (
                                <ul className="harvard-bullets">
                                    {headBullets.map((b, bi) => <li key={bi}>{b}</li>)}
                                </ul>
                            )}
                        </div>
                    </section>
                ),
            });
            extraChunks.forEach((chunk, ci) => {
                bloques.push({
                    id: `harv-exp-${i}-cont-${ci}`,
                    blockKind: "cont",
                    node: (
                        <section className="harvard-section">
                            <div className="harvard-entry">
                                <ul className="harvard-bullets">
                                    {chunk.map((b, bi) => <li key={bi}>{b}</li>)}
                                </ul>
                            </div>
                        </section>
                    ),
                });
            });
        });
    }

    if (habilidades.length > 0 || (tieneIdiomas && idiomasValidos.length > 0)) {
        bloques.push({
            id: "harv-hab",
            blockKind: "section",
            node: (
                <section className="harvard-section">
                    <h2 className="harvard-section-title">Habilidades e Información Adicional</h2>
                    <div className="harvard-skills-block">
                        {habilidades.length > 0 && (
                            <p className="harvard-skill-line">
                                <span className="harvard-bold">Habilidades Técnicas: </span>
                                <span className="harvard-regular">{habilidades.join(", ")}</span>
                            </p>
                        )}
                        {tieneIdiomas && idiomasValidos.length > 0 && (
                            <p className="harvard-skill-line">
                                <span className="harvard-bold">Idiomas: </span>
                                <span className="harvard-regular">
                                    {idiomasValidos.map((l) => `${l.idioma}${l.nivel ? ` (${l.nivel})` : ""}`).join(", ")}
                                </span>
                            </p>
                        )}
                    </div>
                </section>
            ),
        });
    }

    if (tieneProyectos && projValidos.length > 0) {
        projValidos.forEach((proj, pi) => {
            const { headBullets, extraChunks } = dividirBulletsEntrada(proj.descripcion);
            bloques.push({
                id: `harv-proj-${pi}`,
                blockKind: pi === 0 ? "section" : "cont",
                node: (
                    <section className="harvard-section">
                        {pi === 0 && <h2 className="harvard-section-title">Proyectos Destacados</h2>}
                        <div className="harvard-entry">
                            <div className="harvard-entry-row">
                                <span className="harvard-org">{proj.nombre || "Proyecto"}</span>
                                <span className="harvard-date">{proj.periodo || ""}</span>
                            </div>
                            {proj.rol && (
                                <div className="harvard-entry-row">
                                    <span className="harvard-sub">{proj.rol}</span>
                                </div>
                            )}
                            {headBullets.length > 0 && (
                                <ul className="harvard-bullets">
                                    {headBullets.map((b, bi) => <li key={bi}>{b}</li>)}
                                </ul>
                            )}
                        </div>
                    </section>
                ),
            });
            extraChunks.forEach((chunk, ci) => {
                bloques.push({
                    id: `harv-proj-${pi}-cont-${ci}`,
                    blockKind: "cont",
                    node: (
                        <section className="harvard-section">
                            <div className="harvard-entry">
                                <ul className="harvard-bullets">
                                    {chunk.map((b, bi) => <li key={bi}>{b}</li>)}
                                </ul>
                            </div>
                        </section>
                    ),
                });
            });
        });
    }

    if (tieneCertificaciones && certValidas.length > 0) {
        certValidas.forEach((cert, ci) => {
            bloques.push({
                id: `harv-cert-${ci}`,
                blockKind: ci === 0 ? "section" : "cont",
                node: (
                    <section className="harvard-section">
                        {ci === 0 && <h2 className="harvard-section-title">Certificaciones y Cursos</h2>}
                        <div className="harvard-entry">
                            <div className="harvard-entry-row">
                                <span className="harvard-org">{cert.titulo || "Certificación"}</span>
                                <span className="harvard-date">{cert.periodo || ""}</span>
                            </div>
                            {cert.institucion && (
                                <div className="harvard-entry-row">
                                    <span className="harvard-sub">{cert.institucion}</span>
                                </div>
                            )}
                        </div>
                    </section>
                ),
            });
        });
    }

    return { docClass: "harvard-doc", bloques };
}

export default function Curriculum_screen() {
    const { usuario } = useAuth();
    const usuarioId = usuario?.usuario_id || "default_user";
    const conUsuarioId = (path) => {
        const sep = path.includes("?") ? "&" : "?";
        return `${path}${sep}usuario_id=${encodeURIComponent(usuarioId)}`;
    };
    const notificarCurriculumsActualizados = () => {
        if (typeof window !== "undefined") {
            window.dispatchEvent(new CustomEvent("autoempleo:curriculums-updated"));
        }
    };

    const defaultCv = useRef(generarCvVacio()).current;
    const [curriculums, setCurriculums] = useState([defaultCv]);
    const [selectedCvId, setSelectedCvId] = useState(defaultCv.id);
    const [formato, setFormato] = useState("harvard");
    const [nuevaHabilidad, setNuevaHabilidad] = useState("");
    const [isUploading, setIsUploading] = useState(false);
    const [uploadStatus, setUploadStatus] = useState("");
    const [dbStatus, setDbStatus] = useState("MongoDB conectado");
    const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);
    const [isSaving, setIsSaving] = useState(false);
    const [saveSuccess, setSaveSuccess] = useState(false);
    const [isBeautifying, setIsBeautifying] = useState(false);
    const [beautifyInfo, setBeautifyInfo] = useState(null);
    const [beautifyError, setBeautifyError] = useState("");
    const [showOptionalSections, setShowOptionalSections] = useState(false);
    const [highlightedSection, setHighlightedSection] = useState("");
    const [openVerbsExpIdx, setOpenVerbsExpIdx] = useState(null);
    const fileInputRef = useRef(null);
    const previewScrollRef = useRef(null);
    const measureHostRef = useRef(null);
    const editorScrollRef = useRef(null);
    const highlightTimerRef = useRef(null);
    const [sheetWidth, setSheetWidth] = useState(780);
    const [paginatedIndices, setPaginatedIndices] = useState([]);

    // Cargar currículums del usuario autenticado desde MongoDB
    useEffect(() => {
        let isMounted = true;
        const cargarDeMongo = async () => {
            const data = await apiFetch(conUsuarioId("/api/curriculums"));
            if (!isMounted) return;
            if (data && Array.isArray(data.curriculums) && data.curriculums.length > 0) {
                const normalizados = data.curriculums.map((c, idx) => normalizarCvRecibido(c, c?.id || Date.now() + idx));
                setCurriculums(normalizados);
                const principal = normalizados.find(c => c.principal);
                setSelectedCvId(principal ? principal.id : normalizados[0].id);
            } else {
                const vacio = generarCvVacio();
                setCurriculums([vacio]);
                setSelectedCvId(vacio.id);
            }
        };
        cargarDeMongo();
        return () => { isMounted = false; };
    }, [usuarioId]);

    const listaCurriculums = Array.isArray(curriculums) ? curriculums : [];
    const cvActual = listaCurriculums.find(cv => String(cv?.id) === String(selectedCvId)) || listaCurriculums[0] || defaultCv;
    const datos = cvActual?.datos || {};
    const enlaces = datos.enlaces && typeof datos.enlaces === "object" ? datos.enlaces : {};
    const listaEnlaces = [enlaces.linkedin, enlaces.github, enlaces.portafolio].filter(Boolean);
    const tieneEnlaces = listaEnlaces.length > 0;
    const tieneIdiomas = Array.isArray(datos.idiomas) && datos.idiomas.some(i => i?.idioma || i?.nivel);
    const tieneCertificaciones = Array.isArray(datos.certificaciones) && datos.certificaciones.some(c => c?.titulo || c?.institucion);
    const tieneProyectos = Array.isArray(datos.proyectos) && datos.proyectos.some(p => p?.nombre || p?.descripcion);
    const mostrarBannerBeautify = Boolean(beautifyError) || (beautifyInfo && String(beautifyInfo.cvId) === String(cvActual?.id));

    // Sincronizar formato con el CV seleccionado
    useEffect(() => {
        if (cvActual?.formato) {
            setFormato(cvActual.formato);
        } else {
            setFormato("harvard");
        }
    }, [selectedCvId, cvActual?.formato]);

    // Resetear indicador de cambios sin guardar al cambiar de CV
    useEffect(() => {
        setHasUnsavedChanges(false);
        setSaveSuccess(false);
        setBeautifyError("");
        setShowOptionalSections(false);
        setOpenVerbsExpIdx(null);
        setHighlightedSection("");
    }, [selectedCvId]);

    const irASeccionCv = (seccion) => {
        if (!seccion) return;
        if (seccion === "enlaces") {
            setShowOptionalSections(true);
        }
        setTimeout(() => {
            const container = editorScrollRef.current;
            if (!container) return;
            const target = container.querySelector(`[data-cv-section="${seccion}"]`);
            if (!target) return;
            target.scrollIntoView({ behavior: "smooth", block: "start" });
            setHighlightedSection(seccion);
            if (highlightTimerRef.current) clearTimeout(highlightTimerRef.current);
            highlightTimerRef.current = setTimeout(() => setHighlightedSection(""), 1600);
            const focusEl = target.querySelector("input, textarea");
            if (focusEl && typeof focusEl.focus === "function") {
                focusEl.focus({ preventScroll: true });
            }
        }, 45);
    };

    const insertarVerboEnExperiencia = (idx, verbo) => {
        const actual = String(datos?.experiencia?.[idx]?.descripcion || "");
        const trimmed = actual.replace(/\s+$/, "");
        const nuevaDesc = trimmed ? `${trimmed}\n• ${verbo} ` : `• ${verbo} `;
        actualizarExperiencia(idx, "descripcion", nuevaDesc);
    };

    const palabrasResumen = String(datos.resumen || "").trim().split(/\s+/).filter(Boolean).length;
    const cantidadHabilidades = (datos.habilidades || []).filter((h) => String(h || "").trim()).length;

    const cambiarFormato = (nuevoFormato) => {
        setFormato(nuevoFormato);
        actualizarCvActual({ formato: nuevoFormato });
    };

    // Embellecer CV con IA local sin inventar información
    const embellecerConIA = async () => {
        if (!cvActual || isBeautifying || isSaving) return;
        setIsBeautifying(true);
        setBeautifyError("");

        const snapshotPrevio = JSON.parse(JSON.stringify(cvActual));
        const teniaCambiosPrevios = Boolean(hasUnsavedChanges);
        const isBrowser = typeof window !== "undefined";
        const hostname = isBrowser ? window.location.hostname : "127.0.0.1";
        const endpoints = [
            "/api/beautify_cv",
            "http://127.0.0.1:8000/api/beautify_cv",
            `http://${hostname}:8000/api/beautify_cv`
        ];

        try {
            let result = null;
            let errorDetail = "";

            for (const ep of endpoints) {
                try {
                    const res = await fetch(ep, {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ cv: cvActual })
                    });
                    const data = await res.json().catch(() => ({}));
                    if (res.ok && data?.cv) {
                        result = data;
                        break;
                    }
                    errorDetail = data?.detail || `Error HTTP ${res.status}`;
                    if (res.status >= 400 && res.status < 500) {
                        break;
                    }
                } catch (err) {
                    errorDetail = err?.message || "No se pudo conectar con el servidor backend";
                }
            }

            if (!result || !result.cv) {
                setBeautifyError(errorDetail || "No se pudo embellecer el currículum con la IA local.");
                return;
            }

            const cvFinal = {
                ...cvActual,
                profesion: result.cv.profesion || cvActual.profesion,
                datos: result.cv.datos || cvActual.datos
            };
            const mejorasBackend = Array.isArray(result.mejoras_realizadas) ? result.mejoras_realizadas : [];
            const mejorasDetectadas = mejorasBackend.length > 0
                ? mejorasBackend
                : calcularMejorasBeautify(snapshotPrevio, cvFinal);

            if (mejorasDetectadas.length > 0) {
                actualizarCvActual(cv => ({
                    ...cv,
                    profesion: result.cv.profesion || cv.profesion,
                    datos: result.cv.datos || cv.datos
                }));
            }

            setBeautifyInfo({
                cvId: cvActual.id,
                model: result.model_used || "IA local",
                camposExtra: Array.isArray(result.campos_extra_activos) ? result.campos_extra_activos : [],
                mejoras: mejorasDetectadas,
                snapshot: snapshotPrevio,
                hadUnsavedChanges: teniaCambiosPrevios
            });
        } catch (err) {
            console.error("Error embelleciendo CV:", err);
            setBeautifyError("Error inesperado al embellecer el currículum con IA.");
        } finally {
            setIsBeautifying(false);
        }
    };

    const deshacerEmbellecimiento = () => {
        if (!beautifyInfo?.snapshot) return;
        const snap = beautifyInfo.snapshot;
        const teniaPrevios = Boolean(beautifyInfo.hadUnsavedChanges);
        setCurriculums(prev =>
            (Array.isArray(prev) ? prev : []).map(c => String(c?.id) === String(snap.id) ? snap : c)
        );
        setBeautifyInfo(null);
        setBeautifyError("");
        setHasUnsavedChanges(teniaPrevios);
    };

    // Guardado manual explícito a MongoDB (activado por botón o Ctrl+S)
    const guardarCurriculum = async () => {
        if (!cvActual || !cvActual.id || isSaving) return;
        setIsSaving(true);
        setDbStatus("Guardando en MongoDB...");
        try {
            const res = await apiFetch(conUsuarioId(`/api/curriculums/${cvActual.id}`), {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ ...cvActual, usuario_id: usuarioId })
            });
            setDbStatus("MongoDB sincronizado");
            setHasUnsavedChanges(false);
            setSaveSuccess(true);
            setBeautifyInfo(null);
            notificarCurriculumsActualizados();
            setTimeout(() => setSaveSuccess(false), 2500);
        } catch (err) {
            console.error("Error al guardar currículum:", err);
            setDbStatus("Error al guardar");
            alert("No se pudo guardar el currículum en MongoDB. Verifica que el servidor backend esté en ejecución.");
        } finally {
            setIsSaving(false);
        }
    };

    // Atajo de teclado: Ctrl+S o Cmd+S para guardar cambios
    useEffect(() => {
        const handleKeyDown = (e) => {
            if ((e.ctrlKey || e.metaKey) && (e.key === "s" || e.key === "S")) {
                e.preventDefault();
                guardarCurriculum();
            }
        };
        window.addEventListener("keydown", handleKeyDown);
        return () => window.removeEventListener("keydown", handleKeyDown);
    }, [cvActual, isSaving, usuarioId]);

    // Actualizador central de memoria local (sin auto-guardado en tiempo real)
    const actualizarCvActual = (actualizador) => {
        setCurriculums(prev => {
            const lista = Array.isArray(prev) ? prev : [];
            const index = lista.findIndex(c => String(c?.id) === String(selectedCvId));
            if (index === -1) {
                const cvViejo = cvActual || defaultCv;
                const cvNuevo = typeof actualizador === "function" ? actualizador(cvViejo) : { ...cvViejo, ...actualizador };
                return [cvNuevo, ...lista];
            }
            const cvViejo = lista[index];
            const cvNuevo = typeof actualizador === "function" ? actualizador(cvViejo) : { ...cvViejo, ...actualizador };
            const next = [...lista];
            next[index] = cvNuevo;
            return next;
        });
        setHasUnsavedChanges(true);
        setSaveSuccess(false);
    };

    // --- Subida de CV con IA y guardado automático en MongoDB ---
    const handleFileUpload = async (e) => {
        const file = e.target.files?.[0];
        if (!file) return;

        setIsUploading(true);
        setUploadStatus("Procesando....");

        const formData = new FormData();
        formData.append("file", file);

        try {
            const isBrowser = typeof window !== "undefined";
            const hostname = isBrowser ? window.location.hostname : "127.0.0.1";
            const endpoints = [
                conUsuarioId("/api/upload_cv"),
                conUsuarioId("http://127.0.0.1:8000/api/upload_cv"),
                conUsuarioId(`http://${hostname}:8000/api/upload_cv`)
            ];

            let result = null;
            let lastErrorMsg = "";
            for (const ep of endpoints) {
                try {
                    setUploadStatus("Analizando CV con IA...");
                    const res = await fetch(ep, {
                        method: "POST",
                        body: formData
                    });
                    if (res.ok) {
                        result = await res.json();
                        break;
                    }
                    let errPayload = null;
                    try {
                        errPayload = await res.json();
                    } catch (_) {
                        // Respuesta sin JSON
                    }
                    if (errPayload?.detail) {
                        lastErrorMsg = errPayload.detail;
                    }
                    // Si es un error de validación de archivo/PDF escaneado (4xx distintos de 404), no reintentar
                    if (res.status >= 400 && res.status < 500 && res.status !== 404) {
                        throw new Error(lastErrorMsg || "No se pudo leer el contenido del archivo.");
                    }
                } catch (err) {
                    if (err.message && lastErrorMsg && err.message === lastErrorMsg) {
                        throw err;
                    }
                    console.warn(`Error conectando a ${ep}:`, err);
                }
            }

            if (result && result.cv) {
                const cvData = normalizarCvRecibido(result.cv);
                setCurriculums(prev => {
                    const lista = Array.isArray(prev) ? prev : [];
                    const filtrados = lista.filter(c => !(c.id === defaultCv.id && !c.datos?.nombreCompleto && !c.datos?.resumen));
                    return [cvData, ...filtrados.filter(c => String(c.id) !== String(cvData.id))];
                });
                setSelectedCvId(cvData.id);
                setFormato(cvData.formato || "harvard");
                setHasUnsavedChanges(false);
                setSaveSuccess(false);
                setBeautifyInfo(null);
                setDbStatus("MongoDB sincronizado");
                notificarCurriculumsActualizados();
            } else {
                throw new Error(lastErrorMsg || "No se pudo estructurar el CV.");
            }
        } catch (error) {
            console.error("Error al procesar CV:", error);
            alert(error.message || "No se pudo procesar el archivo. Verifica que el backend esté activo.");
        } finally {
            setIsUploading(false);
            setUploadStatus("");
            if (fileInputRef.current) {
                fileInputRef.current.value = "";
            }
        }
    };

    // --- Handlers de edición de datos ---
    const actualizarDato = (campo, valor) => {
        actualizarCvActual(cv => ({
            ...cv,
            datos: { ...cv.datos, [campo]: valor }
        }));
    };

    const actualizarNombreCv = (valor) => {
        actualizarCvActual(cv => ({
            ...cv,
            nombre: valor
        }));
    };

    const agregarHabilidad = () => {
        const skill = nuevaHabilidad.trim();
        if (!skill || datos.habilidades?.includes(skill)) return;
        actualizarDato("habilidades", [...(datos.habilidades || []), skill]);
        setNuevaHabilidad("");
    };

    const quitarHabilidad = (idx) => {
        actualizarDato("habilidades", (datos.habilidades || []).filter((_, i) => i !== idx));
    };

    const agregarExperiencia = () => {
        actualizarDato("experiencia", [...(datos.experiencia || []), { puesto: "", empresa: "", periodo: "", descripcion: "" }]);
    };

    const actualizarExperiencia = (idx, campo, valor) => {
        const nueva = [...(datos.experiencia || [])];
        nueva[idx] = { ...nueva[idx], [campo]: valor };
        actualizarDato("experiencia", nueva);
    };

    const eliminarExperiencia = (idx) => {
        actualizarDato("experiencia", (datos.experiencia || []).filter((_, i) => i !== idx));
    };

    const agregarEducacion = () => {
        actualizarDato("educacion", [...(datos.educacion || []), { titulo: "", institucion: "", periodo: "" }]);
    };

    const actualizarEducacion = (idx, campo, valor) => {
        const nueva = [...(datos.educacion || [])];
        nueva[idx] = { ...nueva[idx], [campo]: valor };
        actualizarDato("educacion", nueva);
    };

    const eliminarEducacion = (idx) => {
        actualizarDato("educacion", (datos.educacion || []).filter((_, i) => i !== idx));
    };

    const actualizarEnlace = (campo, valor) => {
        actualizarDato("enlaces", {
            ...(datos.enlaces || { linkedin: "", github: "", portafolio: "" }),
            [campo]: valor
        });
    };

    const agregarIdioma = () => {
        actualizarDato("idiomas", [...(datos.idiomas || []), { idioma: "", nivel: "" }]);
    };

    const actualizarIdioma = (idx, campo, valor) => {
        const nueva = [...(datos.idiomas || [])];
        nueva[idx] = { ...nueva[idx], [campo]: valor };
        actualizarDato("idiomas", nueva);
    };

    const eliminarIdioma = (idx) => {
        actualizarDato("idiomas", (datos.idiomas || []).filter((_, i) => i !== idx));
    };

    const agregarCertificacion = () => {
        actualizarDato("certificaciones", [...(datos.certificaciones || []), { titulo: "", institucion: "", periodo: "" }]);
    };

    const actualizarCertificacion = (idx, campo, valor) => {
        const nueva = [...(datos.certificaciones || [])];
        nueva[idx] = { ...nueva[idx], [campo]: valor };
        actualizarDato("certificaciones", nueva);
    };

    const eliminarCertificacion = (idx) => {
        actualizarDato("certificaciones", (datos.certificaciones || []).filter((_, i) => i !== idx));
    };

    const agregarProyecto = () => {
        actualizarDato("proyectos", [...(datos.proyectos || []), { nombre: "", rol: "", periodo: "", descripcion: "" }]);
    };

    const actualizarProyecto = (idx, campo, valor) => {
        const nueva = [...(datos.proyectos || [])];
        nueva[idx] = { ...nueva[idx], [campo]: valor };
        actualizarDato("proyectos", nueva);
    };

    const eliminarProyecto = (idx) => {
        actualizarDato("proyectos", (datos.proyectos || []).filter((_, i) => i !== idx));
    };

    const crearNuevoCv = async () => {
        const nuevo = generarCvVacio();
        setCurriculums(prev => [nuevo, ...(Array.isArray(prev) ? prev : [])]);
        setSelectedCvId(nuevo.id);

        const res = await apiFetch(conUsuarioId("/api/curriculums"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ...nuevo, usuario_id: usuarioId })
        });
        if (res && res.curriculum) {
            setCurriculums(prev => (Array.isArray(prev) ? prev : []).map(c => c.id === nuevo.id ? res.curriculum : c));
            setSelectedCvId(res.curriculum.id);
            notificarCurriculumsActualizados();
        }
    };

    const duplicarCv = async () => {
        const copia = {
            ...cvActual,
            id: Date.now(),
            nombre: (cvActual?.nombre || "Curriculum") + " (copia)",
            principal: false,
            datos: JSON.parse(JSON.stringify(cvActual?.datos || {}))
        };
        setCurriculums(prev => [...(Array.isArray(prev) ? prev : []), copia]);
        setSelectedCvId(copia.id);

        const res = await apiFetch(conUsuarioId("/api/curriculums"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ...copia, usuario_id: usuarioId })
        });
        if (res && res.curriculum) {
            setCurriculums(prev => (Array.isArray(prev) ? prev : []).map(c => c.id === copia.id ? res.curriculum : c));
            setSelectedCvId(res.curriculum.id);
            notificarCurriculumsActualizados();
        }
    };

    const eliminarCv = async () => {
        const lista = Array.isArray(curriculums) ? curriculums : [];
        if (lista.length <= 1) return;
        const idAEliminar = selectedCvId;
        const restantes = lista.filter(cv => String(cv?.id) !== String(idAEliminar));
        setCurriculums(restantes);
        setSelectedCvId(restantes[0]?.id);

        await apiFetch(conUsuarioId(`/api/curriculums/${idAEliminar}`), {
            method: "DELETE"
        });
        notificarCurriculumsActualizados();
    };

    const marcarPrincipal = async () => {
        setCurriculums(prev => (Array.isArray(prev) ? prev : []).map(cv => ({
            ...cv, principal: String(cv?.id) === String(selectedCvId)
        })));

        await apiFetch(conUsuarioId(`/api/curriculums/${selectedCvId}/principal`), {
            method: "PUT"
        });
        notificarCurriculumsActualizados();
    };

    const { docClass, bloques } = construirBloquesCv({
        formato,
        datos,
        listaEnlaces,
        tieneProyectos,
        tieneCertificaciones,
        tieneIdiomas,
    });
    const bloquesSignature = `${cvActual?.id || ""}|${formato}|${JSON.stringify(datos)}`;

    useEffect(() => {
        const container = previewScrollRef.current;
        if (!container) return;
        const updateWidth = () => {
            const target = Math.min(816, Math.max(320, Math.floor(container.clientWidth - 28)));
            setSheetWidth((prev) => (Math.abs(prev - target) >= 2 ? target : prev));
        };
        updateWidth();
        let rafId = null;
        const observer = typeof ResizeObserver !== "undefined"
            ? new ResizeObserver(() => {
                if (rafId) cancelAnimationFrame(rafId);
                rafId = requestAnimationFrame(updateWidth);
            })
            : null;
        if (observer) observer.observe(container);
        window.addEventListener("resize", updateWidth);
        return () => {
            if (rafId) cancelAnimationFrame(rafId);
            if (observer) observer.disconnect();
            window.removeEventListener("resize", updateWidth);
        };
    }, []);

    useLayoutEffect(() => {
        const host = measureHostRef.current;
        if (!host || bloques.length === 0) return;

        const blockEls = host.querySelectorAll(".cv-measure-block");
        if (blockEls.length !== bloques.length) return;

        const sheetTargetHeight = Math.round(sheetWidth * (11 / 8.5));
        const maxContentHeight = Math.max(420, sheetTargetHeight - 60);

        const pages = [];
        let current = [];
        let accHeight = 0;

        for (let i = 0; i < blockEls.length; i++) {
            const el = blockEls[i];
            const cs = window.getComputedStyle(el);
            const mt = parseFloat(cs.marginTop) || 0;
            const mb = parseFloat(cs.marginBottom) || 0;
            const rectH = el.getBoundingClientRect().height;
            const totalWithMargin = current.length === 0 ? (rectH + mb) : (mt + rectH + mb);

            if (current.length > 0 && accHeight + totalWithMargin > maxContentHeight) {
                pages.push(current);
                current = [i];
                accHeight = rectH + mb;
            } else {
                current.push(i);
                accHeight += totalWithMargin;
            }
        }
        if (current.length > 0) pages.push(current);

        setPaginatedIndices((prev) => {
            const same = prev.length === pages.length
                && prev.every((page, pi) => page.length === pages[pi]?.length && page.every((v, vi) => v === pages[pi][vi]));
            return same ? prev : pages;
        });
    }, [bloquesSignature, sheetWidth, bloques.length]);

    const pagesIndicesToRender = paginatedIndices.length > 0
        && paginatedIndices.reduce((sum, page) => sum + page.length, 0) === bloques.length
        ? paginatedIndices
        : (bloques.length > 0 ? [bloques.map((_, idx) => idx)] : [[]]);
    const sheetMinHeightPx = Math.round(sheetWidth * (11 / 8.5));

    const exportarCv = () => {
        const isCrono = formato === "cronologico";
        const isFuncional = formato === "funcional";
        const docSelector = `.preview-document.${docClass}`;
        const docPreview = document.querySelector(docSelector);
        const nombreCandidato = cvActual?.datos?.nombreCompleto || cvActual?.nombre || "Curriculum";
        const docTitle = isCrono
            ? `CV - ${nombreCandidato} (Cronológico Inverso)`
            : isFuncional
                ? `CV - ${nombreCandidato} (Formato Funcional)`
                : `CV - ${nombreCandidato} (Formato Harvard)`;

        if (!docPreview) {
            const prevTitle = document.title;
            document.title = docTitle;
            window.print();
            setTimeout(() => { document.title = prevTitle; }, 1500);
            return;
        }

        try {
            const iframe = document.createElement("iframe");
            iframe.style.position = "fixed";
            iframe.style.right = "0";
            iframe.style.bottom = "0";
            iframe.style.width = "0";
            iframe.style.height = "0";
            iframe.style.border = "0";
            iframe.style.visibility = "hidden";
            document.body.appendChild(iframe);

            const clone = docPreview.cloneNode(true);
            clone.querySelectorAll(".cv-sheet-page-label").forEach((el) => el.remove());

            const iframeDoc = iframe.contentWindow.document;
            iframeDoc.open();

            const cssContent = construirCssExportacion(formato);
            iframeDoc.write(`<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>${docTitle}</title>
<style>
${cssContent}
</style>
</head>
<body>
<div class="${docClass}">
${clone.innerHTML}
</div>
</body>
</html>`);
            iframeDoc.close();

            setTimeout(() => {
                iframe.contentWindow.focus();
                iframe.contentWindow.print();
                setTimeout(() => {
                    if (iframe.parentNode) {
                        iframe.parentNode.removeChild(iframe);
                    }
                }, 1500);
            }, 250);
        } catch (err) {
            console.error("Error al exportar con iframe, usando fallback:", err);
            const prevTitle = document.title;
            document.title = docTitle;
            window.print();
            setTimeout(() => { document.title = prevTitle; }, 1500);
        }
    };

    return (
        <div id="Curriculum_screen">
            {/* ═══ ESTANTE SUPERIOR DE CVs ═══ */}
            <div id="Content_Nav_Curriculum_Screen">
                <div className="div_option_curriculum">
                    {/* Botón crear nuevo */}
                    <div className="item_curriculum item_curriculum_new" onClick={crearNuevoCv} title="Crear nuevo CV en blanco">
                        <FiPlus size={28} />
                    </div>

                    {/* Botón subir CV existente con IA local */}
                    <div
                        className={`item_curriculum item_curriculum_upload ${isUploading ? "uploading" : ""}`}
                        onClick={() => !isUploading && fileInputRef.current?.click()}
                        title="Subir CV existente (PDF, Word, TXT) y extraer todos los datos con IA local"
                    >
                        {isUploading ? (
                            <div className="upload-spinner-wrap">
                                <CgSpinner size={22} className="upload-spinner" />
                                <span className="upload-loading-text">{uploadStatus || "IA procesando..."}</span>
                            </div>
                        ) : (
                            <div className="item_curriculum_upload_content">
                                <FiUploadCloud size={22} />
                                <span className="upload-btn-text">Subir CV</span>
                            </div>
                        )}
                    </div>
                    <input
                        type="file"
                        ref={fileInputRef}
                        style={{ display: "none" }}
                        accept=".pdf,.doc,.docx,.txt,.json"
                        onChange={handleFileUpload}
                    />

                    {(Array.isArray(curriculums) ? curriculums : []).map((cv) => (
                        <div
                            key={cv.id}
                            className={`item_curriculum ${selectedCvId === cv.id ? "selected" : ""}`}
                            onClick={() => setSelectedCvId(cv.id)}
                            title={`Seleccionar ${cv.nombre}`}
                        >
                            {/*<div className="item_curriculum_icon">
                                <IoDocumentTextOutline size={26} />
                            </div>*/}
                            <div className="item_curriculum_info">
                                <div className="item_curriculum_header_row">
                                    <span className="item_curriculum_title">{cv.nombre}</span>
                                </div>
                                <span className="item_curriculum_sub">{cv.profesion}</span>
                                <div className="item_curriculum_header_row">
                                    <span className="item_curriculum_date">{cv.fecha}</span>
                                    {cv.principal && (
                                        <span className="item_curriculum_tag">Principal</span>
                                    )}
                                </div>
                            </div>
                        </div>
                    ))}
                </div>
            </div>

            {/* ═══ CUERPO: EDITOR + PREVIEW ═══ */}
            <div id="Content_Curriculum_Screen">

                {/* ──── PANEL IZQUIERDO: EDITOR ──── */}
                <div id="Content_Left">
                    {/* Toolbar */}
                    <div className="editor-toolbar">
                        <div className="editor-toolbar-header-group">
                            <span className="editor-toolbar-title">Editor de CV</span>
                            {hasUnsavedChanges ? (
                                <span className="badge-changes unsaved">
                                    <span className="dot-status unsaved"></span>
                                    <span>Sin guardar</span>
                                </span>
                            ) : isSaving ? (
                                <span className="badge-changes saving">
                                    <span className="dot-status saving"></span>
                                    <span>Guardando...</span>
                                </span>
                            ) : (
                                <span className="badge-changes saved">
                                    <span className="dot-status saved"></span>
                                    <span>Guardado</span>
                                </span>
                            )}
                        </div>
                        <div className="editor-toolbar-actions">
                            <button
                                type="button"
                                className={`btn-beautify-cv ${isBeautifying ? "beautifying" : ""}`}
                                onClick={embellecerConIA}
                                disabled={isBeautifying || isSaving}
                                title="Reestructurar y mejorar el texto del currículum"
                            >
                                {isBeautifying ? (
                                    <>
                                        <CgSpinner className="upload-spinner" size={14} />
                                        <span>Mejorando...</span>
                                    </>
                                ) : (
                                    <>
                                        <IoSparklesOutline size={14} />
                                        <span>Embellecer con IA</span>
                                    </>
                                )}
                            </button>
                            <button
                                type="button"
                                className={`btn-save-cv ${hasUnsavedChanges ? "btn-save-cv-dirty" : saveSuccess ? "btn-save-cv-success" : "btn-save-cv-clean"}`}
                                onClick={guardarCurriculum}
                                disabled={isSaving || isBeautifying}
                                title={hasUnsavedChanges ? "Guardar cambios en MongoDB (Ctrl+S)" : "Currículum sincronizado con MongoDB"}
                            >
                                {isSaving ? (
                                    <>
                                        <CgSpinner className="upload-spinner" size={14} />
                                        <span>Guardando...</span>
                                    </>
                                ) : saveSuccess ? (
                                    <>
                                        <FiCheck size={14} />
                                        <span>¡Guardado!</span>
                                    </>
                                ) : (
                                    <>
                                        <FiSave size={14} />
                                        <span>Guardar CV</span>
                                    </>
                                )}
                            </button>
                            <button
                                type="button"
                                className={`btn-tool ${cvActual?.principal ? "btn-tool-active" : ""}`}
                                onClick={marcarPrincipal}
                                title={cvActual?.principal ? "CV Principal" : "Marcar como principal"}
                            >
                                {cvActual?.principal ? <IoStar size={16} color="#eab308" /> : <IoStarOutline size={16} />}
                            </button>
                            <button type="button" className="btn-tool" onClick={duplicarCv} title="Duplicar CV">
                                <FiCopy size={15} />
                            </button>
                            <button
                                type="button"
                                className="btn-tool btn-tool-danger"
                                onClick={eliminarCv}
                                title="Eliminar CV"
                                disabled={(Array.isArray(curriculums) ? curriculums : []).length <= 1}
                            >
                                <FiTrash2 size={15} />
                            </button>
                        </div>
                    </div>

                    {mostrarBannerBeautify && (
                        <div className={`beautify-status-bar ${beautifyError ? "beautify-status-error" : "beautify-status-ok"}`}>
                            {beautifyError ? (
                                <>
                                    <span className="beautify-status-text">{beautifyError}</span>
                                    <button
                                        type="button"
                                        className="beautify-status-action"
                                        onClick={() => setBeautifyError("")}
                                        title="Cerrar aviso"
                                    >
                                        <FiX size={12} />
                                        <span>Cerrar</span>
                                    </button>
                                </>
                            ) : (
                                <>
                                    <div className="beautify-status-body">
                                        <div className="beautify-status-head">
                                            <IoSparklesOutline size={14} className="beautify-status-icon" />
                                            <strong>
                                                {beautifyInfo?.mejoras?.length
                                                    ? "Mejoras aplicadas al CV"
                                                    : "Revisión completada"}
                                            </strong>
                                            {beautifyInfo?.mejoras?.length > 0 && (
                                                <span className="beautify-count-badge">
                                                    {beautifyInfo.mejoras.length}{" "}
                                                    {beautifyInfo.mejoras.length === 1 ? "mejora" : "mejoras"}
                                                </span>
                                            )}
                                        </div>
                                        {beautifyInfo?.mejoras?.length > 0 ? (
                                            <ul className="beautify-improvements-list">
                                                {beautifyInfo.mejoras.map((item, idx) => (
                                                    <li key={idx} className="beautify-improvement-item">
                                                        <FiCheck size={11} />
                                                        <span>{item}</span>
                                                    </li>
                                                ))}
                                            </ul>
                                        ) : (
                                            <span className="beautify-status-text">
                                                El contenido ya estaba bien estructurado y no requirió cambios.
                                            </span>
                                        )}
                                    </div>
                                    <div className="beautify-status-actions">
                                        <button
                                            type="button"
                                            className="beautify-status-action is-remove"
                                            onClick={deshacerEmbellecimiento}
                                            title="Descartar las mejoras aplicadas y restaurar el CV anterior"
                                        >
                                            <FiRotateCcw size={12} />
                                            <span>Remover resultado</span>
                                        </button>
                                        <button
                                            type="button"
                                            className="beautify-status-dismiss"
                                            onClick={() => setBeautifyInfo(null)}
                                            title="Mantener mejoras y ocultar resumen"
                                            aria-label="Ocultar resumen de mejoras"
                                        >
                                            <FiX size={13} />
                                        </button>
                                    </div>
                                </>
                            )}
                        </div>
                    )}

                    {/* Scroll del formulario */}
                    <div className="editor-scroll" ref={editorScrollRef}>
                        <CV_Calidad_Panel
                            datos={datos}
                            paginas={pagesIndicesToRender.length}
                            onIrSeccion={irASeccionCv}
                        />

                        {/* Nombre del CV */}
                        <div className="form-section">
                            <label className="form-section-title">
                                <IoDocumentTextOutline size={14} /> Nombre del CV
                            </label>
                            <input
                                className="form-input"
                                type="text"
                                value={cvActual?.nombre || ""}
                                onChange={(e) => actualizarNombreCv(e.target.value)}
                                placeholder="Ej: CV para Soporte TI / Analista (personaliza por puesto)"
                            />
                        </div>

                        {/* Datos Personales */}
                        <div
                            className={`form-section ${highlightedSection === "datos" ? "is-section-highlight" : ""}`}
                            data-cv-section="datos"
                        >
                            <label className="form-section-title">
                                <IoPersonOutline size={14} /> Datos Personales
                            </label>
                            <div className="form-row">
                                <input className="form-input" type="text" placeholder="Nombre y apellido"
                                    value={datos.nombreCompleto || ""} onChange={(e) => actualizarDato("nombreCompleto", e.target.value)} />
                                <input className="form-input" type="text" placeholder="Titular / Cargo objetivo"
                                    value={datos.profesionTitulo || ""} onChange={(e) => actualizarDato("profesionTitulo", e.target.value)} />
                            </div>
                            <div className="form-row">
                                <div className="form-input-icon-wrap">
                                    <IoMailOutline size={14} className="form-input-icon" />
                                    <input className="form-input form-input-with-icon" type="email" placeholder="Correo profesional (nombre.apellido@...)"
                                        value={datos.email || ""} onChange={(e) => actualizarDato("email", e.target.value)} />
                                </div>
                                <div className="form-input-icon-wrap">
                                    <IoCallOutline size={14} className="form-input-icon" />
                                    <input className="form-input form-input-with-icon" type="tel" placeholder="Teléfono (ej. 809-555-0000)"
                                        value={datos.telefono || ""} onChange={(e) => actualizarDato("telefono", e.target.value)} />
                                </div>
                            </div>
                            <div className="form-input-icon-wrap">
                                <IoLocationOutline size={14} className="form-input-icon" />
                                <input className="form-input form-input-with-icon" type="text" placeholder="Ciudad y país (ej. Santo Domingo, RD — evita dirección exacta)"
                                    value={datos.ubicacion || ""} onChange={(e) => actualizarDato("ubicacion", e.target.value)} />
                            </div>
                        </div>

                        {/* Resumen Profesional */}
                        <div
                            className={`form-section ${highlightedSection === "resumen" ? "is-section-highlight" : ""}`}
                            data-cv-section="resumen"
                        >
                            <div className="form-section-header-row">
                                <label className="form-section-title">
                                    <IoSparklesOutline size={14} /> Resumen Profesional
                                </label>
                                <span className={`cv-field-hint ${palabrasResumen >= 30 && palabrasResumen <= 90 ? "is-ok" : ""}`}>
                                    {palabrasResumen} palabras · ideal 30–90
                                </span>
                            </div>
                            <textarea
                                className="form-textarea"
                                rows={3}
                                placeholder="Ej: Especialista en [área] con [X] años de experiencia en [herramientas]. Logré [resultado medible]. Evita frases genéricas como 'soy proactivo'."
                                value={datos.resumen || ""}
                                onChange={(e) => actualizarDato("resumen", e.target.value)}
                            />
                        </div>

                        {/* Habilidades */}
                        <div
                            className={`form-section ${highlightedSection === "habilidades" ? "is-section-highlight" : ""}`}
                            data-cv-section="habilidades"
                        >
                            <div className="form-section-header-row">
                                <label className="form-section-title">
                                    <IoStarOutline size={14} /> Habilidades
                                </label>
                                <span className={`cv-field-hint ${cantidadHabilidades >= 6 && cantidadHabilidades <= 15 ? "is-ok" : ""}`}>
                                    {cantidadHabilidades}/15 · ideal 6–15 palabras clave ATS
                                </span>
                            </div>
                            <div className="chips-container">
                                {(datos.habilidades || []).map((skill, idx) => (
                                    <span className="chip" key={idx}>
                                        {skill}
                                        <FiX size={12} className="chip-remove" onClick={() => quitarHabilidad(idx)} />
                                    </span>
                                ))}
                            </div>
                            <div className="form-row">
                                <input className="form-input" type="text" placeholder="Ej: Excel avanzado, SAP, Python, Gestión de inventario..."
                                    value={nuevaHabilidad} onChange={(e) => setNuevaHabilidad(e.target.value)}
                                    onKeyDown={(e) => e.key === "Enter" && agregarHabilidad()} />
                                <button type="button" className="btn-add-small" onClick={agregarHabilidad} title="Agregar habilidad"><FiPlus size={14} /></button>
                            </div>
                        </div>

                        {/* Experiencia Laboral */}
                        <div
                            className={`form-section ${highlightedSection === "experiencia" ? "is-section-highlight" : ""}`}
                            data-cv-section="experiencia"
                        >
                            <div className="form-section-header-row">
                                <label className="form-section-title">
                                    <IoBriefcaseOutline size={14} /> Experiencia Laboral
                                </label>
                                <span className="cv-field-hint">
                                    Fórmula XYZ: Verbo + Qué hiciste + Cifra real
                                </span>
                            </div>
                            {(datos.experiencia || []).map((exp, idx) => {
                                const statsBul = resumenVinetas(exp.descripcion);
                                const verbosAbierto = openVerbsExpIdx === idx;
                                return (
                                    <div className="form-subsection" key={idx}>
                                        <div className="form-subsection-header">
                                            <span className="form-subsection-number">{idx + 1}</span>
                                            <button type="button" className="btn-remove-mini" onClick={() => eliminarExperiencia(idx)} title="Eliminar experiencia">
                                                <FiTrash2 size={12} />
                                            </button>
                                        </div>
                                        <input className="form-input" placeholder="Puesto" value={exp.puesto}
                                            onChange={(e) => actualizarExperiencia(idx, "puesto", e.target.value)} />
                                        <div className="form-row">
                                            <input className="form-input" placeholder="Empresa" value={exp.empresa}
                                                onChange={(e) => actualizarExperiencia(idx, "empresa", e.target.value)} />
                                            <input className="form-input form-input-sm" placeholder="Ej: Ene 2023 – Presente" value={exp.periodo}
                                                onChange={(e) => actualizarExperiencia(idx, "periodo", e.target.value)} />
                                        </div>
                                        <textarea
                                            className="form-textarea"
                                            rows={3}
                                            placeholder={"• Verbo de acción + qué hiciste + resultado medible (1 por línea)\n• Ej: Reduje 35% los reclamos capacitando a 8 agentes..."}
                                            value={exp.descripcion}
                                            onChange={(e) => actualizarExperiencia(idx, "descripcion", e.target.value)}
                                        />
                                        <div className="cv-exp-footer">
                                            <div className="cv-exp-metrics">
                                                <span className={`cv-exp-metric-pill ${statsBul.total >= 3 && statsBul.total <= 6 ? "is-ok" : ""}`}>
                                                    {statsBul.total} {statsBul.total === 1 ? "viñeta" : "viñetas"}
                                                </span>
                                                <span className={`cv-exp-metric-pill ${statsBul.total > 0 && statsBul.conVerbo === statsBul.total ? "is-ok" : ""}`}>
                                                    {statsBul.conVerbo} verbo{statsBul.conVerbo === 1 ? "" : "s"}
                                                </span>
                                                <span className={`cv-exp-metric-pill ${statsBul.conCifra > 0 ? "is-ok" : ""}`}>
                                                    {statsBul.conCifra} cifra{statsBul.conCifra === 1 ? "" : "s"}
                                                </span>
                                                {statsBul.debiles > 0 && (
                                                    <span className="cv-exp-metric-pill is-warn" title="Evita 'Responsable de...' o 'Ayudé en...'">
                                                        {statsBul.debiles} frase débil
                                                    </span>
                                                )}
                                            </div>
                                            <button
                                                type="button"
                                                className={`cv-verb-toggle ${verbosAbierto ? "active" : ""}`}
                                                onClick={() => setOpenVerbsExpIdx(verbosAbierto ? null : idx)}
                                                title="Insertar un verbo de acción al final como nueva viñeta"
                                            >
                                                + Verbos XYZ
                                            </button>
                                        </div>
                                        {verbosAbierto && (
                                            <div className="cv-verb-picker">
                                                {VERBOS_SUGERIDOS.slice(0, 12).map((v) => (
                                                    <button
                                                        type="button"
                                                        key={v}
                                                        className="cv-verb-chip"
                                                        onClick={() => insertarVerboEnExperiencia(idx, v)}
                                                    >
                                                        + {v}
                                                    </button>
                                                ))}
                                            </div>
                                        )}
                                    </div>
                                );
                            })}
                            <button type="button" className="btn-add-section" onClick={agregarExperiencia}>
                                <FiPlus size={14} /> Agregar experiencia
                            </button>
                        </div>

                        {/* Educación */}
                        <div
                            className={`form-section ${highlightedSection === "educacion" ? "is-section-highlight" : ""}`}
                            data-cv-section="educacion"
                        >
                            <label className="form-section-title">
                                <IoSchoolOutline size={14} /> Educación
                            </label>
                            {(datos.educacion || []).map((edu, idx) => (
                                <div className="form-subsection" key={idx}>
                                    <div className="form-subsection-header">
                                        <span className="form-subsection-number">{idx + 1}</span>
                                        <button type="button" className="btn-remove-mini" onClick={() => eliminarEducacion(idx)} title="Eliminar educación">
                                            <FiTrash2 size={12} />
                                        </button>
                                    </div>
                                    <input className="form-input" placeholder="Título / Grado / Certificación" value={edu.titulo}
                                        onChange={(e) => actualizarEducacion(idx, "titulo", e.target.value)} />
                                    <div className="form-row">
                                        <input className="form-input" placeholder="Institución / Universidad" value={edu.institucion}
                                            onChange={(e) => actualizarEducacion(idx, "institucion", e.target.value)} />
                                        <input className="form-input form-input-sm" placeholder="Año o 'En curso'" value={edu.periodo}
                                            onChange={(e) => actualizarEducacion(idx, "periodo", e.target.value)} />
                                    </div>
                                </div>
                            ))}
                            <button type="button" className="btn-add-section" onClick={agregarEducacion}>
                                <FiPlus size={14} /> Agregar educación
                            </button>
                        </div>

                        {/* Certificaciones y Cursos */}
                        {(tieneCertificaciones || showOptionalSections) && (
                            <div className="form-section">
                                <label className="form-section-title">
                                    <IoRibbonOutline size={14} /> Certificaciones y Cursos
                                </label>
                                {(datos.certificaciones || []).map((cert, idx) => (
                                    <div className="form-subsection" key={idx}>
                                        <div className="form-subsection-header">
                                            <span className="form-subsection-number">{idx + 1}</span>
                                            <button type="button" className="btn-remove-mini" onClick={() => eliminarCertificacion(idx)} title="Eliminar certificación">
                                                <FiTrash2 size={12} />
                                            </button>
                                        </div>
                                        <input className="form-input" placeholder="Nombre de la certificación o curso" value={cert.titulo || ""}
                                            onChange={(e) => actualizarCertificacion(idx, "titulo", e.target.value)} />
                                        <div className="form-row">
                                            <input className="form-input" placeholder="Entidad emisora" value={cert.institucion || ""}
                                                onChange={(e) => actualizarCertificacion(idx, "institucion", e.target.value)} />
                                            <input className="form-input form-input-sm" placeholder="Año / Fecha" value={cert.periodo || ""}
                                                onChange={(e) => actualizarCertificacion(idx, "periodo", e.target.value)} />
                                        </div>
                                    </div>
                                ))}
                                <button type="button" className="btn-add-section" onClick={agregarCertificacion}>
                                    <FiPlus size={14} /> Agregar certificación
                                </button>
                            </div>
                        )}

                        {/* Proyectos Destacados */}
                        {(tieneProyectos || showOptionalSections) && (
                            <div className="form-section">
                                <label className="form-section-title">
                                    <IoCodeSlashOutline size={14} /> Proyectos Destacados
                                </label>
                                {(datos.proyectos || []).map((proj, idx) => (
                                    <div className="form-subsection" key={idx}>
                                        <div className="form-subsection-header">
                                            <span className="form-subsection-number">{idx + 1}</span>
                                            <button type="button" className="btn-remove-mini" onClick={() => eliminarProyecto(idx)} title="Eliminar proyecto">
                                                <FiTrash2 size={12} />
                                            </button>
                                        </div>
                                        <input className="form-input" placeholder="Nombre del proyecto" value={proj.nombre || ""}
                                            onChange={(e) => actualizarProyecto(idx, "nombre", e.target.value)} />
                                        <div className="form-row">
                                            <input className="form-input" placeholder="Rol / Tecnologías" value={proj.rol || ""}
                                                onChange={(e) => actualizarProyecto(idx, "rol", e.target.value)} />
                                            <input className="form-input form-input-sm" placeholder="Período" value={proj.periodo || ""}
                                                onChange={(e) => actualizarProyecto(idx, "periodo", e.target.value)} />
                                        </div>
                                        <textarea className="form-textarea" rows={3} placeholder="• Descripción y resultados reales del proyecto..."
                                            value={proj.descripcion || ""} onChange={(e) => actualizarProyecto(idx, "descripcion", e.target.value)} />
                                    </div>
                                ))}
                                <button type="button" className="btn-add-section" onClick={agregarProyecto}>
                                    <FiPlus size={14} /> Agregar proyecto
                                </button>
                            </div>
                        )}

                        {/* Idiomas */}
                        {(tieneIdiomas || showOptionalSections) && (
                            <div className="form-section">
                                <label className="form-section-title">
                                    <IoLanguageOutline size={14} /> Idiomas
                                </label>
                                {(datos.idiomas || []).map((idi, idx) => (
                                    <div className="form-row" key={idx}>
                                        <input className="form-input" placeholder="Idioma (ej. Español, Inglés)" value={idi.idioma || ""}
                                            onChange={(e) => actualizarIdioma(idx, "idioma", e.target.value)} />
                                        <input className="form-input form-input-sm" placeholder="Nivel (opcional)" value={idi.nivel || ""}
                                            onChange={(e) => actualizarIdioma(idx, "nivel", e.target.value)} />
                                        <button type="button" className="btn-remove-mini" onClick={() => eliminarIdioma(idx)} title="Eliminar idioma">
                                            <FiTrash2 size={12} />
                                        </button>
                                    </div>
                                ))}
                                <button type="button" className="btn-add-section" onClick={agregarIdioma}>
                                    <FiPlus size={14} /> Agregar idioma
                                </button>
                            </div>
                        )}

                        {/* Enlaces Profesionales */}
                        {(tieneEnlaces || showOptionalSections) && (
                            <div
                                className={`form-section ${highlightedSection === "enlaces" ? "is-section-highlight" : ""}`}
                                data-cv-section="enlaces"
                            >
                                <label className="form-section-title">
                                    <IoLinkOutline size={14} /> Enlaces Profesionales
                                </label>
                                <input className="form-input" type="url" placeholder="LinkedIn (URL)"
                                    value={enlaces.linkedin || ""} onChange={(e) => actualizarEnlace("linkedin", e.target.value)} />
                                <div className="form-row">
                                    <input className="form-input" type="url" placeholder="GitHub (URL)"
                                        value={enlaces.github || ""} onChange={(e) => actualizarEnlace("github", e.target.value)} />
                                    <input className="form-input" type="url" placeholder="Portafolio / Web"
                                        value={enlaces.portafolio || ""} onChange={(e) => actualizarEnlace("portafolio", e.target.value)} />
                                </div>
                            </div>
                        )}

                        {(!tieneCertificaciones || !tieneProyectos || !tieneIdiomas || !tieneEnlaces) && (
                            <button
                                type="button"
                                className="btn-toggle-optional-sections"
                                onClick={() => setShowOptionalSections(prev => !prev)}
                            >
                                <FiPlus size={13} />
                                <span>{showOptionalSections ? "Ocultar campos adicionales vacíos" : "Campos adicionales (Idiomas, Certificaciones, Proyectos, Enlaces)"}</span>
                            </button>
                        )}
                    </div>
                </div>

                {/* ──── PANEL DERECHO: VISTA PREVIA (HARVARD / CRONOLÓGICO INVERSO) ──── */}
                <div id="Content_Rigth">
                    <div className="preview-toolbar">
                        <div className="preview-toolbar-left">
                            <span className="preview-toolbar-title">Formato:</span>
                            <div className="format-toggle-group">
                                <button
                                    type="button"
                                    className={`format-toggle-btn ${formato === "harvard" ? "active" : ""}`}
                                    onClick={() => cambiarFormato("harvard")}
                                    title="Formato Harvard: Clásico académico Ivy League (Times New Roman, centrado, formal)"
                                >
                                    <IoSchoolOutline size={14} />
                                    <span>Harvard</span>
                                </button>
                                <button
                                    type="button"
                                    className={`format-toggle-btn ${formato === "cronologico" ? "active" : ""}`}
                                    onClick={() => cambiarFormato("cronologico")}
                                    title="Formato Cronológico Inverso: Moderno profesional ATS (Sans-serif, línea de tiempo, experiencia reciente primero)"
                                >
                                    <IoBriefcaseOutline size={14} />
                                    <span>Cronológico Inverso</span>
                                </button>
                                <button
                                    type="button"
                                    className={`format-toggle-btn ${formato === "funcional" ? "active" : ""}`}
                                    onClick={() => cambiarFormato("funcional")}
                                    title="Formato Funcional: Centrado en competencias, habilidades y logros destacados"
                                >
                                    <IoSparklesOutline size={14} />
                                    <span>Funcional</span>
                                </button>
                            </div>
                        </div>
                        <div className="preview-toolbar-actions">
                            <span className="preview-page-badge">
                                {pagesIndicesToRender.length} {pagesIndicesToRender.length === 1 ? "hoja" : "hojas"} · Carta
                            </span>
                            <button type="button" className="btn-download" title="Descargar / Exportar a PDF" onClick={exportarCv}>
                                <FiDownload size={15} /> Exportar PDF
                            </button>
                        </div>
                    </div>

                    <div className="preview-scroll" ref={previewScrollRef}>
                        {/* Host oculto de medición exacta por bloque (mismo ancho de hoja) */}
                        <div
                            ref={measureHostRef}
                            className={`cv-measure-host preview-document ${docClass}`}
                            style={{ width: `${sheetWidth}px` }}
                            aria-hidden="true"
                        >
                            <div className="cv-sheet-measure">
                                <div className="cv-sheet-content">
                                    {bloques.map((blk) => (
                                        <div
                                            key={blk.id}
                                            className={`cv-block cv-measure-block ${blk.blockKind === "header"
                                                ? "cv-block-header"
                                                : blk.blockKind === "section"
                                                    ? "cv-block-section"
                                                    : "cv-block-cont"
                                                }`}
                                        >
                                            {blk.node}
                                        </div>
                                    ))}
                                </div>
                            </div>
                        </div>

                        {/* Documento paginado en hojas físicas Carta (8.5in × 11in) */}
                        <div className={`preview-document ${docClass} preview-paginated`}>
                            {pagesIndicesToRender.map((idxList, pageIdx) => (
                                <div className="cv-sheet-wrapper" key={`sheet-${pageIdx}`}>
                                    <article
                                        className={`cv-sheet ${docClass}`}
                                        data-page={pageIdx + 1}
                                        style={{ minHeight: `${sheetMinHeightPx}px` }}
                                    >
                                        <div className="cv-sheet-content">
                                            {idxList.map((blkIdx) => {
                                                const blk = bloques[blkIdx];
                                                if (!blk) return null;
                                                return (
                                                    <div
                                                        key={blk.id}
                                                        className={`cv-block ${blk.blockKind === "header"
                                                            ? "cv-block-header"
                                                            : blk.blockKind === "section"
                                                                ? "cv-block-section"
                                                                : "cv-block-cont"
                                                            }`}
                                                    >
                                                        {blk.node}
                                                    </div>
                                                );
                                            })}
                                        </div>
                                    </article>
                                    <div className="cv-sheet-page-label">
                                        Hoja {pageIdx + 1} de {pagesIndicesToRender.length}
                                    </div>
                                </div>
                            ))}
                        </div>
                    </div>
                </div>
            </div>
        </div>
    );
}
