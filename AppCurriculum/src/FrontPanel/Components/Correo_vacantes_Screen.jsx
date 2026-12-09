import { useState, useEffect, useRef } from "react";
import { SiRobotframework } from "react-icons/si";
import { FcGoogle } from "react-icons/fc";
import { FiLoader, FiCheck, FiX, FiMail, FiShield, FiExternalLink } from "react-icons/fi";
import {
    iniciarOAuthCorreoVacantes,
    consultarEstadoOAuthCorreo,
    cancelarOAuthCorreo,
} from "../chatTransport";

function normalizarCorreoCanonico(correo) {
    const limpio = (correo || "").trim().toLowerCase();
    const at = limpio.indexOf("@");
    if (at === -1) return limpio;
    let local = limpio.slice(0, at);
    let dom = limpio.slice(at + 1);
    if (dom === "gmail.com" || dom === "googlemail.com") {
        dom = "gmail.com";
        local = local.split("+")[0].replace(/\./g, "");
    } else if (["outlook.com", "hotmail.com", "live.com", "msn.com"].includes(dom)) {
        local = local.split("+")[0];
    }
    return `${local}@${dom}`;
}

/**
 * Pantalla post-registro para vincular mediante OAuth 2.0 un correo exclusivo
 * para que la IA gestione vacantes, bloqueando el uso del correo personal.
 * Estados visuales en el panel derecho:
 * - "idle": vacío mientras el usuario elige autorizar.
 * - "verifying": spinner radial + "Verificando.." mientras autoriza.
 * - "verified": checkmark verde (#10b981) al autorizar un correo válido.
 * - "failed": X roja (#ef4444) si selecciona su correo personal, cancela o falla.
 */
export default function Correo_vacantes_Screen({
    datosRegistro = {},
    correoInicial = "",
    yaGuardadoEnDb = false,
    onGuardarRegistro,
    onVolverRegistro,
    onVolverInicio,
    onFinalizar,
}) {
    const correoPersonal = (datosRegistro?.correo_personal || "").trim();

    const [correoVacantes, setCorreoVacantes] = useState(correoInicial);
    const [correoAutorizado, setCorreoAutorizado] = useState("");
    const [proveedorAutorizado, setProveedorAutorizado] = useState("");
    const [estadoVerificacion, setEstadoVerificacion] = useState("idle"); // "idle" | "verifying" | "verified" | "failed"
    const [errorMensaje, setErrorMensaje] = useState("");
    const [guardadoOkMsg, setGuardadoOkMsg] = useState("");
    const [authUrlActual, setAuthUrlActual] = useState("");

    const mountedRef = useRef(true);
    const requestSeqRef = useRef(0);
    const pollTimerRef = useRef(null);
    const popupRef = useRef(null);
    const activeFlowRef = useRef(null); // { flowId, usedBase }
    const usuarioGuardadoRef = useRef(null);

    const detenerPolling = () => {
        if (pollTimerRef.current) {
            clearInterval(pollTimerRef.current);
            pollTimerRef.current = null;
        }
    };

    const cerrarPopupSiAbierto = () => {
        try {
            if (popupRef.current && !popupRef.current.closed) {
                popupRef.current.close();
            }
        } catch {
            // Ignorar errores cross-origin al intentar cerrar
        }
        popupRef.current = null;
    };

    useEffect(() => {
        mountedRef.current = true;
        return () => {
            mountedRef.current = false;
            requestSeqRef.current += 1;
            detenerPolling();
            cerrarPopupSiAbierto();
        };
    }, []);

    const handleChangeCorreo = (e) => {
        setCorreoVacantes(e.target.value);
        setErrorMensaje("");
        setGuardadoOkMsg("");
        if (estadoVerificacion === "verified" || estadoVerificacion === "failed") {
            requestSeqRef.current += 1;
            setCorreoAutorizado("");
            setProveedorAutorizado("");
            setEstadoVerificacion("idle");
        }
    };

    const handleContinuar = () => {
        const finalCorreo = (correoAutorizado || correoVacantes).trim();
        if (onFinalizar && (usuarioGuardadoRef.current || finalCorreo)) {
            onFinalizar(
                usuarioGuardadoRef.current || {
                    ...datosRegistro,
                    correo_vacantes: finalCorreo,
                    oauth_proveedor: proveedorAutorizado || "google",
                }
            );
        }
    };

    const iniciarOAuth = async (proveedor) => {
        if (estadoVerificacion === "verifying") return;

        const sugerido = correoVacantes.trim();
        if (sugerido && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(sugerido)) {
            setErrorMensaje("Ingresa un formato de correo válido o déjalo vacío para elegirlo en la ventana OAuth.");
            setEstadoVerificacion("failed");
            return;
        }

        if (
            sugerido &&
            correoPersonal &&
            normalizarCorreoCanonico(sugerido) === normalizarCorreoCanonico(correoPersonal)
        ) {
            setErrorMensaje(
                `No puedes usar tu correo personal (${correoPersonal}). Usa otra cuenta exclusiva para tus vacantes.`
            );
            setEstadoVerificacion("failed");
            return;
        }

        detenerPolling();
        cerrarPopupSiAbierto();

        const reqId = ++requestSeqRef.current;
        setErrorMensaje("");
        setAuthUrlActual("");
        setEstadoVerificacion("verifying");

        // Abrir popup síncronamente dentro del click para evitar bloqueadores de popups
        let popup = null;
        try {
            popup = window.open(
                "about:blank",
                "autoempleo_oauth_popup",
                "width=540,height=680,menubar=no,toolbar=no,location=yes"
            );
            if (popup && popup.document) {
                popup.document.write(
                    "<html><body style='margin:0;background:#000;color:#e9ecef;font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;'>Conectando con autorización OAuth...</body></html>"
                );
                popup.document.close();
            }
            popupRef.current = popup;
        } catch {
            popupRef.current = null;
        }

        try {
            const inicio = await iniciarOAuthCorreoVacantes({
                proveedor,
                correoPersonal,
                correoSugerido: sugerido,
            });

            if (!mountedRef.current || requestSeqRef.current !== reqId) {
                cerrarPopupSiAbierto();
                return;
            }

            const { flow_id: flowId, auth_url: authUrl, usedBase } = inicio;
            activeFlowRef.current = { flowId, usedBase };
            setAuthUrlActual(authUrl);

            if (popup && !popup.closed) {
                popup.location.href = authUrl;
            } else {
                const openedFallback = window.open(authUrl, "_blank", "noopener");
                popupRef.current = openedFallback || null;
            }

            let closedCycles = 0;
            pollTimerRef.current = setInterval(async () => {
                if (!mountedRef.current || requestSeqRef.current !== reqId) {
                    detenerPolling();
                    return;
                }

                try {
                    const st = await consultarEstadoOAuthCorreo(flowId, usedBase);
                    if (!mountedRef.current || requestSeqRef.current !== reqId) return;

                    if (st?.status === "done") {
                        detenerPolling();
                        activeFlowRef.current = null;
                        cerrarPopupSiAbierto();
                        setAuthUrlActual("");

                        if (st.ok) {
                            const emailOk = st.correo_autorizado || sugerido;
                            const provOk = st.proveedor || proveedor;
                            try {
                                if (onGuardarRegistro) {
                                    const guardado = await onGuardarRegistro({
                                        correoVacantes: emailOk,
                                        oauthProveedor: provOk,
                                        oauthFlowId: flowId,
                                    });
                                    usuarioGuardadoRef.current = guardado || null;
                                }
                                if (!mountedRef.current || requestSeqRef.current !== reqId) return;
                                setCorreoVacantes(emailOk);
                                setCorreoAutorizado(emailOk);
                                setProveedorAutorizado(provOk);
                                setErrorMensaje("");
                                setGuardadoOkMsg(
                                    `Usuario guardado en MongoDB con el correo ${emailOk}.`
                                );
                                setEstadoVerificacion("verified");
                            } catch (saveErr) {
                                if (!mountedRef.current || requestSeqRef.current !== reqId) return;
                                setCorreoAutorizado("");
                                setProveedorAutorizado("");
                                setGuardadoOkMsg("");
                                setErrorMensaje(
                                    saveErr?.message ||
                                    "Se autorizó el correo, pero no se pudo guardar el usuario en MongoDB."
                                );
                                setEstadoVerificacion("failed");
                            }
                        } else {
                            setCorreoAutorizado("");
                            setProveedorAutorizado("");
                            setGuardadoOkMsg("");
                            setErrorMensaje(st.motivo || "No se completó la autorización del correo.");
                            setEstadoVerificacion("failed");
                        }
                        return;
                    }

                    if (popup && popup.closed) {
                        closedCycles += 1;
                        if (closedCycles >= 3) {
                            detenerPolling();
                            activeFlowRef.current = null;
                            setAuthUrlActual("");
                            try {
                                await cancelarOAuthCorreo(flowId, usedBase);
                            } catch {
                                // Ignorar si ya expiró
                            }
                            if (!mountedRef.current || requestSeqRef.current !== reqId) return;
                            setErrorMensaje("Cerraste la ventana OAuth antes de finalizar la autorización.");
                            setEstadoVerificacion("failed");
                        }
                    } else {
                        closedCycles = 0;
                    }
                } catch (pollErr) {
                    if (pollErr?.status === 404) {
                        detenerPolling();
                        activeFlowRef.current = null;
                        setAuthUrlActual("");
                        setErrorMensaje("La sesión OAuth expiró. Inténtalo de nuevo.");
                        setEstadoVerificacion("failed");
                    }
                }
            }, 800);
        } catch (err) {
            detenerPolling();
            cerrarPopupSiAbierto();
            if (!mountedRef.current || requestSeqRef.current !== reqId) return;
            setAuthUrlActual("");
            setErrorMensaje(
                err?.message || "No se pudo iniciar la autorización OAuth en el backend."
            );
            setEstadoVerificacion("failed");
        }
    };

    const handleCancelarVerificacion = async () => {
        requestSeqRef.current += 1;
        detenerPolling();
        cerrarPopupSiAbierto();
        const active = activeFlowRef.current;
        activeFlowRef.current = null;
        setAuthUrlActual("");
        setEstadoVerificacion("idle");
        setErrorMensaje("");
        if (active?.flowId) {
            try {
                await cancelarOAuthCorreo(active.flowId, active.usedBase);
            } catch {
                // Ignorar error de cancelación
            }
        }
    };

    const handleVolver = () => {
        handleCancelarVerificacion();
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
                    Necesitamos acceso autorizado (OAuth) a un correo electrónico exclusivo para que
                    nuestra IA gestione tus vacantes. Te recomendamos crear una cuenta aparte y no
                    utilizar tu correo personal.
                </p>

                <form
                    className="CorreoSetup-Form"
                    onSubmit={(e) => {
                        e.preventDefault();
                        if (estadoVerificacion === "verified") {
                            handleContinuar();
                        } else {
                            iniciarOAuth("google");
                        }
                    }}
                >
                    <div className="Registro-Field">
                        <label className="Registro-Label" htmlFor="vac-email">
                            Correo para vacantes (opcional antes de autorizar)
                        </label>
                        <input
                            id="vac-email"
                            type="email"
                            className="Registro-Input"
                            placeholder="ej. micuenta.vacantes@gmail.com"
                            value={correoVacantes}
                            onChange={handleChangeCorreo}
                            readOnly={estadoVerificacion === "verifying"}
                        />
                    </div>

                    {correoPersonal && (
                        <div className="CorreoSetup-Personal-Guard">
                            <FiShield size={14} className="CorreoSetup-Guard-Icon" />
                            <span>
                                Tu correo personal (<strong>{correoPersonal}</strong>) está bloqueado y
                                no se aceptará en OAuth.
                            </span>
                        </div>
                    )}

                    {guardadoOkMsg && estadoVerificacion === "verified" && (
                        <div className="Registro-Feedback CorreoSetup-Success-Feedback">
                            {guardadoOkMsg}
                        </div>
                    )}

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
                            <>
                                <button
                                    type="button"
                                    className="Registro-Submit-Btn CorreoSetup-Continue-Btn"
                                    onClick={handleContinuar}
                                >
                                    Continuar
                                </button>
                                <button
                                    type="button"
                                    className="Registro-Switch-Btn"
                                    onClick={() => {
                                        setCorreoAutorizado("");
                                        setProveedorAutorizado("");
                                        setGuardadoOkMsg("");
                                        setEstadoVerificacion("idle");
                                    }}
                                >
                                    Autorizar otra cuenta
                                </button>
                            </>
                        ) : (
                            <>
                                <div className="CorreoSetup-OAuth-Buttons">
                                    <button
                                        type="button"
                                        className="Registro-Submit-Btn CorreoSetup-OAuth-Btn"
                                        disabled={estadoVerificacion === "verifying"}
                                        onClick={() => iniciarOAuth("google")}
                                    >
                                        <FcGoogle size={20} />
                                        <span>
                                            {estadoVerificacion === "verifying"
                                                ? "Autorizando..."
                                                : "Autorizar con Google"}
                                        </span>
                                    </button>

                                    <button
                                        type="button"
                                        className="Registro-Submit-Btn CorreoSetup-OAuth-Btn CorreoSetup-OAuth-Secondary"
                                        disabled={estadoVerificacion === "verifying"}
                                        onClick={() => iniciarOAuth("microsoft")}
                                    >
                                        <FiMail size={18} />
                                        <span>Autorizar con Outlook</span>
                                    </button>
                                </div>

                                {estadoVerificacion === "verifying" && authUrlActual && (
                                    <div className="CorreoSetup-Popup-Help">
                                        <a
                                            href={authUrlActual}
                                            target="_blank"
                                            rel="noopener noreferrer"
                                            className="CorreoSetup-Popup-Link"
                                        >
                                            <FiExternalLink size={13} />
                                            <span>Abrir ventana de autorización</span>
                                        </a>
                                        <button
                                            type="button"
                                            className="Registro-Switch-Btn"
                                            onClick={handleCancelarVerificacion}
                                        >
                                            Cancelar
                                        </button>
                                    </div>
                                )}
                            </>
                        )}

                        {!yaGuardadoEnDb && !usuarioGuardadoRef.current && (
                            <button
                                type="button"
                                className="Registro-Switch-Btn"
                                onClick={handleVolver}
                            >
                                Volver al registro
                            </button>
                        )}
                    </div>
                </form>
            </div>

            <div className="CorreoSetup-Right">
                {estadoVerificacion === "verifying" && (
                    <div className="CorreoSetup-Status-Block" aria-live="polite">
                        <FiLoader size={74} strokeWidth={1.3} className="CorreoSetup-Spinner" />
                        <span className="CorreoSetup-Status-Text">Verificando..</span>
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
