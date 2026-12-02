import { MdArrowForward } from "react-icons/md";
import "./Styles/map.css";
import "./Styles/CV_enviados_styles.css";
import { useState } from "react";
import { FaMapMarkerAlt } from "react-icons/fa";
import { IoIosBusiness } from "react-icons/io";
import { FaMoneyBill } from "react-icons/fa";
import { IoTimeSharp } from "react-icons/io5";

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

export default function Map_Vacantes_Seleccionadas_Retiradas({ datos = VACANTES_DEFAULT, onClick }) {
    const listaDatos = datos && datos.length > 0 ? datos : VACANTES_DEFAULT;
    const [selectedId, setSelectedId] = useState(null);

    return (
        <div id="Map_Aceptadas" className="Map_Aceptadas" style={{ display: "flex", flexDirection: "column", gap: "12px", width: "100%" }}>
            {listaDatos.map((item, index) => {
                const payload = item?.payload || item || {};
                const puesto = payload.Puesto || payload.puesto || item.puesto || "Puesto no especificado";
                const modalidad = payload.Modalidad || payload.modalidad || item.modalidad || "Presencial";
                const empresa = payload.Nombre_Empresa || payload.nombre_empresa || payload.empresa || payload.Empresa || item.empresa || "Confidencial";
                const sueldo = payload.Sueldo || payload.salario_mostrado || payload.sueldo || item.sueldo || "A convenir";
                const ubicacion = payload.Ubicacion || payload.ubicacion || item.ubicacion || "Santo Domingo";
                const fecha = payload.fecha_publicacion || payload.fecha || payload.Fecha || item.fecha || "Reciente";

                return (
                    <div
                        className={`Map-Item ${selectedId === index ? "selected" : ""}`}
                        key={index}
                        onClick={() => {
                            if (onClick) onClick(item);
                            setSelectedId(index);
                        }}
                        style={selectedId === index ? { backgroundColor: "var(--bg-primary)" } : {}}
                    >
                        <div className="Map-Item-Header">
                            <h3 className="Map-Item-Title" title={puesto}>{puesto}</h3>
                            <span className="Map-Item-Modalidad">{modalidad}</span>
                        </div>
                        <div className="Map-Item-Details">
                            <div className="Map-Item-Detail">
                                <IoIosBusiness size={13} />
                                <span className="Detail-Value" title={empresa}>{empresa}</span>
                            </div>
                            <div className="Map-Item-Detail">
                                <FaMapMarkerAlt size={12} />
                                <span className="Detail-Value" title={ubicacion}>{ubicacion}</span>
                            </div>
                            <div className="Map-Item-Detail">
                                <FaMoneyBill size={12} />
                                <span className="Detail-Value" title={sueldo}>{sueldo}</span>
                            </div>
                            <div className="Map-Item-Detail">
                                <IoTimeSharp size={12} />
                                <span className="Detail-Value" title={fecha}>{fecha}</span>
                            </div>
                        </div>
                        <div className="Map-Item-Button">
                            <MdArrowForward size={18} />
                        </div>
                    </div>
                );
            })}
        </div>
    );
}
