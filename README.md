<div align="center">

<img src="docs/screenshots/hyperion_icon.png" alt="HYPERION Icon" width="96" />

# HYPERION — AI Video Editor

**An AI-powered desktop video editor built with Python, PySide6, FFmpeg, and Gemini AI.**

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![PySide6 6.12](https://img.shields.io/badge/PySide6-6.12.1-41CD52?logo=qt&logoColor=white)
![FFmpeg External](https://img.shields.io/badge/FFmpeg-External%20Config-007808?logo=ffmpeg&logoColor=white)
![Platform Windows 11](https://img.shields.io/badge/Platform-Windows%2011%20x64-0078D6?logo=windows&logoColor=white)
![Status v1.0.0-rc1](https://img.shields.io/badge/Status-v1.0.0--rc1%20(Private)-F45745)
![CI](https://github.com/anshsingh74157-ai/hyperion-ai-video-editor/actions/workflows/ci.yml/badge.svg)

</div>

---

HYPERION is a native Windows desktop non-linear video editor (NLE) and non-destructive video production engine. It combines a dark, responsive **PySide6 / Qt Widgets** editing workspace—Media Pool, Program Monitor, multitrack timeline, Effects & Color Inspector, Render Queue, and AI Director—with a streaming **FFmpeg / NVENC** processing backend, local **Faster-Whisper** transcription, an offline category-aware planner, and strictly opt-in **Gemini AI** multimodal assistance.

> **Project Status Notice:** This repository contains source code for **Version 1.0.0** (internal release candidate `v1.0.0-rc1` plus subsequent HYPERION UI/core upgrades). It is **not** declared unrestricted public-release ready: separate clean-Windows VM testing remains `NOT VERIFIED` ([`PHASE14D_VALIDATION_REPORT.md`](PHASE14D_VALIDATION_REPORT.md)), packaged binaries are unsigned (`NotSigned`), and GPLv3 FFmpeg binaries are intentionally kept external ([`FFMPEG_DISTRIBUTION_DECISION.md`](FFMPEG_DISTRIBUTION_DECISION.md)).

---

## Screenshots

Genuine captures from the current native PySide6 desktop build (zero private footage included):

| Timeline Drag-and-Drop (Valid Track) | Timeline Drag-and-Drop (Invalid Track) |
| :---: | :---: |
| ![Valid drag-and-drop preview](docs/screenshots/timeline_drag_valid.png) | ![Invalid track drop rejection](docs/screenshots/timeline_drag_invalid.png) |

| Scrollable Settings (Top) | Scrollable Settings (External FFmpeg) |
| :---: | :---: |
| ![Settings dialog top](docs/screenshots/settings_top.png) | ![Settings dialog bottom](docs/screenshots/settings_bottom.png) |

| HYPERION AI Instructor Bar | Effort Slider Popup |
| :---: | :---: |
| ![HYPERION PromptBar](docs/screenshots/prompt_bar.png) | ![Reasoning effort popup](docs/screenshots/effort_slider.png) |

See [`docs/screenshots/README.md`](docs/screenshots/README.md) for guidelines on capturing an additional full-workspace demo shot using public/royalty-free footage.

---

## Key Features (Implemented)

- **Native Desktop Studio (`app.py`, `ui/`)**
  - Dark-studio PySide6 workspace inspired by professional NLE ergonomics (`#000000` canvas, `#F45745` Coral CTA, `#F0EDE5` Sand Dune text, `#004643` Cyprus accents — [`UI_DESIGN_SYSTEM.md`](UI_DESIGN_SYSTEM.md)).
  - Movable, closable, floatable docks (`Media Bin`, `Effects`, `Inspector`, `HYPERION AI`, `Timeline`, `Render Queue`) with persistent window/dock layouts and custom native widgets (`BranchedMenu`, `JellyRadio`, `LatticeLoader`, `WarmTooltipManager`, `StatefulButton`, `GlideSelect`, `HyperionPromptBar`, `HyperionWakeSlider`).
- **Media Pool & Playback (`ui/widgets/media_library.py`, `ui/widgets/program_monitor.py`)**
  - Async drag-and-drop / multi-file import, FFprobe metadata extraction, thumbnails, waveform strips, folders, search/filter/sort, List & Grid views, and duplicate detection.
  - Real `QMediaPlayer` + `QAudioOutput` + `QVideoSink` playback with `16:9` / `9:16` aspect preservation, frame-accurate `HyperionWakeSlider` scrubbing, safe-area guides, fullscreen preview, and async `360p`/`480p`/`720p` proxy switching.
- **Interactive Multitrack Timeline (`ui/timeline/timeline_model.py`, `ui/widgets/timeline_editor.py`)**
  - Independent tracks (`V1`, `V2`, `T1`, `A1`, `A2` + custom tracks) with add/remove/rename/enable/lock/mute/solo controls.
  - Native **Media Pool → Timeline drag-and-drop** (`DragOnly`/`CopyAction`, studio drag badge, Cyprus/Coral lane highlights, dashed ghost duration preview, insertion line, horizontal auto-scroll, strict track validation, atomic `add_assets_batch()` placement).
  - Clip body move vs. dynamic edge trim, playhead split, delete/ripple-delete, magnetic snapping, copy/paste/duplicate, async filmstrips & 120-bin RMS waveforms, and full `QUndoStack` undo/redo (`Ctrl+Z`, `Ctrl+Shift+Z`, `Ctrl+Y`).
- **Effects, Color, Audio, Subtitles & Keyframes (`ui/widgets/inspector_panel.py`, `core/`)**
  - Transform, crop, flip, speed/slow-motion, speed ramps, dynamic zoom, and piecewise-linear keyframes.
  - 6 color grading presets, exposure/contrast/saturation/gamma/WB controls, `.cube`/`.3dl` LUT import, Before/After preview, and non-destructive reorderable Effect Stack (`Gaussian Blur`, `Sharpen`, `Denoise`, `Stabilize`, `Film Grain`, `Vignette`, Fades).
  - Multi-track layered audio mixing, NumPy beat detection, SFX generation/placement, sidechain ducking, fades, EBU R128 loudness normalization (`-14.0 LUFS`), and brickwall limiting.
  - SRT/ASS subtitle styling (`16:9`/`9:16` safe zones, animated captions, automatic word-wrap).
- **AI Director & Safety-First Gemini Copilot (`core/ai_assistant.py`, `core/visual_analyzer.py`, `ui/widgets/ai_assistant_panel.py`)**
  - Explicit workflow statuses (`Ready`, `Offline mode`, `Analyzing`, `Generating suggestions`, `Waiting for approval`, `Completed`, `Error`), one-click **`Suggest`** analysis, slash commands (`/explain`, `/summarize`, `/pauses`, `/captions`, `/grade`, `/help`), and optional local cached-Whisper voice dictation.
  - Strictly whitelisted structured actions (`SUPPORTED_AI_OPERATIONS`) — never executes arbitrary Python, shell, or FFmpeg commands.
  - Deterministic offline planner active by default (`gemini_allow_api=False`), daily call cap (`20/day`), token cap, SHA-256 query caching, bounded HTTP 429/503 model failover, isolated preview rendering, and Approve/Reject/Revise approval gates.
- **Autonomous Production & Export Engine (`core/creative_engine.py`, `core/export_manager.py`, `ui/dialogs/export_dialog.py`, `ui/widgets/render_queue_panel.py`)**
  - Approval-gated `720p`/`1080p`/`4K`/Custom exports (`16:9`/`9:16`), H.264/H.265 with NVIDIA NVENC + automatic `libx264`/`libx265` CPU fallback, and anti-upscale validation.
  - Sequential background Render Queue with `.partial` atomic writes, safe cancel, retry, progress/ETA, and post-export QC auditing (decodability, resolution, duration, black frames, A/V sync, loudness).
  - Autosave snapshots, crash/interrupted-queue recovery, missing-media relinker, and portable project `.zip` packaging.
- **Scrollable Settings & Path Hardening (`ui/dialogs/settings_dialog.py`, `config/runtime_paths.py`)**
  - Vertically scrollable `QScrollArea` settings dialog (`Reset Defaults`, `Apply`, `Cancel`, `Save`) with wheel-safe spinboxes and live FFmpeg/Gemini status indicators.
  - Packaged builds keep read-only resources separate from writable `%LOCALAPPDATA%\AI Video Editor\`.

### Partially Implemented / Not Yet Verified
- **Live Web Search in AI PromptBar:** intentionally disabled and labeled `Unavailable` (not configured in local build).
- **Separate Clean Windows VM Validation:** `BLOCKED / NOT VERIFIED` (`PHASE14D_VALIDATION_REPORT.md`).
- **Live Gemini API Calls in Automated CI/Tests:** verified via mocked `client_factory` (`gemini_allow_api=False` default enforced).
- **Interactive Windows OLE Mouse-Drag Smoke Check:** synthetic Qt drag/drop events passed automatically; manual pointer feel should be verified interactively when running `main.py gui`.
- **Portable `.exe` PE Version Metadata & Authenticode Signing:** current RC1 executables are `NotSigned`.

---

## Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Language & Config** | Python `3.12`, `pydantic`, `python-dotenv`, `tqdm` |
| **Desktop UI & Media** | `PySide6` (`Qt Widgets`, `Qt Multimedia`, `QVideoSink`, `QAudioSource`, `QUndoStack`) |
| **Video / Audio Engine** | External `FFmpeg` / `FFprobe`, optional NVIDIA `NVENC` (`h264_nvenc` / `hevc_nvenc`), `numpy`, `av` (PyAV) |
| **Speech Intelligence** | `faster-whisper`, `ctranslate2`, `onnxruntime` (CPU `int8` default; no silent model downloads) |
| **Optional Cloud AI** | `google-genai` SDK (`gemini-3.5-flash-lite` + configured fallback chain; disabled by default) |
| **Packaging (Windows)** | `Nuitka` / `pyside6-deploy`, Inno Setup `6` (`packaging/installer.iss`, `packaging/installer_hyperion.iss`) |

---

## Architecture

```mermaid
flowchart TB
    subgraph UI["PySide6 Desktop UI (ui/)"]
        MW["StudioMainWindow\n(ui/main_window.py)"]
        MB["MediaLibraryPanel"]
        PM["ProgramMonitorPanel\n(Qt Multimedia + WakeSlider)"]
        TL["TimelineEditorPanel\n(QGraphicsScene + Drag/Drop)"]
        IN["InspectorPanel\n(Transform, Color, FX, Audio, Text, Keys)"]
        AI["GeminiAssistantPanel\n(HyperionPromptBar + AI Director)"]
        RQ["RenderQueuePanel\n& Settings / Export Dialogs"]
    end

    subgraph State["State & Workers"]
        SC["StudioController\n(ui/app_state.py)"]
        TM["TimelineModel + QUndoStack\n(ui/timeline/timeline_model.py)"]
        WK["QThreadPool Workers\n(ui/workers/*.py)"]
    end

    subgraph Core["Non-Destructive Production Engine (core/)"]
        CT["CreativeProject JSON\n(creative_timeline.py)"]
        AIA["AI Action Engine\n(ai_assistant.py + visual_analyzer.py)"]
        FX["Creative Engine\n(color, compositor, motion_graphics,\ntransitions_pacing, sound_design, subtitle_styler)"]
        SP["Speech & Ingestion\n(transcriber, silence_detector, media_ingestion)"]
        EX["Export & QC\n(export_manager, project_manager, creative_qc)"]
        FF["FFmpegRunner\n(ffmpeg_runner.py + runtime_paths.py)"]
    end

    MW --> MB & PM & TL & IN & AI & RQ
    MB & TL --> TM
    TM --> CT
    SC --> CT
    AI --> WK --> AIA
    MB & TL & IN & RQ --> WK
    WK --> FX & SP & EX
    FX & SP & EX --> FF
```

---

## Repository Structure

```text
hyperion-ai-video-editor/
├── app.py                        # Desktop GUI entry point (auto-venv in dev; direct in packaged builds)
├── main.py                       # Unified CLI & GUI launcher (`env-check`, `gui`, pipeline commands)
├── requirements.txt              # Runtime dependencies
├── pysidedeploy.spec             # Qt/Nuitka standalone deployment spec
├── .env.example                  # Safe environment variable template (no real secrets)
├── config/                       # Branding, runtime path separation, settings & env diagnostics
├── core/                         # Video engine, AI Director, color/FX, audio, subtitles, export & QC
├── ui/                           # PySide6 main window, theme, custom components, dialogs, timeline & workers
├── tests/                        # Automated unit, integration, UI & packaging test suites
├── packaging/                    # Icon, asset whitelist, Nuitka/Inno Setup build scripts & NOTICE.txt
├── assets/                       # Canonical starter SFX & LUT (test duplicates excluded via .gitignore)
├── music/                        # Royalty-free starter 120 BPM backing track
├── docs/screenshots/             # Genuine UI screenshots (zero private footage)
└── .github/                      # CI workflow, PR template & issue templates
```

Excluded from Git by [`.gitignore`](.gitignore): `.env`, secrets/credentials, `.venv/`, `.build_venv/`, `release/`, `input/`, `output/`, `previews/`, `logs/`, `cache/`, `autosaves/`, `settings/`, `models/`, `tests/sample_media/`, duplicate SFX, test LUTs, test BGM, and any GPLv3 `ffmpeg.exe` / `ffprobe.exe` binaries.

---

## Installation (Windows 11, From Source)

### Prerequisites
- **Windows 11 (64-bit)** *(Windows 10 64-bit assumed compatible via toolchain; not independently tested)*
- **Python `3.12`** (64-bit)
- **External FFmpeg & FFprobe** installed locally (e.g. `C:\ffmpeg\bin\`) and added to `PATH` or configured later in **File → Settings**.

### Setup & Launch (PowerShell)

```powershell
# 1. Clone the repository
git clone https://github.com/anshsingh74157-ai/hyperion-ai-video-editor.git
cd hyperion-ai-video-editor

# 2. Create and activate an isolated Python 3.12 virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. Install dependencies
python -m pip install --upgrade pip
pip install -r requirements.txt

# 4. (Optional) Copy environment template if you plan to opt in to Gemini API later
Copy-Item .env.example .env

# 5. Verify environment, packages, FFmpeg & NVENC detection
.\.venv\Scripts\python.exe main.py env-check

# 6. Launch the HYPERION desktop application
.\.venv\Scripts\python.exe main.py gui
```

---

## AI Configuration & Privacy Defaults

- **Offline-first by default:** `gemini_allow_api=False` in [`config/settings.py`](config/settings.py) and Studio Settings. No network call leaves your machine unless you explicitly opt in.
- **API keys stay local:** Store `GEMINI_API_KEY` inside your local `.env` (or `%LOCALAPPDATA%\AI Video Editor\.env` for packaged builds). `.env` is ignored by Git and keys are never logged or embedded in builds.
- **Bounded usage:** Configurable daily quota (`20` calls/day default), token caps, SHA-256 response caching, bounded HTTP 429/503 model failover, and deterministic offline fallback.
- **Local Whisper models:** Faster-Whisper runs on CPU `int8` by default and never silently downloads large weights without user action.

---

## Building Windows Standalone Artifacts

Standalone build scripts live under [`packaging/`](packaging/) and are documented in [`BUILD_GUIDE.md`](BUILD_GUIDE.md) and [`INSTALLATION_GUIDE.md`](INSTALLATION_GUIDE.md):

- **Portable standalone folder** (Nuitka / `pyside6-deploy` in isolated `.build_venv`, **no** GPLv3 FFmpeg binaries bundled):
  ```powershell
  python packaging/build_portable.py
  ```
- **Inno Setup 6 installer**:
  - Frozen RC1 template: `packaging/installer.iss`
  - Next HYPERION-branded template: `packaging/installer_hyperion.iss`
  - Builder helper: `packaging/build_installer.py`

> **Note:** Separate clean-Windows VM testing has not been performed yet. Review [`FFMPEG_DISTRIBUTION_DECISION.md`](FFMPEG_DISTRIBUTION_DECISION.md) and [`RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md) before distributing binaries.

---

## Testing

```powershell
# Environment verification
.\.venv\Scripts\python.exe main.py env-check

# Core & UI verification suites (require local media/FFmpeg for media tests)
.\.venv\Scripts\python.exe tests/test_core_modules.py
.\.venv\Scripts\python.exe tests/test_core_functionality_fixes.py
.\.venv\Scripts\python.exe tests/test_ui_upgrade4_perf.py
.\.venv\Scripts\python.exe tests/test_ui_precision.py
.\.venv\Scripts\python.exe tests/test_ui_overhaul.py
.\.venv\Scripts\python.exe tests/test_phase13a_foundation.py
.\.venv\Scripts\python.exe tests/test_phase13b_media.py
.\.venv\Scripts\python.exe tests/test_phase13c_timeline.py
.\.venv\Scripts\python.exe tests/test_phase13d_inspector.py
.\.venv\Scripts\python.exe tests/test_phase13e_ai_assistant.py
.\.venv\Scripts\python.exe tests/test_phase14a_packaging_readiness.py
```

Additional hardware/fixture-dependent suites (`tests/test_phase8_modules.py`–`test_phase12_modules.py`, `test_phase13f_export.py`, `test_phase13g_ui.py`, `test_ui_upgrade3.py`, `test_phase14b_portable.py`, `test_phase14c_installer.py`) are detailed in [`CORE_FUNCTIONALITY_FIX_REPORT.md`](CORE_FUNCTIONALITY_FIX_REPORT.md) and [`UI_UPGRADE_4_REPORT.md`](UI_UPGRADE_4_REPORT.md).

**CI Workflow:** [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs Windows syntax compilation (`compileall`), core imports, and non-GPU/non-API unit assertions on every push and pull request to `main` (without requiring API keys, GPUs, or local footage).

---

## Known Limitations

1. **External FFmpeg required** for media import, proxy generation, waveform extraction, and rendering (GPLv3 FFmpeg binaries intentionally excluded).
2. **Unsigned RC1 binaries** trigger Windows SmartScreen warnings until signed with a valid code-signing certificate.
3. **Clean-Windows validation (`NOT VERIFIED`)**: packaged builds have been tested on the development host with scrubbed `PATH`, not on a separate clean Windows VM/PC (`PHASE14D_VALIDATION_REPORT.md`).
4. **Fixture state note for `sample_30s_ad_timeline.json`**: the local project file is gitignored; `test_ui_upgrade3.py`, `test_phase13f_export.py` (test 9), and `test_phase13g_ui.py` (test 5) require a populated 5-clip project fixture.
5. **Hardware-specific paths**: NVIDIA NVENC and CUDA Whisper acceleration require compatible drivers/libraries; CPU fallback (`libx264`/`libx265`, Whisper CPU `int8`) is supported.

---

## Roadmap

- [x] **Phases 1–12:** Core engine, speech/silence/audio, Gemini vision + offline fallback, motion graphics, transitions, compositing, color/LUT, sound design & autonomous production
- [x] **Phases 13A–13G:** Native PySide6 desktop editor, playback, multitrack timeline, Inspector, AI copilot, export queue, crash recovery & UI optimization
- [x] **Phases 14A–14C:** Path hardening, portable Nuitka build & Inno Setup installer (dev-host tested)
- [x] **HYPERION UI Upgrades 1–4 & Core Functionality Fixes:** Brand overhaul, precision alignment, `HyperionPromptBar`, `HyperionWakeSlider`, perf/cleanup, AI Director activation, scrollable Settings & drag-and-drop timeline
- [ ] **Phase 14D:** Clean separate Windows VM / PC validation (`BLOCKED / NOT VERIFIED`)
- [ ] **Phase 15B:** HYPERION-branded standalone rebuild (`packaging/installer_hyperion.iss`) with embedded PE version metadata
- [ ] **Public Release Prep:** License selection, Authenticode code signing, and final FFmpeg distribution compliance review

---

## Documentation Index

- **Setup & Release:** [`INSTALLATION_GUIDE.md`](INSTALLATION_GUIDE.md) • [`BUILD_GUIDE.md`](BUILD_GUIDE.md) • [`RELEASE_NOTES.md`](RELEASE_NOTES.md) • [`RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md) • [`FFMPEG_DISTRIBUTION_DECISION.md`](FFMPEG_DISTRIBUTION_DECISION.md) • [`PHASE14D_VALIDATION_REPORT.md`](PHASE14D_VALIDATION_REPORT.md)
- **Design & Engineering:** [`UI_DESIGN_SYSTEM.md`](UI_DESIGN_SYSTEM.md) • [`UI_PERFORMANCE_REPORT.md`](UI_PERFORMANCE_REPORT.md) • [`UI_CLEANUP_REPORT.md`](UI_CLEANUP_REPORT.md) • [`UI_UPGRADE_3_REPORT.md`](UI_UPGRADE_3_REPORT.md) • [`UI_UPGRADE_4_REPORT.md`](UI_UPGRADE_4_REPORT.md) • [`CORE_FUNCTIONALITY_AUDIT.md`](CORE_FUNCTIONALITY_AUDIT.md) • [`CORE_FUNCTIONALITY_FIX_REPORT.md`](CORE_FUNCTIONALITY_FIX_REPORT.md)
- **Governance:** [`CONTRIBUTING.md`](CONTRIBUTING.md) • [`SECURITY.md`](SECURITY.md) • [`CHANGELOG.md`](CHANGELOG.md)

---

## Contributing & Support

Contributions and bug reports are welcome once repository access is granted. Please review [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`SECURITY.md`](SECURITY.md) before opening a pull request or issue.

---

## License & Ownership

No open-source license file has been assigned to this repository yet. Licensing selection remains pending the repository owner's authorization. Until a `LICENSE` file is added, all rights remain reserved. Third-party runtime library notices are recorded in [`packaging/NOTICE.txt`](packaging/NOTICE.txt).
