/**
 * Analizador de calidad de currículum (100% local, sin IA).
 *
 * Reglas basadas en buenas prácticas de reclutamiento:
 *  - Estudio de eye-tracking de The Ladders: el reclutador hace un primer escaneo de ~6-7 s
 *    mirando nombre, cargo, empresa, fechas y educación.
 *  - Fórmula XYZ (Laszlo Bock, ex-SVP de People Operations de Google):
 *    "Logré [X] medido por [Y] haciendo [Z]".
 *  - Compatibilidad ATS: una columna, títulos estándar, sin tablas/iconos/barras de nivel.
 *  - Viñetas: verbo de acción + qué hiciste + resultado medible; 3-6 por puesto reciente.
 *  - Longitud: 1 página (<10 años de experiencia), máximo 2.
 *  - No incluir datos personales sensibles (cédula, estado civil, fecha de nacimiento).
 */

const quitarAcentos = (s) =>
    String(s || "")
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "")
        .toLowerCase();

// Raíces de verbos de acción (cubre pasado, presente e infinitivo: "Lideré", "Lidero", "Liderar").
const RAICES_VERBOS_ACCION = [
    "lider", "desarroll", "implement", "disen", "optimiz", "reduj", "reduc", "aument", "gestion",
    "coordin", "automatiz", "migr", "constru", "lanz", "negoci", "capacit", "supervis", "mejor",
    "logr", "cre", "administr", "analiz", "resolv", "resol", "atend", "vend", "elabor", "organiz",
    "planific", "ejecut", "configur", "despleg", "despleg", "mantuv", "manten", "monitore", "redact",
    "gener", "increment", "disminu", "ahorr", "entreg", "dirig", "impuls", "establec", "integr",
    "document", "instal", "brind", "asesor", "prepar", "proces", "control", "evalu", "investig",
    "program", "digitaliz", "estandariz", "reorganiz", "diagnostic", "repar", "soport", "factur",
    "cobr", "registr", "verific", "audit", "form", "ensen", "conduj", "conduc", "atraj", "captur",
    "conquist", "consolid", "defin", "detect", "dict", "duplic", "encabez", "escal", "estructur",
    "fund", "garantiz", "identific", "introduj", "lider", "maximiz", "minimiz", "moderniz",
    "orient", "presente", "present", "priori", "produj", "produc", "propus", "propon", "public",
    "recuper", "rediseñ", "redisen", "refactoriz", "renov", "represent", "reestructur", "simplific",
    "supervis", "tradu", "transform", "triplic", "valid", "virtualiz", "contrat", "recluto", "reclut",
    "seleccion", "entren", "mentor", "atendi", "atend", "manej", "opere", "oper", "cumpl",
    // Pretérito con "c" (Automaticé, Optimicé, Organicé, Analicé...)
    "automatic", "optimic", "organic", "analic", "digitalic", "estandaric", "modernic", "garantic",
    "maximic", "minimic", "virtualic", "refactoric", "reorganic", "simplifiqu", "planifiqu",
    "comuniqu", "practiqu", "verifiqu", "identifiqu", "busqu", "lleg", "obtuv", "consegu",
];

const FRASES_DEBILES = [
    "responsable de", "responsable del", "encargado de", "encargada de", "a cargo de",
    "ayude", "ayudar", "ayudaba", "participe", "participar", "participaba", "colabore en",
    "tareas de", "funciones de", "apoyo en", "apoye en", "me encargaba", "estuve a cargo",
    "trabaje en", "trabaje como",
];

const CLICHES_RESUMEN = [
    "proactivo", "proactiva", "dinamico", "dinamica", "apasionado", "apasionada",
    "orientado a resultados", "orientada a resultados", "trabajo en equipo", "trabajar en equipo",
    "persona responsable", "responsable y puntual", "puntual", "honesto", "honesta",
    "motivado", "motivada", "perfeccionista", "ganas de aprender", "facilidad de aprendizaje",
    "persona comprometida", "excelentes relaciones interpersonales", "buena actitud",
    "busco una oportunidad", "en busca de una oportunidad", "deseo formar parte",
];

const PATRONES_DATOS_SENSIBLES = [
    { re: /c[eé]dula|\b\d{3}-\d{7}-\d\b/i, etiqueta: "cédula" },
    { re: /estado civil|\bsolter[oa]\b|\bcasad[oa]\b|\bdivorciad[oa]\b|\bviud[oa]\b/i, etiqueta: "estado civil" },
    { re: /fecha de nacimiento|naci[oó] el|\b\d{1,2}\s*años de edad\b|\bedad\s*:/i, etiqueta: "edad o fecha de nacimiento" },
    { re: /nacionalidad|religi[oó]n|\bhijos\b/i, etiqueta: "nacionalidad, religión o hijos" },
];

const RE_EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
const RE_CIFRA = /\d|%|\$|\bun millon\b|\bmiles\b|\bdoble\b|\btriple\b/i;
const RE_ANIO = /\b(19|20)\d{2}\b|presente|actual|actualidad/i;
const RE_DIRECCION_COMPLETA = /\bcalle\b|\bc\/|\bapto\b|\bapartamento\b|\bresidencial\b|\bmanzana\b|#\s*\d|\bno\.\s*\d/i;

export function dividirBullets(texto) {
    return String(texto || "")
        .split("\n")
        .map((l) => l.replace(/^[•\-\*·▪►✓]\s*/, "").trim())
        .filter(Boolean);
}

export function empiezaConVerboAccion(texto) {
    const primera = quitarAcentos(texto).replace(/^[^a-zñ]+/, "").split(/\s+/)[0] || "";
    if (primera.length < 3) return false;
    return RAICES_VERBOS_ACCION.some((r) => primera.startsWith(r));
}

export function tieneFraseDebil(texto) {
    const t = quitarAcentos(texto);
    return FRASES_DEBILES.some((f) => t.startsWith(f) || t.includes(` ${f}`));
}

export function analizarBullet(texto) {
    const palabras = String(texto || "").trim().split(/\s+/).filter(Boolean).length;
    return {
        verbo: empiezaConVerboAccion(texto),
        cifra: RE_CIFRA.test(texto),
        debil: tieneFraseDebil(texto),
        largo: palabras > 35,
        corto: palabras > 0 && palabras < 5,
        palabras,
    };
}

/** Resumen compacto de las viñetas de una experiencia para mostrar en línea. */
export function resumenVinetas(descripcion) {
    const bullets = dividirBullets(descripcion);
    const analisis = bullets.map(analizarBullet);
    return {
        total: bullets.length,
        conVerbo: analisis.filter((a) => a.verbo).length,
        conCifra: analisis.filter((a) => a.cifra).length,
        debiles: analisis.filter((a) => a.debil).length,
        largas: analisis.filter((a) => a.largo).length,
    };
}

const contarPalabras = (s) => String(s || "").trim().split(/\s+/).filter(Boolean).length;

function check(id, ok, puntos, max, severidad, mensaje, consejo, seccion) {
    return { id, ok: Boolean(ok), puntos: ok ? max : puntos, max, severidad, mensaje, consejo, seccion };
}

/**
 * Analiza el CV y devuelve puntaje 0-100, nivel y lista de verificaciones por categoría.
 * @param {object} datos - `cv.datos` del editor.
 * @param {{ paginas?: number }} opciones
 */
export function analizarCalidadCv(datos = {}, opciones = {}) {
    const d = datos || {};
    const paginas = Number(opciones.paginas) || 1;
    const enlaces = d.enlaces || {};
    const experiencia = (Array.isArray(d.experiencia) ? d.experiencia : []).filter(
        (e) => e && (e.puesto || e.empresa || e.descripcion)
    );
    const educacion = (Array.isArray(d.educacion) ? d.educacion : []).filter((e) => e && (e.titulo || e.institucion));
    const habilidades = (Array.isArray(d.habilidades) ? d.habilidades : []).map((h) => String(h || "").trim()).filter(Boolean);

    const categorias = [];

    // ── 1. Encabezado y contacto (15) ──
    const ubic = String(d.ubicacion || "");
    categorias.push({
        id: "contacto",
        titulo: "Encabezado y contacto",
        checks: [
            check("nombre", contarPalabras(d.nombreCompleto) >= 2, 0, 4, "alta",
                "Nombre y apellido visibles",
                "Es lo primero que mira el reclutador. Escribe nombre y al menos un apellido.", "datos"),
            check("email", RE_EMAIL.test(String(d.email || "").trim()), 0, 4, "alta",
                "Correo electrónico válido",
                "Usa un correo profesional tipo nombre.apellido@dominio.com.", "datos"),
            check("telefono", String(d.telefono || "").replace(/\D/g, "").length >= 10, 0, 3, "media",
                "Teléfono de contacto completo",
                "Incluye el número con código de área (ej. 809/829/849).", "datos"),
            check("ubicacion", ubic.trim().length >= 3 && !RE_DIRECCION_COMPLETA.test(ubic), ubic.trim() ? 1 : 0, 2, "baja",
                "Ubicación como ciudad/provincia (no dirección completa)",
                "Basta con 'Santo Domingo, RD'. La dirección exacta no aporta y expone datos personales.", "datos"),
            check("linkedin", Boolean(String(enlaces.linkedin || "").trim()), 0, 2, "baja",
                "Perfil de LinkedIn o portafolio",
                "Un enlace a LinkedIn/portafolio permite validar tu trayectoria rápidamente.", "enlaces"),
        ],
    });

    // ── 2. Titular y resumen (15) ──
    const resumen = String(d.resumen || "");
    const palabrasResumen = contarPalabras(resumen);
    const resumenNorm = quitarAcentos(resumen);
    const clichesEncontrados = CLICHES_RESUMEN.filter((c) => resumenNorm.includes(c));
    categorias.push({
        id: "resumen",
        titulo: "Titular y resumen",
        checks: [
            check("titular", contarPalabras(d.profesionTitulo) >= 1, 0, 4, "alta",
                "Titular profesional claro",
                "Un cargo concreto (ej. 'Analista de Datos', 'Técnico de Soporte TI') ancla la lectura en los primeros segundos.", "datos"),
            check("resumen_largo", palabrasResumen >= 30 && palabrasResumen <= 90,
                palabrasResumen > 0 ? 3 : 0, 6, palabrasResumen === 0 ? "alta" : "media",
                palabrasResumen === 0
                    ? "Falta el resumen profesional"
                    : `Resumen de 3-4 líneas (tiene ${palabrasResumen} palabras; ideal 30-90)`,
                "Di quién eres, años de experiencia, especialidad y un logro clave. Ej: 'Técnico de soporte con 4 años administrando 120+ equipos...'.", "resumen"),
            check("resumen_cliches", resumen.trim() && clichesEncontrados.length === 0, resumen.trim() ? 1 : 0, 3, "media",
                clichesEncontrados.length
                    ? `Evita adjetivos vacíos: ${clichesEncontrados.slice(0, 3).map((c) => `"${c}"`).join(", ")}`
                    : "Resumen sin adjetivos vacíos",
                "Palabras como 'proactivo' o 'dinámico' las usa todo el mundo. Reemplázalas por hechos demostrables.", "resumen"),
            check("resumen_enfoque", resumen.trim() && !/^(\s*)(soy una persona|busco|deseo|mi objetivo)/i.test(resumen), resumen.trim() ? 0 : 0, 2, "baja",
                "Resumen enfocado en lo que aportas (no en lo que buscas)",
                "Empieza por tu valor profesional, no por 'Busco una oportunidad...'.", "resumen"),
        ],
    });

    // ── 3. Experiencia (35) ──
    const expCompletas = experiencia.filter((e) => e.puesto && e.empresa);
    const expConFecha = experiencia.filter((e) => RE_ANIO.test(String(e.periodo || "")));
    const todasBullets = experiencia.flatMap((e) => dividirBullets(e.descripcion));
    const analisisBullets = todasBullets.map(analizarBullet);
    const nBul = analisisBullets.length;
    const pctVerbo = nBul ? analisisBullets.filter((a) => a.verbo).length / nBul : 0;
    const pctCifra = nBul ? analisisBullets.filter((a) => a.cifra).length / nBul : 0;
    const nDebiles = analisisBullets.filter((a) => a.debil).length;
    const nLargas = analisisBullets.filter((a) => a.largo).length;
    const bulletsReciente = experiencia.length ? dividirBullets(experiencia[0].descripcion).length : 0;

    categorias.push({
        id: "experiencia",
        titulo: "Experiencia y logros",
        checks: [
            check("exp_completa", expCompletas.length >= 1, 0, 6, "alta",
                "Al menos un puesto con cargo y empresa",
                "Cargo y empresa son de los datos que más se miran en el escaneo inicial.", "experiencia"),
            check("exp_fechas", experiencia.length > 0 && expConFecha.length === experiencia.length,
                expConFecha.length > 0 ? 2 : 0, 4, "media",
                "Fechas en todos los puestos (mes/año – mes/año)",
                "Usa un formato consistente, ej. 'Ene 2022 – Presente'. Las fechas faltantes generan dudas.", "experiencia"),
            check("exp_bullets", bulletsReciente >= 3 && bulletsReciente <= 6, bulletsReciente > 0 ? 3 : 0, 6, "media",
                `Puesto más reciente con 3-6 viñetas (tiene ${bulletsReciente})`,
                "Escribe una viñeta por línea. Prioriza logros sobre tareas.", "experiencia"),
            check("exp_verbos", nBul > 0 && pctVerbo >= 0.6, nBul > 0 ? Math.round(7 * pctVerbo) : 0, 7, "media",
                nBul ? `Viñetas que inician con verbo de acción: ${Math.round(pctVerbo * 100)}% (meta ≥60%)` : "Viñetas que inician con verbo de acción",
                "Empieza con verbos como Lideré, Implementé, Reduje, Automaticé, Gestioné.", "experiencia"),
            check("exp_cifras", nBul > 0 && pctCifra >= 0.4, nBul > 0 ? Math.round(8 * Math.min(1, pctCifra / 0.4) * 0.6) : 0, 8, "alta",
                nBul ? `Logros cuantificados: ${Math.round(pctCifra * 100)}% de viñetas con cifras (meta ≥40%)` : "Logros cuantificados con cifras",
                "Agrega escala, frecuencia o resultado: nº de usuarios/equipos, % de mejora, tiempo ahorrado. Solo datos reales.", "experiencia"),
            check("exp_debiles", nBul > 0 && nDebiles === 0 && nLargas === 0, nBul > 0 ? 2 : 0, 4, "baja",
                nDebiles
                    ? `${nDebiles} viñeta(s) con frases débiles ("Responsable de", "Ayudé en"...)`
                    : nLargas ? `${nLargas} viñeta(s) demasiado largas (>35 palabras)` : "Viñetas directas y breves",
                "Cambia 'Responsable de...' por lo que lograste. Mantén cada viñeta en 1-2 líneas.", "experiencia"),
        ],
    });

    // ── 4. Habilidades (15) ──
    const habNorm = habilidades.map(quitarAcentos);
    const duplicadas = habNorm.length - new Set(habNorm).size;
    const habLargas = habilidades.filter((h) => contarPalabras(h) > 5).length;
    categorias.push({
        id: "habilidades",
        titulo: "Habilidades",
        checks: [
            check("hab_cantidad", habilidades.length >= 6 && habilidades.length <= 15, habilidades.length >= 3 ? 4 : 0, 8,
                habilidades.length === 0 ? "alta" : "media",
                `Entre 6 y 15 habilidades concretas (tiene ${habilidades.length})`,
                "Lista herramientas, software y técnicas específicas (ej. Excel avanzado, SAP, Python). Los ATS filtran por estas palabras clave.", "habilidades"),
            check("hab_duplicadas", habilidades.length > 0 && duplicadas === 0, 0, 3, "baja",
                duplicadas ? `${duplicadas} habilidad(es) repetida(s)` : "Sin habilidades repetidas",
                "Elimina duplicados para que la sección se lea limpia.", "habilidades"),
            check("hab_formato", habilidades.length > 0 && habLargas === 0, 0, 4, "baja",
                habLargas ? `${habLargas} habilidad(es) escritas como frase larga` : "Habilidades en formato corto (palabras clave)",
                "Usa términos cortos: 'Atención al cliente' en vez de 'Tengo mucha experiencia atendiendo clientes'.", "habilidades"),
        ],
    });

    // ── 5. Educación (10) ──
    const eduCompleta = educacion.filter((e) => e.titulo && e.institucion);
    categorias.push({
        id: "educacion",
        titulo: "Educación",
        checks: [
            check("edu_completa", eduCompleta.length >= 1, educacion.length ? 3 : 0, 6, "media",
                "Título e institución",
                "Incluye el título obtenido o en curso y la institución.", "educacion"),
            check("edu_fecha", educacion.length > 0 && educacion.every((e) => RE_ANIO.test(String(e.periodo || ""))), 0, 4, "baja",
                "Año de graduación o 'En curso'",
                "Indica el año de finalización o 'En curso' si aún estudias.", "educacion"),
        ],
    });

    // ── 6. Formato y ATS (10) ──
    const textoGlobal = [d.resumen, d.ubicacion, ...experiencia.map((e) => e.descripcion)].join("\n");
    const sensibles = PATRONES_DATOS_SENSIBLES.filter((p) => p.re.test(textoGlobal)).map((p) => p.etiqueta);
    const largoOk = paginas <= 1 || (paginas === 2 && experiencia.length >= 3);
    categorias.push({
        id: "formato",
        titulo: "Formato y ATS",
        checks: [
            check("largo", largoOk, paginas === 2 ? 2 : 0, 5, paginas > 2 ? "alta" : "media",
                `Extensión adecuada (actualmente ${paginas} ${paginas === 1 ? "hoja" : "hojas"})`,
                "1 página si tienes menos de ~10 años de experiencia; 2 como máximo. Recorta lo que no aporte al puesto objetivo.", "formato"),
            check("sensibles", sensibles.length === 0, 0, 3, "media",
                sensibles.length ? `Datos personales innecesarios: ${sensibles.join(", ")}` : "Sin datos personales sensibles",
                "No incluyas cédula, estado civil, edad, religión ni hijos: ocupan espacio y pueden generar sesgos.", "resumen"),
            check("una_columna", true, 0, 2, "baja",
                "Diseño de una columna compatible con ATS",
                "Los formatos Harvard, Cronológico y Funcional de AutoEmpleo ya son de una sola columna y sin tablas.", "formato"),
        ],
    });

    let total = 0;
    let max = 0;
    categorias.forEach((cat) => {
        cat.puntos = cat.checks.reduce((acc, c) => acc + c.puntos, 0);
        cat.max = cat.checks.reduce((acc, c) => acc + c.max, 0);
        total += cat.puntos;
        max += cat.max;
    });

    const puntaje = max ? Math.round((total / max) * 100) : 0;
    const nivel =
        puntaje >= 85 ? { id: "excelente", texto: "Excelente" }
            : puntaje >= 70 ? { id: "bueno", texto: "Bueno" }
                : puntaje >= 50 ? { id: "mejorable", texto: "Mejorable" }
                    : { id: "debil", texto: "Necesita trabajo" };

    const pesoSev = { alta: 0, media: 1, baja: 2 };
    const pendientes = categorias
        .flatMap((cat) => cat.checks.filter((c) => !c.ok).map((c) => ({ ...c, categoria: cat.titulo })))
        .sort((a, b) => pesoSev[a.severidad] - pesoSev[b.severidad] || (b.max - b.puntos) - (a.max - a.puntos));

    return { puntaje, nivel, categorias, pendientes };
}

/** Contenido de la guía (resumen de la investigación). */
export const GUIA_BUEN_CV = [
    {
        id: "escaneo",
        titulo: "Tienes ~6-7 segundos",
        texto: "En el estudio de eye-tracking de The Ladders, los reclutadores hacen un primer escaneo rápido en forma de \"F\". Lo que más miran: nombre, cargo actual, empresa, fechas y educación.",
        puntos: [
            "Titular profesional claro justo debajo de tu nombre.",
            "Cargos, empresas y fechas fáciles de ubicar.",
            "Nada de bloques de texto densos: usa viñetas.",
        ],
    },
    {
        id: "estructura",
        titulo: "Estructura recomendada",
        texto: "Un orden estándar ayuda tanto a las personas como a los sistemas ATS que filtran CVs automáticamente.",
        puntos: [
            "1. Nombre, titular y contacto (ciudad, teléfono, correo, LinkedIn).",
            "2. Resumen profesional de 3-4 líneas.",
            "3. Experiencia en orden cronológico inverso (lo más reciente primero).",
            "4. Educación (antes de experiencia si estás empezando).",
            "5. Habilidades técnicas y herramientas.",
            "6. Certificaciones, proyectos e idiomas si suman al puesto.",
        ],
    },
    {
        id: "xyz",
        titulo: "Fórmula XYZ para tus logros",
        texto: "Popularizada por Laszlo Bock (ex-director de People Operations de Google): \"Logré [X], medido por [Y], haciendo [Z]\".",
        ejemplo: {
            antes: "Responsable del soporte técnico de la oficina.",
            despues: "Reduje en 40% los tickets repetidos de 120 usuarios documentando soluciones y automatizando la instalación de software.",
        },
        puntos: [
            "Empieza con un verbo de acción en pasado.",
            "Explica qué hiciste y con qué herramienta.",
            "Cierra con el resultado o el alcance.",
        ],
    },
    {
        id: "cuantificar",
        titulo: "Cuantifica, aunque no vendas",
        texto: "No necesitas cifras de dinero. Hay muchas formas honestas de dar escala a tu trabajo:",
        puntos: [
            "Alcance: nº de clientes atendidos, equipos administrados, personas a cargo.",
            "Frecuencia/volumen: tickets por semana, pedidos por día, reportes mensuales.",
            "Tiempo: de 3 días a 4 horas, entregas antes de plazo.",
            "Calidad: % de satisfacción, reducción de errores o reclamos.",
            "Nunca inventes cifras: usa rangos defendibles si no tienes el dato exacto.",
        ],
    },
    {
        id: "ats",
        titulo: "Compatible con ATS",
        texto: "Muchas empresas usan software (ATS) que lee tu CV antes que una persona. Si no lo entiende, te descarta.",
        puntos: [
            "Una sola columna, sin tablas, cuadros de texto ni iconos.",
            "Títulos estándar: Experiencia, Educación, Habilidades.",
            "Sin barras de nivel ni estrellas en habilidades.",
            "PDF de texto real (que puedas seleccionar el texto).",
            "Usa las mismas palabras clave de la vacante.",
        ],
    },
    {
        id: "evitar",
        titulo: "Lo que debes evitar",
        texto: "Errores comunes que restan puntos en los primeros segundos:",
        puntos: [
            "Datos sensibles: cédula, estado civil, edad, religión, hijos.",
            "Adjetivos vacíos: proactivo, dinámico, apasionado, responsable.",
            "Listas de tareas ('Responsable de...') en vez de logros.",
            "Faltas de ortografía y formatos de fecha inconsistentes.",
            "Más de 2 páginas o 'Referencias disponibles a solicitud'.",
            "Foto, a menos que la vacante la pida.",
        ],
    },
    {
        id: "personalizar",
        titulo: "Personaliza por vacante",
        texto: "Un CV genérico rinde menos. Ajusta titular, resumen y habilidades al lenguaje de cada oferta.",
        puntos: [
            "Usa 'Duplicar CV' para crear una versión por área (ej. Soporte TI, Ventas).",
            "Copia los términos exactos de la oferta si realmente los dominas.",
            "Recorta experiencia que no aporta al puesto objetivo.",
        ],
    },
];

export const VERBOS_SUGERIDOS = [
    "Lideré", "Implementé", "Desarrollé", "Reduje", "Aumenté", "Automaticé", "Optimicé",
    "Gestioné", "Coordiné", "Diseñé", "Capacité", "Negocié", "Resolví", "Migré",
    "Supervisé", "Atendí", "Logré", "Organicé", "Analicé", "Configuré",
];
