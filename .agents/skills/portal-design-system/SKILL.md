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

---

## 1. Filosofía Visual

| Principio | Descripción |
|:---|:---|
| **Planitud** | Sin gradientes. Fondos sólidos. Sombras solo para elevación funcional (`box-shadow: 0 4px 12px rgba(0,0,0,0.08)`). |
| **Transparencia sutil** | Tarjetas interactivas usan fondos translúcidos (`rgba(255,255,255,0.08)`) con `backdrop-filter: blur(5px)` y bordes `1px solid rgba(255,255,255,0.15)`. |
| **Bimodal estricto** | Todo color que toca fondo, texto o borde **debe** salir de una variable CSS. Nunca hardcodear `#ffffff` ni `#121212` directamente. |
| **Esquinas redondeadas** | Nunca cuadradas. Radios estandarizados (ver §4). |
| **Transiciones suaves** | Todo hover, expansión y cambio de estado lleva `transition: all 0.2s ease` como mínimo. |

---

## 2. Tokens de Color (Variables CSS)

Definidas en `AppCurriculum/src/FrontPanel/Styles/theme.css`.

### 2.1 Paleta Completa

| Variable | Dark | Light | Cuándo usarla |
|:---|:---|:---|:---|
| `--bg-primary` | `#121212` | `#ffffff` | Fondo de toda la app, paneles principales |
| `--bg-secondary` | `#1e1e1e` | `#f8f9fa` | Tarjetas, sidebars, inputs, paneles laterales |
| `--bg-tertiary` | `#2c2c2c` | `#f1f3f5` | Cajas internas, secciones de formulario, headers de panel |
| `--bg-hover` | `#3a3a3a` | `#e9ecef` | Estado hover de cualquier superficie interactiva |
| `--text-primary` | `#e9ecef` | `#212529` | Títulos, texto principal, etiquetas importantes |
| `--text-secondary` | `#adb5bd` | `#6c757d` | Subtítulos, metadatos, placeholders, labels |
| `--border-color` | `#495057` | `#dee2e6` | Bordes de cajas, inputs, separadores visibles |
| `--border-light` | `rgba(255,255,255,0.05)` | `rgba(0,0,0,0.05)` | Divisores sutiles internos |
| `--icon-color` | `#ced4da` | `#495057` | Iconos de navegación |
| `--accent-color` | `#4dabf7` | `#007bff` | Botones primarios, link activo, badges de acción |
| `--job-frame-bg` | `#1e1e1e` | `#ffffff` | Fondo del frame de detalle de vacante |

### 2.2 Colores Hardcodeados Permitidos

Estos son los únicos valores hex que pueden aparecer directamente en CSS sin variable:

| Color | Hex | Uso |
|:---|:---|:---|
| Negro puro del header | `#000000` / `rgb(0,0,0)` | Solo `#Header`, `#NombreDePagina`, `#chat` |
| Blanco puro para imágenes | `#ffffff` | Solo `.Input-Card-Image-Space*` (lienzo de doodles) |
| Verde éxito | `#10b981` | Tags "Principal", checkmarks de beneficios |
| Azul botón primario | `#2563eb` | `btn-primary` background alternativo |
| Rojo peligro | `#ef4444` | Botones de eliminar, alertas destructivas |
| Chip de chat | `#474747` | Solo `#chat` interior del panel IA |

---

## 3. Tipografía

### 3.1 Font Stack Global

```css
font-family: system-ui, Avenir, Helvetica, Arial, sans-serif;
```

Componentes internos de búsqueda y vacantes usan además:
```css
font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
```

### 3.2 Escala Tipográfica Exacta

| Rol | Tamaño | Peso | Estilo | Ejemplo |
|:---|:---|:---|:---|:---|
| Título hero (home) | `51.2px` / `3.2em` | `200` | `oblique` | "Que empleo buscas?" |
| Título de vacante (detalle) | `30px` | `700` | normal | "Jardinero" |
| Nombre de app | `18px` | `700` | normal | "AUTOEMPLEO" |
| Título de tarjeta | `18px` | `600` | normal | "Todas las vacantes" |
| Título de item en lista | `15px` | `600` | normal | "Coordinador de Operaciones" |
| Título de sección | `13.5px` | `700` | normal, `uppercase`, `letter-spacing: 0.5px` | "DESCRIPCIÓN DEL PUESTO" |
| Label de categoría | `12px` | `600` | normal, `uppercase`, `letter-spacing: 0.8px` | "BÚSQUEDA RÁPIDA" |
| Cuerpo / descripción | `13px` | `400` | normal, `line-height: 1.4-1.55` | texto largo |
| Input de texto | `14px` | `400` | normal | placeholder del buscador |
| Subtítulo / metadata | `12.5px` | `400` | normal | "Explora todas las vacantes" |
| Badge de modalidad | `12px` | `500` | normal | "Presencial" |
| Tags de estado | `11px` | `600-700` | normal, `uppercase` | "PRESENCIAL" |
| Micro-labels | `9-10px` | `700` | normal, `uppercase` | "PRINCIPAL" |

---

## 4. Border Radius

| Elemento | Radio |
|:---|:---|
| Paneles y contenedores grandes | `10px` ó `12px` |
| Estantes horizontales, barra CV | `16px` ó `20px` |
| Tarjetas individuales | `10px` ó `12px` |
| Inputs de texto (búsqueda) | `20px` (píldora) |
| Botones de acción | `100px` (píldora completa) |
| Badges y tags | `12px` ó `16px` |
| Iconos circulares | `100%` / `50%` |
| Logo | `10px 0px 10px 0px` (asimétrico diagonal) |
| Chips de habilidades | `6px` |

---

## 5. Sombras y Elevación

| Nivel | Valor | Uso |
|:---|:---|:---|
| Reposo | `box-shadow: 0 4px 12px rgba(0,0,0,0.08)` | Tarjetas en estado normal |
| Hover | `box-shadow: 0 12px 28px rgba(0,0,0,0.25)` | Tarjeta elevada al pasar el mouse |
| Seleccionado | `box-shadow: 0 4px 14px rgba(0,0,0,0.25)` | Item de CV seleccionado |
| Documento | `box-shadow: 0 8px 24px rgba(0,0,0,0.2)` | Hoja de vista previa de CV |
| Header expandido | `box-shadow: 0 16px 36px rgba(0,0,0,0.35)` | Header en modo overlay |
| Botón circular de lista | `box-shadow: 0 2px 5px rgba(0,0,0,0.2)` | Botón de flecha en Map-Item |

---

## 6. Espaciado (`gap`, `padding`, `margin`)

| Contexto | Valor |
|:---|:---|
| Entre columnas principales del layout | `15px` |
| Entre tarjetas en listas verticales | `10px` - `12px` |
| Padding interior de un panel | `12px 14px` - `16px 18px` |
| Padding de un input | `9px 16px` |
| Gap entre campos de formulario | `8px` - `10px` |
| Gap entre detalles (icon + text) | `5px` - `6px` |
| Padding de tarjeta de búsqueda rápida | `16px 20px` (zona texto) |
| Gap entre chips/tags | `6px` |

---

## 7. Transiciones y Animaciones

| Elemento | Transición |
|:---|:---|
| Por defecto (hover genérico) | `transition: all 0.2s ease` |
| Hover de tarjeta (elevación) | `transition: transform 0.25s ease, box-shadow 0.25s ease, border-color 0.25s ease` |
| Input focus | `transition: border-color 0.2s ease` |
| Expansión del header | `transition: height 0.45s cubic-bezier(0.4, 0, 0.2, 1)` |
| Búsqueda (subida del input) | `transition: margin-top 0.75s cubic-bezier(0.16, 1, 0.3, 1)` |
| Fade-in de resultados | `animation: resultsSlideUp 0.55s cubic-bezier(0.16, 1, 0.3, 1)` |
| Spinner de carga | `animation: girar-ruedita 0.85s linear infinite` |

---

## 8. Componentes Reutilizables

### 8.1 Botón Primario (Píldora Azul)

```css
.btn-primary {
    background-color: var(--accent-color, #2563eb);
    color: #ffffff;
    border: 1px solid transparent;
    border-radius: 100px;
    height: 36px;             /* ó 32px para tamaño small */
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
.btn-primary:hover { filter: brightness(1.1); }
```

### 8.2 Botón Secundario (Píldora con Borde)

```css
.btn-secondary {
    background-color: var(--bg-secondary);
    color: var(--text-primary);
    border: 1px solid var(--border-color);
    border-radius: 100px;
    /* resto igual que primario */
}
.btn-secondary:hover { background-color: var(--bg-primary); }
```

### 8.3 Input de Texto

```css
input, textarea {
    background-color: var(--bg-secondary);     /* ó var(--bg-tertiary) en formularios */
    border: 1px solid var(--border-color);
    border-radius: 20px;                       /* 8px para formularios internos */
    padding: 9px 16px;                         /* 8px 12px para formularios */
    font-size: 14px;                           /* 12.5px para formularios */
    color: var(--text-primary);
    outline: none;
    font-family: inherit;
    transition: border-color 0.2s ease;
}
input:focus, textarea:focus { border-color: var(--accent-color); }
input::placeholder { color: var(--text-secondary); }
```

### 8.4 Tarjeta de Contenido (`.Map-Item` Pattern)

Patrón reutilizado en: lista de vacantes, CV enviados, cualquier lista de items seleccionables.

```css
.card-item {
    width: 100%;
    min-height: 115px;
    padding: 14px 16px;
    border-radius: 10px;
    background-color: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.15);
    color: var(--text-primary);
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 10px;
    cursor: pointer;
    transition: all 0.2s ease;
    backdrop-filter: blur(5px);
    position: relative;
    box-sizing: border-box;
}
.card-item:hover {
    background-color: rgba(255, 255, 255, 0.15);
    transform: translateY(-1px);
    border-color: rgba(255, 255, 255, 0.3);
}
.card-item.selected {
    background-color: rgba(255, 255, 255, 0.25);
    border-color: rgba(255, 255, 255, 0.5);
}
```

### 8.5 Badge / Tag de Modalidad

```css
.badge {
    font-size: 12px;
    font-weight: 500;
    color: var(--text-secondary);
    background-color: rgba(255, 255, 255, 0.1);
    padding: 2px 8px;
    border-radius: 12px;
    white-space: nowrap;
}
```

### 8.6 Tag de Estado (Éxito / Principal)

```css
.tag-success {
    font-size: 9px;
    font-weight: 700;
    background: #10b981;
    color: white;
    padding: 2px 6px;
    border-radius: 8px;
    text-transform: uppercase;
    letter-spacing: 0.4px;
}
```

### 8.7 Sección de Formulario (Caja Agrupadora)

```css
.form-section {
    display: flex;
    flex-direction: column;
    gap: 10px;
    background-color: rgba(255, 255, 255, 0.02);
    border: 1px solid var(--border-color);
    border-radius: 10px;
    padding: 14px;
}
.form-section-title {
    font-size: 12px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.6px;
    color: var(--accent-color);
}
```

### 8.8 Chip de Skill / Tag Removible

```css
.chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background-color: rgba(255, 255, 255, 0.08);
    border: 1px solid var(--border-color);
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 11.5px;
    color: var(--text-primary);
}
```

### 8.9 Botón Circular de Icono

```css
.icon-button {
    width: 40px;        /* 28px para tamaño small */
    height: 40px;
    border-radius: 100%;
    background-color: var(--text-primary);
    color: var(--bg-primary);
    display: flex;
    justify-content: center;
    align-items: center;
    cursor: pointer;
    box-shadow: 0 2px 5px rgba(0, 0, 0, 0.2);
    transition: transform 0.2s ease;
}
.icon-button:hover { transform: scale(1.1); }
```

---

## 9. Layouts de Pantalla

### 9.1 Home (Búsqueda Central)

```
┌─────────────────────────────────────────────────────────┐
│ #Header  bg:#000  h:50px  position:absolute  z:100      │
│ ┌─Logo─┐ AUTOEMPLEO  Curriculum  permisos  ...  [☀/☾]  │
├─────────────────────────────────────────────────────────┤
│                                                         │
│          #front-panel-title  51.2px  weight:200          │
│          "Que empleo buscas?"  oblique                   │
│                                                         │
│          ┌─#TextInput──────────────┐ ┌─Icon─┐           │
│          │ border-radius:20px      │ │ 40px │           │
│          │ bg:--bg-secondary       │ │ 100% │           │
│          └─────────────────────────┘ └──────┘           │
│                                                         │
│  BÚSQUEDA RÁPIDA  (12px uppercase --text-secondary)     │
│  ┌─────Card 1────┐ ┌─────Card 2────┐ ┌────Card 3───┐   │
│  │ 300x230px     │ │               │ │             │   │
│  │ radius:10px   │ │               │ │             │   │
│  │ 40% text      │ │               │ │             │   │
│  │ 60% image     │ │               │ │             │   │
│  └───────────────┘ └───────────────┘ └─────────────┘   │
│  gap: 24px                                              │
└─────────────────────────────────────────────────────────┘
```

### 9.2 Resultados de Búsqueda (3 Columnas)

```
┌─────────────────────────────────────────────────────────┐
│          [ Mini Buscador Superior ]                     │
├──────────┬──────────┬───────────────────────────────────┤
│ COL 1    │ COL 2    │ COL 3  (#Job-Search-Right-Col)    │
│ 22%      │ 20%      │ 50%                               │
│          │          │                                   │
│ #IA-     │ #Search  │ ┌──Mapa 40%──┐ ┌──Info 60%───┐   │
│ Section  │ -Message │ │ Leaflet    │ │ Título 30px │   │
│          │          │ │ radius:12  │ │ [Aplicar]   │   │
│ Chat IA  │ Map-Item │ └────────────┘ │ Grid 2×2    │   │
│ Bubbles  │ Map-Item │                └─────────────┘   │
│          │ Map-Item │ ┌──Desc 50%──┐ ┌─Req+Ben 50%─┐   │
│ [input]  │ Map-Item │ │ bg:tertiary│ │ bg:tertiary │   │
│          │          │ │ radius:12  │ │ radius:12  │   │
└──────────┴──────────┴─┴────────────┴─┴────────────┴───┘
           gap: 15px
```

### 9.3 Header Expandido (Curriculum / CV Enviados)

Cuando el usuario hace clic en "Curriculum" o "Cv enviados", el `#Header`
crece a `height: 100vh` con una transición `cubic-bezier(0.4, 0, 0.2, 1)`.
El contenido se renderiza dentro de `#Header-Expanded-Content`.

**Curriculum:**
```
┌─────────────────────────────────────────────────────────┐
│ ┌──+ Nuevo CV──┐ ┌──CV 1──┐ ┌──CV 2──┐ ┌──CV 3──┐     │  Estante h:105px
├─────────────────────────────┬───────────────────────────┤
│ Panel Editor (45%)          │ Vista Previa (55%)        │
│ Formulario con secciones    │ Hoja ejecutiva con sombra │
│ agrupadas en cajas          │ Nombre, skills, timeline  │
└─────────────────────────────┴───────────────────────────┘
```

**CV Enviados:**
```
┌─────────────────────────────────────────────────────────┐
│  Aprobadas (34%)  │  Rechazadas (34%)  │ Sin resp (34%) │  3 columnas scroll
│  Map-Item cards   │  Map-Item cards    │  Map-Item cards │
│  gap: 12px        │  gap: 12px         │  gap: 12px      │
├───────────────────┴────────────────────┴─────────────────┤
│  CV Viewer (50% del contenedor)                          │
└──────────────────────────────────────────────────────────┘
```

---

## 10. Iconografía

La app usa iconos de `react-icons`. Librerías en uso:

| Librería | Import | Iconos usados |
|:---|:---|:---|
| `io5` (Ionicons 5) | `react-icons/io5` | `IoSunnyOutline`, `IoDocumentTextOutline`, `IoPersonOutline`, `IoMailOutline`, `IoCallOutline`, `IoLocationOutline`, `IoBriefcaseOutline`, `IoSchoolOutline`, `IoSparklesOutline`, `IoStarOutline`, `IoStar`, `IoTimeSharp` |
| `fi` (Feather) | `react-icons/fi` | `FiPlus`, `FiTrash2`, `FiCopy`, `FiDownload`, `FiCheck`, `FiX`, `FiLoader` |
| `hi` (Heroicons) | `react-icons/hi` | `HiSun`, `HiOutlineX` |
| `fa` (Font Awesome) | `react-icons/fa` | `FaMapMarkerAlt`, `FaMoneyBill` |
| `si` (Simple Icons) | `react-icons/si` | `SiRobotframework` (logo) |
| `vsc` (VS Code) | `react-icons/vsc` | `VscSend` |
| `pi` (Phosphor) | `react-icons/pi` | `PiPaperclipBold` |
| `cg` (CSS.gg) | `react-icons/cg` | `CgSpinner` |
| `md` (Material) | `react-icons/md` | `MdArrowForward` |
| `ti` (Typicons) | `react-icons/ti` | `TiDocumentText` |

Tamaños estándar: `12-14px` para detalles, `22-26px` para iconos de tarjeta, `25px` para navegación.

---

## 11. Reglas de Implementación (Checklist)

Antes de entregar cualquier componente nuevo, verifica:

- [ ] **Variables temáticas:** ¿Todo color de fondo/texto/borde usa `var(--...)`?
- [ ] **Border-radius:** ¿Sigue la tabla de §4?
- [ ] **Tipografía:** ¿Los tamaños y pesos coinciden con §3.2?
- [ ] **Hover:** ¿El elemento tiene transición suave y efecto visual?
- [ ] **Scrollbar:** ¿Usa `scrollbar-width: thin` o `scrollbar-width: none`?
- [ ] **Box-sizing:** ¿Todos los contenedores tienen `box-sizing: border-box`?
- [ ] **Responsividad mínima:** ¿Funciona a 1280px y 1440px de ancho?
- [ ] **Modo claro/oscuro:** ¿Se ve bien al alternar el tema?
- [ ] **Iconos:** ¿Viene de `react-icons` y no de SVGs sueltos?

---

## 12. Archivos CSS de Referencia

| Archivo | Qué contiene |
|:---|:---|
| `src/index.css` | Reset global, font-family, color-scheme, `--header-height: 50px` |
| `Styles/theme.css` | Variables CSS para modo claro y oscuro |
| `Styles/header.css` | Header fijo, logo, navegación, expansión a 100vh |
| `Styles/main.css` | Home, buscador, tarjetas de búsqueda rápida, panel de resultados 3 columnas, chat IA |
| `Styles/vacantes.css` | Detalle de vacante: mapa, grid de datos, descripción, requisitos, beneficios |
| `Styles/llm_chat.css` | Chat flotante independiente (no usado en vista principal) |
| `Components/Styles/map.css` | Micro-tarjeta `.Map-Item` para listas de vacantes |
| `Components/Styles/NavSections.css` | Links de navegación del header |
| `Components/Styles/Curriculum_Styles.css` | Editor y vista previa de CV |
| `Components/Styles/CV_enviados_styles.css` | Panel de seguimiento de CVs enviados |
| `Components/Styles/LoadIndicator.css` | Indicador de carga con 3 puntos |
| `Components/Styles/Apple_map.css` | Mapa estático alternativo |
