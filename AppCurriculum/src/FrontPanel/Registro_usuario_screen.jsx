import { useState, useEffect, useRef } from "react";
import { SiRobotframework } from "react-icons/si";
import { FcGoogle } from "react-icons/fc";
import { FiExternalLink } from "react-icons/fi";
import "./Styles/registro.css";
import { useAuth } from "./AuthContext";
import Correo_vacantes_Screen from "./Components/Correo_vacantes_Screen";
import {
    verificarDisponibilidadUsuario,
    registrarUsuarioMongo,
    actualizarCorreoVacantesUsuario,
    loginUsuarioMongo,
    iniciarLoginGoogleOAuth,
    consultarEstadoOAuthCorreo,
    cancelarOAuthCorreo,
} from "./chatTransport";

const PROVINCIAS_RD = [
    "Azúa",
    "Baoruco",
    "Barahona",
    "Dajabón",
    "Distrito Nacional",
    "Duarte",
    "El Seibo",
    "Elías Pina",
    "Espaillat",
    "Hato Mayor",
    "Hermanas Mirabal",
    "Independencia",
    "La Altagracia",
    "La Romana",
    "La Vega",
    "Maria Trinidad Sanchez",
    "Monseñor Nouel",
    "Monte Cristi",
    "Monte Plata",
    "Pedernales",
    "Peravia",
    "Puerto Plata",
    "Samana",
    "San Cristobal",
    "San Jose de Ocoa",
    "San Juan",
    "San Pedro de Macorís",
    "Sánchez Ramírez",
    "Santiago",
    "Santiago Rodríguez",
    "Santo Domingo",
    "Valverde",
];

const CATEGORIAS_PORTAL = [
    "Administración / Oficina",
    "Arte / Diseño",
    "Belleza / Bienestar",
    "Call Center / Atención al Cliente",
    "Ciencias sociales / Humanidades",
    "Comercial",
    "Compras / Cadena de Suministro",
    "Comunicaciones / Redacción",
    "Construcción / Arquitectura",
    "Contabilidad",
    "Deportes / Entretenimiento",
    "Derecho / Leyes",
    "Dirección / Gerencia",
    "Economía / Finanzas",
    "Educación / Investigación",
    "Electricidad / Electrónica",
    "Gastronomía / Restaurante",
    "Informática / Tecnología",
    "Ingeniería / Cumplimiento / Calidad",
    "Logística / Bodega / Almacén",
    "Mecánica / Mantenimiento",
    "Medicina / Salud",
    "Mercadeo / Ventas",
    "Minería / Energía / Recursos Naturales",
    "Operaciones",
    "Otros",
    "Producción / Manufactura / Industria",
    "Publicidad / Relaciones Públicas",
    "Recursos Humanos",
    "Seguros / Riesgos",
    "Servicio General / Limpieza / Seguridad",
    "Transporte / Carga",
    "Turismo / Hostelería",
    "Veterinaria / Agricultura",
];

export default function Registro_usuario_screen({ onNavigate }) {
    const { iniciarSesionLocal } = useAuth();
    const [modo, setModo] = useState("login"); // "login" | "register"
    const [pasoRegistro, setPasoRegistro] = useState("credenciales"); // "credenciales" | "correo_vacantes"
    const [email, setEmail] = useState("");
    const [password, setPassword] = useState("");
    const [nombres, setNombres] = useState("");
    const [apellidos, setApellidos] = useState("");
    const [nombreUsuario, setNombreUsuario] = useState("");
    const [telefonoWhatsapp, setTelefonoWhatsapp] = useState("");
    const [urlLinkedin, setUrlLinkedin] = useState("");
    const [genero, setGenero] = useState("");
    const [fechaNacimiento, setFechaNacimiento] = useState("");
    const [tipoDocumento, setTipoDocumento] = useState("Cédula");
    const [numeroDocumento, setNumeroDocumento] = useState("");
    const [nacionalidad, setNacionalidad] = useState("");
    const [provincia, setProvincia] = useState("");
    const [ciudad, setCiudad] = useState("");
    const [categoriasInteres, setCategoriasInteres] = useState([]);
    const [avisoCategorias, setAvisoCategorias] = useState("");
    const [correoVacantes, setCorreoVacantes] = useState("");
    const [usuarioGuardado, setUsuarioGuardado] = useState(null);
    const [tokenRegistro, setTokenRegistro] = useState("");
    const [cargandoSubmit, setCargandoSubmit] = useState(false);
    const [esperandoGoogleLogin, setEsperandoGoogleLogin] = useState(false);
    const [authUrlGoogle, setAuthUrlGoogle] = useState("");
    const [mensajeEstado, setMensajeEstado] = useState("");
    const [mensajeEsError, setMensajeEsError] = useState(false);

    const mountedRef = useRef(true);
    const googleSeqRef = useRef(0);
    const googlePollRef = useRef(null);
    const googlePopupRef = useRef(null);
    const googleActiveFlowRef = useRef(null);

    const detenerGooglePolling = () => {
        if (googlePollRef.current) {
            clearInterval(googlePollRef.current);
            googlePollRef.current = null;
        }
    };

    const cerrarGooglePopup = () => {
        try {
            if (googlePopupRef.current && !googlePopupRef.current.closed) {
                googlePopupRef.current.close();
            }
        } catch {
            // Ignorar si no es accesible
        }
        googlePopupRef.current = null;
    };

    useEffect(() => {
        mountedRef.current = true;
        return () => {
            mountedRef.current = false;
            googleSeqRef.current += 1;
            detenerGooglePolling();
            cerrarGooglePopup();
        };
    }, []);

    const volverInicio = () => {
        if (onNavigate) {
            onNavigate("/");
        } else {
            window.history.pushState({}, "", "/");
            window.dispatchEvent(new PopStateEvent("popstate"));
        }
    };

    const cancelarLoginGoogle = async (limpiarMensaje = true) => {
        googleSeqRef.current += 1;
        detenerGooglePolling();
        cerrarGooglePopup();
        const active = googleActiveFlowRef.current;
        googleActiveFlowRef.current = null;
        setEsperandoGoogleLogin(false);
        setAuthUrlGoogle("");
        if (limpiarMensaje) {
            setMensajeEstado("");
            setMensajeEsError(false);
        }
        if (active?.flowId) {
            try {
                await cancelarOAuthCorreo(active.flowId, active.usedBase);
            } catch {
                // Ignorar error de cancelación
            }
        }
    };

    const toggleCategoriaInteres = (cat) => {
        setAvisoCategorias("");
        setCategoriasInteres((prev) => {
            if (prev.includes(cat)) {
                return prev.filter((item) => item !== cat);
            }
            if (prev.length >= 2) {
                setAvisoCategorias("Puedes seleccionar hasta 2 categorías como máximo.");
                return prev;
            }
            return [...prev, cat];
        });
    };

    const cambiarModo = (nuevoModo) => {
        cancelarLoginGoogle(false);
        setModo(nuevoModo);
        setPasoRegistro("credenciales");
        setUsuarioGuardado(null);
        setTokenRegistro("");
        setAvisoCategorias("");
        setMensajeEstado("");
        setMensajeEsError(false);
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        if (cargandoSubmit || esperandoGoogleLogin) return;

        const correoLimpio = email.trim();
        if (modo === "login") {
            if (!correoLimpio || !password.trim()) {
                setMensajeEsError(true);
                setMensajeEstado("Ingresa tu email y contraseña.");
                return;
            }
            setCargandoSubmit(true);
            setMensajeEstado("");
            setMensajeEsError(false);
            try {
                const res = await loginUsuarioMongo({
                    email: correoLimpio,
                    password,
                });
                if (!mountedRef.current) return;
                if (res?.ok && res?.usuario) {
                    setPassword("");
                    iniciarSesionLocal(res.usuario, res.token || "");
                    volverInicio();
                    return;
                }
                setMensajeEsError(true);
                setMensajeEstado("No se pudo iniciar sesión. Verifica tus datos.");
            } catch (err) {
                if (!mountedRef.current) return;
                setMensajeEsError(true);
                setMensajeEstado(err?.message || "Correo o contraseña incorrectos.");
            } finally {
                if (mountedRef.current) {
                    setCargandoSubmit(false);
                }
            }
            return;
        }

        const nombresLimpio = nombres.trim();
        const apellidosLimpio = apellidos.trim();
        const nombreLimpio = nombreUsuario.trim();
        const generoLimpio = genero.trim();
        const fechaNacLimpia = fechaNacimiento.trim();
        const provinciaLimpia = provincia.trim();
        const ciudadLimpia = ciudad.trim();

        if (nombresLimpio.length < 2 || apellidosLimpio.length < 2) {
            setMensajeEsError(true);
            setMensajeEstado("Ingresa tus nombres y apellidos completos.");
            return;
        }
        if (nombreLimpio.length < 2) {
            setMensajeEsError(true);
            setMensajeEstado("El nombre de usuario debe tener al menos 2 caracteres.");
            return;
        }
        if (!generoLimpio || !fechaNacLimpia) {
            setMensajeEsError(true);
            setMensajeEstado("Selecciona tu género y fecha de nacimiento para los portales de empleo.");
            return;
        }
        if (!provinciaLimpia || ciudadLimpia.length < 2) {
            setMensajeEsError(true);
            setMensajeEstado("Selecciona tu provincia e ingresa tu ciudad de residencia.");
            return;
        }
        if (!correoLimpio || password.trim().length < 4) {
            setMensajeEsError(true);
            setMensajeEstado("Ingresa un correo válido y una contraseña de al menos 4 caracteres.");
            return;
        }

        if (usuarioGuardado?.usuario_id) {
            setMensajeEstado("");
            setMensajeEsError(false);
            setPasoRegistro("correo_vacantes");
            return;
        }

        setCargandoSubmit(true);
        setMensajeEstado("");
        setMensajeEsError(false);
        try {
            const disp = await verificarDisponibilidadUsuario({
                nombreUsuario: nombreLimpio,
                correoPersonal: correoLimpio,
            });
            if (!mountedRef.current) return;
            if (!disp?.disponible) {
                setMensajeEsError(true);
                setMensajeEstado(disp?.detalle || "El nombre de usuario o correo ya están registrados.");
                return;
            }
            setPasoRegistro("correo_vacantes");
        } catch (err) {
            if (!mountedRef.current) return;
            setMensajeEsError(true);
            setMensajeEstado(
                err?.message || "No se pudo verificar el registro contra el servidor."
            );
        } finally {
            if (mountedRef.current) {
                setCargandoSubmit(false);
            }
        }
    };

    const handleGuardarRegistroEnMongo = async ({ correoVacantes: correoAut, oauthProveedor, oauthFlowId }) => {
        if (usuarioGuardado?.usuario_id) {
            const resAct = await actualizarCorreoVacantesUsuario(usuarioGuardado.usuario_id, {
                correoVacantes: correoAut,
                oauthProveedor,
                oauthFlowId,
            });
            const uAct = resAct?.usuario || usuarioGuardado;
            setUsuarioGuardado(uAct);
            setCorreoVacantes(uAct.correo_vacantes || correoAut);
            return uAct;
        }

        const res = await registrarUsuarioMongo({
            nombreUsuario: nombreUsuario.trim(),
            nombres: nombres.trim(),
            apellidos: apellidos.trim(),
            correoPersonal: email.trim(),
            password,
            correoVacantes: correoAut,
            telefonoWhatsapp: telefonoWhatsapp.trim(),
            urlLinkedin: urlLinkedin.trim(),
            genero: genero.trim(),
            fechaNacimiento: fechaNacimiento.trim(),
            tipoDocumento: numeroDocumento.trim() ? tipoDocumento.trim() : "",
            numeroDocumento: numeroDocumento.trim(),
            nacionalidad: numeroDocumento.trim() ? (nacionalidad.trim() || "DOMINICANA") : nacionalidad.trim(),
            provincia: provincia.trim(),
            ciudad: ciudad.trim(),
            categoriasInteres,
            oauthProveedor,
            oauthFlowId,
        });
        const uNuevo = res?.usuario;
        if (!uNuevo) {
            throw new Error("El servidor no devolvió el usuario registrado.");
        }
        setUsuarioGuardado(uNuevo);
        setTokenRegistro(res?.token || "");
        setCorreoVacantes(uNuevo.correo_vacantes || correoAut);
        return uNuevo;
    };

    const handleGoogleLogin = async () => {
        if (esperandoGoogleLogin || cargandoSubmit) return;

        detenerGooglePolling();
        cerrarGooglePopup();
        const reqId = ++googleSeqRef.current;

        setEsperandoGoogleLogin(true);
        setAuthUrlGoogle("");
        setMensajeEsError(false);
        setMensajeEstado("Abriendo inicio de sesión con Google...");

        let popup = null;
        try {
            popup = window.open(
                "about:blank",
                "autoempleo_google_login",
                "width=540,height=680,menubar=no,toolbar=no,location=yes"
            );
            if (popup && popup.document) {
                popup.document.write(
                    "<html><body style='margin:0;background:#000;color:#e9ecef;font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;'>Conectando con Google...</body></html>"
                );
                popup.document.close();
            }
            googlePopupRef.current = popup;
        } catch {
            googlePopupRef.current = null;
        }

        try {
            const inicio = await iniciarLoginGoogleOAuth();
            if (!mountedRef.current || googleSeqRef.current !== reqId) {
                cerrarGooglePopup();
                return;
            }

            const { flow_id: flowId, auth_url: authUrl, usedBase } = inicio;
            googleActiveFlowRef.current = { flowId, usedBase };
            setAuthUrlGoogle(authUrl);
            setMensajeEstado("Esperando autorización en la ventana de Google...");

            if (popup && !popup.closed) {
                popup.location.href = authUrl;
            } else {
                const openedFallback = window.open(authUrl, "_blank", "noopener");
                googlePopupRef.current = openedFallback || null;
            }

            let closedCycles = 0;
            googlePollRef.current = setInterval(async () => {
                if (!mountedRef.current || googleSeqRef.current !== reqId) {
                    detenerGooglePolling();
                    return;
                }

                try {
                    const st = await consultarEstadoOAuthCorreo(flowId, usedBase);
                    if (!mountedRef.current || googleSeqRef.current !== reqId) return;

                    if (st?.status === "done") {
                        detenerGooglePolling();
                        googleActiveFlowRef.current = null;
                        cerrarGooglePopup();
                        setEsperandoGoogleLogin(false);
                        setAuthUrlGoogle("");

                        if (st.ok && st.usuario) {
                            setPassword("");
                            iniciarSesionLocal(st.usuario, st.token || "");
                            volverInicio();
                            return;
                        }

                        if (st?.estado === "usuario_no_encontrado" && st?.correo_autorizado) {
                            setEmail(st.correo_autorizado);
                        }
                        setMensajeEsError(true);
                        setMensajeEstado(
                            st?.motivo || "No se pudo iniciar sesión con esa cuenta de Google."
                        );
                        return;
                    }

                    if (popup && popup.closed) {
                        closedCycles += 1;
                        if (closedCycles >= 3) {
                            await cancelarLoginGoogle(false);
                            if (!mountedRef.current || googleSeqRef.current !== reqId) return;
                            setMensajeEsError(true);
                            setMensajeEstado("Cerraste la ventana de Google antes de completar el acceso.");
                        }
                    } else {
                        closedCycles = 0;
                    }
                } catch (pollErr) {
                    if (pollErr?.status === 404) {
                        await cancelarLoginGoogle(false);
                        if (!mountedRef.current || googleSeqRef.current !== reqId) return;
                        setMensajeEsError(true);
                        setMensajeEstado("La sesión con Google expiró. Inténtalo de nuevo.");
                    }
                }
            }, 800);
        } catch (err) {
            detenerGooglePolling();
            cerrarGooglePopup();
            if (!mountedRef.current || googleSeqRef.current !== reqId) return;
            setEsperandoGoogleLogin(false);
            setAuthUrlGoogle("");
            setMensajeEsError(true);
            setMensajeEstado(
                err?.message || "No se pudo iniciar sesión con Google en este momento."
            );
        }
    };

    if (pasoRegistro === "correo_vacantes") {
        return (
            <Correo_vacantes_Screen
                datosRegistro={{
                    nombre: `${nombres.trim()} ${apellidos.trim()}`.trim() || nombreUsuario.trim(),
                    nombres: nombres.trim(),
                    apellidos: apellidos.trim(),
                    nombre_usuario: nombreUsuario.trim(),
                    correo_personal: email.trim(),
                    telefono_whatsapp: telefonoWhatsapp.trim(),
                    genero: genero.trim(),
                    fecha_nacimiento: fechaNacimiento.trim(),
                    tipo_documento: numeroDocumento.trim() ? tipoDocumento.trim() : "",
                    numero_documento: numeroDocumento.trim(),
                    nacionalidad: numeroDocumento.trim() ? (nacionalidad.trim() || "DOMINICANA") : nacionalidad.trim(),
                    provincia: provincia.trim(),
                    ciudad: ciudad.trim(),
                    categorias_interes: categoriasInteres,
                    url_linkedin: urlLinkedin.trim(),
                }}
                correoInicial={correoVacantes}
                yaGuardadoEnDb={Boolean(usuarioGuardado?.usuario_id)}
                onGuardarRegistro={handleGuardarRegistroEnMongo}
                onVolverRegistro={() => setPasoRegistro("credenciales")}
                onVolverInicio={volverInicio}
                onFinalizar={(usuarioCompleto) => {
                    const finalObj = usuarioGuardado || usuarioCompleto;
                    setCorreoVacantes(finalObj.correo_vacantes || "");
                    setPassword("");
                    iniciarSesionLocal(finalObj, tokenRegistro);
                    if (onNavigate) {
                        onNavigate("/crear-curriculum");
                    } else {
                        window.history.pushState({}, "", "/crear-curriculum");
                        window.dispatchEvent(new PopStateEvent("popstate"));
                    }
                }}
            />
        );
    }

    return (
        <div className="Container" id="Registro-Usuario-Screen">
            <div className="Left-Container">
                <button
                    type="button"
                    className="Registro-Brand-Badge"
                    onClick={volverInicio}
                    title="Volver a AutoEmpleo"
                >
                    <span className="Registro-Brand-Icon">
                        <SiRobotframework size={24} />
                    </span>
                    <span className="Registro-Brand-Name">AUTOEMPLEO</span>
                </button>

                <div className="Registro-Hero-Wrap">
                    <h1 className="Registro-Hero-Text">
                        Aplica y da seguimiento a tus vacantes de empleo de forma autonoma
                    </h1>
                </div>
            </div>

            <div className="Right-Container">
                <div className="Registro-Google-Bar">
                    <button
                        type="button"
                        className="Registro-Google-Btn"
                        onClick={handleGoogleLogin}
                        disabled={esperandoGoogleLogin || cargandoSubmit}
                    >
                        <span>
                            {esperandoGoogleLogin
                                ? "Esperando a Google..."
                                : "Inicia sesion con google"}
                        </span>
                        <FcGoogle size={24} />
                    </button>
                </div>

                <div className="Registro-Form-Area">
                    <form
                        className={`Registro-Form ${modo === "register" ? "Registro-Form-Compact" : ""}`}
                        onSubmit={handleSubmit}
                    >
                        {modo === "register" && (
                            <>
                                <div className="Registro-Field-Row">
                                    <div className="Registro-Field">
                                        <label className="Registro-Label" htmlFor="reg-nombres">
                                            Nombres
                                        </label>
                                        <input
                                            id="reg-nombres"
                                            type="text"
                                            className="Registro-Input"
                                            placeholder="Ej. Alfred Marcelo"
                                            value={nombres}
                                            onChange={(e) => setNombres(e.target.value)}
                                            required
                                        />
                                    </div>

                                    <div className="Registro-Field">
                                        <label className="Registro-Label" htmlFor="reg-apellidos">
                                            Apellidos
                                        </label>
                                        <input
                                            id="reg-apellidos"
                                            type="text"
                                            className="Registro-Input"
                                            placeholder="Ej. Varela Ruiz"
                                            value={apellidos}
                                            onChange={(e) => setApellidos(e.target.value)}
                                            required
                                        />
                                    </div>
                                </div>

                                <div className="Registro-Field-Row">
                                    <div className="Registro-Field">
                                        <label className="Registro-Label" htmlFor="reg-username">
                                            Nombre de usuario
                                        </label>
                                        <input
                                            id="reg-username"
                                            type="text"
                                            className="Registro-Input"
                                            value={nombreUsuario}
                                            onChange={(e) => setNombreUsuario(e.target.value)}
                                            required
                                        />
                                    </div>

                                    <div className="Registro-Field">
                                        <label className="Registro-Label" htmlFor="reg-whatsapp">
                                            Teléfono / WhatsApp
                                        </label>
                                        <input
                                            id="reg-whatsapp"
                                            type="tel"
                                            className="Registro-Input"
                                            placeholder="+1 809 000 0000"
                                            value={telefonoWhatsapp}
                                            onChange={(e) => setTelefonoWhatsapp(e.target.value)}
                                        />
                                    </div>
                                </div>

                                <div className="Registro-Field-Row">
                                    <div className="Registro-Field">
                                        <label className="Registro-Label" htmlFor="reg-genero">
                                            Género
                                        </label>
                                        <select
                                            id="reg-genero"
                                            className="Registro-Input"
                                            value={genero}
                                            onChange={(e) => setGenero(e.target.value)}
                                            required
                                        >
                                            <option value="">Selecciona tu género</option>
                                            <option value="Masculino">Masculino</option>
                                            <option value="Femenino">Femenino</option>
                                        </select>
                                    </div>

                                    <div className="Registro-Field">
                                        <label className="Registro-Label" htmlFor="reg-fecha-nacimiento">
                                            Fecha de Nacimiento
                                        </label>
                                        <input
                                            id="reg-fecha-nacimiento"
                                            type="date"
                                            className="Registro-Input"
                                            min="1955-01-01"
                                            max="2010-12-31"
                                            value={fechaNacimiento}
                                            onChange={(e) => setFechaNacimiento(e.target.value)}
                                            required
                                        />
                                    </div>
                                </div>

                                <div className="Registro-Field">
                                    <div className="Registro-Field-LabelRow">
                                        <label className="Registro-Label" htmlFor="reg-numero-documento">
                                            Cédula / Documento (opcional)
                                        </label>
                                        <label className="Registro-Field-Hint" htmlFor="reg-numero-documento">
                                            Algunas vacantes lo requieren para su postulación
                                        </label>
                                    </div>
                                    <div className="Registro-Field-Row">
                                        <select
                                            id="reg-tipo-documento"
                                            aria-label="Tipo de documento"
                                            className="Registro-Input"
                                            value={tipoDocumento}
                                            onChange={(e) => setTipoDocumento(e.target.value)}
                                        >
                                            <option value="Cédula">Cédula</option>
                                            <option value="Pasaporte">Pasaporte</option>
                                        </select>
                                        <input
                                            id="reg-numero-documento"
                                            type="text"
                                            className="Registro-Input"
                                            placeholder="Cédula sin guiones (ej. 40200000000)"
                                            maxLength={30}
                                            value={numeroDocumento}
                                            onChange={(e) => setNumeroDocumento(e.target.value.replace(/[\s-]+/g, ""))}
                                        />
                                    </div>
                                </div>

                                <div className="Registro-Field">
                                    <div className="Registro-Field-LabelRow">
                                        <label className="Registro-Label" htmlFor="reg-nacionalidad">
                                            Nacionalidad (opcional)
                                        </label>
                                        <span className="Registro-Label-Meta">
                                            Requerida solo si completas tu cédula
                                        </span>
                                    </div>
                                    <input
                                        id="reg-nacionalidad"
                                        type="text"
                                        className="Registro-Input"
                                        placeholder="Ej. DOMINICANA"
                                        maxLength={100}
                                        value={nacionalidad}
                                        onChange={(e) => setNacionalidad(e.target.value.toUpperCase())}
                                    />
                                </div>

                                <div className="Registro-Field-Row">
                                    <div className="Registro-Field">
                                        <label className="Registro-Label" htmlFor="reg-provincia">
                                            Provincia
                                        </label>
                                        <select
                                            id="reg-provincia"
                                            className="Registro-Input"
                                            value={provincia}
                                            onChange={(e) => setProvincia(e.target.value)}
                                            required
                                        >
                                            <option value="">Selecciona provincia</option>
                                            {PROVINCIAS_RD.map((prov) => (
                                                <option key={prov} value={prov}>
                                                    {prov}
                                                </option>
                                            ))}
                                        </select>
                                    </div>

                                    <div className="Registro-Field">
                                        <label className="Registro-Label" htmlFor="reg-ciudad">
                                            Ciudad
                                        </label>
                                        <input
                                            id="reg-ciudad"
                                            type="text"
                                            className="Registro-Input"
                                            placeholder="Ej. Santo Domingo Este"
                                            value={ciudad}
                                            onChange={(e) => setCiudad(e.target.value)}
                                            required
                                        />
                                    </div>
                                </div>

                                <div className="Registro-Field">
                                    <div className="Registro-Field-LabelRow">
                                        <span className="Registro-Label">
                                            Categorías de interés (máximo 2, opcional)
                                        </span>
                                        <span className="Registro-Label-Meta">
                                            {categoriasInteres.length}/2
                                        </span>
                                    </div>
                                    <div
                                        className="Registro-Chips-Wrap"
                                        role="group"
                                        aria-label="Categorías de interés"
                                    >
                                        {CATEGORIAS_PORTAL.map((cat) => {
                                            const activa = categoriasInteres.includes(cat);
                                            return (
                                                <button
                                                    key={cat}
                                                    type="button"
                                                    className={`Registro-Chip ${activa ? "selected" : ""}`}
                                                    aria-pressed={activa}
                                                    onClick={() => toggleCategoriaInteres(cat)}
                                                >
                                                    {cat}
                                                </button>
                                            );
                                        })}
                                    </div>
                                    {avisoCategorias && (
                                        <span className="Registro-Field-Hint">{avisoCategorias}</span>
                                    )}
                                </div>

                                <div className="Registro-Field">
                                    <label className="Registro-Label" htmlFor="reg-linkedin">
                                        LinkedIn (opcional)
                                    </label>
                                    <input
                                        id="reg-linkedin"
                                        type="url"
                                        className="Registro-Input"
                                        placeholder="https://linkedin.com/in/tu-perfil"
                                        value={urlLinkedin}
                                        onChange={(e) => setUrlLinkedin(e.target.value)}
                                    />
                                </div>
                            </>
                        )}

                        <div className={modo === "register" ? "Registro-Field-Row" : "Registro-Field-Stack"}>
                            <div className="Registro-Field">
                                <label className="Registro-Label" htmlFor="reg-email">
                                    {modo === "login" ? "Email" : "Correo personal"}
                                </label>
                                <input
                                    id="reg-email"
                                    type="email"
                                    className="Registro-Input"
                                    value={email}
                                    onChange={(e) => setEmail(e.target.value)}
                                    required
                                />
                            </div>

                            <div className="Registro-Field">
                                <label className="Registro-Label" htmlFor="reg-password">
                                    Contraseña
                                </label>
                                <input
                                    id="reg-password"
                                    type="password"
                                    className="Registro-Input"
                                    value={password}
                                    onChange={(e) => setPassword(e.target.value)}
                                    required
                                />
                            </div>
                        </div>

                        <div className="Registro-Actions">
                            <button
                                type="submit"
                                className="Registro-Submit-Btn"
                                disabled={cargandoSubmit || esperandoGoogleLogin}
                            >
                                {cargandoSubmit
                                    ? modo === "login"
                                        ? "Iniciando sesión..."
                                        : "Verificando..."
                                    : modo === "login"
                                        ? "Iniciar Sesion"
                                        : "Registrarse"}
                            </button>

                            <button
                                type="button"
                                className="Registro-Switch-Btn"
                                onClick={() => cambiarModo(modo === "login" ? "register" : "login")}
                            >
                                {modo === "login" ? "Registrarse" : "Iniciar Sesion"}
                            </button>
                        </div>

                        {esperandoGoogleLogin && (
                            <div className="CorreoSetup-Popup-Help">
                                {authUrlGoogle && (
                                    <a
                                        href={authUrlGoogle}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="CorreoSetup-Popup-Link"
                                    >
                                        <FiExternalLink size={13} />
                                        <span>Abrir ventana de Google</span>
                                    </a>
                                )}
                                <button
                                    type="button"
                                    className="Registro-Switch-Btn"
                                    onClick={() => cancelarLoginGoogle(true)}
                                >
                                    Cancelar
                                </button>
                            </div>
                        )}

                        {mensajeEstado && (
                            <div
                                className={`Registro-Feedback ${
                                    mensajeEsError ? "CorreoSetup-Error-Feedback" : ""
                                }`}
                            >
                                {mensajeEstado}
                            </div>
                        )}
                    </form>
                </div>
            </div>
        </div>
    );
}
