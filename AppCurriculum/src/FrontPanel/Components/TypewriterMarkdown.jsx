import React, { useState, useEffect, useRef } from "react";
import Markdown from "react-markdown";

/**
 * TypewriterMarkdown Component
 * Renderiza texto en formato Markdown con animación de escritura palabra por palabra.
 * 
 * Props:
 * - content: Texto Markdown a renderizar.
 * - isNew: Si es true, activa la animación de escritura. Si es false, muestra el texto de inmediato.
 * - onUpdate: Callback ejecutado en cada paso de escritura (ideal para auto-scroll).
 * - speed: Velocidad en ms por palabra (opcional).
 */
export default function TypewriterMarkdown({ content, isNew = false, onUpdate, speed }) {
  const [displayedText, setDisplayedText] = useState(() => (isNew ? "" : (content || "")));
  const [isTyping, setIsTyping] = useState(() => !!isNew);
  const contentRef = useRef(content || "");
  contentRef.current = content || "";
  const hasAnimatedRef = useRef(!isNew);

  useEffect(() => {
    // Si no es nuevo o ya fue animado previamente, mostrar el texto completo directamente
    if (!isNew || hasAnimatedRef.current) {
      setDisplayedText(content || "");
      setIsTyping(false);
      return;
    }

    if (!content || typeof content !== "string") {
      setDisplayedText("");
      setIsTyping(false);
      return;
    }

    // Dividir en tokens (palabras y bloques de espacios/saltos de línea) para preservar el formato exacto
    const tokens = content.match(/\S+|\s+/g) || [content];
    if (tokens.length === 0) {
      setDisplayedText(content);
      setIsTyping(false);
      return;
    }

    setIsTyping(true);
    let tokenIndex = 0;

    // Velocidad adaptativa para que textos extensos no tarden demasiado:
    // - Más de 200 tokens: 3 tokens por tick (~15ms)
    // - Más de 100 tokens: 2 tokens por tick (~18ms)
    // - Menos de 100 tokens: 1 token por tick (~22ms)
    const stepSize = tokens.length > 200 ? 3 : tokens.length > 100 ? 2 : 1;
    const intervalMs = speed || (tokens.length > 150 ? 16 : 22);

    const timer = setInterval(() => {
      tokenIndex += stepSize;
      if (tokenIndex >= tokens.length) {
        setDisplayedText(contentRef.current);
        setIsTyping(false);
        hasAnimatedRef.current = true;
        clearInterval(timer);
      } else {
        const partial = tokens.slice(0, tokenIndex).join("");
        setDisplayedText(partial);
      }
      if (onUpdate) {
        try {
          onUpdate();
        } catch (_) { }
      }
    }, intervalMs);

    return () => clearInterval(timer);
  }, [content, isNew, speed]);

  // Permitir al usuario saltar la animación haciendo clic en la respuesta
  const handleSkip = () => {
    if (isTyping) {
      setDisplayedText(content || "");
      setIsTyping(false);
      hasAnimatedRef.current = true;
      if (onUpdate) {
        try {
          onUpdate();
        } catch (_) { }
      }
    }
  };

  return (
    <div 
      className="typewriter-container" 
      onClick={handleSkip}
      title={isTyping ? "Clic para mostrar el texto completo inmediatamente" : ""}
      style={{ cursor: isTyping ? "pointer" : "inherit", width: "100%" }}
    >
      <Markdown>{displayedText}</Markdown>
      {isTyping && <span className="typewriter-cursor">▍</span>}
    </div>
  );
}

