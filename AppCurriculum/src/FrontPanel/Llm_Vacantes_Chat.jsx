import React, { useState, useRef, useEffect } from 'react';
import TextInput from "./Components/TextInput";
import Markdown from 'react-markdown';
import "./Styles/llm_chat.css";

export default function Llm_Vacantes_Chat() {
    const [messages, setMessages] = useState([
        { id: 1, text: "Hola, ¿en qué puedo ayudarte con las vacantes?", sender: 'ai' }
    ]);
    const [inputValue, setInputValue] = useState("");
    const messagesEndRef = useRef(null);

    const scrollToBottom = () => {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    };

    useEffect(() => {
        scrollToBottom();
    }, [messages]);

    const handleFetch = async (texto) => {
        try {
            const res = await fetch("http://localhost:8000/api/chat", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                },
                body: JSON.stringify({
                    model: "maternion/ling-3.0-tiny:8b",
                    messages: [{ role: "user", content: texto }],
                    stream: false
                }),
            });

            if (res.ok) {
                const data = await res.json();
                setMessages(prev => [...prev, {
                    id: Date.now() + 1,
                    text: data.message?.content || data.response,
                    sender: 'ai'
                }]);
            }
        } catch (error) {
            console.error("Error al conectar con Ollama:", error);
        }
    };

    const handleSendMessage = () => {
        if (!inputValue.trim()) return;

        const texto = inputValue;
        setMessages(prev => [...prev, {
            id: Date.now(),
            text: texto,
            sender: 'user'
        }]);
        setInputValue("");

        handleFetch(texto);
    };

    const handleKeyDown = (e) => {
        if (e.key === 'Enter') {
            handleSendMessage();
        }
    };
}
