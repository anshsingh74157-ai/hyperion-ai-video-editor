# Centralized UI Measurement System (`UI_MEASUREMENT_SYSTEM.md`)

All dimensions use Qt device-independent logical pixels defined in [`ui/theme.py`](ui/theme.py). Zero arbitrary pixel heights scattered across unrelated modules.

---

## 1. Spacing Tokens (`SPACING`)

| Token | Value | Usage |
|---|---:|---|
| `xs` | `4 px` | Intra-group spacing (toolbar pairs, icon-to-text, chips) |
| `sm` | `8 px` | Standard control gap & dialog form spacing |
| `md` | `12 px` | Panel padding & section spacing |
| `lg` | `16 px` | Dialog outer margins |
| `xl` | `20 px` | Major visual separation |
| `xxl` | `24 px` | Modal emphasis spacing |

## 2. Control Height Tokens (`CONTROL_H`)

| Token | Height | Where Used |
|---|---:|---|
| `track_btn` | `20 px` | Ultra-compact timeline track header toggles (`On`, `Lk`, `M`, `S`, `+`) |
| `chip` | `24 px` | AI quick-prompt chips, inline status pills |
| `sm` | `26 px` | Dense editor control strips (`Media Bin`, `Program Monitor` mode strip, `Timeline` toolbar, `Inspector` header, `AI Assistant` input row) |
| `md` | `30 px` | Main toolbar items, `ExportDialog`, `SettingsDialog`, `ProjectDialog`, `ProjectManagerDialog` inputs, buttons, `GlideSelect`, `JellyRadio`, `QSpinBox`, `QDoubleSpinBox` |
| `lg` | `34 px` | Featured transport `Play/Pause` button |

## 3. Icon & Square Button Tokens (`ICON_SIZES` / `ICON_BTN_SIZE`)

| Token | Size | Usage |
|---|---:|---|
| `sm` | `14 px` | Dense toolbar & `BranchedMenu` icons |
| `md` | `16 px` | Standard toolbar, dialog, and monitor transport icons |
| `lg` | `20 px` | Empty-state / workspace highlight icons |
| `square_sm` | `26 × 26 px` | Zoom `-`/`+`, Fullscreen toggle |
| `square_md` | `30 × 30 px` | Monitor transport icon buttons (`|<`, `<`, `Stop`, `>`, `>|`, `Mute`) |

## 4. Corner Radii (`RADII`)

| Token | Radius | Usage |
|---|---:|---|
| `xs` | `3 px` | Track header micro-buttons, checkboxes |
| `sm` | `4 px` | Badges, status pills, timecode frame |
| `md` | `6 px` | Standard buttons, inputs, `GlideSelect` trigger, `JellyRadio` chips, cards |
| `lg` | `8 px` | `GlideSelect` popup menu, `WarmTooltip` card, modal cards |

## 5. Equality Contract

- Every control in the **same horizontal row** shares the exact same `CONTROL_H` token (`sm=26` in dense panels; `md=30` in dialogs & main toolbar).
- `QPushButton#ghostButton`, `#primaryButton`, `#cyprusButton`, `#sandButton`, `#dangerButton`, `QLineEdit`, `QComboBox`, `QSpinBox`, `QDoubleSpinBox`, `GlideSelect`, and `JellyRadio` all match pixel-for-pixel vertically within their tier (`sm` vs `md`).
