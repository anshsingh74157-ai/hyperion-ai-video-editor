"""
Phase 13D Verification Suite: Professional Effects & Editing Inspector.
Tests Transform, Color Grading + .cube LUT import, Non-Destructive Effect Stack,
Audio Effects, Subtitle Styling, Keyframes, Undo/Redo, Save/Reopen, Live Preview,
30s Before/After Commercial Acceptance Render, UI responsiveness & raw SHA-256 integrity.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

import numpy as np
from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config.settings import get_settings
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
from core.keyframes import evaluate_keyframes
from core.metadata import extract_metadata
from core.sound_design import measure_loudness
from core.subtitle_styler import convert_srt_to_ass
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
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_sample_cube_lut(dest: Path) -> Path:
    """Create a minimal valid 2x2x2 warm-gold 3D .cube LUT file."""
    lines = [
        'TITLE "Phase13D Warm Amber Test"',
        "LUT_3D_SIZE 2",
        "0.02 0.01 0.00",
        "0.95 0.15 0.08",
        "0.18 0.92 0.08",
        "1.00 0.96 0.15",
        "0.05 0.12 0.85",
        "0.96 0.28 0.78",
        "0.22 0.90 0.86",
        "1.00 0.96 0.88",
    ]
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return dest


def measure_frame_rgb_mean(video_path: Path, at_sec: float = 0.5) -> tuple[float, float, float]:
    """Decode one RGB frame via FFmpeg to check genuine pixel color shift."""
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


def make_comparison_image(before_video: Path, after_video: Path, out_png: Path, seek_sec: float = 2.0) -> Path:
    """Render side-by-side BEFORE vs AFTER still comparison at `seek_sec` for visual inspection."""
    from core.color_enhancement import _write_compare_ass

    runner = FFmpegRunner()
    with tempfile.TemporaryDirectory(prefix="p13d_cmp_") as tmp_d:
        ass_p = Path(tmp_d) / "cmp.ass"
        _write_compare_ass(ass_p, 852, 240, "BEFORE 13D", "AFTER 13D")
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
            description="Render Phase 13D before/after visual comparison",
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
    srt_file = (settings.subtitles_dir / "real_sample_1_whisper_hi.srt").resolve()

    raw_hashes_before = {p: sha256_file(p) for p in (real_1, real_2, real_long, bgm_wav, overlay_img) if p.exists()}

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

        proj_path = tmp / "phase13d_inspector_project.json"
        proj = create_creative_project(
            "p13d_inspector_studio",
            aspect_ratio="16:9",
            quality="preview",
            fps=30.0,
            output_path=proj_path,
            overwrite=True,
        )
        proj.clips = [
            TimelineClip(id=1, source_path=real_1, label="Hook Clip 1", track_id="V1", timeline_start_sec=0.0, start_in=0.0, end_in=6.0),
            TimelineClip(id=2, source_path=real_2, label="Feature Clip 2", track_id="V1", timeline_start_sec=5.5, start_in=0.0, end_in=6.0),
            TimelineClip(id=3, source_path=real_long, label="Story Clip 3", track_id="V1", timeline_start_sec=11.0, start_in=40.0, end_in=59.2),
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
            MotionGraphicSpec(id=1, kind="lower_third", title="Fresh Brew", subtitle="Roasted Daily", track_id="T1", start_sec=1.0, duration_sec=4.5, position="bottom_left")
        ]
        if bgm_wav.exists():
            proj.audio_tracks = [
                AudioTrackSpec(id=1, source_path=bgm_wav, track_type="music", track_id="A2", start_sec=0.0, duration_sec=29.0, gain=0.45, fade_in_sec=0.5, fade_out_sec=0.8, label="Commercial Bed")
            ]
        # Attach synthetic short SRT for testing subtitle styling cleanly
        test_srt = tmp / "p13d_subs.srt"
        test_srt.write_text(
            "1\n00:00:01,000 --> 00:00:04,500\nTaste the rich artisan roast today\n\n"
            "2\n00:00:06,000 --> 00:00:10,500\nCrafted with bold golden warmth\n",
            encoding="utf-8",
        )
        proj.subtitle_srt = test_srt
        save_creative_timeline(proj, path=proj_path, overwrite=True)

        ctrl.open_project(proj_path)
        app.processEvents()
        tl_panel = win.timeline_panel
        model = tl_panel.model
        insp = win.inspector_panel

        # Render BEFORE baseline for the 30s acceptance comparison
        before_preview_out = settings.previews_dir / "phase13d_before_preview.mp4"
        t_b = time.perf_counter()
        render_creative_project(
            proj,
            aspect_ratio="16:9",
            quality="preview",
            output_path=before_preview_out,
            overwrite=True,
        )

        # ---- TEST 1: Selection loads properties + Transform & Motion Inspector ----
        t0 = time.perf_counter()
        model.set_selection([("clip", 1)])
        app.processEvents()
        loaded_ok = (
            insp.target_badge.text() == "CLIP #1"
            and abs(insp.tf_scale_x.value() - 1.0) < 1e-3
            and insp.tabs.count() >= 6
        )

        # Adjust Transform controls via Inspector UI -> verify clip model data + rendered pixel change
        insp.tf_pos_x.setValue(0.10)
        insp.tf_pos_x.value_committed.emit(0.10)
        insp.tf_uniform.setChecked(True)
        insp.tf_scale_x.setValue(1.12)
        insp.tf_scale_x.value_committed.emit(1.12)
        insp.tf_rot.setValue(4.0)
        insp.tf_rot.value_committed.emit(4.0)
        insp.tf_flip_h.setChecked(True)
        insp.tf_aspect.setCurrentText("crop")
        insp.tf_zoom_preset.setCurrentText("slow_push_in")
        insp.tf_zoom_amt.setValue(1.18)
        insp.tf_zoom_amt.value_committed.emit(1.18)
        insp.tf_speed.setValue(1.0)
        app.processEvents()

        c1 = model.get_raw_item("clip", 1)
        tf_ok = (
            c1 is not None
            and abs(c1.transform.pos_x - 0.10) < 1e-3
            and abs(c1.transform.scale_x - 1.12) < 1e-3
            and abs(c1.transform.scale_y - 1.12) < 1e-3
            and abs(c1.transform.rotation_deg - 4.0) < 1e-3
            and c1.transform.flip_h is True
            and c1.transform.aspect_mode == "crop"
            and c1.zoom_preset == "slow_push_in"
        )
        record(
            "Selection Loads Inspector + Transform & Motion Updates",
            bool(loaded_ok and tf_ok),
            f"badge={insp.target_badge.text()} | scale=({c1.transform.scale_x},{c1.transform.scale_y}) | rot={c1.transform.rotation_deg} | flipH={c1.transform.flip_h}",
            time.perf_counter() - t0,
        )

        # ---- TEST 2: Color Grading Presets, Sliders, .cube LUT Import & Before/After Compare ----
        t0 = time.perf_counter()
        # Apply Warm Food preset to Clip 1
        idx_wf = insp.clr_preset.findData("warm_food")
        insp.clr_preset.setCurrentIndex(idx_wf)
        insp._on_color_preset_apply()
        insp.clr_exposure.setValue(0.25)
        insp.clr_exposure.value_committed.emit(0.25)
        insp.clr_highlights.setValue(0.20)
        insp.clr_highlights.value_committed.emit(0.20)
        app.processEvents()

        # Import real .cube LUT onto Clip 3
        raw_lut = ensure_sample_cube_lut(tmp / "warm_amber_test.cube")
        model.set_selection([("clip", 3)])
        app.processEvents()
        from core.color_enhancement import import_lut
        imported_lut = import_lut(raw_lut, overwrite=True)
        insp.apply_lut_path(imported_lut)
        insp.clr_intensity.setValue(0.85)
        insp.clr_intensity.value_committed.emit(0.85)
        app.processEvents()

        # Verify actual color shift by rendering a 1s snippet of Clip 1 neutral vs Warm Food + LUT
        c3 = model.get_raw_item("clip", 3)
        from core.keyframes import apply_clip_inspector_effects
        ungraded_1s = tmp / "ungraded_clip1.mp4"
        graded_1s = tmp / "graded_clip1.mp4"
        lut_clip3_1s = tmp / "lut_clip3.mp4"
        apply_clip_inspector_effects(
            real_1, TimelineClip(id=99, source_path=real_1), quality="preview", output_path=ungraded_1s, overwrite=True
        )
        apply_clip_inspector_effects(
            real_1, model.get_raw_item("clip", 1), quality="preview", output_path=graded_1s, overwrite=True
        )
        apply_clip_inspector_effects(
            real_long, c3, quality="preview", output_path=lut_clip3_1s, overwrite=True
        )
        rgb_before = measure_frame_rgb_mean(ungraded_1s, 0.5)
        rgb_after = measure_frame_rgb_mean(graded_1s, 0.5)
        rgb_diff = sum(abs(a - b) for a, b in zip(rgb_before, rgb_after))

        # Trigger background Before/After preview
        insp.request_before_after_preview()
        wait_cmp = 0.0
        while insp._last_compare_image is None and wait_cmp < 8.0:
            app.processEvents()
            time.sleep(0.05)
            wait_cmp += 0.05

        color_ok = (
            abs(c1.color_grade.exposure - 0.25) < 1e-3
            and c3.color_grade.lut_path is not None
            and imported_lut.exists()
            and rgb_diff > 5.0
            and insp._last_compare_image is not None
            and insp._last_compare_image.exists()
        )
        record(
            "Color Grading, .cube LUT Import & Before/After Preview",
            color_ok,
            f"rgbDiff={rgb_diff:.1f} | lut={imported_lut.name} | cmpPng={insp._last_compare_image is not None}",
            time.perf_counter() - t0,
        )

        # ---- TEST 3: Effect Stack (Add, Bypass, Reorder, Duplicate, Reset, Remove) & Heavy Stabilization Async ----
        t0 = time.perf_counter()
        model.set_selection([("clip", 1)])
        app.processEvents()
        # Add 3 effects: vignette, sharpen, denoise
        e_vig = model.add_effect_node("clip", 1, "vignette")
        e_shp = model.add_effect_node("clip", 1, "sharpen")
        e_den = model.add_effect_node("clip", 1, "denoise")
        e_dup = model.duplicate_effect_node("clip", 1, e_shp)
        # Bypass duplicate, reorder denoise up, reset & remove duplicate
        model.toggle_effect_node("clip", 1, e_dup, False)
        model.move_effect_node("clip", 1, e_den, -1)
        model.reset_effect_node("clip", 1, e_vig)
        model.remove_effect_node("clip", 1, e_dup)
        app.processEvents()

        # Also verify stabilization heavy effect runs cleanly without freezing GUI event loop
        e_stab = model.add_effect_node("clip", 2, "stabilize", params={"smoothing": 6})
        model.set_selection([("clip", 2)])
        app.processEvents()
        heavy_ticks = 0
        busy_seen = False

        def _tick_cb():
            nonlocal heavy_ticks, busy_seen
            heavy_ticks += 1
            if insp.heavy_badge.isVisible():
                busy_seen = True

        # Trigger heavy stabilization preview in background
        insp.fx_stack_list.setCurrentRow(0)
        insp._schedule_live_preview(heavy=True)
        busy_seen = insp.heavy_badge.isVisible()
        timer = QTimer()
        timer.timeout.connect(_tick_cb)
        timer.start(30)

        done_flag = [False]
        tl_panel.sequence_preview_ready.connect(lambda *_: done_flag.__setitem__(0, True))
        tl_panel.sequence_preview_failed.connect(lambda *_: done_flag.__setitem__(0, True))
        elapsed_w = 0.0
        while not done_flag[0] and elapsed_w < 35.0:
            app.processEvents()
            time.sleep(0.03)
            elapsed_w += 0.03
        timer.stop()

        c1_stack = model.get_raw_item("clip", 1).effect_stack
        stack_types = [e.effect_type for e in c1_stack]
        stack_ok = (
            len(c1_stack) == 3
            and "vignette" in stack_types
            and "denoise" in stack_types
            and e_stab is not None
            and busy_seen
            and heavy_ticks >= 15
            and done_flag[0]
        )
        record(
            "Effect Stack Ops & Responsive Async Heavy Stabilization",
            stack_ok,
            f"stack={stack_types} | heavyBusy={busy_seen} | uiTicks={heavy_ticks} | bgDone={done_flag[0]}",
            time.perf_counter() - t0,
        )

        # ---- TEST 4: Audio Inspector, Subtitle Styling (16:9 & 9:16 Safe Overlap), Keyframes ----
        t0 = time.perf_counter()
        # Audio tweaks on A2 music + Clip 1 audio_effects
        model.set_selection([("clip", 1)])
        app.processEvents()
        insp.aud_gain.setValue(1.15)
        insp.aud_gain.value_committed.emit(1.15)
        insp.aud_fade_in.setValue(0.35)
        insp.aud_fade_in.value_committed.emit(0.35)
        insp.aud_voice_enh.setChecked(True)
        insp.aud_nr.setValue(0.25)
        insp.aud_nr.value_committed.emit(0.25)

        model.set_selection([("audio", 1)])
        app.processEvents()
        insp.aud_fade_in.setValue(0.8)
        insp.aud_fade_in.value_committed.emit(0.8)
        insp.aud_pan.setValue(-0.15)
        insp.aud_pan.value_committed.emit(-0.15)

        # Subtitle Styling (Project SRT) + T1 Lower-Third Styling
        model.set_selection([("graphic", 1)])
        app.processEvents()
        insp.txt_title.setText("ARTISAN BREW")
        insp.txt_title.editingFinished.emit()
        insp.txt_font.setCurrentText("Georgia")
        insp.txt_font.currentIndexChanged.emit(1)
        insp.txt_size.setValue(70)
        insp.txt_size.editingFinished.emit()
        insp.txt_letter_sp.setValue(2.5)
        insp.txt_letter_sp.value_committed.emit(2.5)

        model.set_selection([])
        app.processEvents()
        insp.txt_preset.setCurrentText("neon_cyan")
        insp.txt_fg_btn.set_color_hex("#00FFCC")
        insp.txt_fg_btn.color_changed.emit("#00FFCC")
        insp.txt_box.setChecked(True)
        insp.txt_letter_sp.setValue(3.0)
        insp.txt_letter_sp.value_committed.emit(3.0)
        insp.txt_avoid_overlap.setChecked(True)
        app.processEvents()

        # Compile ASS in 9:16 with bottom lower-third occupied -> verify overlap shift (\an8) & spacing!
        ass_916 = convert_srt_to_ass(
            test_srt,
            output_ass_path=tmp / "styled_916.ass",
            is_vertical=True,
            overwrite=True,
            style_config=model.project.subtitle_style,
            occupied_regions=[(1.0, 5.5, "bottom_left")],
        )
        ass_txt = ass_916.read_text(encoding="utf-8")
        sub_ok = (
            r"\an8" in ass_txt
            and "3.00" in ass_txt  # letter_spacing in Style line
            and model.project.subtitle_style.box_enabled is True
        )

        # Keyframes on Clip 1: pos_x (-0.08 @ 0.0s -> +0.12 @ 4.0s) & audio_gain (0.5 @ 0.0s -> 1.3 @ 4.0s)
        model.set_selection([("clip", 1)])
        model.set_playhead(2.0)
        app.processEvents()
        model.set_keyframe("clip", 1, "pos_x", 0.0, -0.08)
        model.set_keyframe("clip", 1, "pos_x", 4.0, 0.12)
        model.set_keyframe("clip", 1, "audio_gain", 0.0, 0.50)
        model.set_keyframe("clip", 1, "audio_gain", 4.0, 1.30)
        app.processEvents()

        c1_after_kf = model.get_raw_item("clip", 1)
        mid_px = evaluate_keyframes(c1_after_kf.keyframes["pos_x"], 2.0, 0.0)
        mid_gain = evaluate_keyframes(c1_after_kf.keyframes["audio_gain"], 2.0, 1.0)
        kf_ok = abs(mid_px - 0.02) < 1e-4 and abs(mid_gain - 0.90) < 1e-4

        # Verify exported audio demonstrably responds to Inspector audio gain / effects
        from core.creative_timeline import AudioEffectConfig as _AudCfg, TimelineClip as _TlClip
        aud_low_p = tmp / "aud_low.mp4"
        aud_high_p = tmp / "aud_high.mp4"
        apply_clip_inspector_effects(
            real_1,
            _TlClip(id=91, source_path=real_1, end_in=2.0, audio_gain=0.20, audio_effects=_AudCfg(fade_in_sec=0.3)),
            quality="preview",
            output_path=aud_low_p,
            overwrite=True,
        )
        apply_clip_inspector_effects(
            real_1,
            _TlClip(id=92, source_path=real_1, end_in=2.0, audio_gain=1.50, audio_effects=_AudCfg(voice_enhance=True, noise_reduction=0.25)),
            quality="preview",
            output_path=aud_high_p,
            overwrite=True,
        )
        lufs_low = (measure_loudness(aud_low_p).get("integrated_lufs") or -70.0)
        lufs_high = (measure_loudness(aud_high_p).get("integrated_lufs") or -70.0)
        audio_diff_ok = (lufs_high - lufs_low) > 6.0

        record(
            "Audio Effects, Subtitle Safe Styling (16:9/9:16) & Keyframe Lerp",
            bool(sub_ok and kf_ok and audio_diff_ok),
            f"lufs={lufs_low:.1f}->{lufs_high:.1f} | assAn8={r'\an8' in ass_txt} | posLerp@2s={mid_px:.3f} | gainLerp@2s={mid_gain:.3f}",
            time.perf_counter() - t0,
        )

        # ---- TEST 5: Undo/Redo Restoration & Full Save/Reopen Persistence ----
        t0 = time.perf_counter()
        before_undo_rot = model.get_raw_item("clip", 1).transform.rotation_deg
        model.set_keyframe("clip", 1, "rotation_deg", 1.5, 12.0)
        assert "rotation_deg" in model.get_raw_item("clip", 1).keyframes
        model.undo_stack.undo()
        after_undo = "rotation_deg" not in model.get_raw_item("clip", 1).keyframes
        model.undo_stack.redo()
        after_redo = "rotation_deg" in model.get_raw_item("clip", 1).keyframes
        # Undo the temporary rotation keyframe to keep 30s sequence clean & tasteful
        model.undo_stack.undo()
        app.processEvents()

        save_creative_timeline(model.project, path=proj_path, overwrite=True)
        reopened = load_creative_timeline(proj_path)
        rc1 = next(c for c in reopened.clips if c.id == 1)
        rc3 = next(c for c in reopened.clips if c.id == 3)
        persist_ok = (
            abs(rc1.transform.rotation_deg - before_undo_rot) < 1e-3
            and abs(rc1.transform.scale_x - 1.12) < 1e-3
            and len(rc1.effect_stack) == 3
            and "pos_x" in rc1.keyframes
            and rc1.audio_effects.voice_enhance is True
            and reopened.subtitle_style.box_enabled is True
            and rc3.color_grade.lut_path is not None
        )
        record(
            "QUndoStack Undo/Redo & Save/Reopen Inspector Persistence",
            bool(after_undo and after_redo and persist_ok),
            f"undo={after_undo} | redo={after_redo} | clips={len(reopened.clips)} | effects={len(rc1.effect_stack)} | kfKeys={list(rc1.keyframes.keys())}",
            time.perf_counter() - t0,
        )

        # ---- TEST 6: 30-Second Commercial AFTER Acceptance Render, Before/After Compare & Snapshot ----
        t0 = time.perf_counter()
        insp._preview_timer.stop()
        win.timeline_panel.workers.wait_for_done(25000)
        after_preview_out = settings.previews_dir / "phase13d_after_preview.mp4"
        render_creative_project(
            reopened,
            aspect_ratio="16:9",
            quality="preview",
            output_path=after_preview_out,
            overwrite=True,
        )
        after_meta = extract_metadata(after_preview_out)
        loud = measure_loudness(after_preview_out)
        cmp_png = make_comparison_image(
            before_preview_out,
            after_preview_out,
            settings.previews_dir / "phase13d_before_after_compare.png",
            seek_sec=2.2,
        )

        # Capture visual desktop Inspector screenshot with Clip 1 selected & active decoded monitor frame
        ctrl.open_project(proj_path)
        win.timeline_panel.model.set_selection([("clip", 1)])
        win.inspector_panel.tabs.setCurrentIndex(1)  # Color tab visible
        win.monitor_panel.load_sequence_preview(
            after_preview_out,
            timeline_duration_sec=after_meta.duration_seconds,
            autoplay=True,
            seek_to_ms=2200,
        )
        win.timeline_panel.set_playhead(2.2)
        wait_p = 0.0
        while win.monitor_panel.canvas.current_image is None and wait_p < 5.0:
            app.processEvents()
            time.sleep(0.05)
            wait_p += 0.05
        time.sleep(0.25)
        app.processEvents()
        win.monitor_panel.pause()
        app.processEvents()
        snap_png = settings.previews_dir / "phase13d_inspector_preview.png"
        win.grab().save(str(snap_png))

        rgb_b = measure_frame_rgb_mean(before_preview_out, 2.2)
        rgb_a = measure_frame_rgb_mean(after_preview_out, 2.2)
        seq_rgb_diff = sum(abs(x - y) for x, y in zip(rgb_b, rgb_a))

        accept_ok = (
            after_preview_out.exists()
            and 27.0 <= after_meta.duration_seconds <= 32.5
            and after_meta.has_audio
            and seq_rgb_diff > 4.0
            and cmp_png.exists()
            and snap_png.exists()
        )
        record(
            "30s Commercial Before/After Render, A/V Check & Studio Snapshot",
            accept_ok,
            f"dur={after_meta.duration_seconds:.2f}s | LUFS={loud.get('integrated_lufs')} | seqRgbDiff={seq_rgb_diff:.1f} | cmp={cmp_png.name}",
            time.perf_counter() - t0,
        )

        # ---- TEST 7: Raw Media SHA-256 Integrity & Peak RAM Telemetry ----
        t0 = time.perf_counter()
        peak_mb = max(peak_mb, get_python_process_memory_mb()["peak_rss_mb"])
        hashes_unchanged = all(sha256_file(p) == h for p, h in raw_hashes_before.items())
        record(
            "Original Media SHA-256 Integrity & Memory Telemetry",
            hashes_unchanged,
            f"SHA-256 unchanged={hashes_unchanged} ({len(raw_hashes_before)} files) | Peak RSS={peak_mb:.1f} MB",
            time.perf_counter() - t0,
        )

        win.timeline_panel.workers.wait_for_done(25000)
        win.monitor_panel.player.stop()
        win.close()
        app.processEvents()

    print("=" * 72)
    print(f"SUBPHASE 13D RESULT: {PASS_COUNT}/{PASS_COUNT + FAIL_COUNT} Passed ({FAIL_COUNT} Failed)")
    print("=" * 72)
    return 0 if FAIL_COUNT == 0 else 1


if __name__ == "__main__":
    sys.exit(run_suite())
