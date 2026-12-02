import { useState, useEffect, useRef } from "react";
import { SiRobotframework } from "react-icons/si";
import { FiLoader, FiCheck, FiX, FiEye, FiEyeOff } from "react-icons/fi";
import { postVerificarCorreoVacantes } from "../chatTransport";

/**
 * Pantalla post-registro para configurar y verificar el acceso de la IA al correo de vacantes
 * mediante Playwright en el backend.
 * Estados visuales:
 * - "idle": formulario en columna izquierda y panel derecho vacío.
 * - "verifying": spinner radial + "Verificando.." centrado a la derecha.
 * - "verified": checkmark verde centrado a la derecha y opción para continuar.
 * - "failed": X roja centrada a la derecha y motivo del fallo en el formulario.
 */
export default function Correo_vacantes_Screen({
    datosRegistro = {},
    correoInicial = "",
    onVolverRegistro,
    onVolverInicio,
    onFinalizar,
}) {
    const [correoVacantes, setCorreoVacantes] = useState(correoInicial);
    const [passwordCorreo, setPasswordCorreo] = useState("");
    const [mostrarPassword, setMostrarPassword] = useState(false);
    const [estadoVerificacion, setEstadoVerificacion] = useState("idle"); // "idle" | "verifying" | "verified" | "failed"
    const [etapaVerificacion, setEtapaVerificacion] = useState("");
    const [errorMensaje, setErrorMensaje] = useState("");
    const mountedRef = useRef(true);
    const requestSeqRef = useRef(0);

    useEffect(() => {
        mountedRef.current = true;
        return () => {
            mountedRef.current = false;
            requestSeqRef.current += 1;
        };
    }, []);

    const handleChangeCorreo = (e) => {
        setCorreoVacantes(e.target.value);
        setErrorMensaje("");
        setEtapaVerificacion("");
        if (estadoVerificacion === "verified" || estadoVerificacion === "failed") {
            requestSeqRef.current += 1;
            setEstadoVerificacion("idle");
        }
    };

    const handleChangePassword = (e) => {
        setPasswordCorreo(e.target.value);
        setErrorMensaje("");
        setEtapaVerificacion("");
        if (estadoVerificacion === "verified" || estadoVerificacion === "failed") {
            requestSeqRef.current += 1;
            setEstadoVerificacion("idle");
        }
    };

    const handleContinuar = () => {
        if (onFinalizar) {
            onFinalizar({
                ...datosRegistro,
                correo_vacantes: correoVacantes.trim(),
            });
        }
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        if (estadoVerificacion === "verifying") return;

        if (estadoVerificacion === "verified") {
            handleContinuar();
            return;
        }

        const correoLimpio = correoVacantes.trim();
        const passwordActual = passwordCorreo;
        const emailValido = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(correoLimpio);

        if (!emailValido) {
            setErrorMensaje("Ingresa un correo electrónico válido para gestionar tus vacantes.");
            setEstadoVerificacion("failed");
            return;
        }

        if (!passwordActual.trim()) {
            setErrorMensaje("Ingresa la contraseña de acceso de este correo.");
            setEstadoVerificacion("failed");
            return;
        }

        const reqId = ++requestSeqRef.current;
        setErrorMensaje("");
        setEtapaVerificacion("Conectando agente IA con Playwright...");
        setEstadoVerificacion("verifying");

        try {
            const res = await postVerificarCorreoVacantes(
                {
                    correo: correoLimpio,
                    password: passwordActual,
                    headless: true,
                },
                (stageMsg) => {
                    if (!mountedRef.current || requestSeqRef.current !== reqId) return;
                    setEtapaVerificacion(stageMsg);
                }
            );

            if (!mountedRef.current || requestSeqRef.current !== reqId) return;

            if (res?.ok) {
                setErrorMensaje("");
                setEtapaVerificacion(res.motivo || "");
                setEstadoVerificacion("verified");
            } else {
                setEtapaVerificacion("");
                setErrorMensaje(
                    res?.motivo || "No se pudo acceder al correo con los datos proporcionados."
                );
                setEstadoVerificacion("failed");
            }
        } catch (err) {
            if (!mountedRef.current || requestSeqRef.current !== reqId) return;
            setEtapaVerificacion("");
            setErrorMensaje(
                err?.message || "No se pudo conectar con el servicio de verificación del backend."
            );
            setEstadoVerificacion("failed");
        }
    };

    const handleVolver = () => {
        requestSeqRef.current += 1;
        if (onVolverRegistro) {
            onVolverRegistro();
        }
    };

    return (
        <div className="CorreoSetup-Container" id="Correo-Vacantes-Screen">
            <div className="CorreoSetup-Left">
                <button
                    type="button"
                    className="Registro-Brand-Badge"
                    onClick={onVolverInicio}
                    title="Volver a AutoEmpleo"
                >
                    <span className="Registro-Brand-Icon">
                        <SiRobotframework size={24} />
                    </span>
                    <span className="Registro-Brand-Name">AUTOEMPLEO</span>
                </button>

                <p className="CorreoSetup-Description">
                    Necesitamos un correo electrónico para que nuestra IA gestione tus vacantes. Te
                    recomendamos crear una cuenta exclusiva para este propósito, con un perfil
                    profesional y sin utilizar tu correo personal.
                </p>

                <form className="CorreoSetup-Form" onSubmit={handleSubmit}>
                    <div className="Registro-Field">
                        <label className="Registro-Label" htmlFor="vac-email">
                            Correo para vacantes
                        </label>
                        <input
                            id="vac-email"
                            type="email"
                            className="Registro-Input"
                            value={correoVacantes}
                            onChange={handleChangeCorreo}
                            readOnly={estadoVerificacion === "verifying"}
                            required
                        />
                    </div>

                    <div className="Registro-Field">
                        <label className="Registro-Label" htmlFor="vac-email-password">
                            Contraseña de correo
                        </label>
                        <div className="CorreoSetup-Password-Wrap">
                            <input
                                id="vac-email-password"
                                type={mostrarPassword ? "text" : "password"}
                                className="Registro-Input CorreoSetup-Password-Input"
                                value={passwordCorreo}
                                onChange={handleChangePassword}
                                readOnly={estadoVerificacion === "verifying"}
                                required
                            />
                            <button
                                type="button"
                                className="CorreoSetup-Eye-Btn"
                                onClick={() => setMostrarPassword((prev) => !prev)}
                                aria-label={mostrarPassword ? "Ocultar contraseña" : "Mostrar contraseña"}
                                tabIndex={-1}
                            >
                                {mostrarPassword ? <FiEyeOff size={16} /> : <FiEye size={16} />}
                            </button>
                        </div>
                    </div>

                    {errorMensaje && (
                        <div
                            className={`Registro-Feedback ${
                                estadoVerificacion === "failed" ? "CorreoSetup-Error-Feedback" : ""
                            }`}
                        >
                            {errorMensaje}
                        </div>
                    )}

                    <div className="Registro-Actions CorreoSetup-Actions">
                        {estadoVerificacion === "verified" ? (
                            <button
                                type="button"
                                className="Registro-Submit-Btn CorreoSetup-Continue-Btn"
                                onClick={handleContinuar}
                            >
                                Continuar
                            </button>
                        ) : (
                            <button
                                type="submit"
                                className="Registro-Submit-Btn"
                                disabled={estadoVerificacion === "verifying"}
                            >
                                {estadoVerificacion === "verifying"
                                    ? "Verificando..."
                                    : estadoVerificacion === "failed"
                                        ? "Reintentar verificación"
                                        : "Verificar correo"}
                            </button>
                        )}

                        <button
                            type="button"
                            className="Registro-Switch-Btn"
                            onClick={handleVolver}
                        >
                            Volver al registro
                        </button>
                    </div>
                </form>
            </div>

            <div className="CorreoSetup-Right">
                {estadoVerificacion === "verifying" && (
                    <div className="CorreoSetup-Status-Block" aria-live="polite">
                        <FiLoader size={74} strokeWidth={1.3} className="CorreoSetup-Spinner" />
                        <span className="CorreoSetup-Status-Text">Verificando..</span>
                        {etapaVerificacion && (
                            <span className="CorreoSetup-Stage-Text">{etapaVerificacion}</span>
                        )}
                    </div>
                )}

                {estadoVerificacion === "verified" && (
                    <div className="CorreoSetup-Status-Block" aria-live="polite">
                        <FiCheck size={88} strokeWidth={1.3} className="CorreoSetup-Check-Icon" />
                    </div>
                )}

                {estadoVerificacion === "failed" && (
                    <div className="CorreoSetup-Status-Block" aria-live="polite">
                        <FiX size={88} strokeWidth={1.3} className="CorreoSetup-Error-Icon" />
                    </div>
                )}
            </div>
        </div>
    );
}
