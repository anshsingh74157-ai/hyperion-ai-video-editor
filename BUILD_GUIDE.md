# AI Video Editor Studio — Standalone Build Guide (Phase 14B)

This guide documents how to reproduce the standalone Windows portable application folder (`release/portable/AI Video Editor/`) from source without disturbing the development `.venv`.

---

## 1. Prerequisites & Toolchain Selection

- **OS:** Windows 11 (x64)
- **Base Python:** Python `3.12.10` (`C:\Users\anshs\AppData\Local\Programs\Python\Python312\python.exe`)
- **Isolated Build Environment:** `.build_venv\` (separate from `.venv\`)
- **Pinned Build Requirements:** [`packaging/requirements-build.txt`](packaging/requirements-build.txt)
  - `PySide6==6.12.1`, `Nuitka==4.1.1`, `ordered-set==4.1.0`, `zstandard==0.25.0`
  - Runtime: `pydantic==2.14.3`, `python-dotenv==1.2.4`, `tqdm==4.70.1`, `numpy==2.5.5`, `faster-whisper==1.2.1`, `ctranslate2==4.9.0`, `av==13.1.0`, `google-genai==3.3.0`, `onnxruntime==1.32.0`
- **C Compiler Route (`--mingw64`):**
  - The host machine had neither MSVC (`cl.exe` / `dumpbin.exe`) nor system `gcc` installed, and lacked UAC elevation for Visual Studio Build Tools.
  - Configured Nuitka (`--mingw64 --assume-yes-for-downloads`) with WinLibs MinGW64 (`gcc 15.2.0posix-13.0.0-msvcrt-r6`, cached in `%LOCALAPPDATA%\Nuitka\Nuitka\Cache\downloads\gcc\`), `--jobs=4 --low-memory --lto=no`, and `--noinclude-custom-mode=google.genai:bytecode` (preventing `cc1.exe` out-of-memory failures on `google/genai/types.py`'s 18k-line generated schema while preserving 100% runtime API support).

---

## 2. Deployment Configuration & Asset Whitelist

1. **Qt Project Manifest:** [`ai_video_editor.pyproject`](ai_video_editor.pyproject) enumerates the 59 production Python files (`app.py`, `config/`, `core/`, `ui/`) so `pyside6-deploy` does not scan dev scratch scripts or test suites.
2. **Nuitka / PySide6 Deployment Spec:** [`pysidedeploy.spec`](pysidedeploy.spec)
   - `input_file = app.py`, `title = AI Video Editor`, `mode = standalone`, `exec_directory = release/portable`
   - Qt plugins included: `iconengines,imageformats,multimedia,networkinformation,platforms,styles,tls`
   - Unused Qt binaries stripped: `*Qt6WebEngine*`, `*Qt6Pdf*`, `*Qt6Quick*`, `*Qt6Qml*`, and Qt translations (`--noinclude-qt-translations`)
   - Excluded dev/unused packages: `tests`, `pytest`, `unittest`, `tkinter`, `IPython`, `matplotlib`, `scipy`, `torch`, `pandas`
3. **Asset Whitelist:** [`packaging/asset_whitelist.json`](packaging/asset_whitelist.json)
   - Bundles only `assets/sound_effects/{sfx_whoosh,sfx_pop,sfx_impact_hit,sfx_riser}.wav`, `assets/luts/golden_punch.cube`, `music/commercial_120bpm_bed.wav`, plus `NOTICE.txt`, `FFMPEG_DISTRIBUTION_DECISION.md`, and `asset_whitelist.json`.
   - Excludes duplicate test WAVs, `warm_amber_test.cube`, `test_bgm.aac`, `input/`, `output/`, `previews/`, `tests/`, `.venv/`, `.build_venv/`, `.env`, Whisper HF caches, and unapproved GPLv3 `ffmpeg.exe`/`ffprobe.exe`.

---

## 3. Reproducing `.build_venv` & Running the Build

```powershell
# 1. Create isolated build environment (never touches .venv)
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .build_venv
.build_venv\Scripts\python.exe -m pip install --upgrade pip
.build_venv\Scripts\python.exe -m pip install -r packaging\requirements-build.txt

# 2. Verify pyside6-deploy spec (dry-run)
.build_venv\Scripts\python.exe packaging\build_portable.py --dry-run

# 3. Execute reproducible standalone build & post-build sanitization
.build_venv\Scripts\python.exe packaging\build_portable.py
```

The build outputs:
- Portable package: `release/portable/AI Video Editor/AI Video Editor.exe`
- Build metrics & dependency report: [`release/portable/portable_build_report.json`](release/portable/portable_build_report.json)

---

## 4. Measured Build & Runtime Metrics (Ryzen 5 5600H / 16 GB RAM / RTX 3050 4 GB)

| Metric | Measured Value |
|---|---|
| **Incremental / ccache Rebuild Time** | `239.86 s` (`880/882` C cache hits) |
| **Clean First Compile (882 C files)** | `1,865.18 s` (`~31.1 min`) |
| **Portable Folder Size** | `413.96 MB` (`197` files) |
| **Main Executable (`AI Video Editor.exe`)** | `89.50 MB` (`93,851,648` bytes) |
| **Largest Bundled Dependencies** | `ctranslate2.dll` (`58.48 MB`), `onnxruntime_pybind11_state.pyd` (`22.43 MB`), `onnxruntime.dll` (`21.62 MB`), `libscipy_openblas64` (`19.64 MB`), `libx265` / PyAV (`19.39 MB`), `avcodec-61` (`14.58 MB`), `avcodec-63` (`13.47 MB`), `qt6core.dll` (`10.02 MB`) |
| **Cold Portable Startup (`startup_ms`)** | `581.18 ms`–`1,029.17 ms` across cold clean-env measurements |
| **Idle RAM (Working Set / Private Bytes)** | `150.67 MB` / `439.60 MB` |
| **Idle CPU (1s window)** | `0.0 ms` (`0%`) |
| **Idle Dedicated GPU VRAM** | `0 MiB / 4096 MiB` |
| **Known Build Audit Findings** | `dumpbin` missing (`RuntimeWarning` skipped cleanly); Nuitka `msvcp140.dll`/`msvcp140_1.dll` note (`msvcp140*.dll` & `vcruntime140*.dll` bundled beside `AI Video Editor.exe`, though clean bare-PC testing remains `NOT VERIFIED`); `AI Video Editor.exe` currently omits `--product-version`/`--file-version` PE strings (`1.0.0.0` is set on `AI Video Editor Setup.exe`); `google\genai\types.py` emits two upstream `SyntaxWarning` messages during freeze. |

---

## 5. Testing Locally & Verification Suite

Run the clean-environment portable executable test suite (invokes `AI Video Editor.exe` directly with scrubbed `PATH`, zero Python/FFmpeg on `PATH`, plus external FFmpeg integration workflows):

```powershell
.\.venv\Scripts\python.exe tests\test_phase14b_portable.py
```

---

## 6. Building the Windows Installer (`Inno Setup 6.7.3`)

Requires official Inno Setup 6 (`winget install --id JRSoftware.InnoSetup --exact --scope user`), configured via [`packaging/installer.iss`](packaging/installer.iss) and [`packaging/build_installer.py`](packaging/build_installer.py):

```powershell
# Compile release/installer/AI Video Editor Setup.exe from the verified Phase 14B portable folder
.\.venv\Scripts\python.exe packaging\build_installer.py

# Verify silent install, Start Menu/Desktop shortcuts, clean-PATH run, upgrade & uninstall preservation
.\.venv\Scripts\python.exe tests\test_phase14c_installer.py
```

| Installer Metric | Measured Value |
|---|---|
| **Inno Setup Compiler** | `Inno Setup 6.7.3` (`C:\Users\anshs\AppData\Local\Programs\Inno Setup 6\ISCC.exe`) |
| **Output Binary** | `release/installer/AI Video Editor Setup.exe` (`100.93 MB` / `105,829,338` bytes, `lzma2/normal` solid compression) |
| **Installer Build Time** | `25.43 s` ([`release/installer/installer_build_report.json`](release/installer/installer_build_report.json)) |
| **Version / Signing** | `1.0.0.0`, Publisher `AI Video Editor`, `NotSigned` |

See [`INSTALLATION_GUIDE.md`](INSTALLATION_GUIDE.md) for user installation, external FFmpeg setup, upgrade preservation, and uninstall notes.
