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
import { FiLoader, FiCheck, FiExternalLink, FiAlertCircle, FiLock } from "react-icons/fi";
import { postAplicarAutomatizacion, resolverVacanteJson } from "./chatTransport";
import { useAuth } from "./AuthContext";
import {
    normalizarSueldo,
    normalizarEmpresa,
    normalizarUbicacion,
    normalizarHorario,
    normalizarTelefono
} from './Components/normalizadorFormatos';

const cacheDisponibilidadAuto = new Map();

export default function Vacantes_screen({ ofertaSeleccionada }) {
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
    const [disponibleAuto, setDisponibleAuto] = useState(null); // null (verificando) | true | false
    const { estaAutenticado, irARegistro } = useAuth();
    const containerRef = useRef(null);

    const payloadVacante = ofertaSeleccionada?.payload || {};
    const idOferta = String(payloadVacante.id_oferta || ofertaSeleccionada?.id || "");
    const urlOferta = payloadVacante.url_oferta || payloadVacante.URL || payloadVacante.url || "";
    const urlPostular = payloadVacante.url_postular || "";

    useEffect(() => {
        let activo = true;
        if (containerRef.current) {
            containerRef.current.scrollTop = 0;
        }
        setEstadoAuto("idle");
        setMensajeAuto("");
        setResultadoAuto(null);

        if (!estaAutenticado) {
            setDisponibleAuto(null);
            return () => {
                activo = false;
            };
        }

        // Si el backend ya precalculó la disponibilidad desde el índice en memoria, no hacer petición extra
        if (typeof payloadVacante.disponible_automatizacion === "boolean") {
            setDisponibleAuto(payloadVacante.disponible_automatizacion);
            return () => {
                activo = false;
            };
        }

        // Vacantes de demostración sin URL externa tampoco requieren petición HTTP
        if (!urlOferta && !urlPostular) {
            setDisponibleAuto(false);
            return () => {
                activo = false;
            };
        }

        const cacheKey = `${idOferta}|${urlOferta}|${Puesto}|${empresaNombre}`;
        if (cacheDisponibilidadAuto.has(cacheKey)) {
            setDisponibleAuto(cacheDisponibilidadAuto.get(cacheKey));
            return () => {
                activo = false;
            };
        }

        setDisponibleAuto(null);
        resolverVacanteJson({
            id_oferta: idOferta || undefined,
            url_oferta: urlOferta || undefined,
            url_postular: urlPostular || undefined,
            puesto: Puesto,
            empresa: empresaNombre
        })
            .then((res) => {
                const ok = Boolean(res?.encontrada_en_json && res?.disponible_automatizacion);
                cacheDisponibilidadAuto.set(cacheKey, ok);
                if (!activo) return;
                setDisponibleAuto(ok);
            })
            .catch(() => {
                if (!activo) return;
                setDisponibleAuto(false);
            });

        return () => {
            activo = false;
        };
    }, [estaAutenticado, ofertaSeleccionada, idOferta, urlOferta, urlPostular, Puesto, empresaNombre, payloadVacante.disponible_automatizacion]);

    const handleAplicarManual = async () => {
        const directo = urlOferta || urlPostular;
        if (directo) {
            window.open(directo, "_blank", "noopener,noreferrer");
            return;
        }
        try {
            const res = await resolverVacanteJson({
                id_oferta: idOferta,
                puesto: Puesto,
                empresa: empresaNombre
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

    const handleAplicarAutomatizacion = async () => {
        if (!estaAutenticado) {
            irARegistro();
            return;
        }
        if (estadoAuto === "running" || disponibleAuto !== true) return;
        setEstadoAuto("running");
        setMensajeAuto("Redirigiendo desde vacantes_trabajosdiarios.json a Pruebas_aplicar_vacantes.py...");
        setResultadoAuto(null);

        try {
            const res = await postAplicarAutomatizacion(
                {
                    id_oferta: idOferta || undefined,
                    url_oferta: urlOferta || undefined,
                    url_postular: urlPostular || undefined,
                    puesto: Puesto,
                    empresa: empresaNombre,
                    enviar: false,
                    test_campos_extra: false,
                    headless: true
                },
                (statusMsg) => setMensajeAuto(statusMsg)
            );

            if (res?.ok && res?.resultado) {
                const post = res.resultado.resultado_postulacion || {};
                const base = res.usedBase || "";
                const capturas = (res.resultado.capturas_web || []).map((c) => ({
                    ...c,
                    fullUrl: `${base}${c.url}`
                }));
                setEstadoAuto("done");
                setResultadoAuto({
                    url: res.url_objetivo || post.vacante_url || urlOferta,
                    enviado: Boolean(post.enviado),
                    modo: post.modo || "",
                    detalle: post.motivo_pausa || (post.enviado ? "Postulación enviada correctamente." : "Vista previa lista antes del envío."),
                    capturaUrl: capturas[capturas.length - 1]?.fullUrl || ""
                });
                setMensajeAuto(
                    post.enviado
                        ? `Postulación enviada para "${post.titulo || Puesto}".`
                        : `Prueba lista (pre-envío) en "${post.titulo || Puesto}".`
                );
            } else {
                setEstadoAuto("error");
                setMensajeAuto(res?.error || "La automatización no pudo completar la previsualización.");
            }
        } catch (err) {
            setEstadoAuto("error");
            setMensajeAuto(err?.message || "Error al ejecutar la automatización.");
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
                        <button
                            type="button"
                            id="Vacantes-Apply-Button"
                            className="Vacantes-Apply-Btn btn-primary"
                            onClick={handleAplicarManual}
                        >
                            <span>Aplicar</span>
                        </button>
                        <button
                            type="button"
                            id="Vacantes-AutoApply-Button"
                            className="Vacantes-Apply-Btn btn-secondary"
                            onClick={handleAplicarAutomatizacion}
                            disabled={!estaAutenticado || estadoAuto === "running" || disponibleAuto !== true}
                            title={
                                !estaAutenticado
                                    ? "Regístrate o inicia sesión para poder automatizar vacantes"
                                    : disponibleAuto === false
                                        ? "No disponible por el momento (solo vacantes de TrabajosDiarios)"
                                        : "Automatizar postulación con IA"
                            }
                        >
                            {!estaAutenticado ? (
                                <FiLock size={13} />
                            ) : (
                                estadoAuto === "running" && <FiLoader size={14} className="vacantes-spin" />
                            )}
                            <span>
                                {!estaAutenticado
                                    ? "Inicia sesion para automatizar"
                                    : estadoAuto === "running"
                                        ? "Automatizando..."
                                        : disponibleAuto === false
                                            ? "No disponible"
                                            : disponibleAuto === null
                                                ? "Verificando..."
                                                : "Aplicar automatización"}
                            </span>
                        </button>
                    </div>

                    {estadoAuto !== "idle" && (
                        <div className={`Vacantes-Auto-Status ${estadoAuto === "done" ? "status-ok" : estadoAuto === "error" ? "status-error" : ""}`}>
                            <div className="Vacantes-Auto-Status-Header">
                                {estadoAuto === "running" && <FiLoader size={14} className="vacantes-spin" />}
                                {estadoAuto === "done" && <FiCheck size={14} color="#10b981" />}
                                {estadoAuto === "error" && <FiAlertCircle size={14} color="#ef4444" />}
                                <span>{mensajeAuto}</span>
                            </div>
                            {resultadoAuto?.detalle && (
                                <span style={{ color: "var(--text-secondary)" }}>{resultadoAuto.detalle}</span>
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
                                            <span>Ver captura pre-envío</span>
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
                            <span className="Vacantes-Detail-Label">Sueldo</span>
                            <span className="Vacantes-Detail-Value" title={sueldoFormateado}>{sueldoFormateado}</span>
                        </div>
                        <div className="Vacantes-Detail-Cell">
                            <span className="Vacantes-Detail-Label">Empresa</span>
                            <span className="Vacantes-Detail-Value" title={empresaFormateada}>{empresaFormateada}</span>
                        </div>
                        <div className="Vacantes-Detail-Cell">
                            <span className="Vacantes-Detail-Label">Horario</span>
                            <span className="Vacantes-Detail-Value" title={horarioFormateado}>{horarioFormateado}</span>
                        </div>
                        <div className="Vacantes-Detail-Cell">
                            <span className="Vacantes-Detail-Label">Telefono/WS</span>
                            <span className="Vacantes-Detail-Value" title={telefonoFormateado}>{telefonoFormateado}</span>
                        </div>
                        <div className="Vacantes-Detail-Cell full-width">
                            <span className="Vacantes-Detail-Label">Ubicación</span>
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