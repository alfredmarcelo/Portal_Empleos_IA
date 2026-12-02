import Map_Vacantes_Seleccionadas_Retiradas from "./Map_Vacantes_Seleccionadas_Retiradas.jsx";
import "./Styles/CV_enviados_styles.css";

export default function CV_enviados_Screen() {
    return (
        <div id="CVs_Container">
            <div id="CV_Maps_Container">
                <div id="CV_enviados_container" className="CV_enviados_container" style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
                    <text style={{ textAlign: "center", marginBottom: "1px" }}>Aprobadas</text>
                    <Map_Vacantes_Seleccionadas_Retiradas />
                </div>
                <div id="CV_enviados_container" className="CV_enviados_container" style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
                    <text style={{ textAlign: "center", marginBottom: "1px" }}>Rechazadas</text>
                    <Map_Vacantes_Seleccionadas_Retiradas />
                </div>
                <div id="CV_enviados_container" className="CV_enviados_container" style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
                    <text style={{ textAlign: "center", marginBottom: "1px" }}>Sin respuestas</text>
                    <Map_Vacantes_Seleccionadas_Retiradas />
                </div>
            </div>
            <div id="CV_ScreenViewer">
            </div>
        </div>
    );
}
