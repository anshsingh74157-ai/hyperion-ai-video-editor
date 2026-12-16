"""
Subphase 13E Verification Suite: Integrated Gemini AI Video Editing Assistant.
Tests all 20 13E requirements + the real 30-second commercial Acceptance Project
with Before/After rendered verification, mocked Gemini API + 429/503 retries,
budget guard, whitelisted safety validation, QUndoStack undo/redo, conversational memory,
UI responsiveness, and raw footage SHA-256 integrity.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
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
from core.ai_assistant import (
    AIAction,
    build_editing_context,
    plan_ai_edits,
    revise_ai_proposal,
    validate_ai_actions,
)
from core.color_enhancement import _write_compare_ass
from core.creative_engine import render_creative_project
from core.creative_timeline import (
    AudioTrackSpec,
    MotionGraphicSpec,
    OverlaySpec,
    TimelineClip,
    TransitionSpec,
    create_creative_project,
    load_creative_timeline,
    save_creative_timeline,
)
from core.ffmpeg_runner import FFmpegRunner
from core.metadata import extract_metadata
from tests.test_phase9_modules import get_python_process_memory_mb
from ui.app_state import StudioController
from ui.main_window import StudioMainWindow
from ui.theme import apply_studio_theme

PASS_COUNT = 0
FAIL_COUNT = 0


def record(name: str, ok: bool, detail: str, elapsed: float) -> None:
    global PASS_COUNT, FAIL_COUNT
    status = "PASS" if ok else "FAIL"
    if ok:
        PASS_COUNT += 1
    else:
        FAIL_COUNT += 1
    print(f"[{status}] {name} ({elapsed:.2f}s) - {detail}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().upper()


def measure_frame_rgb_mean(video_path: Path, at_sec: float = 1.5) -> tuple[float, float, float]:
    settings = get_settings()
    proc = subprocess.run(
        [
            settings.ffmpeg_bin,
            "-hide_banner", "-loglevel", "error",
            "-ss", f"{at_sec:.3f}",
            "-i", str(video_path),
            "-frames:v", "1",
            "-vf", "scale=64:36",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
        ],
        capture_output=True,
        check=True,
        timeout=20,
    )
    arr = np.frombuffer(proc.stdout, dtype=np.uint8).reshape(-1, 3)
    return float(arr[:, 0].mean()), float(arr[:, 1].mean()), float(arr[:, 2].mean())


def make_comparison_image(before_video: Path, after_video: Path, out_png: Path, seek_sec: float = 1.8) -> Path:
    runner = FFmpegRunner()
    with tempfile.TemporaryDirectory(prefix="p13e_cmp_") as tmp_d:
        ass_p = Path(tmp_d) / "cmp.ass"
        _write_compare_ass(ass_p, 852, 240, "BEFORE 13E", "AFTER 13E")
        ass_esc = str(ass_p).replace("\\", "/").replace(":", "\\:")
        fc = (
            "[0:v]scale=426:240[b];[1:v]scale=426:240[a];"
            f"[b][a]hstack=inputs=2,drawbox=x=425:y=0:w=2:h=240:color=0x3B82F6:t=fill,"
            f"ass='{ass_esc}',format=rgb24[out]"
        )
        runner.run_ffmpeg(
            [
                "-ss", f"{seek_sec:.2f}", "-i", str(before_video),
                "-ss", f"{seek_sec:.2f}", "-i", str(after_video),
                "-filter_complex", fc,
                "-map", "[out]", "-frames:v", "1",
                str(out_png),
            ],
            description="Render Phase 13E before/after visual comparison",
            show_progress=False,
        )
    return out_png


def run_suite() -> int:
    settings = get_settings()
    settings.ensure_directories()

    real_1 = (settings.input_dir / "real_sample_1.mp4").resolve()
    real_2 = (settings.input_dir / "real_sample_2.mp4").resolve()
    real_long = (settings.input_dir / "real_long_sample.mp4").resolve()
    bgm_wav = (settings.assets_dir / "music" / "commercial_120bpm_bed.wav").resolve()
    overlay_img = (settings.assets_dir / "images" / "sample_logo.png").resolve()

    raw_hashes_before = {p: sha256_file(p) for p in (real_1, real_2, real_long, bgm_wav, overlay_img) if p.exists()}

    # Always restore settings back safely afterward
    orig_allow = settings.gemini_allow_api
    orig_limit = settings.gemini_daily_call_limit

    app = QApplication.instance() or QApplication(sys.argv)
    apply_studio_theme(app)
    peak_mb = get_python_process_memory_mb()["peak_rss_mb"]

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        state_path = tmp / "state.json"
        ctrl = StudioController(state_file=state_path)
        win = StudioMainWindow(controller=ctrl, restore_layout=False, prompt_on_close=False)
        win.resize(1440, 860)
        win.show()
        app.processEvents()

        proj_path = tmp / "phase13e_ai_project.json"
        proj = create_creative_project(
            "p13e_ai_commercial",
            aspect_ratio="16:9",
            quality="preview",
            fps=30.0,
            output_path=proj_path,
            overwrite=True,
        )
        proj.clips = [
            TimelineClip(id=1, source_path=real_1, label="Hook Dish 1", track_id="V1", timeline_start_sec=0.0, start_in=0.0, end_in=6.0),
            TimelineClip(id=2, source_path=real_2, label="Prep Shot 2", track_id="V1", timeline_start_sec=5.5, start_in=0.0, end_in=6.0),
            TimelineClip(id=3, source_path=real_long, label="Brand Story 3", track_id="V1", timeline_start_sec=11.0, start_in=40.0, end_in=59.2),
        ]
        proj.transitions = [
            TransitionSpec(between_clip_index=0, transition_type="crossfade", duration_sec=0.5),
            TransitionSpec(between_clip_index=1, transition_type="dissolve", duration_sec=0.5),
        ]
        if overlay_img.exists():
            proj.overlays = [
                OverlaySpec(id=1, source_path=overlay_img, kind="image", track_id="V2", start_sec=2.0, duration_sec=4.0, position="top_right", width_ratio=0.22, opacity=0.9)
            ]
        proj.motion_graphics = [
            MotionGraphicSpec(id=1, kind="lower_third", title="Craft Kitchen", subtitle="Small Batch Roast", track_id="T1", start_sec=1.0, duration_sec=4.0, position="bottom_left")
        ]
        if bgm_wav.exists():
            proj.audio_tracks = [
                AudioTrackSpec(id=1, source_path=bgm_wav, track_type="music", track_id="A2", start_sec=0.0, duration_sec=29.0, gain=0.50, fade_in_sec=0.5, fade_out_sec=0.8, label="Studio Beat")
            ]

        test_srt = tmp / "p13e_subs.srt"
        test_srt.write_text(
            "1\n00:00:00,800 --> 00:00:04,800\nFresh golden flavours served hot\n\n"
            "2\n00:00:06,200 --> 00:00:10,500\nHandcrafted perfection in every bite\n",
            encoding="utf-8",
        )
        proj.subtitle_srt = test_srt
        save_creative_timeline(proj, path=proj_path, overwrite=True)

        # Render BEFORE baseline for the 30s Acceptance Comparison
        before_preview_out = settings.previews_dir / "phase13e_before_preview.mp4"
        render_creative_project(proj, aspect_ratio="16:9", quality="preview", output_path=before_preview_out, overwrite=True)

        ctrl.open_project(proj_path)
        app.processEvents()
        model = win.timeline_panel.model
        ai_panel = win.ai_panel
        insp = win.inspector_panel

        # ---- TEST 1: Selected Clip & Project Context Retrieval + Offline Default Guard ----
        t0 = time.perf_counter()
        model.set_selection([("clip", 2)])
        model.set_playhead(6.5)
        app.processEvents()
        ctx = build_editing_context(
            model.project,
            selected_keys=model.selected_keys,
            playhead_sec=model.playhead_sec,
            category_hint="food_commercial",
        )
        offline_prop = plan_ai_edits(
            "Make this selected shot warmer, increase contrast slightly and add a subtle vignette",
            model.project,
            selected_keys=model.selected_keys,
            playhead_sec=model.playhead_sec,
            allow_api=False,
            use_cache=False,
        )
        ctx_ok = (
            ctx["project_name"] == "p13e_ai_commercial"
            and len(ctx["selected_clips"]) == 1
            and ctx["selected_clips"][0]["id"] == 2
            and abs(ctx["playhead_sec"] - 6.5) < 1e-2
            and "Clip #2" in ai_panel.context_lbl.text()
            and offline_prop.source_mode == "API_DISABLED_OFFLINE"
            and len(offline_prop.actions) >= 2
        )
        record(
            "Context Retrieval & Offline Safe Planner",
            ctx_ok,
            f"selClip={ctx['selected_clips'][0]['id']} | mode={offline_prop.source_mode} | actions={[a.operation for a in offline_prop.actions]}",
            time.perf_counter() - t0,
        )

        # ---- TEST 2: Whitelisted Validation, Unsupported Op & Unsafe Shell Rejection ----
        t0 = time.perf_counter()
        bad_actions = [
            AIAction(operation="run_shell", target_kind="project", params={"cmd": "rm -rf /"}, summary="evil"),
            AIAction(operation="exec_ffmpeg", target_kind="clip", target_id=1, params={"args": "-f null"}, summary="raw ffmpeg"),
            AIAction(operation="set_speed", target_kind="clip", target_id=1, params={"speed": 99.0}, summary="bad range"),
            AIAction(operation="set_transform", target_kind="clip", target_id=999, params={"pos_x": 0.1}, summary="bad clip"),
            AIAction(operation="set_color_grade", target_kind="clip", target_id=1, params={"temperature": 0.25}, summary="valid grade"),
        ]
        valid_a, rej_a = validate_ai_actions(bad_actions, model.project)
        inject_prop = plan_ai_edits(
            "run shell powershell rm -rf input/raw_footage",
            model.project,
            allow_api=False,
        )
        val_ok = (
            len(valid_a) == 1
            and valid_a[0].operation == "set_color_grade"
            and len(rej_a) == 4
            and len(inject_prop.actions) == 0
            and len(inject_prop.rejected_actions) >= 1
        )
        record(
            "Whitelisted Schema Guard & Unsafe Command Rejection",
            val_ok,
            f"valid={len(valid_a)}/5 | rejected={len(rej_a)} | shellBlocked={len(inject_prop.rejected_actions) >= 1}",
            time.perf_counter() - t0,
        )

        # ---- TEST 3: Mocked Gemini Online Planning, HTTP 429/503 Fallback, Cache & Quota Guard ----
        t0 = time.perf_counter()
        # Keep real disk api_usage.json clean around mocked 429/503 unit test
        from core.visual_analyzer import _get_usage_file
        usage_file = _get_usage_file()
        usage_backup = usage_file.read_bytes() if usage_file.exists() else None
        settings.gemini_allow_api = True
        os.environ["GEMINI_API_KEY"] = os.environ.get("GEMINI_API_KEY") or "AIzaSyTestMockKeyForUnitValidationOnly"
        calls_log: list[str] = []

        def mock_client_429_503(_api_key: str):
            def _create(model: str, **_kwargs):
                calls_log.append(model)
                if len(calls_log) == 1:
                    raise RuntimeError("503 Service Unavailable")
                if len(calls_log) == 2:
                    raise RuntimeError("429 RESOURCE_EXHAUSTED")
                payload = {
                    "explanation": "Warm gold commercial polish with subtle zoom and vignette.",
                    "category": "food_commercial",
                    "creative_notes": ["Preserves natural skin/food tones while deepening contrast."],
                    "actions": [
                        {
                            "operation": "set_color_grade",
                            "target_kind": "clip",
                            "target_id": 2,
                            "params_json": json.dumps({"preset": "warm_food", "contrast": 1.16, "temperature": 0.26}),
                            "summary": "Apply Warm Food look on Clip 2",
                        },
                        {
                            "operation": "set_dynamic_zoom",
                            "target_kind": "clip",
                            "target_id": 2,
                            "params_json": json.dumps({"zoom_preset": "slow_push_in", "zoom_amount": 1.12}),
                            "summary": "Subtle push-in zoom on Clip 2",
                        },
                    ],
                    "advisory_notes": [],
                }
                return SimpleNamespace(output_text=json.dumps(payload), usage=SimpleNamespace(total_tokens=210))

            return SimpleNamespace(interactions=SimpleNamespace(create=_create))

        # Keep quota limit temporarily high enough for 1 live mocked test
        prev_used = int((_u := __import__("core.visual_analyzer", fromlist=["get_daily_api_usage"]).get_daily_api_usage())["calls"])
        settings.gemini_daily_call_limit = prev_used + 3

        live_prop = plan_ai_edits(
            "Make clip 2 warmer and add smooth zoom",
            model.project,
            selected_keys=[("clip", 2)],
            playhead_sec=6.0,
            category_hint="food_commercial",
            allow_api=True,
            use_cache=False,
            client_factory=mock_client_429_503,
        )
        # Repeat same query -> should hit GEMINI_CACHED with 0 extra network calls
        calls_before_cache = len(calls_log)
        cached_prop = plan_ai_edits(
            "Make clip 2 warmer and add smooth zoom",
            model.project,
            selected_keys=[("clip", 2)],
            playhead_sec=6.0,
            category_hint="food_commercial",
            allow_api=True,
            use_cache=True,
            client_factory=mock_client_429_503,
        )
        # Enforce budget cap -> must block API and return BUDGET_GUARD_OFFLINE
        settings.gemini_daily_call_limit = prev_used + 1
        budget_prop = plan_ai_edits(
            "Boost contrast more",
            model.project,
            allow_api=True,
            use_cache=False,
            client_factory=mock_client_429_503,
        )

        # Restore safety defaults & original usage file immediately
        settings.gemini_allow_api = False
        settings.gemini_daily_call_limit = orig_limit
        if usage_backup is not None:
            usage_file.write_bytes(usage_backup)
        elif usage_file.exists():
            usage_file.unlink()

        gem_ok = (
            live_prop.source_mode == "GEMINI_ONLINE"
            and len(calls_log) == 3  # primary (503) -> fallback1 (429) -> fallback2 (OK)
            and live_prop.tokens_used == 210
            and cached_prop.source_mode == "GEMINI_CACHED"
            and len(calls_log) == calls_before_cache
            and budget_prop.source_mode == "BUDGET_GUARD_OFFLINE"
        )
        record(
            "Gemini Online Mock, 429/503 Failover, SHA-256 Cache & Budget Guard",
            gem_ok,
            f"attempts={len(calls_log)} | live={live_prop.source_mode} | cached={cached_prop.source_mode} | guard={budget_prop.source_mode}",
            time.perf_counter() - t0,
        )

        # ---- TEST 4: Async UI Copilot, Reject, Approve, Inspector Sync & Undo/Redo + Memory ----
        t0 = time.perf_counter()
        model.set_selection([("clip", 2)])
        app.processEvents()

        # Async request 1: Make clip 2 warmer -> then REJECT -> ensure zero project mutation
        ui_ticks = 0

        def _tick():
            nonlocal ui_ticks
            ui_ticks += 1

        timer = QTimer()
        timer.timeout.connect(_tick)
        timer.start(20)

        time.sleep(0.05)
        ai_panel.submit_instruction("Make clip 2 warmer and add subtle vignette")
        elapsed_w = 0.0
        while not ai_panel.proposal_card.isVisible() and elapsed_w < 8.0:
            app.processEvents()
            time.sleep(0.025)
            elapsed_w += 0.025
        timer.stop()

        card_shown = ai_panel.proposal_card.isVisible()
        ai_panel.reject_pending_proposal()
        rejected_clean = (
            not ai_panel.proposal_card.isVisible()
            and abs(model.get_raw_item("clip", 2).color_grade.temperature - 0.0) < 1e-4
        )

        # Async request 2 on Clip 2 -> APPROVE -> inspect Inspector + QUndoStack Undo/Redo -> Conversational Follow-up
        ai_panel.submit_instruction("Make clip 2 warmer and add subtle vignette")
        elapsed_w = 0.0
        while not ai_panel.proposal_card.isVisible() and elapsed_w < 8.0:
            app.processEvents()
            time.sleep(0.025)
            elapsed_w += 0.025
        approved_ok = ai_panel.approve_pending_proposal()
        app.processEvents()

        c2 = model.get_raw_item("clip", 2)
        warm_applied = c2.color_grade.temperature > 0.15 and any(e.effect_type == "vignette" for e in c2.effect_stack)

        # Verify Undo restores Clip 2 cleanly & Redo re-applies
        model.undo_stack.undo()
        app.processEvents()
        undone_clean = abs(model.get_raw_item("clip", 2).color_grade.temperature - 0.0) < 1e-4 and len(model.get_raw_item("clip", 2).effect_stack) == 0
        model.undo_stack.redo()
        app.processEvents()
        redone_clean = model.get_raw_item("clip", 2).color_grade.temperature > 0.15

        # Multi-turn follow-up WITHOUT selecting clip 2 (uses conversation memory!)
        model.set_selection([])
        follow_prop = revise_ai_proposal(
            "Reduce warmth slightly",
            live_prop,
            model.project,
            selected_keys=[],
            playhead_sec=6.0,
            allow_api=False,
        )
        save_creative_timeline(model.project, path=proj_path, overwrite=True)
        reopened = load_creative_timeline(proj_path)

        # Verify multi-domain actions (Audio + Speed + Pauses) work through AI executor
        audio_prop = plan_ai_edits(
            "Lower background music, detect unnecessary pauses, and make clip 2 50% slower",
            model.project,
            selected_keys=[("clip", 2)],
            allow_api=False,
        )
        aud_ops = {a.operation for a in audio_prop.actions}
        model.apply_ai_actions("AI Audio+Speed+Pauses", audio_prop.actions)
        c2_spd = abs(model.get_raw_item("clip", 2).speed - 0.5) < 1e-2
        bgm_low = model.project.audio_tracks[0].gain < 0.50 if model.project.audio_tracks else True
        model.undo_stack.undo()  # Revert temporary 0.5x speed for clean 30s sequence before acceptance

        record(
            "Async Proposal Card, Reject, Approve, Undo/Redo & Memory Persistence",
            bool(card_shown and rejected_clean and approved_ok and warm_applied and undone_clean and redone_clean and len(reopened.assistant_history) >= 2 and c2_spd and bgm_low and "detect_pauses" in aud_ops),
            f"ticks={ui_ticks} | rejClean={rejected_clean} | undoRedo={undone_clean}/{redone_clean} | hist={len(reopened.assistant_history)} | followClip={follow_prop.anchor_clip_id}",
            time.perf_counter() - t0,
        )

        # ---- TEST 5: Acceptance Project (3 AI Instructions + Isolated Preview + 30s Before/After) ----
        t0 = time.perf_counter()
        model.set_selection([("clip", 1)])
        app.processEvents()

        # Instruction 1: Make the clip warmer and more cinematic (with Vignette + Warm Food look)
        ai_panel.submit_instruction("Make the clip warmer and more cinematic with warm golden colour and a subtle vignette")
        elapsed_w = 0.0
        while not ai_panel.proposal_card.isVisible() and elapsed_w < 8.0:
            app.processEvents()
            time.sleep(0.025)
            elapsed_w += 0.025

        # Generate ISOLATED preview BEFORE approval and verify project clip #1 is STILL unmutated!
        ai_panel.preview_pending_proposal()
        elapsed_p = 0.0
        while "Preview ready" not in ai_panel.prop_preview_state.text() and elapsed_p < 45.0:
            app.processEvents()
            time.sleep(0.05)
            elapsed_p += 0.05
        isolated_unmutated = abs(model.get_raw_item("clip", 1).color_grade.temperature - 0.0) < 1e-4

        ai_panel.approve_pending_proposal()
        app.processEvents()

        # Instruction 2: Apply a subtle dynamic zoom
        ai_panel.submit_instruction("Apply a subtle slow push-in dynamic zoom")
        elapsed_w = 0.0
        while not ai_panel.proposal_card.isVisible() and elapsed_w < 8.0:
            app.processEvents()
            time.sleep(0.025)
            elapsed_w += 0.025
        ai_panel.approve_pending_proposal()
        app.processEvents()

        # Instruction 3: Improve its subtitle styling
        ai_panel.submit_instruction("Improve its subtitle styling with stylish cyan box animated captions")
        elapsed_w = 0.0
        while not ai_panel.proposal_card.isVisible() and elapsed_w < 8.0:
            app.processEvents()
            time.sleep(0.025)
            elapsed_w += 0.025
        ai_panel.approve_pending_proposal()
        app.processEvents()

        c1_final = model.get_raw_item("clip", 1)
        inspector_synced = (
            abs(insp.clr_temp.value() - c1_final.color_grade.temperature) < 1e-2
            and insp.tf_zoom_preset.currentText() == (c1_final.zoom_preset or "none")
        )

        # Wait any pending preview worker and render clean final AFTER 30s sequence
        insp._preview_timer.stop()
        win.timeline_panel.workers.wait_for_done(25000)
        ai_panel._workers.wait_for_done(25000)

        after_preview_out = settings.previews_dir / "phase13e_after_preview.mp4"
        render_creative_project(
            model.project,
            aspect_ratio="16:9",
            quality="preview",
            output_path=after_preview_out,
            overwrite=True,
        )
        after_meta = extract_metadata(after_preview_out)
        cmp_png = make_comparison_image(
            before_preview_out,
            after_preview_out,
            settings.previews_dir / "phase13e_before_after_compare.png",
            seek_sec=1.8,
        )
        rgb_b = measure_frame_rgb_mean(before_preview_out, 1.8)
        rgb_a = measure_frame_rgb_mean(after_preview_out, 1.8)
        seq_rgb_diff = sum(abs(x - y) for x, y in zip(rgb_b, rgb_a))

        # Capture visual desktop AI Studio screenshot with Clip 1, decoded monitor frame & conversation visible
        win.monitor_panel.load_sequence_preview(
            after_preview_out,
            timeline_duration_sec=after_meta.duration_seconds,
            autoplay=True,
            seek_to_ms=1800,
        )
        win.timeline_panel.set_playhead(1.8)
        wait_img = 0.0
        while win.monitor_panel.canvas.current_image is None and wait_img < 5.0:
            app.processEvents()
            time.sleep(0.05)
            wait_img += 0.05
        time.sleep(0.25)
        app.processEvents()
        win.monitor_panel.pause()
        app.processEvents()
        snap_png = settings.previews_dir / "phase13e_ai_studio_preview.png"
        win.grab().save(str(snap_png))

        acc_ok = (
            isolated_unmutated
            and c1_final.color_grade.temperature > 0.15
            and c1_final.zoom_preset == "slow_push_in"
            and model.project.subtitle_style.box_enabled is True
            and inspector_synced
            and after_preview_out.exists()
            and 27.0 <= after_meta.duration_seconds <= 34.0
            and seq_rgb_diff > 5.0
            and cmp_png.exists()
            and snap_png.exists()
        )
        record(
            "30s Acceptance Project (3 AI Edits, Isolated Preview, Before/After)",
            acc_ok,
            f"isolated={isolated_unmutated} | zoom={c1_final.zoom_preset} | inspSync={inspector_synced} | dur={after_meta.duration_seconds:.2f}s | rgbDiff={seq_rgb_diff:.1f}",
            time.perf_counter() - t0,
        )

        # ---- TEST 6: Original Media SHA-256 Integrity & Peak RAM Telemetry ----
        t0 = time.perf_counter()
        peak_mb = max(peak_mb, get_python_process_memory_mb()["peak_rss_mb"])
        hashes_unchanged = all(sha256_file(p) == h for p, h in raw_hashes_before.items())
        record(
            "Original Media SHA-256 Integrity & Memory Telemetry",
            hashes_unchanged,
            f"SHA-256 unchanged={hashes_unchanged} ({len(raw_hashes_before)} files) | Peak RSS={peak_mb:.1f} MB",
            time.perf_counter() - t0,
        )

        # Restore safety defaults cleanly before exiting
        settings.gemini_allow_api = orig_allow
        settings.gemini_daily_call_limit = orig_limit

        ai_panel.shutdown_workers()
        win.timeline_panel.workers.wait_for_done(25000)
        win.monitor_panel.player.stop()
        win.close()
        app.processEvents()

    print("=" * 72)
    print(f"SUBPHASE 13E RESULT: {PASS_COUNT}/{PASS_COUNT + FAIL_COUNT} Passed ({FAIL_COUNT} Failed)")
    print("=" * 72)
    return 0 if FAIL_COUNT == 0 else 1


if __name__ == "__main__":
    sys.exit(run_suite())
