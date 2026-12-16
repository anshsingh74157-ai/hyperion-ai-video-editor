# AI Video Editor — Version 1.0.0 Release Candidate (`v1.0.0-rc1`) Release Notes

> **Distribution Status Notice:** This build is a **Version 1.0 Release Candidate** (`v1.0.0-rc1`). It is **NOT** cleared for unrestricted public distribution while separate clean-Windows machine validation remains `NOT VERIFIED` (`PHASE14D_VALIDATION_REPORT.md`), binaries remain unsigned (`NotSigned`), and GPLv3 FFmpeg distribution obligations remain externalized (`FFMPEG_DISTRIBUTION_DECISION.md`).

---

## 1. Version & Build Identity

- **Product Name:** AI Video Editor / AI Video Editor Studio
- **Release Identifier:** Version `1.0.0` (Release Candidate 1)
- **Installer Artifact:** `release\installer\AI Video Editor Setup.exe` (`100.93 MB` / `105,829,338` bytes, PE Version `1.0.0.0`, Inno Setup `6.7.3`)
- **Portable Artifact:** `release\portable\AI Video Editor\AI Video Editor.exe` (`89.50 MB` EXE, `413.96 MB` across `197` standalone files, Python `3.12.10`, PySide6 `6.12.1`, Nuitka `4.1.1`)
- **Digital Signature Status:** `NotSigned` (unsigned self-build)

---

## 2. Feature Summary (Phases 1–14C)

- **PySide6 Dark Studio Desktop Workspace:** Resizable/dockable multi-panel UI (`Media Bin`, `Effects`, `Program Monitor`, `Inspector`, `Gemini AI Assistant`, `Multitrack Timeline`, `Render Queue`), persistent layouts, and vector icon caching (`tests/test_phase13a_foundation.py`, `tests/test_phase13g_ui.py`).
- **Media Library & Real Playback:** Async drag-and-drop import (video, audio, image), FFprobe technical metadata, thumbnails, audio waveform strips, search/filter/sort, Grid/List views, real Qt Multimedia playback (`QMediaPlayer` + `QAudioOutput`), `9:16` / `16:9` aspect preservation, and `360p`/`480p`/`720p` proxy generation.
- **Interactive Multitrack Timeline:** Independent tracks (`V1`, `V2`, `T1`, `A1`, `A2` + custom tracks), drag-and-drop editing, multi-select move, edge trimming, playhead split, delete/ripple-delete, magnetic snapping, lock/mute/solo, copy/paste, full `QUndoStack` undo/redo, RMS waveform & filmstrip painting, and stitched sequence preview playback.
- **Professional Effects & Editing Inspector:** Transform/Crop/Speed controls, `.cube`/`.3dl` LUT import + 6 color presets, Exposure/Contrast/WB/Highlights/Shadows + Before/After comparison, non-destructive Effect Stack (`Gaussian Blur`, `Sharpen`, `Denoise`, `Stabilize`, `Film Grain`, `Vignette`, Fades), audio fades/pan/LUFS normalization, stylized ASS subtitles (`16:9` / `9:16` safe zones), and linear keyframe animation.
- **Speech, Audio & Autonomous Director:** Faster-Whisper speech-to-text (`en`/`hi`/auto-detect, SRT), FFmpeg `silencedetect` editable EDLs, music beat detection & sidechain ducking, open-source SFX synthesis & layered mixing, multi-clip `xfade` transitions & speed ramps, smart B-roll/PiP compositing, and 8-point Creative QC.
- **Opt-In Gemini AI Editing Copilot:** Strict whitelisted structured action engine (`AIAction`), offline category-aware director fallback (`gemini_allow_api=False` default), HTTP 429/503 model failover, SHA-256 query caching, daily quota guard, isolated proposal preview, and Approve/Reject/Revise workflow.
- **Export Queue, Crash Recovery & Packaging Readiness:** `720p`/`1080p`/`4K`/Custom presets, `16:9`/`9:16`, H.264/H.265 with NVENC & CPU fallback, anti-upscale check, atomic sequential render queue with post-export QC auditing, autosave/recovery snapshots, project relinking + portable `.zip` collection, and isolated `%LOCALAPPDATA%\AI Video Editor\` storage that survives upgrades and uninstalls.

---

## 3. System Requirements & Supported Windows Versions

### Tested Hardware & OS (Directly Verified)
- **Operating System:** Windows 11 Home Single Language (64-bit), Version `26H2` (`10.0.26300`, Build `26300.10251`)
- **CPU:** AMD Ryzen 5 5600H (6 cores / 12 threads)
- **RAM:** `16 GB` (`15.34 GB` usable)
- **GPU:** NVIDIA GeForce RTX 3050 Laptop GPU (`4 GB` VRAM) for hardware `h264_nvenc` / `hevc_nvenc`
- **External Dependency:** FFmpeg `full_build` (`2026-11-16-git-d35e13b9e0`, `ffmpeg.exe` + `ffprobe.exe`) configured externally

### Minimum & Assumed Compatibility (Not Independently Tested on Separate Hardware)
- **Supported Windows Versions:** Windows 11 64-bit (`26H2` tested on dev host); Windows 10 64-bit (version 1909+) *compatibility assumed via Qt 6.12 / Python 3.12 toolchain support, NOT VERIFIED on Windows 10 hardware*.
- **Minimum CPU / RAM:** 64-bit x86-64 quad-core CPU and `8 GB` RAM *assumed minimum for lightweight proxy/CPU workflows; `16 GB` RAM is recommended and tested*.
- **Non-NVIDIA Systems:** Automatic `libx264` / `libx265` CPU fallback paths are *verified on the dev host via `prefer_nvenc=False`, NOT VERIFIED on a GPU-less clean PC*.
- **Disk Space:** `~500 MB` for application install + space for project proxies, exports, and optional Whisper models (`~150 MB`–`1.5 GB`).

---

## 4. Installation Instructions Summary

1. Run **`AI Video Editor Setup.exe`** (click *More info → Run anyway* if Windows SmartScreen warns about the unsigned binary) **or** extract the portable `AI Video Editor\` folder.
2. No Python, `.venv`, or Antigravity installation is required.
3. Configure external FFmpeg & FFprobe in **File → Studio Settings & Hardware Preferences** (select local `ffmpeg.exe`; sibling `ffprobe.exe` auto-fills). See [`INSTALLATION_GUIDE.md`](INSTALLATION_GUIDE.md) for detailed instructions.

---

## 5. FFmpeg Distribution Policy & Code Signing Status

- **FFmpeg Policy (`Option A — External User Configuration Retained for v1.0.0-rc1`):** External GPLv3 `ffmpeg.exe` / `ffprobe.exe` binaries are **not** bundled until [`FFMPEG_DISTRIBUTION_DECISION.md`](FFMPEG_DISTRIBUTION_DECISION.md) GPLv3 source-offer/compliance obligations or an LGPL architecture redesign are completed.
- **Code Signing Status (`NotSigned`):** Neither `AI Video Editor Setup.exe` nor `AI Video Editor.exe` has an Authenticode digital signature. Windows SmartScreen and browser download filters will flag the installer as an unrecognized app until signed with a trusted certificate (OV/EV certificate or Azure Trusted Signing).

---

## 6. Known Limitations

1. **Clean Windows VM/PC Validation Remains `NOT VERIFIED`:** Host is Windows 11 Home (unsupported Hyper-V / Windows Sandbox) with no third-party VM installed (`PHASE14D_VALIDATION_REPORT.md`).
2. **Unsigned Executables (`NotSigned`):** Triggers Windows SmartScreen warnings on first download/execution.
3. **External FFmpeg Required for Media Import/Render:** Application opens safely without FFmpeg (`FFmpeg Missing (Configure Settings)`), but media import, proxy builds, and rendering require user-configured `ffmpeg.exe` + `ffprobe.exe`.
4. **Portable `.exe` Missing Embedded PE Version Strings:** `AI Video Editor Setup.exe` embeds PE `1.0.0.0` metadata, whereas `AI Video Editor.exe` was compiled without PE `--product-version` / `--file-version` flags (`FileVersion` blank). Preserved unchanged per RC stability; scheduled for next build cycle.
5. **VC++ 2015–2022 Redistributable on Bare Systems:** Bundled `msvcp140*.dll`/`vcruntime140*.dll` are present, but clean PCs lacking system VC++ runtime haven't yet been verified (`vc_redist.x64.exe` documented as official prerequisite).
6. **WAV-in-MP4 & Queue Pause Details:** Choosing `WAV` audio with `.mp4` falls back cleanly to `320k` AAC (`pcm_s16le` works natively in `.mov`/`.mkv`/`.wav`); pausing the Render Queue pauses pending jobs cleanly after the active NVENC job completes.
7. **Offline-First AI & Whisper Defaults:** `gemini_allow_api=False` by default; Whisper runs CPU `int8` by default unless CUDA `cublas64_12.dll` is present, and requires explicit opt-in to download missing model weights into `%LOCALAPPDATA%\AI Video Editor\models\whisper\`.

---

## 7. Quick Troubleshooting Guide

| Symptom | Cause | Resolution |
|---|---|---|
| **Windows Defender SmartScreen warning on Setup** | Binary is `NotSigned` (RC build) | Click **More info → Run anyway** (only when obtained from trusted local build matching `RELEASE_MANIFEST.json` SHA-256). |
| **`FFmpeg Missing (Configure Settings)` badge** | External FFmpeg/FFprobe not found on `PATH` or Settings | Open **File → Studio Settings**, browse to external `ffmpeg.exe` & `ffprobe.exe`, click **OK**. |
| **Missing `msvcp140*.dll` error on clean PC** | Target PC lacks VC++ 2015–2022 Runtime | Install official Microsoft `vc_redist.x64.exe` (`https://aka.ms/vs/17/release/vc_redist.x64.exe`). |
| **`GEMINI_API_KEY` `.env` file ignored** | Packaged builds only read `%LOCALAPPDATA%\AI Video Editor\.env` | Place `.env` directly inside `%LOCALAPPDATA%\AI Video Editor\.env` and enable live API calls in Settings. |
| **`Whisper model '...' not downloaded locally`** | Silent large downloads disabled by default | Download/place compatible Faster-Whisper files into `%LOCALAPPDATA%\AI Video Editor\models\whisper\` or approve download. |
| **NVENC unavailable / `CPU Encoder` shown** | Non-NVIDIA GPU or driver mismatch | Automatic `libx264` / `libx265` CPU encoding works normally without NVENC. |
| **Crash or accidental exit** | Unclean session close | Reopen the app; Crash Recovery dialog restores snapshots from `%LOCALAPPDATA%\AI Video Editor\autosaves\`. |
