# Phase 14D — Clean Windows Environment Validation Report

**Overall Status:** **BLOCKED / NOT VERIFIED** (No separate clean Windows PC, clean VM, or Windows Sandbox is available on this development machine; zero clean-machine tests were faked or substituted with dev-host runs.)

---

## 1. Environment Discovery Results (Development Machine)

Inspected non-destructively via Windows CIM, Registry, services, and filesystem checks:

| Check | Observed Value |
|---|---|
| **Machine Model** | `HP Victus by HP Gaming Laptop 15-fb0xxx` |
| **Processor** | `AMD Ryzen 5 5600H with Radeon Graphics` (6 Cores / 12 Logical Processors, `VirtualizationFirmwareEnabled = True`) |
| **GPU** | `NVIDIA GeForce RTX 3050 Laptop GPU` (4,096 MiB VRAM) |
| **System RAM** | `15.34 GB` usable (`5.15 GB` free during discovery) |
| **Available Disk Space** | `C:\` = `105.54 GB` free (`174.49 GB` used); `D:\` = `188.38 GB` free (`6.53 GB` used) |
| **Windows Edition & Build** | `Microsoft Windows 11 Home Single Language`, Version `10.0.26300`, DisplayVersion `26H2` (Build `26300.10251`, `EditionID = CoreSingleLanguage`) |
| **Administrator Elevation** | `False` (current session is non-elevated standard user) |
| **Windows Sandbox** | **Unavailable** (`C:\Windows\System32\WindowsSandbox.exe` missing; unsupported on Windows 11 Home) |
| **Microsoft Hyper-V VM Role** | **Unavailable** (`virtmgmt.msc`, `vmms.exe`, and `Get-VM` absent; unsupported on Windows 11 Home) |
| **Oracle VirtualBox** | **Not Installed** (`C:\Program Files\Oracle\VirtualBox\VBoxManage.exe` missing) |
| **VMware Workstation / Player** | **Not Installed** (`vmrun.exe` missing in both Program Files trees) |
| **QEMU** | **Not Installed** (`qemu-system-x86_64` missing) |
| **Existing Windows ISOs / VM Images** | **None Found** (`0` `.iso`, `.vhdx`, `.vhd`, `.vmdk`, or `.vdi` files under `C:\Users\anshs` or `D:\`) |

### Clean Environment Selection Conclusion (Task 2)
- Neither a separate Windows 10/11 computer, nor an existing Windows VM, nor Windows Sandbox is present in this environment.
- Development-host scrubbed-`PATH` tests (already completed in Phases 14B/14C) **do not** prove independence from host OS DLLs (`C:\Windows\System32\msvcp140*.dll`), NVIDIA host drivers, or pre-installed system state.
- Therefore, **Phase 14D clean-environment validation is strictly `NOT VERIFIED` (`BLOCKED`)** until executed on a genuine separate Windows 10/11 environment.

---

## 2. Clean-Environment Verification Status Matrix

| Phase 14D Task | Scope | Status | Evidence / Blocker |
|---|---| :---: | :--- |
| **Task 1 — Environment Discovery** | OS edition, virtualization, hypervisors, RAM/disk, admin | **PASS** | Completed non-destructively (`Windows 11 Home 26H2`, `IS_ADMIN=False`, zero VMs/Sandbox). |
| **Task 2 — Clean Environment Selection** | Separate PC > Clean VM > Windows Sandbox | **BLOCKED** | No separate PC, VM, ISO, or Sandbox exists locally (`WindowsSandbox.exe` & `vmms.exe` absent on Home edition). |
| **Task 3 — Installer Test (Clean Machine)** | Transfer `AI Video Editor Setup.exe` only, Start Menu/Desktop launch sans Python, user-data isolation | **NOT VERIFIED** | Requires clean Windows 10/11 PC or VM (dev-host silent install verified only in Phase 14C `tests/test_phase14c_installer.py`). |
| **Task 4 — VC++ Runtime Validation** | Launch on PC **without** VC++ 2015–2022 Redistributable installed; test bundled DLL sufficiency & `[Code]` guard | **NOT VERIFIED** | Dev host already has `msvcp140*.dll` & `vcruntime140*.dll` in `C:\Windows\System32`; clean-registry PC/VM needed. |
| **Task 5 — Application Functionality** | Import, thumbnails, preview playback, timeline, move/trim/split, audio mix, save/reopen, export, audit | **NOT VERIFIED** | Requires execution inside the clean Windows target environment using a small non-personal test clip. |
| **Task 6A — FFmpeg Absent Scenario** | Launch without FFmpeg, verify missing-FFmpeg warning & Settings explanation | **NOT VERIFIED** | Dev host scrubbed-`PATH` passed in 14B/14C; clean-machine verification pending. |
| **Task 6B — External FFmpeg Scenario** | Configure external FFmpeg/FFprobe, H.264 CPU, H.265, QC checks | **NOT VERIFIED** | Clean-machine verification pending (no GPLv3 FFmpeg binaries bundled). |
| **Task 7 — GPU / NVENC & CPU Fallback** | Real NVIDIA GPU + NVENC H.264 export + CPU fallback on separate clean PC | **NOT VERIFIED** | Note: standard VirtualBox/VMware VMs without GPU passthrough cannot prove NVENC (`NOT VERIFIED` for NVENC inside VM; requires physical NVIDIA PC or passthrough). |
| **Task 8 — Installation Lifecycle** | Initial install -> launch -> upgrade -> uninstall -> reinstall with `%LOCALAPPDATA%\AI Video Editor\` preserved | **NOT VERIFIED** | Requires execution inside the clean Windows target environment. |
| **Host Code & Data Integrity** | Non-destructive invariant across Phase 14D discovery | **PASS** | Zero hypervisors installed; `.venv`, `.build_venv`, user data, and `input/raw_footage/` untouched. |

---

## 3. Required Hardware / Environment to Unblock Phase 14D

To complete Phase 14D genuinely without faking results, obtain **one** of the following:

1. **Preferred — Separate Clean Windows 10/11 x64 Physical PC:**
   - Fresh Windows user environment with **no Python, no `.venv`, no Antigravity, no FFmpeg**, and ideally **without Microsoft Visual C++ 2015–2022 Redistributable** pre-installed first (so Task 4 actually tests the missing registry key + bundled runtime DLL behavior!).
   - Needed to test **Task 7 (NVENC GPU hardware)** genuinely if equipped with an NVIDIA RTX/GTX GPU (plus test a non-NVIDIA Windows PC or CPU fallback mode).
2. **Alternative (Tasks 3–6, Task 8, and CPU-Fallback Only) — VirtualBox / VMware Clean Windows VM:**
   - Install **Oracle VirtualBox** or **VMware Workstation Player** (requires interactive Windows UAC Administrator elevation) and an official **Microsoft Windows 11/10 x64 ISO** (`~6 GB`, plenty of space on `D:\` with `188.38 GB` free; allocate `8 GB` RAM / `40 GB` virtual disk).
   - Take a clean pre-VC++-redistributable VM snapshot before testing.
   - *Limitation:* A VM without PCIe GPU passthrough **cannot** verify NVIDIA NVENC (`Task 7` NVENC remains `NOT VERIFIED` on CPU-only VMs).

---

## 4. Detailed Manual Clean-Machine Verification Procedure

Transfer **only** these two files via USB drive or clean file share to the separate clean Windows PC/VM:
1. **`release\installer\AI Video Editor Setup.exe`**
   - Exact Size: `105,829,338` bytes (`100.93 MB`)
   - SHA-256: `E255A3F95F1EC0A6EFD03AC2E25A13AA4E6E2FA901BA4BEDEF884C9749122348`
   - Verify checksum before running: `certutil -hashfile "AI Video Editor Setup.exe" SHA256`
2. **One small non-personal test video** (e.g., a public CC0 sample MP4 or a newly generated `tests\sample_media\test_clip_a.mp4` synthetic clip — **never** personal footage or `.env` files).

### Step A — Verify Pre-Test Clean State
1. Open PowerShell on the target Windows machine and verify clean baseline:
   ```powershell
   where.exe python; where.exe ffmpeg; where.exe ffprobe
   Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" -ErrorAction SilentlyContinue | Select Installed,Version
   Test-Path "$env:LOCALAPPDATA\AI Video Editor"
   ```
   Record the exact Windows version (`winver` / `systeminfo`), RAM, CPU, GPU, and whether VC++ 2015–2022 x64 was already present (`True`/`False`).

### Step B — Visual C++ Runtime & Wizard Installation (Tasks 3 & 4)
1. Double-click **`AI Video Editor Setup.exe`** (click *More info → Run anyway* if SmartScreen prompts for the unsigned installer).
2. Watch page transitions carefully:
   - If VC++ 2015–2022 x64 registry key was absent, verify the installer displays the **informational message** mentioning `https://aka.ms/vs/17/release/vc_redist.x64.exe` and allows proceeding cleanly without falsely hard-blocking setup.
3. Verify pre-install notice (`NOTICE.txt`), default per-user path (`%LOCALAPPDATA%\Programs\AI Video Editor\`), custom path selection if changed, Start Menu folder, and check **Create a desktop shortcut**.
4. Wait for completion and capture a screenshot of the Finish screen.
5. Verify the installed directory does **not** contain `.env`, `.venv`, `ffmpeg.exe`, `ffprobe.exe`, or dev artifacts.

### Step C — Launch Without FFmpeg (Tasks 3, 4 & 6A)
1. Launch **AI Video Editor** from the **Start Menu** shortcut (and close/re-launch once from the **Desktop** shortcut).
2. Confirm:
   - The main GUI opens without requesting Python, Antigravity, or extra VC++ DLL errors (record if Windows asks for any DLL — **if any DLL error appears, mark Task 4 `FAIL`**, record the exact DLL name, then test installing official `vc_redist.x64.exe`).
   - Bottom status bar shows **`FFmpeg Missing (Configure Settings)`** and **`AI Offline Safe (0/20)`**.
   - `%LOCALAPPDATA%\AI Video Editor\` is created with `settings\`, `output\projects\`, `autosaves\`, `logs\`, `assets\`, and `models\whisper\`, and zero files were written inside the installation directory.
   - Capture screenshot #1 (`clean_launch_no_ffmpeg.png`).
3. Open **File → Studio Settings & Hardware Preferences** and confirm clear instructions explaining how to download/configure external `ffmpeg.exe` & `ffprobe.exe`.

### Step D — External FFmpeg Configuration & Full Editing Workflow (Tasks 5, 6B & 7)
1. Place or install an external Windows FFmpeg build separately on the target machine (e.g., `C:\ffmpeg\bin\ffmpeg.exe` + `ffprobe.exe`, keeping it separate from the installed app folder).
2. In **File → Studio Settings → External FFmpeg & FFprobe Binaries**, click **Browse...**, pick `ffmpeg.exe` (verify sibling `ffprobe.exe` auto-fills), and click **OK**.
3. Verify status badge updates to **`RTX NVENC Ready`** (physical NVIDIA GPU) or **`CPU Encoder`** (no NVIDIA GPU / VM). Capture screenshot #2.
4. Execute **File → New Project**, import the non-personal test video, verify thumbnail generation & Media Bin metadata, double-click to play preview in **Program Monitor**, drag clip onto **V1**, move, trim, split clip at playhead, optionally add bundled `music\commercial_120bpm_bed.wav` onto **A2**, save project, close **AI Video Editor**, reopen it from Start Menu, and reopen the saved project.
5. Export (`File → Export`):
   - **H.264 CPU Fallback** (`NVENC` unchecked in Settings if GPU present, or automatic on non-NVIDIA): verify exported MP4 plays cleanly and passes QC audit.
   - **H.264 NVENC** *(only on physical NVIDIA machine)*: verify GPU export passes QC audit (`NOT VERIFIED` on VMs without GPU passthrough).
   - **H.265 / HEVC** export: verify exported MP4 decodes cleanly (`hevc`).
6. Capture screenshot #3 (`clean_timeline_playback_export.png`).

### Step E — Upgrade, Uninstall & Reinstall Lifecycle (Task 8)
1. Confirm files exist under `%LOCALAPPDATA%\AI Video Editor\` (`settings\studio_state.json`, saved project in `output\projects\`, autosaves/logs, plus note exact `external_ffmpeg_path`). Record SHA-256 hashes (`Get-FileHash`).
2. Run **`AI Video Editor Setup.exe`** again directly over the existing installation (**Upgrade**):
   - Launch app and verify saved project, custom FFmpeg path, and settings are intact.
3. Run **Uninstall AI Video Editor** from Start Menu or *Windows Settings → Installed Apps*:
   - Confirm installed executables, Start Menu shortcuts, Desktop shortcut, and Programs folder are removed.
   - Confirm **`%LOCALAPPDATA%\AI Video Editor\` still exists** and every saved project, `studio_state.json`, and autosave SHA-256 matches step E.1.
4. Run **`AI Video Editor Setup.exe`** one final time (**Reinstall**):
   - Launch and verify previously saved project and external FFmpeg configuration load automatically without reconfiguration.

### Step F — Final Sign-Off Record
Record machine specs, OS build, VC++ initial registry state, screenshots, and `PASS` / `FAIL` / `NOT VERIFIED` / `BLOCKED` per task into this document before moving to any public distribution release.
