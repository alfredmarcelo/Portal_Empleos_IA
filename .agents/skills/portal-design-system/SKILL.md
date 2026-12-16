---
name: portal-design-system
description: >-
  Arquitectura de diseño, sistema visual y especificaciones UI de AutoEmpleo (Portal de Empleos IA).
  Utiliza esta skill cuando crees, modifiques o extiendas componentes, vistas, tarjetas, estilos o
  layouts, garantizando coherencia estricta con los colores, tipografía, cajas, bordes y estructura de la app.
---

# Sistema de Diseño — AutoEmpleo

> [!IMPORTANT]
> Este documento es la **fuente de verdad** para crear cualquier elemento visual nuevo en la app.
> Todo componente, caja, tarjeta, botón o layout DEBE seguir estas reglas para verse idéntico al
> resto de la interfaz. Léelo completo antes de escribir CSS o JSX nuevo.
>
> **Verificado contra la app viva** (`AppCurriculum`, dev server `:5173`) mediante screenshots y
> extracción de `getComputedStyle` del DOM real (dic 2026). Referencias visuales en
> `screenshots_ui/` (raíz del repo).

**Alcance:** cubre todas las pantallas de la app EXCEPTO `Pruebas_IA_Screen` (`/pruebas-ia`) y
`CV_enviados_Screen` (sección "Cv enviados"). Sus estilos (`Pruebas_IA_Styles.css`,
`cvEnviados.css`, `CV_enviados_styles.css`) están fuera de este sistema.

---

## 1. Filosofía Visual

| Principio | Descripción |
|:---|:---|
| **Planitud** | Sin gradientes en UI (única excepción: `btn-save-cv-large` dirty). Fondos sólidos. Sombras solo para elevación funcional (`0 4px 12px rgba(0,0,0,0.08)`). |
| **Transparencia sutil** | Tarjetas interactivas usan fondos translúcidos (`rgba(255,255,255,0.08)`) con `backdrop-filter: blur(5px)` y bordes `1px solid rgba(255,255,255,0.15)`. En light mode estos rgba se invierten a `rgba(0,0,0,0.05)` vía overrides `:root`. |
| **Bimodal estricto** | Todo color que toca fondo, texto o borde **debe** salir de una variable CSS. Nunca hardcodear `#ffffff` ni `#121212` directamente (salvo la lista de excepciones de §2.2). |
| **Esquinas redondeadas** | Nunca cuadradas. Radios estandarizados (ver §4). |
| **Transiciones suaves** | Todo hover, expansión y cambio de estado lleva `transition: all 0.2s ease` como mínimo. |
| **Tema por defecto** | La app arranca en **dark** (`ThemeProvider` con `useState("dark")` + `data-theme` en `<html>`). El light mode se aplica cambiando `data-theme="light"`. |
| **Pantallas always-dark** | `/registro`, CorreoSetup y el wizard `/crear-curriculum` tienen fondo negro fijo (`#000000`) e inputs `#474747` hardcodeados: NO dependen del tema. |

---

## 2. Tokens de Color (Variables CSS)

Definidas en `AppCurriculum/src/FrontPanel/Styles/theme.css`. `:root` = valores **light** (default
del CSS); `[data-theme="dark"]` = valores dark. El JS aplica `data-theme` según `ThemeContext`.

### 2.1 Paleta Completa

| Variable | Dark | Light | Cuándo usarla |
|:---|:---|:---|:---|
| `--bg-primary` | `#121212` | `#ffffff` | Fondo de toda la app, paneles principales, input de chat interno |
| `--bg-secondary` | `#1e1e1e` | `#f8f9fa` | Tarjetas, sidebars, inputs, paneles laterales, cajas de estado |
| `--bg-tertiary` | `#2c2c2c` | `#f1f3f5` | Cajas internas, secciones de formulario, sub-items de tarjetas, headers de panel, tabs container |
| `--bg-hover` | `#3a3a3a` | `#e9ecef` | Estado hover de cualquier superficie interactiva |
| `--text-primary` | `#e9ecef` | `#212529` | Títulos, texto principal, etiquetas importantes |
| `--text-secondary` | `#adb5bd` | `#6c757d` | Subtítulos, metadatos, placeholders, labels |
| `--border-color` | `#495057` | `#dee2e6` | Bordes de cajas, inputs, separadores visibles |
| `--border-light` | `rgba(255,255,255,0.05)` | `rgba(0,0,0,0.05)` | Divisores sutiles internos |
| `--icon-color` | `#ced4da` | `#495057` | Iconos de navegación |
| `--accent-color` | `#4dabf7` | `#007bff` | Botones primarios, link activo, badges de acción, eyebrows, focus |
| `--job-frame-bg` | `#1e1e1e` | `#ffffff` | Fondo del frame de detalle de vacante |

Tokens globales en `src/index.css` (`:root`):

```css
--header-height: 40px;   /* 52px en ≤820px */
--font-body: "Plus Jakarta Sans Variable", system-ui, Avenir, Helvetica, Arial, sans-serif;
--font-display: "Space Grotesk Variable", "Plus Jakarta Sans Variable", system-ui, sans-serif;
```

### 2.2 Colores Hardcodeados Permitidos

Estos son los únicos valores que pueden aparecer directamente en CSS sin variable:

| Color | Valor | Uso permitido |
|:---|:---|:---|
| Negro puro | `#000000` / `black` | `#Header`, `#NombreDePagina`, `.Container` (registro), `.WizardCV-Container`, tag "Principal" del CV |
| Gris chat/input registro | `#474747` | Interior `#chat` del panel IA, `.Registro-Input`, `.Registro-Submit-Btn` (hover `#5a5a5a`, focus `#525252`) |
| Blanco lienzo imágenes | `#ffffff` | `.Input-Card-Image-Space*`, `.cv-sheet` / documentos CV (siempre blancos) |
| Verde éxito | `#10b981` | Tags "Principal"/"Aplicada", checkmarks beneficios, progress fill wizard, botones verdes, `status-ok` |
| Rojo peligro | `#ef4444` | Botones eliminar, alertas destructivas, tags expirada, `status-error` |
| Ámbar warning | `#f59e0b` | Estados "mejorable"/unsaved, dot-status, nivel CV medio-bajo |
| Amarillo sync | `#eab308` | `badge-mongo.saving`, `btn-tool-active` |
| Índigo upload | `#6366f1` / `#818cf8` | `item_curriculum_upload` (subir CV con IA) |
| Azul botón/save | `#2563eb` / `#1d4ed8` | `btn-primary` fallback, gradiente `btn-save-cv-large` dirty, acento doc cronológico |
| Azul funcional | `#0284c7` | Acento doc CV funcional |
| Panel izq. registro | `#ebebeb` | `.Left-Container` (texto `#111111`) |
| Chips registro | `#3a3a3a` / `#4b4b4b` | `.Registro-Chip` y hover |
| Gris disabled | `#6c757d` | `.Map-Item-Button.is-unavailable` |
| Paleta slate docs | `#0f172a` `#1e293b` `#334155` `#475569` `#64748b` `#cbd5e1` `#e2e8f0` `#f1f5f9` `#f8fafc` | Solo dentro de los documentos CV (`.crono-*`, `.funcional-*`) |
| Placeholder icon-card | `#94a3b8` | `.Input-Card-Image-Placeholder` |

---

## 3. Tipografía

### 3.1 Familia Tipográfica (Pareja)

AutoEmpleo usa una **pareja de dos familias** autoalojadas vía `@fontsource-variable` (importadas en `src/main.jsx`):

| Rol | Familia | Peso variable | Itálica | Token CSS |
|:---|:---|:---|:---|:---|
| **UI / cuerpo** (texto, inputs, tarjetas, listas, formularios) | Plus Jakarta Sans Variable | `200–800` | Sí (real) | `--font-body` |
| **Display / marca** (logo AUTOEMPLEO, números de calidad CV, badges numéricos, eyebrows) | Space Grotesk Variable | `300–700` | No | `--font-display` |

**Reglas de uso:**
- Todo texto de UI usa `var(--font-body)` (o hereda del `:root`). No hardcodear stacks del sistema.
- `var(--font-display)` solo para marca/display: `#NombreDePagina`, `.cv-calidad-title`, `.cv-calidad-ring-num`, `.cv-guia-title`, `.searching-count-badge`, `.ia-auto-limit-badge`. Nunca para cuerpo largo.
- **Excepción:** los documentos CV Harvard conservan `"Times New Roman", Times, "Georgia", Garamond, serif` a propósito. Los docs Cronológico/Funcional usan `var(--font-body)`. No unificar.
- `font-synthesis: none` está activo globalmente. Para énfasis usar `font-style: italic` (Plus Jakarta Sans tiene itálica real).
- `#NombreDePagina`: `var(--font-display)`, bold, `letter-spacing: 0.5px`, `font-size: large` (≈18px), color `var(--text-primary)` sobre negro.

### 3.2 Escala Tipográfica Exacta

| Rol | Tamaño | Peso | Estilo | Ejemplo |
|:---|:---|:---|:---|:---|
| Título hero (home) | `51.2px` (`3.2em`) | `200` | `oblique` | "Que empleo buscas?" |
| Título de vacante (detalle) | `30px` | `700` | normal, `::first-letter` uppercase | "Jardinero" |
| Título wizard (pregunta) | `clamp(24px, 3vw, 32px)` | `700` | normal | Wizard question |
| Nombre de app (header) | `18px` | `700` | normal, display font | "AUTOEMPLEO" |
| Brand registro | `30px` | `800`, `letter-spacing: 0.4px` | normal | Hero registro |
| Hero registro | `clamp(38px, 3vw, 45px)` | `700`, `letter-spacing: -0.3px` | normal | Left container |
| Título de tarjeta (home) | `18px` | `600`, `letter-spacing: -0.3px` | normal | "Todas las vacantes" |
| Título de item en lista | `15px` | `600`, line-height `1.35` | normal, clamp 2 líneas | "Coordinador de Operaciones" |
| Título de sección vacante | `16.5px` | `700`, uppercase, `letter-spacing: 0.5px` | normal | "DESCRIPCIÓN DEL PUESTO" |
| Título de sección editor | `12px` | `700`, uppercase, `letter-spacing: 0.6px` | normal | "EXPERIENCIA" |
| Label de categoría | `12px` | `600`, uppercase, `letter-spacing: 0.8px` | normal | "BÚSQUEDA RÁPIDA" |
| Eyebrow wizard | `12px` | `700`, uppercase, `letter-spacing: 0.8px`, color `#4dabf7` | normal | Paso actual |
| Cuerpo / descripción | `13px–15px` | `400` | `line-height: 1.4–1.6` | texto largo |
| Input de texto (búsqueda) | `14px` | `400` | normal | placeholder del buscador |
| Input formulario editor | `12.5px` | `400` | normal | `.form-input` |
| Input registro | `14px` | `400` | normal | `.Registro-Input` |
| Subtítulo / metadata | `12.5px` | `400` | normal | "Explora todas las vacantes" |
| Valor de detalle vacante | `14.5px` | `600` | `::first-letter` uppercase | Salario |
| Badge de modalidad | `12px` | `500` | normal | "Presencial" |
| Tag de estado | `10–11px` | `600–700`, uppercase, `letter-spacing: 0.3–0.5px` | normal | "APLICADA" / "EXPIRADA" |
| Micro-labels | `9–10px` | `700`, uppercase | normal | "PRINCIPAL" |
| Texto chat usuario | `13.5px` | `400`, line-height `1.4` | normal | burbuja |
| Texto chat asistente | `15px` | `400` | normal | markdown |

---

## 4. Border Radius

| Elemento | Radio |
|:---|:---|
| Paneles y contenedores grandes | `10px` ó `12px` |
| Estante de CVs, barra CV | `10px` (estante) / `12px` (items) |
| Tarjetas individuales | `10px` ó `12px` |
| Inputs de texto (búsqueda) | `20px` (píldora) |
| Inputs de formulario/editor | `8px` |
| Inputs registro | `8px` |
| Botones de acción (píldora) | `100px` |
| Botones de herramienta (`.btn-tool`) | `8px` |
| Badges y tags | `12px` ó `16px` |
| Chips de habilidades editor | `6px` |
| Chips wizard/registro (píldora) | `100px` / `999px` |
| Iconos circulares | `100%` / `50%` |
| Logo header | `10px 0px 10px 0px` (asimétrico diagonal) |
| Logo brand registro | `7px 0 7px 0` |
| Documentos CV | `3px` |
| Tooltips | `6px` |
| Sub-items dentro de tarjetas chat | `8px` |

---

## 5. Sombras y Elevación

| Nivel | Valor | Uso |
|:---|:---|:---|
| Reposo | `box-shadow: 0 4px 12px rgba(0,0,0,0.08)` | Tarjetas en estado normal, `.cv-calidad-panel.is-open` |
| Hover tarjeta home | `box-shadow: 0 12px 28px rgba(0,0,0,0.25)` | `.Input-Card:hover` (+ `translateY(-5px)`) |
| Seleccionado CV | `box-shadow: 0 4px 14px rgba(0,0,0,0.25)` | `.item_curriculum.selected` |
| Documento CV | `box-shadow: 0 4px 18px rgba(0,0,0,0.22–0.25)` | `.cv-sheet` / `.preview-document` |
| Header expandido | `box-shadow: 0 16px 36px rgba(0,0,0,0.35)` | `#Header.expanded` |
| Header mobile menu | `box-shadow: 0 16px 36px rgba(0,0,0,0.45)` | `#Header.mobile-menu-open` |
| Botón circular de lista | `box-shadow: 0 2px 5px rgba(0,0,0,0.2)` | `.Map-Item-Button` |
| Tooltip | `box-shadow: 0 4px 12px rgba(0,0,0,0.22)` | `.Map-Item-Tooltip` |
| Tab activo | `box-shadow: 0 2px 5px rgba(0,0,0,0.12)` | `.cv-calidad-tab.active`, `.format-toggle-btn.active` |
| Save dirty (gradiente) | `box-shadow: 0 4px 14px rgba(37,99,235,0.35)` | `.btn-save-cv-large.btn-save-cv-dirty` |
| FAB mobile IA | `box-shadow: 0 8px 24px rgba(0,0,0,0.35)` | `#Mobile-IA-Fab` |

---

## 6. Espaciado (`gap`, `padding`, `margin`)

| Contexto | Valor |
|:---|:---|
| Entre columnas principales del layout de resultados | `15px` |
| Entre tarjetas en listas verticales | `10px` – `12px` |
| Padding interior de un panel | `12px 14px` – `16px 18px` |
| Padding de un input de búsqueda | `9px 16px` |
| Padding de un input de formulario | `8px 12px` |
| Padding de un input de registro | `0 14px` (altura fija `46px`) |
| Gap entre campos de formulario | `8px` – `10px` (editor), `14px` (registro grid), `18px` (registro form) |
| Gap entre detalles (icon + text) | `5px` – `6px` |
| Padding de tarjeta de búsqueda rápida (zona texto) | `16px 20px` |
| Gap entre tarjetas de búsqueda rápida | `24px` |
| Gap entre chips/tags | `6px` |
| Padding header top bar | `0 20px`, gap `20px` |
| Padding contenedor vacante | `14px 16px 22px 16px` |
| Padding wizard main | `24px 28px 56px` (max-width `780px`) |

---

## 7. Transiciones y Animaciones

| Elemento | Transición |
|:---|:---|
| Hover genérico | `transition: all 0.2s ease` |
| Hover de tarjeta (elevación) | `transition: transform 0.25s ease, box-shadow 0.25s ease, border-color 0.25s ease` |
| Input focus | `transition: border-color 0.2s ease` |
| Expansión del header | `transition: height 0.45s cubic-bezier(0.4, 0, 0.2, 1), box-shadow 0.45s ease` |
| Búsqueda (subida del input) | `transition: margin-top 0.75s cubic-bezier(0.16, 1, 0.3, 1)` |
| Columnas resultados | `transition: all 0.6s cubic-bezier(0.4, 0, 0.2, 1)` |
| Fade-in de resultados | `animation: resultsSlideUp 0.55s cubic-bezier(0.16, 1, 0.3, 1)` (translateY 24px→0) |
| Aparición de tabs/badges flotantes | `animation: fadeInTabs 0.35s cubic-bezier(0.16, 1, 0.3, 1)` (translateY -8px→0) |
| Spinner de carga | `animation: girar-ruedita 0.85s linear infinite` |
| Cursor typewriter IA | `animation: typewriter-blink 0.75s infinite` |
| Dots de carga vacante | `animation: vacantes-dot-bounce 0.9s ease-in-out infinite` (delays 0.15s/0.3s) |
| Pulso botón cancelando | `animation: vacantes-auto-pulse 1.5s ease-in-out infinite` |
| Fade-in wizard/correo | `animation: correoFadeIn 0.25s ease` |
| Skeleton iframe | `animation: skeletonShimmer 1.5s ease-in-out infinite` |

---

## 8. Componentes Reutilizables

### 8.1 Botón Primario (Píldora Azul)

```css
.btn-primary {
    background-color: var(--accent-color, #2563eb);
    color: #ffffff;
    border: 1px solid transparent;
    border-radius: 100px;
    height: 36px;             /* 32px small; 40px en mobile vacante */
    padding: 0 14px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    transition: all 0.2s ease;
}
.btn-primary:hover:not(:disabled) { filter: brightness(1.1); }
.btn-primary:disabled { opacity: 0.65; cursor: not-allowed; }
```

Variantes de estado (patrón `Vacantes-Apply-Btn`):
- `.btn-secondary`: `background: var(--bg-secondary); color: var(--text-primary); border: 1px solid var(--border-color)` → hover `var(--bg-primary)`.
- `.btn-blocked`: `background: rgba(239,68,68,0.12); color: #ef4444; border: 1px solid rgba(239,68,68,0.4)`.
- `.btn-cancelling`: igual que blocked + `animation: vacantes-auto-pulse` + chip interno `.vacantes-stop-chip`.
- Botón verde (wizard/correo): `background: #10b981; border-color: transparent; color: #fff` → hover `filter: brightness(1.08)`.

### 8.2 Botón de Herramienta (`.btn-tool`, 32px)

```css
.btn-tool {
    width: 32px; height: 32px;
    border: 1px solid var(--border-color);
    border-radius: 8px;
    background-color: var(--bg-secondary);
    color: var(--text-primary);
    display: inline-flex; align-items: center; justify-content: center;
    transition: all 0.2s ease;
}
.btn-tool:hover { background-color: var(--bg-hover); border-color: var(--accent-color); color: var(--accent-color); }
.btn-tool-danger:hover { background-color: rgba(239,68,68,0.15); border-color: #ef4444; color: #ef4444; }
.btn-tool:disabled { opacity: 0.3; cursor: not-allowed; }
```

### 8.3 Botón de Acción Píldora Compacta (`.ia-auto-pill-btn`, 28px)

```css
.ia-auto-pill-btn {
    display: inline-flex; align-items: center; gap: 5px;
    min-height: 28px; padding: 4px 11px;
    border-radius: 100px;
    border: 1px solid var(--border-color);
    background-color: var(--bg-secondary);
    color: var(--text-primary);
    font-size: 11.5px; font-weight: 600;
    transition: all 0.2s ease;
}
.ia-auto-pill-btn:hover:not(:disabled) { background-color: var(--bg-hover); border-color: var(--accent-color); }
.ia-auto-pill-btn.is-primary { background-color: var(--accent-color, #2563eb); border-color: transparent; color: #fff; }
.ia-auto-pill-btn.is-danger { color: #ef4444; border-color: rgba(239,68,68,0.45); }
```

### 8.4 Inputs de Texto

```css
/* Búsqueda principal (píldora) */
#TextInput {
    min-height: 40px; height: 40px; max-height: 180px;
    border-radius: 20px;
    padding: 9px 16px;
    border: 1px solid var(--border-color);
    background-color: var(--bg-secondary);
    color: var(--text-primary);
    font-size: 14px; line-height: 1.4;
    outline: none; resize: none;
    transition: height 0.25s ease, border-color 0.2s ease;
    scrollbar-width: none;
}
#TextInput:focus { border-color: var(--accent-color, #4dabf7); }

/* Formulario editor (caja 8px) */
.form-input {
    background-color: var(--bg-tertiary);
    border: 1px solid var(--border-color);
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 12.5px;
    color: var(--text-primary);
    height: 55px; width: 100%;
    transition: border-color 0.2s ease;
}
.form-input:focus { border-color: var(--accent-color); }

/* Registro (always-dark) */
.Registro-Input {
    width: 100%; height: 46px;
    background-color: #474747;
    color: #ffffff;
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 8px;
    padding: 0 14px;
    font-size: 14px;
}
.Registro-Input:focus { border-color: #4dabf7; background-color: #525252; }
.Registro-Input::placeholder { color: #adb5bd; }

/* Textarea editor */
.form-textarea { /* igual que .form-input + resize: vertical; min-height: 50px; height: 150px; line-height: 1.5 */ }
```

Regla general: todo input lleva `outline: none`, `font-family: inherit`, focus con `border-color: var(--accent-color)` (o `#4dabf7` en registro), placeholder `var(--text-secondary)` (o `#adb5bd` en registro).

### 8.5 Tarjeta de Contenido (`.Map-Item` Pattern)

Patrón reutilizado en: lista de vacantes, cualquier lista de items seleccionables.

```css
.Map-Item {
    width: 100%;
    min-height: 115px;
    padding: 14px 16px;
    border-radius: 10px;
    background-color: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.15);
    color: var(--text-primary);
    display: flex; flex-direction: column;
    justify-content: space-between; gap: 10px;
    cursor: pointer;
    transition: all 0.2s ease;
    backdrop-filter: blur(5px);
    position: relative;
    box-sizing: border-box;
}
.Map-Item:hover {
    background-color: rgba(255, 255, 255, 0.15);
    transform: translateY(-1px);
    border-color: rgba(255, 255, 255, 0.3);
}
.Map-Item.selected { background-color: var(--bg-primary); border-color: rgba(255,255,255,0.5); }
.Map-Item.applied { background-color: rgba(16,185,129,0.09); border-color: rgba(16,185,129,0.34); }
.Map-Item.automating { border-color: var(--accent-color); }
.Map-Item.is-expired { background-color: rgba(239,68,68,0.06); border-color: rgba(239,68,68,0.34); }
```

Light mode: overrides `:root` invierten los rgba a `rgba(0,0,0,0.05/0.1/0.15)`.

Sub-elementos: `.Map-Item-Title` (15px/600, clamp 2), `.Map-Item-Modalidad` (badge 12px), `.Map-Item-Details` (grid 1 col, gap 6px, `padding-right: 36px`), `.Detail-Label`/`.Detail-Value` (13px).

### 8.6 Tarjeta de Búsqueda Rápida (`.Input-Card`, home)

```css
.Input-Card {
    flex: 1; min-width: 250px; max-width: 300px; height: 230px;
    border-radius: 10px;
    border: 1px solid var(--border-color);
    background-color: var(--bg-secondary);
    display: flex; flex-direction: column; overflow: hidden;
    cursor: pointer;
    box-shadow: 0 4px 12px rgba(0,0,0,0.08);
    transition: transform 0.25s ease, box-shadow 0.25s ease, border-color 0.25s ease;
}
.Input-Card:hover { transform: translateY(-5px); box-shadow: 0 12px 28px rgba(0,0,0,0.25); border-color: #000000; }
```

Estructura: `.Input-Card-Text` (40%, padding `16px 20px`, título 18px/600 + subtítulo 12.5px) + `.Input-Card-Image-Space1/2/3` (60%, fondo `#ffffff`, `object-fit: cover`; Space1 tiene `border-start-start-radius: 40px`, Space3 `border-start-end-radius: 40px`).

### 8.7 Tarjetas de Chat IA (lote/búsqueda)

```css
.ia-lote-card, .ia-search-card {
    margin-top: 8px; padding: 10px 12px;
    border-radius: 10px;
    background-color: var(--bg-secondary);
    border: 1px solid var(--border-color);
    display: flex; flex-direction: column; gap: 8px;
}
.ia-lote-item, .ia-search-item {
    padding: 7px 9px; border-radius: 8px;
    background-color: var(--bg-tertiary);
    border: 1px solid var(--border-color);
    cursor: pointer; transition: all 0.2s ease;
    display: flex; flex-direction: column; gap: 3px;
}
.ia-lote-item:hover, .ia-search-item:hover { background-color: var(--bg-hover); border-color: var(--accent-color); }
```

Internos: título 12px/600, meta 10.5px secondary, `.ia-lote-badge`/`.ia-search-badge` (10.5px, pill 12px, bg-tertiary), `.ia-search-mini-chip` (10px, radio 6px; variantes `.is-auto` accent, `.is-applied` verde), estado con colores `.is-running` accent / `.is-ok` #10b981 / `.is-error` #ef4444.

### 8.8 Badge / Tag

```css
/* Modalidad (lista vacantes) */
.badge-modalidad {
    font-size: 12px; font-weight: 500;
    color: var(--text-secondary);
    background-color: rgba(255,255,255,0.1);
    padding: 2px 8px; border-radius: 12px;
    white-space: nowrap;
}

/* Tag detalle vacante (pill acento) */
.Vacantes-Tag {
    font-size: 11px; font-weight: 600;
    padding: 4px 10px; border-radius: 16px;
    background-color: var(--bg-secondary);
    color: var(--accent-color, #3b82f6);
    border: 1px solid var(--border-color);
    text-transform: uppercase; letter-spacing: 0.5px;
}
.Vacantes-Tag.is-expired { color: #ef4444; background-color: rgba(239,68,68,0.12); border-color: rgba(239,68,68,0.36); }

/* Tag estado aplicada/expirada (lista) */
.Map-Item-Applied-Tag { font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.3px; color: #10b981; background-color: rgba(16,185,129,0.14); border: 1px solid rgba(16,185,129,0.35); padding: 2px 7px; border-radius: 12px; }
.Map-Item-Expired-Tag { /* análogo con #ef4444 y rgba(239,68,68,0.12/0.36) */ }

/* Tag Principal (negro) */
.item_curriculum_tag { font-size: 9px; font-weight: 700; background: black; color: white; padding: 2px 6px; border-radius: 8px; text-transform: uppercase; letter-spacing: 0.4px; }

/* Badge sync MongoDB */
.badge-mongo { display: inline-flex; align-items: center; gap: 5px; font-size: 11px; font-weight: 500; padding: 2.5px 9px; border-radius: 100px; }
.badge-mongo.synced { background-color: rgba(16,185,129,0.12); color: #10b981; border: 1px solid rgba(16,185,129,0.3); }
.badge-mongo.saving { background-color: rgba(234,179,8,0.12); color: #eab308; border: 1px solid rgba(234,179,8,0.3); }
.badge-mongo.error  { background-color: rgba(239,68,68,0.12); color: #ef4444; border: 1px solid rgba(239,68,68,0.3); }
```

### 8.9 Sección de Formulario

```css
.form-section { display: flex; flex-direction: column; gap: 8px; padding: 10px 0 0 0; }
.form-section-title {
    font-size: 12px; font-weight: 700;
    text-transform: uppercase; letter-spacing: 0.6px;
    display: flex; align-items: center; gap: 7px;
}
.form-row { display: flex; gap: 8px; }
.form-row > * { flex: 1; min-width: 0; }

/* Sub-sección repetible (experiencia/educación) */
.form-subsection {
    display: flex; flex-direction: column; gap: 6px;
    padding: 10px 12px;
    background-color: var(--bg-tertiary);
    border-radius: 8px;
    border: 1px solid var(--border-light);
}
.form-subsection-number { font-size: 10px; font-weight: 700; color: var(--text-secondary); text-transform: uppercase; letter-spacing: 0.5px; }
```

### 8.10 Chip de Skill / Tag Removible

```css
.chip {
    display: inline-flex; align-items: center; gap: 6px;
    background-color: rgba(255,255,255,0.08);
    border: 1px solid var(--border-color);
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 11.5px;
    color: var(--text-primary);
    transition: all 0.2s ease;
}
.chip:hover { border-color: var(--accent-color); }
.chip-remove:hover { opacity: 1; color: #ef4444; }
```

Chips píldora (wizard/registro/verbos): `border-radius: 100px/999px`, padding `6px 12px` o `3px 9px`, activos con `rgba(16,185,129,0.2)` + border `#10b981` (wizard) o `rgba(77,171,247,0.22)` + border `#4dabf7` (registro).

### 8.11 Botón Circular de Icono

```css
/* Grande (búsqueda) */
#Upload-File-Icon { width: 40px; height: 40px; border-radius: 100%; background-color: var(--text-primary); display: flex; align-items: center; justify-content: center; flex-shrink: 0; }

/* Pequeño (lista vacantes, 28px) */
.Map-Item-Button {
    width: 28px; height: 28px;
    background-color: var(--text-primary); color: var(--bg-primary);
    border-radius: 50%;
    display: flex; justify-content: center; align-items: center;
    box-shadow: 0 2px 5px rgba(0,0,0,0.2);
    transition: transform 0.2s ease;
}
.Map-Item:hover .Map-Item-Button { transform: scale(1.1); }
.Map-Item-Button.is-unavailable { background-color: #6c757d; color: #e9ecef; opacity: 0.65; }
.Map-Item-Button.is-automating { background-color: var(--accent-color); color: #fff; }
.Map-Item-Button.is-expired { background-color: #ef4444; color: #fff; }
```

Botón circular con tooltip: `.Map-Item-Tooltip` (bg-primary, border-color, radio 6px, 11px/500, aparece con opacity/translateY 0.16s).

### 8.12 Chat IA (columna izquierda de resultados)

```css
/* Burbuja usuario */
.ia-user-bubble {
    align-self: flex-end;
    background-color: var(--text-primary);
    color: var(--bg-primary);
    padding: 8px 14px;
    border-radius: 14px 14px 2px 14px;
    max-width: 85%;
    font-size: 13.5px; line-height: 1.4;
}
/* Mensaje asistente */
.ia-assistant-message { align-self: flex-start; width: 100%; font-size: 15px; color: var(--text-primary); }

/* Contenedor input chat */
#IA-chat-Container { height: 142px; min-height: 128px; padding: 5px; background-color: var(--bg-primary); }
#chat { border-radius: 5px; padding: 4px 6px; background-color: #474747; display: flex; flex-direction: column; }
#IA-chat { background-color: transparent; color: #ffffff; font-size: 13px; border: none; resize: none; }
#IA-chat::placeholder { color: rgba(255,255,255,0.6); }
```

Chat flotante (`Llm_chat`, vista propia): `.Chat-Container` `min(680px, 92%)`, radio `12px`, borde `var(--border-color)`, sombra reposo. Burbujas `.Message-Bubble` radio `18px`, padding `12px 16px`, 15px; usuario: bg `var(--text-primary)` + `border-bottom-right-radius: 4px`; IA: bg `var(--bg-secondary)` + borde `var(--border-light)` + `border-bottom-left-radius: 4px`. Input `.Chat-Input` radio `25px`; send circular 40px.

### 8.13 Cajas de Estado / Alertas

Patrón único: caja con `border-radius: 10px`, `padding: 9–12px`, `font-size: 11.5–12.5px`, borde según estado.

```css
.Vacantes-Auto-Status {
    display: flex; flex-direction: column; gap: 6px;
    padding: 10px 12px; border-radius: 10px;
    background-color: var(--bg-secondary);
    border: 1px solid var(--border-color);
    font-size: 12.5px; line-height: 1.4;
}
.Vacantes-Auto-Status.status-ok      { border-color: #10b981; }
.Vacantes-Auto-Status.status-error   { border-color: #ef4444; }
.Vacantes-Auto-Status.status-cancelled { border-color: rgba(239,68,68,0.45); }
```

Variantes con fondo tenido: éxito `rgba(16,185,129,0.09–0.12)` + border `rgba(16,185,129,0.3–0.4)`; error `rgba(239,68,68,0.12)` + border `rgba(239,68,68,0.4)`; warning `rgba(245,158,11,...)`; info `rgba(255,255,255,0.05)` + border `rgba(255,255,255,0.12)` (registro guard notice).

### 8.14 Acordeón de Tabs (`.ia-auto-tab-*`)

```css
.ia-auto-tab-btn {
    width: 100%; padding: 7px 9px;
    border-radius: 8px;
    background-color: var(--bg-tertiary);
    border: 1px solid var(--border-color);
    color: var(--text-primary);
    display: flex; flex-direction: column; gap: 3px;
    transition: all 0.2s ease;
}
.ia-auto-tab-btn:hover { background-color: var(--bg-hover); border-color: var(--accent-color); }
.ia-auto-tab-btn.is-open { border-bottom-left-radius: 0; border-bottom-right-radius: 0; background-color: var(--bg-hover); border-color: var(--accent-color); }
/* Panel abierto: radius 0 0 8px 8px, border-top: none, bg-primary, animation fadeInTabPanel 0.18s */
```

Chevron rota 180° (`.is-rotated`). Pills de estado dentro: 10px/600, radio 10px.

### 8.15 Panel de Calidad del CV (`.cv-calidad-*`)

- Panel: `bg-secondary`, borde `--border-color`, radio `10px`; abierto → sombra reposo.
- Header: padding `10px 12px`, flex, hover `bg-tertiary`.
- Ring SVG 50px: stroke-width 4, `rotate(-90deg)`; color por nivel: excelente `#10b981`, bueno `var(--accent-color)`, mejorable `#f59e0b`, débil `#ef4444`. Número centrado: `--font-display` 13px/700 tabular-nums.
- Tabs: container `bg-tertiary` radio 8px padding 3px; tab activo `bg-primary` + borde + sombra `0 2px 5px rgba(0,0,0,0.12)`.
- Barras: height 5px, radio 999px, fill `.ok` verde / `.mid` accent / `.low` rojo.
- Ítems diagnóstico: radio 8px, `bg-tertiary`, borde `--border-light`, 12px; icono por severidad (alta rojo / media ámbar / baja accent / ok verde).
- Guía: `.cv-guia-card` radio 8px `bg-tertiary`; título `--font-display` 12.5px/700; etiquetas antes/después (rojo/verde tenue).

### 8.16 Wizard de Creación de CV (`.WizardCV-*`)

Fondo negro fijo. Contenido:

```css
.WizardCV-ChoiceCard {
    background-color: #121212;
    border: 1px solid rgba(255,255,255,0.14);
    border-radius: 12px;
    padding: 24px 22px;
    display: flex; flex-direction: column; align-items: flex-start; gap: 12px;
    transition: border-color 0.2s ease, transform 0.2s ease;
}
.WizardCV-ChoiceCard:hover { border-color: rgba(255,255,255,0.3); transform: translateY(-2px); }
.WizardCV-ChoiceCardHighlight { border-color: rgba(16,185,129,0.35); }
.WizardCV-ChoiceIcon { width: 48px; height: 48px; border-radius: 10px; background-color: rgba(255,255,255,0.08); color: #fff; }
.WizardCV-ChoiceIconAccent { background-color: rgba(16,185,129,0.14); color: #10b981; }
```

- Grid de opciones: 2 columnas, gap `18px`.
- `.WizardCV-StepBadge`: 12px/600, `rgba(255,255,255,0.08)` + border `rgba(255,255,255,0.14)`, radio 100px, padding `5px 12px`.
- `.WizardCV-ProgressTrack`: 3px `rgba(255,255,255,0.08)`; `.WizardCV-ProgressFill`: `#10b981`, `transition: width 0.3s ease`.
- `.WizardCV-AddItemBtn`: dashed `rgba(255,255,255,0.25)`, radio 8px, padding `8px 14px`, 13px/500.
- `.WizardCV-DeleteBtn`: transparente, hover `#ef4444`.
- Título pregunta: `clamp(24px,3vw,32px)`/700 blanco; subtítulo 14.5px `#adb5bd`.
- Textarea wizard: `min-height: 96px`, padding `12px 14px`, hereda estilo input registro.

### 8.17 Item de Estante de CV (`.item_curriculum`)

```css
.item_curriculum {
    min-width: 230px; max-width: 250px; height: 75px;
    background-color: rgba(255,255,255,0.08);
    border: 1px solid rgba(255,255,255,0.15);
    border-radius: 12px;
    padding: 10px 14px;
    display: flex; align-items: center; gap: 12px;
    cursor: pointer;
    transition: all 0.2s ease;
    backdrop-filter: blur(5px);
}
.item_curriculum.selected { background-color: rgba(255,255,255,0.25); border-color: rgba(255,255,255,0.5); box-shadow: 0 4px 14px rgba(0,0,0,0.25); }
.item_curriculum_new { min-width: 70px; max-width: 70px; justify-content: center; border-style: dashed; border-color: rgba(255,255,255,0.3); background-color: rgba(255,255,255,0.04); }
.item_curriculum_upload { border-style: dashed; border-color: var(--accent-color); background-color: var(--accent-color, #4dabf7); }
```

Internos: `.item_curriculum_title` 13px/700, `.item_curriculum_sub` 11px secondary, `.item_curriculum_date` 10px opacity 0.65. Light mode: rgba invertidos (`rgba(0,0,0,0.05/0.1/0.15)`); upload índigo `rgba(99,102,241,...)`.

### 8.18 Estados Vacíos / Bloqueados

```css
/* Sin ubicación (mapa) */
.Mapa-Sin-Ubicacion {
    background-color: var(--bg-secondary);
    border-radius: 12px;
    border: 1px dashed var(--border-color);
    /* centrado, icono circular 56px rgba(239,68,68,0.1) + #ef4444, badge pill 20px */
}
/* Página bloqueada */
.Vacantes-Page-Blocked { background-color: var(--bg-secondary); border-radius: 12px; /* centrado */ }
/* Sin resultados (chat flotante) */
.No-Results-Container { /* centrado; título 20px/600; icono 50px opacity 0.5 */ }
```

### 8.19 Indicador de Carga (3 puntos)

```css
#Load-Indicator-Container-Item { width: 10px; height: 10px; border-radius: 100px; background-color: var(--text-primary); }
/* gap 15px, centrado */
```

Variante inline: `.vacantes-load-dots span` 4px, `currentColor`, bounce 0.9s.

### 8.20 Documentos CV (excepción tipográfica)

Tres formatos en `.preview-document`, todos fondo `#ffffff`, max-width `816px`, radio `3px`, sombra `0 4px 18px rgba(0,0,0,0.25)`, padding `26px 32px`, min-height `820px`:

| Formato | Familia | Color texto | Acento |
|:---|:---|:---|:---|
| `.harvard-doc` | Times New Roman serif | `#000000` | líneas negras bajo títulos sección |
| `.cronologico-doc` | `var(--font-body)` | `#1e293b` | `#2563eb` (barra sección, timeline dots, subheading) |
| `.funcional-doc` | `var(--font-body)` | `#0f172a` | `#0284c7` (border-left títulos, skill cards) |

Nombre: 26px (harvard uppercase/letter-spacing 0.7px; crono/funcional weight 800 letter-spacing -0.4px). Sección: 15.5px/700 uppercase. Entries: role 14.5px/700, company 13.5px/600, bullets 14px disc. NO aplicar el sistema de temas a estos documentos.

---

## 9. Layouts de Pantalla

### 9.1 Header (todas las pantallas)

```
┌──────────────────────────────────────────────────────────────┐
│ #Header  bg:black  h:var(--header-height)=40px  z:100        │
│ #Header-Top-Bar: flex row, gap 20px, padding 0 20px          │
│ ┌─#Logo─┐ #NombreDePagina   .Nav-Sections  ...  [cuenta]     │
│ 30x25px   display 18px/700   items 15px                      │
│ radius    letter-spacing     gap 20px                        │
│ 10px 0 10 0              active=accent/600                   │
└──────────────────────────────────────────────────────────────┘
```

- `.Nav-Section-Item`: 15px, gap 5px con icono, hover opacity 0.8, `.active` → `var(--accent-color)` + weight 600, `.locked` → `var(--text-secondary)` opacity 0.72.
- `.Nav-Sections`: flex row, gap 20px.
- Expandido (`#Header.expanded`): `height: 100vh`, sombra fuerte, contenido en `#Header-Expanded-Content` (`calc(100vh - header-height)`).
- Mobile (≤820px): nav oculta, `#Header-Mobile-Toggle` 36px radio 10px, dropdown `#Header-Mobile-Dropdown` (bg negro, items radio 8px `rgba(255,255,255,0.06)`).

### 9.2 Home (Búsqueda Central)

```
┌─────────────────────────────────────────────────────────┐
│ #FrontPanel-Main  padding-top: var(--header-height)     │
│   #Text-Input-Section.section-center                   │
│     #front-panel-title  51.2px  weight:200  oblique    │
│     #TextInput-Content (width 53vh, gap 10px)          │
│       ┌─#TextInput píldora 20px──┐ ┌─#Upload-File-Icon┐│
│       │ 40px, bg-secondary       │ │ 40px circular    ││
│       └──────────────────────────┘ │ bg text-primary  ││
│                                    └──────────────────┘│
│   .Input-Cards-Section (90%, max 1050px, mt 40px)      │
│     .Input-Cards-Section-Label (12px uppercase)        │
│     .Input-Cards-Container (gap 24px)                  │
│     ┌─Input-Card 300x230─┐ x3  (40% texto / 60% imagen)│
│   .IA-Text-Container-Bottom (tabs adjunto flotantes)   │
└─────────────────────────────────────────────────────────┘
```

Al buscar: `.section-top` colapsa título y tarjetas (opacity 0, max-height 0, translateY).

### 9.3 Resultados de Búsqueda (3 Columnas)

```
┌─────────────────────────────────────────────────────────┐
│ #Job-Search-Section  gap:15px  padding:0 20px 12px 20px │
│   height: calc(95vh - header - 80px)                    │
├──────────┬──────────┬───────────────────────────────────┤
│ #IA-Col  │#Searching│ #Job-Search-Right-Col (50%)       │
│ 22%      │-Col 20%  │                                   │
│          │          │ ┌──Vacantes_screen (detalle)───┐  │
│ #IA-     │#Searching│ │ #Mapa-Container 37% radius12 │  │
│ Section  │-Message  │ │ + .Vacantes-Info-Container   │  │
│ radius10 │bg-terti- │ └──────────────────────────────┘  │
│ border   │ary       │ #Job-Search-Frame: radius 10px   │
│          │radius 10 │ border --border-color            │
│ chat IA  │Map-Item  │ bg --job-frame-bg                │
│ +burbujas│x N       │                                  │
│ #IA-chat-│          │                                  │
│ Container│          │                                  │
│ (142px)  │          │                                  │
└──────────┴──────────┴───────────────────────────────────┘
```

- Badges flotantes sobre columnas: `.searching-count-badge` / `.ia-auto-limit-badge` (26px, `bg-tertiary`, borde solo superior, radius top 10px, font-display 12px/700, posicionados `bottom: 100%`).
- Tabs de modo adjunto: `#Type-Attachment-Section` (32px, radius top 10px, `bg-tertiary`, ítems `#Text-Container1/2/3` hover `rgba(255,255,255,0.08)`).
- Mobile (≤820px): columnas apiladas con vistas `mobile-view-list` / `mobile-view-detail`, FAB `#Mobile-IA-Fab` (54px circular accent) y backdrop.

### 9.4 Detalle de Vacante (`.Vacantes-*`)

```
┌─────────────────────────────────────────────────────────┐
│ .Vacantes-Container  padding:14px 16px 22px  gap:14px   │
│ ┌─.Vacantes-Top (min-height 22rem)───────────────────┐  │
│ │ #Mapa-Container 37% (radius 12px, borde)           │  │
│ │ + .Vacantes-Info-Container (flex 1, gap 10px)      │  │
│ │   .Vacantes-Header: título 30px/700 + tags derecha │  │
│ │   #Vacantes-Apply-Container: 2 botones 50/50, 36px │  │
│ │   .Vacantes-Detail-Grid: 2 cols, gap 8px           │  │
│ │     .Vacantes-Detail-Cell: radius 10px, min-h 48px │  │
│ │     Label 11px/700 uppercase secondary             │  │
│ │     Value 14.5px/600                              │  │
│ └────────────────────────────────────────────────────┘  │
│ .Vacantes-Bottom (gap 12px)                             │
│   .Vacantes-Box x3 (radius 12px): Descripción /        │
│   Requisitos (• accent) / Beneficios (✓ #10b981)       │
│   .Vacantes-Section-Title 16.5px/700 uppercase         │
└─────────────────────────────────────────────────────────┘
```

### 9.5 Header Expandido → Curriculum

```
┌─────────────────────────────────────────────────────────┐
│ #Header.expanded (100vh)                                │
│  #Content_Nav_Curriculum_Screen (h:110px)               │
│   .div_option_curriculum (h:100px, bg-tertiary,         │
│     radius 10px, overflow-x auto, gap 14px)             │
│    [+Nuevo 70px] [Subir IA ~95px] [CV1 230-250x75]...   │
│  #Content_Curriculum_Screen (gap 0, padding 0 10px 14px)│
│   ┌─#Content_Left 42%──────┬─#Content_Rigth 58%─────┐  │
│   │ radius 12px 0 0 12px   │ radius 0 12px 12px 0   │  │
│   │ bg-secondary           │ bg-tertiary            │  │
│   │ .editor-toolbar (42px) │ .preview-toolbar       │  │
│   │ .editor-scroll         │ .preview-scroll        │  │
│   │  .form-section x N     │  .cv-sheet (816px      │  │
│   │  (CV_Calidad_Panel     │   blanco, paginado)    │  │
│   │   encima del editor)   │                        │  │
│   └────────────────────────┴────────────────────────┘  │
└─────────────────────────────────────────────────────────┘
```

### 9.6 Wizard `/crear-curriculum` (always-dark)

```
┌─────────────────────────────────────────────────────────┐
│ bg #000000                                              │
│  .WizardCV-TopBar (padding 24px 42px): brand + actions  │
│  .WizardCV-ProgressTrack (3px) + ProgressFill (#10b981) │
│  .WizardCV-Main (max 780px, centrado, padding 24/28/56) │
│   .WizardCV-Stage (gap 16px, animation correoFadeIn)    │
│     .WizardCV-Eyebrow (12px uppercase #4dabf7)          │
│     .WizardCV-QuestionTitle (clamp 24-32px /700)        │
│     .WizardCV-Subtitle (14.5px #adb5bd)                 │
│     .WizardCV-ChoiceGrid (2 cols, gap 18px)             │
│     .WizardCV-NavRow (back izq / next der min-w 180px)  │
└─────────────────────────────────────────────────────────┘
```

### 9.7 Registro `/registro` (always-dark, split 40/60)

```
┌──────────────────────┬──────────────────────────────────┐
│ .Left-Container 40%  │ .Right-Container 60%             │
│  bg #ebebeb          │  bg #000000                     │
│  color #111111       │  color #e9ecef                  │
│  padding 36px 44px   │                                  │
│  .Registro-Brand-    │ .Registro-Google-Bar (borde inf. │
│   Badge (negro,      │  rgba(255,255,255,0.14)) +       │
│   radius 8px)        │  .Registro-Google-Btn (píldora   │
│  .Registro-Hero-Text │  ghost, hover rgba(255,255,255,  │
│   clamp(38-45px)/700 │  0.08))                          │
│                    │ .Registro-Form-Area (padding       │
│                    │  28px 36px) → .Registro-Form       │
│                    │  (max 600px, gap 18px)             │
│                    │  .Registro-Field-Row (grid 2 cols, │
│                    │   gap 14px) / -Stack (gap 18px)    │
│                    │  .Registro-Submit-Btn (58% min210, │
│                    │   h52, radius 8px, bg #474747)     │
└──────────────────────┴──────────────────────────────────┘
```

Mobile (≤820px): columna única, grid de campos 1 col, submit 100%.

---

## 10. Iconografía

La app usa `react-icons`. Librerías en uso:

| Librería | Import | Iconos usados |
|:---|:---|:---|
| `io5` (Ionicons 5) | `react-icons/io5` | `IoSunnyOutline`, `IoDocumentTextOutline`, `IoPersonOutline`, `IoMailOutline`, `IoCallOutline`, `IoLocationOutline`, `IoBriefcaseOutline`, `IoSchoolOutline`, `IoSparklesOutline`, `IoStarOutline`, `IoStar`, `IoTimeSharp`, `IoLanguageOutline`, `IoRibbonOutline`, `IoCodeSlashOutline`, `IoLinkOutline`, `IoBulbOutline`, `IoAnalyticsOutline`, `IoListOutline` |
| `io` (Ionicons) | `react-icons/io` | `IoIosBusiness`, `IoMdCheckmark` |
| `fi` (Feather) | `react-icons/fi` | `FiPlus`, `FiTrash2`, `FiCopy`, `FiDownload`, `FiCheck`, `FiX`, `FiLoader`, `FiLock`, `FiSlash`, `FiMenu`, `FiSave`, `FiRotateCcw`, `FiUploadCloud`, `FiChevronDown`, `FiCheckCircle`, `FiAlertCircle`, `FiArrowRight`, `FiArrowLeft`, `FiExternalLink` |
| `hi` (Heroicons) | `react-icons/hi` | `HiSun`, `HiOutlineX` |
| `fa` (Font Awesome) | `react-icons/fa` | `FaMapMarkerAlt`, `FaMoneyBill`, `FaPhone` |
| `si` (Simple Icons) | `react-icons/si` | `SiRobotframework` (logo), `SiMongodb` |
| `fc` (Flat Color) | `react-icons/fc` | `FcGoogle` |
| `vsc` (VS Code) | `react-icons/vsc` | `VscSend` |
| `pi` (Phosphor) | `react-icons/pi` | `PiPaperclipBold` |
| `cg` (CSS.gg) | `react-icons/cg` | `CgSpinner` |
| `md` (Material) | `react-icons/md` | `MdArrowForward`, `MdArrowBackIosNew` |
| `ti` (Typicons) | `react-icons/ti` | `TiDocumentText` |

Tamaños estándar: `12–14px` para detalles, `15–16px` en toolbars/botones, `22–26px` para iconos de tarjeta, `25px` para navegación y botón de búsqueda, `28px` para botón nuevo CV.

---

## 11. Temas: Light / Dark

- Mecanismo: atributo `data-theme` en `<html>` (`"dark"` default, `"light"` alterno). Variables en `theme.css`.
- **Regla de oro:** ningún componente nuevo debe asumir un tema. Usar siempre `var(--...)`.
- Los rgba translúcidos (`rgba(255,255,255,0.08)` etc.) están pensados para dark; para superficies que deben leerse bien en ambos temas, replicar el patrón de `Curriculum_Styles.css`: bloque base + overrides `:root` (light, rgba negros) y `[data-theme="dark"]` (rgba blancos).
- Pantallas always-dark (registro, wizard, CorreoSetup): no necesitan overrides.
- Documentos CV: siempre blancos, independiente del tema.
- `#Hide-Screen-IA` usa `#000000d2` (overlay) con transición de fondo 1s.

---

## 12. Responsividad

| Breakpoint | Cambios |
|:---|:---|
| `≤1050px` | `.Vacantes-Top` pasa a columna; mapa 100% x 220px |
| `≤900px` | `.Input-Cards-Container` en columna; `.Input-Card` 90% max 380px |
| `≤820px` (móvil) | `--header-height: 52px`; header con toggle/dropdown; columnas de resultados apiladas (list/detail); FAB IA; `#FrontPanel-Main` `100dvh`; título home `clamp(1.85rem, 8vw, 2.4rem)` centrado; registro/wizard en columna única; vacante: título 22px, botones 40px apilados |
| `≤400px` | `.Vacantes-Detail-Grid` 1 columna |

Reglas móviles generales: alturas en `dvh`, `-webkit-overflow-scrolling: touch`, botones táctiles ≥40px, FABs con `box-shadow: 0 8px 24px rgba(0,0,0,0.35)`.

---

## 13. Reglas de Implementación (Checklist)

Antes de entregar cualquier componente nuevo, verifica:

- [ ] **Variables temáticas:** ¿Todo color de fondo/texto/borde usa `var(--...)`? ¿Los hex hardcodeados están en la lista de §2.2?
- [ ] **Border-radius:** ¿Sigue la tabla de §4?
- [ ] **Tipografía:** ¿Los tamaños y pesos coinciden con §3.2? ¿Display font solo donde toca?
- [ ] **Hover:** ¿El elemento tiene transición suave (`all 0.2s ease` mínimo) y efecto visual (bg-hover / border accent / translateY)?
- [ ] **Focus de inputs:** ¿`border-color: var(--accent-color)` y `outline: none`?
- [ ] **Estados:** ¿Tiene variantes disabled (`opacity: 0.65, cursor: not-allowed`), hover y selected/activo?
- [ ] **Scrollbar:** ¿Usa `scrollbar-width: thin` (o `none` donde corresponde)?
- [ ] **Box-sizing:** ¿Todos los contenedores tienen `box-sizing: border-box`?
- [ ] **Truncado:** ¿Textos que pueden desbordar llevan `overflow: hidden; text-overflow: ellipsis; white-space: nowrap` o clamp de líneas?
- [ ] **Responsividad mínima:** ¿Funciona a 1280px y 1440px de ancho? ¿Y a 820px?
- [ ] **Modo claro/oscuro:** ¿Se ve bien al alternar `data-theme`?
- [ ] **Iconos:** ¿Viene de `react-icons` y no de SVGs sueltos? ¿Tamaño estándar?
- [ ] **Semántica de color:** ¿éxito=#10b981, peligro=#ef4444, warning=#f59e0b, info=accent?

---

## 14. Archivos CSS de Referencia

| Archivo | Qué contiene |
|:---|:---|
| `src/index.css` | Reset global, `--font-body`/`--font-display`, `color-scheme: dark`, `--header-height: 40px` |
| `FrontPanel/Styles/theme.css` | Variables CSS modo claro (`:root`) y oscuro (`[data-theme="dark"]`) |
| `FrontPanel/Styles/header.css` | Header fijo negro, logo, expansión a 100vh, mobile toggle/dropdown |
| `FrontPanel/Styles/main.css` | Home, buscador, tarjetas de búsqueda rápida, panel de resultados 3 columnas, chat IA, tarjetas de chat (lote/búsqueda), acordeones auto-apply, FAB mobile |
| `FrontPanel/Styles/vacantes.css` | Detalle de vacante: mapa, botones de acción, grid de detalles, descripción/requisitos/beneficios, estados vacíos |
| `FrontPanel/Styles/llm_chat.css` | Chat flotante (Llm_chat): container, header, burbujes, input footer |
| `FrontPanel/Styles/registro.css` | Registro/login split 40/60 + CorreoSetup post-registro |
| `FrontPanel/Components/Styles/map.css` | Micro-tarjeta `.Map-Item` + variantes de estado + tooltip + lazy load |
| `FrontPanel/Components/Styles/NavSections.css` | Links de navegación del header |
| `FrontPanel/Components/Styles/Curriculum_Styles.css` | Editor y vista previa de CV, estante, documentos (harvard/cronológico/funcional), print, panel de calidad CV, guía |
| `FrontPanel/Components/Styles/Curriculum_wizard.css` | Wizard paso a paso de creación de CV |
| `FrontPanel/Components/Styles/LoadIndicator.css` | Indicador de carga con 3 puntos |
| `FrontPanel/Components/Styles/Apple_map.css` | Mapa estático alternativo (legado) |

**Fuera de alcance** (no siguen este sistema): `Pruebas_IA_Styles.css`, `cvEnviados.css`, `CV_enviados_styles.css`.

### Screenshots de referencia

Capturados de la app viva en `screenshots_ui/`: `01_registro_login`, `02_registro_form`, `03_home_dark`, `04_home_light`, `05_resultados`, `06_vacante_detalle`, `07_chat_ia`, `08_curriculum_expandido`, `09_cv_seleccionado`, `10_wizard`.
