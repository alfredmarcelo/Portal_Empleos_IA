import 'leaflet/dist/leaflet.css';
import { useEffect, useState } from 'react';
import './Styles/Apple_map.css';
import { FaWalking, FaCar, FaMotorcycle } from "react-icons/fa";
import Calcular_distancia_metro from './Calcular_distancia_metro';
import Mapa from './Mapa';
import { resolverCoordenadasVacante } from './Coordenadas_vacantes';

const TIPOSRUTA = {
    PIE: 'walking',
    AUTO: 'driving',
    MOTOCICLETA: 'cycling'
};

export default function Apple_map({ ofertaSeleccionada }) {
    const [ruta, setRuta] = useState([]);
    const [minutos, setMinutos] = useState(0);
    const [distancia, setDistancia] = useState(0);
    const [tiporuta, setTiporuta] = useState(TIPOSRUTA.AUTO);

    // Coordenadas iniciales por defecto en Santo Domingo para que funcione de inmediato
    const [position, setPosition] = useState({
        lat: 18.4720,
        lng: -69.9330
    });
    const [destino, setDestino] = useState(() => resolverCoordenadasVacante(ofertaSeleccionada?.payload));

    // Obtener ubicación GPS real si está disponible
    useEffect(() => {
        if (navigator.geolocation) {
            navigator.geolocation.getCurrentPosition(
                (pos) => {
                    const lat = pos?.coords?.latitude;
                    const lng = pos?.coords?.longitude;
                    if (lat && lng) {
                        setPosition({ lat, lng });
                    }
                },
                (err) => {
                    console.log("Ubicación por defecto activa en Santo Domingo:", err.message);
                },
                { timeout: 6000 }
            );
        }
    }, []);

    // Actualizar destino cuando cambie la oferta seleccionada
    useEffect(() => {
        if (ofertaSeleccionada?.payload) {
            const coords = resolverCoordenadasVacante(ofertaSeleccionada.payload);
            setDestino(coords);
        }
    }, [ofertaSeleccionada]);

    // Función 1: Calcula la ruta en vehículo (carro / auto)
    async function obtenerVehiculo() {
        try {
            if (!position.lat || !position.lng || !destino?.lat || !destino?.lng) return [];

            const carUrl = `https://routing.openstreetmap.de/routed-car/route/v1/driving/${position.lng},${position.lat};${destino.lng},${destino.lat}?overview=full&geometries=geojson`;
            const fallbackUrl = `https://router.project-osrm.org/route/v1/driving/${position.lng},${position.lat};${destino.lng},${destino.lat}?overview=full&geometries=geojson`;

            let res;
            let data;
            try {
                res = await fetch(carUrl);
                data = await res.json();
                if (!data?.routes?.[0]) throw new Error("No hay ruta en carUrl");
            } catch {
                res = await fetch(fallbackUrl);
                data = await res.json();
            }

            if (data?.routes?.[0]) {
                const r = data.routes[0];
                const min = Math.round(r.duration / 60);
                const dist = (r.distance / 1000).toFixed(1);

                setMinutos(min);
                setDistancia(dist);

                const coords = r.geometry.coordinates.map(c => [c[1], c[0]]);
                setRuta(coords);
                return coords;
            }
            return [];
        } catch (e) {
            console.warn("No se pudo calcular la ruta en vehículo:", e);
            return [];
        }
    }

    // Función 2: Calcula la ruta a pie (caminando)
    async function obtenerRutaAPie() {
        try {
            if (!position.lat || !position.lng || !destino?.lat || !destino?.lng) return [];

            const footUrl = `https://routing.openstreetmap.de/routed-foot/route/v1/driving/${position.lng},${position.lat};${destino.lng},${destino.lat}?overview=full&geometries=geojson`;
            const fallbackUrl = `https://router.project-osrm.org/route/v1/driving/${position.lng},${position.lat};${destino.lng},${destino.lat}?overview=full&geometries=geojson`;

            let res;
            let data;
            let esPeatonal = false;
            try {
                res = await fetch(footUrl);
                data = await res.json();
                if (data?.routes?.[0]) {
                    esPeatonal = true;
                } else {
                    throw new Error("No hay ruta peatonal");
                }
            } catch {
                res = await fetch(fallbackUrl);
                data = await res.json();
            }

            if (data?.routes?.[0]) {
                const r = data.routes[0];
                const dist = (r.distance / 1000).toFixed(1);

                // Si se obtuvo del motor peatonal usa su duración; si fue fallback calcula tiempo humano a ~4.8 km/h
                const min = esPeatonal
                    ? Math.round(r.duration / 60)
                    : Math.round((r.distance / 1000 / 4.8) * 60);

                setMinutos(min);
                setDistancia(dist);

                const coords = r.geometry.coordinates.map(c => [c[1], c[0]]);
                setRuta(coords);
                return coords;
            }
            return [];
        } catch (e) {
            console.warn("No se pudo calcular la ruta a pie:", e);
            return [];
        }
    }

    // Función 3: Calcula la ruta en motocicleta / bicicleta
    async function obtenerMoto() {
        try {
            if (!position.lat || !position.lng || !destino?.lat || !destino?.lng) return [];

            const bikeUrl = `https://routing.openstreetmap.de/routed-bike/route/v1/driving/${position.lng},${position.lat};${destino.lng},${destino.lat}?overview=full&geometries=geojson`;
            const fallbackUrl = `https://router.project-osrm.org/route/v1/driving/${position.lng},${position.lat};${destino.lng},${destino.lat}?overview=full&geometries=geojson`;

            let res;
            let data;
            try {
                res = await fetch(bikeUrl);
                data = await res.json();
                if (!data?.routes?.[0]) throw new Error("No hay ruta en bikeUrl");
            } catch {
                res = await fetch(fallbackUrl);
                data = await res.json();
            }

            if (data?.routes?.[0]) {
                const r = data.routes[0];
                const min = Math.round(r.duration / 60);
                const dist = (r.distance / 1000).toFixed(1);

                setMinutos(min);
                setDistancia(dist);

                const coords = r.geometry.coordinates.map(c => [c[1], c[0]]);
                setRuta(coords);
                return coords;
            }
            return [];
        } catch (e) {
            console.warn("No se pudo calcular la ruta en moto:", e);
            return [];
        }
    }

    // Ejecuta la función correspondiente según el modo seleccionado
    useEffect(() => {
        if (destino?.lat && destino?.lng && position.lat && position.lng) {
            if (tiporuta === TIPOSRUTA.PIE) {
                obtenerRutaAPie();
            } else if (tiporuta === TIPOSRUTA.MOTOCICLETA) {
                obtenerMoto();
            } else {
                obtenerVehiculo();
            }
        }
    }, [tiporuta, position, destino]);

    return (
        <div id="Job-Search-Frame2">
            <div id="Map-Container">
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
                        onClick={() => setTiporuta(TIPOSRUTA.PIE)}
                        style={{ backgroundColor: tiporuta === TIPOSRUTA.PIE ? 'grey' : 'var(--job-frame-bg)', borderTopLeftRadius: 10 }}
                        title="Ruta a pie"
                    >
                        <FaWalking size={18} style={{ marginRight: 5 }} />
                    </div>
                    <div
                        id='Button'
                        onClick={() => setTiporuta(TIPOSRUTA.AUTO)}
                        style={{ backgroundColor: tiporuta === TIPOSRUTA.AUTO ? 'grey' : 'var(--job-frame-bg)' }}
                        title="Ruta en vehículo"
                    >
                        <FaCar size={18} style={{ marginRight: 5 }} />
                    </div>
                    <div
                        id='Button'
                        onClick={() => setTiporuta(TIPOSRUTA.MOTOCICLETA)}
                        style={{ backgroundColor: tiporuta === TIPOSRUTA.MOTOCICLETA ? 'grey' : 'var(--job-frame-bg)', borderTopRightRadius: 10 }}
                        title="Ruta en motocicleta"
                    >
                        <FaMotorcycle size={18} style={{ marginRight: 5 }} />
                    </div>
                </div>
            </div>
            <div id="Info-Container">
                <div className="Info-Box">
                    <p>Tiempo Estimado</p>
                    <h3>{minutos} min</h3>
                </div>
                <div className="Info-Box">
                    <p>Distancia</p>
                    <h3>{distancia} km</h3>
                </div>
                <div className="Info-Box">
                    <p>Metro cercano</p>
                    <h3>{Calcular_distancia_metro(destino || { lat: 18.4861, lng: -69.9312 })?.replaceAll('_', ' ')}</h3>
                </div>
            </div>
        </div>
    );
}
