import "./Styles/map.css";
import "./Styles/CV_enviados_styles.css";
import { useState } from "react";
import { useAuth } from "../AuthContext";
import { esVacanteAplicada, esVacanteAutomatizando, useVacantesEstadoSync } from "../vacantesEstadoCache";
import MapVacanteItem from "./MapVacanteItem";

// const VACANTES_DEFAULT = [
//     {
//         id: 1,
//         puesto: "Auxiliar de Afiliación Santo Domingo Este",
//         modalidad: "Presencial",
//         empresa: "Cooperativa Monte de Oro",
//         sueldo: "RD$ 32,000",
//         ubicacion: "Santo Domingo Este",
//         fecha: "Reciente",
//         payload: {
//             Puesto: "Auxiliar de Afiliación Santo Domingo Este",
//             Modalidad: "Presencial",
//             Nombre_Empresa: "Cooperativa Monte de Oro",
//             Sueldo: "RD$ 32,000",
//             Ubicacion: "Santo Domingo Este",
//             fecha_publicacion: "Reciente"
//         }
//     },
//     {
//         id: 2,
//         puesto: "Desarrollador Full Stack React / Node.js",
//         modalidad: "Remoto",
//         empresa: "Tech Dominicana Labs",
//         sueldo: "65,000 DOP",
//         ubicacion: "Santo Domingo",
//         fecha: "Hace 2 días",
//         payload: {
//             Puesto: "Desarrollador Full Stack React / Node.js",
//             Modalidad: "Remoto",
//             Nombre_Empresa: "Tech Dominicana Labs",
//             Sueldo: "65,000 DOP",
//             Ubicacion: "Santo Domingo",
//             fecha_publicacion: "Hace 2 días"
//         }
//     },
//     {
//         id: 3,
//         puesto: "Especialista en Ciberseguridad & SOC",
//         modalidad: "Híbrido",
//         empresa: "Banco BHD",
//         sueldo: "80,000 DOP",
//         ubicacion: "Distrito Nacional",
//         fecha: "Hace 3 días",
//         payload: {
//             Puesto: "Especialista en Ciberseguridad & SOC",
//             Modalidad: "Híbrido",
//             Nombre_Empresa: "Banco BHD",
//             Sueldo: "80,000 DOP",
//             Ubicacion: "Distrito Nacional",
//             fecha_publicacion: "Hace 3 días"
//         }
//     }
// ];

export default function Map_Vacantes_Seleccionadas_Retiradas({ datos = [], onClick }) {
    const listaDatos = Array.isArray(datos) ? datos : [];
    const [selectedId, setSelectedId] = useState(null);
    const { usuario } = useAuth();
    const syncVersion = useVacantesEstadoSync(usuario?.usuario_id);

    return (
        <div id="Map_Aceptadas" className="Map_Aceptadas" style={{ display: "flex", flexDirection: "column", gap: "12px", width: "100%" }}>
            {listaDatos.map((item, index) => (
                <MapVacanteItem
                    key={item?.payload?.id_oferta || item?.id || index}
                    item={item}
                    usuario={usuario}
                    selected={selectedId === index}
                    aplicada={esVacanteAplicada(usuario, item, syncVersion)}
                    automatizando={esVacanteAutomatizando(usuario, item, syncVersion)}
                    onSelect={() => {
                        if (onClick) onClick(item);
                        setSelectedId(index);
                    }}
                />
            ))}
        </div>
    );
}
