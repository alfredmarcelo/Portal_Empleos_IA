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
import { FiLoader, FiCheck, FiLock, FiSlash } from "react-icons/fi";
import { resolverVacanteJson } from "./chatTransport";
import { useAuth } from "./AuthContext";
import {
    obtenerClavesVacanteLocal,
    buscarEstadoLocalVacante,
    guardarEstadoLocalVacante,
    asegurarEstadosUsuarioCargados,
    registrarDisponibilidadAuto,
    esPlataformaConCedula,
    usuarioTieneDocumento,
    obtenerEstadoNoExisteVacante,
    obtenerEstadoEjecucionAuto,
    guardarEstadoEjecucionAuto,
    sincronizarTrabajosActivosUsuario,
    useVacantesEstadoSync,
} from "./vacantesEstadoCache";
import {
    ejecutarAutomatizacionVacante,
    interrumpirAutomatizacionVacante,
} from "./autoApplyRunner";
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
    const [estadoAuto, setEstadoAuto] = useState("idle"); // "idle" | "running" | "done" | "error" | "cancelled"
    const [disponibleAuto, setDisponibleAuto] = useState(null); // null (verificando) | true | false
    const [estadoVacanteBd, setEstadoVacanteBd] = useState(null);
    const { usuario, setUsuario, refrescarUsuario, estaAutenticado, irARegistro } = useAuth();
    const usuarioId = usuario?.usuario_id || "";
    const syncVersion = useVacantesEstadoSync(usuarioId);
    const usuarioRef = useRef(usuario);
    usuarioRef.current = usuario;
    const containerRef = useRef(null);

    const payloadVacante = ofertaSeleccionada?.payload || {};
    const idOferta = String(payloadVacante.id_oferta_portal || payloadVacante.id_oferta || ofertaSeleccionada?.id || "");
    const urlOferta = payloadVacante.url_oferta || payloadVacante.URL || payloadVacante.url || "";
    const urlPostular = payloadVacante.url_postular || "";
    const portalVacante = payloadVacante.portal || ofertaSeleccionada?.portal || payloadVacante.nombre_portal || "";
    const infoVacActual = { idOferta, urlOferta, urlPostular, puesto: Puesto, empresa: empresaNombre, portal: portalVacante };
    const claveVacanteActual = obtenerClavesVacanteLocal(infoVacActual)[0];
    const claveVacanteActivaRef = useRef(claveVacanteActual);
    claveVacanteActivaRef.current = claveVacanteActual;
    const ejecucionCompartida = obtenerEstadoEjecucionAuto(usuarioId, infoVacActual, syncVersion);
    const estadoBdSync = buscarEstadoLocalVacante(usuario, infoVacActual, syncVersion);
    const esEmpleateYa = esPlataformaConCedula(ofertaSeleccionada);
    const esChiripas = /chiripas\.com|chiripas/i.test(`${urlOferta} ${urlPostular} ${portalVacante}`);
    const esComputrabajo = /computrabajo\.com|computrabajo/i.test(`${urlOferta} ${urlPostular} ${portalVacante}`);
    const esAldaba = /aldaba\.com|aldaba/i.test(`${urlOferta} ${urlPostular} ${portalVacante}`);
    const esTuEmpleoRD = /tuempleord\.do|tu\s*empleo\s*rd|tuempleord/i.test(`${urlOferta} ${urlPostular} ${portalVacante}`);
    const portalKey = esEmpleateYa ? "empleateya" : esChiripas ? "chiripas" : esComputrabajo ? "computrabajo" : esAldaba ? "aldaba" : esTuEmpleoRD ? "tuempleord" : "trabajosdiarios";
    const tieneDocumentoUsuario = usuarioTieneDocumento(usuario);
    const faltaCedulaParaPlataforma = Boolean(estaAutenticado && esEmpleateYa && !tieneDocumentoUsuario);
    const estadoNoExisteSync = !estadoVacanteBd?.postulada
        ? obtenerEstadoNoExisteVacante(usuario, ofertaSeleccionada, syncVersion)
        : null;
    const esVacanteNoExiste = Boolean(
        !estadoVacanteBd?.postulada &&
        (estadoVacanteBd?.no_existe || estadoVacanteBd?.motivo_codigo === "no_existe" || estadoNoExisteSync)
    );
    const motivoNoExiste =
        estadoVacanteBd?.mensaje ||
        estadoNoExisteSync?.mensaje ||
        payloadVacante?.motivo_no_existe ||
        "Esta vacante ya no existe, cerró o expiró en su portal de origen.";

    // Si una verificación en segundo plano marca esta vacante como inexistente mientras está abierta, reflejar bloqueo al instante
    useEffect(() => {
        if (estadoNoExisteSync && !estadoVacanteBd?.postulada && !estadoVacanteBd?.no_existe) {
            setEstadoVacanteBd(estadoNoExisteSync);
            setDisponibleAuto(false);
            setEstadoAuto("error");
        }
    }, [claveVacanteActual, estadoNoExisteSync, estadoVacanteBd?.postulada, estadoVacanteBd?.no_existe]);

    // Reflejar bloqueos o postulaciones completadas desde Chat IA u otras pestañas
    useEffect(() => {
        if (!estadoBdSync) return;
        if (estadoBdSync.bloqueada && !estadoVacanteBd?.bloqueada) {
            setEstadoVacanteBd(estadoBdSync);
            setDisponibleAuto(false);
            cacheDisponibilidadAuto.set(`${usuarioId || "anon"}|${idOferta}|${urlOferta}|${Puesto}|${empresaNombre}`, {
                disponible: false,
                estadoUsuario: estadoBdSync,
            });
        } else if (!estadoVacanteBd) {
            setEstadoVacanteBd(estadoBdSync);
        }
    }, [claveVacanteActual, estadoBdSync?.bloqueada, estadoBdSync?.postulada, estadoBdSync?.no_existe, estadoVacanteBd, usuarioId, idOferta, urlOferta, Puesto, empresaNombre]);

    // Sincronizar en tiempo real cualquier avance/cierre del trabajo en segundo plano para la vacante visible
    useEffect(() => {
        if (!ejecucionCompartida) {
            setEstadoAuto("idle");
            return;
        }
        setEstadoAuto(ejecucionCompartida.estadoAuto || "idle");
        if (ejecucionCompartida.estadoAuto === "running") {
            setDisponibleAuto(true);
        }
    }, [claveVacanteActual, ejecucionCompartida?.updatedAt, ejecucionCompartida?.estadoAuto]);

    useEffect(() => {
        let activo = true;
        if (containerRef.current) {
            containerRef.current.scrollTop = 0;
        }
        const infoVac = { idOferta, urlOferta, urlPostular, puesto: Puesto, empresa: empresaNombre, portal: portalVacante };
        const uidInicial = usuarioRef.current?.usuario_id || usuarioId;
        const ejecGuardada = obtenerEstadoEjecucionAuto(uidInicial, infoVac);
        setEstadoAuto(ejecGuardada?.estadoAuto || "idle");
        if (ejecGuardada?.estadoAuto === "running") {
            setDisponibleAuto(true);
            return () => {
                activo = false;
            };
        }
        setEstadoVacanteBd(null);

        const aplicarEstadoBloqueo = (estLocal) => {
            setEstadoVacanteBd(estLocal || null);
            if (estLocal?.bloqueada) {
                setDisponibleAuto(false);
                setEstadoAuto(estLocal.postulada ? "done" : "error");
                return true;
            }
            return false;
        };

        const noExisteInicial = obtenerEstadoNoExisteVacante(usuarioRef.current, ofertaSeleccionada);
        if (noExisteInicial) {
            aplicarEstadoBloqueo(noExisteInicial);
            return () => {
                activo = false;
            };
        }

        if (!estaAutenticado) {
            setDisponibleAuto(null);
            return () => {
                activo = false;
            };
        }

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
        if (esVacanteNoExiste) {
            guardarEstadoEjecucionAuto(usuarioId, infoVacActual, {
                origen: "panel",
                ofertaObj: ofertaSeleccionada,
                estadoAuto: "error",
                jobId: "",
                mensajeAuto: motivoNoExiste,
            });
            return;
        }
        if (estadoVacanteBd?.postulada) {
            guardarEstadoEjecucionAuto(usuarioId, infoVacActual, {
                origen: "panel",
                ofertaObj: ofertaSeleccionada,
                estadoAuto: "done",
                jobId: "",
                mensajeAuto: estadoVacanteBd.mensaje || "Ya te postulaste con éxito a esta vacante.",
            });
            return;
        }
        const directo = urlOferta || urlPostular;
        if (directo) {
            window.open(directo, "_blank", "noopener,noreferrer");
            return;
        }
        if (estadoVacanteBd?.bloqueada) {
            guardarEstadoEjecucionAuto(usuarioId, infoVacActual, {
                origen: "panel",
                ofertaObj: ofertaSeleccionada,
                estadoAuto: "error",
                jobId: "",
                mensajeAuto: estadoVacanteBd.mensaje || "Esta vacante se encuentra bloqueada y no permite más solicitudes.",
            });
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
                guardarEstadoEjecucionAuto(usuarioId, infoVacActual, {
                    origen: "panel",
                    ofertaObj: ofertaSeleccionada,
                    estadoAuto: "error",
                    jobId: "",
                    mensajeAuto: "Esta vacante no tiene enlace asociado en el catálogo.",
                });
            }
        } catch (err) {
            guardarEstadoEjecucionAuto(usuarioId, infoVacActual, {
                origen: "panel",
                ofertaObj: ofertaSeleccionada,
                estadoAuto: "error",
                jobId: "",
                mensajeAuto: err?.message || "No se pudo resolver el enlace de la vacante.",
            });
        }
    };

    const estaAutomatizando =
        estadoAuto === "running" || ejecucionCompartida?.estadoAuto === "running";

    const handleAplicarAutomatizacion = () => {
        if (!estaAutenticado) {
            irARegistro();
            return;
        }
        const uidActual = usuarioRef.current?.usuario_id || usuarioId;
        const claveDisparo = obtenerClavesVacanteLocal(infoVacActual)[0];
        if (
            estaAutomatizando ||
            obtenerEstadoEjecucionAuto(uidActual, infoVacActual)?.estadoAuto === "running"
        ) {
            setEstadoAuto("cancelled");
            interrumpirAutomatizacionVacante({
                infoVac: infoVacActual,
                usuario: usuarioRef.current,
                ejecAct: ejecucionCompartida,
            });
            return;
        }
        setEstadoAuto("running");
        ejecutarAutomatizacionVacante({
            infoVac: infoVacActual,
            ofertaObj: ofertaSeleccionada,
            usuario: usuarioRef.current,
            setUsuario,
            refrescarUsuario,
            cvSeleccionado,
            enviarReal: true,
            disponibleAuto,
            onBloqueoLocal: (estBloq) => {
                cacheDisponibilidadAuto.set(`${uidActual || "anon"}|${idOferta}|${urlOferta}|${Puesto}|${empresaNombre}`, {
                    disponible: false,
                    estadoUsuario: estBloq,
                });
                if (claveVacanteActivaRef.current === claveDisparo) {
                    setEstadoVacanteBd(estBloq);
                    setDisponibleAuto(false);
                }
            },
        });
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
                        <div className="Vacantes-Header-Tags">
                            {esVacanteNoExiste && (
                                <span className="Vacantes-Tag is-expired" title={motivoNoExiste}>
                                    <FiLock size={11} />
                                    <span>Ya no existe</span>
                                </span>
                            )}
                            <span className="Vacantes-Tag">{Modalidad || "No especifica"}</span>
                        </div>
                    </div>

                    <div id="Vacantes-Apply-Container">
                        {estadoVacanteBd?.postulada ? <div></div> : <button
                            type="button"
                            id="Vacantes-Apply-Button"
                            className={`Vacantes-Apply-Btn ${esVacanteNoExiste ? "btn-blocked" : "btn-primary"}`}
                            onClick={handleAplicarManual}
                            disabled={Boolean(estadoVacanteBd?.postulada || esVacanteNoExiste)}
                            title={
                                esVacanteNoExiste
                                    ? motivoNoExiste
                                    : estadoVacanteBd?.postulada
                                        ? "Ya te postulaste a esta vacante"
                                        : "Abrir vacante"
                            }
                        >
                            {esVacanteNoExiste ? <FiLock size={14} /> : estadoVacanteBd?.postulada && <FiCheck size={14} />}
                            <span>
                                {esVacanteNoExiste
                                    ? "Vacante no disponible"
                                    : estadoVacanteBd?.postulada
                                        ? "Ya postulada"
                                        : "Aplicar"}
                            </span>
                        </button>}
                        <button
                            type="button"
                            id="Vacantes-AutoApply-Button"
                            className={`Vacantes-Apply-Btn ${esVacanteNoExiste ? "btn-blocked" : estaAutomatizando ? "btn-cancelling" : "btn-secondary"}`}
                            onClick={handleAplicarAutomatizacion}
                            disabled={
                                esVacanteNoExiste ||
                                !estaAutenticado ||
                                Boolean(estadoVacanteBd?.bloqueada) ||
                                (!estaAutomatizando && disponibleAuto !== true)
                            }
                            title={
                                esVacanteNoExiste
                                    ? motivoNoExiste
                                    : !estaAutenticado
                                        ? "Regístrate o inicia sesión para poder automatizar vacantes"
                                        : estaAutomatizando
                                            ? "Pulsa de nuevo para interrumpir la automatización en curso"
                                            : estadoVacanteBd?.bloqueada
                                                ? estadoVacanteBd.mensaje || "Vacante bloqueada para nuevos intentos"
                                                : disponibleAuto === false
                                                    ? "No disponible por el momento (solo vacantes de TrabajosDiarios, Empléate Ya, Chiripas, Computrabajo, Aldaba o Tu Empleo RD)"
                                                    : faltaCedulaParaPlataforma
                                                        ? "Automatización disponible (te pedirá tu cédula antes de enviar)"
                                                        : "Automatizar postulación con IA"
                            }
                        >
                            {esVacanteNoExiste ? (
                                <FiLock size={13} color="#ef4444" />
                            ) : !estaAutenticado ? (
                                <FiLock size={13} />
                            ) : estadoVacanteBd?.postulada ? (
                                <FiCheck size={14} color="#10b981" />
                            ) : estadoVacanteBd?.bloqueada ? (
                                <FiSlash size={13} color="#ef4444" />
                            ) : estaAutomatizando ? (
                                <FiLoader size={14} className="vacantes-spin" />
                            ) : null}
                            <span>
                                {esVacanteNoExiste
                                    ? "Bloqueada (no existe)"
                                    : !estaAutenticado
                                        ? "Inicia sesion para automatizar"
                                        : estadoVacanteBd?.postulada
                                            ? "Ya postulada"
                                            : estadoVacanteBd?.bloqueada
                                                ? estadoVacanteBd.imposible
                                                    ? "No disponible"
                                                    : "Postulación bloqueada"
                                                : estaAutomatizando
                                                    ? (
                                                        <span className="vacantes-btn-running-content">
                                                            <span>Automatizando</span>
                                                            <span className="vacantes-load-dots" aria-hidden="true">
                                                                <span />
                                                                <span />
                                                                <span />
                                                            </span>
                                                        </span>
                                                    )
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
                            <span>Ver seguimiento</span>
                        </button>}
                    </div>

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