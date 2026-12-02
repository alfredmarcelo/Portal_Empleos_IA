import L from 'leaflet';

export const Coordenadas_metro = {
    // --- LÍNEA 1 (Norte a Sur) ---
    Mamá_Tingó: { lat: 18.546665, lng: -69.900964 },
    Gregorio_Urbano_Gilbert: { lat: 18.539970, lng: -69.904477 },
    Gregorio_Luperón: { lat: 18.529519, lng: -69.908453 },
    José_Francisco_Peña_Gómez: { lat: 18.525351, lng: -69.916249 },
    Hermanas_Mirabal: { lat: 18.517916, lng: -69.915025 },
    Máximo_Gómez: { lat: 18.507573, lng: -69.915849 },
    Los_Taínos: { lat: 18.499984, lng: -69.915470 },
    Pedro_Livio_Cedeño: { lat: 18.493860, lng: -69.915068 },
    Manuel_Arturo_Peña_Batlle: { lat: 18.485794, lng: -69.914525 },
    Juan_Pablo_Duarte: { lat: 18.481625, lng: -69.914385 },
    Profesor_Juan_Bosch: { lat: 18.476682, lng: -69.913813 },
    Casandra_Damirón: { lat: 18.471220, lng: -69.912098 },
    Joaquín_Balaguer: { lat: 18.464576, lng: -69.909941 },
    Amín_Abel_Hasbún: { lat: 18.459195, lng: -69.916332 },
    Francisco_Alberto_Caamaño_Deñó: { lat: 18.455553, lng: -69.924041 },
    Centro_de_los_Héroes: { lat: 18.450848, lng: -69.927471 },

    // --- LÍNEA 2 (Oeste a Este) ---
    María_Montez: { lat: 18.478708, lng: -69.968190 },
    Pedro_Francisco_Bonó: { lat: 18.479841, lng: -69.962012 },
    Francisco_Gregorio_Billini: { lat: 18.481467, lng: -69.954479 },
    Ulises_Francisco_Espaillat: { lat: 18.482020, lng: -69.946567 },
    Pedro_Mir: { lat: 18.483744, lng: -69.940776 },
    Freddy_Beras_Goico: { lat: 18.482570, lng: -69.930835 },
    Juan_Ulises_García_Saleta: { lat: 18.481948, lng: -69.920471 },
    Coronel_Rafael_Tomás_Fernández_Domínguez: { lat: 18.481818, lng: -69.906837 },
    Mauricio_Báez: { lat: 18.487615, lng: -69.904606 },
    Ramón_Cáceres: { lat: 18.492926, lng: -69.899235 },
    Horacio_Vásquez: { lat: 18.495740, lng: -69.896178 },
    Manuel_de_Jesús_Galván: { lat: 18.499767, lng: -69.889901 },
    Eduardo_Brito: { lat: 18.504377, lng: -69.883953 },
    Ercilia_Pepín: { lat: 18.509883, lng: -69.876072 },
    Rosa_Duarte: { lat: 18.510132, lng: -69.869539 },
    Trina_de_Moya_de_Vásquez: { lat: 18.510076, lng: -69.862993 },
    Concepción_Bona: { lat: 18.505265, lng: -69.857700 },

    // --- LÍNEA 2C (Extensión Los Alcarrizos) ---
    Pedro_Martínez: { lat: 18.485770, lng: -69.978165 },
    Franklin_Mieses_Burgos: { lat: 18.496463, lng: -69.991062 },
    Veintisiete_de_Febrero_Km14: { lat: 18.502631, lng: -69.999388 },
    Freddy_Gatón_Arce: { lat: 18.510470, lng: -70.008255 },
    Pablo_Adón_Guzmán: { lat: 18.519651, lng: -70.010379 }
};

export default function Calcular_distancia_metro(destino) {
    if (!destino || !destino.lat || !destino.lng) {
        return 'No hay metro cercano';
    }

    try {
        const empleo = L.latLng(destino.lat, destino.lng);
        let estacionMasCercana = null;
        let distanciaMinima = Infinity;

        for (const [key, value] of Object.entries(Coordenadas_metro)) {
            const metro = L.latLng(value.lat, value.lng);
            const distancia = metro.distanceTo(empleo);

            if (distancia < distanciaMinima) {
                distanciaMinima = distancia;
                estacionMasCercana = key;
            }
        }

        // Si la estación más cercana está a 1 km (1000m) o menos
        if (distanciaMinima <= 1000 && estacionMasCercana) {
            return estacionMasCercana;
        }
    } catch (e) {
        console.warn("Error calculando distancia al metro:", e);
    }

    return 'No hay metro cercano';
}