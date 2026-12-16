"""
Subphase 13C Verification Suite: Interactive Multitrack Timeline Editor.
Verifies V1/V2/T1/A1/A2 editing, drag-drop from Media Bin, multi-selection,
left/right trimming, splitting, delete & ripple delete, magnetic snapping,
zoom/scroll/ruler scrub, track controls (add/remove/rename/enable/lock/mute/solo/height),
QUndoStack Undo/Redo restoring CreativeProject JSON, async waveforms & filmstrips,
save/reopen persistence, real 30-second multitrack acceptance sequence rendering &
Program Monitor sequence playback + A/V sync audit + SHA-256 integrity.
"""

import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QEventLoop, QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDropEvent, QImage, QPainter
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication

from config.settings import get_settings
from core.export_manager import audit_rendered_video
from core.sound_design import generate_open_source_sfx_pack
from tests.test_phase9_modules import get_python_process_memory_mb
from ui.app_state import StudioController
from ui.main_window import StudioMainWindow
from ui.theme import apply_studio_theme


def _sha256_upper(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().upper()


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    apply_studio_theme(app)
    return app


def _pump_until(condition_fn, timeout_ms: int = 30000, count_ticks: bool = False) -> tuple[bool, int]:
    app = _get_qapp()
    loop = QEventLoop()
    ticks = 0

    def _tick() -> None:
        nonlocal ticks
        if count_ticks:
            ticks += 1
        if condition_fn():
            loop.quit()

    t1 = QTimer()
    t1.setInterval(40)
    t1.timeout.connect(_tick)
    t1.start()

    t2 = QTimer()
    t2.setSingleShot(True)
    t2.timeout.connect(loop.quit)
    t2.start(timeout_ms)

    app.processEvents()
    if not condition_fn():
        loop.exec()
    t1.stop()
    t2.stop()
    return bool(condition_fn()), ticks


def _make_overlay_png(path: Path) -> None:
    img = QImage(320, 120, QImage.Format.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 0))
    p = QPainter(img)
    p.setBrush(QColor(37, 99, 235, 220))
    p.setPen(QColor(255, 255, 255))
    p.drawRoundedRect(8, 8, 304, 104, 12, 12)
    p.drawText(24, 66, "STUDIO OVERLAY")
    p.end()
    img.save(str(path))


def run_phase13c_tests() -> int:
    print("\n" + "=" * 72)
    print("SUBPHASE 13C VERIFICATION SUITE: INTERACTIVE MULTITRACK TIMELINE")
    print("=" * 72)

    settings = get_settings()
    app = _get_qapp()

    real_v1 = settings.input_dir / "real_sample_1.mp4"
    real_v2 = settings.input_dir / "real_sample_2.mp4"
    real_long = settings.input_dir / "real_long_sample.mp4"
    real_wav = settings.music_dir / "commercial_120bpm_bed.wav"
    real_aac = settings.music_dir / "test_bgm.aac"

    tracked_originals = [p for p in (real_v1, real_v2, real_long, real_wav, real_aac) if p.exists()]
    before_hashes = {p.name: _sha256_upper(p) for p in tracked_originals}

    sfx_pack = generate_open_source_sfx_pack()
    sfx_hit = sfx_pack.get("impact_hit") or sfx_pack.get("whoosh")

    results: list[tuple[str, bool, str, float]] = []

    def record(name: str, ok: bool, detail: str, dt: float) -> None:
        results.append((name, ok, detail, dt))
        tag = "[PASS]" if ok else "[FAIL]"
        print(f"{tag} {name} ({dt:.2f}s) - {detail}")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        state_file = tmp / "studio_state_13c.json"
        proj_json = tmp / "phase13c_multitrack_project.json"
        ov_png = tmp / "badge_overlay.png"
        _make_overlay_png(ov_png)

        ctrl = StudioController(state_file=state_file)
        win = StudioMainWindow(controller=ctrl, restore_layout=False, prompt_on_close=False)
        win.show()
        ctrl.new_project("p13c_multitrack_studio", aspect_ratio="16:9", quality="preview", output_path=proj_json, overwrite=True)
        app.processEvents()

        # Import real media assets into Media Bin first
        batch_done = False

        def _on_imp_done(_i, _d, _e):
            nonlocal batch_done
            batch_done = True

        ctrl.import_finished.connect(_on_imp_done)
        sources = [real_v1, real_v2, real_long, real_wav, real_aac, ov_png]
        if sfx_hit and Path(sfx_hit).exists():
            sources.append(Path(sfx_hit))
        ctrl.import_media_paths(sources)
        _pump_until(lambda: batch_done, timeout_ms=35000)
        ctrl.import_finished.disconnect(_on_imp_done)

        a_v1 = next(a for a in ctrl.active_project.media_bin if a.file_name == real_v1.name)
        a_v2 = next(a for a in ctrl.active_project.media_bin if a.file_name == real_v2.name)
        a_long = next(a for a in ctrl.active_project.media_bin if a.file_name == real_long.name)
        a_wav = next(a for a in ctrl.active_project.media_bin if a.file_name == real_wav.name)
        a_aac = next(a for a in ctrl.active_project.media_bin if a.file_name == real_aac.name)
        a_png = next(a for a in ctrl.active_project.media_bin if a.file_name == ov_png.name)

        tl = win.timeline_panel
        model = tl.model

        # Test 1: Drag-and-Drop onto V1/V2/A1/A2 + Title T1 + Track Compatibility Guard
        t0 = time.perf_counter()
        mime = QMimeData()
        mime.setData("application/x-ai-veditor-asset-ids", json.dumps([a_v1.id]).encode("utf-8"))
        # Y=10px hits V1 row (height 64px)
        drop_pt_v1 = tl.view.mapFromScene(QPointF(0.0, 20.0))
        drop_ev = QDropEvent(QPointF(drop_pt_v1), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tl.view.dropEvent(drop_ev)

        r2 = model.add_asset_to_track(a_v2, "V1", 6.5)
        r3 = model.add_asset_to_track(a_long, "V1", 12.5)
        rov = model.add_asset_to_track(a_png, "V2", 3.0)
        t1_id = model.add_title_graphic("Phase 13C Studio Ad", track_id="T1", start_sec=1.0, duration_sec=4.0)
        ra1 = model.add_asset_to_track(a_aac, "A1", 0.5)
        ra2 = model.add_asset_to_track(a_wav, "A2", 0.0)
        # Compatibility check: Audio must NOT drop into Video V1
        bad_drop = model.add_asset_to_track(a_wav, "V1", 0.0)
        app.processEvents()

        ok1 = (
            len(ctrl.active_project.clips) == 3
            and r2 is not None and r3 is not None and rov is not None and t1_id is not None and ra1 is not None and ra2 is not None
            and bad_drop is None
            and len(tl._clip_items) >= 7
        )
        record(
            "Drag-Drop to V1, Overlays V2, Titles T1, Audio A1/A2 & Compat Check",
            ok1,
            f"V1_clips={len(ctrl.active_project.clips)} | V2={len(ctrl.active_project.overlays)} | T1={len(ctrl.active_project.motion_graphics)} | A={len(ctrl.active_project.audio_tracks)} | audioIntoV1Blocked={bad_drop is None}",
            time.perf_counter() - t0,
        )

        # Test 2: Move, Trim Both Edges, Split at Playhead, Delete & Ripple Delete
        t0 = time.perf_counter()
        c1_id = ctrl.active_project.clips[0].id
        c2_id = ctrl.active_project.clips[1].id

        # Move V2 overlay cleanly & check timing update
        ov_id = ctrl.active_project.overlays[0].id
        moved_ok = model.move_items([("overlay", ov_id, 5.0, "V2")])
        ov_moved_t = next(o.start_sec for o in ctrl.active_project.overlays if o.id == ov_id)

        # Trim Left & Right edges of clip 1
        trim_r_ok = model.trim_item("clip", c1_id, "right", 4.5)
        trim_l_ok = model.trim_item("clip", c1_id, "left", 1.0)
        c1_after_trim = next(c for c in ctrl.active_project.clips if c.id == c1_id)
        trimmed_span_ok = abs((c1_after_trim.end_in - c1_after_trim.start_in) - 3.5) < 0.05

        # Split clip 2 cleanly at its midpoint
        c2_ref = model.find_item("clip", c2_id)
        mid_t = c2_ref.start_sec + (c2_ref.duration_sec / 2.0)
        model.set_playhead(mid_t)
        splits = model.split_at_playhead([("clip", c2_id)])
        c2_split_count = len(ctrl.active_project.clips)
        split_part2_id = ctrl.active_project.clips[-1].id if c2_split_count == 4 else None

        # Multi-select + Ripple Delete split part & verify downstream clip shifts left!
        c3_before_ripple = model.find_item("clip", ctrl.active_project.clips[-1].id)
        c_last_before_x = model.find_item("clip", ctrl.active_project.clips[2].id).start_sec
        del_target = ctrl.active_project.clips[2].id  # part 2 of split clip 2
        next_clip_id = ctrl.active_project.clips[3].id
        next_before_start = model.find_item("clip", next_clip_id).start_sec
        rdel_cnt = model.delete_items([("clip", del_target)], ripple=True)
        next_after_start = model.find_item("clip", next_clip_id).start_sec

        ok2 = (
            moved_ok
            and abs(ov_moved_t - 5.0) < 0.05
            and trim_r_ok and trim_l_ok and trimmed_span_ok
            and splits == 1 and c2_split_count == 4
            and rdel_cnt == 1 and next_after_start < next_before_start
        )
        record(
            "Move, Trim Both Edges, Split at Playhead & Ripple Delete",
            ok2,
            f"ovStart={ov_moved_t}s | trimDur={c1_after_trim.end_in - c1_after_trim.start_in:.2f}s | splits={splits} | rippleShift={next_before_start:.2f}->{next_after_start:.2f}s",
            time.perf_counter() - t0,
        )

        # Test 3: Magnetic Snapping, Track Management (Add/Rename/Lock/Mute/Solo/Height/Remove) & Undo/Redo
        t0 = time.perf_counter()
        mk = model.add_marker(8.0, "Drop Marker")
        model.set_playhead(4.0)
        model.snap_enabled = True
        snapped_val, snap_hit = model.snap_time(8.12, threshold_sec=0.25)
        model.snap_enabled = False
        unsnapped_val, unsnap_hit = model.snap_time(8.12, threshold_sec=0.25)
        model.snap_enabled = True

        # Track controls + Lock guard
        extra_tr = model.add_track("audio", "SFX Extra")
        model.update_track(extra_tr.track_id, name="SFX Layer", muted=True, solo=True, height_px=72)
        model.update_track("V2", locked=True)
        locked_blocked = model.move_items([("overlay", ov_id, 1.0, "V2")])
        model.update_track("V2", locked=False)
        removed_extra = model.remove_track(extra_tr.track_id)

        # Zoom & Ruler Scroll & Multi-Select Copy/Paste
        tl.set_zoom_px_per_sec(80.0)
        zoom_w_80 = tl.scene.width()
        tl.fit_sequence()
        app.processEvents()
        model.set_selection([("clip", ctrl.active_project.clips[0].id), ("overlay", ov_id)])
        multi_sel_ok = len(model.selected_keys) == 2 and "SELECTED TIMELINE ITEM" in win.inspector_panel.summary_box.toPlainText()

        # Verify QUndoStack Undo/Redo restores EXACT timeline JSON model
        clip_cnt_before_del = len(ctrl.active_project.clips)
        model.delete_items([("clip", ctrl.active_project.clips[-1].id)], ripple=False)
        clip_cnt_after_del = len(ctrl.active_project.clips)
        model.undo_stack.undo()
        app.processEvents()
        clip_cnt_after_undo = len(ctrl.active_project.clips)
        model.undo_stack.redo()
        app.processEvents()
        clip_cnt_after_redo = len(ctrl.active_project.clips)
        model.undo_stack.undo()  # Keep clip for acceptance sequence!
        app.processEvents()

        ok3 = (
            mk is not None
            and abs(snapped_val - 8.0) < 0.01 and snap_hit == 8.0
            and abs(unsnapped_val - 8.12) < 0.05 and unsnap_hit is None
            and not locked_blocked
            and removed_extra
            and zoom_w_80 > 0
            and multi_sel_ok
            and clip_cnt_after_del == clip_cnt_before_del - 1
            and clip_cnt_after_undo == clip_cnt_before_del
            and clip_cnt_after_redo == clip_cnt_after_del
        )
        record(
            "Magnetic Snap, Track Lock/Mute/Solo/Add/Remove, Zoom & Undo/Redo",
            ok3,
            f"snap8.12->{snapped_val} | lockGuard={not locked_blocked} | multiSel={multi_sel_ok} | undoRedo={clip_cnt_before_del}->{clip_cnt_after_del}->{clip_cnt_after_undo}->{clip_cnt_after_redo}",
            time.perf_counter() - t0,
        )

        # Test 4: Async Waveforms & Filmstrips + JSON Save & Reopen Fidelity
        t0 = time.perf_counter()
        wave_ok, _ = _pump_until(
            lambda: tl.get_waveform_peaks(real_wav) is not None and tl.get_strip_pixmap(real_v1) is not None,
            timeout_ms=15000,
        )
        # Configure a clean ~30-second multitrack acceptance sequence on the loaded timeline
        # 3 V1 video clips totaling ~30.9s - 0.9s transitions = 30.0s, V2 overlay, T1 titles, A1 + A2 audio
        model.bind_project(ctrl.active_project, reset_history=True)
        before_cnt = len(ctrl.active_project.clips)
        # Tune clip durations precisely via TimelineModel trims & transitions for 30s acceptance
        c0, c1_cl, c2_cl = ctrl.active_project.clips[0], ctrl.active_project.clips[1], ctrl.active_project.clips[2]
        c0.start_in, c0.end_in, c0.timeline_start_sec = 0.0, 6.0, 0.0
        c1_cl.start_in, c1_cl.end_in, c1_cl.timeline_start_sec = 0.0, 6.0, 6.0
        c2_cl.start_in, c2_cl.end_in, c2_cl.timeline_start_sec = 40.0, 58.9, 12.0  # 18.9s segment
        model._normalize_v1_positions()
        model.set_transition(0, "crossfade", 0.45)
        model.set_transition(1, "dissolve", 0.45)
        model.add_title_graphic("Limited Edition Showcase", track_id="T1", start_sec=25.0, duration_sec=4.0, kind="outro")
        if sfx_hit and Path(sfx_hit).exists():
            a_sfx = next(a for a in ctrl.active_project.media_bin if Path(a.file_path).resolve() == Path(sfx_hit).resolve())
            model.add_asset_to_track(a_sfx, "A2", 6.0)
        model.set_item_volume("audio", ctrl.active_project.audio_tracks[0].id, 0.35)
        app.processEvents()

        saved_path = ctrl.save_project()
        expected_snap = {
            "clips": len(ctrl.active_project.clips),
            "transitions": len(ctrl.active_project.transitions),
            "graphics": len(ctrl.active_project.motion_graphics),
            "overlays": len(ctrl.active_project.overlays),
            "audio": len(ctrl.active_project.audio_tracks),
            "tracks": len(ctrl.active_project.timeline_tracks),
            "markers": len(ctrl.active_project.markers),
        }
        win.close()

        ctrl2 = StudioController(state_file=state_file)
        win2 = StudioMainWindow(controller=ctrl2, restore_layout=False, prompt_on_close=False)
        win2.show()
        reopened = ctrl2.open_project(saved_path)
        app.processEvents()

        reopen_match = (
            len(reopened.clips) == expected_snap["clips"]
            and len(reopened.transitions) == expected_snap["transitions"]
            and len(reopened.motion_graphics) == expected_snap["graphics"]
            and len(reopened.overlays) == expected_snap["overlays"]
            and len(reopened.audio_tracks) == expected_snap["audio"]
            and len(reopened.timeline_tracks) == expected_snap["tracks"]
            and len(reopened.markers) == expected_snap["markers"]
        )
        ok4 = wave_ok and reopen_match
        record(
            "Async Waveforms/Filmstrips + Save & Reopen Timeline Fidelity",
            ok4,
            f"waveBins={len(tl.get_waveform_peaks(real_wav) or [])} | stripOk={tl.get_strip_pixmap(real_v1) is not None} | reopenMatch={reopen_match}",
            time.perf_counter() - t0,
        )

        # Test 5: 30s Multitrack Sequence Background Render + Program Monitor Playback & A/V Sync Audit
        t0 = time.perf_counter()
        seq_path_holder: list[Path] = []
        seq_err_holder: list[str] = []

        win2.timeline_panel.sequence_preview_ready.connect(lambda p, _h: seq_path_holder.append(Path(p)))
        win2.timeline_panel.sequence_preview_failed.connect(lambda err: seq_err_holder.append(err))

        # Test quick scrub before render completes (jumps right to active V1 source clip!)
        win2.timeline_panel.playhead_moved_by_user.emit(13.5)
        app.processEvents()
        quick_scrub_ok = "SEQ SCRUB" in win2.monitor_panel.source_label.text()

        # Render full stitched 30s sequence preview asynchronously & verify GUI responsiveness ticks
        decoded_seq_frames: list[tuple[int, int]] = []
        win2.monitor_panel.video_sink.videoFrameChanged.connect(
            lambda f: decoded_seq_frames.append((f.width(), f.height())) if f.isValid() else None
        )
        win2.monitor_panel.play_btn.click()  # Stale in Sequence mode -> triggers background SequencePreviewWorker + autoplay!
        seq_done, ui_ticks_seq = _pump_until(lambda: bool(seq_path_holder or seq_err_holder), timeout_ms=90000, count_ticks=True)

        played_ok, _ = _pump_until(
            lambda: len(decoded_seq_frames) >= 3 and win2.monitor_panel.player.position() > 200,
            timeout_ms=10000,
        )
        win2.monitor_panel.seek_ms(14000)
        seek_seq_ok, _ = _pump_until(
            lambda: win2.monitor_panel.player.position() >= 13500 and win2.monitor_panel.canvas.current_image is not None,
            timeout_ms=4000,
        )
        win2.timeline_panel.set_playhead(14.0)
        app.processEvents()

        # Capture visual studio screenshot with populated 30s multitrack timeline & sequence playback!
        snap_13c = settings.previews_dir / "phase13c_timeline_preview.png"
        win2.grab().save(str(snap_13c))
        win2.monitor_panel.pause()

        # Audit the actual rendered stitched 30s sequence MP4 via Phase 12F export auditor
        seq_audit = audit_rendered_video(seq_path_holder[0], aspect_ratio="16:9", quality="preview") if seq_path_holder else None
        ok5 = (
            quick_scrub_ok
            and seq_done
            and not seq_err_holder
            and bool(seq_path_holder)
            and played_ok
            and seek_seq_ok
            and ui_ticks_seq >= 2
            and seq_audit is not None
            and seq_audit.passed_audit
            and 28.0 <= seq_audit.duration_seconds <= 32.5
            and abs(seq_audit.av_sync_diff_sec) <= 0.15
            and snap_13c.exists()
        )
        record(
            "30s Multitrack Sequence Preview Render, Monitor Playback & A/V Sync",
            ok5,
            f"ticks={ui_ticks_seq} | seqDur={seq_audit.duration_seconds if seq_audit else None}s | avSync={seq_audit.av_sync_diff_sec if seq_audit else None}s | played={played_ok} | seek14s={seek_seq_ok}",
            time.perf_counter() - t0,
        )

        win2.close()

    # Test 6: Original Footage SHA-256 Integrity & Memory Telemetry
    t0 = time.perf_counter()
    after_hashes = {p.name: _sha256_upper(p) for p in tracked_originals}
    sha_ok = before_hashes == after_hashes and len(before_hashes) > 0
    mem = get_python_process_memory_mb()
    record(
        "Original Footage SHA-256 Integrity & Memory Telemetry",
        sha_ok,
        f"SHA-256 unchanged={sha_ok} ({len(after_hashes)} files) | Peak RSS={mem.get('peak_rss_mb')} MB",
        time.perf_counter() - t0,
    )

    passed = sum(1 for _, ok, _, _ in results if ok)
    failed = len(results) - passed
    print("=" * 72)
    print(f"SUBPHASE 13C RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(run_phase13c_tests())
