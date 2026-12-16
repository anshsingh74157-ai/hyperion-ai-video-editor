# AI Video Editor — Master UI Upgrade Audit (Pre-Phase 15B)

> **Scope:** Complete visual & interaction modernization of the native **PySide6 / Qt Widgets** desktop application around the **`#000000` (Black) / `#F45745` (Coral Orange) / `#F0EDE5` (Sand Dune) / `#004643` (Cyprus)** design system, adding four native Qt counterparts of the React Bits references (`BranchedMenu`, `JellyRadio`, `LatticeLoader`, `WarmTooltip`).
> **Baseline Protected:** `v1.0.0-rc1` artifacts (`release/portable/AI Video Editor/` and `release/installer/AI Video Editor Setup.exe`) remain frozen and untouched.

---

## 1. Existing UI Architecture

- **Framework:** Python `3.12.10` + `PySide6 6.12.1` (`Qt Widgets` + `Qt Multimedia` + `QGraphicsScene`/`QGraphicsView`).
- **Entry Point:** `app.py` (with `main.py gui` forwarding).
- **Theme Layer:** `ui/theme.py` (`686` lines) — defines `PALETTE`, `SPACING`, `STUDIO_QSS`, `update_badge()`, `make_panel_header()`, `make_section_card()`, `apply_studio_theme()`, and vector icon renderer `make_studio_icon()` with caching (`_ICON_CACHE`).
- **Shell Window:** `ui/main_window.py` (`983` lines) — `StudioMainWindow` (`QMainWindow`) with 6 menus (`&File`, `&Edit`, `&View`, `&Export`, `&AI`, `&Help`), `main_toolbar`, 3 status pills (`status_canvas_pill`, `status_hw_pill`, `status_ai_pill`), central `ProgramMonitorPanel`, and 6 dockable panels:
  - Left tabbed docks: `dock_media_library` (`MediaLibraryPanel`), `dock_effects_browser` (`EffectsBrowserPanel`)
  - Right split docks: `dock_inspector` (`InspectorPanel`), `dock_gemini_assistant` (`GeminiAssistantPanel`)
  - Bottom tabbed docks: `dock_timeline` (`TimelineWorkspacePanel`), `dock_render_queue` (`RenderQueuePanel`)
- **Dialogs:** `export_dialog.py` (`386` lines), `project_dialog.py` (`181` lines), `project_manager_dialog.py` (`449` lines), `settings_dialog.py` (`285` lines).
- **State & Background Workers (DO NOT MODIFY):** `ui/app_state.py`, `ui/timeline/timeline_model.py`, `ui/workers/{ai,export,media,timeline}_workers.py`, `core/*`, `config/*`.

---

## 2. Visual Weaknesses Found in Audit

1. **Fragmented Palette & Blue-Default NLE Look:** `ui/theme.py` uses generic slate-blue (`#0B0D11`, `#13161D`, `#3B82F6`), plus **68 inline `setStyleSheet(...)` / hardcoded hex occurrences** scattered across 7 widget files (`ai_assistant_panel.py`: 12, `inspector_panel.py`: 16, `media_library.py`: 1, `program_monitor.py`: 5, `render_queue_panel.py`: 8, `timeline_editor.py`: 14, `workspace_stubs.py`: 12).
2. **Weak Visual Hierarchy & Button Taxonomy:** Only `primaryButton` exists as a semantic button role; secondary, Cyprus surface, Sand Dune neutral, ghost, destructive, and icon-only buttons lack distinct reusable styles.
3. **No Dedicated Section Navigation Rail:** Switching between Media, Editing, Effects, Audio, Subtitles, AI Assistant, Export, and Settings relies on hunting across tiny dock tabs and menus rather than a compact, collapsible `BranchedMenu` rail.
4. **No Animated Segmented Radio Controls:** Mode toggles (`List/Grid`, preview modes, aspect/quality/rate presets, encoder options) are plain combo boxes or disconnected checkable buttons rather than smooth spring-animated `JellyRadio` groups where single-selection fits.
5. **Static Text-Only Processing States:** Long-running Gemini thinking, video analysis, media import, proxy generation, and render queue stages rely on plain `QLabel` text or generic progress bars instead of a lightweight `LatticeLoader` indicator showing `WORKING` / `DONE` / `ERROR` / `IDLE` with real elapsed time while preserving numerical export progress.
6. **Basic Native Tooltips:** Standard Qt `setToolTip()` strings lack smooth appearance, warm-window hover switching across toolbar controls, direction-aware positioning, keyboard focus support, and styled `<kbd>` shortcut chips (e.g. `Split Clip` / `S`, `Undo` / `Ctrl+Z`, `Export Video` / `Ctrl+E`).
7. **Timeline & AI Panel Polish:** Timeline clips use neon yellow selection (`#FACC15`) and saturated blue/purple/green tracks; AI chat HTML bubbles use hardcoded blue/slate hexes; the `Program Monitor` header and transport bar can be tightened for true black-stage focus; dialogs (`ExportDialog`, `SettingsDialog`, `ProjectDialog`, `ProjectManagerDialog`) use unstyled raw `QGroupBox` spacing.
8. **Window Minimum Size & Resolution Coverage:** `StudioMainWindow` supports `1280x720`–`1920x1020`, and must also stay unclipped on `1366x768`, `1600x900`, and `1920x1080` with the new compact `BranchedMenu` navigation rail.

---

## 3. Existing Contracts & Components That Must Remain Untouched / Compatible

- **Engine & Persistence (100% Untouched):** `core/*`, `config/*`, `ui/app_state.py`, `ui/timeline/timeline_model.py`, `ui/workers/*`, `release/portable/*`, `release/installer/*`.
- **Automated Test Widget Contracts (`test_phase13a`–`test_phase13g`):**
  - `win.menuBar()` keeps exact menus: `&File`, `&Edit`, `&View`, `&Export`, `&AI`, `&Help`.
  - `win.main_toolbar` keeps `>= 9` visible `QToolButton` actions.
  - `win.all_docks` preserves the 5 canonical docks (`dock_media`, `dock_effects`, `dock_inspector`, `dock_ai`, `dock_timeline`) plus `dock_render_queue`, all hideable/restorable and persisted via `saveState()`/`restoreState()`.
  - `make_studio_icon("export") is make_studio_icon("export")` (icon caching preserved).
  - Existing widget attribute names & signals across `MediaLibraryPanel`, `ProgramMonitorPanel`, `TimelineEditorPanel`, `InspectorPanel`, `EffectsBrowserPanel`, `GeminiAssistantPanel`, `RenderQueuePanel`, and all dialogs remain intact.
  - Actual keyboard shortcuts only:
    - Main window: `Ctrl+N`, `Ctrl+O`, `Ctrl+S`, `Ctrl+Shift+S`, `Ctrl+I`, `Ctrl+E`, `Ctrl+,`, `Ctrl+Q`, `Ctrl+Z`, `Ctrl+Shift+Z`
    - Timeline: `S` (Split — **NOT** `Ctrl+B` because actual bound key is `S`), `Del`, `Shift+Del`, `Ctrl+C`, `Ctrl+V`, `Ctrl+D`, `Ctrl+A`, `M`, `Left`, `Right`
    - Fullscreen: `Space`, `Esc`, `F11`
  - **1280×720 Test Floor:** `monitor_panel.canvas.width() >= 260`, `timecode_label.width() >= 80`, `timeline_panel.view.height() >= 80`.

---

## 4. Planned File Changes

### New Files
- `ui/components/__init__.py`
- `ui/components/branched_menu.py` — Native Qt `BranchedMenu` rail (expandable sections, animated branch reach lines, gliding active marker, icons, keyboard nav, reduced-motion aware).
- `ui/components/jelly_radio.py` — Native Qt `JellyRadio` segmented selector (spring-damped swell/barge/shrink physics, keyboard arrows/Home/End, stops cleanly when idle).
- `ui/components/lattice_loader.py` — Native Qt `LatticeLoader` painted 3×3 / 4×4 cell lattice (`orbit`, `dots`, `ripple`, `sweep`, `pulse`; `IDLE` / `WORKING` / `DONE` / `ERROR`; real elapsed timer; stops timer when hidden or not working).
- `ui/components/warm_tooltip.py` — Native Qt `WarmTooltipManager` / `WarmTooltipPopup` (application-wide event-filter warm hover window, smooth fade/pop, shortcut `<kbd>` badge, screen-edge clamping, focus support, arrow pointer).
- `tests/test_ui_overhaul.py` — Automated verification for theme tokens, all 4 components, timer stop hygiene, shortcuts accuracy, multi-resolution visual snapshots (`1366x768`, `1600x900`, `1920x1080`), and idle CPU check.
- Docs: `UI_UPGRADE_AUDIT.md`, `UI_DESIGN_SYSTEM.md`, `UI_COMPONENTS.md`, `UI_UPGRADE_REPORT.md`.

### Modified Files (UI Layer Only)
- `ui/theme.py` — Complete `#000000` / `#F45745` / `#F0EDE5` / `#004643` token system, derived shades, button variants (`primaryButton`, `secondaryButton`, `cyprusButton`, `sandButton`, `ghostButton`, `dangerButton`, `iconButton`), badge/card/dock/tab/input/slider/tooltip styling, expanded vector icon set, reduced-motion flag.
- `ui/main_window.py` — Slimmer commercial top toolbar with branded Coral CTA `Export`, compact collapsible `BranchedMenu` left navigation dock/rail wired to real workspace panels/tabs/dialogs, `WarmTooltipManager` wired with real shortcuts, `LatticeLoader` activity indicator in status bar, updated About version string.
- `ui/widgets/media_library.py` — Centralized theme icon colors, `JellyRadio` List/Grid mode toggle, refined empty state, `LatticeLoader` inside async import/proxy status row.
- `ui/widgets/program_monitor.py` — Pure `#000000` cinema stage, crisp Coral/Sand transport bar with vector icons, `JellyRadio` or crisp toggle controls, refined Sand Dune timecode badge, empty-state project launcher card.
- `ui/widgets/timeline_editor.py` — Black/Cyprus/Sand/Coral track lanes & clip blocks, Sand Dune selection highlight (`#F0EDE5`) + Coral playhead (`#F45745`), crisp header buttons (`On`/`Lk`/`M`/`S`), centralized tokens replacing all 14 hardcoded colors, `LatticeLoader` for async sequence preview status.
- `ui/widgets/inspector_panel.py` — Centralized styling replacing all 16 hardcoded hexes, clean tab hierarchy, compact collapsible sections/spacing, `WarmTooltip` metadata, `#F0EDE5`/`#F45745` active accent consistency.
- `ui/widgets/workspace_stubs.py` — Upgrade `EffectsBrowserPanel` (and fallback stub colors) to `#000000`/`#004643`/`#F0EDE5`/`#F45745`.
- `ui/widgets/ai_assistant_panel.py` — Premium dark chat stream using theme-derived Cyprus/Black/Sand/Coral HTML cards, `LatticeLoader` for genuine Gemini/planner thinking (`WORKING`/`DONE`/`ERROR`/`IDLE`), clear `Approve & Apply` (Coral) / `Preview` (Cyprus) / `Revise` / `Reject` proposal card.
- `ui/widgets/render_queue_panel.py` — Centralized status colors, `LatticeLoader` next to live progress bar (preserving numerical `%` and real FFmpeg ETA), clear destructive `Cancel Job` / primary `Start Queue` roles.
- `ui/dialogs/{export_dialog,project_dialog,project_manager_dialog,settings_dialog}.py` — Consistent `#000000`/`#004643`/`#F0EDE5`/`#F45745` dialog framing, header subtitles, and `JellyRadio` option groups (`Aspect Ratio` & `Quality Tier` / `Resolution` / `Rate Mode` / `Whisper Compute`) synchronized bidirectionally with existing `QComboBox`/controls so zero external callers break.
- `PROJECT_PLAN.md`, `README.md` — Update status cleanly (Pre-Phase 15B UI Overhaul complete; Phase 15B NOT started).

---

## 5. Risk Assessment

| Risk | Likelihood | Mitigation |
|---|---|---|
| `BranchedMenu` narrows viewport at `1280x720` / `1366x768` | Medium | Keep rail compact (`176px` max, collapsible toggle button on toolbar), verified at `1280x720`, `1366x768`, `1600x900`, `1920x1080`. |
| Layout persistence test (`test_phase13g_ui.py`) checks `all_docks` visibility | Low | Keep `win.all_docks` as the canonical 5 docks; mount `BranchedMenu` as a fixed compact side rail inside the window central splitter/container or separate non-interfering widget toggled via a toolbar button so `all_docks` & `dock_render_queue` contracts stay identical. |
| Background animation timers raise idle CPU | Medium | `LatticeLoader` runs its `QTimer` **only** when `status == WORKING` and `isVisible()`; `JellyRadio` / `BranchedMenu` / `WarmTooltip` stop timers immediately upon animation completion or `hideEvent()`. |
| Replacing `QComboBox` breaks existing tests reading `.aspect_combo` etc. | High if replaced | Keep every existing `QComboBox` / button attribute intact and synchronized seamlessly (or mount `JellyRadio` synced 1:1 with the backing combo box / model). |
| Hover tooltip steals focus or blocks clicks | Low | Set `Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint` + `WA_ShowWithoutActivating` + `WA_TransparentForMouseEvents`. |
| Touching `v1.0.0-rc1` artifacts | None | Do not touch `release/portable/` or `release/installer/`; verify SHA-256 unchanged at end. |
