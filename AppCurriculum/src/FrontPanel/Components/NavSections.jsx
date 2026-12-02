import React from "react";
import { FiLock } from "react-icons/fi";
import "./Styles/NavSections.css";
import { NAV_SECTIONS } from "../navSectionsConfig";

export default function NavSections({
  sections = NAV_SECTIONS,
  activeSection,
  onSelectSection,
  isAuthenticated = false,
}) {
  return (
    <div className="Nav-Sections">
      {sections.map((sec, index) => {
        const id = typeof sec === "string" ? sec : sec.id;
        const label = typeof sec === "string" ? sec : sec.label || sec.id;
        const isActive = isAuthenticated && activeSection === id;
        const isLocked = !isAuthenticated;
        return (
          <div
            key={id || index}
            role="button"
            tabIndex={0}
            aria-disabled={isLocked}
            title={isLocked ? "Regístrate o inicia sesión para acceder" : label}
            className={`Nav-Section-Item ${isActive ? "active" : ""} ${isLocked ? "locked" : ""}`}
            onClick={() => onSelectSection && onSelectSection(id)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelectSection && onSelectSection(id);
              }
            }}
          >
            {isLocked && <FiLock size={12} className="Nav-Section-Lock" />}
            <span>{label}</span>
          </div>
        );
      })}
    </div>
  );
}
