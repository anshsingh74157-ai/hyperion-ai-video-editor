"""
End-to-end verification suite for HYPERION — Core Functionality Fix:
  1. AI Director activation, explicit lifecycle statuses, Suggest button,
     project context, offline planner recommendations, duplicate/cancel guards,
     revise_ai_proposal forwarding, approve/reject/undo, and privacy safety.
  2. SettingsDialog scrollability (QScrollArea, top-to-bottom reachability,
     wheel protection, Reset Defaults, Apply/Save, live status labels,
     and persistence across fresh StudioController restart).
  3. Media Pool -> Timeline drag-and-drop (CopyAction/DragOnly, valid/invalid
     track feedback, ghost preview & insertion line, exact quantized placement,
     full duration preservation, combined A/V & audio drops, clip body move vs
     edge trim, metadata preservation, Undo/Redo, and Save/Reopen persistence).

Also saves visual QA screenshots to caller-configured scratch directory if set via
HYPERION_FIX_QA_DIR. Returns non-zero exit code if any test fails.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QWheelEvent
from PySide6.QtWidgets import QAbstractItemView, QApplication, QScrollArea

from config.settings import get_settings
from core.ai_assistant import AIEditProposal, revise_ai_proposal
from core.creative_timeline import load_creative_timeline
from ui.app_state import StudioController, StudioPreferences
from ui.dialogs.settings_dialog import SettingsDialog
from ui.main_window import StudioMainWindow
from ui.theme import apply_studio_theme
from ui.widgets.timeline_editor import TimelineClipItem


QA_DIR = Path(os.environ["HYPERION_FIX_QA_DIR"]) if os.environ.get("HYPERION_FIX_QA_DIR") else None
if QA_DIR:
    QA_DIR.mkdir(parents=True, exist_ok=True)


def _flush(app: QApplication, ms: int = 80) -> None:
    t0 = time.monotonic()
    while (time.monotonic() - t0) * 1000.0 < ms:
        app.processEvents()
        time.sleep(0.008)


def _pump_until(app: QApplication, cond, timeout_ms: int = 20000) -> bool:
    t0 = time.monotonic()
    while (time.monotonic() - t0) * 1000.0 < timeout_ms:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return bool(cond())


def test_ai_director_activation_and_workflow(app: QApplication) -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        ctrl = StudioController(state_file=tmp / "state.json")
        win = StudioMainWindow(controller=ctrl, restore_layout=False, prompt_on_close=False)
        win.resize(1366, 768)
        win.show()
        _flush(app, 180)

        ai = win.ai_panel
        # 1. No project -> explicit inactive message, safe error on submit
        assert "Open a project" in ai.busy_lbl.text()
        assert ai.state_badge.text() in ("Offline mode", "Ready")
        assert ai.submit_instruction("Suggest edits") is None
        assert ai.state_badge.text() == "Error"

        # 2. Open temp project with real video clip
        settings = get_settings()
        real1 = settings.input_dir / "real_sample_1.mp4"
        assert real1.exists(), "real_sample_1.mp4 required"
        proj = ctrl.new_project("ai_dir_test", aspect_ratio="16:9", quality="preview", output_path=tmp / "proj.json", overwrite=True)
        done_flag = False

        def _on_imp(_i, _d, _e):
            nonlocal done_flag
            done_flag = True

        ctrl.import_finished.connect(_on_imp)
        ctrl.import_media_paths([real1])
        assert _pump_until(app, lambda: done_flag, 20000), "Import timed out"
        ctrl.import_finished.disconnect(_on_imp)

        asset = proj.media_bin[0]
        win.timeline_panel.model.add_asset_to_track(asset, "V1", 0.0, insert_at_drop=True, max_initial_duration_sec=None)
        _flush(app, 120)

        # Activate via left navigation rail ("AI Director")
        win._on_nav_item_selected("ai", "AI Director")
        _flush(app, 120)
        assert win.dock_ai.isVisible()
        assert ai.state_badge.text() == "Offline mode"
        assert "1 clip(s)" in ai.busy_lbl.text()

        # 3. Click real "Suggest" button -> should produce genuine actions & enter Waiting for approval
        observed_states: list[str] = []
        orig_set = ai._set_director_state

        def _spy(label, tone, detail=""):
            observed_states.append(label)
            orig_set(label, tone, detail)

        ai._set_director_state = _spy
        ai.suggest_btn.click()
        # Duplicate request immediately while active must be ignored safely
        dup = ai.submit_instruction("Make warmer")
        assert dup is None or ai._active_req_id is None, "Duplicate request ran concurrently"
        assert _pump_until(app, lambda: ai._active_req_id is None and ai._pending_proposal is not None, 10000), (
            f"Suggest failed to yield proposal; states={observed_states}, busy={ai.busy_lbl.text()}"
        )
        ai._set_director_state = orig_set

        assert "Analyzing" in observed_states, f"Missing Analyzing state: {observed_states}"
        assert ai.state_badge.text() == "Waiting for approval"
        assert ai.proposal_card.isVisible()
        assert len(ai._pending_proposal.actions) >= 1
        assert ai._pending_proposal.source_mode in ("OFFLINE_FALLBACK", "API_DISABLED_OFFLINE")

        if QA_DIR:
            _flush(app, 60)
            win.grab().save(str(QA_DIR / "ai_director_active.png"))

        # 4. Reject leaves clip untouched
        c_before = proj.clips[0].model_dump(mode="json")
        ai.reject_pending_proposal()
        assert ai._pending_proposal is None
        assert not ai.proposal_card.isVisible()
        assert proj.clips[0].model_dump(mode="json") == c_before

        # 5. Request again, approve, then Undo restores original clip
        req = ai.request_project_suggestions()
        assert req is not None
        assert _pump_until(app, lambda: ai._active_req_id is None and ai._pending_proposal is not None, 10000)
        assert ai.approve_pending_proposal() is True
        assert ai.state_badge.text() == "Completed"
        assert win.timeline_panel.model.undo_stack.canUndo()
        win.timeline_panel.model.undo_stack.undo()
        assert proj.clips[0].model_dump(mode="json")["color_grade"] == c_before["color_grade"]

        # 6. Verify revise_ai_proposal forwards cancel_event & model_override cleanly
        prev = AIEditProposal(
            user_instruction="Make warmer",
            category="auto",
            source_mode="OFFLINE_FALLBACK",
            explanation="Initial",
            anchor_clip_id=proj.clips[0].id,
        )
        ev = threading.Event()
        ev.set()
        canceled = revise_ai_proposal(
            "More contrast",
            prev,
            proj,
            model_override="gemini-3.5-flash-lite",
            thinking_level="low",
            cancel_event=ev,
        )
        assert canceled.source_mode == "CANCELED", f"revise_ai_proposal ignored cancel_event: {canceled.source_mode}"

        win.close()
        _flush(app, 60)


def test_settings_scroll_controls_and_persistence(app: QApplication) -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        state_file = tmp / "studio_settings.json"
        ctrl = StudioController(state_file=state_file)
        assert ctrl.preferences.gemini_allow_api is False, "Default gemini_allow_api must be False"

        dlg = SettingsDialog(ctrl.preferences)
        dlg.settings_applied.connect(ctrl.update_preferences)
        dlg.show()
        _flush(app, 120)

        # 1. ScrollArea exists & dialog fits within 1366x768
        scrolls = dlg.findChildren(QScrollArea)
        assert len(scrolls) == 1 and scrolls[0] is dlg.scroll_area
        assert dlg.scroll_area.widgetResizable() is True
        assert dlg.height() <= 720, f"Settings dialog too tall for 1366x768: {dlg.height()}"
        assert dlg.minimumSize().height() <= 500
        vbar = dlg.scroll_area.verticalScrollBar()
        assert vbar.maximum() > 0, "Expected vertical scrollbar to be active for all 4 groups"

        if QA_DIR:
            dlg.grab().save(str(QA_DIR / "settings_top.png"))

        # 2. Scroll to very bottom -> External FFmpeg group must be visible & reachable
        vbar.setValue(vbar.maximum())
        _flush(app, 100)
        assert dlg.ffmpeg_path_edit.isVisible()
        assert dlg.ffprobe_path_edit.isVisible()
        assert dlg.save_btn.isVisible() and dlg.apply_btn.isVisible() and dlg.reset_btn.isVisible()

        if QA_DIR:
            dlg.grab().save(str(QA_DIR / "settings_bottom.png"))

        # 3. Unfocused spinbox must NOT steal scroll wheel events
        vbar.setValue(0)
        dlg.autosave_spin.clearFocus()
        before_val = dlg.autosave_spin.value()
        wev = QWheelEvent(
            QPointF(10, 10),
            QPointF(10, 10),
            QPoint(0, -120),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        app.sendEvent(dlg.autosave_spin, wev)
        assert dlg.autosave_spin.value() == before_val, "Unfocused spinbox mutated on wheel scroll"

        # 4. Live status labels react to input changes
        dlg.ffmpeg_path_edit.setText(str(tmp / "nonexistent_ffmpeg.exe"))
        assert "not found" in dlg.ffmpeg_status_lbl.text().lower()
        dlg.ffmpeg_path_edit.clear()
        dlg.gemini_limit_spin.setValue(12)
        assert "/12" in dlg.key_lbl.text()

        # 5. Modify controls, Apply, test Reset Defaults, then Save & simulate restart
        dlg.nvenc_preset_combo.setCurrentIndex(dlg.nvenc_preset_combo.findData("p2"))
        dlg.whisper_model_combo.setCurrentIndex(dlg.whisper_model_combo.findData("tiny"))
        dlg.autosave_spin.setValue(90)
        dlg.preview_height_radio.set_value("720", emit_signal=True, animate=False)
        dlg.aspect_default_combo.setCurrentIndex(dlg.aspect_default_combo.findData("9:16"))
        dlg.apply_changes()
        assert ctrl.preferences.nvenc_preset == "p2"
        assert ctrl.preferences.autosave_interval_sec == 90
        assert ctrl.preferences.preview_height == 720
        assert ctrl.preferences.default_aspect_ratio == "9:16"

        # Reset defaults updates controls without mutating disk until saved
        dlg.reset_to_defaults()
        assert dlg.autosave_spin.value() == StudioPreferences().autosave_interval_sec
        assert ctrl.preferences.autosave_interval_sec == 90  # disk unchanged

        # Re-apply desired custom values and close with Save (accept)
        dlg.autosave_spin.setValue(120)
        dlg.whisper_model_combo.setCurrentIndex(dlg.whisper_model_combo.findData("small"))
        dlg.accept()
        ctrl.update_preferences(dlg.build_preferences())
        dlg.close()

        # Simulate complete app restart with fresh StudioController reading state_file
        restarted = StudioController(state_file=state_file)
        assert restarted.preferences.autosave_interval_sec == 120
        assert restarted.preferences.whisper_model == "small"
        assert restarted.preferences.gemini_allow_api is False


def test_drag_and_drop_media_pool_to_timeline_and_move(app: QApplication) -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        settings = get_settings()
        real1 = settings.input_dir / "real_sample_1.mp4"
        real2 = settings.input_dir / "real_sample_2.mp4"
        wav = settings.music_dir / "commercial_120bpm_bed.wav"
        assert real1.exists() and real2.exists() and wav.exists()

        state_file = tmp / "state.json"
        proj_path = tmp / "dnd_project.json"
        ctrl = StudioController(state_file=state_file)
        win = StudioMainWindow(controller=ctrl, restore_layout=False, prompt_on_close=False)
        win.resize(1366, 768)
        win.show()
        proj = ctrl.new_project("dnd_test", aspect_ratio="16:9", quality="preview", output_path=proj_path, overwrite=True)

        done = False

        def _imp_done(_i, _d, _e):
            nonlocal done
            done = True

        ctrl.import_finished.connect(_imp_done)
        ctrl.import_media_paths([real1, real2, wav])
        assert _pump_until(app, lambda: done, 25000), "Media import timed out"
        ctrl.import_finished.disconnect(_imp_done)
        _flush(app, 120)

        ml = win.media_panel
        tl = win.timeline_panel
        model = tl.model

        # Verify DragOnly & CopyAction enforced in BOTH List and Grid mode
        assert ml.asset_list.dragDropMode() == QAbstractItemView.DragDropMode.DragOnly
        assert ml.asset_list.defaultDropAction() == Qt.DropAction.CopyAction
        ml._toggle_view_mode(True)
        assert ml.asset_list.dragDropMode() == QAbstractItemView.DragDropMode.DragOnly
        assert ml.asset_list.defaultDropAction() == Qt.DropAction.CopyAction
        ml._toggle_view_mode(False)

        a_v1 = next(a for a in proj.media_bin if a.file_name == real1.name)
        a_v2 = next(a for a in proj.media_bin if a.file_name == real2.name)
        a_wav = next(a for a in proj.media_bin if a.file_name == wav.name)

        # Helper to build MIME payloads matching Media Bin
        def _mime(asset_ids):
            m = QMimeData()
            m.setData("application/x-ai-veditor-asset-ids", json.dumps(asset_ids).encode("utf-8"))
            m.setUrls([QUrl.fromLocalFile(str(ctrl.get_asset_by_id(i).file_path)) for i in asset_ids])
            return m

        _, y_v1, h_v1 = tl.track_bounds("V1")
        _, y_a2, h_a2 = tl.track_bounds("A2")
        pt_v1_at_2s = tl.view.mapFromScene(QPointF(2.0 * tl.px_per_sec, y_v1 + h_v1 * 0.5))
        pt_a2_at_1_5s = tl.view.mapFromScene(QPointF(1.5 * tl.px_per_sec, y_a2 + h_a2 * 0.5))

        # 1. Hover valid video over V1 -> accepted + ghost + insert line visible
        m_v1 = _mime([a_v1.id])
        enter_ev = QDragEnterEvent(pt_v1_at_2s, Qt.DropAction.CopyAction, m_v1, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tl.view.dragEnterEvent(enter_ev)
        assert enter_ev.isAccepted()
        move_ev = QDragMoveEvent(pt_v1_at_2s, Qt.DropAction.CopyAction, m_v1, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tl.view.dragMoveEvent(move_ev)
        assert move_ev.isAccepted()
        assert tl.drop_lane_highlight.isVisible()
        assert tl.drop_ghost_rect.isVisible()
        assert tl.drop_insert_line.isVisible()

        if QA_DIR:
            tl.grab().save(str(QA_DIR / "timeline_drag_valid.png"))

        # 2. Hover invalid audio over V1 -> REJECTED + ghost hidden + invalid lane shown
        m_wav = _mime([a_wav.id])
        bad_move = QDragMoveEvent(pt_v1_at_2s, Qt.DropAction.CopyAction, m_wav, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tl.view.dragMoveEvent(bad_move)
        assert not bad_move.isAccepted(), "Audio over V1 must be rejected visually"
        assert tl.drop_lane_highlight.isVisible()
        assert not tl.drop_ghost_rect.isVisible()
        if QA_DIR:
            tl.grab().save(str(QA_DIR / "timeline_drag_invalid.png"))

        # 3. dragLeaveEvent clears overlays cleanly
        tl.view.dragLeaveEvent(QDragLeaveEvent())
        assert not tl.drop_lane_highlight.isVisible()
        assert not tl.drop_insert_line.isVisible()

        # 4. Drop invalid audio onto V1 -> rejected, nothing created
        bad_drop = QDropEvent(QPointF(pt_v1_at_2s), Qt.DropAction.CopyAction, m_wav, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tl.view.dropEvent(bad_drop)
        assert not bad_drop.isAccepted()
        assert len(proj.clips) == 0 and len(proj.audio_tracks) == 0

        # 5. Drop video onto V1 @ 2.0s -> inserted at EXACT 2.0s with full duration, Media Bin intact
        bin_count_before = len(proj.media_bin)
        drop_v1 = QDropEvent(QPointF(pt_v1_at_2s), Qt.DropAction.CopyAction, m_v1, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tl.view.dropEvent(drop_v1)
        assert drop_v1.isAccepted()
        assert len(proj.clips) == 1
        assert abs(proj.clips[0].timeline_start_sec - 2.0) < 0.05
        expected_dur = a_v1.duration_seconds
        assert abs((proj.clips[0].end_in - proj.clips[0].start_in) - expected_dur) < 0.1
        assert len(proj.media_bin) == bin_count_before

        # 6. Mixed multi-drop (v2 + wav onto V1) -> v2 inserted, wav skipped cleanly (not rerouted!)
        m_mix = _mime([a_v2.id, a_wav.id])
        pt_v1_at_10s = tl.view.mapFromScene(QPointF(10.0 * tl.px_per_sec, y_v1 + h_v1 * 0.5))
        mix_drop = QDropEvent(QPointF(pt_v1_at_10s), Qt.DropAction.CopyAction, m_mix, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tl.view.dropEvent(mix_drop)
        assert mix_drop.isAccepted()
        assert len(proj.clips) == 2 and len(proj.audio_tracks) == 0

        # 7. Drop audio onto A2 @ 1.5s
        drop_a2 = QDropEvent(QPointF(pt_a2_at_1_5s), Qt.DropAction.CopyAction, m_wav, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        tl.view.dropEvent(drop_a2)
        assert drop_a2.isAccepted()
        assert len(proj.audio_tracks) == 1
        assert abs(proj.audio_tracks[0].start_sec - 1.5) < 0.05

        # 8. Move clip #1 preserving metadata/duration & check body-vs-trim margin math
        proj.clips[0].color_grade.contrast = 1.24
        proj.clips[0].transform.scale_x = 1.15
        c1_id = proj.clips[0].id
        c1_dur_before = proj.clips[0].end_in - proj.clips[0].start_in
        gi = tl._clip_items[("clip", c1_id)]
        assert gi._effective_trim_margin() <= 7.0
        # Short clip check: 20px width -> margin <= 4.4px so middle is MOVE
        orig_rect = gi.rect()
        gi.setRect(0, 0, 20.0, orig_rect.height())
        assert gi._effective_trim_margin() < 5.0
        gi.setRect(orig_rect)

        assert model.move_items([("clip", c1_id, 0.5, "V1")]) is True
        c1_moved = next(c for c in proj.clips if c.id == c1_id)
        assert abs(c1_moved.timeline_start_sec - 0.5) < 0.05
        assert abs((c1_moved.end_in - c1_moved.start_in) - c1_dur_before) < 0.01
        assert abs(c1_moved.color_grade.contrast - 1.24) < 0.001
        assert abs(c1_moved.transform.scale_x - 1.15) < 0.001

        # 9. Undo & Redo BOTH move and drop insertion
        model.undo_stack.undo()  # undo move
        assert abs(next(c for c in proj.clips if c.id == c1_id).timeline_start_sec - 2.0) < 0.05
        model.undo_stack.redo()  # redo move
        assert abs(next(c for c in proj.clips if c.id == c1_id).timeline_start_sec - 0.5) < 0.05

        model.undo_stack.undo()  # undo move again
        model.undo_stack.undo()  # undo A2 audio drop
        assert len(proj.audio_tracks) == 0
        model.undo_stack.redo()  # redo A2 audio drop
        assert len(proj.audio_tracks) == 1

        # 10. Save -> Close -> Reopen persistence
        saved = ctrl.save_project()
        assert saved and saved.exists()
        win.close()
        _flush(app, 60)

        reloaded = load_creative_timeline(saved)
        assert len(reloaded.clips) == 2
        assert abs(reloaded.clips[0].timeline_start_sec - 2.0) < 0.05
        assert len(reloaded.audio_tracks) == 1
        assert abs(reloaded.audio_tracks[0].start_sec - 1.5) < 0.05


def test_frozen_rc_artifacts_intact() -> None:
    manifest = json.loads((ROOT / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
    targets = {
        "release/installer/AI Video Editor Setup.exe",
        "release/portable/AI Video Editor/AI Video Editor.exe",
    }
    checked = 0
    for entry in manifest.get("artifacts", []):
        rel = str(entry.get("path", "")).replace("\\", "/")
        if rel in targets:
            digest = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest().upper()
            assert digest == str(entry["sha256"]).upper(), f"SHA-256 mismatch on {rel}"
            checked += 1
    assert checked == 2


def main() -> int:
    app = QApplication.instance() or QApplication([])
    apply_studio_theme(app)

    tests = [
        ("ai_director_activation_and_workflow", lambda: test_ai_director_activation_and_workflow(app)),
        ("settings_scroll_controls_and_persistence", lambda: test_settings_scroll_controls_and_persistence(app)),
        ("drag_and_drop_media_pool_to_timeline_and_move", lambda: test_drag_and_drop_media_pool_to_timeline_and_move(app)),
        ("frozen_rc_artifacts_intact", test_frozen_rc_artifacts_intact),
    ]
    passed = 0
    failed = 0
    for name, fn in tests:
        t0 = time.perf_counter()
        try:
            fn()
            dt = (time.perf_counter() - t0) * 1000.0
            print(f"[PASS] {name} ({dt:.1f} ms)")
            passed += 1
        except Exception as exc:
            dt = (time.perf_counter() - t0) * 1000.0
            print(f"[FAIL] {name} ({dt:.1f} ms): {exc}")
            failed += 1
    print(f"\nCore Functionality Fixes Summary: {passed}/{len(tests)} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    rc = main()
    sys.stdout.flush()
    os._exit(rc)
