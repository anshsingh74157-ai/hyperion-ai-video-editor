"""
Subphase 13F Verification Suite: Professional Export & Project Management.
Tests all 20 items from 13F.9 plus the 13F.10 real 30-second commercial acceptance workflow
inside StudioMainWindow (queued 16:9 1080p & 9:16 1080p exports, progress/ETA tracking,
cancel/retry, H.264/H.265/NVENC+CPU fallback, Save/Save As/Rename/Duplicate/Recent/Relink,
Autosave snapshots/Crash recovery, Packaging+ZIP, QC audit, UI responsiveness,
Close/Reopen persistence, and raw media SHA-256 integrity).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config.settings import get_settings
from core.creative_timeline import (
    CreativeProject,
    TimelineClip,
    load_creative_timeline,
    save_creative_timeline,
)
from core.export_manager import (
    ExportConfig,
    audit_rendered_video,
    detect_missing_media,
    export_verified_production,
    package_project,
    relink_media,
    validate_export_config,
)
from core.ffmpeg_runner import FFmpegRunner
from core.metadata import extract_metadata
from core.project_manager import (
    discover_projects,
    duplicate_project_file,
    mark_session_active,
    was_session_unclean,
)
from ui.app_state import StudioController
from ui.dialogs.export_dialog import ExportDialog
from ui.main_window import StudioMainWindow
from ui.widgets.render_queue_panel import _fmt_duration
from tests.test_phase9_modules import get_python_process_memory_mb

PASS_COUNT = 0
FAIL_COUNT = 0
RESULTS: list[tuple[str, bool, str, float]] = []


def record(name: str, ok: bool, detail: str, elapsed: float) -> None:
    global PASS_COUNT, FAIL_COUNT
    if ok:
        PASS_COUNT += 1
        tag = "PASS"
    else:
        FAIL_COUNT += 1
        tag = "FAIL"
    RESULTS.append((name, ok, detail, elapsed))
    print(f"[{tag}] {name} ({elapsed:.2f}s) -> {detail}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run_until(app: QApplication, predicate, timeout_sec: float = 120.0) -> tuple[bool, int]:
    """Pump Qt event loop cleanly while measuring heartbeat ticks to prove UI responsiveness."""
    ticks = 0
    timer = QTimer()
    timer.setInterval(20)

    def _on_tick() -> None:
        nonlocal ticks
        ticks += 1

    timer.timeout.connect(_on_tick)
    timer.start()
    deadline = time.monotonic() + timeout_sec
    try:
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return True, ticks
            time.sleep(0.015)
        return bool(predicate()), ticks
    finally:
        timer.stop()


def make_short_test_clip(out_path: Path, width: int = 1280, height: int = 720, dur: float = 2.0) -> Path:
    runner = FFmpegRunner()
    runner.run_ffmpeg(
        [
            "-f", "lavfi", "-i", f"testsrc=size={width}x{height}:rate=30:duration={dur}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={dur}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(out_path),
        ],
        description=f"Generate short synthetic {width}x{height} clip",
    )
    return out_path


def run_suite() -> int:
    settings = get_settings()
    app = QApplication.instance() or QApplication([])

    raw_files = sorted([p for p in settings.input_dir.iterdir() if p.is_file()])
    raw_hashes_before = {p: sha256_file(p) for p in raw_files}
    peak_mb = get_python_process_memory_mb()["peak_rss_mb"]

    ad_proj_src = settings.projects_dir / "sample_30s_ad_timeline.json"
    real1 = settings.input_dir / "real_sample_1.mp4"
    real2 = settings.input_dir / "real_sample_2.mp4"
    if not real1.exists() or not ad_proj_src.exists():
        print("[FAIL] Missing required real footage or sample_30s_ad_timeline.json")
        return 1

    temp_parent = settings.output_dir / "temp"
    temp_parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="p13f_test_", dir=str(temp_parent)) as td:
        tmp = Path(td)
        state_file = tmp / "studio_state_13f.json"
        rec_dir = tmp / "recovery"
        pkg_dest = tmp / "packaged"
        exp_dir = tmp / "exports"
        exp_dir.mkdir(parents=True, exist_ok=True)

        controller = StudioController(state_file=state_file)
        controller.preferences.autosave_dir = str(rec_dir)
        controller.preferences.default_exports_dir = str(exp_dir)
        controller.save_preferences()

        win = StudioMainWindow(controller=controller, restore_layout=False, prompt_on_close=False)
        win.resize(1360, 820)

        # ---- Prepare short fast 2.5s test project from real_sample_1.mp4 for unit export tests ----
        short_proj = CreativeProject(
            project_name="p13f_short_unit",
            aspect_ratio="16:9",
            quality="1080p",
            fps=30.0,
            clips=[TimelineClip(id=1, source_path=real1, start_in=0.0, end_in=2.2)],
            approval_status="APPROVED",
        )
        short_proj_path = tmp / "p13f_short_unit.json"
        save_creative_timeline(short_proj, path=short_proj_path, overwrite=True)

        # ---- 1. Export Dialog Settings & Validation + Upscale Guard ----
        t0 = time.perf_counter()
        dlg = ExportDialog(short_proj, preferences=controller.preferences)
        dlg.preset_combo.setCurrentText("Instagram Reels")
        cfg_reels = dlg.build_export_config()
        # Check low-res clip blocked from 4K without allow_upscale
        low_clip = make_short_test_clip(tmp / "low_640x360.mp4", width=640, height=360, dur=1.5)
        low_proj = CreativeProject(
            project_name="low_src",
            clips=[TimelineClip(id=1, source_path=low_clip, start_in=0.0, end_in=1.5)],
            approval_status="APPROVED",
        )
        ok_up, _w, errs_up = validate_export_config(
            low_proj, ExportConfig(aspect_ratio="16:9", quality="4k", allow_upscale=False)
        )
        dlg_ok = (
            cfg_reels.aspect_ratio == "9:16"
            and cfg_reels.resolve_dimensions() == (1080, 1920)
            and (not ok_up and any("Upscaling blocked" in e for e in errs_up))
        )
        dlg.close()
        record("1. Export Dialog Presets, Settings & Upscale Validation", dlg_ok, f"reels={cfg_reels.resolve_dimensions()}, upscale_blocked={not ok_up}", time.perf_counter() - t0)

        # ---- 2, 5, 17. Short Real Export: 1080p 16:9 H.264 + NVENC/Quality Audit ----
        t0 = time.perf_counter()
        cfg_h264 = ExportConfig(
            aspect_ratio="16:9", quality="1080p", fps=30.0, video_codec="h264",
            prefer_nvenc=True, output_dir=exp_dir, filename="unit_16x9_1080p_h264.mp4", overwrite=True,
        )
        aud_h264 = export_verified_production(short_proj, approved=True, export_config=cfg_h264)
        h264_ok = aud_h264.passed_audit and aud_h264.resolution_str == "1920x1080" and aud_h264.video_codec == "h264"
        record("2/5/17. 1080p 16:9 H.264 Export & QC Audit", h264_ok, f"res={aud_h264.resolution_str}, v={aud_h264.video_codec}, sync={aud_h264.av_sync_diff_sec:.3f}s", time.perf_counter() - t0)

        # ---- 6 & 7. H.265 Export + CPU Fallback ----
        t0 = time.perf_counter()
        cfg_h265_cpu = ExportConfig(
            aspect_ratio="16:9", quality="720p", fps=30.0, video_codec="h265",
            prefer_nvenc=False, output_dir=exp_dir, filename="unit_720p_h265_cpu.mp4", overwrite=True,
        )
        aud_h265 = export_verified_production(short_proj, approved=True, export_config=cfg_h265_cpu)
        cpu_args = settings.get_video_encoder_args(codec="h264", prefer_nvenc=False)
        hevc_ok = (
            aud_h265.passed_audit
            and aud_h265.resolution_str == "1280x720"
            and aud_h265.video_codec in ("hevc", "h265")
            and "libx264" in cpu_args
        )
        record("6/7. H.265 Encoding & CPU Fallback Verification", hevc_ok, f"res={aud_h265.resolution_str}, v={aud_h265.video_codec}, cpuFallback={cpu_args[1]}", time.perf_counter() - t0)

        # ---- 8, 9, 10, 18. Render Queue Progress, Cancel (no .partial corruption), Retry & Responsiveness ----
        t0 = time.perf_counter()
        win.open_project_work = None
        progress_samples: list[tuple[float, str, float, object]] = []
        win.render_queue_manager.job_updated.connect(
            lambda jid: (
                lambda j: progress_samples.append((j.progress_pct, j.stage, j.elapsed_sec, j.eta_sec))
                if j and j.status == "Rendering" else None
            )(win.render_queue_manager.get_job(jid))
        )

        # Enqueue one longer job to cancel mid-flight cleanly
        real_long = settings.input_dir / "real_long_sample.mp4"
        cancel_proj = CreativeProject(
            project_name="cancel_test",
            clips=[TimelineClip(id=1, source_path=real_long, start_in=0.0, end_in=25.0)],
            approval_status="APPROVED",
        )
        cfg_cancel = ExportConfig(
            aspect_ratio="16:9", quality="720p", fps=30.0, video_codec="h264", prefer_nvenc=False,
            output_dir=exp_dir, filename="should_not_exist_canceled.mp4", overwrite=True,
        )
        job_c = win.render_queue_manager.enqueue(cancel_proj, cfg_cancel, approved=True, auto_start=True)
        seen_rendering, _ = run_until(app, lambda: job_c.status == "Rendering" and len(progress_samples) >= 1, timeout_sec=15.0)
        win.render_queue_manager.cancel_job(job_c.job_id)
        done_cancel, cancel_ticks = run_until(
            app, lambda: job_c.status in ("Canceled", "Completed", "Failed") and not win.render_queue_manager.is_rendering(), timeout_sec=30.0
        )
        cancel_status = job_c.status
        partial_leftovers = list(exp_dir.glob("*.partial*"))
        no_corrupt_out = not (exp_dir / "should_not_exist_canceled.mp4").exists()

        # Also test Queue retry on canceled job (with short 2s clip so retry completes rapidly)
        job_c.project_snapshot["clips"][0]["source_path"] = str(real1)
        job_c.project_snapshot["clips"][0]["end_in"] = 2.0
        win.render_queue_manager.retry_job(job_c.job_id, auto_start=True)
        done_retry, retry_ticks = run_until(app, lambda: job_c.status in ("Completed", "Failed"), timeout_sec=60.0)
        q_ok = (
            seen_rendering
            and done_cancel
            and cancel_status == "Canceled"
            and no_corrupt_out
            and not partial_leftovers
            and done_retry
            and job_c.status == "Completed"
            and (cancel_ticks + retry_ticks) >= 10
            and len(progress_samples) >= 2
        )
        record(
            "8/9/10/18. Render Queue Progress, Safe Cancel, Retry & UI Responsiveness",
            q_ok,
            f"cancelStatus={cancel_status}, noCorrupt={no_corrupt_out}, noPartial={len(partial_leftovers)==0}, retried={job_c.status}, samples={len(progress_samples)}, uiTicks={cancel_ticks+retry_ticks}",
            time.perf_counter() - t0,
        )

        # ---- 11, 12. Save, Save As, Rename, Duplicate & Recent Project Search/Remove ----
        t0 = time.perf_counter()
        controller.open_project(short_proj_path)
        save_as_path = tmp / "p13f_saved_as.json"
        controller.save_project_as(save_as_path)
        renamed_path = controller.rename_active_project("p13f_renamed_proj")
        dup_proj, dup_path = controller.duplicate_active_project("p13f_dup_proj")
        found_rows = discover_projects(recent_paths=controller.preferences.recent_projects, extra_dirs=[tmp], query="p13f_dup")
        controller.remove_recent_project(dup_path)
        save_ok = (
            save_as_path.exists()
            and renamed_path.exists()
            and dup_path.exists()
            and any(r["project_name"] == "p13f_dup_proj" for r in found_rows)
            and str(dup_path.resolve()) not in controller.preferences.recent_projects
            and real1.exists()
        )
        record("11/12. Save, Save As, Rename, Duplicate & Recent Management", save_ok, f"foundDup={len(found_rows)}, rawIntact={real1.exists()}", time.perf_counter() - t0)

        # ---- 13, 14. Autosave Snapshots, Crash Recovery & Interrupted Render Recovery ----
        t0 = time.perf_counter()
        controller.mark_dirty(True)
        snap1 = controller.create_autosave_snapshot()
        assert snap1 is not None and snap1.exists()
        # Mutate in-memory project, then restore snapshot
        controller.active_project.project_name = "mutated_unsaved_temp"
        restored_proj = controller.restore_snapshot(snap1)
        mark_session_active(True, recovery_dir=rec_dir)
        unclean = was_session_unclean(rec_dir)
        mark_session_active(False, recovery_dir=rec_dir)
        # Interrupted queue job restore
        win.render_queue_manager.pause()
        paused_job = win.render_queue_manager.enqueue(short_proj, cfg_h264, approved=True, auto_start=False)
        win.render_queue_manager._persist_state()
        win2_mgr = win.render_queue_manager.__class__(recovery_dir=rec_dir)
        restored_q_cnt = win2_mgr.restore_interrupted_jobs()
        win.render_queue_manager.remove_job(paused_job.job_id)
        rec_ok = (
            snap1.exists()
            and restored_proj.project_name == "p13f_renamed_proj"
            and unclean
            and not was_session_unclean(rec_dir)
            and restored_q_cnt >= 1
        )
        record("13/14. Autosave Snapshots, Crash Sentinel & Interrupted Queue Recovery", rec_ok, f"snap={snap1.name}, restoredJobs={restored_q_cnt}", time.perf_counter() - t0)

        # ---- 15. Missing Media Warning & Relinking ----
        t0 = time.perf_counter()
        moved_dir = tmp / "relocated_media"
        moved_dir.mkdir(parents=True, exist_ok=True)
        temp_clip = make_short_test_clip(tmp / "old_loc.mp4", width=1280, height=720, dur=1.2)
        new_loc = shutil.move(str(temp_clip), str(moved_dir / "relocated_clip.mp4"))
        miss_proj = CreativeProject(
            project_name="missing_test",
            clips=[TimelineClip(id=1, source_path=temp_clip, start_in=0.0, end_in=1.2)],
        )
        controller.active_project = miss_proj
        detected = controller.get_missing_media()
        relinked_cnt = controller.relink_missing_media({str(temp_clip): Path(new_loc)})
        after_missing = controller.get_missing_media()
        relink_ok = len(detected) == 1 and relinked_cnt >= 1 and len(after_missing) == 0
        record("15. Missing Media Detection & Non-Silent Relinking", relink_ok, f"missingBefore={len(detected)}, relinked={relinked_cnt}, after={len(after_missing)}", time.perf_counter() - t0)

        # ---- 16 & Custom Audit Fail Check (17b) ----
        t0 = time.perf_counter()
        pkg_info = package_project(short_proj, destination_dir=pkg_dest, create_zip=True, overwrite=True)
        pkg_proj_reloaded = load_creative_timeline(pkg_info["project_file"])
        # Verify QC fails on intentionally mismatched dimensions / missing file
        bad_aud = audit_rendered_video(aud_h265.file_path, project=short_proj, expected_width=1920, expected_height=1080)
        pkg_ok = (
            Path(pkg_info["zip_path"]).exists()
            and len(pkg_info["assets_copied"]) >= 1
            and Path(pkg_proj_reloaded.clips[0].source_path).exists()
            and (not bad_aud.passed_audit and len(bad_aud.audit_errors) >= 1)
        )
        record("16/17b. Portable Packaging + ZIP & Strict QC Failure Gate", pkg_ok, f"zip={Path(pkg_info['zip_path']).name}, badAuditBlocked={not bad_aud.passed_audit}", time.perf_counter() - t0)

        # ---- 13F.10 REAL-WORLD 30s COMMERCIAL ACCEPTANCE TEST (3, 4, 1080p, 16:9, 9:16, Save/Close/Reopen) ----
        t0 = time.perf_counter()
        ad_copy_path = tmp / "acceptance_30s_commercial.json"
        shutil.copy2(ad_proj_src, ad_copy_path)
        ad_proj = controller.open_project(ad_copy_path)
        ad_proj.approval_status = "APPROVED"
        controller.save_project()

        out_16_path = settings.exports_dir / "phase13f_acceptance_16x9_1080p.mp4"
        out_9_path = settings.exports_dir / "phase13f_acceptance_9x16_1080p.mp4"

        cfg_acc_16 = ExportConfig(
            preset_name="YouTube 1080p",
            aspect_ratio="16:9",
            quality="1080p",
            fps=30.0,
            video_codec="h264",
            prefer_nvenc=True,
            audio_codec="aac",
            audio_bitrate="192k",
            sample_rate=48000,
            output_dir=settings.exports_dir,
            filename=out_16_path.name,
            overwrite=True,
        )
        cfg_acc_9 = ExportConfig(
            preset_name="Instagram Reels",
            aspect_ratio="9:16",
            quality="1080p",
            fps=30.0,
            video_codec="h264",
            prefer_nvenc=True,
            audio_codec="aac",
            audio_bitrate="192k",
            sample_rate=48000,
            output_dir=settings.exports_dir,
            filename=out_9_path.name,
            overwrite=True,
        )
        j16 = win.render_queue_manager.enqueue(ad_proj, cfg_acc_16, approved=True, project_file_path=ad_copy_path, auto_start=False)
        j9 = win.render_queue_manager.enqueue(ad_proj, cfg_acc_9, approved=True, project_file_path=ad_copy_path, auto_start=False)
        win.render_queue_manager.start()

        acc_done, acc_ticks = run_until(
            app,
            lambda: j16.status in ("Completed", "Failed") and j9.status in ("Completed", "Failed"),
            timeout_sec=300.0,
        )
        win.save_layout()
        controller.save_project()
        acc_pkg = package_project(ad_proj, destination_dir=pkg_dest, create_zip=True, overwrite=True)

        # Save -> Close -> Reopen fresh StudioMainWindow & verify restored project + state
        win.close()
        app.processEvents()

        ctrl_reopen = StudioController(state_file=state_file)
        win_reopen = StudioMainWindow(controller=ctrl_reopen, restore_layout=True, prompt_on_close=False)
        reopened_proj = ctrl_reopen.open_project(ad_copy_path)

        a16 = j16.audit_report
        a9 = j9.audit_report
        acc_ok = (
            acc_done
            and a16 is not None and a16.passed_audit
            and a16.resolution_str == "1920x1080" and 25.0 <= a16.duration_seconds <= 40.0
            and a9 is not None and a9.passed_audit
            and a9.resolution_str == "1080x1920" and 25.0 <= a9.duration_seconds <= 40.0
            and reopened_proj.project_name == ad_proj.project_name
            and len(reopened_proj.clips) == len(ad_proj.clips)
            and Path(acc_pkg["zip_path"]).exists()
            and acc_ticks > 20
        )
        record(
            "3/4/19/20 & 13F.10. 30s Commercial Queued 16:9+9:16 1080p Exports, Reopen & Package",
            acc_ok,
            (
                f"16:9={a16.resolution_str if a16 else 'None'} ({a16.duration_seconds if a16 else 0}s, sync={a16.av_sync_diff_sec if a16 else 0:.3f}s) | "
                f"9:16={a9.resolution_str if a9 else 'None'} ({a9.duration_seconds if a9 else 0}s, sync={a9.av_sync_diff_sec if a9 else 0:.3f}s) | "
                f"reopenClips={len(reopened_proj.clips)} | uiTicks={acc_ticks}"
            ),
            time.perf_counter() - t0,
        )

        # ---- 19. Original Media SHA-256 Integrity & Peak RAM Telemetry ----
        t0 = time.perf_counter()
        peak_mb = max(peak_mb, get_python_process_memory_mb()["peak_rss_mb"])
        hashes_ok = all(sha256_file(p) == h for p, h in raw_hashes_before.items())
        record(
            "19. Original Footage SHA-256 Integrity & Memory Telemetry",
            hashes_ok,
            f"SHA-256 unchanged={hashes_ok} ({len(raw_hashes_before)} files) | Peak RSS={peak_mb:.1f} MB",
            time.perf_counter() - t0,
        )

        win_reopen.close()
        app.processEvents()

    print("=" * 72)
    print(f"SUBPHASE 13F RESULT: {PASS_COUNT}/{PASS_COUNT + FAIL_COUNT} Passed ({FAIL_COUNT} Failed)")
    print("=" * 72)
    return 0 if FAIL_COUNT == 0 else 1


if __name__ == "__main__":
    sys.exit(run_suite())
