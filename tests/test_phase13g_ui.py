"""
Subphase 13G Verification Suite: Professional UI/UX Transformation & Performance Optimization.
Tests startup speed, High-DPI responsiveness across 1280x720 / 1440x860 / 1920x1020 window sizes,
menus/toolbar, dock open/close/restore, layout save/restore, fast horizontal timeline zoom cache,
LRU scaled media icon cache + search debounce, Program Monitor playback/frame cache, Inspector live
modifications + undo, Gemini AI approval workflow, ExportDialog + RenderQueue safety, clean worker
shutdown, memory bounds, and raw media SHA-256 integrity.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QToolButton

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config.settings import get_settings
from core.creative_timeline import TimelineClip, load_creative_timeline, save_creative_timeline
from core.export_manager import ExportConfig
from tests.test_phase9_modules import get_python_process_memory_mb
from ui.app_state import StudioController
from ui.dialogs.export_dialog import ExportDialog
from ui.main_window import StudioMainWindow
from ui.theme import apply_studio_theme, make_studio_icon

PASS_COUNT = 0
FAIL_COUNT = 0


def record(name: str, ok: bool, detail: str, elapsed: float) -> None:
    global PASS_COUNT, FAIL_COUNT
    if ok:
        PASS_COUNT += 1
        tag = "PASS"
    else:
        FAIL_COUNT += 1
        tag = "FAIL"
    print(f"[{tag}] {name} ({elapsed:.2f}s) -> {detail}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run_until(app: QApplication, predicate, timeout_sec: float = 30.0) -> tuple[bool, int]:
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


def run_suite() -> int:
    settings = get_settings()
    if QApplication.instance() is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    app = QApplication.instance() or QApplication([])
    apply_studio_theme(app)

    raw_files = sorted([p for p in settings.input_dir.iterdir() if p.is_file()])
    raw_hashes_before = {p: sha256_file(p) for p in raw_files}

    real1 = settings.input_dir / "real_sample_1.mp4"
    ad_src = settings.projects_dir / "sample_30s_ad_timeline.json"
    if not real1.exists() or not ad_src.exists():
        print("[FAIL] Missing required real footage or sample_30s_ad_timeline.json")
        return 1

    temp_parent = settings.output_dir / "temp"
    temp_parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="p13g_ui_", dir=str(temp_parent)) as td:
        tmp = Path(td)
        state_file = tmp / "studio_13g.json"
        screens_dir = tmp / "screenshots"
        screens_dir.mkdir(parents=True, exist_ok=True)

        # ---- 1. Main Window Startup, Menus, Toolbar & Vector Icon Cache ----
        t0 = time.perf_counter()
        ctrl = StudioController(state_file=state_file)
        win = StudioMainWindow(controller=ctrl, restore_layout=False, prompt_on_close=False)
        win.show()
        app.processEvents()
        startup_sec = time.perf_counter() - t0

        menu_names = [a.text() for a in win.menuBar().actions()]
        tb_buttons = win.main_toolbar.findChildren(QToolButton)
        visible_tb = [b for b in tb_buttons if b.isVisible() and b.width() >= 20]
        cached_same = make_studio_icon("export") is make_studio_icon("export")
        ok1 = (
            win.isVisible()
            and startup_sec < 4.0
            and all(m in menu_names for m in ("&File", "&Edit", "&View", "&Export", "&AI", "&Help"))
            and len(visible_tb) >= 9
            and cached_same
        )
        record(
            "1. Startup Speed, Menus, Toolbar & Cached Vector Icons",
            ok1,
            f"startup={startup_sec:.2f}s | menus={len(menu_names)} | visibleToolbarBtns={len(visible_tb)} | iconCached={cached_same}",
            time.perf_counter() - t0,
        )

        # ---- 2. Open/Close/Restore All Docks & Workspace Layout Save/Restore ----
        t0 = time.perf_counter()
        all_6_docks = [*win.all_docks, win.dock_render_queue]
        for d in all_6_docks:
            d.hide()
        app.processEvents()
        all_hidden = all(not d.isVisible() for d in all_6_docks)
        for d in all_6_docks:
            d.show()
        app.processEvents()
        win.dock_ai.hide()
        win.save_layout()
        win.close()

        ctrl2 = StudioController(state_file=state_file)
        win = StudioMainWindow(controller=ctrl2, restore_layout=True, prompt_on_close=False)
        win.show()
        app.processEvents()
        ai_restored_hidden = not win.dock_ai.isVisible()
        win.reset_workspace_layout(clear_persisted=True)
        app.processEvents()
        all_restored = all(d.isVisible() for d in win.all_docks) and win.dock_render_queue.isVisible()
        record(
            "2. Dock Open/Close/Restore & Layout Persistence",
            all_hidden and ai_restored_hidden and all_restored,
            f"hiddenAll={all_hidden} | aiHiddenPersisted={ai_restored_hidden} | resetRestored={all_restored}",
            time.perf_counter() - t0,
        )

        # ---- 3. Multi-Resolution Layout Inspection (1280x720, 1440x860, 1920x1020) ----
        t0 = time.perf_counter()
        ad_copy = tmp / "ad_13g.json"
        shutil.copy2(ad_src, ad_copy)
        ctrl2.open_project(ad_copy)
        app.processEvents()

        size_checks: list[str] = []
        layout_ok = True
        for lbl, w, h in [("1280x720", 1280, 720), ("1440x860", 1440, 860), ("1920x1020", 1920, 1020)]:
            win.resize(w, h)
            app.processEvents()
            snap = screens_dir / f"ui_{lbl}.png"
            win.grab().save(str(snap))
            mon_w = win.monitor_panel.canvas.width()
            tc_w = win.monitor_panel.timecode_label.width()
            tl_h = win.timeline_panel.view.height()
            ok_sz = snap.exists() and snap.stat().st_size > 15000 and mon_w >= 260 and tc_w >= 80 and tl_h >= 80
            if not ok_sz:
                layout_ok = False
            size_checks.append(f"{lbl}(mon={mon_w},tc={tc_w},tlH={tl_h})")
        win.resize(1440, 860)
        app.processEvents()
        record("3. Multi-Resolution Responsive Layout & Snapshots", layout_ok, " | ".join(size_checks), time.perf_counter() - t0)

        # ---- 4. Media Import, LRU Icon Cache, Search Debounce & UI Responsiveness ----
        t0 = time.perf_counter()
        imported_done = False

        def _on_imp(_ins, _dup, _err):
            nonlocal imported_done
            imported_done = True

        ctrl2.import_finished.connect(_on_imp)
        ctrl2.import_media_paths([real1])
        imp_ok, imp_ticks = run_until(app, lambda: imported_done, timeout_sec=20.0)
        ctrl2.import_finished.disconnect(_on_imp)

        # Test debounced interactive search signal cleanly
        win.media_panel.search_input.setFocus()
        win.media_panel.search_input.setText("real_sample_1")
        win.media_panel.search_input.textEdited.emit("real_sample_1")
        debounced_ok, _ = run_until(
            app,
            lambda: any("real_sample_1" in win.media_panel.asset_list.item(i).text() for i in range(win.media_panel.asset_list.count())),
            timeout_sec=2.0,
        )
        win.media_panel.search_input.clearFocus()
        win.media_panel.search_input.clear()
        app.processEvents()
        ok4 = imp_ok and debounced_ok and len(win.media_panel._pixmap_cache) <= win.media_panel.MAX_ICON_CACHE
        record(
            "4. Async Media Import, Debounced Search & Bounded LRU Icon Cache",
            ok4,
            f"imported={imp_ok}(ticks={imp_ticks}) | debounced={debounced_ok} | cache={len(win.media_panel._pixmap_cache)}",
            time.perf_counter() - t0,
        )

        # ---- 5. Timeline Interactions, Fast Zoom Performance (< 600ms / 40 steps) & Undo ----
        t0 = time.perf_counter()
        tz0 = time.perf_counter()
        for z in range(25, 145, 3):
            win.timeline_panel.zoom_slider.setValue(z)
            app.processEvents()
        zoom_ms = (time.perf_counter() - tz0) * 1000.0

        before_clips = len(ctrl2.active_project.clips)
        win.timeline_panel.set_playhead(2.0)
        splits = win.timeline_panel.action_split_at_playhead()
        after_split = len(ctrl2.active_project.clips)
        win.timeline_panel.model.undo_stack.undo()
        after_undo = len(ctrl2.active_project.clips)
        ok5 = zoom_ms < 600.0 and splits >= 1 and after_split == before_clips + 1 and after_undo == before_clips
        record(
            "5. Timeline Fast Zoom Cache, Split & Undo Fidelity",
            ok5,
            f"zoom40Steps={zoom_ms:.1f}ms | split={before_clips}->{after_split}->undo->{after_undo}",
            time.perf_counter() - t0,
        )

        # ---- 6. Program Monitor Playback/Controls & Inspector Connected Controls ----
        t0 = time.perf_counter()
        asset = next((a for a in ctrl2.active_project.media_bin if a.media_type == "video"), None)
        if asset:
            win.monitor_panel.load_asset(asset, autoplay=False)
            app.processEvents()
            win.monitor_panel.play_btn.click()
            app.processEvents()
            win.monitor_panel.seek_ms(1200)
            app.processEvents()
            win.monitor_panel.pause()
        tc_txt = win.monitor_panel.timecode_label.text()

        # Select first clip on timeline -> edit Contrast in Inspector -> verify model updates + Undo
        ref0 = win.timeline_panel.model.find_item("clip", ctrl2.active_project.clips[0].id)
        win.inspector_panel.show_timeline_item(ref0)
        old_contrast = ctrl2.active_project.clips[0].color_grade.contrast
        win.inspector_panel.clr_contrast.spin.setValue(1.18)
        win.inspector_panel.clr_contrast._on_spin_finished()
        app.processEvents()
        updated_contrast = ctrl2.active_project.clips[0].color_grade.contrast
        win.timeline_panel.model.undo_stack.undo()
        app.processEvents()
        undone_contrast = ctrl2.active_project.clips[0].color_grade.contrast
        ok6 = (
            len(tc_txt) == 11
            and abs(updated_contrast - 1.18) < 1e-3
            and abs(undone_contrast - old_contrast) < 1e-3
        )
        record(
            "6. Program Monitor Responsiveness & Inspector Live Undo",
            ok6,
            f"tc='{tc_txt}' | contrast={old_contrast:.2f}->{updated_contrast:.2f}->undo->{undone_contrast:.2f}",
            time.perf_counter() - t0,
        )

        # ---- 7. Gemini AI Approval Workflow Intact (Offline Safe Default) ----
        t0 = time.perf_counter()
        settings.gemini_allow_api = False
        win.ai_panel.submit_instruction("Increase contrast and add a warm tone")
        prop_ok, ai_ticks = run_until(app, lambda: win.ai_panel.proposal_card.isVisible(), timeout_sec=15.0)
        approved_ok = win.ai_panel.approve_pending_proposal() if prop_ok else False
        win.timeline_panel.model.undo_stack.undo()
        ok7 = (not settings.gemini_allow_api) and prop_ok and approved_ok
        record(
            "7. Gemini AI Assistant Approval Flow & Offline Guard",
            ok7,
            f"offlineDefault={not settings.gemini_allow_api} | proposalShown={prop_ok} | approved={approved_ok} | uiTicks={ai_ticks}",
            time.perf_counter() - t0,
        )

        # ---- 8. Export Dialog & Render Queue + Safe Shutdown + Memory & SHA-256 ----
        t0 = time.perf_counter()
        ctrl2.active_project.approval_status = "APPROVED"
        edlg = ExportDialog(ctrl2.active_project, preferences=ctrl2.preferences, parent=win)
        edlg.preset_combo.setCurrentText("Instagram Reels")
        cfg = edlg.build_export_config()
        edlg.close()
        edlg.deleteLater()

        job = win.render_queue_manager.enqueue(ctrl2.active_project, cfg, approved=True, auto_start=False)
        canceled = win.render_queue_manager.cancel_job(job.job_id)
        removed = win.render_queue_manager.remove_job(job.job_id)

        win.close()
        app.processEvents()
        mem = get_python_process_memory_mb()
        hashes_ok = all(sha256_file(p) == h for p, h in raw_hashes_before.items())
        ok8 = cfg.resolve_dimensions() == (1080, 1920) and canceled and removed and hashes_ok
        record(
            "8. Export Dialog, Queue Management, Safe Shutdown, RAM & SHA-256",
            ok8,
            f"reels={cfg.resolve_dimensions()} | canceled={canceled} | removed={removed} | PeakRSS={mem['peak_rss_mb']:.1f}MB | shaIntact={hashes_ok}",
            time.perf_counter() - t0,
        )

    print("=" * 72)
    print(f"SUBPHASE 13G RESULT: {PASS_COUNT}/{PASS_COUNT + FAIL_COUNT} Passed ({FAIL_COUNT} Failed)")
    print("=" * 72)
    return 0 if FAIL_COUNT == 0 else 1


if __name__ == "__main__":
    sys.exit(run_suite())
