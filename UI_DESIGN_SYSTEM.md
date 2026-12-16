# HYPERION — Design & Measurement System (`UI_DESIGN_SYSTEM.md`)

Centralized in [`ui/theme.py`](ui/theme.py) and [`config/branding.py`](config/branding.py). Zero React, WebView, or extra Python packages — 100% native **PySide6 / Qt Widgets** + `QPainter`.

**Product Identity (`config/branding.py`):**
- `PRODUCT_NAME = "HYPERION"`
- `PRODUCT_TAGLINE = "AI Video Editor"`
- `DATA_DIR_NAME = "AI Video Editor"` *(intentionally preserved for `%LOCALAPPDATA%\AI Video Editor\` compatibility)*

---

## 1. Identity Palette

| Role | Name | Exact Hex | Usage Rules |
|---|---|---|---|
| **Foundation** | Black | `#000000` | Application window, cinema preview stage, menu bar, toolbar, timeline lane base, status bar |
| **Primary CTA** | Coral Orange | `#F45745` | High-priority actions (`Export`, `Play`, `Ask AI`, `Approve & Apply`, `Start Queue`), playhead line, active `BranchedMenu` marker, active focus borders — **used with restraint** |
| **Text / Neutral** | Sand Dune | `#F0EDE5` | Primary readable text, high-contrast labels, tabular timecode, selected timeline clip outline, `WarmTooltip` surface, active neutral pills |
| **Secondary Brand** | Cyprus | `#004643` | Secondary utility buttons (`cyprusButton`), active toggles, selected rows/tabs, `V1` video clip blocks, subtle dark-teal grouping surfaces |

## 2. Derived Surfaces & Borders (`PALETTE`)

- `bg_canvas`: `#000000` | `bg_stage`: `#040504` | `bg_panel`: `#0B0C0B` | `bg_elevated`: `#131615` | `bg_surface`: `#1C211F` | `bg_hover`: `#252C29` | `bg_pressed`: `#0F1211`
- `border`: `#212725` | `border_strong`: `#343D3A` | `border_focus`: `#F45745`
- `text_primary`: `#F0EDE5` | `text_secondary`: `#BDB8AC` | `text_muted`: `#807C73`
- `cyprus_soft`: `#072624` | `cyprus_border`: `#0C635E` | `cyprus_text`: `#8FD1C9`
- `accent_soft`: `#2A120F` | `accent_border`: `#7E2E25` | `accent_text`: `#F79B8F`
- `tooltip_surface`: `#F0EDE5` | `tooltip_ink`: `#000000` | `tooltip_border`: `#CFC9BC`
- **Contrast Verification (WCAG):**
  - `#F0EDE5` on `#000000` — **17.1:1** (AAA)
  - `#000000` on `#F0EDE5` — **17.1:1** (AAA)
  - `#F0EDE5` on `#004643` — **8.8:1** (AAA)
  - `#000000` on `#F45745` — **6.3:1** (AA — superior to white text `3.3:1`)

## 3. Button Hierarchy & Control Tiers

| Role | `objectName` | Surface | Text | Use Case |
|---|---|---|---|---|
| **Primary** | `primaryButton` | `#F45745` Coral | `#000000` | `Export`, `Play`, `Approve & Apply`, `Start Queue`, `+ Import`, `OK` |
| **Cyprus** | `cyprusButton` | `#004643` Cyprus | `#F0EDE5` | `Preview`, `Render Preview`, `Build Proxy`, `Apply Preset`, `Add to Render Queue` |
| **Sand Dune** | `sandButton` | `#F0EDE5` Sand | `#000000` | High-contrast neutral actions / selected chip emphasis |
| **Secondary** | *(default)* | `#1C211F` | `#F0EDE5` | Standard panel & toolbar actions |
| **Ghost** | `ghostButton` | `transparent` | `#BDB8AC` | Low-emphasis toggles & utility buttons |
| **Destructive** | `dangerButton` | `#2B110E` (hover `#F45745`) | `#F9A59B` (hover `#000000`) | `Cancel Job`, `Remove`, `Reject`, `Del` |
| **Icon** | `iconButton` | `#131615` | `#F0EDE5` | Compact square transport, prompt bar & zoom controls |
| **Chip** | `chipButton` | `#131615` | `#BDB8AC` | AI quick-prompt chips |

**Precision Control Tiers (`property("controlTier", ...)`):**
- `CONTROL_H`: `track_btn=20`, `chip=24`, `sm=26`, `md=30`, `lg=34` (logical px)
- `ICON_BTN_SIZE`: `sm=26`, `md=30`, `lg=34` (square buttons match adjacent row controls)
- `ICON_SIZES`: `sm=14`, `md=16`, `lg=20`, `xl=24`
- Program Monitor transport uses `controlTier="md"` (`30×30` icon squares, `Play` `80×30`).
- Timeline toolbar badges & `HyperionPromptBar` bottom controls use `controlTier="sm"` (`26px` height; `+`, mic, and morphing send button are `26×26`).

## 4. Typography, Spacing & Animation Timing (`ui/theme.py`)

- **UI Font:** `"Segoe UI", "Inter", sans-serif` (`size_xs="7.8pt"`, `size_sm="8.2pt"`, `size_base="9pt"`, `size_md="9.5pt"`, `size_lg="11pt"`)
- **Monospace Timecode:** `"Cascadia Mono", "Consolas", monospace`
- **Spacing Scale (`SPACING`):** `xs=4px`, `sm=8px`, `md=12px`, `lg=16px`, `xl=20px`, `xxl=24px`
- **Corner Radii (`RADII`):** `xs=3px`, `sm=4px`, `md=6px`, `lg=8px`
- **Motion Timings (`ANIM_DURATIONS_MS`):**
  - `BranchedMenu`: `menu_draw=340ms`, `menu_fold=240ms`, `menu_marker=200ms`
  - `WarmTooltip`: `tooltip_delay=360ms`, `tooltip_warm=280ms`, `tooltip_pop=140ms`, `tooltip_move=220ms`
  - `LatticeLoader`: `lattice_step=85ms` (stops automatically when `IDLE`, `DONE`, `ERROR`, or hidden)
  - `GlideSelect` / Popups: `glide_pop=165ms`, `glide_slide=200ms`
  - `StatefulButton`: `button_success_hold=1600ms`
  - Reduced motion honored via `is_reduced_motion_enabled()` (Windows `SPI_GETCLIENTAREAANIMATION` or `AI_VEDITOR_REDUCED_MOTION=1`).

## 5. Centralized Dynamic Properties & QSS Rules (UI Upgrade 4)

To eliminate redundant Qt style reparsing and `unpolish`/`polish` churn:
- **`set_dynamic_prop(widget, name, value)`** (`ui/theme.py:197`): skips `unpolish`/`polish` when `widget.property(name) == value`.
- **`update_badge(label, text, tone)`** (`ui/theme.py:208`): maps `tone` via `BADGE_OBJECT_NAMES` (`badgeInfo`, `badgeSuccess`, `badgeWarning`, `badgeDanger`, `badgeNeutral`, `badgeCoral`) and only repolishes on change.
- **Centralized `HyperionPromptBar` Selectors in `STUDIO_QSS`** (zero inline `setStyleSheet()` calls in `hyperion_prompt_bar.py`):
  - `QFrame#hyperionPromptBar` — composer container (`bg_elevated`, `border_strong`, `radius=10px`)
  - `QPlainTextEdit#promptEdit` — transparent auto-growing multiline input
  - `QWidget#promptChipsWrap` / `QFrame#promptChip` / `QLabel#promptChipLabel` / `QPushButton#promptChipRemove` — removable attachment chips
  - `QPushButton[effortMax="true"]` — Coral bold emphasis at top Gemini `thinking_level`
  - `QPushButton[dictState="listening"]` / `QPushButton[dictState="transcribing"]` — live voice dictation states

## 6. Custom Native Component Library (`ui/components/`)

| Component | File | Purpose |
|---|---|---|
| `BranchedMenu` | `branched_menu.py` | Left navigation rail with animated reach branch & marker |
| `JellyRadio` | `jelly_radio.py` | Segmented toggle (`List|Grid`, `Clip|Sequence`, compute type) |
| `LatticeLoader` | `lattice_loader.py` | Zero-idle-timer status spinner |
| `WarmTooltipManager` | `warm_tooltip.py` | Sand Dune tooltip popup with warm-hover hopping & shortcut chip |
| `StatefulButton` | `stateful_button.py` | Centered `[11px glyph][6px gap][label]` with zero-shift `sizeHint()` |
| `GlideSelect` | `glide_select.py` | Gliding dropdown menu backed by hidden `QComboBox` for compatibility |
| `HyperionPromptBar` | `hyperion_prompt_bar.py` | Multiline AI composer, real models/effort, slash commands, dictation |
| `HyperionWakeSlider` | `wake_slider.py` | 32-bar animated frame-accurate timeline/preview scrubber |

## 7. Timeline Color Harmony

- `V1` Primary Video: `#004643` (Cyprus) | `V2` Overlays: `#2B4A48` | `T1` Titles/Subtitles: `#6E4E28` (Warm Bronze)
- `A1` Voice/Narration: `#195240` | `A2` Music/SFX: `#173C45`
- Selection Outline: `#F0EDE5` (Sand Dune, `2px`) | Playhead & Snap Guide: `#F45745` (Coral Orange)
- Audio Waveform: `#9BE2CD` | Video Audio Waveform: `#BDB8AC`
