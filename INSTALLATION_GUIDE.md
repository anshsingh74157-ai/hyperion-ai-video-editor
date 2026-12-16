# AI Video Editor Studio — Windows Installation & Setup Guide

## 1. System Requirements

- **Operating System:** Windows 11 / Windows 10 (64-bit)
- **Processor:** Multi-core x86-64 CPU (tested on AMD Ryzen 5 5600H)
- **Memory:** 8 GB minimum (16 GB recommended for multi-clip timelines and Whisper transcription)
- **GPU (Optional):** NVIDIA RTX GPU (tested on RTX 3050 4 GB VRAM) for hardware `h264_nvenc` / `hevc_nvenc` acceleration; automatic CPU `libx264` / `libx265` fallback runs without an NVIDIA GPU
- **Runtime Dependency (External):** Standard FFmpeg & FFprobe binaries (not bundled inside the installer or portable release due to GPLv3 redistribution policy)

> **Visual C++ Redistributable Prerequisite:** The portable/installed package bundles `msvcp140.dll`, `msvcp140_1.dll`, `msvcp140_2.dll` (`14.44.35211.0`), `vcruntime140.dll`, and `vcruntime140_1.dll` (`14.42.34438.0`), and the installer checks `HKLM\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64` interactively. If a clean Windows machine reports any missing C++ runtime component, install the official [Microsoft Visual C++ Redistributable (x64, 2015–2022)](https://aka.ms/vs/17/release/vc_redist.x64.exe).

---

## 2. Installing via Windows Setup (`AI Video Editor Setup.exe`) or Portable Folder

### Option A — Standard Windows Installer (Recommended)
1. Run **`AI Video Editor Setup.exe`** (`100.93 MB`, unsigned self-build; choose **More info → Run anyway** if SmartScreen prompts for an unsigned binary).
2. Review the pre-install notice regarding external FFmpeg configuration.
3. Choose an installation directory (defaults per-user to `%LOCALAPPDATA%\Programs\AI Video Editor\` without requiring Administrator UAC, or optionally Program Files if elevated).
4. Choose Start Menu group and optional **Create a desktop shortcut**.
5. Launch **AI Video Editor** from the Start Menu, Desktop shortcut, or completion screen.

### Option B — Portable Extraction
1. Extract or copy the portable folder `AI Video Editor\` to any writable or read-only location on your PC.
2. Double-click **`AI Video Editor.exe`**.
3. No Python installation, `.venv`, or Antigravity environment is required.

On startup, if FFmpeg and FFprobe are not yet detected, the application still opens cleanly with an explicit warning badge in the bottom status bar (**`FFmpeg Missing (Configure Settings)`**) and preserves offline timeline/project editing without crashing.

### Upgrades & Uninstallation Behavior
- **Upgrades:** Running a newer/matching `AI Video Editor Setup.exe` over an existing installation updates binaries in `{app}` while preserving all projects, settings, external FFmpeg paths, autosaves, Whisper models, logs, and optional `.env` under `%LOCALAPPDATA%\AI Video Editor\`.
- **Uninstalling:** Running **Uninstall AI Video Editor** (or `unins000.exe`) removes installed application files, Start Menu shortcuts, and Desktop shortcut **while unconditionally preserving 100% of `%LOCALAPPDATA%\AI Video Editor\`**. To purge user data manually after uninstalling, delete `%LOCALAPPDATA%\AI Video Editor\` in Windows Explorer.

### Known Limitations
- Separate clean-Windows VM testing (without host Visual C++ Redistributables or dev GPU drivers) has not yet been executed; installer lifecycle tests were conducted on the Windows 11 development host using isolated temporary directories and a scrubbed `PATH` (`tests/test_phase14c_installer.py`).
- Installer (`AI Video Editor Setup.exe`) and executable (`AI Video Editor.exe`) are not Authenticode code-signed (`NotSigned`), which may trigger a Windows Defender SmartScreen prompt on first run.
- External FFmpeg/FFprobe binaries remain unbundled (`FFmpeg Missing (Configure Settings)` appears until configured).

---

## 6. Tested vs. Assumed System Compatibility

| Category | Verified on Dev Workstation | Assumed (Not Independently Tested) |
|---|---|---|
| **Windows OS** | Windows 11 Home Single Language 64-bit (`26H2`, Build `26300.10251`) | Windows 10 64-bit (`1909+`) |
| **Processor / RAM** | AMD Ryzen 5 5600H (6C/12T), `16 GB` RAM (`15.34 GB` usable) | Other x86-64 quad-core CPUs, `8 GB` minimum RAM for proxy workflows |
| **GPU Acceleration** | NVIDIA RTX 3050 Laptop GPU (`4 GB` VRAM, NVENC) | Separate non-NVIDIA Windows PCs using automatic `libx264`/`libx265` CPU fallback |
| **Runtime Prerequisite** | Host had system VC++ 2015–2022 Redistributable in `System32` | Clean PCs without system `vc_redist.x64.exe` using bundled DLLs (`NOT VERIFIED`) |

---

## 7. Troubleshooting Guide

- **Windows Defender SmartScreen blocks launch:** Because this Release Candidate is `NotSigned`, Windows SmartScreen may show *"Windows protected your PC"*. Click **More info → Run anyway** after verifying the `AI Video Editor Setup.exe` SHA-256 checksum matches `RELEASE_MANIFEST.json`.
- **`FFmpeg Missing (Configure Settings)` in bottom status bar:** Open **File → Studio Settings & Hardware Preferences**, browse to `ffmpeg.exe` (and `ffprobe.exe`), and click **OK**.
- **Missing `msvcp140.dll` or `msvcp140_1.dll` on a bare PC:** Install Microsoft's official `vc_redist.x64.exe` from `https://aka.ms/vs/17/release/vc_redist.x64.exe`.
- **`GEMINI_API_KEY` not detected:** Packaged builds read `.env` exclusively from `%LOCALAPPDATA%\AI Video Editor\.env` (never from arbitrary folders) and keep `gemini_allow_api=False` until enabled in Settings.
- **`Whisper model '...' is not downloaded locally`:** Automatic background downloads are blocked by default; place compatible Faster-Whisper files in `%LOCALAPPDATA%\AI Video Editor\models\whisper\` or enable download explicitly.
- **Unplanned exit / crash recovery:** Reopen the application to restore snapshots from `%LOCALAPPDATA%\AI Video Editor\autosaves\`.

---

## 3. Configuring External FFmpeg & FFprobe

Because the project's full-featured FFmpeg build is GPLv3 ([FFMPEG_DISTRIBUTION_DECISION.md](FFMPEG_DISTRIBUTION_DECISION.md)), GPLv3 binaries are **not** bundled in the portable release. Configure an external installation in seconds:

1. Obtain a Windows x64 full FFmpeg build containing `ffmpeg.exe` and `ffprobe.exe` (for example from `https://www.gyan.dev/ffmpeg/builds/` -> `ffmpeg-release-full.7z` or via `winget install Gyan.FFmpeg`).
2. Extract it locally (for example `C:\ffmpeg\bin\ffmpeg.exe` and `C:\ffmpeg\bin\ffprobe.exe`) **or** add it to your system `PATH`.
3. In **AI Video Editor Studio**, open **File → Studio Settings & Hardware Preferences** (or click **Yes** when prompted on media import/export):
   - Under **External FFmpeg & FFprobe Binaries**, click **Browse...** beside **External ffmpeg.exe** and select `ffmpeg.exe` (sibling `ffprobe.exe` in the same folder is auto-detected automatically).
   - Click **OK**.
4. The status bar immediately updates to **`RTX NVENC Ready`** (when an NVIDIA GPU is detected) or **`CPU Encoder`** fallback. Paths persist across launches.

---

## 4. Per-User Data & Storage Layout

The application **never** writes projects, settings, logs, caches, or rendered videos into the application installation folder:

All user files live under **`%LOCALAPPDATA%\AI Video Editor\`**:

| Subdirectory / File | Contents |
|---|---|
| `settings\studio_state.json` | Studio preferences, recent project list, dock layout, external FFmpeg/FFprobe paths |
| `.env` *(optional)* | User-configured `GEMINI_API_KEY` (never read from arbitrary folders; API remains off by default) |
| `output\projects\` | Saved `CreativeProject` `.json` timelines |
| `autosaves\` | Automatic recovery snapshots and crash recovery state |
| `output\exports\` | Completed final MP4 / MOV / audio exports |
| `previews\` & `cache\` | Lightweight proxies, thumbnails, waveform envelopes |
| `assets\` | Imported custom `.cube` LUTs and user-generated sound effects |
| `models\whisper\` | Faster-Whisper speech models (`allow_download=False` unless explicitly approved; reuses compatible HuggingFace cache when present) |
| `logs\` | Application logs |

---

## 5. Gemini API Privacy & Cost Safety

- **Disabled by Default:** `gemini_allow_api` is **False** on fresh installs. Offline editing, timeline assembly, rendering, and offline AI action planning operate without an API key or billing account.
- **Opt-In Usage:** To enable optional Gemini Vision / AI Copilot calls using your own free-tier API key:
  1. Create `%LOCALAPPDATA%\AI Video Editor\.env` containing:
     ```dotenv
     GEMINI_API_KEY=your_api_key_here
     ```
  2. Enable **Explicitly Allow Live Gemini API Calls** inside **File → Studio Settings & Hardware Preferences**.
  3. Built-in daily call caps (`20 calls/day` default), SHA-256 caching, and interactive Approve/Reject proposal cards remain active.
