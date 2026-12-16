import { useState, useEffect, useCallback } from "react";
import "./App.css";
import Main from "./FrontPanel/main.jsx";
import Header from "./FrontPanel/header.jsx";
import Registro_usuario_screen from "./FrontPanel/Registro_usuario_screen.jsx";
import Crear_curriculum_wizard_screen from "./FrontPanel/Components/Crear_curriculum_wizard_screen.jsx";
import Pruebas_IA_Screen from "./FrontPanel/Components/Pruebas_IA_Screen.jsx";
import { ThemeProvider } from "./FrontPanel/ThemeContext";
import { AuthProvider, useAuth } from "./FrontPanel/AuthContext";

function RutaProtegidaWizard({ onNavigate }) {
  const { estaAutenticado } = useAuth();
  if (!estaAutenticado) {
    return <Registro_usuario_screen onNavigate={onNavigate} />;
  }
  return <Crear_curriculum_wizard_screen onNavigate={onNavigate} />;
}

function normalizarRuta(path) {
  const clean = (path || "/").replace(/\/+$/, "");
  return clean === "" ? "/" : clean;
}

function App() {
  const [currentPath, setCurrentPath] = useState(() =>
    normalizarRuta(typeof window !== "undefined" ? window.location.pathname : "/")
  );

  const navigate = useCallback((destino) => {
    const normalizada = normalizarRuta(destino);
    if (typeof window !== "undefined" && normalizarRuta(window.location.pathname) !== normalizada) {
      window.history.pushState({}, "", normalizada);
    }
    setCurrentPath(normalizada);
  }, []);

  useEffect(() => {
    const onPopState = () => {
      setCurrentPath(normalizarRuta(window.location.pathname));
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  return (
    <ThemeProvider>
      <AuthProvider onNavigate={navigate}>
        {currentPath === "/registro" ? (
          <Registro_usuario_screen onNavigate={navigate} />
        ) : currentPath === "/crear-curriculum" ? (
          <RutaProtegidaWizard onNavigate={navigate} />
        ) : currentPath === "/pruebas-ia" ? (
          <>
            <Header currentPath={currentPath} onNavigate={navigate} />
            <Pruebas_IA_Screen onNavigate={navigate} />
          </>
        ) : (
          <>
            <Header currentPath={currentPath} onNavigate={navigate} />
            <Main />
          </>
        )}
      </AuthProvider>
    </ThemeProvider>
  );
}

export default App;

