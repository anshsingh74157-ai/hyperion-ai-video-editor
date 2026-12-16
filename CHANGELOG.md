# Changelog

All notable changes to **HYPERION — AI Video Editor** are documented here.

## [Unreleased — Post-RC1 Source Updates]
### Added
- **HYPERION Branding:** Centralized `config/branding.py` (`PRODUCT_NAME="HYPERION"`) while preserving `%LOCALAPPDATA%\AI Video Editor\` user-data compatibility and adding `packaging/installer_hyperion.iss` for future builds.
- **UI Upgrades 1–4:** Custom native PySide6 components (`BranchedMenu`, `JellyRadio`, `LatticeLoader`, `WarmTooltipManager`, `StatefulButton`, `GlideSelect`, `HyperionPromptBar`, `HyperionWakeSlider`), centralized `STUDIO_QSS` & `set_dynamic_prop()`, precision control tiers, dead stub removal (`workspace_stubs.py`), safe `shiboken6.isValid()` ghost `QTabBar` pruning, proxy-map caching, `55 ms` scrub debouncing, sequence-duration guard, decoder cleanup on close, and zero-churn track headers (`tests/test_ui_upgrade4_perf.py`).
- **Core Functionality Fixes (`CORE_FUNCTIONALITY_FIX_REPORT.md`):**
  - **AI Director:** Explicit lifecycle status badges, one-click `Suggest` action, project-aware offline recommendations, `AIPlanWorker.status` stage signals, full `revise_ai_proposal()` argument/cancellation forwarding, and compact non-overflowing proposal card layout.
  - **Settings:** Vertically scrollable `QScrollArea` (`widgetResizable=True`), pinned header/footer (`Reset Defaults`, `Apply`, `Cancel`, `Save`), unfocused spinbox wheel protection, and live FFmpeg/Gemini status indicators.
  - **Drag-and-Drop Timeline:** `DragOnly`/`CopyAction` studio drag badge in List and Grid views, valid/invalid lane highlights, dashed ghost duration preview, insertion line, horizontal auto-scroll, strict track validation, atomic `add_assets_batch()` placement at exact quantized frames with full source duration, and dynamic short-clip trim margins.
- **Repository & CI:** Hardened `.gitignore`, `.env.example`, GitHub community/security docs, curated `docs/screenshots/`, and Windows GitHub Actions CI workflow (`.github/workflows/ci.yml`).

## [1.0.0-rc1] — Internal Release Candidate
### Highlights
- **Phases 1–12:** Core FFmpeg/NVENC video engine, Faster-Whisper SRT transcription, `silencedetect` EDLs, sidechain music mixing, opt-in Gemini Vision analysis, styled ASS subtitles, vertical highlights, reliability hardening, motion graphics, transitions/pacing, compositing, color grading/`.cube` LUTs, sound design, media ingestion, AI creative director, autonomous editor, creative QC, and export auditing.
- **Phases 13A–13G:** Full PySide6 desktop NLE (Media Bin, Program Monitor, interactive multitrack timeline, Inspector, AI copilot, Export Dialog, Render Queue, Project Manager, crash recovery, portable packaging, and UI optimization).
- **Phases 14A–14C:** Development vs packaged `%LOCALAPPDATA%\AI Video Editor\` path separation, standalone Nuitka portable bundle, and Inno Setup 6 Windows installer (unsigned, external FFmpeg policy).
- See [`RELEASE_NOTES.md`](RELEASE_NOTES.md) and [`RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md) for verified status and release blockers (`Phase 14D` clean-Windows VM validation remains `NOT VERIFIED`).
