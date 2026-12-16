"""
Automated verification suite for UI Upgrade 2 — Precision Alignment,
StatefulButton lifecycle, GlideSelect behavior, Qt 6.12 ghost QTabBar pruning,
and frozen v1.0.0-rc1 release artifact SHA-256 integrity.

Returns non-zero exit code if any test fails.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QComboBox, QHBoxLayout, QToolButton, QWidget

from ui.components import GlideOption, GlideSelect, StatefulButton
from ui.dialogs import ExportDialog, SettingsDialog
from ui.main_window import StudioMainWindow
from ui.theme import (
    ANIM_DURATIONS_MS,
    BRAND_BLACK,
    BRAND_CORAL,
    BRAND_CYPRUS,
    BRAND_SAND,
    CONTROL_H,
    ICON_BTN_SIZE,
    ICON_SIZES,
    RADII,
    SPACING,
    apply_studio_theme,
)


def _flush(app: QApplication, ms: int = 80) -> None:
    t0 = time.monotonic()
    while (time.monotonic() - t0) * 1000 < ms:
        app.processEvents()
        time.sleep(0.01)


def _assert_uniform(name: str, widgets: list[tuple[str, QWidget]], expected_h: int, *, square: bool = False) -> None:
    for lbl, w in widgets:
        g = w.geometry()
        assert g.height() == expected_h, f"{name}: {lbl} height={g.height()} expected={expected_h}"
        if square:
            assert g.width() == g.height(), f"{name}: {lbl} not square ({g.width()}x{g.height()})"


def test_design_tokens_and_palette() -> None:
    assert BRAND_BLACK == "#000000"
    assert BRAND_CORAL == "#F45745"
    assert BRAND_SAND == "#F0EDE5"
    assert BRAND_CYPRUS == "#004643"
    assert CONTROL_H["sm"] == 26 and CONTROL_H["md"] == 30 and CONTROL_H["lg"] == 34
    assert ICON_SIZES["sm"] == 14 and ICON_SIZES["md"] == 16 and ICON_SIZES["lg"] == 20 and ICON_SIZES["xl"] == 24
    assert ICON_BTN_SIZE["sm"] == 26 and ICON_BTN_SIZE["md"] == 30
    assert SPACING["xs"] == 4 and SPACING["sm"] == 8 and SPACING["md"] == 12
    assert "md" in RADII and "glide_pop" in ANIM_DURATIONS_MS


def test_main_window_precision_and_tabbars(app: QApplication) -> None:
    win = StudioMainWindow(restore_layout=False, prompt_on_close=False)
    try:
        _verify_main_window_precision_and_tabbars(app, win)
    finally:
        win.close()


def _verify_main_window_precision_and_tabbars(app: QApplication, win: StudioMainWindow) -> None:
    sample_proj = ROOT / "output" / "projects" / "sample_30s_ad_timeline.json"
    if sample_proj.exists():
        win.controller.open_project(sample_proj)

    win.resize(1366, 768)
    win.show()
    _flush(app, 180)

    tb_btns = [w for w in win.main_toolbar.findChildren(QToolButton) if w.isVisible()]
    assert len(tb_btns) >= 8
    _assert_uniform("MAIN_TOOLBAR", [(f"t{i}", w) for i, w in enumerate(tb_btns)], CONTROL_H["md"])

    mon = win.monitor_panel
    _assert_uniform("MONITOR_MODE_STRIP", [
        ("radio", mon.mode_radio), ("proxy", mon.proxy_toggle_btn),
        ("guides", mon.guides_btn), ("full", mon.fullscreen_btn),
        ("tc", mon.timecode_label), ("dur", mon.duration_label),
    ], CONTROL_H["sm"])
    _assert_uniform("MONITOR_TRANSPORT_SQ", [
        ("start", mon.start_btn), ("back", mon.step_back_btn),
        ("stop", mon.stop_btn), ("fwd", mon.step_fwd_btn),
        ("end", mon.end_btn), ("mute", mon.mute_btn),
    ], CONTROL_H["md"], square=True)
    assert mon.play_btn.width() == 80 and mon.play_btn.height() == CONTROL_H["md"]

    ml = win.media_panel
    _assert_uniform("MEDIA_ROW1", [("imp", ml.import_btn), ("fold", ml.folder_btn), ("view", ml.view_mode_radio)], CONTROL_H["sm"])
    _assert_uniform("MEDIA_ROW2", [("type", ml.type_select), ("sort", ml.sort_select)], CONTROL_H["sm"])
    _assert_uniform("MEDIA_ROW3", [("proxy", ml.proxy_select), ("build", ml.gen_proxy_btn), ("rm", ml.remove_btn)], CONTROL_H["sm"])

    tl = win.timeline_panel
    _assert_uniform("TIMELINE_TB", [
        ("undo", tl.undo_btn), ("redo", tl.redo_btn), ("split", tl.split_btn),
        ("dup", tl.dup_btn), ("del", tl.del_btn), ("rip", tl.ripple_btn),
        ("ttl", tl.title_btn), ("mrk", tl.marker_btn), ("trk", tl.add_track_btn),
        ("snap", tl.snap_btn), ("prev", tl.preview_seq_btn), ("badge", tl.seq_status_lbl),
        ("fit", tl.fit_btn), ("z-", tl.zoom_out_btn), ("z+", tl.zoom_in_btn),
    ], CONTROL_H["sm"])
    _assert_uniform("TIMELINE_ZOOM_SQ", [("z-", tl.zoom_out_btn), ("z+", tl.zoom_in_btn)], CONTROL_H["sm"], square=True)

    ai = win.ai_panel
    _assert_uniform("AI_PROMPT_TOOLS", [
        ("plus", ai.prompt_bar.plus_btn), ("model", ai.prompt_bar.model_btn),
        ("effort", ai.prompt_bar.effort_btn), ("mic", ai.prompt_bar.mic_btn),
        ("send", ai.prompt_bar.send_btn),
    ], CONTROL_H["sm"])
    assert ai.prompt_bar.send_btn.width() == 26 and ai.prompt_bar.send_btn.height() == 26

    insp = win.inspector_panel
    _assert_uniform("INSP_HEADER", [("prev", insp.refresh_btn), ("proj", insp.edit_btn)], CONTROL_H["sm"])
    tab_texts = [insp.tabs.tabText(i) for i in range(insp.tabs.count())]
    assert tab_texts == ["Transform", "Color", "FX", "Audio", "Text", "Keys", "Info"], f"Unexpected tabs: {tab_texts}"
    for i in range(insp.tabs.count()):
        assert insp.tabs.tabToolTip(i), f"Missing tooltip on Inspector tab {i}"

    # Verify Qt 6.12 ghost QTabBar pruning across all 4 studio resolutions
    for w, h in ((1280, 720), (1366, 768), (1600, 900), (1920, 1080)):
        win.resize(w, h)
        _flush(app, 120)
        vis_bars = [tb for tb in win.findChildren(QWidget) if type(tb).__name__ == "QTabBar" and tb.parent() is win and tb.isVisible()]
        assert len(vis_bars) == 2, f"Expected 2 visible dock QTabBars at {w}x{h}, got {len(vis_bars)}"

    # Ensure Render Queue <-> Timeline switching still works after ghost pruning
    win.dock_render_queue.raise_()
    _flush(app, 60)
    assert win.dock_render_queue.isVisible()
    win.dock_timeline.raise_()
    _flush(app, 60)
    assert win.dock_timeline.isVisible()

    # Dialog alignment checks
    proj = win.controller.active_project
    if proj is not None:
        ed = ExportDialog(proj, win.controller.preferences, win)
        ed.show()
        _flush(app, 100)
        _assert_uniform("EXPORT_RATE_ROW", [
            ("ep", ed.encoder_preset_select), ("rm", ed.rate_mode_select),
            ("cq", ed.cq_spin), ("br", ed.bitrate_spin),
        ], CONTROL_H["md"])
        _assert_uniform("EXPORT_AUDIO_ROW", [
            ("ac", ed.audio_codec_select), ("ab", ed.audio_bitrate_select),
            ("sr", ed.sample_rate_select), ("ch", ed.channels_select),
        ], CONTROL_H["md"])
        _assert_uniform("EXPORT_ACTIONS", [
            ("cancel", ed.cancel_btn), ("enq", ed.enqueue_btn), ("now", ed.export_now_btn),
        ], CONTROL_H["md"])
        ed.close()

    sd = SettingsDialog(win.controller.preferences, win)
    sd.show()
    _flush(app, 100)
    _assert_uniform("SETTINGS_HW", [
        ("nv", sd.nvenc_preset_select), ("prx", sd.preview_height_radio), ("as", sd.autosave_spin),
    ], CONTROL_H["md"])
    _assert_uniform("SETTINGS_AI", [
        ("wm", sd.whisper_model_select), ("wc", sd.whisper_compute_radio),
        ("gm", sd.gemini_model_select), ("lim", sd.gemini_limit_spin),
    ], CONTROL_H["md"])
    sd.close()


def test_stateful_button_lifecycle(app: QApplication) -> None:
    os.environ["AI_VEDITOR_REDUCED_MOTION"] = "0"
    host = QWidget()
    lay = QHBoxLayout(host)
    btn = StatefulButton("Render Preview", role="primaryButton", control_tier="md", success_hold_ms=300)
    clicks = []
    btn.clicked.connect(lambda: clicks.append(1))
    lay.addWidget(btn)
    host.show()
    _flush(app, 60)

    idle_w = btn.width()
    idle_hint_w = btn.sizeHint().width()

    btn.set_loading("Rendering")
    _flush(app, 40)
    assert btn.is_loading() and btn.button_state() == "loading"
    assert btn.minimumWidth() >= idle_w
    assert btn.sizeHint().width() >= idle_hint_w
    assert btn.is_animating(), "Spinner timer should run when visible and loading"

    # Duplicate mouse click & Enter/Space must be blocked while loading
    press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(10, 10), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    rel = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(10, 10), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    btn.mousePressEvent(press)
    btn.mouseReleaseEvent(rel)
    btn.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))
    assert len(clicks) == 0, "Clicks must be blocked during loading state"

    # Hiding stops active spinner timer cleanly
    host.hide()
    _flush(app, 30)
    assert not btn.is_animating(), "hideEvent must stop spinner timer"
    host.show()
    _flush(app, 30)
    assert btn.is_animating(), "showEvent should resume spinner if still loading"

    # Success stops spinner and auto-resets to idle
    btn.set_success("Ready", auto_reset_ms=300)
    _flush(app, 30)
    assert btn.button_state() == "success"
    assert not btn.is_animating()
    _flush(app, 420)
    assert btn.button_state() == "idle"
    assert btn.text() == "Render Preview"

    # Error stops spinner, cancelled returns to idle
    btn.set_loading("Working")
    _flush(app, 20)
    btn.set_error("Failed")
    assert btn.button_state() == "error" and not btn.is_animating()
    btn.set_cancelled()
    assert btn.button_state() == "idle" and not btn.is_animating()

    # Clicking works again once idle
    btn.click()
    assert len(clicks) == 1
    host.close()


def test_glide_select_sync_and_keyboard(app: QApplication) -> None:
    os.environ["AI_VEDITOR_REDUCED_MOTION"] = "1"
    host = QWidget()
    lay = QHBoxLayout(host)
    combo = QComboBox(host)
    combo.addItem("Alpha Option", "alpha")
    combo.addItem("Beta Option", "beta")
    combo.addItem("Gamma Option", "gamma")
    sel = GlideSelect.from_combo(
        combo,
        tags={"alpha": "A", "beta": "B", "gamma": "G"},
        size="md",
        menu_width=200,
        parent=host,
    )
    assert not combo.isVisible()
    lay.addWidget(sel)
    host.show()
    _flush(app, 50)

    # Bidirectional sync: GlideSelect -> QComboBox and QComboBox -> GlideSelect
    sel.set_value("beta", emit_signal=True)
    assert sel.value() == "beta" and combo.currentData() == "beta"
    combo.setCurrentIndex(2)
    assert sel.value() == "gamma" and sel.current_text() == "Gamma Option"

    # Open popup, navigate via keyboard Home / ArrowDown / Typeahead / Enter
    sel.open_menu()
    _flush(app, 40)
    assert sel.is_open()
    pop = sel.popup_widget()
    pop.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Home, Qt.KeyboardModifier.NoModifier))
    pop.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier))
    pop.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
    _flush(app, 40)
    assert not sel.is_open()
    assert not sel.is_animating()
    assert sel.value() == "beta" and combo.currentData() == "beta"

    # Typeahead jumps to Alpha & Escape closes cleanly without changing selection
    sel.open_menu()
    _flush(app, 30)
    pop.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a"))
    pop.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    _flush(app, 30)
    assert not sel.is_open()
    assert not sel.is_animating()
    assert sel.value() == "beta"

    # Standalone GlideOption test + disabled skip
    sel2 = GlideSelect([
        GlideOption("one", "One"),
        GlideOption("two", "Two", disabled=True),
        GlideOption("three", "Three"),
    ])
    sel2.set_value("two")
    assert sel2.value() == "one", "Disabled option must not be selected"
    host.close()


def test_release_candidate_artifacts_unchanged() -> None:
    manifest_path = ROOT / "RELEASE_MANIFEST.json"
    assert manifest_path.exists(), "RELEASE_MANIFEST.json missing"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    targets = {
        "release/installer/AI Video Editor Setup.exe",
        "release/portable/AI Video Editor/AI Video Editor.exe",
    }
    checked = 0
    for entry in data.get("artifacts", []):
        rel = str(entry.get("path", "")).replace("\\", "/")
        if rel not in targets:
            continue
        expected = str(entry.get("sha256", "")).upper()
        fpath = ROOT / rel
        assert fpath.exists(), f"Missing frozen RC artifact: {rel}"
        h = hashlib.sha256()
        with fpath.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        actual = h.hexdigest().upper()
        assert actual == expected, f"Frozen RC artifact modified: {rel} expected={expected} actual={actual}"
        checked += 1
    assert checked == 2, f"Expected to verify 2 frozen RC binary artifacts, verified {checked}"


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    apply_studio_theme(app)

    tests = [
        ("design_tokens_and_palette", lambda: test_design_tokens_and_palette()),
        ("main_window_precision_and_tabbars", lambda: test_main_window_precision_and_tabbars(app)),
        ("stateful_button_lifecycle", lambda: test_stateful_button_lifecycle(app)),
        ("glide_select_sync_and_keyboard", lambda: test_glide_select_sync_and_keyboard(app)),
        ("release_candidate_artifacts_unchanged", lambda: test_release_candidate_artifacts_unchanged()),
    ]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"[PASS] {name}")
        except Exception as exc:
            import traceback
            failed += 1
            print(f"[FAIL] {name}: {exc!r}")
            traceback.print_exc()

    print(f"UI PRECISION SUITE: {len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
