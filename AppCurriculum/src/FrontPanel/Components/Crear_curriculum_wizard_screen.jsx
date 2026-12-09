import { useState, useEffect, useRef } from "react";
import { SiRobotframework } from "react-icons/si";
import { IoSparklesOutline } from "react-icons/io5";
import {
    FiUploadCloud,
    FiArrowLeft,
    FiArrowRight,
    FiPlus,
    FiTrash2,
    FiLoader,
    FiCheck,
    FiBriefcase,
    FiBookOpen,
    FiFileText,
} from "react-icons/fi";
import "./Styles/Curriculum_wizard.css";
import "../Styles/registro.css";
import { useAuth } from "../AuthContext";
import {
    generarCurriculumDesdeEntrevista,
    subirCurriculumUsuario,
    obtenerUsuarioActual,
} from "../chatTransport";

const PASOS_ENTREVISTA = ["personal", "perfil", "experiencia", "educacion", "habilidades"];

const SKILLS_SUGERIDAS = [
    "Atención al cliente",
    "Trabajo en equipo",
    "Comunicación efectiva",
    "Excel",
    "Ventas",
    "Organización",
    "Python",
    "JavaScript",
    "Soporte técnico",
    "Facturación",
];

function estadoInicialWizard(usuario) {
    const nombreRegistro =
        usuario?.nombre_completo ||
        [usuario?.nombres, usuario?.apellidos].filter(Boolean).join(" ").trim();
    const ubicacionRegistro = [usuario?.ciudad, usuario?.provincia]
        .filter(Boolean)
        .join(", ")
        .trim();
    return {
        nombreCompleto: nombreRegistro || "",
        email: usuario?.correo_vacantes || usuario?.correo_personal || "",
        telefono: usuario?.telefono_whatsapp || "",
        ubicacion: ubicacionRegistro || "",
        objetivoOProfesion: "",
        resumenLibre: "",
        linkedin: usuario?.url_linkedin || "",
        github: "",
        portafolio: "",
        sinExperiencia: false,
        usarExperienciaLibre: false,
        experienciaLibre: "",
        experiencias: [{ puesto: "", empresa: "", periodo: "", descripcion: "" }],
        educaciones: [{ titulo: "", institucion: "", periodo: "" }],
        certificacionesLibre: "",
        habilidadesTexto: "",
        idiomasTexto: "",
    };
}

/**
 * Wizard guiado paso a paso para recopilar datos personales y profesionales del usuario
 * y generar su currículum con IA local (Ollama), o bien subir un CV propio.
 */
export default function Crear_curriculum_wizard_screen({
    onNavigate,
    onVolverInicio,
    onIrACurriculum,
    modoInicial = "eleccion",
}) {
    const { usuario, token, setUsuario } = useAuth();
    const usuarioId = usuario?.usuario_id || "default_user";
    const draftKey = `autoempleo_cv_wizard_${usuarioId}`;

    const [paso, setPaso] = useState(modoInicial); // "eleccion" | "personal" | "perfil" | "experiencia" | "educacion" | "habilidades" | "generando" | "completado"
    const [form, setForm] = useState(() => {
        const base = estadoInicialWizard(usuario);
        if (typeof window === "undefined") return base;
        try {
            const raw = window.sessionStorage.getItem(draftKey);
            if (!raw) return base;
            const parsed = JSON.parse(raw);
            return parsed && typeof parsed === "object" ? { ...base, ...parsed } : base;
        } catch {
            return base;
        }
    });

    const [mejorarAlSubir, setMejorarAlSubir] = useState(true);
    const [mensajeCargando, setMensajeCargando] = useState("Analizando tus respuestas con IA local...");
    const [errorMsg, setErrorMsg] = useState("");
    const [resultadoCv, setResultadoCv] = useState(null);
    const fileInputRef = useRef(null);
    const mountedRef = useRef(true);

    useEffect(() => {
        mountedRef.current = true;
        return () => {
            mountedRef.current = false;
        };
    }, []);

    // Persistir borrador mientras avanza entre pantallas
    useEffect(() => {
        if (typeof window === "undefined" || paso === "completado") return;
        try {
            window.sessionStorage.setItem(draftKey, JSON.stringify(form));
        } catch {
            // Ignorar límites de almacenamiento
        }
    }, [form, draftKey, paso]);

    // Pre-rellenar contacto desde usuario si aún están vacíos
    useEffect(() => {
        if (!usuario) return;
        setForm((prev) => ({
            ...prev,
            email: prev.email || usuario.correo_vacantes || usuario.correo_personal || "",
            telefono: prev.telefono || usuario.telefono_whatsapp || "",
            linkedin: prev.linkedin || usuario.url_linkedin || "",
        }));
    }, [usuario]);

    const irAInicio = () => {
        if (onVolverInicio) {
            onVolverInicio();
        } else if (onNavigate) {
            onNavigate("/");
        } else {
            window.history.pushState({}, "", "/");
            window.dispatchEvent(new PopStateEvent("popstate"));
        }
    };

    const irAEditorCurriculum = () => {
        if (onIrACurriculum) {
            onIrACurriculum();
            return;
        }
        if (typeof window !== "undefined") {
            try {
                window.sessionStorage.setItem("autoempleo_open_section", "curriculum");
            } catch {}
        }
        irAInicio();
        setTimeout(() => {
            window.dispatchEvent(
                new CustomEvent("autoempleo:open-section", { detail: { section: "curriculum" } })
            );
        }, 60);
    };

    const actualizarCampo = (campo, valor) => {
        setErrorMsg("");
        setForm((prev) => ({ ...prev, [campo]: valor }));
    };

    const sincronizarUsuarioActual = async (cvGuardado) => {
        if (typeof window !== "undefined") {
            window.dispatchEvent(new CustomEvent("autoempleo:curriculums-updated"));
            try {
                window.sessionStorage.removeItem(draftKey);
            } catch {}
        }
        if (token) {
            try {
                const me = await obtenerUsuarioActual(token);
                if (me?.ok && me?.usuario) {
                    setUsuario(me.usuario);
                    return;
                }
            } catch {}
        }
        if (usuario && cvGuardado?.id !== undefined) {
            const prevIds = Array.isArray(usuario.curriculums_ids) ? usuario.curriculums_ids : [];
            const nextIds = prevIds.includes(cvGuardado.id) ? prevIds : [...prevIds, cvGuardado.id];
            setUsuario({ ...usuario, curriculums_ids: nextIds });
        }
    };

    const handleSubirArchivo = async (e) => {
        const file = e.target.files?.[0];
        if (!file) return;

        setErrorMsg("");
        setMensajeCargando(
            mejorarAlSubir
                ? "Extrayendo texto de tu CV y mejorando la redacción con IA local..."
                : "Extrayendo y estructurando tu currículum en MongoDB..."
        );
        setPaso("generando");

        try {
            const res = await subirCurriculumUsuario(usuarioId, file, {
                mejorarIa: mejorarAlSubir,
                principal: true,
            });
            if (!mountedRef.current) return;
            if (!res?.cv) {
                throw new Error("No se pudo estructurar el archivo seleccionado.");
            }
            await sincronizarUsuarioActual(res.cv);
            if (!mountedRef.current) return;
            setResultadoCv({
                cv: res.cv,
                iaAplicada: true,
                aviso: "",
            });
            setPaso("completado");
        } catch (err) {
            if (!mountedRef.current) return;
            setErrorMsg(err?.message || "No se pudo procesar tu currículum. Verifica que el backend esté activo.");
            setPaso("eleccion");
        } finally {
            if (fileInputRef.current) {
                fileInputRef.current.value = "";
            }
        }
    };

    const actualizarExp = (idx, campo, valor) => {
        setForm((prev) => {
            const lista = [...prev.experiencias];
            lista[idx] = { ...lista[idx], [campo]: valor };
            return { ...prev, experiencias: lista };
        });
    };

    const agregarExp = () => {
        setForm((prev) => ({
            ...prev,
            experiencias: [...prev.experiencias, { puesto: "", empresa: "", periodo: "", descripcion: "" }],
        }));
    };

    const eliminarExp = (idx) => {
        setForm((prev) => ({
            ...prev,
            experiencias: prev.experiencias.filter((_, i) => i !== idx),
        }));
    };

    const actualizarEdu = (idx, campo, valor) => {
        setForm((prev) => {
            const lista = [...prev.educaciones];
            lista[idx] = { ...lista[idx], [campo]: valor };
            return { ...prev, educaciones: lista };
        });
    };

    const agregarEdu = () => {
        setForm((prev) => ({
            ...prev,
            educaciones: [...prev.educaciones, { titulo: "", institucion: "", periodo: "" }],
        }));
    };

    const eliminarEdu = (idx) => {
        setForm((prev) => ({
            ...prev,
            educaciones: prev.educaciones.filter((_, i) => i !== idx),
        }));
    };

    const toggleSkillSugerida = (skill) => {
        const actuales = (form.habilidadesTexto || "")
            .split(/[,\n]+/)
            .map((s) => s.trim())
            .filter(Boolean);
        const existe = actuales.some((s) => s.toLowerCase() === skill.toLowerCase());
        const nuevaLista = existe
            ? actuales.filter((s) => s.toLowerCase() !== skill.toLowerCase())
            : [...actuales, skill];
        actualizarCampo("habilidadesTexto", nuevaLista.join(", "));
    };

    const avanzarDesde = (actual) => {
        setErrorMsg("");
        if (actual === "personal" && form.nombreCompleto.trim().length < 2) {
            setErrorMsg("Por favor escribe tu nombre completo para continuar.");
            return;
        }
        const idx = PASOS_ENTREVISTA.indexOf(actual);
        if (idx !== -1 && idx + 1 < PASOS_ENTREVISTA.length) {
            setPaso(PASOS_ENTREVISTA[idx + 1]);
        }
    };

    const retrocederDesde = (actual) => {
        setErrorMsg("");
        const idx = PASOS_ENTREVISTA.indexOf(actual);
        if (idx <= 0) {
            setPaso("eleccion");
        } else {
            setPaso(PASOS_ENTREVISTA[idx - 1]);
        }
    };

    const handleGenerarConIA = async (e) => {
        if (e) e.preventDefault();
        if (form.nombreCompleto.trim().length < 2) {
            setErrorMsg("Tu nombre completo es obligatorio.");
            setPaso("personal");
            return;
        }

        setErrorMsg("");
        setMensajeCargando("La IA local está redactando y estructurando tu currículum personalizado...");
        setPaso("generando");

        try {
            const payload = {
                usuario_id: usuarioId,
                marcar_principal: true,
                nombre_completo: form.nombreCompleto.trim(),
                email: form.email.trim(),
                telefono: form.telefono.trim(),
                ubicacion: form.ubicacion.trim(),
                objetivo_o_profesion: form.objetivoOProfesion.trim(),
                resumen_libre: form.resumenLibre.trim(),
                linkedin: form.linkedin.trim(),
                github: form.github.trim(),
                portafolio: form.portafolio.trim(),
                sin_experiencia: Boolean(form.sinExperiencia),
                experiencia_libre: form.usarExperienciaLibre ? form.experienciaLibre.trim() : "",
                experiencias: form.usarExperienciaLibre ? [] : form.experiencias,
                educaciones: form.educaciones,
                certificaciones_libre: form.certificacionesLibre.trim(),
                habilidades_texto: form.habilidadesTexto.trim(),
                idiomas_texto: form.idiomasTexto.trim(),
            };

            const res = await generarCurriculumDesdeEntrevista(payload);
            if (!mountedRef.current) return;
            if (!res?.curriculum) {
                throw new Error("No se recibió el currículum generado.");
            }
            await sincronizarUsuarioActual(res.curriculum);
            if (!mountedRef.current) return;
            setResultadoCv({
                cv: res.curriculum,
                iaAplicada: Boolean(res.ia_aplicada),
                modelUsed: res.model_used || "",
                aviso: res.aviso || "",
            });
            setPaso("completado");
        } catch (err) {
            if (!mountedRef.current) return;
            setErrorMsg(
                err?.message || "Ocurrió un error al generar tu currículum. Intenta nuevamente."
            );
            setPaso("habilidades");
        }
    };

    const idxPasoActual = PASOS_ENTREVISTA.indexOf(paso);
    const porcentajeProgreso =
        idxPasoActual >= 0 ? Math.round(((idxPasoActual + 1) / PASOS_ENTREVISTA.length) * 100) : 0;

    return (
        <div className="WizardCV-Container" id="Crear-Curriculum-Wizard">
            <header className="WizardCV-TopBar">
                <button
                    type="button"
                    className="Registro-Brand-Badge"
                    onClick={irAInicio}
                    title="Volver a AutoEmpleo"
                >
                    <span className="Registro-Brand-Icon">
                        <SiRobotframework size={24} />
                    </span>
                    <span className="Registro-Brand-Name">AUTOEMPLEO</span>
                </button>

                <div className="WizardCV-TopActions">
                    {idxPasoActual >= 0 && (
                        <span className="WizardCV-StepBadge">
                            Paso {idxPasoActual + 1} de {PASOS_ENTREVISTA.length}
                        </span>
                    )}
                    {paso !== "generando" && (
                        <button type="button" className="Registro-Switch-Btn" onClick={irAInicio}>
                            Ir al portal
                        </button>
                    )}
                </div>
            </header>

            {idxPasoActual >= 0 && (
                <div className="WizardCV-ProgressTrack" aria-hidden="true">
                    <div
                        className="WizardCV-ProgressFill"
                        style={{ width: `${porcentajeProgreso}%` }}
                    />
                </div>
            )}

            <main className="WizardCV-Main">
                {paso === "eleccion" && (
                    <section className="WizardCV-Stage">
                        <span className="WizardCV-Eyebrow">Configuración de Currículum</span>
                        <h1 className="WizardCV-QuestionTitle">
                            Antes de empezar, ¿cómo quieres preparar tu currículum?
                        </h1>
                        <p className="WizardCV-Subtitle">
                            Puedes subir un archivo que ya tengas o responder 5 preguntas breves para
                            que nuestra IA local cree una versión profesional lista para tus postulaciones.
                        </p>

                        <div className="WizardCV-ChoiceGrid">
                            <div className="WizardCV-ChoiceCard">
                                <div className="WizardCV-ChoiceIcon">
                                    <FiUploadCloud size={26} />
                                </div>
                                <h2 className="WizardCV-ChoiceTitle">Subir mi currículum actual</h2>
                                <p className="WizardCV-ChoiceDesc">
                                    Sube tu PDF, Word o TXT y extraeremos tu perfil automáticamente.
                                </p>

                                <label className="WizardCV-CheckOption">
                                    <input
                                        type="checkbox"
                                        checked={mejorarAlSubir}
                                        onChange={(e) => setMejorarAlSubir(e.target.checked)}
                                    />
                                    <span>Mejorar redacción automáticamente con IA</span>
                                </label>

                                <button
                                    type="button"
                                    className="Registro-Submit-Btn WizardCV-CardBtn"
                                    onClick={() => fileInputRef.current?.click()}
                                >
                                    <FiUploadCloud size={16} />
                                    <span>Seleccionar archivo</span>
                                </button>
                                <input
                                    ref={fileInputRef}
                                    type="file"
                                    accept=".pdf,.doc,.docx,.txt,.json"
                                    style={{ display: "none" }}
                                    onChange={handleSubirArchivo}
                                />
                            </div>

                            <div className="WizardCV-ChoiceCard WizardCV-ChoiceCardHighlight">
                                <div className="WizardCV-ChoiceIcon WizardCV-ChoiceIconAccent">
                                    <IoSparklesOutline size={26} />
                                </div>
                                <h2 className="WizardCV-ChoiceTitle">Crear paso a paso con IA</h2>
                                <p className="WizardCV-ChoiceDesc">
                                    Cuéntanos sobre ti y tu trayectoria en 5 preguntas cortas y la IA lo
                                    estructurará por ti.
                                </p>

                                <button
                                    type="button"
                                    className="Registro-Submit-Btn WizardCV-PrimaryGreenBtn WizardCV-CardBtn"
                                    onClick={() => {
                                        setErrorMsg("");
                                        setPaso("personal");
                                    }}
                                >
                                    <IoSparklesOutline size={16} />
                                    <span>Empezar entrevista</span>
                                </button>
                            </div>
                        </div>

                        {errorMsg && (
                            <div className="Registro-Feedback CorreoSetup-Error-Feedback WizardCV-Feedback">
                                {errorMsg}
                            </div>
                        )}

                        <div className="WizardCV-SkipWrap">
                            <button type="button" className="Registro-Switch-Btn" onClick={irAInicio}>
                                Completar más tarde
                            </button>
                        </div>
                    </section>
                )}

                {paso === "personal" && (
                    <section className="WizardCV-Stage">
                        <span className="WizardCV-Eyebrow">Paso 1 · Datos Personales</span>
                        <h1 className="WizardCV-QuestionTitle">
                            Empecemos con tus datos personales esenciales
                        </h1>
                        <p className="WizardCV-Subtitle">
                            Esta información aparecerá en el encabezado de tu currículum para que las
                            empresas puedan contactarte.
                        </p>

                        <form
                            className="WizardCV-Form"
                            onSubmit={(e) => {
                                e.preventDefault();
                                avanzarDesde("personal");
                            }}
                        >
                            <div className="Registro-Field">
                                <label className="Registro-Label" htmlFor="wiz-nombre">
                                    Nombre completo *
                                </label>
                                <input
                                    id="wiz-nombre"
                                    type="text"
                                    className="Registro-Input"
                                    placeholder="ej. María Fernanda López"
                                    value={form.nombreCompleto}
                                    onChange={(e) => actualizarCampo("nombreCompleto", e.target.value)}
                                    autoFocus
                                    required
                                />
                            </div>

                            <div className="Registro-Field-Row">
                                <div className="Registro-Field">
                                    <label className="Registro-Label" htmlFor="wiz-email">
                                        Correo de contacto en el CV
                                    </label>
                                    <input
                                        id="wiz-email"
                                        type="email"
                                        className="Registro-Input"
                                        placeholder="ej. correo.vacantes@gmail.com"
                                        value={form.email}
                                        onChange={(e) => actualizarCampo("email", e.target.value)}
                                    />
                                </div>

                                <div className="Registro-Field">
                                    <label className="Registro-Label" htmlFor="wiz-tel">
                                        Teléfono / WhatsApp
                                    </label>
                                    <input
                                        id="wiz-tel"
                                        type="tel"
                                        className="Registro-Input"
                                        placeholder="ej. +1 809 555 0140"
                                        value={form.telefono}
                                        onChange={(e) => actualizarCampo("telefono", e.target.value)}
                                    />
                                </div>
                            </div>

                            <div className="Registro-Field">
                                <label className="Registro-Label" htmlFor="wiz-ubicacion">
                                    Ciudad / País
                                </label>
                                <input
                                    id="wiz-ubicacion"
                                    type="text"
                                    className="Registro-Input"
                                    placeholder="ej. Santo Domingo, República Dominicana"
                                    value={form.ubicacion}
                                    onChange={(e) => actualizarCampo("ubicacion", e.target.value)}
                                />
                            </div>

                            {errorMsg && (
                                <div className="Registro-Feedback CorreoSetup-Error-Feedback">
                                    {errorMsg}
                                </div>
                            )}

                            <div className="WizardCV-NavRow">
                                <button
                                    type="button"
                                    className="Registro-Switch-Btn WizardCV-BackBtn"
                                    onClick={() => retrocederDesde("personal")}
                                >
                                    <FiArrowLeft size={14} />
                                    <span>Atrás</span>
                                </button>

                                <button type="submit" className="Registro-Submit-Btn WizardCV-NextBtn">
                                    <span>Siguiente</span>
                                    <FiArrowRight size={15} />
                                </button>
                            </div>
                        </form>
                    </section>
                )}

                {paso === "perfil" && (
                    <section className="WizardCV-Stage">
                        <span className="WizardCV-Eyebrow">Paso 2 · Perfil Profesional</span>
                        <h1 className="WizardCV-QuestionTitle">
                            Cuéntanos sobre ti y qué tipo de empleo buscas
                        </h1>
                        <p className="WizardCV-Subtitle">
                            Escríbelo con tus palabras: nuestra IA convertirá tu respuesta en un resumen
                            ejecutivo profesional.
                        </p>

                        <form
                            className="WizardCV-Form"
                            onSubmit={(e) => {
                                e.preventDefault();
                                avanzarDesde("perfil");
                            }}
                        >
                            <div className="Registro-Field">
                                <label className="Registro-Label" htmlFor="wiz-objetivo">
                                    ¿Cuál es tu profesión o el puesto que buscas?
                                </label>
                                <input
                                    id="wiz-objetivo"
                                    type="text"
                                    className="Registro-Input"
                                    placeholder="ej. Soporte Técnico TI, Asistente Administrativo, Vendedor..."
                                    value={form.objetivoOProfesion}
                                    onChange={(e) => actualizarCampo("objetivoOProfesion", e.target.value)}
                                    autoFocus
                                />
                            </div>

                            <div className="Registro-Field">
                                <label className="Registro-Label" htmlFor="wiz-resumen">
                                    Cuéntanos sobre tu trayectoria, fortalezas y experiencia general
                                </label>
                                <textarea
                                    id="wiz-resumen"
                                    rows={4}
                                    className="Registro-Input WizardCV-Textarea"
                                    placeholder="ej. Llevo 3 años trabajando en servicio al cliente y manejo de inventario. Soy organizado, rápido aprendiendo sistemas y busco crecer en administración..."
                                    value={form.resumenLibre}
                                    onChange={(e) => actualizarCampo("resumenLibre", e.target.value)}
                                />
                            </div>

                            <div className="WizardCV-OptionalLinks">
                                <span className="Registro-Label">Enlaces profesionales (opcional)</span>
                                <div className="WizardCV-LinksGrid">
                                    <input
                                        type="url"
                                        className="Registro-Input"
                                        placeholder="LinkedIn (https://...)"
                                        value={form.linkedin}
                                        onChange={(e) => actualizarCampo("linkedin", e.target.value)}
                                    />
                                    <input
                                        type="url"
                                        className="Registro-Input"
                                        placeholder="GitHub / Portafolio"
                                        value={form.github || form.portafolio}
                                        onChange={(e) => {
                                            const v = e.target.value;
                                            if (v.toLowerCase().includes("github.com")) {
                                                actualizarCampo("github", v);
                                                actualizarCampo("portafolio", "");
                                            } else {
                                                actualizarCampo("portafolio", v);
                                                actualizarCampo("github", "");
                                            }
                                        }}
                                    />
                                </div>
                            </div>

                            <div className="WizardCV-NavRow">
                                <button
                                    type="button"
                                    className="Registro-Switch-Btn WizardCV-BackBtn"
                                    onClick={() => retrocederDesde("perfil")}
                                >
                                    <FiArrowLeft size={14} />
                                    <span>Atrás</span>
                                </button>

                                <button type="submit" className="Registro-Submit-Btn WizardCV-NextBtn">
                                    <span>Siguiente</span>
                                    <FiArrowRight size={15} />
                                </button>
                            </div>
                        </form>
                    </section>
                )}

                {paso === "experiencia" && (
                    <section className="WizardCV-Stage">
                        <span className="WizardCV-Eyebrow">Paso 3 · Experiencia Laboral</span>
                        <h1 className="WizardCV-QuestionTitle">
                            Cuéntanos sobre tu experiencia laboral
                        </h1>
                        <p className="WizardCV-Subtitle">
                            Puedes detallar tus empleos uno por uno o contarlos en tus propias palabras.
                        </p>

                        <form
                            className="WizardCV-Form"
                            onSubmit={(e) => {
                                e.preventDefault();
                                avanzarDesde("experiencia");
                            }}
                        >
                            <div className="WizardCV-ToggleRow">
                                <label className="WizardCV-PillCheck">
                                    <input
                                        type="checkbox"
                                        checked={form.sinExperiencia}
                                        onChange={(e) => actualizarCampo("sinExperiencia", e.target.checked)}
                                    />
                                    <span>Aún no tengo experiencia / Primer empleo</span>
                                </label>

                                {!form.sinExperiencia && (
                                    <button
                                        type="button"
                                        className="Registro-Switch-Btn"
                                        onClick={() =>
                                            actualizarCampo("usarExperienciaLibre", !form.usarExperienciaLibre)
                                        }
                                    >
                                        {form.usarExperienciaLibre
                                            ? "Usar tarjetas por puesto"
                                            : "Prefiero escribirlo en texto libre"}
                                    </button>
                                )}
                            </div>

                            {!form.sinExperiencia && form.usarExperienciaLibre && (
                                <div className="Registro-Field">
                                    <label className="Registro-Label" htmlFor="wiz-exp-libre">
                                        Cuéntanos en qué empresas has trabajado, qué hacías y en qué años
                                    </label>
                                    <textarea
                                        id="wiz-exp-libre"
                                        rows={6}
                                        className="Registro-Input WizardCV-Textarea"
                                        placeholder="ej. De 2022 a 2024 fui auxiliar de almacén en Distribuidora Central: organizaba mercancía, revisaba facturas y despachaba pedidos..."
                                        value={form.experienciaLibre}
                                        onChange={(e) => actualizarCampo("experienciaLibre", e.target.value)}
                                        autoFocus
                                    />
                                </div>
                            )}

                            {!form.sinExperiencia && !form.usarExperienciaLibre && (
                                <div className="WizardCV-RepeatList">
                                    {form.experiencias.map((exp, idx) => (
                                        <div key={idx} className="WizardCV-RepeatCard">
                                            <div className="WizardCV-RepeatHeader">
                                                <span className="WizardCV-RepeatTitle">
                                                    <FiBriefcase size={14} />
                                                    <span>Experiencia #{idx + 1}</span>
                                                </span>
                                                {form.experiencias.length > 1 && (
                                                    <button
                                                        type="button"
                                                        className="WizardCV-DeleteBtn"
                                                        onClick={() => eliminarExp(idx)}
                                                        title="Quitar experiencia"
                                                    >
                                                        <FiTrash2 size={14} />
                                                    </button>
                                                )}
                                            </div>

                                            <div className="Registro-Field-Row">
                                                <input
                                                    type="text"
                                                    className="Registro-Input"
                                                    placeholder="Puesto (ej. Cajero, Desarrollador)"
                                                    value={exp.puesto}
                                                    onChange={(e) => actualizarExp(idx, "puesto", e.target.value)}
                                                />
                                                <input
                                                    type="text"
                                                    className="Registro-Input"
                                                    placeholder="Empresa"
                                                    value={exp.empresa}
                                                    onChange={(e) => actualizarExp(idx, "empresa", e.target.value)}
                                                />
                                            </div>

                                            <input
                                                type="text"
                                                className="Registro-Input"
                                                placeholder="Período (ej. 2022 - 2024 o Ene 2023 - Actual)"
                                                value={exp.periodo}
                                                onChange={(e) => actualizarExp(idx, "periodo", e.target.value)}
                                            />

                                            <textarea
                                                rows={3}
                                                className="Registro-Input WizardCV-Textarea"
                                                placeholder="Cuéntanos qué tareas realizabas o logros en este puesto..."
                                                value={exp.descripcion}
                                                onChange={(e) =>
                                                    actualizarExp(idx, "descripcion", e.target.value)
                                                }
                                            />
                                        </div>
                                    ))}

                                    <button
                                        type="button"
                                        className="WizardCV-AddItemBtn"
                                        onClick={agregarExp}
                                    >
                                        <FiPlus size={15} />
                                        <span>Agregar otra experiencia</span>
                                    </button>
                                </div>
                            )}

                            <div className="WizardCV-NavRow">
                                <button
                                    type="button"
                                    className="Registro-Switch-Btn WizardCV-BackBtn"
                                    onClick={() => retrocederDesde("experiencia")}
                                >
                                    <FiArrowLeft size={14} />
                                    <span>Atrás</span>
                                </button>

                                <button type="submit" className="Registro-Submit-Btn WizardCV-NextBtn">
                                    <span>Siguiente</span>
                                    <FiArrowRight size={15} />
                                </button>
                            </div>
                        </form>
                    </section>
                )}

                {paso === "educacion" && (
                    <section className="WizardCV-Stage">
                        <span className="WizardCV-Eyebrow">Paso 4 · Formación y Cursos</span>
                        <h1 className="WizardCV-QuestionTitle">
                            Cuéntanos sobre tus estudios y certificaciones
                        </h1>
                        <p className="WizardCV-Subtitle">
                            Incluye tu formación académica (universidad, técnico, bachiller) y cualquier
                            curso relevante.
                        </p>

                        <form
                            className="WizardCV-Form"
                            onSubmit={(e) => {
                                e.preventDefault();
                                avanzarDesde("educacion");
                            }}
                        >
                            <div className="WizardCV-RepeatList">
                                {form.educaciones.map((edu, idx) => (
                                    <div key={idx} className="WizardCV-RepeatCard">
                                        <div className="WizardCV-RepeatHeader">
                                            <span className="WizardCV-RepeatTitle">
                                                <FiBookOpen size={14} />
                                                <span>Estudio #{idx + 1}</span>
                                            </span>
                                            {form.educaciones.length > 1 && (
                                                <button
                                                    type="button"
                                                    className="WizardCV-DeleteBtn"
                                                    onClick={() => eliminarEdu(idx)}
                                                    title="Quitar estudio"
                                                >
                                                    <FiTrash2 size={14} />
                                                </button>
                                            )}
                                        </div>

                                        <input
                                            type="text"
                                            className="Registro-Input"
                                            placeholder="Título, carrera o grado (ej. Ingeniería en Sistemas, Bachiller)"
                                            value={edu.titulo}
                                            onChange={(e) => actualizarEdu(idx, "titulo", e.target.value)}
                                        />

                                        <div className="Registro-Field-Row">
                                            <input
                                                type="text"
                                                className="Registro-Input"
                                                placeholder="Institución o centro educativo"
                                                value={edu.institucion}
                                                onChange={(e) =>
                                                    actualizarEdu(idx, "institucion", e.target.value)
                                                }
                                            />
                                            <input
                                                type="text"
                                                className="Registro-Input"
                                                placeholder="Período (ej. 2019 - 2023)"
                                                value={edu.periodo}
                                                onChange={(e) => actualizarEdu(idx, "periodo", e.target.value)}
                                            />
                                        </div>
                                    </div>
                                ))}

                                <button
                                    type="button"
                                    className="WizardCV-AddItemBtn"
                                    onClick={agregarEdu}
                                >
                                    <FiPlus size={15} />
                                    <span>Agregar otro estudio</span>
                                </button>
                            </div>

                            <div className="Registro-Field">
                                <label className="Registro-Label" htmlFor="wiz-certs">
                                    Cursos o certificaciones relevantes (opcional)
                                </label>
                                <textarea
                                    id="wiz-certs"
                                    rows={3}
                                    className="Registro-Input WizardCV-Textarea"
                                    placeholder="ej. Excel Avanzado, CCNA, Atención al Cliente, Scrum..."
                                    value={form.certificacionesLibre}
                                    onChange={(e) =>
                                        actualizarCampo("certificacionesLibre", e.target.value)
                                    }
                                />
                            </div>

                            <div className="WizardCV-NavRow">
                                <button
                                    type="button"
                                    className="Registro-Switch-Btn WizardCV-BackBtn"
                                    onClick={() => retrocederDesde("educacion")}
                                >
                                    <FiArrowLeft size={14} />
                                    <span>Atrás</span>
                                </button>

                                <button type="submit" className="Registro-Submit-Btn WizardCV-NextBtn">
                                    <span>Siguiente</span>
                                    <FiArrowRight size={15} />
                                </button>
                            </div>
                        </form>
                    </section>
                )}

                {paso === "habilidades" && (
                    <section className="WizardCV-Stage">
                        <span className="WizardCV-Eyebrow">Paso 5 · Habilidades e Idiomas</span>
                        <h1 className="WizardCV-QuestionTitle">
                            ¿Qué herramientas, habilidades e idiomas dominas?
                        </h1>
                        <p className="WizardCV-Subtitle">
                            Selecciona sugerencias rápidas o escribe tus competencias. Con esto la IA
                            construirá tu currículum completo.
                        </p>

                        <form className="WizardCV-Form" onSubmit={handleGenerarConIA}>
                            <div className="WizardCV-ChipsWrap">
                                {SKILLS_SUGERIDAS.map((skill) => {
                                    const activo = (form.habilidadesTexto || "")
                                        .toLowerCase()
                                        .includes(skill.toLowerCase());
                                    return (
                                        <button
                                            key={skill}
                                            type="button"
                                            className={`WizardCV-Chip ${activo ? "active" : ""}`}
                                            onClick={() => toggleSkillSugerida(skill)}
                                        >
                                            {skill}
                                        </button>
                                    );
                                })}
                            </div>

                            <div className="Registro-Field">
                                <label className="Registro-Label" htmlFor="wiz-skills">
                                    Habilidades técnicas y competencias
                                </label>
                                <textarea
                                    id="wiz-skills"
                                    rows={3}
                                    className="Registro-Input WizardCV-Textarea"
                                    placeholder="ej. Python, React, Excel, Negociación, Facturación..."
                                    value={form.habilidadesTexto}
                                    onChange={(e) => actualizarCampo("habilidadesTexto", e.target.value)}
                                />
                            </div>

                            <div className="Registro-Field">
                                <label className="Registro-Label" htmlFor="wiz-idiomas">
                                    Idiomas (opcional)
                                </label>
                                <input
                                    id="wiz-idiomas"
                                    type="text"
                                    className="Registro-Input"
                                    placeholder="ej. Español (Nativo), Inglés (Intermedio B1)"
                                    value={form.idiomasTexto}
                                    onChange={(e) => actualizarCampo("idiomasTexto", e.target.value)}
                                />
                            </div>

                            {errorMsg && (
                                <div className="Registro-Feedback CorreoSetup-Error-Feedback">
                                    {errorMsg}
                                </div>
                            )}

                            <div className="WizardCV-NavRow">
                                <button
                                    type="button"
                                    className="Registro-Switch-Btn WizardCV-BackBtn"
                                    onClick={() => retrocederDesde("habilidades")}
                                >
                                    <FiArrowLeft size={14} />
                                    <span>Atrás</span>
                                </button>

                                <button
                                    type="submit"
                                    className="Registro-Submit-Btn WizardCV-PrimaryGreenBtn WizardCV-NextBtn"
                                >
                                    <IoSparklesOutline size={16} />
                                    <span>Crear mi currículum con IA</span>
                                </button>
                            </div>
                        </form>
                    </section>
                )}

                {paso === "generando" && (
                    <section className="WizardCV-CenterState" aria-live="polite">
                        <FiLoader size={74} strokeWidth={1.3} className="CorreoSetup-Spinner" />
                        <h2 className="WizardCV-StatusTitle">{mensajeCargando}</h2>
                        <p className="WizardCV-SubtitleCenter">
                            Esto puede tomar unos segundos mientras la IA organiza tus experiencias,
                            resumen y habilidades.
                        </p>
                    </section>
                )}

                {paso === "completado" && resultadoCv?.cv && (
                    <section className="WizardCV-CenterState" aria-live="polite">
                        <FiCheck size={78} strokeWidth={1.4} className="CorreoSetup-Check-Icon" />
                        <h1 className="WizardCV-StatusTitle">¡Tu currículum está listo!</h1>
                        <p className="WizardCV-SubtitleCenter">
                            Se guardó como tu currículum principal para futuras postulaciones automáticas.
                        </p>

                        <div className="WizardCV-SummaryCard">
                            <div className="WizardCV-SummaryHeader">
                                <FiFileText size={18} className="WizardCV-SummaryIcon" />
                                <div>
                                    <div className="WizardCV-SummaryName">
                                        {resultadoCv.cv.nombre}
                                    </div>
                                    <div className="WizardCV-SummaryRole">
                                        {resultadoCv.cv?.datos?.profesionTitulo || resultadoCv.cv.profesion}
                                    </div>
                                </div>
                            </div>

                            {resultadoCv.cv?.datos?.resumen && (
                                <p className="WizardCV-SummaryText">
                                    {resultadoCv.cv.datos.resumen}
                                </p>
                            )}

                            <div className="WizardCV-SummaryStats">
                                <span>
                                    {(resultadoCv.cv?.datos?.experiencia || []).length} experiencia(s)
                                </span>
                                <span>
                                    {(resultadoCv.cv?.datos?.educacion || []).length} estudio(s)
                                </span>
                                <span>
                                    {(resultadoCv.cv?.datos?.habilidades || []).length} habilidad(es)
                                </span>
                            </div>
                        </div>

                        {resultadoCv.aviso && (
                            <div className="Registro-Feedback WizardCV-Feedback">
                                {resultadoCv.aviso}
                            </div>
                        )}

                        <div className="WizardCV-DoneActions">
                            <button
                                type="button"
                                className="Registro-Submit-Btn WizardCV-PrimaryGreenBtn"
                                onClick={irAEditorCurriculum}
                            >
                                <span>Ver y editar mi currículum</span>
                            </button>

                            <button
                                type="button"
                                className="Registro-Submit-Btn"
                                onClick={irAInicio}
                            >
                                <span>Ir a buscar vacantes</span>
                            </button>
                        </div>
                    </section>
                )}
            </main>
        </div>
    );
}
