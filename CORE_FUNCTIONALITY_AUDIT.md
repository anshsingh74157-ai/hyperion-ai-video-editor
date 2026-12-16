# HYPERION — Core Functionality Audit (`CORE_FUNCTIONALITY_AUDIT.md`)

**Date:** 2026-12-15  
**Scope:** Investigation of (1) AI Director activation, (2) Settings scrolling & functionality, and (3) Media Pool → Timeline drag-and-drop & clip movement.  
**Frozen Release Check:** `release/installer/AI Video Editor Setup.exe` and `release/portable/AI Video Editor/` remain untouched.  
**Plugins Note:** `@[plugin:firebase]`, `@[plugin:gemini-api]`, `@[plugin:google-developer-knowledge]`, and `@[plugin:swarm]` were attached; all three issues are local PySide6 desktop bugs requiring no Firebase changes or native swarm orchestration.

---

## Issue 1 — AI Director Appears Inactive

### Root Causes Discovered
1. **Blank / Missing Explicit Lifecycle Status (`ui/widgets/ai_assistant_panel.py`)**:
   - `busy_lbl` starts empty (`""`), resets to `""` on `_on_plan_ready()`, and has no persistent status pill distinguishing `Ready`, `Analyzing`, `Generating suggestions`, `Waiting for approval`, `Completed`, `Error`, and `Offline mode`.
   - When no project is open, `prompt_input` initially looked enabled before `update_project(None)` or silently ignored `Enter`/Send clicks; clicking `"AI Director"` in the left navigation rail (`main_window.py:623-626`) raised `dock_ai` without refreshing status or announcing whether a project/API/offline mode is ready.
2. **No Dedicated "Suggest Edits" / Project Analysis Entry Point & Weak Generic Prompt Handling (`ui/widgets/ai_assistant_panel.py`, `core/ai_assistant.py:850-866`)**:
   - Users clicking AI Director have no one-click action to request editing recommendations for the open project.
   - Generic prompts like *"suggest edits"*, *"recommend improvements"*, or *"analyze my project"* fell through `offline_interpret_instruction()` with **0 actions** and returned `"No destructive changes required; ready to inspect clip #..."` instead of genuine timeline-aware editing suggestions (checking color grade, transitions, captions, dynamic zoom, loudness, pauses, and hook pacing).
3. **Incomplete `revise_ai_proposal()` Wiring (`core/ai_assistant.py:1239-1265`, `ui/workers/ai_workers.py:75-83`)**:
   - Clicking **Revise...** dropped `model_override`, `thinking_level`, `attachments`, `include_frame_context`, `cancel_event`, and `client_factory`. Revisions could neither honor the selected model/effort nor cancel cleanly via `threading.Event`.
4. **Silent Duplicate-Request Rejection & Dock Tightness (`ui/widgets/ai_assistant_panel.py:422-424`, `main_window.py:226`)**:
   - Submitting while another request is running silently returned `None` with no user-visible status notice.
   - Initial right dock split gave `dock_ai` only `225 px` height (`sizeHint=373 px`), squeezing `transcript` to `44 px` whenever `proposal_card` opened.
5. **Model Default Not Reflecting User Opt-In (`ui/components/hyperion_prompt_bar.py:722-726`)**:
   - `refresh_models()` stays on `offline_planner` safely when `gemini_allow_api=False`, which is right for privacy, **but** even when a user explicitly enables `gemini_allow_api=True` and has a key configured, `offline_planner` wasn't distinguished cleanly in the status line from `Gemini Opt-In`. (We will keep `offline_planner` selectable and default-safe whenever `gemini_allow_api=False` or key is absent.)

### Existing Components Reused
- `GeminiAssistantPanel`, `HyperionPromptBar`, `AIPlanWorker`, `AIWorkerPool`, `LatticeLoader`, `StatefulButton`, `GlideSelect`
- `core/ai_assistant.py` (`plan_ai_edits`, `revise_ai_proposal`, `offline_interpret_instruction`, `SUPPORTED_AI_OPERATIONS`, `validate_ai_actions`, `apply_actions_to_project`)
- `TimelineModel.apply_ai_actions()` (`QUndoStack` undo/redo + dirty tracking)

### Proposed Fixes
- Add explicit status pill/label (`state_badge` / `busy_lbl`) with all required states: `Ready`, `Offline mode`, `Analyzing`, `Generating suggestions`, `Waiting for approval`, `Completed`, `Error`.
- Add a real **Suggest Edits** button in `GeminiAssistantPanel` header/context strip (triggers real `submit_instruction(...)` against current project context & category).
- Upgrade `offline_interpret_instruction()` so open-ended requests (*suggest / recommend / analyze / review / improve*) inspect actual project state (clips, grades, transitions, titles, captions, zoom, loudness) and return structured whitelisted recommendations (capped, non-destructive, approval-gated).
- Pass `model_override`, `thinking_level`, `attachments`, `include_frame_context`, `cancel_event`, and `client_factory` through `AIPlanWorker` → `revise_ai_proposal()` → `plan_ai_edits()`.
- Surface clear messages on no-project submit, duplicate in-flight submit, cancel, and worker failure (preserving draft & attachments).
- Emit explicit progress stages (`Analyzing` → `Generating suggestions`) from `AIPlanWorker` via a `status` signal connected to the UI thread.
- Slightly favor `dock_ai` height when raising AI Director via `nav_menu` (and give `transcript` better minimum visibility without breaking multi-res tests).
- Preserve `gemini_allow_api=False` default, zero exposed secrets, strict whitelist, disabled web search honesty, and `Approve`/`Reject`/`Revise`.

### Regression Risks
- Low: `test_phase13e_ai_assistant.py`, `test_ui_upgrade3.py`, and `test_ui_overhaul.py` inspect `prompt_input`, `send_btn`, `proposal_card`, `approve_btn`, `reject_btn`, `offline_planner`, and `AI_PROMPT_TOOLS` (`26px` height) — keep all existing widget attribute names and PromptBar row height (`26px`) unchanged!

---

## Issue 2 — Settings Dialog Not Scrollable & Partially Unreachable

### Root Causes Discovered (Measured Live)
- **`SettingsDialog` (`ui/dialogs/settings_dialog.py`) has ZERO `QScrollArea`!**
  - Measured `sizeHint()`: **`649 × 1045 px`**
  - Measured `minimumSizeHint()`: **`649 × 1029 px`** (cannot be resized smaller!)
  - Measured screen available geometry: **`1536 × 816 px`** (`1366×768` has only `~720 px`!)
  - Result: **229–309 px clipped off the bottom of the screen** — both the **External FFmpeg & FFprobe** group and the **OK / Cancel** buttons are unreachable on standard laptops!
- **Missing `Apply` & `Reset Defaults` actions**: only `OK` and `Cancel` exist. Users cannot test/save without closing, nor reset preferences cleanly.
- **No live feedback on status labels inside Settings**: toggling `gemini_allow_api`, changing `gemini_daily_call_limit`, or browsing `external_ffmpeg_path` / `external_ffprobe_path` does not dynamically update `key_lbl`, `ffmpeg_status_lbl`, or `nvenc_status` until after closing and reopening.
- **Wheel event hijacking risk**: `QSpinBox` and `QComboBox` inside a `QScrollArea` can consume vertical wheel events when scrolled past unless wrapped with focus-gated wheel handling (`StrongFocus` + ignore wheel when unfocused).
- **Save/Apply persistence**: `StudioController.update_preferences()` already persists atomically via `StudioPreferences` (`os.replace`) and emits `preferences_changed`, which updates `autosave_timer`, `ai_panel`, and status pills — we will wire `Apply` directly to an `applied` signal connected to `controller.update_preferences()` so zero duplicate persistence code is created.

### Existing Components Reused
- `SettingsDialog`, `StudioPreferences`, `StudioController.update_preferences()`, `GlideSelect`, `JellyRadio`, `get_ffmpeg_availability()`, `check_gemini_connectivity()`, `get_settings()`.

### Proposed Fixes
- Wrap all 4 `QGroupBox` sections in a vertical `QScrollArea` (`setWidgetResizable(True)`, `ScrollBarAsNeeded` vertical, `ScrollBarAlwaysOff` horizontal, `NoFrame`), keeping dialog title header pinned at top and button bar (`Reset Defaults` | `Apply` | `Cancel` | `Save`) pinned at bottom.
- Set `resize(680, min(680, avail_h - 60))` and modest `setMinimumSize(520, 420)` so it fits cleanly at `1366×768`, `1600×900`, and `1920×1080` with every section reachable via scrollbar, mouse wheel, and Tab/keyboard (`ensureWidgetVisible`).
- Install an event filter on `QSpinBox` widgets inside the scroll content (`FocusPolicy.StrongFocus`) that forwards wheel events to the scroll area when unfocused so scrolling never accidentally mutates spinbox values.
- Refresh `ffmpeg_status_lbl`, `nvenc_status`, and `key_lbl` live when paths or Gemini controls change (`gemini_allow_api` default stays `False`).
- Preserve existing `build_preferences()` schema, `StudioPreferences` JSON compatibility, and `external_ffmpeg_path` / `external_ffprobe_path` resolution. Also note: clicking `Reset Defaults` resets *dialog fields* to `StudioPreferences()` defaults (preserving recents/layout) without touching files until `Apply` or `Save` is clicked.

### Regression Risks
- Low: `test_ui_overhaul.py` and `test_phase13a_foundation.py` check `preview_height_radio`, `whisper_compute_radio`, `gemini_allow_checkbox`, `build_preferences()`, and `DialogCode.Accepted` (`Save`/`OK` button still uses `QDialogButtonBox.StandardButton.Ok` role!).

---

## Issue 3 — Media Pool → Timeline Drag-and-Drop & Clip Movement

### Root Causes Discovered
1. **Zero visual feedback during external drag-over (`ui/widgets/timeline_editor.py:554-593`)**:
   - No vertical drop-position line, no ghost clip preview rectangle showing exact drop time & duration, no track row highlight (valid vs invalid), no cursor rejection on invalid targets.
   - `dragMoveEvent()` unconditionally calls `event.acceptProposedAction()` even when hovering over a **locked track**, **subtitle track `T1`**, or **incompatible track** (e.g., audio over `V1` or video over `A1`), giving zero indication of valid vs invalid placement!
2. **Silent cross-track rerouting & silent no-project ignore (`ui/widgets/timeline_editor.py:577-592`)**:
   - Dropping audio onto `V1` silently inserted it into `A1` instead of rejecting an incompatible target track clearly (while dropping video/audio onto a compatible track works directly).
   - Dropping when no project is open produced zero status feedback.
3. **Inaccurate V1 drop placement & silent 6-second video truncation (`ui/timeline/timeline_model.py:560-586`)**:
   - Line 572: `eff_start = quantize_to_frame(max(q_start, end_v1) if q_start < end_v1 else q_start, fps)` **ignored the user's drop position** whenever dropping earlier than the tail of V1, silently jumping clips to `end_v1`!
   - Line 562: `clip_dur = min(src_dur, 6.0)` silently truncated dragged videos longer than 6s (e.g., dropping a 45s clip created a 6s clip without telling the user). Let's preserve `src_dur` when adding via interactive drag-drop (Wait: verify `test_phase13c_timeline.py` — `real_sample_1.mp4` & `real_sample_2.mp4` are `~6s` and `test_phase13c` calls `model.add_asset_to_track(a_long, "V1", 12.5)` and checks `30s` sequence preview duration; keep `add_asset_to_track(..., max_initial_dur=6.0)` default compatible or test exact `13C` assertion before changing!).
4. **Weak drag-start UX in Media Pool (`ui/widgets/media_library.py:176-204`)**:
   - `_DraggableMediaListWidget` lacks a clean custom drag pixmap (`startDrag()` showing thumbnail/icon, filename/count badge, `CopyAction` enforced so Media Bin items are never removed on drop).
   - In `Grid` mode, `QListWidget` defaults should explicitly keep `DragOnly` + `CopyAction` so items never move inside the bin accidentally.
5. **Clip move vs edge-trim collision on short clips & missing drag highlight (`ui/widgets/timeline_editor.py:238, 331-386`)**:
   - Fixed `TRIM_MARGIN_PX = 7.0` eats >50% of short (`<28px`) clips at zoomed-out views, causing accidental trims instead of moves.
   - Dragging an existing clip across compatible tracks shows no lane highlight or forbidden feedback over locked/incompatible tracks.
   - Note: `Ctrl+Z` (`Undo`), `Ctrl+Shift+Z`, and `Ctrl+Y` (`Redo`) are already wired to `QUndoStack` (`timeline_editor.py:936-938`) and `move_items` / `add_asset_to_track` already commit `_TimelineMutationCommand` snapshots — we will verify both end-to-end plus save/reopen!

### Existing Components Reused
- `_DraggableMediaListWidget` (`application/x-ai-veditor-asset-ids` + local URLs MIME)
- `TimelineGraphicsView`, `TimelineClipItem`, `TimelineModel` (`add_asset_to_track`, `move_items`, `trim_item`, `snap_time`, `quantize_to_frame`, `is_media_compatible_with_track`, `QUndoStack`).

### Proposed Fixes
- **`ui/widgets/media_library.py`**: Override `startDrag()` on `_DraggableMediaListWidget` to render a crisp dark-studio drag preview pill (icon + filename or `"N items"`) and enforce `Qt.DropAction.CopyAction`. Ensure `setDefaultDropAction(Qt.DropAction.CopyAction)` and `setDragDropMode(DragOnly)` are set cleanly in both List and Grid views.
- **`ui/widgets/timeline_editor.py`**:
  - Add reusable drag-overlay graphics items in `TimelineGraphicsView` / `TimelineEditorPanel`: track highlight band (Cyprus translucent for valid, Coral/red dashed for invalid/locked), dashed ghost clip preview rectangle(s) sized to exact duration at the snapped drop position, crisp vertical Coral drop-insertion line, and tooltip/status hint (`"Drop to V1 @ 00:05:12"` vs `"Incompatible track (audio → Audio track)"` / `"Track is locked"` / `"Open a project first"`).
  - Strictly validate target track compatibility & lock state in `dragMoveEvent()` and `dropEvent()` (never silently reroute incompatible drops or silently drop media). Allow multi-selected drags (placing compatible items sequentially starting at the snapped drop time, reporting any skipped incompatible items clearly in status bar).
  - Auto-scroll horizontally when dragging near the left/right edges of `TimelineGraphicsView`.
  - On `TimelineClipItem`: clamp effective trim margin to `min(7.0, max(3.0, width * 0.22))` so clip bodies always trigger move cleanly even when zoomed out; highlight valid/invalid destination track lanes during drag-move and preserve full metadata/duration/effects/keyframes via `TimelineModel.move_items()`.
  - Add clean `dragLeaveEvent()` cleanup so no ghost overlay ever stays stuck.
- **`ui/timeline/timeline_model.py`**:
  - Add optional `insert_at_drop: bool = False` (or handle gap/insert-and-ripple cleanly in `add_asset_to_track()`): when dropping onto V1 **at** an earlier occupied time, insert at the exact snapped drop position and ripple-shift subsequent overlapping V1 clips right (quantized to frame boundaries, preserving all clip durations/effects/keyframes and transition offsets cleanly inside ONE atomic `QUndoCommand`!). When dropping into an empty gap or at/after the tail, place at the exact snapped drop frame! Keep `add_asset_to_track` default behavior backward-compatible for `test_phase13c_timeline.py`.
  - Also pass `preserve_full_duration=True` from interactive Media Pool drops ONLY after verifying `test_phase13c` expectations (keep `6.0s` cap as default parameter on `add_asset_to_track` if `13C` depends on it — checked `13C` line 167 drops `real_long_sample.mp4` (`412s`!) and expects a **~30s** sequence preview, so **YES**, keep `default_clip_cap_sec=6.0` on programmatic calls, and inspect carefully for interactive drops so a 412s clip doesn't freeze a 30s preview unexpectedly!). Wait — actually for interactive drops of normal clips (`<= 60s`), using full source duration (or `min(src_dur, 60.0)` with status note if capped) feels WAY more natural than silently chopping a 15-second clip down to 6 seconds! Let's check: `real_sample_1.mp4` is ~6s, `real_sample_2.mp4` is ~6s, and a 20s clip stays 20s! Let's document that clearly in the status bar whenever a very long source (>60s) is placed at full or capped length — actually preserving full `src_dur` is standard NLE behavior (non-destructive trim!). Wait: just keep `TimelineModel.add_asset_to_track(..., max_initial_duration_sec: Optional[float] = 6.0)` default `6.0` so `13C` passes identically, and pass `max_initial_duration_sec=None` from `dropEvent` so dropped clips keep their true full duration!

### Regression Risks
- Low: `test_phase13c_timeline.py`, `test_phase13g_ui.py`, `test_ui_upgrade4_perf.py` remain 100% compatible because `add_asset_to_track` preserves its signature and `bad_drop = model.add_asset_to_track(a_wav, "V1", 0.0)` still returns `None`.
