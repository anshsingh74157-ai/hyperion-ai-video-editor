# HYPERION — AI Instructor Bar (`HyperionPromptBar`) Implementation

**Reference:** `@react-bits/PromptBar-JS-CSS` (visual & interaction reference only — zero React/npm/shadcn/Motion/Hugeicons packages installed).  
**Native Implementation:** [`ui/components/hyperion_prompt_bar.py`](file:///d:/AI_VIDEO_EDITOR/ui/components/hyperion_prompt_bar.py) & [`ui/components/voice_dictation.py`](file:///d:/AI_VIDEO_EDITOR/ui/components/voice_dictation.py)  
**Palette:** Black `#000000` / `#0B0C0B` • Coral `#F45745` • Sand Dune `#F0EDE5` • Cyprus `#004643` (zero purple).

---

## 1. Real Backend Capabilities & Honest Limitations

| Control / Feature | Backend Wiring | Status |
| :--- | :--- | :--- |
| **Multiline Auto-Grow Input** (`_AutoGrowPromptEdit`) | `QPlainTextEdit`, 1–5 visible rows (scrollbar only beyond 5 lines), `Enter` sends, `Shift+Enter` inserts newline, IME `preeditString` respected | **ACTIVE** |
| **`+` Source Menu — Files & Images** | Multi-file picker supporting `.png`, `.jpg`, `.jpeg`, `.webp`, `.txt`, `.md`, `.srt`, `.ass`, `.json`, `.csv` (+ metadata-only for `.mp4/.mov/.wav/.mp3`). Separate from Media Bin import. Removable truncated chips, duplicate/missing/format guard. | **ACTIVE** |
| **`+` Source Menu — Include Keyframe** | Toggles `<=426px` clip frame context synced with `frame_ctx_chk` (never sends full raw video) | **ACTIVE** |
| **`+` Source Menu — Web search** | No web-search backend exists in repo; row shown **disabled** (`"Not configured in local build"`) | **UNAVAILABLE (Honest)** |
| **Model Selector** (`list_configured_ai_models()`) | Exposes ONLY `offline_planner` (`Local • Safe`) + `config/settings.py` Gemini models (`gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-4-hydrogen`, `gemini-3.6-flash`). Zero invented `Nova` models. Live calls stay gated behind `gemini_allow_api=False`. | **ACTIVE** |
| **Effort Selector** (`get_supported_efforts()`) | Maps directly to verified official Interactions API `generation_config["thinking_level"]`:<br>• `offline_planner`: disabled (`No Effort`)<br>• `gemini-3.5-flash-lite` / `gemini-3.1-flash-lite` / `gemini-3.6-flash`: `minimal`, `low`, `medium`, `high`<br>• `gemini-4-hydrogen`: `low`, `medium`, `high`, `xhigh` | **ACTIVE** |
| **Slash Commands Popup** (`/` token) | Gliding Cyprus highlight pill with keyboard nav (`Up/Down/Enter/Tab/Esc`): `/explain`, `/summarize`, `/pauses`, `/captions`, `/grade`, `/help` — all mapped to real backend/local handlers | **ACTIVE** |
| **Voice Dictation** (`VoiceDictationController`) | `PySide6.QtMultimedia.QAudioSource` (16 kHz mono Int16 PCM temp WAV) → cached `faster-whisper-base` CPU INT8 (`allow_model_download=False`). Zero auto-downloads; disabled cleanly if no mic or local cache. | **ACTIVE (Local Only)** |
| **Send ↔ Stop Morph** (`HyperionSendControl`) | Uniform `26×26` coral button (`QVariantAnimation`, 240 ms squash & tilt, honors reduced motion). Up-arrow (`↑`) when armed, Stop square (`■`) when busy; blocks duplicate submissions; emits `stop_requested` → cooperative `threading.Event` cancel + late-result discard via `request_id`. | **ACTIVE** |
| **Error Draft Preservation** | `_on_plan_failed()` restores the user's last prompt text and attachments into the composer for immediate retry. | **ACTIVE** |
| **Sparkle Effect** | Lightweight Coral micro-particles triggered ONLY when typing at top effort on a live Gemini model; timer stops immediately when settled or hidden. | **ACTIVE (Zero Idle CPU)** |

---

## 2. Safety & Approval Preservation
- Default `gemini_allow_api=False` and daily call cap (`20/day`) remain strictly enforced even if a Gemini model is selected in the dropdown.
- All AI edits still go through whitelisted `AIAction` validation and the existing Proposal Card (`Approve & Apply`, `Preview`, `Revise...`, `Reject`) with `QUndoStack` support.
- Attachment contents never enter Media Bin and raw video bytes are never transmitted.
