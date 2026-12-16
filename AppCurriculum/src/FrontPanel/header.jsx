import React, { useState, useEffect, useRef } from "react";
import "./Styles/header.css";
import { IoSunnyOutline } from "react-icons/io5";
import { SiRobotframework } from "react-icons/si";
import { HiOutlineX, HiSun } from "react-icons/hi";
import { FiMenu } from "react-icons/fi";
import { useTheme } from "./ThemeContext";
import { useAuth } from "./AuthContext";
import NavSections from "./Components/NavSections";
import CV_enviados_Screen from "./Components/CV_enviados_Screen";
import FrameAnimation from "./Components/FrameAnimation";
import Curriculum_Screen from "./Components/Curriculum_Screen";
import video from "../assets/drawing_animation.mp4";
import video2 from "../assets/video2.mp4";
import video3 from "../assets/video3.mp4";

export default function Header({ currentPath = "/", onNavigate = null }) {
  const { mode, toggleMode } = useTheme();
  const { usuario, estaAutenticado, cerrarSesion } = useAuth();
  const [activeSection, setActiveSection] = useState(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const video1Ref = useRef(null);
  const video2Ref = useRef(null);
  const video3Ref = useRef(null);

  const [video2Started, setVideo2Started] = useState(false);
  const [video3Started, setVideo3Started] = useState(false);

  const irARegistro = () => {
    setActiveSection(null);
    setMobileMenuOpen(false);
    if (onNavigate) {
      onNavigate("/registro");
    } else {
      window.history.pushState({}, "", "/registro");
      window.dispatchEvent(new PopStateEvent("popstate"));
    }
  };

  const handleToggleSection = (sectionId) => {
    setMobileMenuOpen(false);
    if (!estaAutenticado) {
      irARegistro();
      return;
    }
    setActiveSection((prev) => (prev === sectionId ? null : sectionId));
  };

  const isExpanded = Boolean(estaAutenticado && activeSection);

  useEffect(() => {
    if (!estaAutenticado && activeSection) {
      setActiveSection(null);
    }
  }, [estaAutenticado, activeSection]);

  useEffect(() => {
    if (estaAutenticado && typeof window !== "undefined") {
      try {
        const pending = window.sessionStorage.getItem("autoempleo_open_section");
        if (pending) {
          window.sessionStorage.removeItem("autoempleo_open_section");
          setActiveSection(pending);
        }
      } catch { }
    }
    const onOpenSection = (e) => {
      const sec = e?.detail?.section;
      if (sec && estaAutenticado) {
        try {
          window.sessionStorage.removeItem("autoempleo_open_section");
        } catch { }
        setActiveSection(sec);
      }
    };
    window.addEventListener("autoempleo:open-section", onOpenSection);
    return () => window.removeEventListener("autoempleo:open-section", onOpenSection);
  }, [estaAutenticado]);

  useEffect(() => {
    const handleClickOutside = (e) => {
      const headerEl = document.getElementById("Header");
      if (headerEl && !headerEl.contains(e.target)) {
        setActiveSection(null);
        setMobileMenuOpen(false);
      }
    };
    if (isExpanded || mobileMenuOpen) {
      document.addEventListener("mousedown", handleClickOutside);
    }
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
    };
  }, [isExpanded, mobileMenuOpen]);

  // Control de inicio temporizado para Video 1, Video 2 y Video 3
  useEffect(() => {
    if (!isExpanded) {
      // Al cerrarse el header, pausar y resetear los videos
      if (video1Ref.current) {
        video1Ref.current.pause();
        video1Ref.current.currentTime = 0;
      }
      if (video2Ref.current) {
        video2Ref.current.pause();
        video2Ref.current.currentTime = 0;
      }
      if (video3Ref.current) {
        video3Ref.current.pause();
        video3Ref.current.currentTime = 0;
      }
      setVideo2Started(false);
      setVideo3Started(false);
      return;
    }

    // Video 1 inicia inmediatamente
    if (video1Ref.current) {
      video1Ref.current.currentTime = 0;
      video1Ref.current.play().catch(() => { });
    }

    // Asegurar que Video 2 y 3 comiencen pausados y en el segundo 0
    if (video2Ref.current) {
      video2Ref.current.pause();
      video2Ref.current.currentTime = 0;
    }
    if (video3Ref.current) {
      video3Ref.current.pause();
      video3Ref.current.currentTime = 0;
    }
    setVideo2Started(false);
    setVideo3Started(false);

    // Video 2 se inicia 3 segundos después de haber iniciado Video 1
    const timerVideo2 = setTimeout(() => {
      if (video2Ref.current) {
        video2Ref.current.currentTime = 0;
        video2Ref.current.play().catch(() => { });
      }
      setVideo2Started(true);
    }, 3000);

    // Video 3 se inicia 6 segundos después de Video 2 (3s + 6s = 9 segundos)
    const timerVideo3 = setTimeout(() => {
      if (video3Ref.current) {
        video3Ref.current.currentTime = 0;
        video3Ref.current.play().catch(() => { });
      }
      setVideo3Started(true);
    }, 9000);

    return () => {
      clearTimeout(timerVideo2);
      clearTimeout(timerVideo3);
    };
  }, [isExpanded]);

  return (
    <div id="Header" className={`${isExpanded ? "expanded" : ""} ${mobileMenuOpen && !isExpanded ? "mobile-menu-open" : ""}`.trim()}>
      <div id="Header-Top-Bar">
        <div className="Header-Logo-container">
          <div
            id="Logo"
            onClick={() => {
              setActiveSection(null);
              setMobileMenuOpen(false);
              if (onNavigate && currentPath !== "/") {
                onNavigate("/");
              }
              window.dispatchEvent(new CustomEvent('reset-home-search'));
            }}
            style={{ cursor: "pointer" }}
            title="AUTOEMPLEO"
          >
            <SiRobotframework size={20} color="var(--bg-primary)" />
          </div>
          <div
            id="NombreDePagina"
            onClick={() => {
              setActiveSection(null);
              setMobileMenuOpen(false);
              if (onNavigate && currentPath !== "/") {
                onNavigate("/");
              }
              window.dispatchEvent(new CustomEvent('reset-home-search'));
            }}
            style={{ cursor: "pointer" }}
          >
            AUTOEMPLEO
          </div>
        </div>
        <NavSections
          activeSection={activeSection}
          onSelectSection={handleToggleSection}
          isAuthenticated={estaAutenticado}
        />
        <span
          role="button"
          tabIndex={0}
          className={`Nav-Section-Item Nav-Section-Pruebas-IA ${currentPath === "/pruebas-ia" ? "active" : ""}`}
          style={{ fontSize: "15px", cursor: "pointer" }}
          onClick={() => {
            setActiveSection(null);
            setMobileMenuOpen(false);
            if (onNavigate) {
              onNavigate("/pruebas-ia");
            } else {
              window.history.pushState({}, "", "/pruebas-ia");
              window.dispatchEvent(new PopStateEvent("popstate"));
            }
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              setActiveSection(null);
              setMobileMenuOpen(false);
              if (onNavigate) {
                onNavigate("/pruebas-ia");
              } else {
                window.history.pushState({}, "", "/pruebas-ia");
                window.dispatchEvent(new PopStateEvent("popstate"));
              }
            }
          }}
        >
          Pruebas IA
        </span>
        <div id="Modo_claro_oscuro">
          {estaAutenticado ? (
            <>
              <span className="Nav-Section-Item" style={{ fontSize: "15px", cursor: "default" }}>
                {usuario?.nombre || usuario?.correo_personal || "Mi cuenta"}
              </span>
              <span
                role="button"
                tabIndex={0}
                className="Nav-Section-Item"
                style={{ fontSize: "15px", cursor: "pointer" }}
                onClick={() => {
                  setActiveSection(null);
                  setMobileMenuOpen(false);
                  cerrarSesion();
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setActiveSection(null);
                    setMobileMenuOpen(false);
                    cerrarSesion();
                  }
                }}
              >
                Cerrar sesión
              </span>
            </>
          ) : (
            <>
              <span
                role="button"
                tabIndex={0}
                className={`Nav-Section-Item ${currentPath === "/registro" ? "active" : ""}`}
                style={{ fontSize: "15px", cursor: "pointer" }}
                onClick={irARegistro}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    irARegistro();
                  }
                }}
              >
                Iniciar Sesion
              </span>
              <span
                role="button"
                tabIndex={0}
                className={`Nav-Section-Item ${currentPath === "/registro" ? "active" : ""}`}
                style={{ fontSize: "15px", cursor: "pointer" }}
                onClick={irARegistro}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    irARegistro();
                  }
                }}
              >
                Registrarse
              </span>
            </>
          )}
        </div>
        <button
          type="button"
          id="Header-Mobile-Toggle"
          onClick={() => {
            if (isExpanded) {
              setActiveSection(null);
              setMobileMenuOpen(false);
            } else {
              setMobileMenuOpen((prev) => !prev);
            }
          }}
          aria-label={isExpanded ? "Cerrar vista" : mobileMenuOpen ? "Cerrar menú" : "Abrir menú"}
          title={isExpanded ? "Cerrar vista" : mobileMenuOpen ? "Cerrar menú" : "Menú"}
        >
          {isExpanded || mobileMenuOpen ? <HiOutlineX size={20} /> : <FiMenu size={20} />}
        </button>
      </div>
      {mobileMenuOpen && !isExpanded && (
        <div id="Header-Mobile-Dropdown">
          <NavSections
            activeSection={activeSection}
            onSelectSection={handleToggleSection}
            isAuthenticated={estaAutenticado}
          />
          <span
            role="button"
            tabIndex={0}
            className={`Nav-Section-Item ${currentPath === "/pruebas-ia" ? "active" : ""}`}
            onClick={() => {
              setActiveSection(null);
              setMobileMenuOpen(false);
              if (onNavigate) {
                onNavigate("/pruebas-ia");
              } else {
                window.history.pushState({}, "", "/pruebas-ia");
                window.dispatchEvent(new PopStateEvent("popstate"));
              }
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                setActiveSection(null);
                setMobileMenuOpen(false);
                if (onNavigate) {
                  onNavigate("/pruebas-ia");
                } else {
                  window.history.pushState({}, "", "/pruebas-ia");
                  window.dispatchEvent(new PopStateEvent("popstate"));
                }
              }
            }}
          >
            Pruebas IA
          </span>
          <div className="Header-Mobile-Account">
            {estaAutenticado ? (
              <>
                <span className="Header-Mobile-User">
                  {usuario?.nombre || usuario?.correo_personal || "Mi cuenta"}
                </span>
                <button
                  type="button"
                  className="Header-Mobile-Action"
                  onClick={() => {
                    setActiveSection(null);
                    setMobileMenuOpen(false);
                    cerrarSesion();
                  }}
                >
                  Cerrar sesión
                </button>
              </>
            ) : (
              <>
                <button type="button" className="Header-Mobile-Action" onClick={irARegistro}>
                  Iniciar Sesión
                </button>
                <button type="button" className="Header-Mobile-Action is-primary" onClick={irARegistro}>
                  Registrarse
                </button>
              </>
            )}
          </div>
        </div>
      )}
      <div id="Header-Expanded-Content">
        {/* <FrameAnimation isPlaying={isExpanded} fps={31} className="Header-Image" /> */}
        <video
          ref={video1Ref}
          loop
          muted
          playsInline
          id="Video-Header"
        >
          <source src={video2} type="video/mp4" />
        </video>
        <video
          ref={video2Ref}
          loop
          muted
          playsInline
          id="Video-Header2"
          style={{
            opacity: video2Started ? undefined : 0,
            transition: "opacity 0.4s ease",
          }}
        >
          <source src={video} type="video/mp4" />
        </video>
        <video
          ref={video3Ref}
          loop
          muted
          playsInline
          id="Video-Header3"
          style={{
            opacity: video3Started ? undefined : 0,
            transition: "opacity 0.4s ease",
          }}
        >
          <source src={video3} type="video/mp4" />
        </video>

        {estaAutenticado && activeSection === "cv_enviados" && (
          <CV_enviados_Screen />
        )}
        {estaAutenticado && activeSection === "curriculum" && (
          <Curriculum_Screen
            onNavigate={onNavigate}
            onCloseSection={() => setActiveSection(null)}
          />
        )}
      </div>
    </div>
  );
}
