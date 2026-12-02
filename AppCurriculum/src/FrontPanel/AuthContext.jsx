import React, { createContext, useContext, useState, useEffect, useCallback } from "react";

const STORAGE_KEY_USUARIO = "autoempleo_usuario";

function leerUsuarioGuardado() {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY_USUARIO);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

const DEFAULT_AUTH_CONTEXT = {
  usuario: null,
  estaAutenticado: false,
  setUsuario: () => {},
  iniciarSesionLocal: () => {},
  cerrarSesion: () => {},
  irARegistro: () => {
    if (typeof window !== "undefined") {
      window.location.assign("/registro");
    }
  },
};

const AuthContext = createContext(DEFAULT_AUTH_CONTEXT);

/**
 * Proveedor global de estado de sesión/registro en el frontend.
 * Por defecto el usuario inicia sin autenticar (`usuario = null`) hasta que
 * exista una sesión válida almacenada en `localStorage`.
 */
export function AuthProvider({ children, onNavigate = null }) {
  const [usuario, setUsuarioState] = useState(leerUsuarioGuardado);

  useEffect(() => {
    const handleStorage = (e) => {
      if (e.key === STORAGE_KEY_USUARIO) {
        setUsuarioState(leerUsuarioGuardado());
      }
    };
    window.addEventListener("storage", handleStorage);
    return () => window.removeEventListener("storage", handleStorage);
  }, []);

  const setUsuario = useCallback((nuevoUsuario) => {
    setUsuarioState(nuevoUsuario || null);
    if (typeof window === "undefined") return;
    try {
      if (nuevoUsuario) {
        window.localStorage.setItem(STORAGE_KEY_USUARIO, JSON.stringify(nuevoUsuario));
      } else {
        window.localStorage.removeItem(STORAGE_KEY_USUARIO);
      }
    } catch {
      // Ignorar errores de almacenamiento (modo privado o cuota excedida)
    }
  }, []);

  const iniciarSesionLocal = useCallback(
    (datosUsuario) => {
      if (!datosUsuario) return;
      setUsuario(datosUsuario);
    },
    [setUsuario]
  );

  const cerrarSesion = useCallback(() => {
    setUsuario(null);
  }, [setUsuario]);

  const irARegistro = useCallback(() => {
    if (typeof onNavigate === "function") {
      onNavigate("/registro");
      return;
    }
    if (typeof window !== "undefined") {
      window.location.assign("/registro");
    }
  }, [onNavigate]);

  const value = {
    usuario,
    estaAutenticado: Boolean(usuario),
    setUsuario,
    iniciarSesionLocal,
    cerrarSesion,
    irARegistro,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/**
 * Hook de acceso al estado de autenticación actual.
 */
export function useAuth() {
  return useContext(AuthContext) || DEFAULT_AUTH_CONTEXT;
}

export default AuthContext;
