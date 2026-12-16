"""
Phase 14B Portable Build Verification Suite.

Tests the actual standalone Windows executable `release/portable/AI Video Editor/AI Video Editor.exe`
directly (never launched through Python) inside a scrubbed Windows environment with Python,
`.venv`, and FFmpeg removed from PATH, separated cleanly into:
  A) Zero-FFmpeg / Offline Portable Startup & Hygiene checks (Requirements 1-16)
  B) Externally Configured FFmpeg Integration Workflows (Import, Playback, Timeline, Audio,
     H.264 CPU fallback, H.264 NVENC, H.265, FFprobe QC, Original SHA-256 Integrity)
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORTABLE_DIR = ROOT / "release" / "portable" / "AI Video Editor"
EXE_PATH = PORTABLE_DIR / "AI Video Editor.exe"
SCREENSHOTS_DIR = ROOT / "previews"

RESULTS: list[tuple[str, bool, float, str]] = []


def _record(name: str, ok: bool, dt: float, info: str) -> None:
    RESULTS.append((name, ok, dt, info))
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {name} ({dt:.2f}s) - {info}")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().lower()


def _snapshot_tree(root_dir: Path) -> dict[str, tuple[int, int]]:
    snap: dict[str, tuple[int, int]] = {}
    for p in sorted(root_dir.rglob("*")):
        rel = str(p.relative_to(root_dir))
        if p.is_file():
            st = p.stat()
            snap[rel] = (st.st_size, int(st.st_mtime_ns))
    return snap


def _build_clean_env(tmp_localappdata: Path, tmp_userprofile: Path) -> dict[str, str]:
    """
    Construct a controlled Windows environment exposing OS system directories only:
    - No Python directories
    - No .venv or .build_venv
    - No global FFmpeg directory
    - No GEMINI_API_KEY
    """
    sys_root = os.environ.get("SystemRoot", r"C:\Windows")
    clean_path = ";".join(
        [
            str(Path(sys_root) / "System32"),
            sys_root,
            str(Path(sys_root) / "System32" / "Wbem"),
            str(Path(sys_root) / "System32" / "WindowsPowerShell" / "v1.0"),
        ]
    )
    env: dict[str, str] = {}
    for keep_key in (
        "ALLUSERSPROFILE",
        "CommonProgramFiles",
        "CommonProgramFiles(x86)",
        "CommonProgramW6432",
        "ComSpec",
        "HOMEDRIVE",
        "NUMBER_OF_PROCESSORS",
        "OS",
        "PATHEXT",
        "PROCESSOR_ARCHITECTURE",
        "PROCESSOR_IDENTIFIER",
        "ProgramData",
        "ProgramFiles",
        "ProgramFiles(x86)",
        "ProgramW6432",
        "SystemDrive",
        "SystemRoot",
        "WINDIR",
    ):
        if keep_key in os.environ:
            env[keep_key] = os.environ[keep_key]

    tmp_temp = tmp_localappdata / "Temp"
    tmp_temp.mkdir(parents=True, exist_ok=True)
    tmp_appdata = tmp_userprofile / "AppData" / "Roaming"
    tmp_appdata.mkdir(parents=True, exist_ok=True)

    env["PATH"] = clean_path
    env["LOCALAPPDATA"] = str(tmp_localappdata)
    env["APPDATA"] = str(tmp_appdata)
    env["USERPROFILE"] = str(tmp_userprofile)
    env["HOME"] = str(tmp_userprofile)
    env["TEMP"] = str(tmp_temp)
    env["TMP"] = str(tmp_temp)
    env.pop("GEMINI_API_KEY", None)
    env.pop("AI_VEDITOR_FFMPEG_BIN", None)
    env.pop("AI_VEDITOR_FFPROBE_BIN", None)
    env.pop("AI_VEDITOR_BUNDLE_DIR", None)
    env.pop("AI_VEDITOR_USER_DATA_DIR", None)
    env.pop("AI_VEDITOR_PACKAGED", None)
    return env


def run_all_tests() -> int:
    print("=== PHASE 14B STANDALONE PORTABLE VERIFICATION ===")

    # 0. Pre-check host dev binaries & real media before launching isolated tests
    dev_ffmpeg = shutil.which("ffmpeg")
    dev_ffprobe = shutil.which("ffprobe")
    real_clip = ROOT / "input" / "raw_footage" / "real_sample_1.mp4"
    sample_project = ROOT / "output" / "projects" / "sample_30s_ad_timeline.json"
    initial_clip_sha = _sha256(real_clip) if real_clip.is_file() else None

    # Test 1 & 16: Executable exists & package contains ZERO secrets, dev artifacts, unused Qt modules, or GPLv3 FFmpeg
    t0 = time.time()
    try:
        assert PORTABLE_DIR.is_dir(), f"Missing portable folder: {PORTABLE_DIR}"
        assert EXE_PATH.is_file(), f"Missing standalone executable: {EXE_PATH}"

        forbidden_hits: list[str] = []
        for p in PORTABLE_DIR.rglob("*"):
            rel = str(p.relative_to(PORTABLE_DIR))
            nl = p.name.lower()
            if nl.startswith(".env") or nl in {"ffmpeg.exe", "ffprobe.exe", "warm_amber_test.cube", "test_bgm.aac"}:
                forbidden_hits.append(rel)
            if p.is_dir() and p.name in {".venv", ".build_venv", "tests", "input", "output", "previews", "FFmpeg", "FFprobe"}:
                forbidden_hits.append(rel)
            if "_1.wav" in nl or "_2.wav" in nl or "qt6webengine" in nl or "qt6pdf" in nl:
                forbidden_hits.append(rel)

        # Verify no API key literal leaked inside bundled config/data files
        for txt_p in PORTABLE_DIR.rglob("*.json"):
            content = txt_p.read_text(encoding="utf-8", errors="ignore")
            assert "AIzaSy" not in content, f"Secret pattern found inside {txt_p}"

        assert not forbidden_hits, f"Forbidden files found in portable bundle: {forbidden_hits}"
        _record(
            "1 & 16. Executable exists & zero secrets/FFmpeg/dev-bloat in package",
            True,
            time.time() - t0,
            f"exe={EXE_PATH.stat().st_size / (1024*1024):.1f} MB",
        )
    except Exception as exc:
        _record("1 & 16. Executable exists & zero secrets/FFmpeg/dev-bloat in package", False, time.time() - t0, str(exc))
        return 1

    before_snap = _snapshot_tree(PORTABLE_DIR)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        local_app_a = tmp_path / "env_no_ffmpeg" / "LocalAppData"
        user_prof_a = tmp_path / "env_no_ffmpeg" / "UserProfile"
        local_app_a.mkdir(parents=True, exist_ok=True)
        user_prof_a.mkdir(parents=True, exist_ok=True)
        env_no_ff = _build_clean_env(local_app_a, user_prof_a)

        # Copy existing CreativeProject JSON into temp folder to verify backward compatibility cleanly
        copied_proj = tmp_path / "compat_project.json"
        if sample_project.is_file():
            shutil.copy2(sample_project, copied_proj)

        diag_a_path = tmp_path / "diag_no_ffmpeg.json"
        shot_a_path = SCREENSHOTS_DIR / "phase14b_portable_no_ffmpeg.png"

        # Tests 2-10, 12-15: Launch standalone .exe directly (NO Python, NO FFmpeg on PATH)
        t0 = time.time()
        try:
            cmd_a = [
                str(EXE_PATH),
                "--diagnostic-json",
                str(diag_a_path),
                "--screenshot",
                str(shot_a_path),
                "--auto-close-ms",
                "900",
            ]
            if copied_proj.is_file():
                cmd_a.extend(["--project", str(copied_proj)])

            proc_a = subprocess.run(
                cmd_a,
                cwd=str(tmp_path),
                env=env_no_ff,
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
            assert proc_a.returncode == 0, f"Exe failed ({proc_a.returncode}): {proc_a.stderr}"
            assert diag_a_path.is_file(), "Executable did not produce diagnostic JSON"
            diag_a = json.loads(diag_a_path.read_text(encoding="utf-8"))

            assert diag_a["packaged_mode"] is True, "Not packaged_mode"
            assert Path(diag_a["exe_argv0"]).resolve() == EXE_PATH.resolve(), f"Unexpected argv0: {diag_a['exe_argv0']}"
            assert Path(diag_a["executable"]).parent.resolve() == PORTABLE_DIR.resolve()
            assert diag_a["window_visible"] is True, "Main window not visible"
            assert shot_a_path.is_file() and shot_a_path.stat().st_size > 15000, "Screenshot missing or empty"
            assert diag_a["qt_platform"].lower() == "windows", f"Unexpected Qt platform: {diag_a['qt_platform']}"
            assert diag_a["qt_multimedia"].get("loaded") is True, f"Qt Multimedia failed: {diag_a['qt_multimedia']}"
            assert diag_a["bundled_assets"]["sfx_pop"] is True
            assert diag_a["bundled_assets"]["golden_punch_lut"] is True
            assert diag_a["bundled_assets"]["bgm_bed"] is True

            expected_ud = (local_app_a / "AI Video Editor").resolve()
            assert Path(diag_a["user_data_dir"]).resolve() == expected_ud
            assert diag_a["ffmpeg"]["both_available"] is False
            assert "Missing" in diag_a["status_hw_pill"]
            assert "not found" in diag_a["ffmpeg"]["message"].lower()
            assert diag_a["project_save_reopen_ok"] is True, f"Save/reopen failed: {diag_a.get('offline_ai_error')}"
            assert diag_a["offline_ai"]["mode"] == "API_DISABLED_OFFLINE", f"AI mode={diag_a['offline_ai']}"
            assert diag_a["offline_ai"]["actions_count"] >= 1
            assert diag_a["gemini_allow_api"] is False

            # Install dir must remain untouched (0 writes inside portable folder)
            after_snap_a = _snapshot_tree(PORTABLE_DIR)
            assert after_snap_a == before_snap, "Installation folder modified during portable execution!"

            _record(
                "2-10, 12-15. Clean-env standalone startup without FFmpeg & offline AI/project checks",
                True,
                time.time() - t0,
                f"startup={diag_a['startup_ms']}ms | rss={diag_a.get('rss_mb')}MB | pill='{diag_a['status_hw_pill']}'",
            )
        except Exception as exc:
            _record(
                "2-10, 12-15. Clean-env standalone startup without FFmpeg & offline AI/project checks",
                False,
                time.time() - t0,
                str(exc),
            )

        # Test 11 + Full External FFmpeg Integration Workflows (with PATH still scrubbed!)
        t0 = time.time()
        try:
            assert dev_ffmpeg and dev_ffprobe, "Development FFmpeg/FFprobe required on host to verify external binary integration"
            assert real_clip.is_file(), f"Missing real sample clip: {real_clip}"

            local_app_b = tmp_path / "env_ext_ffmpeg" / "LocalAppData"
            user_prof_b = tmp_path / "env_ext_ffmpeg" / "UserProfile"
            settings_b = local_app_b / "AI Video Editor" / "settings"
            settings_b.mkdir(parents=True, exist_ok=True)
            user_prof_b.mkdir(parents=True, exist_ok=True)

            # Pre-populate persisted StudioPreferences as configured via File -> Studio Settings
            (settings_b / "studio_state.json").write_text(
                json.dumps(
                    {
                        "external_ffmpeg_path": dev_ffmpeg,
                        "external_ffprobe_path": dev_ffprobe,
                        "gemini_allow_api": False,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            env_ext_ff = _build_clean_env(local_app_b, user_prof_b)
            diag_b_path = tmp_path / "diag_ext_ffmpeg.json"
            shot_b_path = SCREENSHOTS_DIR / "phase14b_portable_with_ffmpeg.png"

            proc_b = subprocess.run(
                [
                    str(EXE_PATH),
                    "--diagnostic-json",
                    str(diag_b_path),
                    "--verify-media",
                    str(real_clip),
                    "--screenshot",
                    str(shot_b_path),
                    "--auto-close-ms",
                    "1200",
                ],
                cwd=str(tmp_path),
                env=env_ext_ff,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            assert proc_b.returncode == 0, f"Exe integration failed ({proc_b.returncode}): {proc_b.stderr}"
            assert diag_b_path.is_file(), "External FFmpeg diagnostic JSON missing"
            diag_b = json.loads(diag_b_path.read_text(encoding="utf-8"))

            assert diag_b["ffmpeg"]["both_available"] is True
            assert Path(diag_b["ffmpeg"]["ffmpeg_path"]).resolve() == Path(dev_ffmpeg).resolve()
            assert Path(diag_b["ffmpeg"]["ffprobe_path"]).resolve() == Path(dev_ffprobe).resolve()
            assert diag_b["gemini_allow_api"] is False

            wf = diag_b.get("workflow", {})
            assert "error" not in wf, f"Workflow error: {wf.get('error')}"
            assert wf["import_metadata"]["width"] == 1920
            assert wf["proxy_exists"] is True
            assert wf["monitor_source_loaded"] is True
            assert wf["timeline_split_ok"] is True and wf["timeline_clips_after_split"] == 2
            assert wf["audio_processing_ok"] is True
            assert wf["h264_cpu"]["passed"] is True
            assert wf["h265"]["passed"] is True
            if "passed" in wf.get("h264_nvenc", {}):
                assert wf["h264_nvenc"]["passed"] is True

            # Verify install dir untouched and source footage SHA-256 unchanged
            assert _snapshot_tree(PORTABLE_DIR) == before_snap, "Installation folder modified during workflow test!"
            if initial_clip_sha:
                assert _sha256(real_clip) == initial_clip_sha, "Source footage SHA-256 changed!"

            _record(
                "11 & Integration Workflows (Import/Playback/Timeline/Audio/H264-CPU/NVENC/H265/FFprobe)",
                True,
                time.time() - t0,
                (
                    f"pill='{diag_b['status_hw_pill']}' | split={wf['timeline_clips_after_split']} | "
                    f"cpu={wf['h264_cpu']['codec']} | nvenc={wf.get('h264_nvenc')} | h265={wf['h265']['codec']}"
                ),
            )
        except Exception as exc:
            _record(
                "11 & Integration Workflows (Import/Playback/Timeline/Audio/H264-CPU/NVENC/H265/FFprobe)",
                False,
                time.time() - t0,
                str(exc),
            )

    passed = sum(1 for _, ok, _, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\nPhase 14B Portable Summary: {passed}/{total} checks passed.")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(run_all_tests())
