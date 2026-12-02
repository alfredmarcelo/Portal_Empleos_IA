import { useEffect, useState } from 'react';

/**
 * Diccionario y utilidades de geolocalización para vacantes en República Dominicana.
 * Provee coordenadas precisas (latitud, longitud) para cada municipio, provincia o sector.
 */

export const UBICACION_USUARIO_DEFECTO = {
    lat: 18.4861,
    lng: -69.9312,
    esGpsReal: false,
};

export const TIPOS_RUTA = {
    PIE: 'walking',
    AUTO: 'driving',
    MOTOCICLETA: 'cycling',
};

let ubicacionCompartida = { ...UBICACION_USUARIO_DEFECTO };
const suscriptoresUbicacion = new Set();
let geolocalizacionIniciada = false;

function notificarSuscriptores(nuevaUbicacion) {
    ubicacionCompartida = nuevaUbicacion;
    suscriptoresUbicacion.forEach((cb) => {
        try {
            cb(nuevaUbicacion);
        } catch {
            // ignorar listeners desmontados
        }
    });
}

function iniciarSeguimientoGeolocalizacion() {
    if (geolocalizacionIniciada || typeof navigator === 'undefined' || !navigator.geolocation) {
        return;
    }
    geolocalizacionIniciada = true;

    const opciones = {
        enableHighAccuracy: true,
        timeout: 10000,
        maximumAge: 60000,
    };

    const alObtener = (pos) => {
        const lat = pos?.coords?.latitude;
        const lng = pos?.coords?.longitude;
        if (typeof lat === 'number' && typeof lng === 'number' && (lat !== 0 || lng !== 0)) {
            if (
                ubicacionCompartida.lat !== lat ||
                ubicacionCompartida.lng !== lng ||
                !ubicacionCompartida.esGpsReal
            ) {
                notificarSuscriptores({ lat, lng, esGpsReal: true });
            }
        }
    };

    const alError = (err) => {
        console.log('Geolocalización por defecto compartida en Santo Domingo:', err?.message || err);
    };

    navigator.geolocation.getCurrentPosition(alObtener, alError, opciones);
    if (typeof navigator.geolocation.watchPosition === 'function') {
        navigator.geolocation.watchPosition(alObtener, () => {}, opciones);
    }
}

/**
 * Hook compartido para que el mini mapa y el mapa grande muestren exactamente la misma ubicación del usuario.
 */
export function useUbicacionUsuario() {
    const [ubicacion, setUbicacion] = useState(() => ubicacionCompartida);

    useEffect(() => {
        suscriptoresUbicacion.add(setUbicacion);
        iniciarSeguimientoGeolocalizacion();
        setUbicacion(ubicacionCompartida);
        return () => {
            suscriptoresUbicacion.delete(setUbicacion);
        };
    }, []);

    return ubicacion;
}

/**
 * Calcula ruta y métricas (minutos, distancia km) con endpoints consistentes entre mini mapa y mapa grande.
 */
export async function obtenerRutaTransporte(origen, destino, tiporuta = TIPOS_RUTA.AUTO) {
    if (!origen?.lat || !origen?.lng || !destino?.lat || !destino?.lng) {
        return { ok: false, ruta: [], minutos: 0, distancia: 0 };
    }

    const endpointsPorModo = {
        [TIPOS_RUTA.PIE]: `https://routing.openstreetmap.de/routed-foot/route/v1/driving/${origen.lng},${origen.lat};${destino.lng},${destino.lat}?overview=full&geometries=geojson`,
        [TIPOS_RUTA.MOTOCICLETA]: `https://routing.openstreetmap.de/routed-bike/route/v1/driving/${origen.lng},${origen.lat};${destino.lng},${destino.lat}?overview=full&geometries=geojson`,
        [TIPOS_RUTA.AUTO]: `https://routing.openstreetmap.de/routed-car/route/v1/driving/${origen.lng},${origen.lat};${destino.lng},${destino.lat}?overview=full&geometries=geojson`,
    };
    const primaryUrl = endpointsPorModo[tiporuta] || endpointsPorModo[TIPOS_RUTA.AUTO];
    const fallbackUrl = `https://router.project-osrm.org/route/v1/driving/${origen.lng},${origen.lat};${destino.lng},${destino.lat}?overview=full&geometries=geojson`;

    let data = null;
    let usoFallback = false;
    try {
        const res = await fetch(primaryUrl);
        data = await res.json();
        if (!data?.routes?.[0]) throw new Error('Sin ruta primaria');
    } catch {
        try {
            usoFallback = true;
            const res = await fetch(fallbackUrl);
            data = await res.json();
        } catch {
            return { ok: false, ruta: [], minutos: 0, distancia: 0 };
        }
    }

    const r = data?.routes?.[0];
    if (!r) {
        return { ok: false, ruta: [], minutos: 0, distancia: 0 };
    }

    const distanciaKm = Number((r.distance / 1000).toFixed(1));
    let minutos = Math.round(r.duration / 60);
    if (tiporuta === TIPOS_RUTA.PIE && usoFallback) {
        minutos = Math.round((r.distance / 1000 / 4.8) * 60);
    }

    return {
        ok: true,
        ruta: (r.geometry?.coordinates || []).map((c) => [c[1], c[0]]),
        minutos,
        distancia: distanciaKm,
    };
}

export const COORDENADAS_RD = {
    // Santo Domingo y Distrito Nacional
    'piantini': { lat: 18.4740, lng: -69.9360 },
    'naco': { lat: 18.4764, lng: -69.9270 },
    'bella vista': { lat: 18.4550, lng: -69.9500 },
    'el millón': { lat: 18.4687, lng: -69.9472 },
    'el millon': { lat: 18.4687, lng: -69.9472 },
    'sector renacimiento': { lat: 18.4485, lng: -69.9675 },
    'renacimiento': { lat: 18.4485, lng: -69.9675 },
    'winston churchill': { lat: 18.4719, lng: -69.9405 },
    'abraham lincoln': { lat: 18.4690, lng: -69.9300 },
    'ciudad nueva': { lat: 18.4716, lng: -69.8890 },
    'zona colonial': { lat: 18.4735, lng: -69.8856 },
    'gazcue': { lat: 18.4689, lng: -69.8972 },
    'villa juana': { lat: 18.4900, lng: -69.9100 },
    'los próceres': { lat: 18.4912, lng: -69.9550 },
    'herrera': { lat: 18.4682, lng: -69.9733 },
    'santo domingo oeste': { lat: 18.4905, lng: -69.9912 },
    'santo domingo este': { lat: 18.4884, lng: -69.8571 },
    'san isidro': { lat: 18.5200, lng: -69.8000 },
    'alma rosa': { lat: 18.4920, lng: -69.8650 },
    'santo domingo norte': { lat: 18.5447, lng: -69.9048 },
    'villa mella': { lat: 18.5447, lng: -69.9048 },
    'los alcarrizos': { lat: 18.5173, lng: -70.0152 },
    'distrito nacional': { lat: 18.4861, lng: -69.9312 },
    'santo domingo': { lat: 18.4861, lng: -69.9312 },

    // Región Este
    'bávaro': { lat: 18.6813, lng: -68.4443 },
    'bavaro': { lat: 18.6813, lng: -68.4443 },
    'punta cana': { lat: 18.5601, lng: -68.3725 },
    'la romana': { lat: 18.4273, lng: -68.9728 },
    'san pedro de macorís': { lat: 18.4539, lng: -69.3038 },
    'san pedro de macoris': { lat: 18.4539, lng: -69.3038 },
    'higüey': { lat: 18.6150, lng: -68.7070 },
    'higuey': { lat: 18.6150, lng: -68.7070 },
    'boca chica': { lat: 18.4500, lng: -69.6000 },
    'haina': { lat: 18.4190, lng: -70.0270 },

    // Región Norte / Cibao
    'hato del yaque': { lat: 19.4358, lng: -70.7672 },
    'santiago de los caballeros': { lat: 19.4517, lng: -70.6970 },
    'santiago': { lat: 19.4517, lng: -70.6970 },
    'la vega': { lat: 19.2220, lng: -70.5296 },
    'san francisco de macorís': { lat: 19.3000, lng: -70.2500 },
    'san francisco de macoris': { lat: 19.3000, lng: -70.2500 },
    'puerto plata': { lat: 19.7934, lng: -70.6884 },
    'bonao': { lat: 18.9460, lng: -70.4090 },
    'moca': { lat: 19.3930, lng: -70.5250 },

    // Región Sur
    'san cristóbal': { lat: 18.4167, lng: -70.1000 },
    'san cristobal': { lat: 18.4167, lng: -70.1000 },
    'baní': { lat: 18.2796, lng: -70.3318 },
    'bani': { lat: 18.2796, lng: -70.3318 },
    'azua': { lat: 18.4532, lng: -70.7349 },
    'barahona': { lat: 18.2085, lng: -71.1008 },
    'san juan de la maguana': { lat: 18.8059, lng: -71.2299 },
    'san juan': { lat: 18.8059, lng: -71.2299 }
};

/**
 * Resuelve las coordenadas numéricas precisas { lat, lng } para una vacante.
 * Si la IA no encontró la ubicación exacta del negocio, retorna null para no
 * mostrar una ubicación falsa o engañosa en el mapa.
 * 
 * @param {Object} payload Datos de la vacante seleccionada
 * @returns {{ lat: number, lng: number, exacto: boolean } | null} Coordenadas validadas o null
 */
export function resolverCoordenadasVacante(payload) {
    if (!payload) {
        return null;
    }

    // Si la IA o el backend determinó explícitamente que no existe ubicación exacta
    if (payload.ubicacion_exacta === false || payload.ubicacion_exacta_encontrada === false) {
        return null;
    }

    // 1. Si la vacante trae latitud y longitud numéricas válidas de la IA/geocodificador del negocio
    const lat = payload.latitud ?? payload.lat;
    const lng = payload.longitud ?? payload.lng ?? payload.lon;

    if (lat !== undefined && lat !== null && lng !== undefined && lng !== null) {
        const numLat = parseFloat(lat);
        const numLng = parseFloat(lng);
        if (!isNaN(numLat) && !isNaN(numLng) && numLat !== 0 && numLng !== 0) {
            return { lat: numLat, lng: numLng, exacto: true };
        }
    }

    // 2. Si no se encontraron las coordenadas exactas del negocio, NO utilizar otras y retornar null
    return null;
}
