# HYPERION — UI Cleanup Report (`UI_CLEANUP_REPORT.md`)

**Date:** 2026-12-15  
**Scope:** Confirmed dead-code removal, inline QSS consolidation, unused import cleanup, and hot-path import hoisting — strictly limited to UI files without modifying any core editing, FFmpeg, export, AI, or frozen `v1.0.0-rc1` release code.

---

## 1. Confirmed Dead Code Removed

| File | Removed | Before → After | Verification |
| :--- | :--- | :---: | :--- |
| [`ui/widgets/workspace_stubs.py`](ui/widgets/workspace_stubs.py) | 7 unused Phase 13A placeholder stub classes (repo-wide search confirmed zero imports outside `EffectsBrowserPanel`) | `35.3 KB → 3.58 KB` (`-89.9%`) | `EffectsBrowserPanel` preserved intact and imported via `ui/widgets/__init__.py` → `main_window.py`; verified in `test_ui_upgrade4_perf.py::test_dead_workspace_stubs_removed` |

---

## 2. Inline Stylesheets Consolidated into `STUDIO_QSS`

All **9** runtime `setStyleSheet()` calls inside [`ui/components/hyperion_prompt_bar.py`](ui/components/hyperion_prompt_bar.py) were removed and migrated to centralized rules in [`ui/theme.py`](ui/theme.py#L1042-L1101):

| Object Name / Property Selector | Previously | Now |
| :--- | :--- | :--- |
| `QFrame#hyperionPromptBar` | Inline `setStyleSheet()` on init | `STUDIO_QSS` |
| `QPlainTextEdit#promptEdit` | Inline `setStyleSheet()` on init | `STUDIO_QSS` |
| `QWidget#promptChipsWrap` | Inline `setStyleSheet()` on init | `STUDIO_QSS` |
| `QFrame#promptChip`, `QLabel#promptChipLabel`, `QPushButton#promptChipRemove` | 3 inline calls per attachment chip | `STUDIO_QSS` |
| `QPushButton[effortMax="true"]` | Inline QSS string toggle on effort changes | `set_dynamic_prop(btn, "effortMax", ...)` |
| `QPushButton[dictState="listening"]`, `[dictState="transcribing"]` | Inline QSS string toggles on dictation ticks | `set_dynamic_prop(btn, "dictState", ...)` |

Verified by `test_ui_upgrade4_perf.py::test_prompt_bar_centralized_qss`: **zero** `setStyleSheet(` calls remain in `hyperion_prompt_bar.py`, and **zero** widgets in a live `HyperionPromptBar` tree carry inline stylesheet strings.

---

## 3. Unused & Inline Hot-Path Imports Cleaned

| File | Change | Reason |
| :--- | :--- | :--- |
| [`ui/widgets/ai_assistant_panel.py`](ui/widgets/ai_assistant_panel.py) | Removed unused `QLineEdit` import; switched `mode_badge` update to `update_badge()` | Zero dead imports; avoids redundant Qt polish |
| [`ui/widgets/program_monitor.py`](ui/widgets/program_monitor.py) | Hoisted `time`, `QSize`, `QTimer`, `extract_metadata` to module top | Removes repeated per-call lookup on scrub/playback paths |
| [`ui/widgets/timeline_editor.py`](ui/widgets/timeline_editor.py) | Hoisted `math`, `time`, `QSize`, `is_reduced_motion_enabled` to module top | Removes repeated per-paint/per-scrub imports |
| [`ui/widgets/media_library.py`](ui/widgets/media_library.py) | Hoisted `QUrl` out of `mimeData()` | Removes drag-start inline import |
| [`ui/components/warm_tooltip.py`](ui/components/warm_tooltip.py) | Hoisted `QKeySequence` out of `QKeySequenceFormat_portable()` | Removes helper inline import |
| [`ui/app_state.py`](ui/app_state.py) | Hoisted `base64` out of `save_window_layout()` / `load_window_layout_bytes()` | Removes duplicate inline imports |
| [`ui/dialogs/settings_dialog.py`](ui/dialogs/settings_dialog.py) | Removed duplicate inline `get_user_env_file` (already imported at line 21); hoisted `Path` out of `_browse_ffmpeg_exe()` | Eliminates redundant imports |

---

## 4. Intentionally Retained (Zero-Regression Decisions)

- **`EffectsBrowserPanel`** in `ui/widgets/workspace_stubs.py` — actively mounted inside `StudioMainWindow`.
- **Eager `InspectorPanel` tabs (417 widgets)** — existing Phase `13D`/`13E` regression tests inspect widget attributes across tabs directly without switching tabs first; converting to lazy builders would risk breaking tests and external scripts for negligible gain (~4 ms startup) on 16 GB RAM.
- **Lazy `transcribe_audio` import inside `ui/components/voice_dictation.py`** — keeps cold app startup free of `faster_whisper` / `ctranslate2` import overhead until a user invokes microphone dictation.
- **Frozen `v1.0.0-rc1` artifacts & `%LOCALAPPDATA%\AI Video Editor\`** — untouched.
