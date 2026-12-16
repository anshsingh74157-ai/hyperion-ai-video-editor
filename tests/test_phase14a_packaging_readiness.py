"""
Phase 14A Verification Suite: Packaging Readiness & Runtime Path Hardening.

Tests all 14 packaging-readiness invariants using isolated temporary bundle
and user-data directories without modifying real user data or source assets.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.runtime_paths import (
    get_bundle_dir,
    get_user_data_dir,
    get_user_env_file,
    is_packaged_mode,
    reset_runtime_caches,
    resolve_ffmpeg_binary,
    windows_subprocess_flags,
)
from config.settings import get_settings, reset_settings
from core.color_enhancement import import_lut
from core.ffmpeg_runner import FFmpegRunner
from core.sound_design import generate_open_source_sfx_pack
from core.transcriber import clear_whisper_cache, get_whisper_model, get_whisper_model_status
from core.visual_analyzer import get_gemini_api_key

RESULTS: list[tuple[str, bool, float, str]] = []


def _record(name: str, ok: bool, dt: float, info: str) -> None:
    RESULTS.append((name, ok, dt, info))
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {name} ({dt:.2f}s) - {info}")


def _with_env(overrides: dict[str, str | None]):
    class _EnvCtx:
        def __init__(self, mapping):
            self.mapping = mapping
            self.prev = {}

        def __enter__(self):
            for k, v in self.mapping.items():
                self.prev[k] = os.environ.get(k)
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            reset_settings()
            return self

        def __exit__(self, exc_type, exc, tb):
            for k, old in self.prev.items():
                if old is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = old
            reset_settings()

    return _EnvCtx(overrides)


def run_all_tests() -> int:
    print("=== PHASE 14A PACKAGING READINESS VERIFICATION ===")

    # 1. Development resource paths remain unchanged
    t0 = time.time()
    try:
        with _with_env(
            {
                "AI_VEDITOR_PACKAGED": "0",
                "AI_VEDITOR_BUNDLE_DIR": None,
                "AI_VEDITOR_USER_DATA_DIR": None,
            }
        ):
            s = get_settings()
            assert not is_packaged_mode()
            assert s.base_dir.resolve() == ROOT.resolve()
            assert s.assets_dir.resolve() == (ROOT / "assets").resolve()
            assert s.music_dir.resolve() == (ROOT / "music").resolve()
            assert s.projects_dir.resolve() == (ROOT / "output" / "projects").resolve()
            assert s.state_file.resolve() == (ROOT / "output" / "projects" / ".studio_state.json").resolve()
        _record("1. Development resource paths unchanged", True, time.time() - t0, str(ROOT))
    except Exception as exc:
        _record("1. Development resource paths unchanged", False, time.time() - t0, str(exc))

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        sim_program_files = tmp_path / "Program Files" / "AI Video Editor"
        sim_bundle_assets = sim_program_files / "assets" / "luts"
        sim_bundle_assets.mkdir(parents=True, exist_ok=True)
        (sim_bundle_assets / "bundled.cube").write_text("LUT_3D_SIZE 2\n", encoding="utf-8")
        (sim_program_files / "music").mkdir(parents=True, exist_ok=True)

        sim_localappdata = tmp_path / "LocalAppData"
        sim_user_data = sim_localappdata / "AI Video Editor"

        # 2 & 3 & 4. Packaged resource vs writable user-data separation + read-only bundle guard
        t0 = time.time()
        try:
            with _with_env(
                {
                    "AI_VEDITOR_PACKAGED": "1",
                    "AI_VEDITOR_BUNDLE_DIR": str(sim_program_files),
                    "LOCALAPPDATA": str(sim_localappdata),
                    "AI_VEDITOR_USER_DATA_DIR": None,
                }
            ):
                s = get_settings()
                assert is_packaged_mode()
                assert get_bundle_dir() == sim_program_files.resolve()
                assert get_user_data_dir() == sim_user_data.resolve()
                assert s.assets_dir == (sim_program_files / "assets").resolve()
                assert s.music_dir == (sim_program_files / "music").resolve()

                writable_dirs = [
                    s.settings_dir,
                    s.autosaves_dir,
                    s.logs_dir,
                    s.cache_dir,
                    s.writable_assets_dir,
                    s.whisper_models_dir,
                    s.projects_dir,
                    s.exports_dir,
                    s.previews_dir,
                    s.output_dir,
                ]
                for wd in writable_dirs:
                    wd_res = wd.resolve()
                    assert wd_res.exists(), f"Missing writable dir: {wd_res}"
                    assert sim_user_data.resolve() in wd_res.parents or wd_res == sim_user_data.resolve()
                    assert sim_program_files.resolve() not in wd_res.parents and wd_res != sim_program_files.resolve()

                # Bundle directory must reject writes via assert_safe_destination
                blocked = False
                try:
                    s.assert_safe_destination(sim_program_files / "should_not_write.txt")
                except PermissionError:
                    blocked = True
                assert blocked, "Expected PermissionError when writing into packaged bundle_dir"
                # Ensure no writable artifacts appeared inside simulated Program Files
                assert not (sim_program_files / "output").exists()
                assert not (sim_program_files / "previews").exists()
            _record("2-4. Packaged resource vs %LOCALAPPDATA% separation & Program Files write guard", True, time.time() - t0, str(sim_user_data))
        except Exception as exc:
            _record("2-4. Packaged resource vs %LOCALAPPDATA% separation & Program Files write guard", False, time.time() - t0, str(exc))

        # 5. Packaged mode bypasses .venv handoff cleanly in both app.py and main.py
        t0 = time.time()
        try:
            env_copy = os.environ.copy()
            env_copy["AI_VEDITOR_PACKAGED"] = "1"
            env_copy.pop("_AI_VEDITOR_VENV_HANDOFF", None)
            probe_code = (
                "import sys; sys.prefix = sys.base_prefix; "
                "import app, main; "
                "app._ensure_project_venv(); main._ensure_project_venv(); "
                "print('HANDOFF_SKIPPED_OK')"
            )
            res = subprocess.run(
                [sys.executable, "-c", probe_code],
                cwd=str(ROOT),
                env=env_copy,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
                creationflags=windows_subprocess_flags(),
            )
            assert res.returncode == 0 and "HANDOFF_SKIPPED_OK" in res.stdout, res.stderr
            _record("5. Packaged mode bypasses .venv handoff", True, time.time() - t0, "app.py & main.py verified")
        except Exception as exc:
            _record("5. Packaged mode bypasses .venv handoff", False, time.time() - t0, str(exc))

        # 6 & 7. Bundled FFmpeg/FFprobe priority in packaged mode + PATH fallback in dev mode
        t0 = time.time()
        try:
            fake_ffmpeg = sim_program_files / "FFmpeg" / "ffmpeg.exe"
            fake_ffprobe = sim_program_files / "FFprobe" / "ffprobe.exe"
            fake_ffmpeg.parent.mkdir(parents=True, exist_ok=True)
            fake_ffprobe.parent.mkdir(parents=True, exist_ok=True)
            fake_ffmpeg.write_bytes(b"MZ")
            fake_ffprobe.write_bytes(b"MZ")

            with _with_env(
                {
                    "AI_VEDITOR_PACKAGED": "1",
                    "AI_VEDITOR_BUNDLE_DIR": str(sim_program_files),
                    "AI_VEDITOR_USER_DATA_DIR": str(sim_user_data),
                }
            ):
                reset_runtime_caches()
                assert Path(resolve_ffmpeg_binary("ffmpeg")).resolve() == fake_ffmpeg.resolve()
                assert Path(resolve_ffmpeg_binary("ffprobe")).resolve() == fake_ffprobe.resolve()
                s = get_settings()
                assert Path(s.ffmpeg_bin).resolve() == fake_ffmpeg.resolve()
                assert Path(s.ffprobe_bin).resolve() == fake_ffprobe.resolve()

            # Dev fallback to system PATH
            with _with_env(
                {
                    "AI_VEDITOR_PACKAGED": "0",
                    "AI_VEDITOR_BUNDLE_DIR": None,
                    "AI_VEDITOR_USER_DATA_DIR": None,
                }
            ):
                dev_ff = resolve_ffmpeg_binary("ffmpeg")
                dev_fp = resolve_ffmpeg_binary("ffprobe")
                assert Path(dev_ff).exists() and Path(dev_fp).exists(), f"Missing dev binaries: {dev_ff}, {dev_fp}"
            _record("6-7. Bundled FFmpeg/FFprobe resolution & dev PATH fallback", True, time.time() - t0, f"dev={dev_ff}")
        except Exception as exc:
            _record("6-7. Bundled FFmpeg/FFprobe resolution & dev PATH fallback", False, time.time() - t0, str(exc))

        # 8. Windows CREATE_NO_WINDOW flag and real FFmpegRunner probe
        t0 = time.time()
        try:
            flags = windows_subprocess_flags()
            if os.name == "nt":
                assert flags == subprocess.CREATE_NO_WINDOW
            runner = FFmpegRunner()
            cp = runner.run_ffmpeg(["-version"], description="Version check", show_progress=False)
            assert cp.returncode == 0
            _record("8. Windows CREATE_NO_WINDOW flags & FFmpegRunner execution", True, time.time() - t0, f"flags=0x{flags:x}")
        except Exception as exc:
            _record("8. Windows CREATE_NO_WINDOW flags & FFmpegRunner execution", False, time.time() - t0, str(exc))

        # 9 & 10. Packaged .env cwd isolation & Gemini disabled by default
        t0 = time.time()
        try:
            rogue_cwd = tmp_path / "arbitrary_cwd"
            rogue_cwd.mkdir(parents=True, exist_ok=True)
            (rogue_cwd / ".env").write_text("GEMINI_API_KEY=ROGUE_CWD_SECRET\n", encoding="utf-8")

            old_cwd = Path.cwd()
            try:
                os.chdir(rogue_cwd)
                with _with_env(
                    {
                        "AI_VEDITOR_PACKAGED": "1",
                        "AI_VEDITOR_BUNDLE_DIR": str(sim_program_files),
                        "AI_VEDITOR_USER_DATA_DIR": str(sim_user_data),
                        "GEMINI_API_KEY": None,
                    }
                ):
                    assert get_settings().gemini_allow_api is False
                    # Rogue cwd/.env must NOT be loaded in packaged mode
                    assert get_gemini_api_key() is None, "Loaded .env from arbitrary CWD in packaged mode!"
                    assert get_user_env_file() == (sim_user_data / ".env").resolve()

                    # Authorized %LOCALAPPDATA%/AI Video Editor/.env SHOULD load
                    (sim_user_data / ".env").write_text("GEMINI_API_KEY=AUTH_USER_SECRET\n", encoding="utf-8")
                    assert get_gemini_api_key() == "AUTH_USER_SECRET"
            finally:
                os.chdir(old_cwd)
                os.environ.pop("GEMINI_API_KEY", None)
            _record("9-10. Packaged .env isolation & Gemini disabled by default", True, time.time() - t0, "Rogue CWD .env rejected")
        except Exception as exc:
            _record("9-10. Packaged .env isolation & Gemini disabled by default", False, time.time() - t0, str(exc))

        # 11. Whisper model storage & explicit download gate
        t0 = time.time()
        try:
            with _with_env(
                {
                    "AI_VEDITOR_PACKAGED": "1",
                    "AI_VEDITOR_BUNDLE_DIR": str(sim_program_files),
                    "AI_VEDITOR_USER_DATA_DIR": str(sim_user_data),
                }
            ):
                clear_whisper_cache()
                status_missing = get_whisper_model_status("nonexistent-model-xyz")
                assert status_missing["available_locally"] is False
                assert Path(status_missing["download_target_dir"]).resolve() == (sim_user_data / "models" / "whisper").resolve()

                missing_raised = False
                try:
                    get_whisper_model("nonexistent-model-xyz", device="cpu", compute_type="int8", allow_download=False)
                except FileNotFoundError:
                    missing_raised = True
                assert missing_raised, "Expected FileNotFoundError instead of silent download"

                status_base = get_whisper_model_status("base")
                assert Path(status_base["download_target_dir"]).resolve() == (sim_user_data / "models" / "whisper").resolve()
            _record("11. Whisper user-data model path & no silent downloads", True, time.time() - t0, status_base["source"])
        except Exception as exc:
            _record("11. Whisper user-data model path & no silent downloads", False, time.time() - t0, str(exc))

        # 12. Generated SFX and imported LUTs write to writable user-data, leaving bundle read-only
        t0 = time.time()
        try:
            with _with_env(
                {
                    "AI_VEDITOR_PACKAGED": "1",
                    "AI_VEDITOR_BUNDLE_DIR": str(sim_program_files),
                    "AI_VEDITOR_USER_DATA_DIR": str(sim_user_data),
                }
            ):
                sfx_pack = generate_open_source_sfx_pack(overwrite=True)
                assert sfx_pack and all(p.exists() for p in sfx_pack.values())
                for p in sfx_pack.values():
                    assert (sim_user_data / "assets" / "sound_effects").resolve() in p.resolve().parents
                assert not (sim_program_files / "assets" / "sound_effects").exists()

                lut_tmp = tmp_path / "custom_test.cube"
                lut_tmp.write_text(
                    "LUT_3D_SIZE 2\n0 0 0\n1 0 0\n0 1 0\n1 1 0\n0 0 1\n1 0 1\n0 1 1\n1 1 1\n",
                    encoding="utf-8",
                )
                imported_lut = import_lut(lut_tmp, overwrite=True)
                assert imported_lut.exists()
                assert (sim_user_data / "assets" / "luts").resolve() in imported_lut.resolve().parents
                assert not (sim_program_files / "assets" / "luts" / "custom_test.cube").exists()
            _record("12. Generated SFX & LUTs target writable user data only", True, time.time() - t0, "Bundle untouched")
        except Exception as exc:
            _record("12. Generated SFX & LUTs target writable user data only", False, time.time() - t0, str(exc))

        # 13 & 14. Existing project JSON readable, recovery path & StudioController packaged persistence
        t0 = time.time()
        try:
            from PySide6.QtWidgets import QApplication
            from core.creative_timeline import CreativeProject, load_creative_timeline
            from core.project_manager import default_recovery_dir
            from ui.app_state import StudioController

            app = QApplication.instance() or QApplication([])
            existing_projects = sorted((ROOT / "output" / "projects").glob("*_timeline.json"))
            sample_proj_path = next((p for p in existing_projects if p.name == "sample_30s_ad_timeline.json"), existing_projects[0] if existing_projects else None)

            with _with_env(
                {
                    "AI_VEDITOR_PACKAGED": "1",
                    "AI_VEDITOR_BUNDLE_DIR": str(sim_program_files),
                    "AI_VEDITOR_USER_DATA_DIR": str(sim_user_data),
                }
            ):
                ctrl = StudioController()
                assert ctrl.state_file.resolve() == (sim_user_data / "settings" / "studio_state.json").resolve()
                ctrl.save_preferences()
                assert ctrl.state_file.exists()
                assert default_recovery_dir().resolve() == (sim_user_data / "autosaves").resolve()

                if sample_proj_path and sample_proj_path.exists():
                    loaded = load_creative_timeline(sample_proj_path)
                    assert isinstance(loaded, CreativeProject)
                    info = f"Read {sample_proj_path.name} ({loaded.project_name})"
                else:
                    info = "StudioController state_file & recovery dir verified"
            _record("13-14. Project JSON & StudioController packaged persistence", True, time.time() - t0, info)
        except Exception as exc:
            _record("13-14. Project JSON & StudioController packaged persistence", False, time.time() - t0, str(exc))

    passed = sum(1 for _, ok, _, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\nPhase 14A Summary: {passed}/{total} checks passed.")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(run_all_tests())
