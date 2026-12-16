# AI Video Editor v1.0.0-rc1 — Release Readiness Checklist

**Release Candidate:** `AI Video Editor` Version `1.0.0` (`v1.0.0-rc1`)
**Overall Release Decision:** **NO-GO for Public Release** *(Cleared strictly as an internal/controlled Version 1.0 Release Candidate for technical evaluation on compatible Windows 11 machines with external FFmpeg)*

---

## 1. Technically Completed Work

| Item | Status | Evidence / Artifact |
|---|---|---|
| Core, Speech, Visual, Creative & Autonomous Engine (Phases 1–12) | **PASS** | `core/*.py`, `config/*.py`, `main.py` CLI |
| Desktop Studio Foundation, Media Library, Playback, Timeline, Inspector, AI Copilot & Export Queue (Phases 13A–13G) | **PASS** | `app.py`, `ui/*.py`, `ui/dialogs/*.py`, `ui/widgets/*.py`, `ui/workers/*.py`, `ui/timeline/*.py` |
| Packaging Path Hardening (`bundle_dir` vs `%LOCALAPPDATA%\AI Video Editor\`), `.env` Isolation & `CREATE_NO_WINDOW` (Phase 14A) | **PASS** | `config/runtime_paths.py`, `config/settings.py`, `core/transcriber.py`, `core/visual_analyzer.py` |
| Isolated `.build_venv`, `pysidedeploy.spec`, Asset Whitelist & Standalone Portable Build (Phase 14B) | **PASS** | `release/portable/AI Video Editor/AI Video Editor.exe` (`89.50 MB` EXE, `413.96 MB` across `197` files) |
| External FFmpeg/FFprobe Settings Flow & Safe Missing-FFmpeg Launch | **PASS** | `ui/dialogs/settings_dialog.py`, `ui/main_window.py` (`FFmpeg Missing (Configure Settings)` warning badge) |
| Windows Installer & Uninstaller (`Inno Setup 6.7.3`) (Phase 14C) | **PASS** | `release/installer/AI Video Editor Setup.exe` (`100.93 MB`, version `1.0.0.0`) |
| Embedded PE `VersionInfo` on Portable Main Executable (`AI Video Editor.exe`) | **FAIL (Non-Critical RC Polishing Gap)** | `AI Video Editor Setup.exe` has PE `1.0.0.0` metadata, whereas `AI Video Editor.exe` PE `FileVersion`/`ProductName` fields are empty (`pysidedeploy.spec` lacks `--product-version` flags). Preserved intact per Phase 15A freeze. |

---

## 2. Verified Testing (Development Workstation Only)

| Suite / Check | Status | Details |
|---|---|---|
| `main.py env-check` | **PASS** | `9/9` packages verified in `.venv` (`Python 3.12.10`, `PySide6 6.12.1`, FFmpeg + NVENC enabled), `EXIT 0` |
| Core & Real-World Video Engine (`test_core_modules.py`, `test_real_world_validation.py`) | **PASS** | `7/7` synthetic + `7/7` real footage (`EXIT 0`) |
| Speech, Visual, Reliability, Creative & Autonomous (`test_phase8` – `test_phase12`) | **PASS** | Phase 8 (`5/5`), Phase 9 (`8/8`), Phase 10 (`14/14`), Phase 11 (`23/23`), Phase 12 (`14/14`), `EXIT 0` |
| Desktop Studio UI (`test_phase13a` – `test_phase13g`) | **PASS** | 13A (`7/7`), 13B (`7/7`), 13C (`6/6`), 13D (`7/7`*), 13E (`6/6`), 13F (`10/10`), 13G (`8/8`), `EXIT 0` |
| Packaging Readiness (`tests/test_phase14a_packaging_readiness.py`) | **PASS** | `9/9` assertions (`EXIT 0`) |
| Standalone Portable Verification (`tests/test_phase14b_portable.py`) | **PASS** | `3/3` grouped checks (`EXIT 0`, scrubbed `PATH` with & without external FFmpeg) |
| Windows Installer Lifecycle (`tests/test_phase14c_installer.py`) | **PASS** | `8/8` grouped checks (`EXIT 0`: silent install, shortcuts, upgrade, uninstall keeping `5/5` user-data artifacts, reinstall) |
| Release Hygiene Audit (`.env`, API keys, test media, `.venv`, GPLv3 FFmpeg) | **PASS** | `0` forbidden files or `AIzaSy` strings inside `release/portable/AI Video Editor/` |
| Original Source Footage SHA-256 Integrity (`input/raw_footage/*.mp4`) | **PASS** | Bit-for-bit unchanged across Phases 1–15A |

> \* **Note on `test_phase13d_inspector.py`:** Passed `7/7` (`EXIT 0`, Test 3 heavy stabilization completed in `18.86s` with `bgDone=True`) when executed cleanly; an earlier back-to-back CPU contention run hit Test 3's `35.0s` wait cap while a prior debounced preview lingered on `seq_pool`.

---

## 3. Licensing Requirements

| Requirement | Status | Details |
|---|---|---|
| GPLv3 `ffmpeg.exe` / `ffprobe.exe` Exclusion from RC Package | **PASS** | Verified absent from `release/portable/AI Video Editor/` and `AI Video Editor Setup.exe` |
| Option A — External User-Configured FFmpeg Strategy | **PASS** | Active for `v1.0.0-rc1` ([`FFMPEG_DISTRIBUTION_DECISION.md`](FFMPEG_DISTRIBUTION_DECISION.md)); avoids bundling GPLv3 executables |
| Option B — Direct Redistribution of GPLv3 `gyan.dev` `full_build` Binaries | **BLOCKED** | Requires GPLv3+LGPLv3 license texts, notices, matching `2026-11-16-git-d35e13b9e0` source archive / written offer, and legal review (`NOT VERIFIED` by legal counsel) |
| Bundled PySide6 (LGPLv3) / PyAV (`av.libs`) / Third-Party Notices | **PASS (Partial) / NOT VERIFIED (Legal Audit)** | `packaging/NOTICE.txt` bundled; formal legal counsel audit of all transitive open-source licenses not performed |

---

## 4. Code-Signing Requirements

| Requirement | Status | Details |
|---|---|---|
| Authenticode Digital Signature on `AI Video Editor Setup.exe` | **FAIL / NOT SIGNED** | `Get-AuthenticodeSignature` reports `NotSigned`; triggers Windows SmartScreen warnings |
| Authenticode Digital Signature on `AI Video Editor.exe` | **FAIL / NOT SIGNED** | `Get-AuthenticodeSignature` reports `NotSigned` |
| Code-Signing Certificate / Signing Pipeline Provisioned | **BLOCKED** | No EV/OV certificate or Microsoft Azure Trusted Signing account configured (`NOT VERIFIED`) |

---

## 5. Clean-Machine Testing (Phase 14D)

| Requirement | Status | Details |
|---|---|---|
| Task 1 — Host Discovery (`Windows 11 Home 26H2`, `IS_ADMIN=False`) | **PASS** | Hyper-V VM role & Windows Sandbox unsupported on Home; VirtualBox/VMware/QEMU absent (`PHASE14D_VALIDATION_REPORT.md`) |
| Task 2 — Separate Clean Windows Environment Available | **BLOCKED** | Zero separate Windows PCs, VMs, or ISOs available locally |
| Tasks 3–8 — Clean-Machine Install, VC++ Runtime Absence Test, Functionality, FFmpeg Absent/External, Separate GPU/CPU, Lifecycle | **NOT VERIFIED** | Dev-host scrubbed-`PATH` runs do not substitute for a bare clean Windows 10/11 PC or VM |
| Microsoft VC++ 2015–2022 Runtime Absence Test (`vc_redist.x64` Uninstalled) | **NOT VERIFIED** | Dev host already has `msvcp140*.dll` in `C:\Windows\System32`; clean PC required to confirm bundled DLL sufficiency and `[Code]` prompt UX |

---

## 6. Remaining Release Blockers (Must Clear Before Public v1.0.0 Release)

1. **[BLOCKER] Clean Windows 10/11 Machine / VM Validation (`NOT VERIFIED`)**: Execute [`PHASE14D_VALIDATION_REPORT.md`](PHASE14D_VALIDATION_REPORT.md) Section 4 on a separate Windows 11/10 PC or VM lacking Python, FFmpeg, and (initially) VC++ 2015–2022 Redistributable.
2. **[BLOCKER] Digital Code Signing (`NotSigned`)**: Obtain and apply a valid Authenticode certificate (OV/EV or Azure Trusted Signing) to `AI Video Editor.exe` and `AI Video Editor Setup.exe` to prevent SmartScreen warnings.
3. **[BLOCKER] FFmpeg Distribution Choice Finalization**: Either maintain **Option A** (external user-configured FFmpeg, optionally adding a guided download link in docs) cleanly reviewed for target users, or complete **Option B** legal & GPLv3 source-archive obligations in [`FFMPEG_DISTRIBUTION_DECISION.md`](FFMPEG_DISTRIBUTION_DECISION.md) before bundling binaries.
4. **[RECOMMENDED POLISH] Portable Executable PE Version Info & Non-NVIDIA Hardware Test**: Add `--product-version=1.0.0` / `--file-version=1.0.0.0` to `pysidedeploy.spec` and `app.setApplicationVersion("1.0.0")` in the next RC build, and test CPU-only `libx264`/`libx265` on a machine without an NVIDIA GPU.
