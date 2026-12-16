#!/usr/bin/env python3
"""
Desktop application launcher for AI Video Editor Studio (Phase 13).
Ensures local .venv execution, applies dark NLE theme, and launches StudioMainWindow.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

from config.branding import PRODUCT_FULL_TITLE, PRODUCT_NAME, PRODUCT_ORG_NAME, PRODUCT_TAGLINE

PROJECT_ROOT = Path(__file__).resolve().parent


def _ensure_project_venv() -> None:
    # Skip .venv relaunch completely inside packaged/frozen executables (no Python/repo required).
    if (
        os.environ.get("AI_VEDITOR_PACKAGED", "").strip().lower() in ("1", "true", "yes")
        or getattr(sys, "frozen", False)
        or hasattr(sys, "_MEIPASS")
        or "__compiled__" in globals()
    ):
        return
    if sys.prefix != sys.base_prefix:
        return
    if os.environ.get("_AI_VEDITOR_VENV_HANDOFF") == "1":
        return
    venv_py = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
    if not venv_py.exists():
        venv_py = PROJECT_ROOT / ".venv" / "bin" / "python"
    if venv_py.exists() and Path(sys.executable).resolve() != venv_py.resolve():
        env = os.environ.copy()
        env["_AI_VEDITOR_VENV_HANDOFF"] = "1"
        res = subprocess.run([str(venv_py), str(Path(__file__).resolve()), *sys.argv[1:]], env=env, check=False)
        sys.exit(res.returncode)


_ensure_project_venv()
sys.path.insert(0, str(PROJECT_ROOT))


def _collect_runtime_diagnostics(
    window,
    controller,
    startup_ms: float,
    verify_media_path: Optional[Path] = None,
) -> dict:
    """Collect real runtime diagnostics from the live StudioMainWindow & controller."""
    from PySide6.QtCore import QLibraryInfo, QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from config.runtime_paths import get_bundle_dir, get_ffmpeg_availability, get_user_data_dir, is_packaged_mode

    diag: dict = {
        "packaged_mode": is_packaged_mode(),
        "executable": str(Path(sys.executable).resolve()),
        "exe_argv0": str(Path(sys.argv[0]).resolve()),
        "bundle_dir": str(get_bundle_dir()),
        "user_data_dir": str(get_user_data_dir()),
        "qt_version": QLibraryInfo.version().toString(),
        "qt_platform": QGuiApplication.platformName(),
        "window_visible": bool(window.isVisible()),
        "window_size": [window.width(), window.height()],
        "startup_ms": round(startup_ms, 2),
        "gemini_allow_api": bool(controller.engine_settings.gemini_allow_api),
        "status_hw_pill": window.status_hw_pill.text(),
        "status_ai_pill": window.status_ai_pill.text(),
        "ffmpeg": get_ffmpeg_availability(),
        "bundled_assets": {
            "sfx_pop": (controller.engine_settings.assets_dir / "sound_effects" / "sfx_pop.wav").is_file(),
            "golden_punch_lut": (controller.engine_settings.assets_dir / "luts" / "golden_punch.cube").is_file(),
            "bgm_bed": (controller.engine_settings.music_dir / "commercial_120bpm_bed.wav").is_file(),
        },
        "qt_multimedia": {},
    }

    try:
        probe_player = QMediaPlayer()
        probe_audio = QAudioOutput()
        probe_player.setAudioOutput(probe_audio)
        diag["qt_multimedia"] = {
            "loaded": True,
            "playback_state": str(probe_player.playbackState()),
        }
        probe_player.stop()
        probe_audio.deleteLater()
        probe_player.deleteLater()
    except Exception as exc:
        diag["qt_multimedia"] = {"loaded": False, "error": str(exc)}

    try:
        import ctypes
        from ctypes import wintypes
        if os.name == "nt":
            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]
            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            h = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.kernel32.K32GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                diag["rss_mb"] = round(pmc.WorkingSetSize / (1024 * 1024), 2)
                diag["peak_rss_mb"] = round(pmc.PeakWorkingSetSize / (1024 * 1024), 2)

            ft_create, ft_exit, ft_kern, ft_user = (
                wintypes.FILETIME(),
                wintypes.FILETIME(),
                wintypes.FILETIME(),
                wintypes.FILETIME(),
            )
            if ctypes.windll.kernel32.GetProcessTimes(
                h, ctypes.byref(ft_create), ctypes.byref(ft_exit), ctypes.byref(ft_kern), ctypes.byref(ft_user)
            ):
                k_ms = ((ft_kern.dwHighDateTime << 32) | ft_kern.dwLowDateTime) / 10000.0
                u_ms = ((ft_user.dwHighDateTime << 32) | ft_user.dwLowDateTime) / 10000.0
                diag["cpu_time_ms"] = round(k_ms + u_ms, 2)
    except Exception:
        pass

    # Exercise offline AI proposal + project save/reopen inside active controller
    try:
        from core.ai_assistant import plan_ai_edits
        from core.creative_timeline import load_creative_timeline, save_creative_timeline

        proj = controller.active_project or controller.new_project(project_name="portable_diag_proj")
        ai_plan = plan_ai_edits(
            "Make captions larger and apply warm food color look",
            project=proj,
            allow_api=False,
        )
        diag["offline_ai"] = {
            "mode": ai_plan.source_mode,
            "actions_count": len(ai_plan.actions),
        }
        diag_proj_file = controller.engine_settings.projects_dir / "portable_diag_save.json"
        save_creative_timeline(proj, diag_proj_file, overwrite=True)
        reopened = load_creative_timeline(diag_proj_file)
        diag["project_save_reopen_ok"] = reopened.project_name == proj.project_name
    except Exception as exc:
        diag["project_save_reopen_ok"] = False
        diag["offline_ai_error"] = str(exc)

    # Optional external FFmpeg workflow verification (import, preview playback, timeline, audio, H264/H265/CPU/NVENC, ffprobe)
    if verify_media_path is not None and Path(verify_media_path).is_file():
        wf: dict = {"media_path": str(verify_media_path)}
        try:
            from core.audio import extract_audio
            from core.creative_engine import render_creative_project
            from core.creative_timeline import AudioTrackSpec, MediaBinAsset, TimelineTrackSpec
            from core.export_manager import audit_rendered_video
            from core.metadata import extract_metadata
            from core.preview import generate_video_preview
            from core.sound_design import mix_layered_audio
            from ui.timeline.timeline_model import TimelineModel

            src = Path(verify_media_path).resolve()
            meta = extract_metadata(src)
            wf["import_metadata"] = {
                "width": meta.video.width if meta.video else None,
                "height": meta.video.height if meta.video else None,
                "duration": meta.duration_seconds,
                "has_audio": meta.has_audio,
            }

            proxy = generate_video_preview(src, height=360, overwrite=True, show_progress=False)
            wf["proxy_exists"] = proxy.exists()

            # Load proxy in live Program Monitor to exercise Qt Multimedia playback
            window.monitor_panel.player.setSource(QUrl.fromLocalFile(str(proxy.resolve())))
            window.monitor_panel.player.play()
            from PySide6.QtWidgets import QApplication
            QApplication.processEvents()
            wf["monitor_source_loaded"] = not window.monitor_panel.player.source().isEmpty()
            window.monitor_panel.player.stop()

            # Timeline edit inside live TimelineModel (insert, split, approve)
            wf_proj = controller.new_project(project_name="portable_wf_test")
            tmodel = TimelineModel()
            tmodel.bind_project(wf_proj)
            bin_asset = MediaBinAsset(
                id=1,
                file_path=src,
                file_name=src.name,
                media_type="video",
                duration_seconds=meta.duration_seconds,
                width=meta.video.width if meta.video else 1920,
                height=meta.video.height if meta.video else 1080,
                fps=meta.video.fps if meta.video else 30.0,
                has_audio=meta.has_audio,
            )
            tmodel.add_asset_to_track(bin_asset, "V1", 0.0)
            tmodel.set_playhead(min(1.0, max(0.3, meta.duration_seconds * 0.4)))
            split_cnt = tmodel.split_at_playhead()
            wf["timeline_clips_after_split"] = len(tmodel.project.clips)
            wf["timeline_split_ok"] = split_cnt >= 1

            # Audio extraction & mastering
            wav_out = extract_audio(src, audio_format="wav", overwrite=True)
            bgm = controller.engine_settings.music_dir / "commercial_120bpm_bed.wav"
            tracks = (
                [AudioTrackSpec(id=1, source_path=bgm, label="bed", track_type="music", start_sec=0.0, gain=0.4)]
                if bgm.is_file()
                else []
            )
            mixed_rep = mix_layered_audio(proxy, audio_tracks=tracks, overwrite=True)
            wf["audio_processing_ok"] = wav_out.exists() and mixed_rep.output_file.exists()

            wf_proj.approval_status = "APPROVED"

            # CPU H.264 fallback test (prefer_nvenc = False)
            h264_cpu_out = controller.engine_settings.exports_dir / "portable_h264_cpu.mp4"
            render_creative_project(
                wf_proj,
                aspect_ratio="16:9",
                quality="720p",
                approved=True,
                video_codec="h264",
                prefer_nvenc=False,
                output_path=h264_cpu_out,
                overwrite=True,
            )
            audit_cpu = audit_rendered_video(h264_cpu_out, quality="720p", expected_width=1280, expected_height=720)
            wf["h264_cpu"] = {"passed": audit_cpu.passed_audit, "codec": extract_metadata(h264_cpu_out).video.codec_name}

            # Hardware NVENC H.264 test when available
            if controller.engine_settings.is_nvenc_available():
                h264_nv_out = controller.engine_settings.exports_dir / "portable_h264_nvenc.mp4"
                render_creative_project(
                    wf_proj,
                    aspect_ratio="16:9",
                    quality="720p",
                    approved=True,
                    video_codec="h264",
                    prefer_nvenc=True,
                    output_path=h264_nv_out,
                    overwrite=True,
                )
                audit_nv = audit_rendered_video(h264_nv_out, quality="720p", expected_width=1280, expected_height=720)
                wf["h264_nvenc"] = {"passed": audit_nv.passed_audit, "codec": extract_metadata(h264_nv_out).video.codec_name}
            else:
                wf["h264_nvenc"] = {"skipped": "NVENC not detected"}

            # H.265 export test
            h265_out = controller.engine_settings.exports_dir / "portable_h265.mp4"
            render_creative_project(
                wf_proj,
                aspect_ratio="16:9",
                quality="720p",
                approved=True,
                video_codec="h265",
                prefer_nvenc=True,
                output_path=h265_out,
                overwrite=True,
            )
            audit_265 = audit_rendered_video(h265_out, quality="720p", expected_width=1280, expected_height=720)
            wf["h265"] = {"passed": audit_265.passed_audit, "codec": extract_metadata(h265_out).video.codec_name}
        except Exception as exc:
            wf["error"] = f"{type(exc).__name__}: {exc}"
        diag["workflow"] = wf

    return diag


def launch_studio(
    project_path: Optional[Path] = None,
    *,
    auto_close_ms: Optional[int] = None,
    screenshot_path: Optional[Path] = None,
    diagnostic_json_path: Optional[Path] = None,
    verify_media_path: Optional[Path] = None,
) -> int:
    """Create QApplication, mount StudioMainWindow, optionally load a project, and enter Qt event loop."""
    import json
    import time
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtWidgets import QApplication

    from ui.app_state import StudioController
    from ui.main_window import StudioMainWindow
    from ui.theme import apply_studio_theme

    t_start = time.perf_counter()
    if QApplication.instance() is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(PRODUCT_NAME)
    app.setApplicationDisplayName(PRODUCT_FULL_TITLE)
    app.setOrganizationName(PRODUCT_ORG_NAME)
    apply_studio_theme(app)

    controller = StudioController()
    window = StudioMainWindow(controller=controller, prompt_on_close=auto_close_ms is None)

    if project_path is not None and Path(project_path).exists():
        controller.open_project(Path(project_path))
    elif (
        controller.preferences.last_opened_project
        and Path(controller.preferences.last_opened_project).exists()
    ):
        controller.open_project(Path(controller.preferences.last_opened_project))

    window.show()
    app.processEvents()
    startup_ms = (time.perf_counter() - t_start) * 1000.0

    def _run_diag() -> None:
        if diagnostic_json_path is None:
            return
        app.processEvents()
        payload = _collect_runtime_diagnostics(
            window,
            controller,
            startup_ms=startup_ms,
            verify_media_path=verify_media_path,
        )
        out_j = Path(diagnostic_json_path)
        controller.engine_settings.assert_safe_destination(out_j)
        out_j.parent.mkdir(parents=True, exist_ok=True)
        out_j.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if screenshot_path is not None:
        out_png = Path(screenshot_path)
        controller.engine_settings.assert_safe_destination(out_png)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        capture_delay = min(300, max(80, int(auto_close_ms) // 2)) if auto_close_ms else 250

        def _capture() -> None:
            app.processEvents()
            window.grab().save(str(out_png))

        QTimer.singleShot(capture_delay, _capture)

    if diagnostic_json_path is not None:
        def _run_diag_then_maybe_close() -> None:
            _run_diag()
            if auto_close_ms is not None:
                QTimer.singleShot(max(150, min(600, int(auto_close_ms))), window.close)

        QTimer.singleShot(200, _run_diag_then_maybe_close)
    elif auto_close_ms is not None:
        QTimer.singleShot(int(auto_close_ms), window.close)

    return app.exec()


def main() -> int:
    parser = argparse.ArgumentParser(description=f"Launch {PRODUCT_NAME} ({PRODUCT_TAGLINE}) Desktop Application")
    parser.add_argument("--project", "-p", default=None, help="Optional CreativeProject timeline JSON to open")
    parser.add_argument("--screenshot", default=None, help="Optional output PNG path for studio window snapshot")
    parser.add_argument("--diagnostic-json", default=None, help="Optional JSON telemetry path for startup diagnostics")
    parser.add_argument("--verify-media", default=None, help="Optional media file path for external workflow check")
    parser.add_argument("--auto-close-ms", type=int, default=None, help="Auto-close window after N milliseconds")
    args = parser.parse_args()
    return launch_studio(
        project_path=Path(args.project) if args.project else None,
        auto_close_ms=args.auto_close_ms,
        screenshot_path=Path(args.screenshot) if args.screenshot else None,
        diagnostic_json_path=Path(args.diagnostic_json) if args.diagnostic_json else None,
        verify_media_path=Path(args.verify_media) if args.verify_media else None,
    )


if __name__ == "__main__":
    sys.exit(main())
