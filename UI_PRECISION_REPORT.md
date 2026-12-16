# UI Upgrade 2 — Precision Alignment, Stateful Buttons & GlideSelect Report

**Status:** PASS (Source Dev Workspace) — Frozen `v1.0.0-rc1` artifacts untouched (`SHA-256` verified).  
**Stack:** Python `3.12.10` • `PySide6 6.12.1` / Qt Widgets • Zero new Python, npm, React, or WebView dependencies.  
**Palette:** Black `#000000` • Coral Orange `#F45745` • Sand Dune `#F0EDE5` • Cyprus `#004643`  
**Phase Status Note:** Phase 14D clean-Windows validation remains `BLOCKED / NOT VERIFIED`; Phase 15B packaging rebuild has NOT started.

---

## 1. Key Findings & Pass-1 vs. Pass-2 Fixes

| Issue Found in Pass-1 | Root Cause | Pass-2 Fix | Verified Result |
| :--- | :--- | :--- | :--- |
| Monitor transport buttons flattened to `26×30` (and `Play` `26×80`) | Global `QPushButton` QSS `min/max-height: 24px` (+2px border = `26px`) overrode `setFixedSize(30, 30)` | Added explicit `QPushButton[controlTier="md"]` (plus `#iconButton`/`#primaryButton`/etc. ID selectors) in `ui/theme.py` and tagged transport buttons in `program_monitor.py` | All 6 transport icons `30×30` square; `Play` `80×30` (`[OK]`) |
| Timeline `Seq: Needs Preview` badge rendered at `24px` (`y+1px`) beside `26px` buttons | `QLabel#badgeWarning` ID selector (`max-height: 22px`) beat `setFixedHeight(26)` and plain `[controlTier="sm"]` | Added ID-specific `QLabel#badge*[controlTier="sm"]` rules in `ui/theme.py` and tagged `seq_status_lbl` in `timeline_editor.py` | Entire `TIMELINE_TB` uniform `26px` on exact same top edge (`[OK]`) |
| Orphaned `Timeline | Render Queue` `QTabBar` bled across Media Bin & AI Assistant at `1600×900` / `1920×1080` | Qt 6.12.1 `QMainWindow` bug spawns a duplicate visible `QTabBar` when tabifying a second dock area | Added `_prune_ghost_tabbars()` in `ui/main_window.py` (hides stale duplicate without deleting Qt pointers) wired to `reset_workspace_layout`, `showEvent`, and `resizeEvent` | `visible_count=2` across `1280×720`, `1366×768`, `1600×900`, `1920×1080`; tab switching intact |
| `StatefulButton` leading-space offset & width shrink when transitioning to shorter loading text | `super().setText(f"   {txt}")` paired with pinned `cx=13.0` caused uneven gaps; `sizeHint()` ignored `_locked_min_w` | Refactored `paintEvent()` to draw QSS bevel (`CE_PushButtonBevel`) + centered `[11px glyph][6px gap][label]`, and updated `sizeHint()` to `max(base.width() + extra, self._locked_min_w or 0)` | Crisp centered spinner/checkmark/X with zero overlap and zero layout shift across all roles |
| `StatefulButton` Pass-1 showcase showed blank coral outlines on 3 buttons | Test script set parent `w.setStyleSheet("background:#000000;")`, which cascaded and wiped `#primaryButton` `background-color` | Re-captured Pass-2 showcase under the real `StudioMainWindow` theme palette without parent shorthand QSS | All 5 showcase states (`Idle`, `Loading`, `Success`, `Error`, `Danger Error`) render crisply |
| Inspector tab `Keyframes` clipped to sliver `k` on right dock | 7 long tab labels exceeded `296–320px` dock width | Shortened tab labels to `Transform`, `Color`, `FX`, `Audio`, `Text`, `Keys`, `Info` with full tooltips | All 7 tabs cleanly legible with zero clipping |
| AI Assistant context label crowded `Auto Detect`; `[Policy]` wrapped and clipped on `1366×768` | Long `"Target: Project (5 clips) @ ..."` & multi-word policy notice inside tight vertical dock | Compacted label (`"5 clips • 0.0s"` + full tooltip), widened `ctx_row` spacing to `8px`, tightened `[Policy]` badge, gave `transcript` `minHeight=60`, adjusted default right split `[190, 240]` | `[Policy]`, `[Project]`, chips, and input row all visible on `1366×768`+ |
| `GlideSelect` tag `"custom custom"` lowercase in Export preset popup | Raw `f"{quality} {aspect_ratio}"` formatting | Formatted tags to `"1080p • 16:9"`, `"4K • 16:9"`, `"1080p • 9:16"`, `"Custom"` | Clean right-aligned metadata tags inside `p2_glide_open.png` |

---

## 2. Final Pass-2 Pixel Alignment Audit (`PASS2_ALL_OK: True`)

Every measured row passed exact height and baseline checks:

| Row | Height (px) | Status | Notes |
| :--- | :---: | :---: | :--- |
| `MAIN_TOOLBAR` | `30` | `[OK]` | 10 visible `QToolButton`s |
| `MONITOR_MODE_STRIP` | `26` | `[OK]` | `JellyRadio`, `Original`, `Guides`, `fullscreen` `26×26`, `timecode`, `duration` |
| `MONITOR_TRANSPORT_SQ` | `30` | `[OK]` | All 6 icon buttons exactly `30×30` square |
| `MONITOR_TRANSPORT_ALL` | `30` | `[OK]` | Includes `Play` CTA `80×30` |
| `MEDIA_ROW1` / `ROW2` / `ROW3` | `26` | `[OK]` | `+ Import` (`StatefulButton`), `+ Folder`, `List/Grid`, `Type`/`Sort` (`GlideSelect`), `Proxy`, `Build Proxy`, `Remove` |
| `TIMELINE_TB` | `26` | `[OK]` | All 15 controls incl. `Render Preview` (`StatefulButton`) & `Seq: Needs Preview` badge |
| `TIMELINE_ZOOM_SQ` | `26` | `[OK]` | `-` and `+` exactly `26×26` square |
| `AI_INPUT_ROW` | `26` | `[OK]` | Prompt input, `Ask AI` (`StatefulButton`), `Clear` |
| `INSP_HEADER` | `26` | `[OK]` | `Preview` (`StatefulButton`), `Project...` |
| `EXPORT_RATE_ROW` / `EXPORT_AUDIO_ROW` / `EXPORT_ACTIONS` | `30` | `[OK]` | All `GlideSelect`s, spinboxes, `Cancel`, `Add to Render Queue`, `Export Now` |
| `SETTINGS_HW` / `SETTINGS_AI` | `30` | `[OK]` | All `GlideSelect`s, `JellyRadio`s, spinboxes |
| `STATEFUL_SHOWCASE` | `30` | `[OK]` | `primaryButton`, `cyprusButton`, `dangerButton` states |

---

## 3. Components & Real Integration Locations

### `StatefulButton` (`ui/components/stateful_button.py`)
Real async task wiring only (no fake delays):
- `media_library.py`: `import_btn`, `gen_proxy_btn` (wired to real import/proxy workers)
- `timeline_editor.py`: `preview_seq_btn` (wired to real sequence preview render/ready/failed signals)
- `ai_assistant_panel.py`: `send_btn`, `approve_btn`, `preview_prop_btn` (wired to real plan/preview execution)
- `inspector_panel.py`: `refresh_btn` (wired to heavy FX preview start/done)
- `render_queue_panel.py`: `start_btn` (wired to real `RenderQueueManager` active/paused/complete/error states)

### `GlideSelect` (`ui/components/glide_select.py`)
Bidirectional `QComboBox` drop-in sync (`from_combo()`):
- `media_library.py`: `type_select`, `sort_select`, `proxy_select` (`size="sm"`)
- `ai_assistant_panel.py`: `category_select` (`size="sm"`)
- `export_dialog.py`: `preset_select`, `codec_select`, `encoder_preset_select`, `rate_mode_select`, `audio_codec_select`, `audio_bitrate_select`, `sample_rate_select`, `channels_select` (`size="md"`)
- `settings_dialog.py`: `nvenc_preset_select`, `whisper_model_select`, `gemini_model_select`, `aspect_default_select`, `quality_default_select` (`size="md"`)
- `project_dialog.py`: `quality_select` (`size="md"`)

---

## 4. Files Created / Modified (UI Upgrade 2)

**Created:**
- `UI_PRECISION_AUDIT.md`
- `UI_MEASUREMENT_SYSTEM.md`
- `STATEFUL_BUTTON_IMPLEMENTATION.md`
- `GLIDE_SELECT_IMPLEMENTATION.md`
- `UI_PRECISION_REPORT.md`
- `ui/components/stateful_button.py`
- `ui/components/glide_select.py`
- `tests/test_ui_precision.py`

**Modified:**
- `ui/theme.py` (centralized measurement tokens, normalized QSS heights, `controlTier` rules with ID specificity, scaled vector icons, writable user-data SVG glyph cache)
- `ui/components/__init__.py`
- `ui/components/jelly_radio.py`
- `ui/main_window.py` (Qt 6.12 `_prune_ghost_tabbars()` + balanced right-dock split `[190, 240]`)
- `ui/widgets/media_library.py`
- `ui/widgets/program_monitor.py`
- `ui/widgets/timeline_editor.py`
- `ui/widgets/ai_assistant_panel.py`
- `ui/widgets/inspector_panel.py`
- `ui/widgets/render_queue_panel.py`
- `ui/dialogs/export_dialog.py`
- `ui/dialogs/settings_dialog.py`
- `ui/dialogs/project_dialog.py`

Zero edits to `core/*`, `config/*`, `ui/app_state.py`, `ui/timeline/timeline_model.py`, `ui/workers/*`, or frozen `release/` artifacts.

---

## 5. Verification Test Results (Post-Edit Sequential Runs)

| Suite | Result | Exit Code | Key Observations |
| :--- | :---: | :---: | :--- |
| `tests/test_ui_precision.py` | **PASS (5/5)** | `0` | Tokens, all row heights/squares, 2 visible `QTabBar`s across 4 resolutions, `StatefulButton` lifecycle, `GlideSelect` sync/keyboard, both frozen RC SHA-256 verified |
| `tests/test_ui_overhaul.py` | **PASS (9/9)** | `0` | Theme tokens, `BranchedMenu`, `JellyRadio`, `LatticeLoader`, `WarmTooltip`, `tabs=2` across 4 resolutions, idle CPU `0.0ms / 1000ms wall`, RC SHA-256 OK |
| `tests/test_phase13a_foundation.py` | **PASS (7/7)** | `0` | Desktop shell, menus, docks, layout persistence, live snapshot (`Peak RSS=225.6 MB`) |
| `tests/test_phase13b_media.py` | **PASS (7/7)** | `0` | Async media import, thumbnails/waveforms, Qt Multimedia playback, async proxies |
| `tests/test_phase13c_timeline.py` | **PASS (6/6)** | `0` | Multitrack timeline, undo/redo, drag-drop, waveforms, 30s sequence preview |
| `tests/test_phase13d_inspector.py` | **PASS (7/7)** | `0` | Run sequentially without CUDA contention — Transform, Color/`.cube` LUT, Effect Stack, Audio, Subtitles, Keyframes, Before/After |
| `tests/test_phase13e_ai_assistant.py` | **PASS (6/6)** | `0` | Context, whitelisted guard, mocked failover/cache, proposal approval/undo |
| `tests/test_phase13f_export.py` | **PASS (10/10)** | `0` | Queued 30s `16:9 1080p` + `9:16 1080p` (`sync=0.000s`), `Peak RSS=129.0 MB` |
| `tests/test_phase13g_ui.py` | **PASS (8/8)** | `0` | `startup=0.50s`, `zoom40Steps=226.5ms`, `PeakRSS=248.2MB`, `shaIntact=True` |
| `tests/test_phase14a_packaging_readiness.py` | **PASS (9/9)** | `0` | Dev/packaged path separation, `CREATE_NO_WINDOW`, secret isolation, Whisper/SFX/LUT writable user-data dirs |

---

## 6. Pass-2 Verification Screenshots

- [p2_1280x720.png](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/ui_precision_p2/p2_1280x720.png)
- [p2_1366x768.png](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/ui_precision_p2/p2_1366x768.png)
- [p2_1600x900.png](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/ui_precision_p2/p2_1600x900.png)
- [p2_1920x1080.png](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/ui_precision_p2/p2_1920x1080.png)
- [p2_export_dialog.png](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/ui_precision_p2/p2_export_dialog.png)
- [p2_glide_open.png](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/ui_precision_p2/p2_glide_open.png)
- [p2_settings_dialog.png](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/ui_precision_p2/p2_settings_dialog.png)
- [p2_stateful_buttons.png](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/ui_precision_p2/p2_stateful_buttons.png)

---

## 7. Known Limitations
1. At the minimum `1280×720` laptop height, `Gemini AI Assistant`'s prompt input row drops below the fold until the user scrolls/resizes the right dock split (at `1366×768`, `1600×900`, and `1920×1080`, all rows are fully visible).
2. `tests/test_ui_precision.py` emits two benign PySide6 6.12 `QMouseEvent` constructor `DeprecationWarning`s (passes cleanly).
3. Frozen `v1.0.0-rc1` portable/installer executables do **not** yet contain the Master UI Overhaul or UI Upgrade 2 changes; rebuilding requires Phase 15B, and public release remains blocked pending Phase 14D clean-Windows validation, code signing, and FFmpeg distribution compliance.
