"""
Automated verification suite for HYPERION — UI Upgrade 4:
  - Dead-code removal (workspace_stubs.py reduced to EffectsBrowserPanel only)
  - Centralized STUDIO_QSS migration on HyperionPromptBar (zero inline setStyleSheet)
  - TrackHeadersColumn fingerprint guard (zero widget churn across split + undo)
  - ProgramMonitor sequence-scrub duration guard & cross-clip debounce
  - Safe shiboken6.isValid() pruning in StudioMainWindow.resizeEvent()
  - Cache, timer, and QMediaPlayer release on project close
  - Idle timer & CPU hygiene + frozen v1.0.0-rc1 artifact integrity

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

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, QUrl
from PySide6.QtWidgets import QApplication, QTabBar

from ui.components.hyperion_prompt_bar import HyperionPromptBar
from ui.main_window import StudioMainWindow
from ui.theme import apply_studio_theme
from ui.widgets import workspace_stubs


def _flush(app: QApplication, ms: int = 80) -> None:
    t0 = time.monotonic()
    while (time.monotonic() - t0) * 1000.0 < ms:
        app.processEvents()
        time.sleep(0.008)


def test_dead_workspace_stubs_removed() -> None:
    stubs_file = ROOT / "ui" / "widgets" / "workspace_stubs.py"
    assert stubs_file.stat().st_size < 6000, f"workspace_stubs.py too large: {stubs_file.stat().st_size}"
    defined_classes = [
        name for name, obj in vars(workspace_stubs).items()
        if isinstance(obj, type) and obj.__module__ == workspace_stubs.__name__
    ]
    assert defined_classes == ["EffectsBrowserPanel"], f"Unexpected stub classes retained: {defined_classes}"


def test_prompt_bar_centralized_qss(app: QApplication) -> None:
    pb = HyperionPromptBar()
    pb.show()
    _flush(app, 40)
    # Every widget owned by HyperionPromptBar should inherit centralized STUDIO_QSS (no inline QSS strings)
    widgets = [pb] + pb.findChildren(type(pb).__mro__[1])  # QWidget
    inline_hits = [
        (type(w).__name__, w.objectName(), w.styleSheet()[:40])
        for w in widgets
        if w.styleSheet().strip()
    ]
    pb.close()
    assert not inline_hits, f"Unexpected inline stylesheets in HyperionPromptBar: {inline_hits}"
    # Verify source file itself has no setStyleSheet calls
    src = (ROOT / "ui" / "components" / "hyperion_prompt_bar.py").read_text(encoding="utf-8")
    assert "setStyleSheet(" not in src, "hyperion_prompt_bar.py still calls setStyleSheet()"


def test_track_headers_zero_widget_churn(app: QApplication) -> None:
    win = StudioMainWindow(restore_layout=False, prompt_on_close=False)
    sample = ROOT / "output" / "projects" / "sample_30s_ad_timeline.json"
    win.controller.open_project(sample)
    win.show()
    _flush(app, 200)

    tl = win.timeline_panel
    hdr_ids_before = [id(w) for w in tl.track_headers._row_widgets] if hasattr(tl.track_headers, "_row_widgets") else []
    fp_before = tl.track_headers._track_fingerprint
    widgets_before = len(app.allWidgets())

    for i in range(10):
        tl.set_playhead(2.0 + i * 0.4)
        tl.action_split_at_playhead()
        app.processEvents()
        tl.model.undo_stack.undo()
        app.processEvents()

    widgets_after = len(app.allWidgets())
    fp_after = tl.track_headers._track_fingerprint
    assert fp_after == fp_before, "Track fingerprint changed unexpectedly during clip split+undo"
    assert widgets_after == widgets_before, f"Widget churn detected: {widgets_before} -> {widgets_after}"
    if hdr_ids_before:
        hdr_ids_after = [id(w) for w in tl.track_headers._row_widgets]
        assert hdr_ids_after == hdr_ids_before, "Track header widgets were recreated during clip edits"

    # Also verify rapid ruler scrub preserves sequence duration when _scrub_source_path is set
    seq_dur_ms = int(round(tl.model.sequence_duration() * 1000))
    mon = win.monitor_panel
    mon._scrub_source_path = ROOT / "input" / "raw_footage" / "real_sample_2.mp4"
    mon._duration_ms = seq_dur_ms
    mon._on_duration_changed(6250)
    assert mon._duration_ms == seq_dur_ms, f"Sequence duration overwritten during sub-clip scrub: {mon._duration_ms}"
    mon._scrub_source_path = None

    # Test resizeEvent gracefully drops deleted QTabBar pointers
    temp_bar = QTabBar(win)
    win._ghost_tabbars.append(temp_bar)
    temp_bar.deleteLater()
    QCoreApplication.sendPostedEvents(temp_bar, QEvent.Type.DeferredDelete)
    _flush(app, 40)
    win.resize(1400, 820)
    app.processEvents()
    assert temp_bar not in win._ghost_tabbars, "Deleted QTabBar was not pruned from _ghost_tabbars"

    # Test project close stops timers, clears caches, and releases QMediaPlayer source
    tl._strip_cache["dummy"] = object()
    tl._wave_cache["dummy"] = [0.1, 0.2]
    win.controller.close_project()
    _flush(app, 120)
    assert not tl._strip_cache and not tl._wave_cache, "Timeline caches not cleared on project close"
    assert not mon._scrub_load_timer.isActive(), "Scrub debounce timer still active on close"
    assert not tl.ruler._wake_timer.isActive(), "Ruler wake timer still active on close"
    assert mon.player.source() == QUrl(), f"QMediaPlayer source not released: {mon.player.source()}"

    win.close()
    _flush(app, 60)


def test_idle_timers_and_rc_integrity(app: QApplication) -> None:
    win = StudioMainWindow(restore_layout=False, prompt_on_close=False)
    sample = ROOT / "output" / "projects" / "sample_30s_ad_timeline.json"
    win.controller.open_project(sample)
    win.show()
    _flush(app, 320)

    active = [
        (type(t.parent()).__name__ if t.parent() else "None", t.interval(), t.isSingleShot())
        for t in win.findChildren(QTimer)
        if t.isActive()
    ]
    assert len(active) <= 2, f"Too many active idle timers: {active}"
    for owner, interval, single in active:
        assert not single and interval >= 5000, f"Unexpected high-frequency idle timer: {(owner, interval, single)}"

    c0 = time.process_time()
    _flush(app, 1000)
    idle_cpu_ms = (time.process_time() - c0) * 1000.0
    assert idle_cpu_ms < 250.0, f"High idle CPU usage: {idle_cpu_ms:.1f} ms / 1000 ms"

    win.close()
    _flush(app, 60)

    # Confirm frozen v1.0.0-rc1 release binaries remain untouched
    manifest = json.loads((ROOT / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
    targets = {
        "release/installer/AI Video Editor Setup.exe",
        "release/portable/AI Video Editor/AI Video Editor.exe",
    }
    checked = 0
    for entry in manifest.get("artifacts", []):
        rel = str(entry.get("path", "")).replace("\\", "/")
        if rel in targets:
            fp = ROOT / rel
            digest = hashlib.sha256(fp.read_bytes()).hexdigest().upper()
            assert digest == str(entry["sha256"]).upper(), f"SHA-256 mismatch on {rel}"
            checked += 1
    assert checked == 2, f"Expected 2 frozen RC binaries verified, got {checked}"


def main() -> int:
    app = QApplication.instance() or QApplication([])
    apply_studio_theme(app)

    tests = [
        ("dead_workspace_stubs_removed", lambda: test_dead_workspace_stubs_removed()),
        ("prompt_bar_centralized_qss", lambda: test_prompt_bar_centralized_qss(app)),
        ("track_headers_zero_widget_churn", lambda: test_track_headers_zero_widget_churn(app)),
        ("idle_timers_and_rc_integrity", lambda: test_idle_timers_and_rc_integrity(app)),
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

    print(f"\nSummary: {passed}/{len(tests)} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    rc = main()
    sys.stdout.flush()
    os._exit(rc)
