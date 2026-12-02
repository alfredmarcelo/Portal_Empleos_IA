import React, { useState, useRef, useEffect } from 'react';
import TextInput from "./Components/TextInput";
import Markdown from 'react-markdown';
import TypewriterMarkdown from "./Components/TypewriterMarkdown";
import { postChatPrompt } from "./chatTransport";
import "./Styles/llm_chat.css";

export default function Llm_chat({ SCREEN_STATES, setOfertas, setScreenState, handleSearch, set_vacio }) {
    // Determine initial message based on prop
    const initialMessage = set_vacio
        ? "Lo siento, no encontré vacantes para esa área. ¿Quieres intentar otra búsqueda?"
        : "Hola, ¿en qué puedo ayudarte hoy?";

    const [messages, setMessages] = useState([
        { id: 1, text: initialMessage, sender: 'ai' }
    ]);
    const [inputValue, setInputValue] = useState("");
    const messagesEndRef = useRef(null);

    const scrollToBottom = () => {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    };

    useEffect(() => {
        scrollToBottom();
    }, [messages]);

    const handleFetch = async (mensajeUsuario) => {
        const promptToSend = mensajeUsuario || inputValue.trim();
        if (!promptToSend) return;
        let data = null;
        try {
            data = await postChatPrompt({
                ususario_respuesta: promptToSend,
                prompt: promptToSend,
            });
        } catch (err) {
            console.warn("Llm_chat error al consultar chat IA:", err.message);
        }

        if (data) {
            if (data.IA_text && data.datos && typeof setOfertas === "function") {
                setOfertas(data.datos);
                setScreenState(SCREEN_STATES.RESULTS);
            } else {
                setMessages(prev => [...prev, {
                    id: Date.now() + 1,
                    text: data.output || data.response || data.message?.content || "No se obtuvo respuesta.",
                    sender: 'ai',
                    isNew: true
                }]);
            }
        }
    };

    const handleSendMessage = () => {
        const text = inputValue.trim();
        if (!text) return;

        const newMessage = {
            id: Date.now(),
            text: text,
            sender: 'user'
        };

        setMessages(prev => [...prev, newMessage]);
        setInputValue("");

        handleFetch(text);
    };

    const handleKeyDown = (e) => {
        if (e.key === 'Enter') {
            handleSendMessage();
        }
    };

    return (
        <div className="Chat-Container">
            <div className="Chat-Header">
                <h3 className="Chat-Title">Asistente Virtual</h3>
            </div>

            <div className="Chat-Messages">
                {messages.map((msg) => (
                    <div
                        key={msg.id}
                        className={`Message-Wrapper ${msg.sender === 'user' ? 'User' : 'AI'}`}
                    >
                        <div className="Message-Bubble">
                            {msg.sender === 'ai' ? (
                                <TypewriterMarkdown
                                    content={msg.text}
                                    isNew={msg.isNew}
                                    onUpdate={scrollToBottom}
                                />
                            ) : (
                                msg.text
                            )}
                        </div>
                    </div>
                ))}
                <div ref={messagesEndRef} />
            </div>

            {/* Replaced custom input with shared TextInput component */}
            <div style={{ padding: '10px 20px', borderTop: '1px solid var(--border-light)' }}>
                <TextInput
                    inputText={inputValue}
                    setInputText={setInputValue}
                    setSearchButton={handleSendMessage}
                    onKeyDown={handleKeyDown}
                    textinputContainerWidth="100%"
                    textinputWidth="90%"
                    textinputheight="40%"
                />
            </div>
        </div>
    );
}