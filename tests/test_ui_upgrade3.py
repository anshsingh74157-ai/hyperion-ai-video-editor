"""
Automated verification suite for HYPERION — UI Upgrade 3:
  - Product rebranding (HYPERION) & user-data / v1.0.0-rc1 artifact preservation
  - HyperionPromptBar (multiline, Enter vs Shift+Enter, attachments, real models,
    exact official thinking_level effort, disabled Web search, slash commands,
    busy/stop cooperative cancellation, draft restore on error, duplicate guard)
  - HyperionWakeSlider (click/drag/keyboard, frame accuracy @ 24/25/30/50/60 FPS,
    boundaries, ruler wave decay, unrelated sliders untouched)
  - Idle CPU & timer hygiene

Returns non-zero exit code if any test fails.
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

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QSlider

from config.branding import DATA_DIR_NAME, PRODUCT_FULL_TITLE, PRODUCT_NAME, PRODUCT_TAGLINE, format_window_title
from config.runtime_paths import APP_DIR_NAME
from core.ai_assistant import get_supported_efforts, list_configured_ai_models, plan_ai_edits
from ui.components import HyperionPromptBar, HyperionWakeSlider
from ui.components.hyperion_prompt_bar import SUPPORTED_SLASH_COMMANDS
from ui.main_window import StudioMainWindow
from ui.theme import apply_studio_theme


def _flush(app: QApplication, ms: int = 80) -> None:
    t0 = time.monotonic()
    while (time.monotonic() - t0) * 1000 < ms:
        app.processEvents()
        time.sleep(0.01)


def _send_key(widget, key, *, shift=False, text=""):
    mods = Qt.KeyboardModifier.ShiftModifier if shift else Qt.KeyboardModifier.NoModifier
    ev = QKeyEvent(QEvent.Type.KeyPress, key, mods, text)
    widget.keyPressEvent(ev)


def test_hyperion_branding_and_data_preservation(app: QApplication) -> None:
    assert PRODUCT_NAME == "HYPERION"
    assert PRODUCT_TAGLINE == "AI Video Editor"
    assert "HYPERION" in PRODUCT_FULL_TITLE
    # Critical: %LOCALAPPDATA% folder name intentionally preserved!
    assert DATA_DIR_NAME == "AI Video Editor"
    assert APP_DIR_NAME == "AI Video Editor"
    assert format_window_title(None) == "HYPERION — No Project"
    assert format_window_title("Demo", dirty=True, aspect_ratio="16:9", quality="1080p") == "Demo * [16:9 | 1080p] — HYPERION"

    win = StudioMainWindow(restore_layout=False, prompt_on_close=False)
    sample = ROOT / "output" / "projects" / "sample_30s_ad_timeline.json"
    assert sample.exists(), "sample_30s_ad_timeline.json missing"
    win.controller.open_project(sample)
    win.show()
    _flush(app, 120)

    assert "HYPERION" in win.windowTitle()
    assert "AI Video Editor Studio" not in win.windowTitle()
    assert win.dock_ai.windowTitle() == "HYPERION AI"
    assert "HYPERION" in win.act_about.text()
    win.close()

    # Verify frozen v1.0.0-rc1 binaries untouched
    manifest = json.loads((ROOT / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
    targets = {
        "release/installer/AI Video Editor Setup.exe",
        "release/portable/AI Video Editor/AI Video Editor.exe",
    }
    checked = 0
    for entry in manifest.get("artifacts", []):
        rel = str(entry.get("path", "")).replace("\\", "/")
        if rel in targets:
            h = hashlib.sha256()
            with (ROOT / rel).open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
            assert h.hexdigest().upper() == str(entry["sha256"]).upper(), f"Modified RC artifact: {rel}"
            checked += 1
    assert checked == 2


def test_prompt_bar_input_attachments_and_models(app: QApplication) -> None:
    os.environ["AI_VEDITOR_REDUCED_MOTION"] = "1"
    pb = HyperionPromptBar()
    pb.setFixedWidth(360)
    pb.show()
    _flush(app, 60)

    # Empty prompt cannot send
    sent = []
    pb.send_requested.connect(lambda txt, meta: sent.append((txt, meta)))
    assert not pb.send_btn.isEnabled()
    pb._trigger_send()
    assert sent == []

    # Shift+Enter creates newline without sending; Enter sends multiline text
    pb.prompt_input.setPlainText("Line one")
    cur = pb.prompt_input.textCursor()
    cur.movePosition(cur.MoveOperation.End)
    pb.prompt_input.setTextCursor(cur)
    _send_key(pb.prompt_input, Qt.Key.Key_Return, shift=True, text="\n")
    assert "\n" in pb.prompt_input.toPlainText() and len(sent) == 0

    pb.prompt_input.setPlainText("Line A\nLine B")
    assert pb.send_btn.isEnabled()
    _send_key(pb.prompt_input, Qt.Key.Key_Return, shift=False, text="\r")
    assert len(sent) == 1 and sent[0][0] == "Line A\nLine B"
    assert pb.prompt_input.toPlainText() == ""

    # Attachments: valid add, duplicate rejected, missing rejected, unsupported rejected, remove works
    with tempfile.TemporaryDirectory() as td:
        good = Path(td) / "notes.txt"
        good.write_text("Warm food ad brief", encoding="utf-8")
        bad = Path(td) / "virus.exe"
        bad.write_bytes(b"MZ")
        ok1, _ = pb.add_attachment(good)
        ok_dup, _ = pb.add_attachment(good)
        ok_miss, _ = pb.add_attachment(Path(td) / "missing.png")
        ok_bad, _ = pb.add_attachment(bad)
        assert ok1 and not ok_dup and not ok_miss and not ok_bad
        assert len(pb.attachments()) == 1
        pb.remove_attachment(pb.attachments()[0])
        assert len(pb.attachments()) == 0

    # Real models only (zero invented Nova models!)
    models = list_configured_ai_models()
    model_keys = [m["key"] for m in models]
    assert "offline_planner" in model_keys
    assert "gemini-3.5-flash-lite" in model_keys
    assert not any("nova" in k.lower() for k in model_keys)

    # Real official thinking_level support per model
    pb.set_model("offline_planner")
    assert not pb.effort_btn.isEnabled()
    assert get_supported_efforts("offline_planner") == []

    pb.set_model("gemini-3.5-flash-lite")
    assert pb.effort_btn.isEnabled()
    assert [k for k, _ in get_supported_efforts("gemini-3.5-flash-lite")] == ["minimal", "low", "medium", "high"]
    pb.set_effort("high")
    assert pb.selected_effort() == "high"

    pb.set_model("gemini-4-hydrogen")
    h_keys = [k for k, _ in get_supported_efforts("gemini-4-hydrogen")]
    assert h_keys == ["low", "medium", "high", "xhigh"] and "minimal" not in h_keys

    # Web search row disabled honestly inside Sources menu
    pb._open_sources_menu()
    _flush(app, 40)
    ws_rows = [r for r in pb._popup._rows if r.key == "web_search"]
    assert len(ws_rows) == 1 and ws_rows[0].disabled
    pb._popup.close()

    # Busy morph blocks duplicate submit & emits stop_requested
    stops = []
    pb.stop_requested.connect(lambda: stops.append(1))
    pb.prompt_input.setPlainText("Hold test")
    pb.set_busy(True)
    assert pb.send_btn.is_busy() and pb.send_btn.isEnabled()
    pb._trigger_send()
    assert len(sent) == 1, "Duplicate send must be blocked while busy"
    pb._on_send_or_stop_clicked()
    assert len(stops) == 1

    # Draft restore on error
    pb.set_busy(False)
    pb.restore_draft("Retry me")
    assert pb.prompt_input.toPlainText() == "Retry me"

    # Real slash commands exist
    cmd_keys = {c["key"] for c in SUPPORTED_SLASH_COMMANDS}
    assert {"explain", "summarize", "pauses", "captions", "grade", "help"}.issubset(cmd_keys)

    pb.shutdown()
    pb.close()


def test_ai_backend_model_effort_and_cancel(app: QApplication) -> None:
    win = StudioMainWindow(restore_layout=False, prompt_on_close=False)
    sample = ROOT / "output" / "projects" / "sample_30s_ad_timeline.json"
    win.controller.open_project(sample)
    proj = win.controller.active_project
    assert proj is not None

    # Mocked Gemini client verifies real model_override + thinking_level pass-through
    seen_calls = []

    class _FakeInteractions:
        def create(self, **kwargs):
            seen_calls.append(kwargs)
            return SimpleNamespace(
                usage=SimpleNamespace(total_tokens=42),
                output_text=json.dumps({
                    "category": "commercial",
                    "explanation": "Warm grade test",
                    "creative_notes": [],
                    "advisory_notes": [],
                    "actions": [{
                        "operation": "set_color_grade",
                        "target_kind": "clip",
                        "target_id": proj.clips[0].id,
                        "params_json": json.dumps({"contrast": 1.12}),
                        "summary": "Boost contrast",
                    }],
                }),
            )

    def _fake_factory(_key):
        return SimpleNamespace(interactions=_FakeInteractions())

    os.environ["GEMINI_API_KEY"] = os.environ.get("GEMINI_API_KEY") or "dummy_test_key_masked"
    prop = plan_ai_edits(
        "Boost contrast",
        proj,
        allow_api=True,
        use_cache=False,
        model_override="gemini-4-hydrogen",
        thinking_level="xhigh",
        client_factory=_fake_factory,
    )
    assert len(seen_calls) == 1
    assert seen_calls[0]["model"] == "gemini-4-hydrogen"
    assert seen_calls[0]["generation_config"]["thinking_level"] == "xhigh"
    assert prop.model_used == "gemini-4-hydrogen"

    # Cooperative cancel_event stops before API call
    cancel_evt = threading.Event()
    cancel_evt.set()
    seen_calls.clear()
    canceled_prop = plan_ai_edits(
        "Canceled request",
        proj,
        allow_api=True,
        use_cache=False,
        cancel_event=cancel_evt,
        client_factory=_fake_factory,
    )
    assert canceled_prop.source_mode == "CANCELED" and len(seen_calls) == 0

    # Local slash commands work without network
    ai = win.ai_panel
    ai._handle_prompt_or_command("/help")
    ai._handle_prompt_or_command("/summarize")
    ai._handle_prompt_or_command("/explain")
    texts = [t.text for t in proj.assistant_history]
    assert any("Slash Commands" in t for t in texts)
    assert any("Project Summary" in t for t in texts)

    # Error draft restoration
    ai._active_req_id = "err123"
    ai._last_prompt_draft = "Keep this draft"
    ai._on_plan_failed("err123", "simulated timeout")
    assert ai.prompt_input.toPlainText() == "Keep this draft"
    assert not ai.prompt_bar.is_busy()
    win.close()


def test_wakeslider_frame_accuracy_and_sync(app: QApplication) -> None:
    os.environ["AI_VEDITOR_REDUCED_MOTION"] = "0"
    ws = HyperionWakeSlider(bars=32, height_px=28)
    ws.setFixedWidth(360)
    ws.show()
    _flush(app, 60)

    # Frame accuracy across 24, 25, 30, 50, 60 FPS (zero off-by-one drift)
    for fps in (24.0, 25.0, 30.0, 50.0, 60.0):
        dur = 12.0
        ws.set_frame_range(dur, fps)
        assert ws.minimum() == 0
        assert ws.maximum() == int(round(dur * fps))
        target_frame = int(round(5.0 * fps))
        ws.set_seconds(5.0, instant=True)
        assert ws.value() == target_frame, f"fps={fps}: got frame {ws.value()} expected {target_frame}"
        assert abs(ws.value_to_seconds() - 5.0) < (0.5 / fps)

    # Boundaries & keyboard navigation
    ws.set_frame_range(10.0, 30.0)
    ws.setValue(-50)
    assert ws.value() == 0
    ws.setValue(9999)
    assert ws.value() == 300
    _send_key(ws, Qt.Key.Key_Home)
    assert ws.value() == 0
    _send_key(ws, Qt.Key.Key_Right)
    assert ws.value() == 1
    _send_key(ws, Qt.Key.Key_PageUp)
    assert ws.value() == 31
    _send_key(ws, Qt.Key.Key_End)
    assert ws.value() == 300

    # Click & drag simulation
    moved = []
    ws.sliderMoved.connect(lambda v: moved.append(v))
    press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(180.0, 14.0), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(260.0, 14.0), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    rel = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(260.0, 14.0), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    ws.mousePressEvent(press)
    ws.mouseMoveEvent(move)
    ws.mouseReleaseEvent(rel)
    assert len(moved) >= 2 and 120 <= ws.value() <= 240

    # Wave timer settles and stops cleanly when idle
    _flush(app, 650)
    assert not ws.is_animating(), "WakeSlider timer must stop once wave settles"
    ws.close()

    # Check StudioMainWindow wiring + unrelated sliders left as QSlider
    win = StudioMainWindow(restore_layout=False, prompt_on_close=False)
    sample = ROOT / "output" / "projects" / "sample_30s_ad_timeline.json"
    win.controller.open_project(sample)
    win.show()
    _flush(app, 120)
    assert isinstance(win.monitor_panel.scrub_slider, HyperionWakeSlider)
    assert isinstance(win.monitor_panel.volume_slider, QSlider)
    assert isinstance(win.timeline_panel.zoom_slider, QSlider)

    # Sync check: Monitor seek updates timecode + WakeSlider
    win.monitor_panel.seek_ms(12500)
    assert win.monitor_panel.timecode_label.text() == "00:00:12:15"
    assert abs(win.monitor_panel.scrub_slider.value_to_seconds() - 12.5) < 0.04

    # Idle CPU check (1s window with zero active animation timers)
    assert not win.monitor_panel.scrub_slider.is_animating()
    assert not win.ai_panel.thinking_loader.is_animating()
    assert not win.status_loader.is_animating()
    c0 = time.process_time()
    _flush(app, 1000)
    cpu_ms = (time.process_time() - c0) * 1000.0
    assert cpu_ms < 250.0, f"Idle CPU too high: {cpu_ms:.1f}ms / 1000ms"
    print(f"  [telemetry] idleCpu={cpu_ms:.1f}ms/1000ms")
    win.close()


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    apply_studio_theme(app)

    tests = [
        ("hyperion_branding_and_data_preservation", lambda: test_hyperion_branding_and_data_preservation(app)),
        ("prompt_bar_input_attachments_and_models", lambda: test_prompt_bar_input_attachments_and_models(app)),
        ("ai_backend_model_effort_and_cancel", lambda: test_ai_backend_model_effort_and_cancel(app)),
        ("wakeslider_frame_accuracy_and_sync", lambda: test_wakeslider_frame_accuracy_and_sync(app)),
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

    print(f"UI UPGRADE 3 SUITE: {len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
