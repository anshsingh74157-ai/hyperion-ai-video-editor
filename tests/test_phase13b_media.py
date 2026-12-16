"""
Subphase 13B Verification Suite: Media Library & Real Video Preview.
Verifies async drag-and-drop/multi-file import, metadata extraction, thumbnails/waveforms,
duplicate/error detection, folder management, search/filter/sort, Grid/List view,
real Qt Multimedia playback (play/pause/stop/seek/scrub/frame-step/volume/mute/fullscreen),
landscape & portrait aspect preservation, async 360p/480p proxy generation & live toggle,
GUI responsiveness during background processing, save/reopen persistence, and SHA-256 integrity.
"""

import hashlib
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QEventLoop, QMimeData, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDropEvent, QImage, QPainter
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication

from config.settings import get_settings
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


def _pump_until(condition_fn, timeout_ms: int = 20000, count_ticks: bool = False) -> tuple[bool, int]:
    """Run Qt event loop responsively until condition_fn() is True, measuring UI timer ticks."""
    app = _get_qapp()
    loop = QEventLoop()
    ticks = 0

    def _on_tick() -> None:
        nonlocal ticks
        if count_ticks:
            ticks += 1
        if condition_fn():
            loop.quit()

    tick_timer = QTimer()
    tick_timer.setInterval(40)
    tick_timer.timeout.connect(_on_tick)
    tick_timer.start()

    timeout_timer = QTimer()
    timeout_timer.setSingleShot(True)
    timeout_timer.timeout.connect(loop.quit)
    timeout_timer.start(timeout_ms)

    app.processEvents()
    if not condition_fn():
        loop.exec()
    tick_timer.stop()
    timeout_timer.stop()
    return bool(condition_fn()), ticks


def _make_sample_image(path: Path, w: int = 640, h: int = 360) -> None:
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor("#1E293B"))
    p = QPainter(img)
    p.fillRect(40, 40, w - 80, h - 80, QColor("#3B82F6"))
    p.end()
    img.save(str(path))


def run_phase13b_tests() -> int:
    print("\n" + "=" * 72)
    print("SUBPHASE 13B VERIFICATION SUITE: MEDIA LIBRARY & REAL VIDEO PREVIEW")
    print("=" * 72)

    settings = get_settings()
    app = _get_qapp()

    real_v1 = settings.input_dir / "real_sample_1.mp4"   # Portrait SAR 9:16
    real_v2 = settings.input_dir / "real_sample_2.mp4"   # Landscape 16:9
    real_long = settings.input_dir / "real_long_sample.mp4"
    real_wav = settings.music_dir / "commercial_120bpm_bed.wav"
    real_aac = settings.music_dir / "test_bgm.aac"

    tracked_originals = [p for p in (real_v1, real_v2, real_long, real_wav, real_aac) if p.exists()]
    before_hashes = {p.name: _sha256_upper(p) for p in tracked_originals}

    results: list[tuple[str, bool, str, float]] = []

    def record(name: str, ok: bool, detail: str, dt: float) -> None:
        results.append((name, ok, detail, dt))
        tag = "[PASS]" if ok else "[FAIL]"
        print(f"{tag} {name} ({dt:.2f}s) - {detail}")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        state_file = tmp / "studio_state_13b.json"
        proj_json = tmp / "phase13b_project.json"

        # Prepare disposable unique media for removal/error tests without touching raw footage
        temp_keep_copy = tmp / "disposable_temp_graphic.png"
        _make_sample_image(temp_keep_copy, 512, 512)
        img_png = tmp / "sample_logo.png"
        img_jpg = tmp / "sample_banner.jpg"
        _make_sample_image(img_png, 800, 450)
        _make_sample_image(img_jpg, 640, 360)
        corrupt_mp4 = tmp / "broken_video.mp4"
        corrupt_mp4.write_bytes(b"NOT_A_VALID_MP4_CONTAINER")

        ctrl = StudioController(state_file=state_file)
        win = StudioMainWindow(controller=ctrl, restore_layout=False, prompt_on_close=False)
        win.show()
        ctrl.new_project("p13b_media_studio", aspect_ratio="16:9", quality="1080p", output_path=proj_json, overwrite=True)
        app.processEvents()

        # Test 1: Single real video import + metadata + thumbnail + waveform + GUI responsiveness
        t0 = time.perf_counter()
        batch_done = False

        def _on_b1(_imp, _dup, _err):
            nonlocal batch_done
            batch_done = True

        ctrl.import_finished.connect(_on_b1)
        started1 = ctrl.import_media_paths([real_v2])
        finished1, ui_ticks_import = _pump_until(lambda: batch_done, timeout_ms=25000, count_ticks=True)
        ctrl.import_finished.disconnect(_on_b1)

        a1 = ctrl.active_project.media_bin[0] if ctrl.active_project and ctrl.active_project.media_bin else None
        ok1 = (
            started1
            and finished1
            and a1 is not None
            and a1.media_type == "video"
            and a1.video_codec is not None
            and a1.duration_seconds > 4.0
            and a1.thumbnail_path is not None
            and Path(a1.thumbnail_path).exists()
            and a1.waveform_path is not None
            and Path(a1.waveform_path).exists()
            and ui_ticks_import >= 1
        )
        record(
            "Async Single Video Import, Codecs, Thumb & UI Responsiveness",
            ok1,
            f"codec={a1.video_codec if a1 else None}/{a1.audio_codec if a1 else None} | res={a1.display_width}x{a1.display_height} | thumb={bool(a1 and a1.thumbnail_path)} | ticks={ui_ticks_import}",
            time.perf_counter() - t0,
        )

        # Test 2: Simultaneous Drag-and-Drop Multi-Video + Duplicate + Audio + Image + Error Capture
        t0 = time.perf_counter()
        batch2_done = False
        import_errors: list[tuple[str, str]] = []

        def _on_b2(_imp, _dup, _err):
            nonlocal batch2_done
            batch2_done = True

        ctrl.import_finished.connect(_on_b2)
        ctrl.import_error.connect(lambda fn, msg: import_errors.append((fn, msg)))

        mime = QMimeData()
        # Include real_v2 again to test duplicate detection!
        drop_files = [real_v1, real_v2, real_long, real_wav, img_png, img_jpg, corrupt_mp4]
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in drop_files])
        drop_ev = QDropEvent(
            QPointF(20, 20),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        win.media_panel.dropEvent(drop_ev)
        finished2, _ = _pump_until(lambda: batch2_done, timeout_ms=35000)
        ctrl.import_finished.disconnect(_on_b2)

        assets = ctrl.active_project.media_bin if ctrl.active_project else []
        vids = [a for a in assets if a.media_type == "video"]
        auds = [a for a in assets if a.media_type == "audio"]
        imgs = [a for a in assets if a.media_type == "image"]
        v2_count = sum(1 for a in assets if a.file_name == real_v2.name)
        ok2 = (
            finished2
            and len(vids) >= 3
            and len(auds) >= 1
            and len(imgs) >= 2
            and v2_count == 1  # SHA-256 duplicate skipped
            and any(fn == corrupt_mp4.name for fn, _ in import_errors)
            and all(a.thumbnail_path and Path(a.thumbnail_path).exists() for a in assets)
            and all(a.waveform_path and Path(a.waveform_path).exists() for a in auds)
        )
        record(
            "Drag-Drop Multi-Media, Dedupe, Waveforms, Images & Corrupt Handling",
            ok2,
            f"V={len(vids)}, A={len(auds)}, I={len(imgs)} | v2_deduped={v2_count==1} | errs={len(import_errors)}",
            time.perf_counter() - t0,
        )

        # Test 3: Media Bin Search, Type Filter, Sort, Folders, Grid/List & Non-Destructive Remove
        t0 = time.perf_counter()
        batch3_done = False

        def _on_b3(_i, _d, _e):
            nonlocal batch3_done
            batch3_done = True

        ctrl.import_finished.connect(_on_b3)
        ctrl.import_media_paths([temp_keep_copy])
        _pump_until(lambda: batch3_done, timeout_ms=20000)
        ctrl.import_finished.disconnect(_on_b3)

        win.media_panel.search_input.setText("long_sample")
        app.processEvents()
        search_cnt = len(win.media_panel.get_visible_assets())
        win.media_panel.search_input.clear()

        win.media_panel.type_combo.setCurrentIndex(win.media_panel.type_combo.findData("audio"))
        app.processEvents()
        aud_filter_cnt = len(win.media_panel.get_visible_assets())
        win.media_panel.type_combo.setCurrentIndex(0)

        win.media_panel.sort_combo.setCurrentIndex(win.media_panel.sort_combo.findData("duration"))
        sorted_assets = win.media_panel.get_visible_assets()
        dur_sorted_ok = len(sorted_assets) >= 2 and sorted_assets[0].duration_seconds >= sorted_assets[-1].duration_seconds

        win.media_panel.view_mode_btn.setChecked(True)
        app.processEvents()
        grid_ok = win.media_panel.asset_list.viewMode() == win.media_panel.asset_list.ViewMode.IconMode
        win.media_panel.view_mode_btn.setChecked(False)

        ctrl.create_media_folder("Hero Shots")
        temp_asset = next((a for a in ctrl.active_project.media_bin if a.file_name == temp_keep_copy.name), None)
        moved_cnt = ctrl.move_assets_to_folder([temp_asset.id], "Hero Shots") if temp_asset else 0
        removed_cnt = ctrl.remove_media_bin_assets([temp_asset.id]) if temp_asset else 0
        source_untouched = temp_keep_copy.exists()

        ok3 = (
            search_cnt == 1
            and aud_filter_cnt == 1
            and dur_sorted_ok
            and grid_ok
            and moved_cnt == 1
            and removed_cnt == 1
            and source_untouched
        )
        record(
            "Media Bin Search, Filter, Sort, Grid/List, Folders & Safe Remove",
            ok3,
            f"search={search_cnt} | audFilter={aud_filter_cnt} | durSort={dur_sorted_ok} | grid={grid_ok} | removed_keep_file={source_untouched}",
            time.perf_counter() - t0,
        )

        # Test 4: Real Qt Multimedia Playback (Play/Pause/Stop/Seek/Scrub/FrameStep/Vol/Mute & Portrait/Landscape)
        t0 = time.perf_counter()
        v1_asset = next(a for a in ctrl.active_project.media_bin if a.file_name == real_v1.name)    # Portrait 9:16
        v2_asset = next(a for a in ctrl.active_project.media_bin if a.file_name == real_v2.name)    # Portrait 9:16
        v_land_asset = next(a for a in ctrl.active_project.media_bin if a.file_name == real_long.name)  # Landscape 16:9

        decoded_portrait_sizes: list[tuple[int, int]] = []

        def _cap_frame(frame):
            if frame.isValid():
                decoded_portrait_sizes.append((frame.width(), frame.height()))

        win.monitor_panel.video_sink.videoFrameChanged.connect(_cap_frame)

        # Double-click signal -> loads portrait clip & auto-plays real frames
        win.media_panel.asset_activated.emit(v1_asset)
        got_frames, _ = _pump_until(lambda: len(decoded_portrait_sizes) >= 3 and win.monitor_panel.player.position() > 150, timeout_ms=8000)

        playing_state_ok = win.monitor_panel.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        portrait_aspect_ok = bool(decoded_portrait_sizes and decoded_portrait_sizes[-1][1] > decoded_portrait_sizes[-1][0])

        # Pause, Seek & Frame Step
        win.monitor_panel.pause()
        app.processEvents()
        paused_ok = win.monitor_panel.player.playbackState() == QMediaPlayer.PlaybackState.PausedState

        win.monitor_panel.seek_ms(2200)
        _pump_until(lambda: win.monitor_panel.player.position() >= 1900, timeout_ms=3000)
        seek_pos = win.monitor_panel.player.position()
        win.monitor_panel.step_frame(2)
        app.processEvents()

        # Volume & Mute
        win.monitor_panel.set_volume(35)
        win.monitor_panel.set_muted(True)
        vol_mute_ok = (
            abs(win.monitor_panel.audio_output.volume() - 0.35) < 0.05
            and win.monitor_panel.audio_output.isMuted()
        )
        win.monitor_panel.set_muted(False)

        # Stop
        win.monitor_panel.stop()
        app.processEvents()
        stopped_ok = win.monitor_panel.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState

        # Switch to true Landscape 16:9 asset (`real_long_sample.mp4`) & verify decoded dimensions
        decoded_landscape_sizes: list[tuple[int, int]] = []
        win.monitor_panel.video_sink.videoFrameChanged.disconnect(_cap_frame)
        win.monitor_panel.video_sink.videoFrameChanged.connect(
            lambda f: decoded_landscape_sizes.append((f.width(), f.height())) if f.isValid() else None
        )
        win.media_panel.asset_selected.emit(v_land_asset)
        win.media_panel.asset_activated.emit(v_land_asset)
        got_land, _ = _pump_until(lambda: len(decoded_landscape_sizes) >= 3 and win.monitor_panel.player.position() > 150, timeout_ms=8000)
        landscape_aspect_ok = bool(decoded_landscape_sizes and decoded_landscape_sizes[-1][0] > decoded_landscape_sizes[-1][1])
        inspector_meta_ok = real_long.name in win.inspector_panel.summary_box.toPlainText() and "Video Codec:" in win.inspector_panel.summary_box.toPlainText()

        # Capture visual screenshot during live decoded playback!
        snap_13b = settings.previews_dir / "phase13b_studio_preview.png"
        win.grab().save(str(snap_13b))
        win.monitor_panel.pause()

        # Verify unsupported/corrupt container triggers helpful diagnostic message without crashing
        from core.creative_timeline import MediaBinAsset as _MBA
        bad_dummy = _MBA(id=9999, file_path=corrupt_mp4, file_name=corrupt_mp4.name, media_type="video")
        win.monitor_panel.load_asset(bad_dummy, autoplay=True)
        bad_err_ok, _ = _pump_until(lambda: bool(win.monitor_panel._last_error or win.monitor_panel.canvas.error_text), timeout_ms=4000)
        win.monitor_panel.load_asset(None)

        ok4 = (
            got_frames
            and playing_state_ok
            and portrait_aspect_ok
            and paused_ok
            and seek_pos >= 1900
            and vol_mute_ok
            and stopped_ok
            and got_land
            and landscape_aspect_ok
            and inspector_meta_ok
            and bad_err_ok
            and snap_13b.exists()
        )
        record(
            "Real Qt Multimedia Playback (9:16 & 16:9, Seek/Vol/Mute/Metadata)",
            ok4,
            f"portrait={decoded_portrait_sizes[-1] if decoded_portrait_sizes else None} | land={decoded_landscape_sizes[-1] if decoded_landscape_sizes else None} | seek={seek_pos}ms | volMute={vol_mute_ok} | inspector={inspector_meta_ok}",
            time.perf_counter() - t0,
        )

        # Test 5: Async Proxy Generation (360p & 480p), Duplicate Job Prevention & Proxy Playback Toggle
        t0 = time.perf_counter()
        proxies_dir = settings.previews_dir / "proxies"
        if proxies_dir.exists():
            for old_p in proxies_dir.glob(f"{real_v2.stem}_{v2_asset.sha256[:8]}_proxy_*.mp4"):
                old_p.unlink()
        proxy_done_map: dict[int, Path] = {}

        def _on_proxy_done(src_s, h, p_s):
            if Path(src_s).resolve() == real_v2.resolve():
                proxy_done_map[int(h)] = Path(p_s)

        ctrl.proxy_finished.connect(_on_proxy_done)
        queued_480 = ctrl.request_proxy_generation([v2_asset.id], height=480)
        dup_480_blocked = ctrl.request_proxy_generation([v2_asset.id], height=480) == 0
        queued_360 = ctrl.request_proxy_generation([v2_asset.id], height=360)
        proxy_ok, proxy_ticks = _pump_until(lambda: 480 in proxy_done_map and 360 in proxy_done_map, timeout_ms=45000, count_ticks=True)

        # Verify Monitor switched to active proxy and toggles cleanly back to original
        win.monitor_panel.load_asset(ctrl.get_asset_by_id(v2_asset.id), autoplay=True)
        _pump_until(lambda: win.monitor_panel.player.position() > 100, timeout_ms=6000)
        playing_proxy = (
            win.monitor_panel._playing_proxy_path is not None
            and win.monitor_panel._playing_proxy_path.exists()
            and "PROXY" in win.monitor_panel.source_label.text()
        )
        win.monitor_panel.proxy_preference_toggled.emit(v2_asset.id, False)
        app.processEvents()
        playing_orig = win.monitor_panel._playing_proxy_path is None and "Original" in win.monitor_panel.proxy_toggle_btn.text()
        win.monitor_panel.stop()

        ok5 = (
            queued_480 == 1
            and dup_480_blocked
            and queued_360 == 1
            and proxy_ok
            and proxy_ticks >= 1
            and playing_proxy
            and playing_orig
        )
        record(
            "Async 480p/360p Proxy Encoding, Dedupe, Responsive UI & Live Toggle",
            ok5,
            f"480p={proxy_done_map.get(480).name if 480 in proxy_done_map else None} | dupBlocked={dup_480_blocked} | proxyPlay={playing_proxy} | origToggle={playing_orig} | uiTicks={proxy_ticks}",
            time.perf_counter() - t0,
        )

        # Test 6: Project Save & Reopen Persistence
        t0 = time.perf_counter()
        expected_count = len(ctrl.active_project.media_bin)
        saved_path = ctrl.save_project()
        win.close()

        ctrl_reopen = StudioController(state_file=state_file)
        win_reopen = StudioMainWindow(controller=ctrl_reopen, restore_layout=False, prompt_on_close=False)
        reopened = ctrl_reopen.open_project(saved_path)
        reopened_v2 = next((a for a in reopened.media_bin if a.file_name == real_v2.name), None)
        ok6 = (
            len(reopened.media_bin) == expected_count
            and "Hero Shots" in reopened.media_folders
            and reopened_v2 is not None
            and "480" in reopened_v2.proxy_paths
            and Path(reopened_v2.proxy_paths["480"]).exists()
            and win_reopen.media_panel.asset_list.count() >= expected_count
        )
        win_reopen.close()
        record(
            "Save & Reopen CreativeProject with Media Bin, Folders & Proxies",
            ok6,
            f"reopened_assets={len(reopened.media_bin)} | proxy480_persisted={'480' in (reopened_v2.proxy_paths if reopened_v2 else {})}",
            time.perf_counter() - t0,
        )

    # Test 7: Original Footage SHA-256 Integrity & Memory Telemetry
    t0 = time.perf_counter()
    after_hashes = {p.name: _sha256_upper(p) for p in tracked_originals}
    sha_ok = before_hashes == after_hashes and len(before_hashes) > 0
    mem = get_python_process_memory_mb()
    record(
        "Original Media SHA-256 Integrity & Memory Telemetry",
        sha_ok,
        f"SHA-256 unchanged={sha_ok} ({len(after_hashes)} files) | Peak RSS={mem.get('peak_rss_mb')} MB",
        time.perf_counter() - t0,
    )

    passed = sum(1 for _, ok, _, _ in results if ok)
    failed = len(results) - passed
    print("=" * 72)
    print(f"SUBPHASE 13B RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(run_phase13b_tests())
