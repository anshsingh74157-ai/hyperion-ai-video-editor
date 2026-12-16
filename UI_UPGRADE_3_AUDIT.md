# HYPERION — UI Upgrade 3 Repository Audit (`PHASE A`)

**Date:** 2026-12-15  
**Root:** `D:\AI_VIDEO_EDITOR\`  
**Stack:** Python `3.12.10` • `PySide6 6.12.1` / Qt Widgets • `Qt Multimedia` • `google-genai` (Interactions API) • `faster-whisper` (CPU INT8 cached locally: `models--Systran--faster-whisper-base`)  
**Frozen Baseline:** `v1.0.0-rc1` (`release/installer/AI Video Editor Setup.exe` & `release/portable/AI Video Editor/`) — MUST remain untouched.

---

## 1. Branding Audit (User-Facing vs. Internal Paths)

### User-Facing Strings to Rebrand → `HYPERION` / `AI Video Editor`
| Location | Current String | Action |
| :--- | :--- | :--- |
| `config/branding.py` (new) | *(none centralized)* | Create `PRODUCT_NAME = "HYPERION"`, `PRODUCT_TAGLINE = "AI Video Editor"`, `PRODUCT_VERSION = "1.0.0"`, `PRODUCT_FULL_TITLE = "HYPERION — AI Video Editor"`, `DATA_DIR_NAME = "AI Video Editor"` (preserved!) |
| `app.py` | `app.setApplicationName("AI Video Editor Studio")`, `OrganizationName("AI Video Editor")`, argparse desc | Update display/app name to `HYPERION`; keep internal org/data dir compatibility |
| `main.py` | CLI description, GUI parser help, default `--title` | Update user-facing descriptions to `HYPERION` (keep CLI subcommands unchanged) |
| `ui/main_window.py` | `APP_TITLE = "AI Video Editor Studio"`, nav badge `"AI EDITOR"` + `"RC1"`, About dialog, status bar ready message | Rebrand to `HYPERION` wordmark (`PRODUCT_NAME`) + subtle tagline in About / window title (`{project} — HYPERION`) |
| `ui/widgets/program_monitor.py` | Empty stage text `"AI Video Editor Studio\n..."` | Update to `"HYPERION\nAI Video Editor\n..."` |
| `ui/widgets/ai_assistant_panel.py` | `"GEMINI AI DIRECTOR"`, `"Instruct AI editor..."` | Update to `"HYPERION AI INSTRUCTOR"`, placeholder `"Ask HYPERION anything about your video..."` |
| `ui/widgets/workspace_stubs.py` | Legacy stub empty text `"AI Video Editor Studio\nNo Project Loaded"` | Update to `"HYPERION\nNo Project Loaded"` |
| `core/ai_assistant.py` | System prompt `"inside AI Video Editor Studio"` | Update prompt identity to `"inside HYPERION (AI Video Editor)"` |
| `ui/dialogs/settings_dialog.py` | `"Studio Settings & Hardware Preferences"` | Update title to `"HYPERION — Settings & Hardware Preferences"` |
| `ui/dialogs/project_manager_dialog.py` | `"Project Manager, Relinking & Recovery"` | Prefix `"HYPERION — ..."` consistently |
| `ui/dialogs/export_dialog.py` | `"Export Video — {project}"` | Keep concise (`"HYPERION Export — {project}"`) |
| `packaging/installer_hyperion.iss` (new) | Frozen `packaging/installer.iss` stays untouched for `v1.0.0-rc1` manifest | Create future-build Inno Setup template branded `HYPERION` while preserving `AppId` & `%LOCALAPPDATA%\AI Video Editor\` |

### Internal Paths & Identifiers Intentionally Preserved
- `config/runtime_paths.py`: `APP_DIR_NAME = "AI Video Editor"` (`%LOCALAPPDATA%\AI Video Editor\`) — **preserved** so existing user projects, settings, autosaves, logs, caches, and Whisper models never vanish.
- `packaging/installer.iss` & `release/*` — **preserved bit-for-bit** (`RELEASE_MANIFEST.json` SHA-256).
- `tests/test_phase14c_installer.py` — untouched (tests frozen `v1.0.0-rc1` installer).

---

## 2. AI Assistant / PromptBar Capability Audit

| Capability | Existing State | Honest Upgrade 3 Design |
| :--- | :--- | :--- |
| Prompt input | Single-line `QLineEdit` (`self.prompt_input`) | Replace with native PySide6 **`HyperionPromptBar`** (`QPlainTextEdit` multiline auto-grow up to 5 rows, `Enter` sends, `Shift+Enter` newline, IME-safe). Keep `.prompt_input` / `.send_btn` / `.cancel_btn` compatibility aliases for existing tests! |
| Configured models | `settings.gemini_model = "gemini-3.5-flash-lite"`, `gemini_fallback_models = ["gemini-3.1-flash-lite", "gemini-4-hydrogen", "gemini-3.6-flash"]`, plus deterministic offline planner | Expose **only** real entries: `offline_planner` (`Local • Safe`) + the 4 configured Gemini models (showing `"Opt-in Off"` tag when `gemini_allow_api=False`, never enabling billing or inventing `Nova 3` / `Nova Mini`!). Pass `model_override` through `AIPlanWorker` → `plan_ai_edits()`. |
| Effort / thinking | Installed `google-genai` Interactions SDK supports `generation_config["thinking_level"]`: `Literal['minimal', 'low', 'medium', 'high', 'xhigh']`. Official docs verify:<br>• `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-3.6-flash`: `minimal`, `low`, `medium`, `high`<br>• `gemini-4-hydrogen`: `low`, `medium`, `high`, `xhigh`<br>• `offline_planner`: unsupported | Native `HyperionEffortSelector` popup slider showing **exact** supported levels per model; disabled honestly with tooltip when `offline_planner` is selected. Real `thinking_level` passed in `generation_config` when live Gemini API is called! |
| File attachments | Existing `include_frame_context` checkbox (<=426px clip keyframe) | Native `+` `HyperionSourceMenu` with **Files & Images** picker (`.png`, `.jpg`, `.jpeg`, `.webp`, `.txt`, `.md`, `.srt`, `.ass`, `.json`, `.csv`), removable truncated chips, duplicate/existence/format guard. **Separate from Media Bin import!** Image/text attachments summarized safely into context (text capped; low-res image resize <=480px); never sends raw full videos. |
| Web search | **NO backend exists** in `core/` or `config/` | Show **disabled** menu row (`"Web search — Not configured in local build"`); never fake results or add paid APIs. |
| Slash commands | None in UI; backend supports whitelisted ops in `core/ai_assistant.py` | Implement real, backend-backed slash menu: `/explain`, `/summarize`, `/pauses`, `/captions`, `/grade`, `/help` (arrow nav, Enter/Tab select, Esc close). Zero decorative commands. |
| Voice dictation | `PySide6.QtMultimedia.QAudioSource` + `QMediaDevices.audioInputs()` available; local `models--Systran--faster-whisper-base` cached | Implement lightweight real `VoiceDictationController` (16kHz mono PCM16 temp WAV → cached `faster-whisper` CPU INT8 worker) **only** if mic & local Whisper cache exist; never auto-download models; real listening equalizer, stop/cancel, error handling. |
| Send / Busy / Stop / Error | `AIPlanWorker` uses `threading.Event` cooperative cancel + `QThreadPool` | Native `HyperionSendControl` morphs Send arrow (`↑`) ↔ Stop square (`■`) in `#F45745` when armed/busy (zero idle particle loop; optional subtle spark burst ONLY when typing at top supported thinking level). Preserves prompt text on error; discards late canceled responses via `request_id` + `threading.Event`. |
| Safety / Approval | `gemini_allow_api=False` default, daily quota cap, whitelisted actions, Proposal Card approve/reject/revise | **100% preserved** untouched. |

---

## 3. Timeline & Video-Preview Scrubbing Audit (`WakeSlider`)

| Widget / File | Purpose | Replace with `HyperionWakeSlider`? |
| :--- | :--- | :--- |
| `ProgramMonitorPanel.scrub_slider` (`ui/widgets/program_monitor.py`) | Primary video-preview / sequence seek scrubber (`0..1000` coarse int range) | **YES — Upgrade** to `HyperionWakeSlider` (32 bars, Coral `#F45745` active, Cyprus `#004643` derived inactive, Sand Dune `#F0EDE5` text), mapped directly to **frame-accurate** `0 .. total_frames` using real `self._fps` (`24/25/30/50/60` fps, zero off-by-one drift!). Throttle preview seeks while dragging; exact frame seek on release! |
| `TimelineRulerWidget` (`ui/widgets/timeline_editor.py`) | Main timeline playhead ruler & scrub surface (markers + ticks + playhead triangle) | **YES — Visual Wake Integration** preserving 100% of ticks, markers, click-to-seek, drag-to-scrub, snapping, zoom & scroll! Render a subtle compact WakeSlider-inspired 32+ bar wake response strip along the lower ruler edge reacting to live scrub velocity (zero perpetual timer when idle!). |
| `ProgramMonitorPanel.volume_slider` | Audio volume control | **NO** (per restriction #12) |
| `TimelineEditorPanel.zoom_slider` | Timeline horizontal zoom | **NO** (per restriction #12) |
| `InspectorPanel._SliderSpinRow` | Opacity, color, transform, effect sliders | **NO** (per restriction #12) |

---

## 4. Risks & Safeguards
1. **Backward compatibility with `test_phase13*.py` & `test_ui_*.py`**: Keep `ai_panel.prompt_input`, `ai_panel.send_btn`, `ai_panel.cancel_btn`, `monitor_panel.scrub_slider` (supporting `.minimum()`, `.maximum()`, `.value()`, `.setValue()`, `.blockSignals()`, `.isSliderDown()`!), and `ai_panel.category_combo` intact via clean API parity.
2. **Thread safety / no unsafe `QThread.terminate()`**: All AI and dictation cancellations use cooperative `threading.Event` and discard stale `request_id` emissions.
3. **Idle CPU = 0%**: `HyperionWakeSlider` and `HyperionSendControl` / spark painter stop timers immediately once settled or hidden; honor `is_reduced_motion_enabled()`.
4. **Frozen `v1.0.0-rc1` artifacts**: `RELEASE_MANIFEST.json` SHA-256 verified before and after.

---

## 5. Phase B Baseline Summary (Observed Before Edits)
- Baseline screenshot saved: `scratch/ui_upgrade3_baseline/baseline_1366x768.png`
- Current title: `sample_30s_ad [16:9 | 1080p] — AI Video Editor Studio`
- Current `QApplication.applicationName()`: `python`
- Current `monitor_panel.scrub_slider`: `QSlider(0, 1000)`
- Current `ai_panel.prompt_input`: `QLineEdit`
- Prior UI Upgrade 2 regression state (verified right before Upgrade 3): `test_ui_precision` `5/5`, `test_ui_overhaul` `9/9`, `13A` `7/7`, `13B` `7/7`, `13C` `6/6`, `13D` `7/7`, `13E` `6/6`, `13F` `10/10`, `13G` `8/8`, `14A` `9/9` (all `EXIT 0`).
