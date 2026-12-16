# Reusable Native PySide6 UI Components (`UI_COMPONENTS.md`)

All four reference-inspired controls are implemented purely in **Python + PySide6 / `QPainter`** inside `ui/components/` with zero React, WebView, npm, or third-party animation dependencies.

---

## 1. `BranchedMenu` (`ui/components/branched_menu.py`)

- **Reference:** `@react-bits/BranchedMenu-JS-CSS`
- **Features:**
  - Vertical master rail spine (`2px`) with animated gliding Coral (`#F45745`) active-section marker.
  - Expandable/collapsible `NavSection` groups with cubic-ease-out folding.
  - Rounded `QPainter` trunk/arc connector paths + animated Coral `reach` stroke drawn progressively to the active item.
  - Cached vector icons (`make_studio_icon`), hover states, keyboard navigation (`Up`/`Down`/`Enter`/`Space`), accessible names, reduced-motion support, and automatic timer stop on settle/`hideEvent`.
- **Signals:** `item_selected(str value, str label)`, `section_toggled(int index, bool is_open)`
- **Where Used:** Left collapsible studio navigation rail inside `StudioMainWindow` (switching real docks, Inspector tabs, and dialogs).

---

## 2. `JellyRadio` (`ui/components/jelly_radio.py`)

- **Reference:** `@react-bits/JellyRadio-JS-CSS`
- **Features:**
  - Single-choice segmented radio group painted inside one `QWidget` (prevents `QLayout` jitter/reflow during springs).
  - Semi-rigid damped spring physics for selected swell, neighbor barge/shrink, subtle squash/stretch jelly, and staggered delay.
  - Supports text-only or icon+text items, disabled items, keyboard navigation (`Left`/`Right`/`Up`/`Down`/`Home`/`End`), focus ring, reduced-motion bypass, and immediate timer stop on settle/`hideEvent`.
- **Signals:** `changed(str value, int index)`
- **Where Used:** `MediaLibraryPanel` (`List | Grid`), `ProgramMonitorPanel` (`Clip | Sequence`), `ExportDialog` (Aspect Ratio & Resolution Tier), `NewProjectDialog` / `ProjectPropertiesDialog` (Aspect Ratio & FPS), `SettingsDialog` (Proxy Height & Whisper Compute).

---

## 3. `LatticeLoader` (`ui/components/lattice_loader.py`)

- **Reference:** `@react-bits/LatticeLoader-JS-CSS`
- **Features:**
  - `3x3` or `4x4` matrix cell painter supporting `orbit`, `dots`, `ripple`, `spiral`, `snake`, `arrow`, `sweep`, `spin`, `rain`, and `pulse`.
  - Four real task states: `idle` (timer stopped, optionally hidden), `working` (animated wave + real `0.1s` elapsed clock), `done` (checkmark matrix + completion duration, timer stopped), and `error` (X matrix + message, timer stopped).
  - Timer automatically stops on `hideEvent()` and whenever `status != "working"`.
- **Where Used:** `StudioMainWindow` status bar, `GeminiAssistantPanel` (genuine AI/planner thinking), `MediaLibraryPanel` (async import/proxy builds), `TimelineEditorPanel` (async sequence preview render), `InspectorPanel` (heavy stabilization/denoise preview), and `RenderQueuePanel` (paired alongside real numerical `%` progress bar & ETA).

---

## 4. `WarmTooltipManager` (`ui/components/warm_tooltip.py`)

- **Reference:** `@react-bits/WarmTooltip-JS-CSS`
- **Features:**
  - Frameless, non-activating, click-transparent `WarmTooltipPopup` styled in **Sand Dune (`#F0EDE5`)** with crisp **Black (`#000000`)** ink and subtle `<kbd>` shortcut chip.
  - Cold hover delay (`360ms`) + warm window (`280ms`) for smooth instant gliding between nearby toolbar/panel controls.
  - Screen-edge clamping & automatic flip (`top`/`bottom`/`left`/`right`) with arrow pointer.
  - Keyboard focus reveal, `Escape` dismissal, accessible description preservation, reduced-motion bypass, and zero timers when hidden.
- **Safety:** Displays **only** real registered shortcuts (e.g., Split = `S`, Undo = `Ctrl+Z`, Redo = `Ctrl+Shift+Z`, Export = `Ctrl+E`).
