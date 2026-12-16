# HYPERION — Core Functionality Fix Report (`CORE_FUNCTIONALITY_FIX_REPORT.md`)

**Date:** 2026-12-15  
**Root:** `D:\AI_VIDEO_EDITOR\`  
**Stack:** Python `3.12.10` • `PySide6 6.12.1` / Qt Widgets • `Qt Multimedia` • `FFmpeg` • Zero added dependencies.  
**Frozen `v1.0.0-rc1` Artifacts:** Untouched (SHA-256 verified inside `test_core_functionality_fixes.py`, `test_ui_precision.py`, `test_ui_overhaul.py`, and `test_ui_upgrade4_perf.py`).

---

## 1. Acceptance Status Matrix

| Feature | Status | Evidence |
| :--- | :---: | :--- |
| AI Director activation | **PASS** | Nav rail `"AI Director"` raises `dock_ai`, refreshes status/mode, resizes dock height when tight, and shows explicit no-project guidance (`Open a project to activate AI Director.`); verified in `test_core_functionality_fixes.py::ai_director_activation_and_workflow` & [`ai_director_active.png`](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/core_fix_qa/ai_director_active.png) |
| AI recommendations | **PASS** | Dedicated `Suggest` button + upgraded `offline_interpret_instruction()` inspect real project state (clips, grading, zoom, transitions, titles, loudness) and generate structured whitelisted actions with `Analyzing` → `Generating suggestions` → `Waiting for approval` → `Completed`/`Error`/`Offline mode` statuses; `revise_ai_proposal()` now forwards `model_override`, `thinking_level`, `attachments`, `include_frame_context`, `cancel_event`, and `client_factory`; `test_phase13e_ai_assistant.py` **6/6 (`EXIT 0`)** |
| Settings scrolling | **PASS** | `SettingsDialog` wrapped in vertical `QScrollArea` (`setWidgetResizable(True)`, `minSize=520×400`, sized within `1366×768` available screen geometry), pinned header and `Reset Defaults` / `Save` / `Cancel` / `Apply` bar, unfocused spinbox wheel filter; verified bottom External FFmpeg section reachable in `test_core_functionality_fixes.py::settings_scroll_controls_and_persistence`, [`settings_top.png`](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/core_fix_qa/settings_top.png), [`settings_bottom.png`](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/core_fix_qa/settings_bottom.png) |
| Settings persistence | **PASS** | `Apply` emits `settings_applied` → `controller.update_preferences()` without closing; `Reset Defaults` resets fields cleanly without touching disk until saved; fresh `StudioController(state_file=...)` restart test confirmed `autosave_interval_sec=120`, `whisper_model="small"`, and `gemini_allow_api=False` persisted |
| Media Pool drag-and-drop | **PASS** | `_DraggableMediaListWidget` enforces `DragOnly` + `CopyAction` in both List and Grid views with studio drag badge; `TimelineGraphicsView` displays Cyprus valid lane highlight, dashed ghost clip sized to duration, Coral vertical insertion bar, horizontal auto-scroll, and Coral/red dashed invalid-drop rejection; `dropEvent` uses `add_assets_batch(..., insert_at_drop=True, max_initial_duration_sec=None)` placing clips at exact quantized frame with full source duration; verified in `test_core_functionality_fixes.py`, `test_phase13c_timeline.py` (**6/6**), [`timeline_drag_valid.png`](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/core_fix_qa/timeline_drag_valid.png), [`timeline_drag_invalid.png`](file:///C:/Users/anshs/.gemini/antigravity/brain/2418d3ff-8574-472c-9c41-52a42167fef8/scratch/core_fix_qa/timeline_drag_invalid.png) |
| Existing clip movement | **PASS** | Dynamic trim margin `min(7.0, max(3.0, width * 0.22))` keeps body drags in `"move"` mode even on short clips; live compatible/locked track lane highlighting during drag; duration, `color_grade`, `transform`, and metadata preserved identically via `TimelineModel.move_items()` |
| Undo/redo | **PASS** | Single atomic `QUndoCommand` per drag-drop batch and per clip move; `Ctrl+Z` (`undo`) and `Ctrl+Y` / `Ctrl+Shift+Z` (`redo`) verified on AI approvals, clip moves, and Media Pool drops in `test_core_functionality_fixes.py` and `test_phase13c_timeline.py` (**6/6**) |
| Project save/load | **PASS** | Temp project with dropped video + audio saved, closed, and reloaded via `load_creative_timeline()` with exact clip positions (`2.0s`), audio start (`1.5s`), and full metadata intact |

---

## 2. Root Causes Discovered & Fixed

1. **AI Director (`ui/widgets/ai_assistant_panel.py`, `ui/workers/ai_workers.py`, `core/ai_assistant.py`, `ui/main_window.py`)**
   - Missing lifecycle status feedback (`busy_lbl` defaulted to `""` and cleared on ready) → added explicit `state_badge` + elided `busy_lbl` supporting `Ready`, `Offline mode`, `Analyzing`, `Generating suggestions`, `Waiting for approval`, `Completed`, and `Error`.
   - No one-click recommendation trigger and generic prompts (*"suggest"*, *"analyze"*, *"recommend"*) returned 0 actions → added `Suggest` button and project-aware offline analysis.
   - `revise_ai_proposal()` dropped `model_override`, `thinking_level`, `attachments`, `include_frame_context`, `cancel_event`, and `client_factory` → wired all parameters end-to-end.
   - Duplicate in-flight requests and no-project submits failed silently → added clear status notices and preserved draft/attachments on errors.
   - **Visual QA fixes spotted & repaired:** prevented `proposal_card` from overflowing `dock_ai` onto `dock_timeline` (scrollable middle container + compact proposal layout mode under `360px` height); escaped `&` mnemonics (`Approve`, `B-Roll & Overlays`, `Titles & Subtitles`); hid idle loader timer clutter and shortened proposal labels (`OFFLINE • 3 action(s)`, `Approve | Preview | Revise | Reject`) so zero text clips at `1366×768`.
   - Preserved `gemini_allow_api=False` default, strict whitelist, disabled Web search honesty, and zero exposed secrets.

2. **Settings (`ui/dialogs/settings_dialog.py`, `ui/main_window.py`)**
   - **Smoking gun:** `SettingsDialog` had **0 `QScrollArea`**, measured `sizeHint=649×1045 px` (`minSize=649×1029 px`) vs laptop available height `816 px` (`~720 px` on `1366×768`), clipping External FFmpeg and OK/Cancel completely off-screen!
   - Added `QScrollArea(widgetResizable=True)`, pinned header & button bar (`Reset Defaults`, `Apply`, `Cancel`, `Save`), dynamic sizing inside available screen geometry, `_ScrollFriendlyWheelFilter` for unfocused `QSpinBox`es, and live Gemini/FFmpeg status label updates.

3. **Drag-and-Drop Timeline (`ui/widgets/media_library.py`, `ui/timeline/timeline_model.py`, `ui/widgets/timeline_editor.py`)**
   - Added studio drag preview badge + strict `DragOnly`/`CopyAction` in both List and Grid views (never deletes Media Bin items).
   - Added scene-level `drop_lane_highlight`, `drop_ghost_rect`, `drop_insert_line`, auto-scroll, `dragLeaveEvent()` cleanup, and strict track compatibility + lock validation (no silent rerouting or silent discarding).
   - Added `add_assets_batch(..., insert_at_drop=True, max_initial_duration_sec=None)` so interactive drops place at the exact quantized frame with full source duration (overlapping V1 clips shift right cleanly inside one atomic `QUndoCommand`, while preserving `add_asset_to_track`'s default signature for `13C` compatibility).
   - Scaled `TimelineClipItem._effective_trim_margin()` on short clips and added track highlight feedback during existing clip moves.

---

## 3. Files Changed / Added

- **Modified:**
  - [`core/ai_assistant.py`](file:///d:/AI_VIDEO_EDITOR/core/ai_assistant.py)
  - [`ui/workers/ai_workers.py`](file:///d:/AI_VIDEO_EDITOR/ui/workers/ai_workers.py)
  - [`ui/widgets/ai_assistant_panel.py`](file:///d:/AI_VIDEO_EDITOR/ui/widgets/ai_assistant_panel.py)
  - [`ui/dialogs/settings_dialog.py`](file:///d:/AI_VIDEO_EDITOR/ui/dialogs/settings_dialog.py)
  - [`ui/widgets/media_library.py`](file:///d:/AI_VIDEO_EDITOR/ui/widgets/media_library.py)
  - [`ui/timeline/timeline_model.py`](file:///d:/AI_VIDEO_EDITOR/ui/timeline/timeline_model.py)
  - [`ui/widgets/timeline_editor.py`](file:///d:/AI_VIDEO_EDITOR/ui/widgets/timeline_editor.py)
  - [`ui/main_window.py`](file:///d:/AI_VIDEO_EDITOR/ui/main_window.py)
- **Created:**
  - [`CORE_FUNCTIONALITY_AUDIT.md`](file:///d:/AI_VIDEO_EDITOR/CORE_FUNCTIONALITY_AUDIT.md)
  - [`tests/test_core_functionality_fixes.py`](file:///d:/AI_VIDEO_EDITOR/tests/test_core_functionality_fixes.py)
  - [`CORE_FUNCTIONALITY_FIX_REPORT.md`](file:///d:/AI_VIDEO_EDITOR/CORE_FUNCTIONALITY_FIX_REPORT.md)

---

## 4. Regression Test Results (Exact Sequential Runs)

| Suite | Status | Exit | Notes |
| :--- | :---: | :---: | :--- |
| `tests/test_core_functionality_fixes.py` | **PASS (4/4)** | `0` | AI Director, Settings scroll/persistence, Drag-and-Drop/move/undo/save-reopen, RC SHA-256 |
| `tests/test_ui_upgrade4_perf.py` | **PASS (4/4)** | `0` | Stubs, QSS, zero widget churn, scrub duration guard, `shiboken6` prune, idle timers |
| `tests/test_ui_precision.py` | **PASS (5/5)** | `0` | Precision tokens, `StatefulButton`, `GlideSelect`, `QTabBar`, RC SHA-256 |
| `tests/test_ui_overhaul.py` | **PASS (9/9)** | `0` | Theme, `BranchedMenu`, `JellyRadio`, `LatticeLoader`, `WarmTooltip`, RC SHA-256 |
| `tests/test_phase13a_foundation.py` | **PASS (7/7)** | `0` | Shell, docks, settings, persistence |
| `tests/test_phase13b_media.py` | **PASS (7/7)** | `0` | Async import, playback (`9:16` & `16:9`), proxies |
| `tests/test_phase13c_timeline.py` | **PASS (6/6)** | `0` | Multitrack timeline, drag-drop compat, undo/redo, 30s sequence preview (`avSync=0.033s`) |
| `tests/test_phase13d_inspector.py` | **PASS (7/7)** | `0` | Transform, Color/LUT, Effect Stack, Audio, Subtitles, Keyframes, 30s render |
| `tests/test_phase13e_ai_assistant.py` | **PASS (6/6)** | `0` | Context, whitelist, failover/cache, proposal approve/reject/undo |
| `tests/test_phase14a_packaging_readiness.py` | **PASS (9/9)** | `0` | Dev/packaged path separation, `CREATE_NO_WINDOW`, secret isolation |
| `tests/test_ui_upgrade3.py` | **FAIL (3/4)*** | `1` | `branding`, `prompt_bar`, `wakeslider` passed; `ai_backend_model_effort_and_cancel` hit `IndexError` on `proj.clips[0]` because `sample_30s_ad_timeline.json` has `0` clips* |
| `tests/test_phase13g_ui.py` | **FAIL (7/8)*** | `1` | Tests 1–4 passed; test 5 hit `split=0->0->undo->0` / `IndexError` on `clips[0]` because `sample_30s_ad_timeline.json` has `0` clips* |
| `tests/test_phase13f_export.py` | **FAIL (9/10)*** | `1` | Tests 1–8 & 10 passed (`Peak RSS=135.0 MB`); test 9 failed (`reopenClips=0`, `16:9=None`, `9:16=None`) because `sample_30s_ad_timeline.json` has `0` clips* |

\* **Fixture Root Cause (Pre-Existing, Outside This Run):** `output/projects/sample_30s_ad_timeline.json` was last saved at **`2026-12-15 21:59:42 IST` (`16:29:42 UTC`)** — 13 minutes before this prompt arrived — with **`clips: 0`, `media_bin: 11`**. It was left untouched to avoid overwriting your saved file. A clean **5-clip, 8-asset** backup remains intact at [`sample_30s_ad_timeline__20261215_145238_306.revision.json`](file:///d:/AI_VIDEO_EDITOR/output/projects/.recovery/revisions/sample_30s_ad_timeline__20261215_145238_306.revision.json).

---

## 5. Remaining Limitations & Not Verified

- **Interactive OS Drag Gesture:** Qt synthetic `QDragEnterEvent` / `QDragMoveEvent` / `QDragLeaveEvent` / `QDropEvent` payloads were verified directly against `TimelineGraphicsView`, plus real `MediaBin` `DragOnly`/`CopyAction`/`mimeData` configuration. Full human mouse-drag across Windows OLE desktop boundaries inside a live interactive session is **NOT VERIFIED** programmatically (please test once visually in `main.py gui`).
- **Live Gemini API Recommendations:** Not called during automated tests (`gemini_allow_api=False` default enforced); online Gemini flow verified via mocked `client_factory` (`13E`).
- **`sample_30s_ad_timeline.json` Fixture:** Needs your approval to restore from `sample_30s_ad_timeline__20261215_145238_306.revision.json` so `test_ui_upgrade3.py`, `test_phase13g_ui.py`, and `test_phase13f_export.py` return to `100%` (`EXIT 0`).
- **Public Release Status:** Unchanged (`v1.0.0-rc1` artifacts untouched, `NotSigned`, Phase 14D clean-VM test `BLOCKED / NOT VERIFIED`).
