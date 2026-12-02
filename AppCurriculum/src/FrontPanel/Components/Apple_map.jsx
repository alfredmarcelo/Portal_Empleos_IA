import 'leaflet/dist/leaflet.css';
import { useEffect, useState } from 'react';
import './Styles/Apple_map.css';
import { FaWalking, FaCar, FaMotorcycle } from "react-icons/fa";
import { IoLocationOutline } from "react-icons/io5";
import Calcular_distancia_metro from './Calcular_distancia_metro';
import Mapa from './Mapa';
import {
    resolverCoordenadasVacante,
    useUbicacionUsuario,
    obtenerRutaTransporte,
    TIPOS_RUTA,
} from './Coordenadas_vacantes';

export default function Apple_map({ ofertaSeleccionada }) {
    const [ruta, setRuta] = useState([]);
    const [minutos, setMinutos] = useState(0);
    const [distancia, setDistancia] = useState(0);
    const [tiporuta, setTiporuta] = useState(TIPOS_RUTA.AUTO);

    const position = useUbicacionUsuario();
    const [destino, setDestino] = useState(() => resolverCoordenadasVacante(ofertaSeleccionada?.payload));

    // Actualizar destino cuando cambie la oferta seleccionada
    useEffect(() => {
        if (ofertaSeleccionada?.payload) {
            setDestino(resolverCoordenadasVacante(ofertaSeleccionada.payload));
        } else {
            setDestino(null);
        }
    }, [ofertaSeleccionada]);

    // Recalcular la ruta usando el mismo motor que el mini mapa
    useEffect(() => {
        let activo = true;
        if (!destino?.lat || !destino?.lng || !position?.lat || !position?.lng) {
            setRuta([]);
            setMinutos(0);
            setDistancia(0);
            return;
        }

        obtenerRutaTransporte(position, destino, tiporuta).then((res) => {
            if (!activo) return;
            if (res.ok) {
                setMinutos(res.minutos);
                setDistancia(res.distancia);
                setRuta(res.ruta);
            } else {
                setRuta([]);
                setMinutos(0);
                setDistancia(0);
            }
        });

        return () => {
            activo = false;
        };
    }, [tiporuta, position?.lat, position?.lng, destino?.lat, destino?.lng]);

    const tieneUbicacionExacta = Boolean(destino?.lat && destino?.lng);

    return (
        <div id="Job-Search-Frame2">
            <div id="Map-Container">
                {tieneUbicacionExacta ? (
                    <>
                        <Mapa
                            ruta={ruta}
                            destino={destino}
                            position={position}
                            puesto={ofertaSeleccionada?.payload?.Puesto}
                            parametros={true}
                        />
                        <div id="Buttons-Container">
                            <div
                                id='Button'
                                onClick={() => setTiporuta(TIPOS_RUTA.PIE)}
                                style={{ backgroundColor: tiporuta === TIPOS_RUTA.PIE ? 'grey' : 'var(--job-frame-bg)', borderTopLeftRadius: 10 }}
                                title="Ruta a pie"
                            >
                                <FaWalking size={18} />
                            </div>
                            <div
                                id='Button'
                                onClick={() => setTiporuta(TIPOS_RUTA.AUTO)}
                                style={{ backgroundColor: tiporuta === TIPOS_RUTA.AUTO ? 'grey' : 'var(--job-frame-bg)' }}
                                title="Ruta en vehículo"
                            >
                                <FaCar size={18} />
                            </div>
                            <div
                                id='Button'
                                onClick={() => setTiporuta(TIPOS_RUTA.MOTOCICLETA)}
                                style={{ backgroundColor: tiporuta === TIPOS_RUTA.MOTOCICLETA ? 'grey' : 'var(--job-frame-bg)', borderTopRightRadius: 10 }}
                                title="Ruta en motocicleta"
                            >
                                <FaMotorcycle size={18} />
                            </div>
                        </div>
                    </>
                ) : (
                    <div className="Mapa-Sin-Ubicacion">
                        <div className="Mapa-Sin-Ubicacion-Icon-Wrap">
                            <IoLocationOutline size={36} />
                        </div>
                        <h4 className="Mapa-Sin-Ubicacion-Titulo">No se encontraron coordenadas del sitio</h4>
                        <p className="Mapa-Sin-Ubicacion-Texto">
                            La empresa no especificó una dirección física exacta y no se encontraron coordenadas del negocio.
                        </p>
                        <span className="Mapa-Sin-Ubicacion-Badge">Sin coordenadas</span>
                    </div>
                )}
            </div>
            <div id="Info-Container">
                <div className="Info-Box">
                    <p>Tiempo Estimado</p>
                    <h3>{tieneUbicacionExacta && minutos > 0 ? `${minutos} min` : "No disponible"}</h3>
                </div>
                <div className="Info-Box">
                    <p>Distancia</p>
                    <h3>{tieneUbicacionExacta && distancia > 0 ? `${distancia} km` : "No disponible"}</h3>
                </div>
                <div className="Info-Box">
                    <p>Metro cercano</p>
                    <h3>
                        {tieneUbicacionExacta && destino
                            ? (Calcular_distancia_metro(destino)?.replaceAll('_', ' ') || "No disponible")
                            : "No disponible"}
                    </h3>
                </div>
            </div>
        </div>
    );
}
