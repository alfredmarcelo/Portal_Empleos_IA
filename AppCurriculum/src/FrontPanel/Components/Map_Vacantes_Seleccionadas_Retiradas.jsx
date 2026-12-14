import "./Styles/map.css";
import "./Styles/CV_enviados_styles.css";
import { useAuth } from "../AuthContext";
import {
  esVacanteAutomatizando,
  obtenerEstadoNoExisteVacante,
  useVacantesEstadoSync,
} from "../vacantesEstadoCache";
import MapVacanteItem from "./MapVacanteItem";

function obtenerClaveItem(item, index) {
  return String(item?.vacante_key || item?.payload?.id_oferta || item?.id || index);
}

/**
 * Renderiza la lista de vacantes a las que el usuario envió su CV dentro de cada columna de seguimiento.
 */
export default function Map_Vacantes_Seleccionadas_Retiradas({
  datos = [],
  selectedKey = null,
  emptyText = "Sin registros en esta categoría.",
  onClick,
}) {
  const listaDatos = Array.isArray(datos) ? datos : [];
  const { usuario } = useAuth();
  const syncVersion = useVacantesEstadoSync(usuario?.usuario_id);

  if (listaDatos.length === 0) {
    return (
      <div className="CV_Empty_Column">
        <span>{emptyText}</span>
      </div>
    );
  }

  return (
    <div id="Map_Aceptadas" className="Map_Aceptadas">
      {listaDatos.map((item, index) => {
        const keyItem = obtenerClaveItem(item, index);
        const estadoNoExiste = obtenerEstadoNoExisteVacante(usuario, item, syncVersion);
        return (
          <MapVacanteItem
            key={keyItem}
            item={item}
            usuario={usuario}
            selected={selectedKey !== null && String(selectedKey) === keyItem}
            aplicada={true}
            automatizando={esVacanteAutomatizando(usuario, item, syncVersion)}
            noExiste={Boolean(estadoNoExiste)}
            motivoBloqueo={estadoNoExiste?.mensaje || ""}
            onSelect={() => {
              if (onClick) onClick(item, keyItem);
            }}
          />
        );
      })}
    </div>
  );
}
