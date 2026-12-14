
import "./Styles/map.css";
import { useState } from "react";
import { useAuth } from "../AuthContext";
import {
    esVacanteAplicada,
    esVacanteAutomatizando,
    obtenerEstadoNoExisteVacante,
    useVacantesEstadoSync,
} from "../vacantesEstadoCache";
import MapVacanteItem from "./MapVacanteItem";

export default function Map({ datos = [], onClick }) {
    const [selectedId, setSelectedId] = useState(null);
    const { usuario } = useAuth();
    const syncVersion = useVacantesEstadoSync(usuario?.usuario_id);

    return (
        <div id="Map">
            {datos.map((item, index) => {
                const aplicada = esVacanteAplicada(usuario, item, syncVersion);
                const estadoNoExiste = !aplicada ? obtenerEstadoNoExisteVacante(usuario, item, syncVersion) : null;
                return (
                    <MapVacanteItem
                        key={item?.payload?.id_oferta || item?.id || index}
                        item={item}
                        usuario={usuario}
                        selected={selectedId === index}
                        aplicada={aplicada}
                        automatizando={esVacanteAutomatizando(usuario, item, syncVersion)}
                        noExiste={Boolean(estadoNoExiste)}
                        motivoBloqueo={estadoNoExiste?.mensaje || ""}
                        onSelect={() => {
                            if (onClick) onClick(item);
                            setSelectedId(index);
                        }}
                    />
                );
            })}
        </div>
    );
}
