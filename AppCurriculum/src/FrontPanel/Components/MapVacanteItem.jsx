import { FaMapMarkerAlt, FaMoneyBill, FaMapMarkedAlt, FaSubway } from "react-icons/fa";
import { FiLoader, FiLock } from "react-icons/fi";
import { IoIosBusiness } from "react-icons/io";
import { IoTimeSharp } from "react-icons/io5";
import { SiRobotframework } from "react-icons/si";
import { IoMdCheckmark } from "react-icons/io";
import { resolverCoordenadasVacante } from "./Coordenadas_vacantes";
import Calcular_distancia_metro from "./Calcular_distancia_metro";
import {
  esAutomatizacionDisponible,
  esPlataformaConCedula,
  motivoAutomatizacionNoDisponible,
  usuarioTieneDocumento,
} from "../vacantesEstadoCache";

/**
 * Tarjeta reutilizable de vacante en paneles de lista (`Map` y `Map_Vacantes_Seleccionadas_Retiradas`),
 * con indicadores de automatización, coordenadas en mapa, metro cercano y estado aplicado.
 */
export default function MapVacanteItem({
  item,
  usuario = null,
  selected = false,
  aplicada = false,
  automatizando = false,
  noExiste = false,
  motivoBloqueo = "",
  onSelect,
}) {
  const payload = item?.payload || item || {};
  const puesto = payload.Puesto || payload.puesto || item?.puesto || "Puesto no especificado";
  const modalidad = payload.Modalidad || payload.modalidad || item?.modalidad || "Presencial";
  const empresa =
    payload.Nombre_Empresa ||
    payload.nombre_empresa ||
    payload.empresa ||
    payload.Empresa ||
    item?.empresa ||
    "Confidencial";
  const sueldo = payload.Sueldo || payload.salario_mostrado || payload.sueldo || item?.sueldo || "A convenir";
  const ubicacion = payload.Ubicacion || payload.ubicacion || item?.ubicacion || "Santo Domingo";
  const fecha = payload.fecha_publicacion || payload.fecha || payload.Fecha || item?.fecha || "Reciente";

  const esNoExiste = Boolean(!aplicada && noExiste);
  const estaAutomatizando = Boolean(!aplicada && !esNoExiste && automatizando);
  const tieneAutomatizacion = !esNoExiste && esAutomatizacionDisponible(item, usuario);
  const tooltipBloqueo = motivoBloqueo || "Vacante bloqueada: ya no existe o cerró en el portal";
  const tooltipAuto = estaAutomatizando
    ? "Automatizando postulación..."
    : tieneAutomatizacion
      ? usuario && esPlataformaConCedula(item) && !usuarioTieneDocumento(usuario)
        ? "Automatización disponible (requiere cédula)"
        : "Automatización disponible"
      : motivoAutomatizacionNoDisponible(item, usuario);
  const destino = resolverCoordenadasVacante(payload);
  const tieneCoordenadas = Boolean(destino?.lat && destino?.lng);
  const estacionMetro = tieneCoordenadas ? Calcular_distancia_metro(destino) : null;
  const tieneMetro = Boolean(estacionMetro && estacionMetro !== "No hay metro cercano");
  const nombreMetro = tieneMetro ? estacionMetro.replaceAll("_", " ") : "";

  const indicadores = [
    {
      key: "automatizacion",
      disponible: estaAutomatizando || tieneAutomatizacion,
      automatizando: estaAutomatizando,
      tooltip: tooltipAuto,
      icon: estaAutomatizando ? <FiLoader size={15} className="map-item-spin" /> : <SiRobotframework size={18} />
    },
    {
      key: "coordenadas",
      disponible: tieneCoordenadas,
      tooltip: tieneCoordenadas ? "Coordenadas disponibles" : "Sin coordenadas de mapa",
      icon: <FaMapMarkedAlt size={15} />
    },
    {
      key: "metro",
      disponible: tieneMetro,
      tooltip: tieneMetro ? `Metro cercano: ${nombreMetro}` : "Sin metro cercano",
      icon: <FaSubway size={15} />
    }
  ];

  return (
    <div
      className={`Map-Item ${selected ? "selected" : ""} ${aplicada ? "applied" : ""} ${estaAutomatizando ? "automating" : ""} ${esNoExiste ? "is-expired" : ""}`.trim()}
      onClick={onSelect}
    >
      <div className="Map-Item-Header">
        <h3 className="Map-Item-Title" title={puesto}>
          {puesto}
        </h3>
        <div className="Map-Item-Header-Badges">
          {esNoExiste && (
            <span className="Map-Item-Expired-Tag" title={tooltipBloqueo}>
              <FiLock size={10} />
              <span>Ya no existe</span>
            </span>
          )}
          <span className="Map-Item-Modalidad">{modalidad}</span>
        </div>
      </div>

      <div className="Map-Item-Details">
        <div className="Map-Item-Detail">
          <IoIosBusiness size={13} />
          <span className="Detail-Value" title={empresa}>
            {empresa}
          </span>
        </div>
        <div className="Map-Item-Detail">
          <FaMapMarkerAlt size={12} />
          <span className="Detail-Value" title={ubicacion}>
            {ubicacion}
          </span>
        </div>
        <div className="Map-Item-Detail">
          <FaMoneyBill size={12} />
          <span className="Detail-Value" title={sueldo}>
            {sueldo}
          </span>
        </div>
        <div className="Map-Item-Detail">
          <IoTimeSharp size={12} />
          <span className="Detail-Value" title={fecha}>
            {fecha}
          </span>
        </div>
      </div>

      {aplicada ? (
        <div
          className="Map-Item-Button"
          style={{ backgroundColor: "#2ee94dff" }}
          aria-label="Vacante aplicada"
        >
          <IoMdCheckmark size={18} />
          <span className="Map-Item-Tooltip">Vacante aplicada</span>
        </div>
      ) : esNoExiste ? (
        <div
          className="Map-Item-Button is-expired"
          aria-label={tooltipBloqueo}
        >
          <FiLock size={14} />
          <span className="Map-Item-Tooltip">{tooltipBloqueo}</span>
        </div>
      ) : (
        <div className="Map-Item-Buttons">
          {indicadores.map((ind) => (
            <div
              key={ind.key}
              className={`Map-Item-Button ${ind.automatizando ? "is-automating" : ind.disponible ? "" : "is-unavailable"}`.trim()}
              aria-label={ind.tooltip}
              aria-busy={ind.automatizando ? "true" : undefined}
            >
              {ind.icon}
              <span className="Map-Item-Tooltip">{ind.tooltip}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
