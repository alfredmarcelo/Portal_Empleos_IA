import { useState } from "react";
import { SiRobotframework } from "react-icons/si";
import { FcGoogle } from "react-icons/fc";
import "./Styles/registro.css";
import { useAuth } from "./AuthContext";
import Correo_vacantes_Screen from "./Components/Correo_vacantes_Screen";

export default function Registro_usuario_screen({ onNavigate }) {
    const { iniciarSesionLocal } = useAuth();
    const [modo, setModo] = useState("login"); // "login" | "register"
    const [pasoRegistro, setPasoRegistro] = useState("credenciales"); // "credenciales" | "correo_vacantes"
    const [email, setEmail] = useState("");
    const [password, setPassword] = useState("");
    const [nombreUsuario, setNombreUsuario] = useState("");
    const [telefonoWhatsapp, setTelefonoWhatsapp] = useState("");
    const [correoVacantes, setCorreoVacantes] = useState("");
    const [mensajeEstado, setMensajeEstado] = useState("");

    const volverInicio = () => {
        if (onNavigate) {
            onNavigate("/");
        } else {
            window.history.pushState({}, "", "/");
            window.dispatchEvent(new PopStateEvent("popstate"));
        }
    };

    const cambiarModo = (nuevoModo) => {
        setModo(nuevoModo);
        setPasoRegistro("credenciales");
        setMensajeEstado("");
    };

    const handleSubmit = (e) => {
        e.preventDefault();
        if (modo === "login") {
            setMensajeEstado("Inicio de sesión listo en interfaz; pendiente de conectar el endpoint de autenticación.");
            return;
        }
        if (!nombreUsuario.trim() || !email.trim() || !password.trim()) return;
        setMensajeEstado("");
        setPasoRegistro("correo_vacantes");
    };

    const handleGoogleLogin = () => {
        setMensajeEstado("Acceso con Google OAuth pendiente de conectar con el backend de usuarios.");
    };

    if (pasoRegistro === "correo_vacantes") {
        return (
            <Correo_vacantes_Screen
                datosRegistro={{
                    nombre: nombreUsuario.trim(),
                    nombre_usuario: nombreUsuario.trim(),
                    correo_personal: email.trim(),
                    telefono_whatsapp: telefonoWhatsapp.trim(),
                }}
                correoInicial={correoVacantes}
                onVolverRegistro={() => setPasoRegistro("credenciales")}
                onVolverInicio={volverInicio}
                onFinalizar={(usuarioCompleto) => {
                    setCorreoVacantes(usuarioCompleto.correo_vacantes || "");
                    iniciarSesionLocal(usuarioCompleto);
                    volverInicio();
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
                    >
                        <span>Inicia sesion con google</span>
                        <FcGoogle size={24} />
                    </button>
                </div>

                <div className="Registro-Form-Area">
                    <form className="Registro-Form" onSubmit={handleSubmit}>
                        {modo === "register" && (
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
                                        value={telefonoWhatsapp}
                                        onChange={(e) => setTelefonoWhatsapp(e.target.value)}
                                    />
                                </div>
                            </div>
                        )}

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

                        <div className="Registro-Actions">
                            <button type="submit" className="Registro-Submit-Btn">
                                {modo === "login" ? "Iniciar Sesion" : "Registrarse"}
                            </button>

                            <button
                                type="button"
                                className="Registro-Switch-Btn"
                                onClick={() => cambiarModo(modo === "login" ? "register" : "login")}
                            >
                                {modo === "login" ? "Registrarse" : "Iniciar Sesion"}
                            </button>
                        </div>

                        {mensajeEstado && (
                            <div className="Registro-Feedback">{mensajeEstado}</div>
                        )}
                    </form>
                </div>
            </div>
        </div>
    );
}
