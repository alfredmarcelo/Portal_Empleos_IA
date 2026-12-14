/**
 * Utilidades para normalizar de forma compacta y uniforme los 6 campos
 * clave de las vacantes: Sueldo, Empresa, Ubicación, Distancia, Horario, Telefono/WS.
 */

export function normalizarSueldo(sueldoRaw, sueldoNum = 0) {
    if (!sueldoRaw && !sueldoNum) return "A convenir";
    const s = String(sueldoRaw || "").trim();
    const esUsd = /(?:us\$|\busd\b)/i.test(s);
    const pref = esUsd ? "US$" : "RD$";
    const minUmbral = esUsd ? 100 : 1000;

    if (!s || /^(no especificado|desconocido|none|null|0|0 dop|0 usd|a convenir|a discutir)$/i.test(s)) {
        const n = Number(sueldoNum);
        return n >= 1000 ? `${pref} ${n.toLocaleString('en-US')}` : "A convenir";
    }

    // Tarifa por hora en USD (ej. US$ 15/h o US$ 40 - 60/h)
    if (esUsd && /(?:\/\s*hr?\b|an?\s+hour|por\s+hora|hourly)/i.test(s)) {
        const mHrRange = s.match(/(\d+(?:\.\d{1,2})?)\s*(?:-|–|a|hasta)\s*(?:us\$|\busd\b|\$)?\s*(\d+(?:\.\d{1,2})?)/i);
        if (mHrRange) return `US$ ${mHrRange[1]} - ${mHrRange[2]}/h`;
        const mHr = s.match(/(\d+(?:\.\d{1,2})?)/);
        if (mHr) return `US$ ${mHr[1]}/h`;
    }

    // Rango salarial (ej. 20,000 a 35,000 o US$ 1,500 - 3,000)
    const mRange = s.match(/(?:(?:RD|DOP|US)?\$|USD)?\s*([\d,]+)\s*(?:a|-|hasta|–)\s*(?:(?:RD|DOP|US)?\$|USD)?\s*([\d,]+)/i);
    if (mRange) {
        const n1 = parseInt(mRange[1].replace(/,/g, ''), 10);
        const n2 = parseInt(mRange[2].replace(/,/g, ''), 10);
        if (n1 >= minUmbral && n2 >= minUmbral) {
            return `${pref} ${n1.toLocaleString('en-US')} - ${n2.toLocaleString('en-US')}`;
        }
    }

    // Monto numérico único
    const mNum = s.match(/(?:(?:RD|DOP|US)?\$|USD)?\s*([\d,]{3,}(?:\.\d{2})?)/i);
    if (mNum) {
        const n = Math.floor(parseFloat(mNum[1].replace(/,/g, '')));
        if (n >= minUmbral) {
            return `${pref} ${n.toLocaleString('en-US')}`;
        }
    }

    const n = Number(sueldoNum);
    if (n >= minUmbral) return `${pref} ${n.toLocaleString('en-US')}`;

    return "A convenir";
}

export function normalizarEmpresa(empresaRaw, puesto = "") {
    if (!empresaRaw) return "Confidencial";
    let e = String(empresaRaw).trim();

    // Quitar dominios web
    e = e.replace(/\.(com|org|net|edu|gob)?(\.do|\.es|\.co|\.mx)?$/i, '').trim();
    // Quitar sufijos societarios
    e = e.replace(/[\s,]+(S\.?R\.?L\.?|S\.?A\.?S\.?|S\.?A\.?|INC\.?|C\.?\s*POR\s*A\.?|E\.?I\.?R\.?L\.?)\.?$/i, '').trim();

    const genericos = /^(|confidencial|empresa confidencial|no especificado|no especificada|desconocido|desconocida|none|null|n\/a|empresa|empresa de servicios|importante empresa|reconocida empresa|prestigiosa empresa)$/i;
    if (genericos.test(e) || /proveedor p[uú]blico|no disponible|ningun[oa]\s*\(/i.test(e)) return "Confidencial";
    if (puesto && e.toLowerCase() === String(puesto).trim().toLowerCase()) return "Confidencial";

    const conectores = new Set(["de", "del", "la", "el", "en", "y", "e", "o", "por", "para"]);
    const palabras = e.split(/\s+/).filter(Boolean);
    const resultado = palabras.map((p, i) => {
        if (p.length <= 4 && /^[A-Z]+$/.test(p)) return p;
        if (i > 0 && conectores.has(p.toLowerCase())) return p.toLowerCase();
        return p.charAt(0).toUpperCase() + p.slice(1).toLowerCase();
    }).join(" ");

    return resultado || "Confidencial";
}

export function normalizarUbicacion(ubicacionRaw) {
    let u = String(ubicacionRaw || "Santo Domingo").trim();

    if (/\b(remoto|remote|latam|latin\s*america|worldwide|anywhere|americas|ee\.?\s*uu|usa|united\s*states|global)\b/i.test(u)) {
        const siglas = { latam: "LATAM", usa: "USA", rd: "RD", "ee.": "EE.", "uu.": "UU.", "ee.uu.": "EE.UU.", uk: "UK" };
        const conectores = new Set(["de", "del", "la", "el", "en", "y", "o", "/"]);
        return u.replace(/\s+/g, " ").replace(/^[,.\-\s]+|[,.\-\s]+$/g, "").split(" ").map((tok, i) => {
            const inner = tok.replace(/[()]/g, "").toLowerCase();
            if (siglas[inner]) return tok.replace(new RegExp(inner, "i"), siglas[inner]);
            if (i > 0 && conectores.has(tok.toLowerCase())) return tok.toLowerCase();
            if (tok.startsWith("(") && tok.length > 1) {
                const sub = tok.slice(1).replace(/\)$/, "");
                const suf = tok.endsWith(")") ? ")" : "";
                return "(" + (siglas[sub.toLowerCase()] || (sub.charAt(0).toUpperCase() + sub.slice(1).toLowerCase())) + suf;
            }
            return tok.charAt(0).toUpperCase() + tok.slice(1).toLowerCase();
        }).join(" ") || "Remoto";
    }

    // Eliminar mención de país
    u = u.replace(/[\s,]+(Rep[uú]blica\s+Dominicana|Rep\.?\s*Dom\.?|R\.?D\.?)\.?$/i, '').trim();
    u = u.replace(/^(Rep[uú]blica\s+Dominicana|Rep\.?\s*Dom\.?|R\.?D\.?)[\s,]+/i, '').trim();
    u = u.replace(/^(Sector|Barrio|Zona|En|Ubicad[oa]\s*en)\s+/i, '').trim();

    if (/^(|desconocido|desconocida|no especificado|no especificada|none|null|rep[uú]blica\s+dominicana|rd)$/i.test(u)) {
        return "Santo Domingo";
    }

    u = u.replace(/santo\s+domingo\s+de\s+guzm[aá]n/i, 'Distrito Nacional');
    u = u.replace(/distrito\s+nacional,\s*santo\s+domingo/i, 'Distrito Nacional');
    u = u.replace(/santiago\s+de\s+los\s+caballeros/i, 'Santiago');

    let partes = u.split(",").map(p => p.trim()).filter(Boolean);
    if (partes.length >= 2) {
        if (partes[1].toLowerCase().includes(partes[0].toLowerCase())) {
            partes = [partes[1]];
        } else if (partes[0].toLowerCase().includes(partes[1].toLowerCase())) {
            partes = [partes[0]];
        } else if (partes.length > 2) {
            partes = [partes[0], partes[partes.length - 1]];
        }
    }

    const uFinal = partes.join(", ") || "Santo Domingo";
    const conectores = new Set(["de", "del", "la", "el", "en", "y"]);
    return uFinal.split(/\s+/).map((w, i) => {
        if (!w) return "";
        if (i > 0 && conectores.has(w.toLowerCase())) return w.toLowerCase();
        return w.charAt(0).toUpperCase() + w.slice(1).toLowerCase();
    }).join(" ");
}

export function normalizarHorario(horarioRaw) {
    const h = String(horarioRaw || "").trim().toLowerCase();
    if (!h || /^(no especificado|desconocido|none|null|indefinido|a convenir)$/i.test(h)) {
        return "Tiempo Completo";
    }

    if (/medio tiempo|part time|part-time|media jornada|medio-tiempo/i.test(h)) return "Medio Tiempo";
    if (/rotativo|turnos rotativos/i.test(h)) return "Turnos Rotativos";
    if (/fin de semana|fines de semana|sabados y domingos/i.test(h)) return "Fines de Semana";

    const mHoras = h.match(/(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s*(?:a|-)\s*(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)/i);
    const horasStr = mHoras ? ` (${mHoras[1].replace(/\s+/g, '')}-${mHoras[2].replace(/\s+/g, '')})` : "";

    if (/lunes a viernes|lun a vie|lunes-viernes/i.test(h)) {
        return mHoras ? `Lun-Vie${horasStr}` : "Lunes a Viernes";
    }
    if (/tiempo completo|full time|full-time|completo|jornada completa/i.test(h)) {
        return mHoras ? `Completo${horasStr}` : "Tiempo Completo";
    }

    return "Tiempo Completo";
}

export function normalizarTelefono(telRaw) {
    if (!telRaw) return "Sin teléfono";
    const s = String(telRaw).trim();
    if (/^(|no especificado|desconocido|none|null|sin telefono|sin teléfono)$/i.test(s)) {
        return "Sin teléfono";
    }

    const patron = /(?:(?:\+?1[\s.-]?)?\(?(8[024]9)\)?[\s.-]?(\d{3})[\s.-]?(\d{4}))\b/g;
    const matches = [];
    let match;
    while ((match = patron.exec(s)) !== null) {
        matches.push(`${match[1]}-${match[2]}-${match[3]}`);
    }

    if (matches.length > 0) {
        const unicos = [...new Set(matches)];
        return unicos.slice(0, 2).join(" / ");
    }

    return "Sin teléfono";
}

/**
 * Normaliza un arreglo crudo de vacantes del backend en la estructura estándar `{ id, payload }`
 * usada por las listas, mapas, vista de detalle y tarjetas del Chat IA.
 */
export function normalizarVacantesBackend(vacantesRaw = [], filtroFn = null) {
    if (!Array.isArray(vacantesRaw) || vacantesRaw.length === 0) return [];

    const normalizadas = vacantesRaw.map((v, index) => {
        const p = v?.payload || v || {};
        const puestoNorm = p.Puesto || p.puesto || "Puesto no especificado";
        const sueldoNorm = normalizarSueldo(p.Sueldo_Texto || p.Sueldo, p.sueldo);
        const empresaNorm = normalizarEmpresa(p.Nombre_Empresa || p.nombre_empresa || p.Empresa, puestoNorm);
        const ubicacionNorm = normalizarUbicacion(p.Ubicacion || p.ubicacion || p.Direccion);
        const horarioNorm = normalizarHorario(p.Horario || p.horario);
        const telefonoNorm = normalizarTelefono(p.Telefono || p.Numero_Telefono || p.telefono || p.numero_telefono);

        return {
            id: v?.id || p.id_oferta || index + 1,
            payload: {
                id_oferta: p.id_oferta || v?.id || "",
                portal: p.portal || "",
                Puesto: puestoNorm,
                Modalidad: p.Modalidad || p.modalidad || "Presencial",
                Sueldo: sueldoNorm,
                Sueldo_Texto: sueldoNorm,
                Horario: horarioNorm,
                Ubicacion: ubicacionNorm,
                Descripcion: p.Descripcion || p.descripcion || "",
                Beneficios: Array.isArray(p.Beneficios)
                    ? p.Beneficios
                    : (Array.isArray(p.beneficios) ? p.beneficios : ["Beneficios de ley"]),
                Requisitos: p.Requisitos || p.requisitos || (
                    Array.isArray(p.detalles?.requisitos_educativos)
                        ? p.detalles.requisitos_educativos
                        : (p.detalles?.requisitos_educativos ? [p.detalles.requisitos_educativos] : null)
                ),
                Direccion: p.Direccion || p.direccion || ubicacionNorm,
                Nombre_Empresa: empresaNorm,
                Telefono: telefonoNorm,
                Numero_Telefono: telefonoNorm,
                Email: p.Email || p.email || "No especificado",
                URL: p.URL || p.url_oferta || p.url || "",
                url_oferta: p.url_oferta || p.URL || p.url || "",
                url_postular: p.url_postular || "",
                no_existe: Boolean(p.no_existe),
                bloqueada: Boolean(p.bloqueada || p.no_existe),
                postulada: Boolean(p.postulada || p.ya_postulada),
                motivo_no_existe: p.motivo_no_existe || "",
                disponible_automatizacion: typeof p.disponible_automatizacion === "boolean" ? p.disponible_automatizacion : undefined,
                requiere_cedula: typeof p.requiere_cedula === "boolean" ? p.requiere_cedula : undefined,
                latitud: p.latitud ?? p.lat ?? null,
                longitud: p.longitud ?? p.lng ?? p.lon ?? null,
                ubicacion_exacta: typeof p.ubicacion_exacta === "boolean" ? p.ubicacion_exacta : undefined,
                sector: p.sector || null,
                fecha_publicacion: p.fecha_publicacion || p.fecha || p.Fecha || "Reciente",
                ...(p.cv_nombre || v?.cv_nombre ? { cv_nombre: p.cv_nombre || v?.cv_nombre } : {}),
                ...(p.afinidad_pct !== undefined || v?.afinidad_pct !== undefined
                    ? { afinidad_pct: p.afinidad_pct ?? v?.afinidad_pct }
                    : {}),
                ...(p.motivo_ia || v?.motivo_ia ? { motivo_ia: p.motivo_ia || v?.motivo_ia } : {}),
            }
        };
    });

    return typeof filtroFn === "function" ? normalizadas.filter(filtroFn) : normalizadas;
}
