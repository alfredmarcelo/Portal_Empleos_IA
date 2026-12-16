import React from "react";
import "./Styles/main.css";
import TextInput from "./Components/TextInput.jsx";
import { MdArrowBackIosNew } from "react-icons/md";
import Map from "./Components/Map.jsx";
import { useTheme } from "./ThemeContext";
import Llm_chat from "./Llm_chat";
import {
  postToBackend,
  postChatPrompt,
  obtenerCurriculumsUsuario,
  obtenerCuotaChatUsuario,
  clasificarEntradaBuscador
} from "./chatTransport";
import {
  esVacanteNoExiste,
  guardarEstadoEjecucionAuto,
  listarEjecucionesAutoUsuario,
  obtenerEstadoNoExisteVacante,
  sincronizarTrabajosActivosUsuario,
  useVacantesEstadoSync,
} from "./vacantesEstadoCache";
import ChatAutoApplyCard, { useLoteAutoChatPolling } from "./Components/ChatAutoApplyCard.jsx";
import ChatVacanteStatusCard from "./Components/ChatVacanteStatusCard.jsx";
import ChatSearchResultsCard from "./Components/ChatSearchResultsCard.jsx";
import { useAuth } from "./AuthContext";
import LoadIndicator from "./Components/LoadIndicator.jsx";
import Markdown from 'react-markdown'
import TypewriterMarkdown from "./Components/TypewriterMarkdown.jsx";
import Vacantes_screen from "./Vacantes_screen";
import Apple_map from "./Components/Apple_map";
import doodleImage1 from "../assets/imagen1.jpg";
import doodleImage2 from "../assets/imagen2.jpg";
import doodleImage3 from "../assets/imagen3.jpg";
import { VscSend } from "react-icons/vsc";
import { TiDocumentText } from "react-icons/ti";
import { useState, useRef, useEffect } from "react";
import { FiArrowLeft, FiLoader, FiLock } from "react-icons/fi";
import { HiOutlineX } from "react-icons/hi";
import { SiRobotframework } from "react-icons/si";
import {
  normalizarVacantesBackend
} from "./Components/normalizadorFormatos.js";

// Estados de la aplicación
const SCREEN_STATES = {
  INPUT: "input",           // Pantalla inicial de búsqueda
  LOADING: "loading",       // Cargando resultados
  NO_RESULTS: "no_results", // Sin resultados
  RESULTS: "results",       // Mostrando resultados
  ASSISTANT: "assistant"    // Asistente Virtual dedicado
};

const SCREEN_STATES2 = {
  MAPA: "mapa",
  PAGINA: "pagina",
  OFERTA: "oferta"
}

function leerEstadoChatPersistido(uid) {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(`autoempleo_chat_state_${uid || "anon"}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    const conv = Array.isArray(parsed.conversation)
      ? parsed.conversation.map((m) => (m && typeof m === "object" ? { ...m, isNew: false } : m)).filter(Boolean)
      : [];
    const hist = Array.isArray(parsed.chatHistory) ? parsed.chatHistory : [];
    const lotes = parsed.lotesAutoChat && typeof parsed.lotesAutoChat === "object" ? parsed.lotesAutoChat : {};
    return { conversation: conv, chatHistory: hist, lotesAutoChat: lotes };
  } catch {
    return null;
  }
}

export default function Main() {
  const { mode } = useTheme();
  const { usuario, estaAutenticado } = useAuth();
  const usuarioId = usuario?.usuario_id || "";

  const estadoChatInicial = React.useMemo(() => leerEstadoChatPersistido(usuarioId), []);
  const [conversation, setConversation] = useState(() => estadoChatInicial?.conversation || []);
  const [humantext, setHumantext] = useState("");
  const [IA_chat_status, setIA_chat_status] = useState(false);
  const [iaStatusMessage, setIaStatusMessage] = useState("");
  const [chatHistory, setChatHistory] = useState(() => estadoChatInicial?.chatHistory || []);
  const [curriculumsUsuario, setCurriculumsUsuario] = useState([]);
  const [cvSeleccionado, setCvSeleccionado] = useState("automatico");
  const [lotesAutoChat, setLotesAutoChat] = useState(() => estadoChatInicial?.lotesAutoChat || {});
  const [cuotaChatBase, setCuotaChatBase] = useState(null);
  const iaTextContainerRef = useRef(null);
  const isSubmittingRef = useRef(false);
  const chatHydratedUidRef = useRef(usuarioId || "anon");
  const hasRealResultsRef = useRef(false);
  const ultimaBusquedaRealRef = useRef("");
  const syncVersion = useVacantesEstadoSync(usuarioId);

  useLoteAutoChatPolling(lotesAutoChat, setLotesAutoChat, usuarioId);

  const setClick_handle = () => {
    const prompt = humantext.trim();
    if (prompt !== "" && !IA_chat_status && !isSubmittingRef.current) {
      setHumantext("");
      handleFetch(prompt);
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      setClick_handle();
    }
  };

  const aplicarVacantesDeBusquedaChat = (vacantesPanel, meta = {}, textoResumen = "") => {
    const lista = normalizarVacantesBackend(
      vacantesPanel,
      (v) => !v.payload.no_existe && !esVacanteNoExiste(usuario, v, syncVersion)
    );
    if (lista.length === 0) return [];

    // Conservar el estado de conversación actual sin resetear el chat al actualizar la lista
    setConversation((prev) =>
      prev.some((m) => m?.isNew)
        ? prev.map((m) => (m?.isNew ? { ...m, isNew: false } : m))
        : prev
    );
    hasRealResultsRef.current = true;
    loadingMoreRef.current = false;
    searchEpochRef.current += 1;
    setPaginacionBusq({
      query: meta?.query || "",
      modoRapido: null,
      totalVacantes: lista.length,
      nextOffset: null,
      hasMore: false,
      loadingMore: false,
    });
    if (meta?.query) {
      ultimaBusquedaRealRef.current = meta.query;
      setInputText(meta.query);
    }
    setOfertas({
      IA_text: textoResumen || `Resultados encontrados para "${meta?.query || "tu búsqueda"}"`,
      Vacantes: lista
    });
    setOfertaSeleccionada(lista[0]);
    setHasSearched(true);
    setScreenState(SCREEN_STATES.RESULTS);
    setVerPagina(SCREEN_STATES2.OFERTA);
    setMobileResultsView("list");
    return lista;
  };

  const seleccionarVacanteDesdeChat = (vacObj, searchAct = null, respuestaTxt = "") => {
    if (!vacObj) return;
    let vacFinal = null;

    if (Array.isArray(searchAct?.vacantes_panel) && searchAct.vacantes_panel.length > 0) {
      const listaNorm = aplicarVacantesDeBusquedaChat(searchAct.vacantes_panel, searchAct, respuestaTxt);
      vacFinal =
        listaNorm.find(
          (v) =>
            (vacObj?.id != null && String(v?.id) === String(vacObj.id)) ||
            (vacObj?.vacante_id != null && String(v?.id) === String(vacObj.vacante_id)) ||
            ((vacObj?.payload?.URL || vacObj?.url || vacObj?.URL) &&
              v?.payload?.URL === (vacObj?.payload?.URL || vacObj?.url || vacObj?.URL))
        ) || listaNorm[0];
    }

    if (!vacFinal) {
      const [normVac] = normalizarVacantesBackend([vacObj], () => true);
      vacFinal = normVac || vacObj;
      const teniaResultados = hasRealResultsRef.current;
      hasRealResultsRef.current = true;
      setOfertas((prev) => {
        const prevList = teniaResultados && Array.isArray(prev?.Vacantes) ? prev.Vacantes : [];
        const yaExiste = prevList.some(
          (v) =>
            (vacFinal?.id != null && String(v?.id) === String(vacFinal.id)) ||
            (vacFinal?.payload?.URL && v?.payload?.URL === vacFinal.payload.URL)
        );
        const nextList = yaExiste ? prevList : [vacFinal, ...prevList];
        return {
          IA_text:
            teniaResultados && prev?.IA_text
              ? prev.IA_text
              : (respuestaTxt || "Vacante seleccionada desde el Asistente Virtual"),
          Vacantes: nextList
        };
      });
    }

    setOfertaSeleccionada(vacFinal);
    setremovercontexto(vacFinal);
    setHasSearched(true);
    setScreenState(SCREEN_STATES.RESULTS);
    setVerPagina(SCREEN_STATES2.OFERTA);
    setMobileResultsView("detail");
    setMobileChatOpen(false);
  };

  const handleFetch = async (mensajeUsuario, opcionesAuto = null) => {
    const promptToSend = mensajeUsuario || humantext.trim();
    if (!promptToSend || isSubmittingRef.current) return;

    const { sinContextoVacanteActual = false, ...opcionesChatBackend } = opcionesAuto || {};
    const usarContextoVacante = hasRealResultsRef.current && !sinContextoVacanteActual;

    isSubmittingRef.current = true;
    setIA_chat_status(true);

    // Contexto específico de la vacante seleccionada solo si ya hubo resultados reales
    const vacanteActiva =
      usarContextoVacante && removercontexto
        ? (removercontexto?.payload ? removercontexto : ofertaSeleccionada)
        : null;
    let contextoVacanteSeleccionada = "";

    if (vacanteActiva) {
      const p = vacanteActiva.payload || vacanteActiva;
      const telActivo = p.Telefono || p.Numero_Telefono || p.telefono || p.numero_telefono || "No especificado";
      const emailActivo = p.Email || p.email || "No especificado";
      contextoVacanteSeleccionada = `
Vacante específica actualmente seleccionada por el usuario para consultar:
- Puesto: ${p.Puesto || p.puesto || "No especificado"}
- Empresa: ${p.Nombre_Empresa || p.nombre_empresa || p.empresa || "Confidencial"}
- Ubicación: ${p.Ubicacion || p.ubicacion || "República Dominicana"}
- Modalidad: ${p.Modalidad || p.modalidad || "Presencial"}
- Sueldo: ${p.Sueldo || p.salario_mostrado || p.sueldo || "A convenir"}
- Horario: ${p.Horario || p.horario || "No especificado"}
- Teléfono / WhatsApp: ${telActivo}
- Correo / Email: ${emailActivo}
- Descripción: ${p.Descripcion || p.descripcion || "No especificada"}
- Requisitos: ${Array.isArray(p.Requisitos || p.requisitos) ? (p.Requisitos || p.requisitos).join(", ") : (p.Requisitos || p.requisitos || "No especificados")}
`;
    }

    // Contexto resumido de las vacantes actuales
    const contextoVacantes = usarContextoVacante
      ? ofertas?.Vacantes?.slice(0, 5).map(v => {
        const p = v.payload || v;
        const tel = p.Telefono || p.Numero_Telefono || p.telefono || p.numero_telefono || "No especificado";
        return `- ${p.Puesto || p.puesto} en ${p.Nombre_Empresa || p.empresa || "Confidencial"} (${p.Modalidad || "Presencial"}, ${p.Ubicacion || "RD"}, Sueldo: ${p.Sueldo || "A convenir"}, Tel: ${tel})`;
      }).join("\n") || ""
      : "";

    const systemPrompt = `Eres un asistente inteligente de búsqueda de empleo en República Dominicana integrado en la plataforma.
${contextoVacanteSeleccionada ? `${contextoVacanteSeleccionada}\nPrioriza responder considerando los detalles de la vacante seleccionada arriba.` : "El usuario no tiene una vacante individual seleccionada actualmente."}

Contexto general de vacantes disponibles:
${contextoVacantes}

Instrucciones:
1. Responde de forma concisa, útil y profesional en español a las consultas del usuario sobre las vacantes o postulación.
2. Si el usuario consulta sobre datos de contacto, teléfono o WhatsApp de la vacante, proporciónale la información disponible con claridad.
3. REGLA ESTRICTA DE CONFIDENCIALIDAD DEL SISTEMA: Tienes terminantemente prohibido dar información sobre el sistema interno en el que funcionas (servicios, clases, funciones, infraestructura técnica, bases de datos o código). Si te preguntan sobre aspectos técnicos o funcionamiento interno del sistema, responde amablemente que eres un asistente virtual enfocado exclusivamente en la orientación laboral y búsqueda de empleo.`;

    // Limitar el historial a los últimos 4 mensajes para optimizar el tiempo de respuesta de Ollama
    const historialReciente = chatHistory.slice(-4);

    const nuevosMensajes = [
      ...historialReciente,
      { role: "user", content: promptToSend }
    ];

    // Agregar la burbuja del usuario a la conversación y desactivar botones de preguntas previas
    setConversation(prev => {
      const basePrev =
        prev.length === 0 && usarContextoVacante && ofertas?.IA_text
          ? [{ role: "assistant", content: ofertas.IA_text, isNew: false }]
          : prev;
      return [
        ...basePrev.map((m) => {
          let updated = m?.isNew ? { ...m, isNew: false } : m;
          if (updated?.autoApplyAction?.tipo === "preguntar_alcance_cv" && !updated.autoApplyAction.respondido) {
            updated = { ...updated, autoApplyAction: { ...updated.autoApplyAction, respondido: true } };
          }
          return updated;
        }),
        { role: "user", content: promptToSend }
      ];
    });

    setIaStatusMessage(Object.keys(opcionesChatBackend).length > 0 ? "Planificando y automatizando vacantes..." : "Buscando...");
    try {
      const data = await postChatPrompt({
        ususario_respuesta: promptToSend,
        chatInput: promptToSend,
        prompt: promptToSend,
        contexto_vacante: contextoVacanteSeleccionada,
        vacante: vacanteActiva ? (vacanteActiva.payload || vacanteActiva) : null,
        usuario_id: usuarioId || undefined,
        cv_id: cvSeleccionado || "automatico",
        ...opcionesChatBackend,
        system_prompt: systemPrompt,
        messages: [
          { role: "system", content: systemPrompt },
          ...nuevosMensajes
        ],
      }, setIaStatusMessage);

      const respuesta = data?.message?.content || data?.response || data?.output || data?.IA_text || "No se obtuvo respuesta del modelo.";
      const autoApplyAction = data?.auto_apply_action || null;
      if (data?.auto_quota) {
        setCuotaChatBase(data.auto_quota);
      }
      const searchActionRaw = data?.search_action || null;
      let searchAction = null;

      if (searchActionRaw?.tipo === "resultados_busqueda" && Array.isArray(searchActionRaw.vacantes_panel)) {
        const listaNormalizada = aplicarVacantesDeBusquedaChat(
          searchActionRaw.vacantes_panel,
          searchActionRaw,
          respuesta
        );
        if (listaNormalizada.length > 0) {
          searchAction = {
            ...searchActionRaw,
            vacantes_panel: listaNormalizada
          };
        }
      }

      if (autoApplyAction?.tipo === "lote_iniciado" && Array.isArray(autoApplyAction.jobs)) {
        const fechaHoyLote = new Date().toLocaleDateString("en-CA", { timeZone: "America/Santo_Domingo" });
        setLotesAutoChat((prev) => {
          const next = { ...prev };
          for (const j of autoApplyAction.jobs) {
            if (!j?.job_id) continue;
            next[j.job_id] = { ...j, _fecha_local: fechaHoyLote };
            guardarEstadoEjecucionAuto(
              usuarioId,
              {
                idOferta: j.id_oferta,
                urlOferta: j.url_oferta,
                urlPostular: j.url_postular || "",
                puesto: j.puesto,
                empresa: j.empresa,
                portal: j.nombre_portal
              },
              {
                estadoAuto: "running",
                jobId: j.job_id,
                vacante_key: j.vacante_key || "",
                mensajeAuto: j.etapa || "En cola..."
              }
            );
          }
          return next;
        });
        if (usuarioId) {
          sincronizarTrabajosActivosUsuario(usuarioId);
        }
        if (!hasRealResultsRef.current) {
          const vacantesDeLote = normalizarVacantesBackend(
            autoApplyAction.jobs.map((j) => j?.vacante_obj).filter(Boolean),
            (v) => !v.payload.no_existe && !esVacanteNoExiste(usuario, v, syncVersion)
          );
          if (vacantesDeLote.length > 0) {
            hasRealResultsRef.current = true;
            setOfertas({ IA_text: respuesta, Vacantes: vacantesDeLote });
            setOfertaSeleccionada(vacantesDeLote[0]);
          }
        }
      }

      setChatHistory([
        ...nuevosMensajes,
        { role: "assistant", content: respuesta }
      ]);

      // Agregar la burbuja de la IA con la animación activada (isNew: true)
      setConversation(prev => [
        ...prev,
        { role: "assistant", content: respuesta, isNew: true, autoApplyAction, searchAction }
      ]);
    } catch (error) {
      console.error("Error al conectar con Ollama:", error);
      const msgRespaldo = "El asistente continúa analizando las opciones disponibles. Puedes reenviar tu consulta o preguntar sobre otra vacante seleccionada.";
      setConversation(prev => [
        ...prev,
        { role: "assistant", content: msgRespaldo, isNew: true }
      ]);
    } finally {
      isSubmittingRef.current = false;
      setIA_chat_status(false);
      setIaStatusMessage("");
    }
  };

  const busquedarapidaitems = [
    "Desarrollador Full Stack React / Node.js",
    "Ingeniero de Redes y Telecomunicaciones",
    "Especialista en Ciberseguridad & SOC",
    "Diseñador UI/UX & Producto Digital"
  ];

  // Datos de prueba para simular la respuesta del backend
  const mockVacantes = [
    {
      id: 1,
      puesto: "Desarrollador Full Stack React / Node.js",
      modalidad: "Remoto",
      sueldo: "65,000 DOP",
      horario: "Lunes a Viernes, 9am - 5pm",
      ubicacion: "Santo Domingo",
      descripcion: "Buscamos un Desarrollador Full Stack con experiencia en React, Node.js y bases de datos relacionales y no relacionales. Participarás en la arquitectura, desarrollo de APIs y optimización de aplicaciones web.",
      beneficios: [
        "Seguro médico privado complementario",
        "Trabajo 100% remoto con horario flexible",
        "Bono anual por desempeño",
        "Presupuesto para cursos y certificaciones"
      ],
      requisitos: [
        "Mínimo 2 años de experiencia desarrollando con React y Node.js",
        "Conocimientos sólidos en bases de datos SQL y NoSQL",
        "Experiencia en consumo y creación de APIs RESTful",
        "Manejo de control de versiones con Git y metodologías ágiles"
      ],
      payload: {
        Puesto: "Desarrollador Full Stack React / Node.js",
        Modalidad: "Remoto",
        Sueldo: "65,000 DOP",
        Horario: "Lunes a Viernes, 9am - 5pm",
        Ubicacion: "Santo Domingo",
        Descripcion: "Buscamos un Desarrollador Full Stack con experiencia en React, Node.js y bases de datos relacionales y no relacionales. Participarás en la arquitectura, desarrollo de APIs y optimización de aplicaciones web.",
        Beneficios: [
          "Seguro médico privado complementario",
          "Trabajo 100% remoto con horario flexible",
          "Bono anual por desempeño",
          "Presupuesto para cursos y certificaciones"
        ],
        Requisitos: [
          "Mínimo 2 años de experiencia desarrollando con React y Node.js",
          "Conocimientos sólidos en bases de datos SQL y NoSQL",
          "Experiencia en consumo y creación de APIs RESTful",
          "Manejo de control de versiones con Git y metodologías ágiles"
        ],
        Direccion: "Av. Winston Churchill, Piantini, Santo Domingo",
        Nombre_Empresa: "Tech Dominicana Labs",
        Numero_Telefono: "809-555-0142",
        Email: "talento@techdominicana.do",
        latitud: 18.4740,
        longitud: -69.9360,
        fecha_publicacion: "2026-09-25"
      }
    },
    {
      id: 2,
      puesto: "Ingeniero de Redes y Telecomunicaciones",
      modalidad: "Presencial",
      sueldo: "55,000 DOP",
      horario: "Lunes a Viernes, 8am - 5pm",
      ubicacion: "Santiago",
      descripcion: "Empresa líder en telecomunicaciones solicita Ingeniero de Redes con certificación CCNA o equivalente. Responsable de configuración de switches, routers, firewalls y monitoreo de enlaces.",
      beneficios: [
        "Seguro de salud para dependientes directos",
        "Plan de bonificación trimestral",
        "Flota corporativa y subsidio de combustible",
        "Oportunidad de desarrollo y crecimiento profesional"
      ],
      requisitos: [
        "Grado universitario en Ingeniería Telemática, Redes o carreras afines",
        "Certificación Cisco CCNA o equivalente vigente",
        "Experiencia mínima de 2 años en administración de switches y routers",
        "Disponibilidad para guardias de soporte técnico y monitoreo"
      ],
      payload: {
        Puesto: "Ingeniero de Redes y Telecomunicaciones",
        Modalidad: "Presencial",
        Sueldo: "55,000 DOP",
        Horario: "Lunes a Viernes, 8am - 5pm",
        Ubicacion: "Santiago",
        Descripcion: "Empresa líder en telecomunicaciones solicita Ingeniero de Redes con certificación CCNA o equivalente. Responsable de configuración de switches, routers, firewalls y monitoreo de enlaces.",
        Beneficios: [
          "Seguro de salud para dependientes directos",
          "Plan de bonificación trimestral",
          "Flota corporativa y subsidio de combustible",
          "Oportunidad de desarrollo y crecimiento profesional"
        ],
        Requisitos: [
          "Grado universitario en Ingeniería Telemática, Redes o carreras afines",
          "Certificación Cisco CCNA o equivalente vigente",
          "Experiencia mínima de 2 años en administración de switches y routers",
          "Disponibilidad para guardias de soporte técnico y monitoreo"
        ],
        Direccion: "Av. 27 de Febrero, Santiago de los Caballeros",
        Nombre_Empresa: "Telecomunicaciones del Cibao",
        Numero_Telefono: "809-582-9900",
        Email: "empleos@telecomcibao.com.do",
        latitud: 19.4517,
        longitud: -70.6970,
        fecha_publicacion: "2026-09-24"
      }
    },
    {
      id: 3,
      puesto: "Especialista en Ciberseguridad & SOC",
      modalidad: "Híbrido",
      sueldo: "80,000 DOP",
      horario: "Lunes a Viernes, 9am - 6pm",
      ubicacion: "Distrito Nacional",
      descripcion: "Entidad financiera busca analista de seguridad para centro de operaciones SOC, monitoreo de amenazas, análisis de vulnerabilidades y respuesta a incidentes de seguridad de la información.",
      beneficios: [
        "Plan de pensiones complementario",
        "2 días de teletrabajo a la semana",
        "Seguro médico internacional",
        "Bono anual de hasta 2 salarios"
      ],
      requisitos: [
        "Licenciatura en Informática, Ciberseguridad o Ingeniería de Sistemas",
        "Experiencia comprobable en análisis de incidentes de seguridad y SIEM",
        "Certificaciones como CompTIA Security+, CEH o equivalentes",
        "Conocimiento en normativas de seguridad ISO 27001"
      ],
      payload: {
        Puesto: "Especialista en Ciberseguridad & SOC",
        Modalidad: "Híbrido",
        Sueldo: "80,000 DOP",
        Horario: "Lunes a Viernes, 9am - 6pm",
        Ubicacion: "Distrito Nacional",
        Descripcion: "Entidad financiera busca analista de seguridad para centro de operaciones SOC, monitoreo de amenazas, análisis de vulnerabilidades y respuesta a incidentes de seguridad de la información.",
        Beneficios: [
          "Plan de pensiones complementario",
          "2 días de teletrabajo a la semana",
          "Seguro médico internacional",
          "Bono anual de hasta 2 salarios"
        ],
        Requisitos: [
          "Licenciatura en Informática, Ciberseguridad o Ingeniería de Sistemas",
          "Experiencia comprobable en análisis de incidentes de seguridad y SIEM",
          "Certificaciones como CompTIA Security+, CEH o equivalentes",
          "Conocimiento en normativas de seguridad ISO 27001"
        ],
        Direccion: "Av. Abraham Lincoln, Bella Vista, Distrito Nacional",
        Nombre_Empresa: "Banco Digital Caribe",
        Numero_Telefono: "809-567-8899",
        Email: "seleccion@bancodigitalcaribe.do",
        latitud: 18.4550,
        longitud: -69.9500,
        fecha_publicacion: "2026-09-23"
      }
    },
    {
      id: 4,
      puesto: "Diseñador UI/UX & Producto Digital",
      modalidad: "Remoto",
      sueldo: "48,000 DOP",
      horario: "Lunes a Viernes, 9am - 5pm",
      ubicacion: "Santo Domingo",
      descripcion: "Diseño de interfaces intuitivas en Figma, creación de design systems, prototipado interactivo y pruebas de usabilidad con usuarios reales para plataformas web y móviles.",
      beneficios: [
        "Horario flexible",
        "Equipo MacBook Pro proporcionado",
        "Días adicionales libres remunerados"
      ],
      requisitos: [
        "Portafolio de proyectos UI/UX comprobable con casos de estudio",
        "Dominio avanzado de Figma, diseño de componentes y Design Systems",
        "Experiencia en investigación con usuarios y pruebas de usabilidad",
        "Capacidad de comunicación asertiva con equipos de frontend"
      ],
      payload: {
        Puesto: "Diseñador UI/UX & Producto Digital",
        Modalidad: "Remoto",
        Sueldo: "48,000 DOP",
        Horario: "Lunes a Viernes, 9am - 5pm",
        Ubicacion: "Santo Domingo",
        Descripcion: "Diseño de interfaces intuitivas en Figma, creación de design systems, prototipado interactivo y pruebas de usabilidad con usuarios reales para plataformas web y móviles.",
        Beneficios: [
          "Horario flexible",
          "Equipo MacBook Pro proporcionado",
          "Días adicionales libres remunerados"
        ],
        Requisitos: [
          "Portafolio de proyectos UI/UX comprobable con casos de estudio",
          "Dominio avanzado de Figma, diseño de componentes y Design Systems",
          "Experiencia en investigación con usuarios y pruebas de usabilidad",
          "Capacidad de comunicación asertiva con equipos de frontend"
        ],
        Direccion: "Ensanche Naco, Santo Domingo",
        Nombre_Empresa: "Agencia Pixel Creativa",
        Numero_Telefono: "809-222-3344",
        Email: "jobs@pixelcreativa.do",
        latitud: 18.4764,
        longitud: -69.9270,
        fecha_publicacion: "2026-09-22"
      }
    },
    {
      id: 5,
      puesto: "Analista de Operaciones & Logística",
      modalidad: "Presencial",
      sueldo: "45,000 DOP",
      horario: "Lunes a Viernes, 8am - 5pm",
      ubicacion: "República Dominicana",
      descripcion: "Importante empresa líder del sector solicita Analista de Operaciones y Logística. Este proceso de selección se maneja bajo confidencialidad empresarial.",
      beneficios: [
        "Seguro de salud complementario",
        "Almuerzo corporativo subsidiado",
        "Bono por cumplimiento de metas trimestrales"
      ],
      requisitos: [
        "Licenciatura en Administración, Ingeniería Industrial o afines",
        "Manejo intermedio/avanzado de hojas de cálculo y ERP",
        "Mínimo 1 año de experiencia en gestión de inventarios y logística"
      ],
      payload: {
        Puesto: "Analista de Operaciones & Logística",
        Modalidad: "Presencial",
        Sueldo: "45,000 DOP",
        Horario: "Lunes a Viernes, 8am - 5pm",
        Ubicacion: "República Dominicana",
        Descripcion: "Importante empresa líder del sector solicita Analista de Operaciones y Logística. Este proceso de selección se maneja bajo confidencialidad empresarial.",
        Beneficios: [
          "Seguro de salud complementario",
          "Almuerzo corporativo subsidiado",
          "Bono por cumplimiento de metas trimestrales"
        ],
        Requisitos: [
          "Licenciatura en Administración, Ingeniería Industrial o afines",
          "Manejo intermedio/avanzado de hojas de cálculo y ERP",
          "Mínimo 1 año de experiencia en gestión de inventarios y logística"
        ],
        Direccion: "No especificada (Confidencial)",
        Nombre_Empresa: "Empresa Confidencial",
        Numero_Telefono: "809-555-0100",
        Email: "seleccion@confidencialrd.com",
        latitud: null,
        longitud: null,
        ubicacion_exacta: false,
        fecha_publicacion: "2026-09-21"
      }
    }
  ];

  const mockRespuestaBackend = {
    IA_text: `### Resultados de la Búsqueda 🎯
Hemos identificado las **mejores oportunidades de empleo** disponibles según tu búsqueda:
- **Desarrollador Full Stack**: 100% remoto, excelentes beneficios y tecnologías modernas (React y Node.js).
- **Ingeniero de Redes y Telecomunicaciones**: Puesto presencial en Santiago para gestión de infraestructura empresarial.
- **Especialista en Ciberseguridad & SOC**: Modelo híbrido en el Distrito Nacional para análisis de seguridad y monitoreo.
- **Diseñador UI/UX**: Enfoque en diseño de interfaces y prototipado para productos digitales.

💡 *Selecciona cualquier vacante en la lista para ver la ubicación en el mapa, cálculo de distancia, sueldo y aplicar.*`,
    Vacantes: mockVacantes
  };

  // Estados
  const [inputText, setInputText] = React.useState("");
  const [screenState, setScreenState] = React.useState(SCREEN_STATES.INPUT);
  const [hasSearched, setHasSearched] = React.useState(false);
  const [isSearching, setIsSearching] = React.useState(false);
  const [ofertas, setOfertas] = React.useState(mockRespuestaBackend);
  const [IAButton, setIAButton] = React.useState(false);
  const [verPagina, setVerPagina] = React.useState(SCREEN_STATES2.OFERTA);
  const [ofertaSeleccionada, setOfertaSeleccionada] = React.useState(mockVacantes[0]);
  const [IA_text, setIA_text] = React.useState(null);
  const [removercontexto, setremovercontexto] = React.useState(ofertaSeleccionada);
  const [mobileResultsView, setMobileResultsView] = React.useState("list");
  const [mobileChatOpen, setMobileChatOpen] = React.useState(false);
  const [assistantPromptReq, setAssistantPromptReq] = React.useState(null);
  const [paginacionBusq, setPaginacionBusq] = React.useState({
    query: "",
    modoRapido: null,
    totalVacantes: 0,
    nextOffset: null,
    hasMore: false,
    loadingMore: false,
  });
  const searchingListRef = useRef(null);
  const searchEpochRef = useRef(0);
  const loadingMoreRef = useRef(false);

  // Cerrar overlay móvil automáticamente si el viewport vuelve a escritorio
  useEffect(() => {
    if (typeof window === "undefined") return;
    const mq = window.matchMedia("(max-width: 820px)");
    const onChange = (e) => {
      if (!e.matches) {
        setMobileChatOpen(false);
      }
    };
    if (mq.addEventListener) {
      mq.addEventListener("change", onChange);
      return () => mq.removeEventListener("change", onChange);
    }
    mq.addListener(onChange);
    return () => mq.removeListener(onChange);
  }, []);

  // Hidratar y persistir estado del chat por usuario sin reiniciarlo al buscar nuevas vacantes
  useEffect(() => {
    const uidKey = usuarioId || "anon";
    if (chatHydratedUidRef.current !== uidKey) {
      chatHydratedUidRef.current = uidKey;
      const guardado = leerEstadoChatPersistido(uidKey);
      if (guardado && (guardado.conversation.length > 0 || Object.keys(guardado.lotesAutoChat).length > 0)) {
        setConversation(guardado.conversation);
        setChatHistory(guardado.chatHistory);
        setLotesAutoChat(guardado.lotesAutoChat);
      }
    }
  }, [usuarioId]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const uidKey = usuarioId || "anon";
      const convPersist = conversation.map((m) => (m && typeof m === "object" ? { ...m, isNew: false } : m));
      window.sessionStorage.setItem(
        `autoempleo_chat_state_${uidKey}`,
        JSON.stringify({
          conversation: convPersist,
          chatHistory: chatHistory.slice(-12),
          lotesAutoChat
        })
      );
    } catch {
      // Ignorar si sessionStorage no está disponible
    }
  }, [conversation, chatHistory, lotesAutoChat, usuarioId]);

  const totalDoneLoteChat = Object.values(lotesAutoChat || {}).filter((j) => j?.status === "done").length;

  useEffect(() => {
    let activo = true;
    if (!estaAutenticado || !usuarioId) {
      setCuotaChatBase(null);
      return;
    }
    obtenerCuotaChatUsuario(usuarioId)
      .then((res) => {
        if (activo && res?.ok) {
          setCuotaChatBase(res);
        }
      })
      .catch(() => { });
    return () => {
      activo = false;
    };
  }, [estaAutenticado, usuarioId, totalDoneLoteChat]);

  const fechaHoyChat = new Date().toLocaleDateString("en-CA", { timeZone: "America/Santo_Domingo" });
  const limiteChatInfo = React.useMemo(() => {
    const limite = Number(cuotaChatBase?.limite || 5);
    const mapaPorJob = {};

    for (const item of cuotaChatBase?.items || []) {
      if (!item?.job_id) continue;
      mapaPorJob[String(item.job_id)] = {
        status: item.status || "running",
        ok: item.ok,
      };
    }

    for (const j of Object.values(lotesAutoChat || {})) {
      if (!j?.job_id) continue;
      const jId = String(j.job_id);
      const esDeHoy = !j._fecha_local || j._fecha_local === fechaHoyChat;
      if (!esDeHoy && !mapaPorJob[jId]) continue;
      mapaPorJob[jId] = {
        status: j.status || "queued",
        ok: j.ok,
      };
    }

    let exitosas = 0;
    let enCurso = 0;
    let errores = 0;
    for (const entry of Object.values(mapaPorJob)) {
      if (entry.status === "done") {
        if (entry.ok === true) exitosas += 1;
        else errores += 1;
      } else {
        enCurso += 1;
      }
    }

    const usadasReal = exitosas + enCurso;
    const usadas = Math.min(limite, usadasReal);
    const restantes = Math.max(0, limite - usadasReal);
    return { limite, usadas, usadasReal, exitosas, enCurso, errores, restantes };
  }, [cuotaChatBase, lotesAutoChat, fechaHoyChat]);

  // Inicializar mensaje de bienvenida del chat SOLO una vez en la primera búsqueda cuando está vacío
  useEffect(() => {
    if (hasSearched && ofertas?.IA_text && conversation.length === 0) {
      setConversation([{ role: "assistant", content: ofertas.IA_text, isNew: false }]);
    }
  }, [hasSearched, ofertas, conversation.length]);

  // Sincronizar el contexto del chat cuando se selecciona una nueva oferta
  useEffect(() => {
    if (ofertaSeleccionada) {
      setremovercontexto(ofertaSeleccionada);
    }
  }, [ofertaSeleccionada]);

  // Auto-scroll del contenedor de texto cuando hay respuestas nuevas o al volver a resultados con chat activo
  useEffect(() => {
    if (!iaTextContainerRef.current) return;
    if (conversation.length > 1 || Object.keys(lotesAutoChat || {}).length > 0 || IA_chat_status) {
      iaTextContainerRef.current.scrollTop = iaTextContainerRef.current.scrollHeight;
    }
  }, [conversation, IA_chat_status, screenState, lotesAutoChat]);

  // Cargar lista de currículums del usuario autenticado para el selector del chat
  useEffect(() => {
    let activo = true;
    const cargarCurriculums = async () => {
      if (!estaAutenticado || !usuarioId) {
        if (activo) {
          setCurriculumsUsuario([]);
          setCvSeleccionado("automatico");
        }
        return;
      }
      try {
        const res = await obtenerCurriculumsUsuario(usuarioId);
        if (!activo) return;
        const lista = Array.isArray(res?.curriculums) ? res.curriculums : [];
        setCurriculumsUsuario(lista);
        setCvSeleccionado((prev) =>
          prev === "automatico" || lista.some((cv) => String(cv?.id) === String(prev))
            ? prev
            : "automatico"
        );
      } catch (err) {
        console.warn("[Portal IA] No se pudieron cargar los currículums del usuario:", err?.message || err);
      }
    };

    cargarCurriculums();
    window.addEventListener("autoempleo:curriculums-updated", cargarCurriculums);
    window.addEventListener("focus", cargarCurriculums);
    return () => {
      activo = false;
      window.removeEventListener("autoempleo:curriculums-updated", cargarCurriculums);
      window.removeEventListener("focus", cargarCurriculums);
    };
  }, [estaAutenticado, usuarioId, usuario?.curriculums_ids?.length]);

  // Escuchar evento del logo para regresar suavemente al estado inicial
  React.useEffect(() => {
    const handleReset = () => {
      hasRealResultsRef.current = false;
      ultimaBusquedaRealRef.current = "";
      setAssistantPromptReq(null);
      setHasSearched(false);
      setIsSearching(false);
      setScreenState(SCREEN_STATES.INPUT);
      setInputText("");
      setMobileResultsView("list");
      setMobileChatOpen(false);
    };
    window.addEventListener("reset-home-search", handleReset);
    return () => window.removeEventListener("reset-home-search", handleReset);
  }, []);

  // Handler para iniciar búsqueda o abrir el Asistente Virtual si es una petición específica para el chat
  const handleSearch = (customQuery, opts = {}) => {
    const esTarjetaRapida = typeof customQuery === "string";
    const query = (esTarjetaRapida ? customQuery : inputText).trim();
    const modoRapido = opts?.modoRapido || null;
    if (esTarjetaRapida) {
      setInputText(customQuery);
    }

    if (!esTarjetaRapida && query && clasificarEntradaBuscador(query) === "chat_ia") {
      setIsSearching(false);
      setHasSearched(hasRealResultsRef.current);
      setMobileChatOpen(false);
      setInputText(ultimaBusquedaRealRef.current || "");
      setAssistantPromptReq({ id: Date.now(), prompt: query });
      setScreenState(SCREEN_STATES.ASSISTANT);
      return;
    }

    // Evitar que mensajes anteriores vuelvan a animarse si se recambia de pantalla, sin borrar la conversación
    setConversation((prev) =>
      prev.some((m) => m?.isNew)
        ? prev.map((m) => (m?.isNew ? { ...m, isNew: false } : m))
        : prev
    );
    // Activar inmediatamente el desplazamiento hacia arriba y estado de carga
    setHasSearched(true);
    setIsSearching(true);
    setScreenState(SCREEN_STATES.LOADING);
    setMobileResultsView("list");
    setMobileChatOpen(false);
    fetchResultados(query, { modoRapido });
  };

  // Fetch real al backend para obtener los resultados de las vacantes
  const fetchResultados = async (queryTexto, { modoRapido = null } = {}) => {
    const query = queryTexto && queryTexto.trim() ? queryTexto.trim() : (inputText.trim() || "desarrollador");
    const epoch = ++searchEpochRef.current;
    loadingMoreRef.current = false;
    setPaginacionBusq({
      query,
      modoRapido,
      totalVacantes: 0,
      nextOffset: null,
      hasMore: false,
      loadingMore: false,
    });

    try {
      const resData = await postToBackend("/pruebas_frontend/", {
        prompt: query,
        usuario_id: usuarioId || "",
        cv_id: cvSeleccionado || "automatico",
        offset: 0,
        limit: 30,
        ...(modoRapido ? { modo_rapido: modoRapido } : {}),
      });
      if (epoch !== searchEpochRef.current) return;
      console.log("Respuesta recibida del backend:", resData);

      if (!resData || resData.datos === "Vacio" || !resData.datos) {
        const qLower = query.toLowerCase();
        // Si coincide con alguna tarjeta o término demo, usar las vacantes demo para visualizar Vacantes_screen
        if (
          qLower.includes("vacante") ||
          qLower.includes("santo domingo") ||
          qLower.includes("pagada") ||
          qLower.includes("desarrollador") ||
          qLower.includes("react") ||
          qLower.includes("full") ||
          qLower.includes("redes") ||
          qLower.includes("ciber") ||
          qLower.includes("diseñador")
        ) {
          setOfertas(mockRespuestaBackend);
          setOfertaSeleccionada(mockVacantes[0]);
          setScreenState(SCREEN_STATES.RESULTS);
          setVerPagina(SCREEN_STATES2.OFERTA);
        } else {
          setScreenState(SCREEN_STATES.NO_RESULTS);
        }
        setIsSearching(false);
        return;
      }

      const payloadDatos = resData.datos;
      const vacantesRaw = payloadDatos.Vacantes || payloadDatos.vacantes || [];

      if (!Array.isArray(vacantesRaw) || vacantesRaw.length === 0) {
        setScreenState(SCREEN_STATES.NO_RESULTS);
        setIsSearching(false);
        return;
      }

      // Normalizar y excluir cualquier vacante detectada como cerrada o inexistente
      const vacantesFormateadas = normalizarVacantesBackend(
        vacantesRaw,
        (v) => !v.payload.no_existe && !esVacanteNoExiste(usuario, v, syncVersion)
      );

      if (vacantesFormateadas.length === 0) {
        setScreenState(SCREEN_STATES.NO_RESULTS);
        setIsSearching(false);
        return;
      }

      const nuevaRespuesta = {
        IA_text: payloadDatos.IA_text || `### Resultados de la Búsqueda 🎯\n\nHemos identificado **${vacantesFormateadas.length} vacantes** disponibles para tu búsqueda de **${query}**.\n\n💡 *Selecciona cualquier vacante en la lista para ver la ubicación en el mapa, cálculo de distancia, sueldo y aplicar.*`,
        Vacantes: vacantesFormateadas
      };

      hasRealResultsRef.current = true;
      ultimaBusquedaRealRef.current = query;
      setPaginacionBusq({
        query,
        modoRapido: payloadDatos.modo_rapido || modoRapido || null,
        totalVacantes: Number(payloadDatos.total_vacantes ?? vacantesFormateadas.length),
        nextOffset: payloadDatos.next_offset ?? null,
        hasMore: Boolean(payloadDatos.has_more && payloadDatos.next_offset != null),
        loadingMore: false,
      });
      if (searchingListRef.current) {
        searchingListRef.current.scrollTop = 0;
      }
      setOfertas(nuevaRespuesta);
      setOfertaSeleccionada(vacantesFormateadas[0]);
      setScreenState(SCREEN_STATES.RESULTS);
      setVerPagina(SCREEN_STATES2.OFERTA);
      setIsSearching(false);
    } catch (error) {
      if (epoch !== searchEpochRef.current) return;
      console.error("Error al obtener vacantes del backend:", error);
      // Fallback a datos mock si el backend no responde
      setOfertas(mockRespuestaBackend);
      setOfertaSeleccionada(mockVacantes[0]);
      setScreenState(SCREEN_STATES.RESULTS);
      setVerPagina(SCREEN_STATES2.OFERTA);
      setIsSearching(false);
    }
  };

  const cargarMasVacantes = async () => {
    if (loadingMoreRef.current || !paginacionBusq.hasMore || paginacionBusq.nextOffset == null) {
      return;
    }
    const epoch = searchEpochRef.current;
    loadingMoreRef.current = true;
    setPaginacionBusq((prev) => ({ ...prev, loadingMore: true }));

    try {
      const resData = await postToBackend("/pruebas_frontend/", {
        prompt: paginacionBusq.query,
        usuario_id: usuarioId || "",
        cv_id: cvSeleccionado || "automatico",
        offset: paginacionBusq.nextOffset,
        limit: 30,
        ...(paginacionBusq.modoRapido ? { modo_rapido: paginacionBusq.modoRapido } : {}),
      });
      if (epoch !== searchEpochRef.current) return;

      const payloadDatos = resData?.datos;
      const vacantesRaw = payloadDatos && typeof payloadDatos === "object"
        ? (payloadDatos.Vacantes || payloadDatos.vacantes || [])
        : [];
      const nuevas = Array.isArray(vacantesRaw)
        ? normalizarVacantesBackend(
            vacantesRaw,
            (v) => !v.payload.no_existe && !esVacanteNoExiste(usuario, v, syncVersion)
          )
        : [];

      if (nuevas.length > 0) {
        setOfertas((prev) => {
          const prevLista = Array.isArray(prev?.Vacantes) ? prev.Vacantes : [];
          const idsVistos = new Set(
            prevLista.map((v) => String(v?.id || v?.payload?.id_oferta || v?.payload?.URL || ""))
          );
          const unicas = nuevas.filter((v) => {
            const k = String(v?.id || v?.payload?.id_oferta || v?.payload?.URL || "");
            if (!k || idsVistos.has(k)) return false;
            idsVistos.add(k);
            return true;
          });
          return {
            ...prev,
            Vacantes: [...prevLista, ...unicas],
          };
        });
      }

      setPaginacionBusq((prev) => ({
        ...prev,
        totalVacantes: Number(payloadDatos?.total_vacantes ?? prev.totalVacantes),
        nextOffset: payloadDatos?.next_offset ?? null,
        hasMore: Boolean(payloadDatos?.has_more && payloadDatos?.next_offset != null),
        loadingMore: false,
      }));
    } catch (err) {
      if (epoch !== searchEpochRef.current) return;
      console.warn("[Portal IA] No se pudieron cargar más vacantes:", err?.message || err);
      setPaginacionBusq((prev) => ({ ...prev, loadingMore: false }));
    } finally {
      if (epoch === searchEpochRef.current) {
        loadingMoreRef.current = false;
      }
    }
  };

  const handleListaVacantesScroll = (e) => {
    const el = e.currentTarget;
    if (!el || loadingMoreRef.current || !paginacionBusq.hasMore) return;
    if (el.scrollTop + el.clientHeight >= el.scrollHeight - 160) {
      cargarMasVacantes();
    }
  };

  const renderOfertas = () => {
    switch (verPagina) {
      case SCREEN_STATES2.OFERTA:
        return (
          <div id="Job-Search-Frame2">
            {ofertaSeleccionada ? (
              <Vacantes_screen ofertaSeleccionada={ofertaSeleccionada} cvSeleccionado={cvSeleccionado} />
            ) : (
              "Selecciona una oferta para verla aquí"
            )}
          </div>
        );
      case SCREEN_STATES2.PAGINA: {
        const estadoInexPag = ofertaSeleccionada && esVacanteNoExiste(usuario, ofertaSeleccionada, syncVersion)
          ? obtenerEstadoNoExisteVacante(usuario, ofertaSeleccionada, syncVersion)
          : null;
        if (estadoInexPag) {
          return (
            <div id="Job-Search-Frame2" className="Vacantes-Page-Blocked">
              <div className="Mapa-Sin-Ubicacion-Icon-Wrap">
                <FiLock size={26} />
              </div>
              <h3 className="Mapa-Sin-Ubicacion-Titulo">Vacante bloqueada: ya no existe</h3>
              <p className="Mapa-Sin-Ubicacion-Texto">
                {estadoInexPag.mensaje || "Esta oferta cerró, expiró o fue eliminada en el portal externo."}
              </p>
              <span className="Mapa-Sin-Ubicacion-Badge">Enlace bloqueado</span>
            </div>
          );
        }
        return (
          <iframe
            id="Job-Search-Frame2"
            src={ofertaSeleccionada ? ofertaSeleccionada.payload.URL : ""}
            sandbox="allow-same-origin allow-scripts allow-forms allow-popups allow-modals"
            title="Job Search"
          ></iframe>
        );
      }
      case SCREEN_STATES2.MAPA:
        return <Apple_map ofertaSeleccionada={ofertaSeleccionada} />;
    }
  };

  const renderContent = () => {
    if (screenState === SCREEN_STATES.NO_RESULTS || screenState === SCREEN_STATES.ASSISTANT) {
      return (
        <Llm_chat
          SCREEN_STATES={SCREEN_STATES}
          setOfertas={setOfertas}
          setScreenState={(st) => {
            if (st === SCREEN_STATES.INPUT) {
              setHasSearched(false);
            }
            setScreenState(st);
          }}
          onVolver={() => {
            if (hasRealResultsRef.current) {
              setHasSearched(true);
              setScreenState(SCREEN_STATES.RESULTS);
            } else {
              setHasSearched(false);
              setScreenState(SCREEN_STATES.INPUT);
            }
          }}
          onResultadosBusquedaChat={(promptUsuario, respuestaTxt, searchAct) => {
            const listaNorm = aplicarVacantesDeBusquedaChat(searchAct?.vacantes_panel || [], searchAct, respuestaTxt);
            if (listaNorm.length > 0) {
              const searchNorm = { ...searchAct, vacantes_panel: listaNorm };
              setConversation((prev) => [
                ...prev.map((m) => (m?.isNew ? { ...m, isNew: false } : m)),
                { role: "user", content: promptUsuario },
                { role: "assistant", content: respuestaTxt, isNew: true, searchAction: searchNorm }
              ]);
              setChatHistory((prev) => [
                ...prev.slice(-4),
                { role: "user", content: promptUsuario },
                { role: "assistant", content: respuestaTxt }
              ]);
            }
          }}
          onSeleccionarVacanteChat={seleccionarVacanteDesdeChat}
          set_vacio={screenState === SCREEN_STATES.NO_RESULTS}
          initialPrompt={screenState === SCREEN_STATES.ASSISTANT ? assistantPromptReq : null}
          curriculumsUsuario={curriculumsUsuario}
          cvSeleccionado={cvSeleccionado}
          setCvSeleccionado={setCvSeleccionado}
          lotesAutoChat={lotesAutoChat}
          setLotesAutoChat={setLotesAutoChat}
          limiteChatInfo={limiteChatInfo}
          onCuotaActualizada={setCuotaChatBase}
        />
      );
    }

    return (
      <div
        id="Search-Master-Layout"
        className={`search-master-layout ${hasSearched ? "is-at-top" : "is-at-center"}`}
      >
        {/* Contenedor animado del TextInput que sube suavemente hacia arriba */}
        <div id="Text-Input-Section" className={hasSearched ? "section-top" : "section-center"}>
          <h1 id="front-panel-title">Que empleo buscas?</h1>

          <div id="Top-Front-Panel-Bar-Container">
            <div className="IA-Text-Container-Bottom">
              <TextInput
                inputText={inputText}
                setInputText={setInputText}
                setSearchButton={() => handleSearch()}
                loading={isSearching}
              />
            </div>
          </div>

          {/* Tarjetas de búsqueda rápida en el estado inicial central */}
          <div className="Input-Cards-Section">
            <div className="Input-Cards-Section-Label-Container">
              <label className="Input-Cards-Section-Label">Búsqueda rápida</label>
            </div>
            <div className="Input-Cards-Container">
              <div
                className="Input-Card"
                onClick={() => {
                  setInputText("Todas las vacantes");
                  handleSearch("Todas las vacantes", { modoRapido: "todas" });
                }}
                style={{ cursor: "pointer" }}
              >
                <div className="Input-Card-Text">
                  <h3 className="Input-Card-Title">Todas las vacantes</h3>
                  <p className="Input-Card-Subtitle">Explora todas las vacantes disponibles</p>
                </div>
                <div className="Input-Card-Image-Space1">
                  <img src={doodleImage1} alt="Todas las vacantes" className="Input-Card-Image" />
                </div>
              </div>
              <div
                className="Input-Card"
                onClick={() => {
                  setInputText("Santo Domingo");
                  handleSearch("Santo Domingo");
                }}
                style={{ cursor: "pointer" }}
              >
                <div className="Input-Card-Text">
                  <h3 className="Input-Card-Title">Vacantes cerca de ti</h3>
                  <p className="Input-Card-Subtitle">Vacantes a solo 10 minutos de tu lugar</p>
                </div>
                <div className="Input-Card-Image-Space2">
                  <img src={doodleImage2} alt="" className="Input-Card-Image" />
                </div>
              </div>
              <div
                className="Input-Card"
                onClick={() => {
                  setInputText("Mejores pagadas");
                  handleSearch("Mejores pagadas", { modoRapido: "mejores_pagadas" });
                }}
                style={{ cursor: "pointer" }}
              >
                <div className="Input-Card-Text">
                  <h3 className="Input-Card-Title">Mejores pagadas</h3>
                  <p className="Input-Card-Subtitle">300 usuarios encontraron puestos aquí</p>
                </div>
                <div className="Input-Card-Image-Space3">
                  <img src={doodleImage3} alt="" className="Input-Card-Image" />
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Sección de resultados de búsqueda que muestra Vacantes_screen */}
        {hasSearched && screenState === SCREEN_STATES.RESULTS && (
          <div
            id="Job-Search-Section"
            className={`results-fade-in ${mobileResultsView === "detail" ? "mobile-view-detail" : "mobile-view-list"}`}
          >
            {mobileChatOpen && (
              <div
                id="Mobile-IA-Backdrop"
                onClick={() => setMobileChatOpen(false)}
                aria-hidden="true"
              />
            )}
            <div id="IA-Col" className={mobileChatOpen ? "is-mobile-open" : ""}>
              <span
                id="IA-Auto-Limit-Badge"
                className={`ia-auto-limit-badge${limiteChatInfo.restantes === 0 ? " is-full" : limiteChatInfo.usadas > 0 ? " is-active" : ""}`}
                title={`Límite de vacantes para automatizar con el chat de IA: ${limiteChatInfo.usadas}/${limiteChatInfo.limite} (${limiteChatInfo.restantes} disponibles). Las vacantes con error al postularse no se cuentan.${limiteChatInfo.errores > 0 ? ` Excluidas por error: ${limiteChatInfo.errores}.` : ""}`}
                aria-label={`Límite de vacantes para automatizar con el chat de IA: ${limiteChatInfo.usadas} de ${limiteChatInfo.limite}`}
              >
                {`${limiteChatInfo.usadas}/${limiteChatInfo.limite}`}
              </span>
              <button
                type="button"
                id="Mobile-IA-Close-Btn"
                onClick={() => setMobileChatOpen(false)}
                title="Cerrar Chat IA"
                aria-label="Cerrar Chat IA"
              >
                <HiOutlineX size={16} />
              </button>
              <div id="IA-Section" style={{ width: "100%", flexDirection: "column" }}>
                {/* <div
                id="Hide-IA-Section"
                onClick={() => setIAButton((prev) => !prev)}
              >
                <MdArrowBackIosNew
                  size={30}
                  color="var(--text-primary)"
                  style={{
                    transform: IAButton ? "rotate(0deg)" : "rotate(180deg)",
                  }}
                />
                {!IAButton ? (
                  <div id="Hide-Screen-IA"></div>
                ) : null}
              </div> */}
                <div
                  id="IA-Text-Container"
                  ref={iaTextContainerRef}
                >
                  {conversation.length === 0 && ofertas?.IA_text ? (
                    <div className="ia-assistant-message">
                      <TypewriterMarkdown
                        content={ofertas.IA_text}
                        isNew={false}
                        onUpdate={() => {
                          if (iaTextContainerRef.current) {
                            iaTextContainerRef.current.scrollTop = iaTextContainerRef.current.scrollHeight;
                          }
                        }}
                      />
                    </div>
                  ) : (
                    conversation.map((msg, idx) => (
                      msg.role === "user" ? (
                        <div key={idx} className="ia-user-bubble">
                          {msg.content}
                        </div>
                      ) : (
                        <div key={idx} className="ia-assistant-message">
                          <TypewriterMarkdown
                            content={msg.content}
                            isNew={msg.isNew}
                            onUpdate={() => {
                              if (iaTextContainerRef.current) {
                                iaTextContainerRef.current.scrollTop = iaTextContainerRef.current.scrollHeight;
                              }
                            }}
                          />
                          {msg.autoApplyAction && (
                            <ChatAutoApplyCard
                              action={msg.autoApplyAction}
                              lotesEstado={lotesAutoChat}
                              disabled={IA_chat_status}
                              onElegirAlcanceTodos={(act) =>
                                handleFetch("Para todos mis currículums", {
                                  accion_chat: "ejecutar_automatizacion",
                                  alcance_cv: "todos",
                                  consulta_original: act?.consulta_original || ""
                                })
                              }
                              onElegirUnCv={(cv, act) => {
                                setCvSeleccionado(String(cv.id));
                                handleFetch(`Solo para ${cv.nombre}`, {
                                  accion_chat: "ejecutar_automatizacion",
                                  alcance_cv: "uno",
                                  cv_objetivo_id: String(cv.id),
                                  consulta_original: act?.consulta_original || ""
                                });
                              }}
                              onSeleccionarVacante={(vacObj) => {
                                setOfertaSeleccionada(vacObj);
                                setremovercontexto(vacObj);
                                setVerPagina(SCREEN_STATES2.OFERTA);
                                setMobileResultsView("detail");
                                setMobileChatOpen(false);
                              }}
                            />
                          )}
                          {msg.searchAction && (
                            <ChatSearchResultsCard
                              action={msg.searchAction}
                              onSeleccionarVacante={(vacObj) => {
                                setOfertaSeleccionada(vacObj);
                                setremovercontexto(vacObj);
                                setVerPagina(SCREEN_STATES2.OFERTA);
                                setMobileResultsView("detail");
                                setMobileChatOpen(false);
                              }}
                              onCargarResultados={(vacList, act) => {
                                aplicarVacantesDeBusquedaChat(vacList, act, msg.content);
                                setMobileResultsView("list");
                                setMobileChatOpen(false);
                              }}
                            />
                          )}
                        </div>
                      )
                    ))
                  )}
                  {IA_chat_status && (
                    <div className="ia-assistant-message" style={{ display: "flex", alignItems: "center", gap: 8, fontStyle: "italic", opacity: 0.85 }}>
                      <FiLoader size={16} className="spinner-ruedita" />
                      <span>{iaStatusMessage}</span>
                    </div>
                  )}
                </div>
                {listarEjecucionesAutoUsuario(usuarioId, syncVersion).length > 0 && (
                  <div id="IA-Auto-Status-Dock" className="ia-auto-status-dock">
                    <ChatVacanteStatusCard
                      cvSeleccionado={cvSeleccionado}
                      onSeleccionarVacante={(vacObj) => {
                        setOfertaSeleccionada(vacObj);
                        setremovercontexto(vacObj);
                        setVerPagina(SCREEN_STATES2.OFERTA);
                        setMobileResultsView("detail");
                        setMobileChatOpen(false);
                      }}
                    />
                  </div>
                )}
                <div id="IA-chat-Container">
                  <div id="chat">
                    <textarea
                      id="IA-chat"
                      placeholder="Escribe tu mensaje aquí..."
                      value={humantext}
                      onChange={(e) => setHumantext(e.target.value)}
                      onKeyDown={handleKeyDown}
                      disabled={IA_chat_status}
                    />
                    <div style={{ display: "flex", flexDirection: "row", gap: 2, alignItems: "center", width: "100%", justifyContent: "space-between" }}>
                      {removercontexto ? (
                        <div style={{ display: "flex", justifyContent: "flex-start", alignItems: "center", minWidth: 0, flex: 1, maxWidth: 300, height: 30 }}>
                          <div
                            title={
                              removercontexto?.payload?.Puesto ||
                              removercontexto?.payload?.puesto ||
                              removercontexto?.puesto ||
                              removercontexto?.payload?.titulo ||
                              ofertaSeleccionada?.payload?.Puesto ||
                              ofertaSeleccionada?.payload?.puesto ||
                              ofertaSeleccionada?.puesto ||
                              ofertaSeleccionada?.payload?.titulo ||
                              "Vacante seleccionada"
                            }
                            style={{
                              width: "auto",
                              minWidth: 0,
                              maxWidth: "100%",
                              height: 23,
                              backgroundColor: "black",
                              color: "white",
                              borderTopLeftRadius: 5,
                              borderBottomLeftRadius: 5,
                              marginTop: 5,
                              fontSize: 11,
                              display: "flex",
                              alignItems: "center",
                              padding: "0 6px",
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                              whiteSpace: "nowrap"
                            }}
                          >
                            {removercontexto?.payload?.Puesto ||
                              removercontexto?.payload?.puesto ||
                              removercontexto?.puesto ||
                              removercontexto?.payload?.titulo ||
                              ofertaSeleccionada?.payload?.Puesto ||
                              ofertaSeleccionada?.payload?.puesto ||
                              ofertaSeleccionada?.puesto ||
                              ofertaSeleccionada?.payload?.titulo ||
                              "Vacante seleccionada"}
                          </div>
                          <div
                            onClick={() => setremovercontexto(null)}
                            style={{
                              width: 20,
                              flexShrink: 0,
                              height: 23,
                              marginTop: 5,
                              backgroundColor: "black",
                              display: "flex",
                              alignItems: "center",
                              justifyContent: "center",
                              borderTopRightRadius: 5,
                              borderBottomRightRadius: 5,
                              color: "white",
                              cursor: "pointer"
                            }}
                            title="Quitar contexto de la vacante"
                          >
                            <HiOutlineX />
                          </div>
                        </div>
                      ) : (
                        <div />
                      )}
                    </div>
                    <div style={{ display: "flex", justifyContent: "flex-start", alignItems: "center", height: 30, width: "100%" }}>
                      <div style={{ display: "flex", flexDirection: "row", gap: 2, alignItems: "center", width: "100%", justifyContent: "space-between" }}>
                        {(() => {
                          const cvActivoSel = curriculumsUsuario.find(
                            (cv) => String(cv?.id) === String(cvSeleccionado)
                          );
                          const tituloTooltipCv = cvActivoSel
                            ? `Currículum activo: ${cvActivoSel.nombre || "CV"}${cvActivoSel.profesion ? ` — ${cvActivoSel.profesion}` : ""}`
                            : "Currículum: Automático (selecciona el mejor CV según la vacante)";
                          return (
                            <div
                              title={tituloTooltipCv}
                              style={{
                                width: "auto",
                                maxWidth: 220,
                                height: 23,
                                backgroundColor: "white",
                                color: "black",
                                borderRadius: 5,
                                fontSize: 11,
                                display: "flex",
                                alignItems: "center",
                                padding: "0 6px",
                                overflow: "hidden",
                                textOverflow: "ellipsis",
                                whiteSpace: "nowrap"
                              }}
                            >
                              <select
                                id="IA-chat-cv-select"
                                className="ia-chat-cv-select"
                                aria-label="Seleccionar currículum para el chat"
                                value={cvSeleccionado}
                                onChange={(e) => setCvSeleccionado(e.target.value)}
                                disabled={IA_chat_status}
                              >
                                <option value="automatico">Automático</option>
                                {curriculumsUsuario.map((cv) => {
                                  const tituloCv =
                                    cv?.nombre ||
                                    cv?.profesion ||
                                    cv?.datos?.profesionTitulo ||
                                    `Currículum ${cv?.id}`;
                                  const areaCv = cv?.profesion || cv?.datos?.profesionTitulo || "";
                                  const sufijoArea =
                                    areaCv &&
                                      !String(tituloCv).toLowerCase().includes(String(areaCv).toLowerCase())
                                      ? ` (${areaCv})`
                                      : "";
                                  return (
                                    <option key={String(cv.id)} value={String(cv.id)}>
                                      {`${tituloCv}${sufijoArea}${cv?.principal ? " ★" : ""}`}
                                    </option>
                                  );
                                })}
                                {!estaAutenticado && (
                                  <option value="" disabled>
                                    Inicia sesión para ver tus CVs
                                  </option>
                                )}
                                {estaAutenticado && curriculumsUsuario.length === 0 && (
                                  <option value="" disabled>
                                    Sin currículums guardados
                                  </option>
                                )}
                              </select>
                            </div>
                          );
                        })()}
                      </div>
                      <div style={{ display: "flex", flexDirection: "row", gap: 2, alignItems: "center", flexShrink: 0 }}>
                        <div
                          style={{
                            width: 25,
                            justifyContent: "center",
                            display: "flex",
                            alignItems: "center",
                            height: 25,
                            borderRadius: 100,
                            backgroundColor: "white",
                            marginRight: 5,
                            marginTop: 2,
                            cursor: "pointer"
                          }}
                          title="Adjuntar documento"
                        >
                          <TiDocumentText size={15} color="black" />
                        </div>
                        <div
                          style={{
                            width: 25,
                            justifyContent: "center",
                            display: "flex",
                            alignItems: "center",
                            height: 25,
                            borderRadius: 100,
                            backgroundColor: IA_chat_status || !humantext.trim() ? "rgba(255,255,255,0.7)" : "white",
                            marginRight: 5,
                            marginTop: 2,
                            cursor: IA_chat_status || !humantext.trim() ? "not-allowed" : "pointer"
                          }}
                          onClick={setClick_handle}
                          title="Enviar mensaje"
                        >
                          {IA_chat_status ? (
                            <FiLoader size={15} color="black" className="spinner-ruedita" />
                          ) : (
                            <VscSend size={15} color="black" />
                          )}
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
            <div id="Searching-Col">
              {(() => {
                const listaVacantes = Array.isArray(ofertas?.Vacantes) ? ofertas.Vacantes : mockVacantes;
                const cargadas = listaVacantes.length;
                const totalCatalogo = paginacionBusq.totalVacantes > cargadas ? paginacionBusq.totalVacantes : cargadas;
                const etiqueta = totalCatalogo > cargadas
                  ? `${cargadas} de ${totalCatalogo}`
                  : `${cargadas} ${cargadas === 1 ? "vacante" : "vacantes"}`;
                const titleBadge = totalCatalogo > cargadas
                  ? `Mostrando ${cargadas} de ${totalCatalogo} vacantes disponibles (desplázate para cargar más)`
                  : `Se ${cargadas === 1 ? "encontró" : "encontraron"} ${cargadas} ${cargadas === 1 ? "vacante" : "vacantes"} en esta búsqueda`;
                return (
                  <span
                    id="Searching-Count-Badge"
                    className="searching-count-badge"
                    title={titleBadge}
                    aria-label={titleBadge}
                  >
                    {etiqueta}
                  </span>
                );
              })()}
              <div id="Searching-Message" ref={searchingListRef} onScroll={handleListaVacantesScroll}>
                <Map
                  datos={ofertas.Vacantes || mockVacantes}
                  hasMore={paginacionBusq.hasMore}
                  loadingMore={paginacionBusq.loadingMore}
                  onLoadMore={cargarMasVacantes}
                  scrollContainerRef={searchingListRef}
                  onClick={(oferta) => {
                    setOfertaSeleccionada(oferta);
                    setremovercontexto(oferta);
                    setVerPagina(SCREEN_STATES2.OFERTA);
                    setMobileResultsView("detail");
                  }}
                />
              </div>
            </div>
            <div id="Job-Search-Right-Col">
              <div id="Right-Col-Top-Bar">
                <button
                  type="button"
                  id="Mobile-Back-To-List-Btn"
                  onClick={() => setMobileResultsView("list")}
                  aria-label="Volver a la lista de vacantes"
                >
                  <FiArrowLeft size={14} />
                  <span>Vacantes</span>
                </button>
                <div id="Type-Attachment-Section" className="visible">
                  <div
                    id="Text-Container"
                    style={{ backgroundColor: verPagina === SCREEN_STATES2.OFERTA ? "var(--accent-color)" : "" }}
                    onClick={() => setVerPagina(SCREEN_STATES2.OFERTA)}
                  >
                    <span id="Texto-Attachment">Oferta</span>
                  </div>
                  <div
                    id="Text-Container2"
                    style={{ backgroundColor: verPagina === SCREEN_STATES2.PAGINA ? "var(--accent-color)" : "" }}
                    onClick={() => setVerPagina(SCREEN_STATES2.PAGINA)}
                  >
                    <span id="Texto-Attachment">Pagina</span>
                  </div>
                  <div
                    id="Text-Container3"
                    style={{ backgroundColor: verPagina === SCREEN_STATES2.MAPA ? "var(--accent-color)" : "" }}
                    onClick={() => setVerPagina(SCREEN_STATES2.MAPA)}
                  >
                    <span id="Texto-Attachment">Mapa</span>
                  </div>
                </div>
              </div>
              {renderOfertas()}
            </div>
            {!mobileChatOpen && (() => {
              const ejecucionesFab = listarEjecucionesAutoUsuario(usuarioId, syncVersion);
              const hayPanelRun = ejecucionesFab.some((e) => e.estadoAuto === "running");
              const hayPanelErr = ejecucionesFab.some((e) => e.estadoAuto === "error");
              const fabBusy = limiteChatInfo.enCurso > 0 || hayPanelRun;
              const mostrarDot = fabBusy || hayPanelErr;
              return (
                <button
                  type="button"
                  id="Mobile-IA-Fab"
                  className={fabBusy ? "is-busy" : ""}
                  onClick={() => setMobileChatOpen(true)}
                  title="Abrir Chat IA"
                  aria-label="Abrir Chat IA"
                >
                  <SiRobotframework size={24} />
                  {mostrarDot && (
                    <span className={`mobile-ia-fab-dot ${!fabBusy && hayPanelErr ? "is-error" : ""}`.trim()} />
                  )}
                </button>
              );
            })()}
          </div >
        )
        }
      </div >
    );
  };

  return <div id="FrontPanel-Main">{renderContent()}</div>;
}
