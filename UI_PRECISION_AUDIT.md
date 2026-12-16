# UI Upgrade 2 — Precision Alignment Audit (`UI_PRECISION_AUDIT.md`)

Empirical pixel measurements captured directly from the live running `PySide6 6.12.1` desktop application (`1600×900` logical pixels) before modifying any file.

---

## 1. Measured Inconsistencies Found

| Surface / Row | Measured Controls (Height × Width) | Issue Found |
|---|---|---|
| **Monitor Mode Strip** | `mode_radio` (`30px`), `proxy_toggle` (`23px`), `guides` (`23px`), `fullscreen` (`24×26px`), `timecode` (`30px`), `duration` (`30px`) | **4 distinct heights (`23/24/30px`)** in one horizontal strip; `fullscreen` non-square (`26×24`). |
| **Monitor Transport** | `start/step_back/stop/step_fwd/end/mute` (`26×28px`), `play` (`28×72px`) | Non-square icon buttons (`28×26`); `play` height offset vs neighbors. |
| **Media Bin Row 1** | `import` (`25px`), `folder` (`23px`), `view_radio` (`30px`) | **3 distinct heights (`23/25/30px`)** (`ghostButton` padding shrank `+ Folder` by `2px`). |
| **Media Bin Row 3** | `proxy_combo` (`26px`), `build_proxy` (`25px`), `remove` (`25px`) | `1px` height mismatch between dropdown and adjacent buttons. |
| **Timeline Toolbar** | `undo/redo/split/snap` (`26px`), `dup/del/ripple/title/marker/add_track/render_prev` (`25px`), `fit` (`23px`), `zoom_out/in` (`22×24px`) | **4 distinct heights (`22/23/25/26px`)**; non-square zoom buttons (`24×22`). |
| **AI Assistant** | `prompt` (`26px`), `send` (`25px`), `clear` (`25px`), `cat_combo` (`26px`), `ctx_lbl` clipped (`'Target: Project (5 clips'`) | `1px` mismatch on send row; context label clipped beside `Auto Detect`. |
| **Export Dialog** | `preset/dir/file/codec/enc_preset/rate_mode/aud_*` (`26px`), `w_spin/h_spin/fps/cq/bitrate` (`29px`), `aspect_radio/quality_radio` (`32px`), `cancel` (`23px`), `enqueue/export_now` (`25px`) | **5 distinct heights (`23/25/26/29/32px`)** across forms; `Cancel` `2px` shorter than `Export Now`; `SpinBox` `3px` taller than `ComboBox` in the same row. |
| **Settings Dialog** | `nvenc_preset/whisper/gemini_model/def_*` (`26px`), `autosave/limit` (`29px`), `proxy_radio/compute_radio` (`32px`) | **3 distinct heights (`26/29/32px`)** in single `QFormLayout` columns. |
| **Main Toolbar** | All `QToolButton` (`29px`, `16×16` icon) | Clean baseline, upgrade to uniform `30px` (`CONTROL_H["md"]`) with balanced separator spacing and equal horizontal padding. |
| **No Stateful Async Buttons** | `+ Import`, `Build Proxy`, `Render Preview`, `Ask AI`, `Preview`, `Start Queue`, `Export Now` | Buttons stay static `QPushButton`s during real background work (no duplicate-click guard, inline spinner, or completion/error state). |
| **Native Flat Dropdowns** | Media Type / Sort / Proxy, AI Category, Export Preset / Codec / Rate / Audio, Settings Presets / Models | Lack custom Glide Select gliding highlight pill, animated chevron, optional metadata tags, and crisp typeahead menu polish. |

---

## 2. Refinement Plan

1. Centralize measurement tokens in `ui/theme.py` (`SPACING`, `CONTROL_H`, `ICON_SIZES`, `RADII`, `PANEL_PADDING`) and normalize QSS heights (`min-height` + `max-height` / `padding: 0px`) so `QPushButton`, `ghostButton`, `primaryButton`, `cyprusButton`, `dangerButton`, `QLineEdit`, `QComboBox`, `QSpinBox`, `QDoubleSpinBox`, `GlideSelect`, and `JellyRadio` align identically on the exact pixel baseline.
2. Implement native PySide6 **`StatefulButton`** (`ui/components/stateful_button.py`) with `IDLE`, `LOADING`, `SUCCESS`, `ERROR`, `CANCELLED` states, fixed-footprint width lock (zero layout shift), rotating `QPainter` arc spinner, duplicate-click guard, and zero timers when idle/hidden — wired to real async app workflows only (never fake delays!).
3. Implement native PySide6 **`GlideSelect`** (`ui/components/glide_select.py`) faithfully matching `@react-bits/GlideSelect-JS-CSS` with rotating chevron, popup flip/edge-clamping, animated gliding pill, optional metadata tags, Check tick, keyboard navigation (`Up`/`Down`/`Home`/`End`/`Enter`/`Space`/`Escape` + typeahead), reduced motion, and seamless `QComboBox`-compatible API (`currentData()`, `currentText()`, `findData()`, `currentIndexChanged`, `currentTextChanged`) + bidirectional `bind_combo_box()` helper so zero existing callers break!
4. Standardize heights/gaps across all panels and dialogs, run live geometry audit + pass-1 screenshot review, execute a real pass-2 polish fix, and run all relevant regression suites while keeping frozen `v1.0.0-rc1` artifacts untouched.
