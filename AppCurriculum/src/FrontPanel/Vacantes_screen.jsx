import React, { useEffect, useState, useRef } from 'react';
import "./Styles/vacantes.css";
import Mapas from "./Components/Mapa";
import {
    resolverCoordenadasVacante,
    useUbicacionUsuario,
    obtenerRutaTransporte,
    TIPOS_RUTA,
} from './Components/Coordenadas_vacantes';
import { IoLocationOutline, IoDocumentTextOutline, IoListOutline, IoSparklesOutline } from "react-icons/io5";
import { FiLoader, FiCheck, FiExternalLink, FiAlertCircle, FiLock, FiSend, FiSlash, FiRefreshCw } from "react-icons/fi";
import { postAplicarAutomatizacion, resolverVacanteJson, actualizarPerfilDatosUsuario } from "./chatTransport";
import { useAuth } from "./AuthContext";
import {
    obtenerClavesVacanteLocal,
    buscarEstadoLocalVacante,
    guardarEstadoLocalVacante,
    asegurarEstadosUsuarioCargados,
    registrarDisponibilidadAuto,
    esPlataformaConCedula,
    usuarioTieneDocumento,
    obtenerEstadoEjecucionAuto,
    guardarEstadoEjecucionAuto,
    registrarJobPollerLocal,
    liberarJobPollerLocal,
    sincronizarTrabajosActivosUsuario,
    useVacantesEstadoSync,
} from "./vacantesEstadoCache";
import {
    normalizarSueldo,
    normalizarEmpresa,
    normalizarUbicacion,
    normalizarHorario,
    normalizarTelefono
} from './Components/normalizadorFormatos';

import { MdArrowForward } from "react-icons/md";
import { FaMapMarkerAlt, FaMoneyBill } from "react-icons/fa";
import { IoIosBusiness } from "react-icons/io";
import { IoTimeSharp } from "react-icons/io5";
import { SiRobotframework } from "react-icons/si";
import { IoMdCheckmark } from "react-icons/io";
import { FaPhone } from "react-icons/fa";

const cacheDisponibilidadAuto = new Map();

export default function Vacantes_screen({ ofertaSeleccionada, cvSeleccionado = "automatico" }) {
    if (!ofertaSeleccionada) return null;

    const { Puesto, Modalidad, Sueldo, Horario, Ubicacion, Descripcion, Beneficios, Direccion, Requisitos } = ofertaSeleccionada.payload;
    const Telefono = ofertaSeleccionada.payload.Telefono || ofertaSeleccionada.payload.Numero_Telefono || ofertaSeleccionada.payload.telefono || ofertaSeleccionada.payload.numero_telefono;
    const empresaNombre = ofertaSeleccionada.payload.Nombre_Empresa || ofertaSeleccionada.payload.empresa || ofertaSeleccionada.payload.Empresa || "Confidencial";

    // Formateo y normalización uniforme de campos
    const sueldoFormateado = normalizarSueldo(Sueldo, ofertaSeleccionada.payload.sueldo);
    const empresaFormateada = normalizarEmpresa(empresaNombre, Puesto);
    const ubicacionFormateada = normalizarUbicacion(Ubicacion || Direccion);
    const horarioFormateado = normalizarHorario(Horario);
    const telefonoFormateado = normalizarTelefono(Telefono);

    const [ruta, setRuta] = useState([]);
    const [minutos, setMinutos] = useState(0);
    const [distancia, setDistancia] = useState(0);
    const [estadoRuta, setEstadoRuta] = useState("calculando"); // "calculando", "ok", "no_disponible"
    const [tiporuta] = useState(TIPOS_RUTA.AUTO);
    const [estadoAuto, setEstadoAuto] = useState("idle"); // "idle" | "running" | "done" | "error"
    const [mensajeAuto, setMensajeAuto] = useState("");
    const [resultadoAuto, setResultadoAuto] = useState(null);
    const [noCumpleRequisitosInfo, setNoCumpleRequisitosInfo] = useState(null);
    const [disponibleAuto, setDisponibleAuto] = useState(null); // null (verificando) | true | false
    const [estadoVacanteBd, setEstadoVacanteBd] = useState(null);
    const [pideDatosPerfil, setPideDatosPerfil] = useState(false);
    const [pendienteEnviarReal, setPendienteEnviarReal] = useState(false);
    const [generoInput, setGeneroInput] = useState("");
    const [fechaNacInput, setFechaNacInput] = useState("");
    const [tipoDocInput, setTipoDocInput] = useState("Cédula");
    const [numeroDocInput, setNumeroDocInput] = useState("");
    const [nacionalidadInput, setNacionalidadInput] = useState("DOMINICANA");
    const [guardandoDatosPerfil, setGuardandoDatosPerfil] = useState(false);
    const { usuario, setUsuario, refrescarUsuario, estaAutenticado, irARegistro } = useAuth();
    const usuarioId = usuario?.usuario_id || "";
    const syncVersion = useVacantesEstadoSync(usuarioId);
    const usuarioRef = useRef(usuario);
    usuarioRef.current = usuario;
    const containerRef = useRef(null);

    const payloadVacante = ofertaSeleccionada?.payload || {};
    const idOferta = String(payloadVacante.id_oferta || ofertaSeleccionada?.id || "");
    const urlOferta = payloadVacante.url_oferta || payloadVacante.URL || payloadVacante.url || "";
    const urlPostular = payloadVacante.url_postular || "";
    const infoVacActual = { idOferta, urlOferta, urlPostular, puesto: Puesto, empresa: empresaNombre };
    const claveVacanteActual = obtenerClavesVacanteLocal(infoVacActual)[0];
    const claveVacanteActivaRef = useRef(claveVacanteActual);
    claveVacanteActivaRef.current = claveVacanteActual;
    const ejecucionCompartida = obtenerEstadoEjecucionAuto(usuarioId, infoVacActual, syncVersion);
    const esEmpleateYa = esPlataformaConCedula(ofertaSeleccionada);
    const portalKey = esEmpleateYa ? "empleateya" : "trabajosdiarios";
    const nombrePortalUi = esEmpleateYa ? "Empléate Ya" : "TrabajosDiarios";
    const tieneDocumentoUsuario = usuarioTieneDocumento(usuario);
    const faltaCedulaParaPlataforma = Boolean(estaAutenticado && esEmpleateYa && !tieneDocumentoUsuario);

    // Sincronizar en tiempo real cualquier avance/cierre del trabajo en segundo plano para la vacante visible
    useEffect(() => {
        if (!ejecucionCompartida) return;
        setEstadoAuto(ejecucionCompartida.estadoAuto || "idle");
        setMensajeAuto(ejecucionCompartida.mensajeAuto || "");
        setResultadoAuto(ejecucionCompartida.resultadoAuto || null);
        setNoCumpleRequisitosInfo(ejecucionCompartida.noCumpleRequisitosInfo || null);
        setPideDatosPerfil(Boolean(ejecucionCompartida.pideDatosPerfil));
        setPendienteEnviarReal(Boolean(ejecucionCompartida.pendienteEnviarReal));
        if (ejecucionCompartida.estadoAuto === "running") {
            setDisponibleAuto(true);
        }
    }, [claveVacanteActual, ejecucionCompartida?.updatedAt]);

    useEffect(() => {
        let activo = true;
        if (containerRef.current) {
            containerRef.current.scrollTop = 0;
        }
        const infoVac = { idOferta, urlOferta, urlPostular, puesto: Puesto, empresa: empresaNombre };
        const uidInicial = usuarioRef.current?.usuario_id || usuarioId;
        const ejecGuardada = obtenerEstadoEjecucionAuto(uidInicial, infoVac);
        if (ejecGuardada) {
            setEstadoAuto(ejecGuardada.estadoAuto || "idle");
            setMensajeAuto(ejecGuardada.mensajeAuto || "");
            setResultadoAuto(ejecGuardada.resultadoAuto || null);
            setNoCumpleRequisitosInfo(ejecGuardada.noCumpleRequisitosInfo || null);
            setPideDatosPerfil(Boolean(ejecGuardada.pideDatosPerfil));
            setPendienteEnviarReal(Boolean(ejecGuardada.pendienteEnviarReal));
        } else {
            setEstadoAuto("idle");
            setMensajeAuto("");
            setResultadoAuto(null);
            setNoCumpleRequisitosInfo(null);
            setPideDatosPerfil(false);
            setPendienteEnviarReal(false);
        }
        setEstadoVacanteBd(null);

        if (!estaAutenticado) {
            setDisponibleAuto(null);
            return () => {
                activo = false;
            };
        }

        const aplicarEstadoBloqueo = (estLocal) => {
            setEstadoVacanteBd(estLocal || null);
            if (estLocal?.bloqueada) {
                setDisponibleAuto(false);
                setEstadoAuto(estLocal.postulada ? "done" : "error");
                setMensajeAuto(
                    estLocal.mensaje ||
                    (estLocal.postulada
                        ? "Ya te postulaste con éxito a esta vacante."
                        : "Postulación bloqueada para esta vacante.")
                );
                return true;
            }
            return false;
        };

        const comprobarYResolver = async () => {
            const usrActual = usuarioRef.current;
            const uidActual = usrActual?.usuario_id || usuarioId;
            // 0) Si esta vacante ya tiene una automatización corriendo en segundo plano, mantener botón bloqueado en "Automatizando..."
            if (obtenerEstadoEjecucionAuto(uidActual, infoVac)?.estadoAuto === "running") {
                setDisponibleAuto(true);
                return;
            }

            // 1) Revisar estado en cache local o sincronizar una sola vez por sesión sin llamar a /resolver
            const inmediato = buscarEstadoLocalVacante(usrActual, infoVac);
            if (inmediato?.bloqueada) {
                if (!activo) return;
                aplicarEstadoBloqueo(inmediato);
                return;
            }

            if (uidActual) {
                await asegurarEstadosUsuarioCargados(uidActual);
                if (!activo) return;
                const postCarga = buscarEstadoLocalVacante(usuarioRef.current, infoVac);
                if (postCarga && aplicarEstadoBloqueo(postCarga)) {
                    return;
                }
                if (postCarga) {
                    setEstadoVacanteBd(postCarga);
                }
            }

            // 2) Si el backend ya precalculó la disponibilidad desde el índice en memoria, evitar petición extra
            if (typeof payloadVacante.disponible_automatizacion === "boolean") {
                setDisponibleAuto(payloadVacante.disponible_automatizacion);
                return;
            }

            // 3) Vacantes sin identificador ni URL externa tampoco requieren petición HTTP
            if (!idOferta && !urlOferta && !urlPostular) {
                setDisponibleAuto(false);
                return;
            }

            const cacheKey = `${uidActual || "anon"}|${idOferta}|${urlOferta}|${Puesto}|${empresaNombre}`;
            if (cacheDisponibilidadAuto.has(cacheKey)) {
                const cached = cacheDisponibilidadAuto.get(cacheKey);
                setDisponibleAuto(Boolean(cached?.disponible));
                if (cached?.estadoUsuario) {
                    aplicarEstadoBloqueo(cached.estadoUsuario);
                }
                return;
            }

            setDisponibleAuto(null);
            try {
                const res = await resolverVacanteJson({
                    id_oferta: idOferta || undefined,
                    url_oferta: urlOferta || undefined,
                    url_postular: urlPostular || undefined,
                    puesto: Puesto,
                    empresa: empresaNombre,
                    usuario_id: uidActual || undefined
                });
                if (!activo) return;
                const estUsr = res?.estado_postulacion_usuario || null;
                if (estUsr && uidActual) {
                    guardarEstadoLocalVacante(uidActual, infoVac, estUsr);
                    if (aplicarEstadoBloqueo(estUsr)) {
                        cacheDisponibilidadAuto.set(cacheKey, { disponible: false, estadoUsuario: estUsr });
                        return;
                    }
                    setEstadoVacanteBd(estUsr);
                }
                if (res?.automatizando_en_curso && uidActual) {
                    guardarEstadoEjecucionAuto(uidActual, infoVac, {
                        vacante_key: res.vacante_key || "",
                        estadoAuto: "running",
                        mensajeAuto: "Automatizando postulación en segundo plano...",
                        jobId: res.active_job_id || "",
                    });
                    sincronizarTrabajosActivosUsuario(uidActual);
                    setDisponibleAuto(true);
                    return;
                }
                const ok = Boolean(res?.encontrada_en_json && res?.disponible_automatizacion && !res?.bloqueada);
                cacheDisponibilidadAuto.set(cacheKey, { disponible: ok, estadoUsuario: estUsr });
                registrarDisponibilidadAuto(infoVac, Boolean(res?.encontrada_en_json && res?.disponible_automatizacion));
                setDisponibleAuto(ok);
            } catch {
                if (!activo) return;
                setDisponibleAuto(false);
            }
        };

        comprobarYResolver();

        return () => {
            activo = false;
        };
    }, [
        estaAutenticado,
        usuarioId,
        ofertaSeleccionada,
        idOferta,
        urlOferta,
        urlPostular,
        Puesto,
        empresaNombre,
        payloadVacante.disponible_automatizacion,
        tieneDocumentoUsuario
    ]);

    const handleAplicarManual = async () => {
        if (estadoVacanteBd?.postulada) {
            setEstadoAuto("done");
            setMensajeAuto(estadoVacanteBd.mensaje || "Ya te postulaste con éxito a esta vacante.");
            return;
        }
        const directo = urlOferta || urlPostular;
        if (directo) {
            window.open(directo, "_blank", "noopener,noreferrer");
            return;
        }
        if (estadoVacanteBd?.bloqueada) {
            setEstadoAuto("error");
            setMensajeAuto(estadoVacanteBd.mensaje || "Esta vacante se encuentra bloqueada y no permite más solicitudes.");
            return;
        }
        try {
            const res = await resolverVacanteJson({
                id_oferta: idOferta,
                puesto: Puesto,
                empresa: empresaNombre,
                usuario_id: usuario?.usuario_id || undefined
            });
            const urlResuelta = res?.url_oferta || res?.url_postular;
            if (urlResuelta) {
                window.open(urlResuelta, "_blank", "noopener,noreferrer");
            } else {
                setEstadoAuto("error");
                setMensajeAuto("Esta vacante no tiene enlace asociado en vacantes_trabajosdiarios.json.");
            }
        } catch (err) {
            setEstadoAuto("error");
            setMensajeAuto(err?.message || "No se pudo resolver el enlace de la vacante.");
        }
    };

    const ejecutarAplicacion = async (enviarReal = true, usuarioOverride = null) => {
        if (!estaAutenticado) {
            irARegistro();
            return;
        }
        let usrAct = usuarioOverride || usuario;
        const necesitaVerificarEnBd = (u) => {
            if (!u) return false;
            const perfOk = Boolean(u?.plataformas_cuentas?.[portalKey]?.perfil_plataforma_completo);
            const faltaBasico = !perfOk && (!u?.genero || !u?.fecha_nacimiento);
            const yaRegistradaEy = Boolean(
                u?.plataformas_registradas?.empleateya ?? u?.plataformas_cuentas?.empleateya?.registrada
            );
            const faltaDoc =
                esEmpleateYa &&
                !yaRegistradaEy &&
                (!usuarioTieneDocumento(u) || !u?.tipo_documento || !u?.nacionalidad);
            return faltaBasico || faltaDoc;
        };

        if (!usuarioOverride && necesitaVerificarEnBd(usrAct) && typeof refrescarUsuario === "function") {
            const usrFresco = await refrescarUsuario({ forzar: true });
            if (usrFresco) {
                usrAct = usrFresco;
            }
        }

        const infoVac = { idOferta, urlOferta, urlPostular, puesto: Puesto, empresa: empresaNombre };
        const uidDisparo = usrAct?.usuario_id || usuarioId;
        const claveDisparo = obtenerClavesVacanteLocal(infoVac)[0];
        const sigueEnVacanteDisparo = () => claveVacanteActivaRef.current === claveDisparo;
        const publicarEstadoVacante = (parcial) => {
            guardarEstadoEjecucionAuto(uidDisparo, infoVac, parcial);
        };

        // Bloquear re-ejecución si esta vacante ya se está automatizando (incluso tras cambiar de vacante y volver)
        if (
            estadoAuto === "running" ||
            obtenerEstadoEjecucionAuto(uidDisparo, infoVac)?.estadoAuto === "running"
        ) {
            return;
        }

        if (!usrAct?.correo_vacantes) {
            publicarEstadoVacante({
                estadoAuto: "error",
                mensajeAuto: "Debes vincular un correo para vacantes antes de aplicar automáticamente.",
            });
            return;
        }

        if (necesitaVerificarEnBd(usrAct)) {
            setGeneroInput(usrAct?.genero || "");
            setFechaNacInput(usrAct?.fecha_nacimiento || "");
            setTipoDocInput(usrAct?.tipo_documento || "Cédula");
            setNumeroDocInput("");
            setNacionalidadInput(usrAct?.nacionalidad || "DOMINICANA");
            const msgPend = esEmpleateYa
                ? "Para activar tu cuenta en Empléate Ya, indica tu género, fecha de nacimiento, documento (sin guiones) y nacionalidad."
                : "Para activar tu perfil en TrabajosDiarios, indica tu género y fecha de nacimiento.";
            publicarEstadoVacante({
                estadoAuto: "error",
                mensajeAuto: msgPend,
                pideDatosPerfil: true,
                pendienteEnviarReal: Boolean(enviarReal),
            });
            return;
        }

        const bloqueoActual = estadoVacanteBd?.bloqueada
            ? estadoVacanteBd
            : buscarEstadoLocalVacante(usrAct, infoVac);
        if (bloqueoActual?.bloqueada) {
            setEstadoVacanteBd(bloqueoActual);
            setDisponibleAuto(false);
            publicarEstadoVacante({
                estadoAuto: bloqueoActual.postulada ? "done" : "error",
                mensajeAuto: bloqueoActual.mensaje || "Esta vacante está bloqueada y no permite nuevos intentos.",
                pideDatosPerfil: false,
            });
            return;
        }

        if (!enviarReal && disponibleAuto !== true) return;
        const msgInicial = enviarReal
            ? `Verificando cuenta y enviando postulación real con ${usrAct.correo_vacantes}...`
            : `Verificando cuenta en la plataforma con ${usrAct.correo_vacantes}...`;
        publicarEstadoVacante({
            estadoAuto: "running",
            mensajeAuto: msgInicial,
            resultadoAuto: enviarReal ? resultadoAuto : null,
            noCumpleRequisitosInfo: null,
            pideDatosPerfil: false,
            pendienteEnviarReal: false,
        });

        const cacheKey = `${usrAct?.usuario_id || "anon"}|${idOferta}|${urlOferta}|${Puesto}|${empresaNombre}`;
        let jobIdLocal = "";

        try {
            const res = await postAplicarAutomatizacion(
                {
                    id_oferta: idOferta || undefined,
                    url_oferta: urlOferta || undefined,
                    url_postular: urlPostular || undefined,
                    puesto: Puesto,
                    empresa: empresaNombre,
                    usuario_id: usrAct?.usuario_id || undefined,
                    correo_vacantes: usrAct?.correo_vacantes || undefined,
                    cv_id: cvSeleccionado && cvSeleccionado !== "automatico" ? String(cvSeleccionado) : "automatico",
                    enviar: Boolean(enviarReal),
                    test_campos_extra: false,
                    headless: true
                },
                (statusMsg) => {
                    publicarEstadoVacante({
                        estadoAuto: "running",
                        mensajeAuto: statusMsg,
                    });
                },
                {
                    onJobStarted: (startData) => {
                        if (startData?.job_id) {
                            jobIdLocal = String(startData.job_id);
                            registrarJobPollerLocal(jobIdLocal);
                            publicarEstadoVacante({
                                estadoAuto: "running",
                                jobId: jobIdLocal,
                                vacante_key: startData.vacante_key || "",
                            });
                        }
                    }
                }
            );

            const estBdResp = res?.estado_vacante_bd || res?.resultado?.estado_vacante_bd || null;
            if (estBdResp && usrAct?.usuario_id) {
                guardarEstadoLocalVacante(usrAct.usuario_id, infoVac, estBdResp);
                if (sigueEnVacanteDisparo()) {
                    setEstadoVacanteBd(estBdResp);
                }
                if (estBdResp.bloqueada) {
                    if (sigueEnVacanteDisparo()) {
                        setDisponibleAuto(false);
                    }
                    cacheDisponibilidadAuto.set(cacheKey, { disponible: false, estadoUsuario: estBdResp });
                }
            }

            if (res?.ok && res?.resultado) {
                const post = res.resultado.resultado_postulacion || {};
                const cuentaPlat = res.resultado.estado_cuenta_plataforma || res.estado_cuenta_plataforma || null;
                const base = res.usedBase || "";
                const capturas = (res.resultado.capturas_web || []).map((c) => ({
                    ...c,
                    fullUrl: `${base}${c.url}`
                }));
                let cuentaInfo = "";
                if (cuentaPlat?.correo_usado) {
                    if (cuentaPlat.reutilizo_estado_guardado) {
                        cuentaInfo = `Sesión guardada reutilizada (${cuentaPlat.correo_usado})`;
                    } else if (cuentaPlat.cuenta_creada) {
                        cuentaInfo = `Cuenta nueva creada en ${nombrePortalUi} y guardada (${cuentaPlat.correo_usado})`;
                    } else if (cuentaPlat.cuenta_existia) {
                        cuentaInfo = `Cuenta existente verificada y guardada (${cuentaPlat.correo_usado})`;
                    } else {
                        cuentaInfo = `Correo usado: ${cuentaPlat.correo_usado}`;
                    }
                }

                const fuePostulada = Boolean(post.enviado || post.ya_postulada || estBdResp?.postulada);
                if (fuePostulada && usrAct?.usuario_id && !estBdResp) {
                    const estExito = {
                        vacante_key: obtenerClavesVacanteLocal(infoVac)[0],
                        id_oferta: idOferta || "",
                        bloqueada: true,
                        postulada: true,
                        imposible: false,
                        intentos_fallidos: 0,
                        motivo_codigo: "ya_postulada",
                        mensaje: "Ya te postulaste con éxito a esta vacante."
                    };
                    guardarEstadoLocalVacante(usrAct.usuario_id, infoVac, estExito);
                    if (sigueEnVacanteDisparo()) {
                        setEstadoVacanteBd(estExito);
                        setDisponibleAuto(false);
                    }
                    cacheDisponibilidadAuto.set(cacheKey, { disponible: false, estadoUsuario: estExito });
                } else if (fuePostulada && sigueEnVacanteDisparo()) {
                    setDisponibleAuto(false);
                }

                if (typeof setUsuario === "function" && (cuentaPlat || fuePostulada)) {
                    setUsuario((prev) => {
                        if (!prev) return prev;
                        const aplicadasActuales = Array.isArray(prev.vacantes_aplicadas_ids)
                            ? [...prev.vacantes_aplicadas_ids]
                            : [];
                        const idNuevo = estBdResp?.id_oferta || idOferta;
                        if (fuePostulada && idNuevo && !aplicadasActuales.includes(String(idNuevo))) {
                            aplicadasActuales.push(String(idNuevo));
                        }
                        return {
                            ...prev,
                            vacantes_aplicadas_ids: aplicadasActuales,
                            plataformas_cuentas: cuentaPlat
                                ? {
                                    ...(prev.plataformas_cuentas || {}),
                                    [portalKey]: {
                                        ...(prev.plataformas_cuentas?.[portalKey] || {}),
                                        ...cuentaPlat,
                                        registrada: Boolean(cuentaPlat?.registrada ?? true)
                                    }
                                }
                                : prev.plataformas_cuentas,
                            plataformas_registradas: cuentaPlat
                                ? {
                                    ...(prev.plataformas_registradas || {}),
                                    [portalKey]: Boolean(cuentaPlat?.registrada ?? true)
                                }
                                : prev.plataformas_registradas
                        };
                    });
                }

                const cvUsadoInfo = res?.cv_usado || res?.resultado?.cv_usado || null;
                publicarEstadoVacante({
                    estadoAuto: "done",
                    jobId: "",
                    pideDatosPerfil: false,
                    noCumpleRequisitosInfo: null,
                    resultadoAuto: {
                        url: res.url_objetivo || post.vacante_url || urlOferta,
                        enviado: fuePostulada,
                        modo: post.modo || "",
                        cuentaInfo,
                        cvUsado: cvUsadoInfo,
                        detalle:
                            post.motivo_pausa ||
                            (fuePostulada
                                ? "Postulación enviada con éxito y registrada para evitar duplicados."
                                : "Vista previa lista antes del envío."),
                        capturaUrl: capturas[capturas.length - 1]?.fullUrl || ""
                    },
                    mensajeAuto: fuePostulada
                        ? `Postulación enviada con éxito para "${post.titulo || Puesto}".`
                        : `Prueba lista (pre-envío) en "${post.titulo || Puesto}".`,
                });
            } else if (res?.perfil_plataforma_pendiente || res?.resultado?.estado === "perfil_plataforma_pendiente") {
                if (sigueEnVacanteDisparo()) {
                    setGeneroInput(usrAct?.genero || "");
                    setFechaNacInput(usrAct?.fecha_nacimiento || "");
                    setTipoDocInput(usrAct?.tipo_documento || "Cédula");
                    setNumeroDocInput("");
                    setNacionalidadInput(usrAct?.nacionalidad || "DOMINICANA");
                }
                publicarEstadoVacante({
                    estadoAuto: "error",
                    jobId: "",
                    pideDatosPerfil: true,
                    pendienteEnviarReal: Boolean(enviarReal),
                    mensajeAuto:
                        res?.error ||
                        res?.resultado?.detalle ||
                        `Completa los datos requeridos para activar tu perfil en ${nombrePortalUi}.`,
                });
            } else if (res?.no_cumple_requisitos || res?.resultado?.no_cumple_requisitos || res?.resultado?.estado === "no_cumple_requisitos") {
                const reqsList = Array.isArray(res?.requisitos_faltantes)
                    ? res.requisitos_faltantes
                    : (Array.isArray(res?.resultado?.requisitos_faltantes) ? res.resultado.requisitos_faltantes : []);
                const cvUsado = res?.cv_usado || res?.resultado?.cv_usado || null;
                publicarEstadoVacante({
                    estadoAuto: "error",
                    jobId: "",
                    pideDatosPerfil: false,
                    noCumpleRequisitosInfo: {
                        requisitosFaltantes: reqsList,
                        cvUsado,
                    },
                    mensajeAuto:
                        res?.error ||
                        res?.resultado?.detalle ||
                        `Tu currículum actual aún no cumple todos los requisitos exigidos en ${nombrePortalUi}.`,
                });
            } else {
                const cuentaPlatErr = res?.estado_cuenta_plataforma;
                if (typeof setUsuario === "function" && cuentaPlatErr && (cuentaPlatErr.ya_registrado || cuentaPlatErr.registrada)) {
                    setUsuario((prev) => {
                        if (!prev) return prev;
                        return {
                            ...prev,
                            plataformas_cuentas: {
                                ...(prev.plataformas_cuentas || {}),
                                [portalKey]: {
                                    ...(prev.plataformas_cuentas?.[portalKey] || {}),
                                    ...cuentaPlatErr,
                                    registrada: true
                                }
                            },
                            plataformas_registradas: {
                                ...(prev.plataformas_registradas || {}),
                                [portalKey]: true
                            }
                        };
                    });
                }
                const msgErr = estBdResp?.mensaje || res?.error || "La automatización no pudo completar la postulación.";
                publicarEstadoVacante({
                    estadoAuto: "error",
                    jobId: "",
                    pideDatosPerfil: false,
                    mensajeAuto: msgErr,
                });
                if (estBdResp?.bloqueada && sigueEnVacanteDisparo()) {
                    setDisponibleAuto(false);
                }
            }
        } catch (err) {
            const msg = err?.message || "Error al ejecutar la automatización.";
            const esEnCurso = err?.status === 409 && /automatizaci[oó]n en curso/i.test(msg);
            if (esEnCurso) {
                publicarEstadoVacante({
                    estadoAuto: "running",
                    mensajeAuto: msg,
                });
                if (uidDisparo) {
                    sincronizarTrabajosActivosUsuario(uidDisparo);
                }
            } else {
                publicarEstadoVacante({
                    estadoAuto: "error",
                    jobId: "",
                    mensajeAuto: msg,
                });
                if (err?.status === 409 && usrAct?.usuario_id) {
                    const esYaPost = /ya te postulaste/i.test(msg);
                    const estBloq = {
                        vacante_key: obtenerClavesVacanteLocal(infoVac)[0],
                        id_oferta: idOferta || "",
                        bloqueada: true,
                        postulada: esYaPost,
                        imposible: !esYaPost && /imposible/i.test(msg),
                        intentos_fallidos: /2 intentos/i.test(msg) ? 2 : 0,
                        motivo_codigo: esYaPost ? "ya_postulada" : "bloqueada",
                        mensaje: msg
                    };
                    guardarEstadoLocalVacante(usrAct.usuario_id, infoVac, estBloq);
                    if (sigueEnVacanteDisparo()) {
                        setEstadoVacanteBd(estBloq);
                        setDisponibleAuto(false);
                    }
                    cacheDisponibilidadAuto.set(cacheKey, { disponible: false, estadoUsuario: estBloq });
                }
            }
        } finally {
            if (jobIdLocal) {
                liberarJobPollerLocal(jobIdLocal);
            }
        }
    };

    const handleAplicarAutomatizacion = () => {
        if (
            estadoAuto === "running" ||
            obtenerEstadoEjecucionAuto(usuarioId, infoVacActual)?.estadoAuto === "running"
        ) {
            return;
        }
        setResultadoAuto(null);
        ejecutarAplicacion(true);
    };

    const handleGuardarDatosPerfil = async (e) => {
        e.preventDefault();
        if (guardandoDatosPerfil || !usuario?.usuario_id) return;
        const necesitaDoc = esEmpleateYa && !usuario?.tiene_numero_documento;
        const numDocLimpio = (numeroDocInput || "").replace(/[\s-]+/g, "").trim();
        if (!generoInput || !fechaNacInput) {
            setEstadoAuto("error");
            setMensajeAuto("Selecciona tu género y tu fecha de nacimiento.");
            return;
        }
        if (esEmpleateYa && ((necesitaDoc && !numDocLimpio) || !nacionalidadInput.trim())) {
            setEstadoAuto("error");
            setMensajeAuto("Para Empléate Ya, indica tu tipo y número de documento (sin guiones) y nacionalidad.");
            return;
        }
        setGuardandoDatosPerfil(true);
        try {
            const payloadDatos = {
                genero: generoInput,
                fechaNacimiento: fechaNacInput
            };
            if (esEmpleateYa) {
                payloadDatos.tipoDocumento = tipoDocInput;
                payloadDatos.nacionalidad = nacionalidadInput.trim().toUpperCase();
                if (numDocLimpio) {
                    payloadDatos.numeroDocumento = numDocLimpio;
                }
            }
            const resp = await actualizarPerfilDatosUsuario(usuario.usuario_id, payloadDatos);
            const uAct = resp?.usuario || {
                ...usuario,
                genero: generoInput,
                fecha_nacimiento: fechaNacInput,
                ...(esEmpleateYa
                    ? {
                        tipo_documento: tipoDocInput,
                        nacionalidad: nacionalidadInput.trim().toUpperCase(),
                        tiene_numero_documento: Boolean(usuario?.tiene_numero_documento || numDocLimpio)
                    }
                    : {})
            };
            if (typeof setUsuario === "function") {
                setUsuario(uAct);
            }
            setPideDatosPerfil(false);
            setGuardandoDatosPerfil(false);
            await ejecutarAplicacion(pendienteEnviarReal, uAct);
        } catch (err) {
            setEstadoAuto("error");
            setMensajeAuto(err?.message || "No se pudieron guardar tus datos.");
            setGuardandoDatosPerfil(false);
        }
    };

    // Origen unificado y sincronizado con el mapa grande
    const position = useUbicacionUsuario();

    // Destino dinámico resuelto a partir de las coordenadas de la vacante seleccionada
    const [destino, setDestino] = useState(() => resolverCoordenadasVacante(ofertaSeleccionada?.payload));
    const tieneUbicacionExacta = Boolean(destino?.lat && destino?.lng);

    // Actualizar coordenadas de destino cada vez que cambie la vacante seleccionada
    useEffect(() => {
        if (ofertaSeleccionada?.payload) {
            setDestino(resolverCoordenadasVacante(ofertaSeleccionada.payload));
        } else {
            setDestino(null);
        }
    }, [ofertaSeleccionada]);

    // Recalcular la ruta usando el mismo motor que el mapa grande
    useEffect(() => {
        let activo = true;
        if (!tieneUbicacionExacta || !destino?.lat || !destino?.lng || !position?.lat || !position?.lng) {
            setRuta([]);
            setMinutos(0);
            setDistancia(0);
            setEstadoRuta("no_disponible");
            return;
        }

        setEstadoRuta("calculando");
        obtenerRutaTransporte(position, destino, tiporuta).then((res) => {
            if (!activo) return;
            if (res.ok) {
                setMinutos(res.minutos);
                setDistancia(res.distancia);
                setRuta(res.ruta);
                setEstadoRuta("ok");
            } else {
                setRuta([]);
                setMinutos(0);
                setDistancia(0);
                setEstadoRuta("no_disponible");
            }
        });

        return () => {
            activo = false;
        };
    }, [tiporuta, position?.lat, position?.lng, destino?.lat, destino?.lng, tieneUbicacionExacta]);

    const distanciaFormateada = tieneUbicacionExacta && estadoRuta === "ok" && distancia > 0
        ? `${distancia} km (${minutos} min)`
        : (tieneUbicacionExacta && estadoRuta === "calculando" ? "Calculando..." : "No disponible");

    // Normalizar lista de beneficios
    const beneficiosLista = Array.isArray(Beneficios)
        ? Beneficios.filter(b => b && b.trim() !== "").map(b => b.trim().replace(/^[-•✓*]\s*/, ''))
        : (typeof Beneficios === 'string' && Beneficios.trim() !== ""
            ? Beneficios.split(/\r?\n/).filter(b => b && b.trim() !== "").map(b => b.trim().replace(/^[-•✓*]\s*/, ''))
            : []);

    // Normalizar lista de requisitos del puesto
    const requisitosData = Requisitos || ofertaSeleccionada?.payload?.requisitos || ofertaSeleccionada?.payload?.detalles?.requisitos_educativos;
    const requisitosLista = Array.isArray(requisitosData)
        ? requisitosData.filter(r => r && r.trim() !== "").map(r => r.trim().replace(/^[-•✓*]\s*/, ''))
        : (typeof requisitosData === 'string' && requisitosData.trim() !== ""
            ? requisitosData.split(/\r?\n/).filter(r => r && r.trim() !== "").map(r => r.trim().replace(/^[-•✓*]\s*/, ''))
            : [
                "Experiencia previa comprobable en puestos similares o afines al cargo.",
                "Formación académica o técnica requerida para el área.",
                "Capacidad para trabajar en equipo y orientación al logro de objetivos.",
                `Disponibilidad para cumplir con la modalidad ${Modalidad || "Presencial"}.`
            ]);

    return (
        <div className="Vacantes-Container" ref={containerRef}>
            {/* Bloque Superior: Mapa + Cabecera, Acciones y Metadatos */}
            <div className="Vacantes-Top">
                <div id="Mapa-Container">
                    {tieneUbicacionExacta ? (
                        <div id="Mapa">
                            <Mapas
                                ruta={ruta}
                                destino={destino}
                                position={position}
                                puesto={Puesto}
                                parametros={true}
                                style={{ height: '100%', borderRadius: '12px' }}
                            />
                        </div>
                    ) : (
                        <div className="Mapa-Sin-Ubicacion">
                            <div className="Mapa-Sin-Ubicacion-Icon-Wrap">
                                <IoLocationOutline size={28} className="Mapa-Sin-Ubicacion-Icon" />
                            </div>
                            <h3 className="Mapa-Sin-Ubicacion-Titulo">No se encontraron coordenadas del sitio</h3>
                            <p className="Mapa-Sin-Ubicacion-Texto">
                                La empresa no especificó una dirección física exacta y no se encontraron coordenadas del negocio.
                            </p>
                            <div className="Mapa-Sin-Ubicacion-Badge">
                                <span>Sin coordenadas</span>
                            </div>
                        </div>
                    )}
                </div>

                <div className="Vacantes-Info-Container">
                    <div className="Vacantes-Header">
                        <h2 className="Vacantes-Title">{Puesto}</h2>
                        <span className="Vacantes-Tag">{Modalidad || "No especifica"}</span>
                    </div>

                    <div id="Vacantes-Apply-Container">
                        {estadoVacanteBd?.postulada ? <div></div> : <button
                            type="button"
                            id="Vacantes-Apply-Button"
                            className="Vacantes-Apply-Btn btn-primary"
                            onClick={handleAplicarManual}
                            disabled={Boolean(estadoVacanteBd?.postulada)}
                            title={estadoVacanteBd?.postulada ? "Ya te postulaste a esta vacante" : "Abrir vacante"}
                        >
                            {estadoVacanteBd?.postulada && <FiCheck size={14} />}
                            <span>{estadoVacanteBd?.postulada ? "Ya postulada" : "Aplicar"}</span>
                        </button>}
                        <button
                            type="button"
                            id="Vacantes-AutoApply-Button"
                            className="Vacantes-Apply-Btn btn-secondary"
                            onClick={handleAplicarAutomatizacion}
                            disabled={
                                !estaAutenticado ||
                                estadoAuto === "running" ||
                                ejecucionCompartida?.estadoAuto === "running" ||
                                Boolean(estadoVacanteBd?.bloqueada) ||
                                (disponibleAuto !== true && ejecucionCompartida?.estadoAuto !== "running")
                            }
                            title={
                                !estaAutenticado
                                    ? "Regístrate o inicia sesión para poder automatizar vacantes"
                                    : (estadoAuto === "running" || ejecucionCompartida?.estadoAuto === "running")
                                        ? "Esta vacante ya se está automatizando en segundo plano"
                                        : estadoVacanteBd?.bloqueada
                                            ? estadoVacanteBd.mensaje || "Vacante bloqueada para nuevos intentos"
                                            : disponibleAuto === false
                                                ? "No disponible por el momento (solo vacantes de TrabajosDiarios o Empléate Ya)"
                                                : faltaCedulaParaPlataforma
                                                    ? "Automatización disponible (te pedirá tu cédula antes de enviar)"
                                                    : "Automatizar postulación con IA"
                            }
                        >
                            {!estaAutenticado ? (
                                <FiLock size={13} />
                            ) : estadoVacanteBd?.postulada ? (
                                <FiCheck size={14} color="#10b981" />
                            ) : estadoVacanteBd?.bloqueada ? (
                                <FiSlash size={13} color="#ef4444" />
                            ) : (
                                (estadoAuto === "running" || ejecucionCompartida?.estadoAuto === "running") && <FiLoader size={14} className="vacantes-spin" />
                            )}
                            <span>
                                {!estaAutenticado
                                    ? "Inicia sesion para automatizar"
                                    : estadoVacanteBd?.postulada
                                        ? "Ya postulada"
                                        : estadoVacanteBd?.bloqueada
                                            ? estadoVacanteBd.imposible
                                                ? "No disponible"
                                                : "Postulación bloqueada"
                                            : (estadoAuto === "running" || ejecucionCompartida?.estadoAuto === "running")
                                                ? "Automatizando..."
                                                : disponibleAuto === false
                                                    ? "No disponible"
                                                    : disponibleAuto === null
                                                        ? "Verificando..."
                                                        : "Aplicar automatización"}
                            </span>
                        </button>
                        {estadoVacanteBd?.postulada && <button
                            type="button"
                            id="Vacantes-Manual-Button"
                            className="Vacantes-Apply-Btn btn-primary"
                            onClick={handleAplicarManual}
                        >
                            <text>Ver seguimiento</text>
                        </button>}
                    </div>

                    {pideDatosPerfil && (
                        <div className="Vacantes-Auto-Status status-error" style={{ marginTop: "8px" }}>
                            {mensajeAuto && (
                                <div className="Vacantes-Auto-Status-Header">
                                    <FiAlertCircle size={14} color="#ef4444" />
                                    <span>{mensajeAuto}</span>
                                </div>
                            )}
                            <form
                                onSubmit={handleGuardarDatosPerfil}
                                style={{
                                    display: "flex",
                                    flexWrap: "wrap",
                                    gap: "8px",
                                    alignItems: "center",
                                    marginTop: "6px",
                                    padding: "10px",
                                    borderRadius: "8px",
                                    backgroundColor: "var(--bg-tertiary)",
                                    border: "1px solid var(--border-color)"
                                }}
                            >
                                <select
                                    aria-label="Género"
                                    value={generoInput}
                                    onChange={(e) => setGeneroInput(e.target.value)}
                                    required
                                    style={{
                                        backgroundColor: "var(--bg-secondary)",
                                        color: "var(--text-primary)",
                                        border: "1px solid var(--border-color)",
                                        borderRadius: "8px",
                                        padding: "6px 10px",
                                        fontSize: "12.5px"
                                    }}
                                >
                                    <option value="">Género...</option>
                                    <option value="Masculino">Masculino</option>
                                    <option value="Femenino">Femenino</option>
                                </select>
                                <input
                                    aria-label="Fecha de nacimiento"
                                    type="date"
                                    min="1955-01-01"
                                    max="2010-12-31"
                                    value={fechaNacInput}
                                    onChange={(e) => setFechaNacInput(e.target.value)}
                                    required
                                    style={{
                                        backgroundColor: "var(--bg-secondary)",
                                        color: "var(--text-primary)",
                                        border: "1px solid var(--border-color)",
                                        borderRadius: "8px",
                                        padding: "6px 10px",
                                        fontSize: "12.5px"
                                    }}
                                />
                                {esEmpleateYa && (
                                    <>
                                        <select
                                            aria-label="Tipo de documento"
                                            value={tipoDocInput}
                                            onChange={(e) => setTipoDocInput(e.target.value)}
                                            required
                                            style={{
                                                backgroundColor: "var(--bg-secondary)",
                                                color: "var(--text-primary)",
                                                border: "1px solid var(--border-color)",
                                                borderRadius: "8px",
                                                padding: "6px 10px",
                                                fontSize: "12.5px"
                                            }}
                                        >
                                            <option value="Cédula">Cédula</option>
                                            <option value="Pasaporte">Pasaporte</option>
                                        </select>
                                        <input
                                            aria-label="Número de documento"
                                            type="text"
                                            placeholder={usuario?.tiene_numero_documento ? `Guardado (${usuario.numero_documento_mascara || "***"})` : "Número sin guiones"}
                                            maxLength={30}
                                            value={numeroDocInput}
                                            onChange={(e) => setNumeroDocInput(e.target.value.replace(/[\s-]+/g, ""))}
                                            required={!usuario?.tiene_numero_documento}
                                            style={{
                                                backgroundColor: "var(--bg-secondary)",
                                                color: "var(--text-primary)",
                                                border: "1px solid var(--border-color)",
                                                borderRadius: "8px",
                                                padding: "6px 10px",
                                                fontSize: "12.5px",
                                                minWidth: "155px"
                                            }}
                                        />
                                        <input
                                            aria-label="Nacionalidad"
                                            type="text"
                                            placeholder="Nacionalidad (ej. DOMINICANA)"
                                            maxLength={100}
                                            value={nacionalidadInput}
                                            onChange={(e) => setNacionalidadInput(e.target.value.toUpperCase())}
                                            required
                                            style={{
                                                backgroundColor: "var(--bg-secondary)",
                                                color: "var(--text-primary)",
                                                border: "1px solid var(--border-color)",
                                                borderRadius: "8px",
                                                padding: "6px 10px",
                                                fontSize: "12.5px",
                                                minWidth: "145px"
                                            }}
                                        />
                                    </>
                                )}
                                <button
                                    type="submit"
                                    className="Vacantes-Apply-Btn btn-primary"
                                    disabled={guardandoDatosPerfil}
                                    style={{ width: "auto", height: "32px", padding: "0 14px", fontSize: "12.5px" }}
                                >
                                    <FiCheck size={13} />
                                    <span>{guardandoDatosPerfil ? "Guardando..." : "Guardar y continuar"}</span>
                                </button>
                            </form>
                        </div>
                    )}

                    {estadoAuto !== "idle" && (
                        <div className={`Vacantes-Auto-Status ${estadoAuto === "done" ? "status-ok" : estadoAuto === "error" ? "status-error" : ""}`}>
                            <div className="Vacantes-Auto-Status-Header">
                                {estadoAuto === "running" && <FiLoader size={14} className="vacantes-spin" />}
                                {estadoAuto === "done" && <FiCheck size={14} color="#10b981" />}
                                {estadoAuto === "error" && <FiAlertCircle size={14} color="#ef4444" />}
                                <span>{mensajeAuto}</span>
                            </div>
                            {resultadoAuto?.cuentaInfo && (
                                <span style={{ color: "var(--accent-color)", fontSize: "12px", fontWeight: 500 }}>
                                    {resultadoAuto.cuentaInfo}
                                </span>
                            )}
                            {resultadoAuto?.cvUsado?.cv_nombre && (
                                <span style={{ color: "var(--text-secondary)", fontSize: "12px" }}>
                                    {resultadoAuto.cvUsado.cv_alternativo_seleccionado
                                        ? `CV afín elegido por IA: ${resultadoAuto.cvUsado.cv_nombre}`
                                        : `CV usado: ${resultadoAuto.cvUsado.cv_nombre}`}
                                </span>
                            )}
                            {resultadoAuto?.detalle && (
                                <span style={{ color: "var(--text-secondary)" }}>{resultadoAuto.detalle}</span>
                            )}
                            {noCumpleRequisitosInfo && (
                                <div
                                    id="Vacantes-Curriculum-Area-Notice"
                                    style={{
                                        marginTop: "6px",
                                        padding: "12px 14px",
                                        borderRadius: "10px",
                                        backgroundColor: "var(--bg-tertiary)",
                                        border: "1px solid var(--border-color)",
                                        display: "flex",
                                        flexDirection: "column",
                                        gap: "8px",
                                        transition: "all 0.2s ease",
                                    }}
                                >
                                    <div style={{ display: "flex", alignItems: "center", gap: "8px", color: "var(--text-primary)", fontSize: "13px", fontWeight: 600 }}>
                                        <IoDocumentTextOutline size={15} color="var(--accent-color)" />
                                        <span>Para esta vacante deberías crear un currículum sobre el área afín</span>
                                    </div>
                                    <span style={{ color: "var(--text-secondary)", fontSize: "12.5px", lineHeight: 1.45 }}>
                                        Si ya tienes un currículum creado para esta área, al volver a intentar la IA seleccionará automáticamente el CV más afín y actualizará tu perfil en {nombrePortalUi} para que puedas postular.
                                        {noCumpleRequisitosInfo.cvUsado?.cv_nombre
                                            ? ` (CV evaluado ahora: ${noCumpleRequisitosInfo.cvUsado.cv_nombre})`
                                            : ""}
                                    </span>
                                    {Array.isArray(noCumpleRequisitosInfo.requisitosFaltantes) && noCumpleRequisitosInfo.requisitosFaltantes.length > 0 && (
                                        <ul style={{ margin: "2px 0 0 18px", padding: 0, color: "var(--text-primary)", fontSize: "12px", lineHeight: 1.45 }}>
                                            {noCumpleRequisitosInfo.requisitosFaltantes.map((reqItem, idx) => (
                                                <li key={idx}>{reqItem}</li>
                                            ))}
                                        </ul>
                                    )}
                                    <div style={{ display: "flex", flexWrap: "wrap", gap: "8px", marginTop: "2px" }}>
                                        <button
                                            type="button"
                                            id="Vacantes-Open-Curriculum-Btn"
                                            className="Vacantes-Apply-Btn btn-primary"
                                            style={{ width: "auto", height: "32px", padding: "0 14px", fontSize: "12.5px" }}
                                            onClick={() => {
                                                window.dispatchEvent(new CustomEvent("autoempleo:open-section", { detail: { section: "curriculum" } }));
                                            }}
                                        >
                                            <IoDocumentTextOutline size={13} />
                                            <span>Crear / elegir currículum afín</span>
                                        </button>
                                        <button
                                            type="button"
                                            id="Vacantes-Retry-MultiCV-Btn"
                                            className="Vacantes-Apply-Btn btn-secondary"
                                            style={{
                                                width: "auto",
                                                height: "32px",
                                                padding: "0 14px",
                                                fontSize: "12.5px",
                                                backgroundColor: "var(--bg-secondary)",
                                                color: "var(--text-primary)",
                                                border: "1px solid var(--border-color)",
                                                borderRadius: "100px",
                                            }}
                                            onClick={() => ejecutarAplicacion(true)}
                                        >
                                            <FiRefreshCw size={13} />
                                            <span>Reintentar con IA y mis CVs</span>
                                        </button>
                                    </div>
                                </div>
                            )}
                            {estadoAuto === "done" &&
                                resultadoAuto &&
                                !resultadoAuto.enviado &&
                                !estadoVacanteBd?.bloqueada && (
                                    <div style={{ marginTop: "4px" }}>
                                        <button
                                            type="button"
                                            id="Vacantes-Confirm-Real-Button"
                                            className="Vacantes-Apply-Btn btn-primary"
                                            style={{ width: "auto", height: "32px", padding: "0 14px", fontSize: "12.5px" }}
                                            onClick={() => ejecutarAplicacion(true)}
                                        >
                                            <FiSend size={13} />
                                            <span>Confirmar envío real</span>
                                        </button>
                                    </div>
                                )}
                            {pideDatosPerfil && (
                                <form
                                    onSubmit={handleGuardarDatosPerfil}
                                    style={{
                                        display: "flex",
                                        flexWrap: "wrap",
                                        gap: "8px",
                                        alignItems: "center",
                                        marginTop: "6px",
                                        padding: "10px",
                                        borderRadius: "8px",
                                        backgroundColor: "var(--bg-tertiary)",
                                        border: "1px solid var(--border-color)"
                                    }}
                                >
                                    <select
                                        aria-label="Género"
                                        value={generoInput}
                                        onChange={(e) => setGeneroInput(e.target.value)}
                                        required
                                        style={{
                                            backgroundColor: "var(--bg-secondary)",
                                            color: "var(--text-primary)",
                                            border: "1px solid var(--border-color)",
                                            borderRadius: "8px",
                                            padding: "6px 10px",
                                            fontSize: "12.5px"
                                        }}
                                    >
                                        <option value="">Género...</option>
                                        <option value="Masculino">Masculino</option>
                                        <option value="Femenino">Femenino</option>
                                    </select>
                                    <input
                                        aria-label="Fecha de nacimiento"
                                        type="date"
                                        min="1955-01-01"
                                        max="2010-12-31"
                                        value={fechaNacInput}
                                        onChange={(e) => setFechaNacInput(e.target.value)}
                                        required
                                        style={{
                                            backgroundColor: "var(--bg-secondary)",
                                            color: "var(--text-primary)",
                                            border: "1px solid var(--border-color)",
                                            borderRadius: "8px",
                                            padding: "6px 10px",
                                            fontSize: "12.5px"
                                        }}
                                    />
                                    <button
                                        type="submit"
                                        className="Vacantes-Apply-Btn btn-primary"
                                        disabled={guardandoDatosPerfil}
                                        style={{ width: "auto", height: "32px", padding: "0 14px", fontSize: "12.5px" }}
                                    >
                                        <FiCheck size={13} />
                                        <span>{guardandoDatosPerfil ? "Guardando..." : "Guardar y continuar"}</span>
                                    </button>
                                </form>
                            )}
                            {(resultadoAuto?.url || resultadoAuto?.capturaUrl) && (
                                <div className="Vacantes-Auto-Links">
                                    {resultadoAuto.url && (
                                        <a href={resultadoAuto.url} target="_blank" rel="noopener noreferrer">
                                            <span>Abrir vacante</span>
                                            <FiExternalLink size={12} />
                                        </a>
                                    )}
                                    {resultadoAuto.capturaUrl && (
                                        <a href={resultadoAuto.capturaUrl} target="_blank" rel="noopener noreferrer">
                                            <span>
                                                {resultadoAuto.enviado
                                                    ? "Ver captura de confirmación"
                                                    : "Ver captura pre-envío"}
                                            </span>
                                            <FiExternalLink size={12} />
                                        </a>
                                    )}
                                </div>
                            )}
                        </div>
                    )}

                    {/* Grid de Detalles Simétrico: 2 Columnas balanceadas con micro-tarjetas */}
                    <div className="Vacantes-Detail-Grid">
                        <div className="Vacantes-Detail-Cell">
                            <span className="Vacantes-Detail-Label"><FaMoneyBill size={12} /> Sueldo</span>
                            <span className="Vacantes-Detail-Value" title={sueldoFormateado}>{sueldoFormateado}</span>
                        </div>
                        <div className="Vacantes-Detail-Cell">
                            <span className="Vacantes-Detail-Label"><IoIosBusiness size={13} /> Empresa</span>
                            <span className="Vacantes-Detail-Value" title={empresaFormateada}>{empresaFormateada}</span>
                        </div>
                        <div className="Vacantes-Detail-Cell">
                            <span className="Vacantes-Detail-Label"><IoTimeSharp size={13} /> Horario</span>
                            <span className="Vacantes-Detail-Value" title={horarioFormateado}>{horarioFormateado}</span>
                        </div>
                        <div className="Vacantes-Detail-Cell">
                            <span className="Vacantes-Detail-Label"><FaPhone size={12} /> Telefono/WS</span>
                            <span className="Vacantes-Detail-Value" title={telefonoFormateado}>{telefonoFormateado}</span>
                        </div>
                        <div className="Vacantes-Detail-Cell full-width">
                            <span className="Vacantes-Detail-Label"><FaMapMarkerAlt size={12} /> Ubicación</span>
                            <span
                                className="Vacantes-Detail-Value"
                                title={tieneUbicacionExacta ? ubicacionFormateada : "No se encontraron coordenadas del sitio"}
                            >
                                {tieneUbicacionExacta
                                    ? ubicacionFormateada
                                    : "No se encontraron coordenadas del sitio"}
                            </span>
                        </div>
                    </div>
                </div>
            </div>

            {/* Bloques Estructurados en Scroll Vertical: Descripción, Requisitos y Beneficios */}
            <div className="Vacantes-Bottom">
                <section className="Vacantes-Box Vacantes-Description-Box">
                    <h3 className="Vacantes-Section-Title">
                        <IoDocumentTextOutline size={16} className="Vacantes-Section-Icon" />
                        <span>Descripción del Puesto</span>
                    </h3>
                    <p className="Vacantes-Text">
                        {Descripcion || "No se ha proporcionado una descripción detallada para esta vacante. Consulta directamente con el empleador al postularte."}
                    </p>
                </section>

                <section className="Vacantes-Box Vacantes-Requirements-Box">
                    <h3 className="Vacantes-Section-Title">
                        <IoListOutline size={16} className="Vacantes-Section-Icon" />
                        <span>Requisitos del Puesto</span>
                    </h3>
                    <ul className="Vacantes-Requirements-List">
                        {requisitosLista.map((r, i) => (
                            <li key={i} className="Vacantes-Requirement-Item">
                                <span>{r}</span>
                            </li>
                        ))}
                    </ul>
                </section>

                <section className="Vacantes-Box Vacantes-Benefits-Box">
                    <h3 className="Vacantes-Section-Title">
                        <IoSparklesOutline size={16} className="Vacantes-Section-Icon" />
                        <span>Beneficios</span>
                    </h3>
                    {beneficiosLista.length > 0 ? (
                        <ul className="Vacantes-Benefits-List">
                            {beneficiosLista.map((b, i) => (
                                <li key={i} className="Vacantes-Benefit-Item">
                                    <span>{b}</span>
                                </li>
                            ))}
                        </ul>
                    ) : (
                        <ul className="Vacantes-Benefits-List">
                            <li className="Vacantes-Benefit-Item">
                                <span>Beneficios de ley (Seguro Familiar de Salud y AFP)</span>
                            </li>
                            <li className="Vacantes-Benefit-Item">
                                <span>Salario de navidad (Regalía pascual)</span>
                            </li>
                            <li className="Vacantes-Benefit-Item">
                                <span>Vacaciones laborales remuneradas</span>
                            </li>
                        </ul>
                    )}
                </section>
            </div>
        </div>
    );
}