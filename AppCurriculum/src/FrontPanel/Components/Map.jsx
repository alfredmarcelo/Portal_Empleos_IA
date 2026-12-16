
import "./Styles/map.css";
import { useEffect, useRef, useState } from "react";
import { FiLoader } from "react-icons/fi";
import { useAuth } from "../AuthContext";
import {
    esVacanteAplicada,
    esVacanteAutomatizando,
    obtenerEstadoNoExisteVacante,
    useVacantesEstadoSync,
} from "../vacantesEstadoCache";
import MapVacanteItem from "./MapVacanteItem";

export default function Map({
    datos = [],
    onClick,
    hasMore = false,
    loadingMore = false,
    onLoadMore = null,
    scrollContainerRef = null,
}) {
    const [selectedId, setSelectedId] = useState(null);
    const sentinelRef = useRef(null);
    const onLoadMoreRef = useRef(onLoadMore);
    onLoadMoreRef.current = onLoadMore;
    const { usuario } = useAuth();
    const syncVersion = useVacantesEstadoSync(usuario?.usuario_id);

    useEffect(() => {
        if (!hasMore || loadingMore || typeof IntersectionObserver === "undefined") return;
        const target = sentinelRef.current;
        if (!target) return;

        const observer = new IntersectionObserver(
            (entries) => {
                if (entries.some((entry) => entry.isIntersecting)) {
                    onLoadMoreRef.current?.();
                }
            },
            {
                root: scrollContainerRef?.current || null,
                rootMargin: "160px",
                threshold: 0.01,
            }
        );
        observer.observe(target);
        return () => observer.disconnect();
    }, [hasMore, loadingMore, datos.length, scrollContainerRef]);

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
            {(hasMore || loadingMore) && (
                <div ref={sentinelRef} className="Map-Lazy-Sentinel">
                    {loadingMore ? (
                        <div className="Map-Lazy-Status">
                            <FiLoader size={14} className="map-item-spin" />
                            <span>Cargando más vacantes...</span>
                        </div>
                    ) : (
                        <button
                            type="button"
                            className="Map-Lazy-More-Btn"
                            onClick={() => onLoadMoreRef.current?.()}
                        >
                            Cargar más vacantes
                        </button>
                    )}
                </div>
            )}
        </div>
    );
}
