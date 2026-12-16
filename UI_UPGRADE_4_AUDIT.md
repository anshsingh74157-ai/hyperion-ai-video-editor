# HYPERION — UI Upgrade 4 Audit Report (`PHASE 1`)

**Date:** 2026-12-15  
**Root:** `D:\AI_VIDEO_EDITOR\`  
**Hardware:** AMD Ryzen 5 5600H • 16 GB RAM • NVIDIA RTX 3050 4 GB VRAM • Windows 11  
**Environment:** Python `3.12.10` • `PySide6 6.12.1` • Zero extra packages (`psutil` absent; Win64 `ctypes` `GetProcessMemoryInfo` used with `restype = HANDLE`).  
**Note on `@[plugin:firebase]`:** Not needed or invoked for this local native PySide6 UI engineering upgrade.

---

## 1. Measured Baseline Performance (`sample_30s_ad_timeline.json`)

| Metric | Measured Baseline | Notes |
| :--- | :---: | :--- |
| **Window Startup (`show()`)** | `574.7 ms` | Cold app + `StudioMainWindow` + theme + `1366×768` |
| **Open Project (`sample_30s_ad`)** | `588.9 ms` | Loads JSON, media bin, timeline scene, Inspector sync |
| **Process RSS (Start / Show / Project / Close / Peak)** | `80.1 / 148.3 / 152.1 / 152.3 / 152.3 MB` | Flat across close; `~0.9%` of 16 GB RAM |
| **Idle CPU (`1000 ms` settled window)** | `0.0 ms` | Zero active animation timers |
| **Active Idle Timers** | `2` | `QStatusBar` (`5000ms`), `StudioMainWindow` autosave (`60000ms`) |
| **Total Timers / Widgets** | `32 timers / 719 widgets` | Breakdown: Inspector `417`, Timeline `69`, AI `47`, Media `36`, Queue `31`, Monitor `23`, Effects `15` |
| **Timeline Zoom (40 slider ticks)** | `253.4 ms` (`6.3 ms/tick`) | Already using `_rescale_horizontal_only` |
| **Monitor WakeSlider Seek (30 seeks)** | `72.4 ms` (`2.4 ms/seek`) | Fast, frame-accurate |
| **Timeline Ruler Scrub (30 seeks)** | **`754.1 ms` (`25.1 ms/seek`)** | **BOTTLENECK**: synchronous `Path.resolve()`/`exists()` loops + unthrottled cross-clip `QMediaPlayer.setSource()` probes |
| **Media Search (30 keystrokes)** | `88.2 ms` (`2.9 ms/key`) | Debounced (120 ms) |
| **Live Window Resize (20 steps)** | **`1397.9 ms` (`69.9 ms/step`)** | **BOTTLENECK**: `resizeEvent()` ran `findChildren(QWidget)` + `childAt()` synchronously on every resize event |
| **Timeline Split + Undo (10 cycles)** | **`1453.8 ms` (`145.4 ms/cycle`)** | **BOTTLENECK**: `TrackHeadersColumn.rebuild()` tore down & recreated all track widgets via `deleteLater()` on every clip edit, queuing hundreds of dead `QWidget`s |

*Measured values above were captured directly on the development machine via Python (`perf_counter`, `process_time`, Win64 `GetProcessMemoryInfo`); no estimates.*

---

## 2. Structural & Code Audit Findings

1. **High-Impact / Low-Risk Optimizations (Selected for Implementation)**
   - **`main_window.py` (`resizeEvent`)**: Cache ghost `QTabBar` refs and switch `findChildren(QWidget)` → `findChildren(QTabBar)` only during layout reset / `showEvent()`.
   - **`program_monitor.py` (`preview_sequence_scrub`)**: Cache resolved `source_path -> proxy_path` map, deduplicate identical `(src, ms)` seeks, debounce cross-clip `QMediaPlayer.setSource()` (~55 ms single-shot timer) while keeping timecode & WakeSlider instant, and clear cached frame/map on `set_project(None)`.
   - **`timeline_editor.py` (`TrackHeadersColumn.rebuild` & caches)**: Skip track-header widget teardown/recreation when the track spec fingerprint is unchanged; clear `_strip_cache` & `_wave_cache` when `project is None`; stop ruler wake timer cleanly on close/clear.
   - **`ui/theme.py` + `hyperion_prompt_bar.py`**: Move 9 inline `setStyleSheet()` calls into centralized `STUDIO_QSS` using object names & dynamic properties (`effortMax`, `dictState`) + shared `set_dynamic_prop()` helper (prevents redundant Qt polish/restyle passes).
   - **Dead Code (`ui/widgets/workspace_stubs.py`)**: 35.3 KB file contains 8 classes; repo-wide search confirmed ONLY `EffectsBrowserPanel` is imported/used (`ui/widgets/__init__.py` → `main_window.py`). Remove the 7 confirmed-dead Phase 13A stubs while preserving `EffectsBrowserPanel`.
   - **Inline Hot-Path Imports**: Hoist `math`, `time`, `QSize`, `QTimer`, `QKeySequence`, `QUrl`, `Path`, `base64` out of methods/`paintEvent` loops in `timeline_editor.py`, `program_monitor.py`, `warm_tooltip.py`, `settings_dialog.py`, `media_library.py`, `app_state.py` (keep `voice_dictation.py` lazy `transcribe_audio` import for fast startup).
   - **Effort Popup Micro-Polish**: Nudge `pad_x` from `18 → 20` inside `_PromptMenuPopup.open_effort/paintEvent` so the rightmost dot clears the rounded endcap cleanly.

2. **Intentionally Skipped (Risk Trade-Off)**
   - **Lazy-instantiating `InspectorPanel` tabs (417 widgets)**: Existing automated tests (`13D`, `13E`) read widget attributes across multiple tabs directly without switching tabs first; converting to lazy builders carries high regression risk for only ~4 ms startup gain and negligible RAM on a 16 GB machine.
   - **Core FFmpeg / Export / AI engine modules**: Already verified clean and fast; untouched per strict rules.
