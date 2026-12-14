import React, { useState, useRef, useEffect } from "react";
import { FiArrowLeft, FiLoader } from "react-icons/fi";
import TextInput from "./Components/TextInput";
import TypewriterMarkdown from "./Components/TypewriterMarkdown";
import ChatAutoApplyCard, { useLoteAutoChatPolling } from "./Components/ChatAutoApplyCard.jsx";
import ChatVacanteStatusCard from "./Components/ChatVacanteStatusCard.jsx";
import ChatSearchResultsCard from "./Components/ChatSearchResultsCard.jsx";
import { useAuth } from "./AuthContext";
import { postChatPrompt } from "./chatTransport";
import { normalizarVacantesBackend } from "./Components/normalizadorFormatos";
import {
  guardarEstadoEjecucionAuto,
  listarEjecucionesAutoUsuario,
  sincronizarTrabajosActivosUsuario,
  useVacantesEstadoSync,
} from "./vacantesEstadoCache";
import "./Styles/llm_chat.css";

export default function Llm_chat({
  SCREEN_STATES,
  setOfertas,
  setScreenState,
  onResultadosBusquedaChat,
  onSeleccionarVacanteChat,
  onVolver,
  set_vacio = false,
  initialPrompt = null,
  curriculumsUsuario = [],
  cvSeleccionado = "automatico",
  setCvSeleccionado,
  lotesAutoChat: lotesExternos,
  setLotesAutoChat: setLotesExternos,
  limiteChatInfo = null,
  onCuotaActualizada,
}) {
  const { usuario, estaAutenticado } = useAuth();
  const usuarioId = usuario?.usuario_id || "";
  const syncVersionChat = useVacantesEstadoSync(usuarioId);
  const [lotesLocales, setLotesLocales] = useState({});
  const lotesAutoChat = lotesExternos || lotesLocales;
  const setLotesAutoChat = setLotesExternos || setLotesLocales;

  const [chatStatus, setChatStatus] = useState(false);
  const [statusMensaje, setStatusMensaje] = useState("Pensando...");
  const initialMessage = set_vacio
    ? "Lo siento, no encontré vacantes para esa área. ¿Quieres intentar otra búsqueda o pedir ayuda?"
    : "Hola, soy tu Asistente Virtual de AutoEmpleo. ¿En qué puedo ayudarte hoy?";

  const [messages, setMessages] = useState(() =>
    initialPrompt?.prompt ? [] : [{ id: 1, text: initialMessage, sender: "ai" }]
  );
  const [inputValue, setInputValue] = useState("");
  const messagesEndRef = useRef(null);
  const initialDispatchedIdRef = useRef(null);
  const isSendingRef = useRef(false);

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  };

  useEffect(() => {
    scrollToBottom();
  }, [messages, chatStatus]);

  useLoteAutoChatPolling(lotesAutoChat, setLotesAutoChat, usuarioId);

  const handleFetch = async (mensajeUsuario, opcionesAuto = null) => {
    const promptToSend = (mensajeUsuario || inputValue.trim()).trim();
    if (!promptToSend || isSendingRef.current) return;

    isSendingRef.current = true;
    setChatStatus(true);
    setStatusMensaje(opcionesAuto ? "Planificando y automatizando vacantes..." : "Analizando tu solicitud...");

    let data = null;
    try {
      data = await postChatPrompt(
        {
          ususario_respuesta: promptToSend,
          chatInput: promptToSend,
          prompt: promptToSend,
          usuario_id: usuarioId || undefined,
          cv_id: cvSeleccionado || "automatico",
          ...(opcionesAuto || {}),
          messages: [
            ...messages
              .slice(-4)
              .map((m) => ({ role: m.sender === "user" ? "user" : "assistant", content: m.text })),
            { role: "user", content: promptToSend },
          ],
        },
        (etapa) => {
          if (etapa) setStatusMensaje(etapa);
        }
      );
    } catch (err) {
      console.warn("Llm_chat error al consultar chat IA:", err?.message || err);
    } finally {
      isSendingRef.current = false;
      setChatStatus(false);
    }

    if (!data) {
      setMessages((prev) => [
        ...prev,
        {
          id: Date.now() + 1,
          text: "No se pudo conectar con el asistente en este momento. Intenta enviar tu mensaje nuevamente.",
          sender: "ai",
          isNew: true,
        },
      ]);
      return;
    }

    const respuestaTexto =
      data.output || data.response || data.message?.content || data.IA_text || "No se obtuvo respuesta.";
    if (data?.auto_quota && typeof onCuotaActualizada === "function") {
      onCuotaActualizada(data.auto_quota);
    }

    const searchAct = data?.search_action || null;
    const autoApplyAction = data?.auto_apply_action || null;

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
              portal: j.nombre_portal,
            },
            {
              estadoAuto: "running",
              jobId: j.job_id,
              vacante_key: j.vacante_key || "",
              mensajeAuto: j.etapa || "En cola...",
            }
          );
        }
        return next;
      });
      if (usuarioId) sincronizarTrabajosActivosUsuario(usuarioId);
    }

    if (data.IA_text && data.datos && typeof setOfertas === "function") {
      setOfertas(data.datos);
      setScreenState(SCREEN_STATES.RESULTS);
      return;
    }

    setMessages((prev) => [
      ...prev.map((m) =>
        m?.autoApplyAction?.tipo === "preguntar_alcance_cv" && !m.autoApplyAction.respondido
          ? { ...m, autoApplyAction: { ...m.autoApplyAction, respondido: true } }
          : m
      ),
      {
        id: Date.now() + 1,
        text: respuestaTexto,
        sender: "ai",
        isNew: true,
        autoApplyAction,
        searchAction: searchAct?.tipo === "resultados_busqueda" ? searchAct : null,
      },
    ]);
  };

  // Enviar automáticamente la petición recibida desde el buscador principal (`#TextInput-Content`)
  useEffect(() => {
    const reqId = initialPrompt?.id;
    const reqText = String(initialPrompt?.prompt || "").trim();
    if (!reqText || !reqId || initialDispatchedIdRef.current === reqId) return;
    initialDispatchedIdRef.current = reqId;
    setMessages([{ id: reqId, text: reqText, sender: "user" }]);
    handleFetch(reqText);
  }, [initialPrompt?.id]);

  const handleSendMessage = () => {
    const text = inputValue.trim();
    if (!text || chatStatus || isSendingRef.current) return;

    const newMessage = {
      id: Date.now(),
      text,
      sender: "user",
    };

    setMessages((prev) => [...prev, newMessage]);
    setInputValue("");
    handleFetch(text);
  };

  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSendMessage();
    }
  };

  const limiteNum = Number(limiteChatInfo?.limite || 5);
  const usadasNum = Number(limiteChatInfo?.usadas || 0);
  const restantesNum = Number(limiteChatInfo?.restantes ?? Math.max(0, limiteNum - usadasNum));
  const erroresNum = Number(limiteChatInfo?.errores || 0);

  return (
    <div className="Chat-Container">
      <div className="Chat-Header">
        <div className="Chat-Header-Left">
          {typeof onVolver === "function" && (
            <button
              type="button"
              className="Chat-Back-Btn"
              onClick={onVolver}
              aria-label="Volver al buscador"
            >
              <FiArrowLeft size={14} />
              <span>Volver</span>
            </button>
          )}
          <h3 className="Chat-Title">Asistente Virtual</h3>
        </div>

        <div className="Chat-Header-Controls">
          {typeof setCvSeleccionado === "function" && (
            <select
              className="Chat-CV-Select"
              aria-label="Seleccionar currículum para el asistente"
              value={cvSeleccionado}
              onChange={(e) => setCvSeleccionado(e.target.value)}
              disabled={chatStatus}
            >
              <option value="automatico">CV: Automático</option>
              {curriculumsUsuario.map((cv) => (
                <option key={String(cv.id)} value={String(cv.id)}>
                  {`${cv?.nombre || cv?.profesion || `CV ${cv?.id}`}${cv?.principal ? " ★" : ""}`}
                </option>
              ))}
              {!estaAutenticado && (
                <option value="" disabled>
                  Inicia sesión para ver tus CVs
                </option>
              )}
            </select>
          )}
          <span
            className={`Chat-Limit-Pill${restantesNum === 0 ? " is-full" : usadasNum > 0 ? " is-active" : ""}`}
            title={`Límite de vacantes para automatizar con el chat de IA: ${usadasNum}/${limiteNum} (${restantesNum} disponibles). Las vacantes con error al postularse no se cuentan.${erroresNum > 0 ? ` Excluidas por error: ${erroresNum}.` : ""}`}
          >
            {`${usadasNum}/${limiteNum}`}
          </span>
        </div>
      </div>

      <div className="Chat-Messages">
        {messages.map((msg) => (
          <div
            key={msg.id}
            className={`Message-Wrapper ${msg.sender === "user" ? "User" : "AI"}`}
          >
            <div className="Message-Bubble">
              {msg.sender === "ai" ? (
                <>
                  <TypewriterMarkdown
                    content={msg.text}
                    isNew={msg.isNew}
                    onUpdate={scrollToBottom}
                  />
                  {msg.autoApplyAction && (
                    <ChatAutoApplyCard
                      action={msg.autoApplyAction}
                      lotesEstado={lotesAutoChat}
                      disabled={chatStatus}
                      onElegirAlcanceTodos={(act) => {
                        setMessages((prev) =>
                          prev.concat({ id: Date.now(), text: "Para todos mis currículums", sender: "user" })
                        );
                        handleFetch("Para todos mis currículums", {
                          accion_chat: "ejecutar_automatizacion",
                          alcance_cv: "todos",
                          consulta_original: act?.consulta_original || "",
                        });
                      }}
                      onElegirUnCv={(cv, act) => {
                        if (typeof setCvSeleccionado === "function") {
                          setCvSeleccionado(String(cv.id));
                        }
                        setMessages((prev) =>
                          prev.concat({ id: Date.now(), text: `Solo para ${cv.nombre}`, sender: "user" })
                        );
                        handleFetch(`Solo para ${cv.nombre}`, {
                          accion_chat: "ejecutar_automatizacion",
                          alcance_cv: "uno",
                          cv_objetivo_id: String(cv.id),
                          consulta_original: act?.consulta_original || "",
                        });
                      }}
                      onSeleccionarVacante={(vacObj) => {
                        if (typeof onSeleccionarVacanteChat === "function") {
                          onSeleccionarVacanteChat(vacObj);
                        }
                      }}
                    />
                  )}
                  {msg.searchAction && (
                    <ChatSearchResultsCard
                      action={msg.searchAction}
                      onSeleccionarVacante={(vacObj) => {
                        if (typeof onSeleccionarVacanteChat === "function") {
                          onSeleccionarVacanteChat(vacObj, msg.searchAction, msg.text);
                        }
                      }}
                      onCargarResultados={(vacList, act) => {
                        if (typeof onResultadosBusquedaChat === "function") {
                          onResultadosBusquedaChat(act?.query || "Búsqueda", msg.text, {
                            ...act,
                            vacantes_panel: vacList,
                          });
                        } else if (typeof setOfertas === "function") {
                          const normList = normalizarVacantesBackend(vacList);
                          if (normList.length > 0) {
                            setOfertas({ IA_text: msg.text, Vacantes: normList });
                            setScreenState(SCREEN_STATES.RESULTS);
                          }
                        }
                      }}
                    />
                  )}
                </>
              ) : (
                msg.text
              )}
            </div>
          </div>
        ))}
        {chatStatus && (
          <div className="Message-Wrapper AI">
            <div className="Message-Bubble Chat-Loading-Bubble">
              <FiLoader size={15} className="spinner-ruedita" />
              <span>{statusMensaje}</span>
            </div>
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      {listarEjecucionesAutoUsuario(usuarioId, syncVersionChat).length > 0 && (
        <div className="ia-auto-status-dock is-assistant-dock">
          <ChatVacanteStatusCard
            cvSeleccionado={cvSeleccionado}
            onSeleccionarVacante={(vacObj) => {
              if (typeof onSeleccionarVacanteChat === "function") {
                onSeleccionarVacanteChat(vacObj);
              }
            }}
          />
        </div>
      )}

      <div className="Chat-Input-Footer">
        <TextInput
          inputText={inputValue}
          setInputText={setInputValue}
          setSearchButton={handleSendMessage}
          onKeyDown={handleKeyDown}
          loading={chatStatus}
          customPlaceholder="Escribe tu mensaje al Asistente Virtual..."
          textinputContainerWidth="100%"
          textinputWidth="90%"
        />
      </div>
    </div>
  );
}
