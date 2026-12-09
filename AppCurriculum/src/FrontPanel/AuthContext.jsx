import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from "react";
import { obtenerUsuarioActual, obtenerEstadoPlataformasUsuario } from "./chatTransport";

const STORAGE_KEY_USUARIO = "autoempleo_usuario";
const STORAGE_KEY_TOKEN = "autoempleo_token";

function leerUsuarioGuardado() {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY_USUARIO);
    if (!raw || raw === "undefined" || raw === "null") {
      window.localStorage.removeItem(STORAGE_KEY_USUARIO);
      return null;
    }
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    try {
      window.localStorage.removeItem(STORAGE_KEY_USUARIO);
    } catch {
      // Ignorar errores de almacenamiento
    }
    return null;
  }
}

function leerTokenGuardado() {
  if (typeof window === "undefined") return "";
  try {
    return window.localStorage.getItem(STORAGE_KEY_TOKEN) || "";
  } catch {
    return "";
  }
}

const DEFAULT_AUTH_CONTEXT = {
  usuario: null,
  token: "",
  estaAutenticado: false,
  setUsuario: () => {},
  refrescarUsuario: async () => null,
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
 * Proveedor global de estado de sesión/autenticación en el frontend.
 * Sincroniza usuario y token HMAC en `localStorage` y valida la sesión vigente contra MongoDB.
 */
export function AuthProvider({ children, onNavigate = null }) {
  const [usuario, setUsuarioState] = useState(leerUsuarioGuardado);
  const [token, setTokenState] = useState(leerTokenGuardado);
  const usuarioRef = useRef(usuario);
  const tokenRef = useRef(token);
  const ultimoSyncRef = useRef(0);
  usuarioRef.current = usuario;
  tokenRef.current = token;

  const setUsuario = useCallback((nuevoUsuario) => {
    setUsuarioState((prev) => {
      const resuelto = typeof nuevoUsuario === "function" ? nuevoUsuario(prev) : nuevoUsuario;
      const finalVal = resuelto || null;
      if (typeof window !== "undefined") {
        try {
          if (finalVal) {
            window.localStorage.setItem(STORAGE_KEY_USUARIO, JSON.stringify(finalVal));
          } else {
            window.localStorage.removeItem(STORAGE_KEY_USUARIO);
          }
        } catch {
          // Ignorar errores de almacenamiento
        }
      }
      return finalVal;
    });
  }, []);

  const setToken = useCallback((nuevoToken) => {
    const clean = (nuevoToken || "").trim();
    setTokenState(clean);
    if (typeof window === "undefined") return;
    try {
      if (clean) {
        window.localStorage.setItem(STORAGE_KEY_TOKEN, clean);
      } else {
        window.localStorage.removeItem(STORAGE_KEY_TOKEN);
      }
    } catch {
      // Ignorar errores de almacenamiento
    }
  }, []);

  const cerrarSesion = useCallback(() => {
    setUsuario(null);
    setToken("");
  }, [setUsuario, setToken]);

  useEffect(() => {
    const handleStorage = (e) => {
      if (e.key === STORAGE_KEY_USUARIO) {
        setUsuarioState(leerUsuarioGuardado());
      }
      if (e.key === STORAGE_KEY_TOKEN) {
        setTokenState(leerTokenGuardado());
      }
    };
    window.addEventListener("storage", handleStorage);
    return () => window.removeEventListener("storage", handleStorage);
  }, []);

  const refrescarUsuario = useCallback(
    async ({ forzar = true } = {}) => {
      const ahora = Date.now();
      const usrActual = usuarioRef.current;
      if (!forzar && ahora - ultimoSyncRef.current < 4000) {
        return usrActual;
      }
      const savedToken = leerTokenGuardado() || tokenRef.current;
      const uidActual = usrActual?.usuario_id;
      try {
        if (savedToken) {
          const res = await obtenerUsuarioActual(savedToken);
          if (res?.ok && res?.usuario) {
            ultimoSyncRef.current = Date.now();
            setUsuario(res.usuario);
            return res.usuario;
          }
        }
        if (uidActual) {
          const resPlat = await obtenerEstadoPlataformasUsuario(uidActual);
          if (resPlat?.ok) {
            ultimoSyncRef.current = Date.now();
            const merged = {
              ...(usuarioRef.current || {}),
              correo_vacantes: resPlat.correo_vacantes || usuarioRef.current?.correo_vacantes || "",
              plataformas_cuentas: resPlat.plataformas_cuentas || usuarioRef.current?.plataformas_cuentas || {},
              tiene_numero_documento: Boolean(resPlat.tiene_numero_documento),
              numero_documento_mascara: resPlat.numero_documento_mascara || "",
              tipo_documento: resPlat.tipo_documento || usuarioRef.current?.tipo_documento || "",
              nacionalidad: resPlat.nacionalidad || usuarioRef.current?.nacionalidad || "",
              genero: resPlat.genero || usuarioRef.current?.genero || "",
              fecha_nacimiento: resPlat.fecha_nacimiento || usuarioRef.current?.fecha_nacimiento || "",
              nombres: resPlat.nombres || usuarioRef.current?.nombres || "",
              apellidos: resPlat.apellidos || usuarioRef.current?.apellidos || "",
              provincia: resPlat.provincia || usuarioRef.current?.provincia || "",
              ciudad: resPlat.ciudad || usuarioRef.current?.ciudad || "",
            };
            setUsuario(merged);
            return merged;
          }
        }
      } catch (err) {
        if (err?.status === 401) {
          cerrarSesion();
          return null;
        }
      }
      return usrActual;
    },
    [setUsuario, cerrarSesion]
  );

  // Revalidar sesión contra MongoDB al montar y al volver a enfocar la pestaña
  useEffect(() => {
    const savedToken = leerTokenGuardado();
    if (!savedToken && !usuario?.usuario_id) return;

    refrescarUsuario({ forzar: true });
    const onFocus = () => {
      refrescarUsuario({ forzar: false });
    };
    window.addEventListener("focus", onFocus);
    return () => {
      window.removeEventListener("focus", onFocus);
    };
  }, [refrescarUsuario, usuario?.usuario_id]);

  const iniciarSesionLocal = useCallback(
    (datosUsuario, sessionToken = null) => {
      if (!datosUsuario) return;
      setUsuario(datosUsuario);
      if (sessionToken) {
        setToken(sessionToken);
      }
    },
    [setUsuario, setToken]
  );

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
    token,
    estaAutenticado: Boolean(usuario),
    setUsuario,
    refrescarUsuario,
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
