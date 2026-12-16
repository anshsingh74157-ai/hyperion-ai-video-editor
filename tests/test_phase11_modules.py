import hashlib
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import get_settings
from tests.test_phase9_modules import get_python_process_memory_mb
from core.metadata import extract_metadata
from core.trimmer import trim_video
from core.creative_timeline import (
    CreativeProject,
    MotionGraphicSpec,
    create_creative_project,
    save_creative_timeline,
    load_creative_timeline,
    approve_creative_timeline,
)
from core.motion_graphics import (
    TYPOGRAPHY_PRESETS,
    build_motion_graphics_ass,
    apply_motion_graphics,
    render_intro_outro_card,
    apply_lower_third,
    apply_animated_captions,
)
from core.transitions_pacing import (
    detect_music_beats,
    apply_fade_in_out,
    apply_speed_change,
    apply_speed_ramp,
    apply_dynamic_zoom,
    transition_merge_clips,
    create_beat_synced_edit,
)
from core.creative_timeline import OverlaySpec, TimelineClip, TransitionSpec, AudioTrackSpec, ColorGradeConfig
from core.compositor import apply_overlays, suggest_verified_overlays
from core.color_enhancement import COLOR_PRESETS, import_lut, enhance_video
from core.sound_design import (
    generate_open_source_sfx_pack,
    suggest_sfx_placements,
    mix_layered_audio,
    measure_loudness,
)
from core.creative_engine import render_creative_project


def _sha256_upper(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().upper()


def _python_memory_mb() -> float:
    return float(get_python_process_memory_mb().get("peak_rss_mb") or 0.0)


def run_subphase_11a_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 11A VERIFICATION SUITE: MOTION GRAPHICS & UNIFIED TIMELINE")
    print("=" * 72)

    settings = get_settings()
    real_long = settings.input_dir / "real_long_sample.mp4"
    real_short = settings.input_dir / "real_sample_1.mp4"
    real_long_srt = settings.subtitles_dir / "real_long_sample.srt"
    synth_a = settings.base_dir / "tests" / "sample_media" / "test_clip_a.mp4"

    assert real_long.exists(), f"Missing {real_long}"
    assert real_short.exists(), f"Missing {real_short}"
    assert real_long_srt.exists(), f"Missing {real_long_srt}"
    assert synth_a.exists(), f"Missing {synth_a}"

    hash_long_before = _sha256_upper(real_long)
    hash_short_before = _sha256_upper(real_short)

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Unified CreativeProject timeline persistence, approval & raw_footage guard
    t0 = time.time()
    try:
        proj = create_creative_project(
            project_name="phase11_test_project",
            aspect_ratio="16:9",
            quality="1080p",
            overwrite=True,
        )
        assert proj.approval_status == "PENDING_APPROVAL"
        proj.motion_graphics.append(
            MotionGraphicSpec(id=1, kind="title_card", title="Business Architecture", subtitle="Case Study", preset="food_warm")
        )
        save_creative_timeline(proj, overwrite=True)
        reloaded = load_creative_timeline(proj.timeline_path)
        assert len(reloaded.motion_graphics) == 1
        approved = approve_creative_timeline(reloaded)
        assert approved.approval_status == "APPROVED"

        blocked = False
        try:
            settings.assert_safe_destination(settings.input_dir / "illegal.json")
        except PermissionError:
            blocked = True
        assert blocked, "raw_footage safety guard failed!"
        log_test(
            "Unified Timeline JSON, Approval & Safety Guard",
            True,
            time.time() - t0,
            f"Saved & reloaded {proj.timeline_path.name} (status={approved.approval_status})"
        )
    except Exception as e:
        log_test("Unified Timeline JSON, Approval & Safety Guard", False, time.time() - t0, str(e))

    # 2. Typography presets, positioning & custom ASS animation parameters
    t0 = time.time()
    try:
        assert len(TYPOGRAPHY_PRESETS) >= 5, "Expected at least 5 typography presets"
        elems = [
            MotionGraphicSpec(id=1, kind="title_card", title="Chef Reserve", subtitle="Signature Collection", preset="food_warm", start_sec=0.0, duration_sec=2.5, anim_in_sec=0.6, anim_out_sec=0.5, position="top_center"),
            MotionGraphicSpec(id=2, kind="lower_third", title="Ansh Sharma", subtitle="Creative Director", preset="modern_bold", start_sec=1.0, duration_sec=3.0, anim_in_sec=0.35, anim_out_sec=0.3, position="bottom_left"),
            MotionGraphicSpec(id=3, kind="animated_caption", title="Crispy golden finish", preset="tech_neon", caption_style="impact_ad", start_sec=2.0, duration_sec=1.5, position="custom", custom_x=540, custom_y=960),
        ]
        ass_16 = build_motion_graphics_ass(elems, is_vertical=False, overwrite=True)
        ass_9 = build_motion_graphics_ass(elems, is_vertical=True, overwrite=True)
        c16 = ass_16.read_text(encoding="utf-8")
        c9 = ass_9.read_text(encoding="utf-8")
        assert "PlayResX: 1920" in c16 and "PlayResY: 1080" in c16
        assert "PlayResX: 1080" in c9 and "PlayResY: 1920" in c9
        assert r"\fad(600,500)" in c16 and r"\move(" in c16 and r"\p1" in c16 and r"\clip(" in c16
        assert r"\pos(540,960)" in c9
        log_test(
            "Typography Presets & ASS Positioning/Timing",
            True,
            time.time() - t0,
            f"Verified {len(TYPOGRAPHY_PRESETS)} presets + custom anim/coords across 16:9 & 9:16 ASS"
        )
    except Exception as e:
        log_test("Typography Presets & ASS Positioning/Timing", False, time.time() - t0, str(e))

    # 3. Title card & lower third on REAL footage (16:9 & 9:16 + audio sync + FPS check)
    t0 = time.time()
    try:
        # Trim 5s real clip from real_long_sample.mp4 for fast verification
        real_slice = trim_video(
            real_long,
            start_time=5.0,
            end_time=10.0,
            output_path=settings.clips_dir / "phase11a_real_slice.mp4",
            exact=True,
            overwrite=True,
        )
        m_src_slice = extract_metadata(real_slice)
        out_16_9 = apply_lower_third(
            real_slice,
            title="Business Model Canvas",
            subtitle="Value Architecture Breakdown",
            start_sec=0.4,
            duration_sec=3.6,
            preset="cinema_serif",
            position="bottom_left",
            aspect_ratio="16:9",
            quality="1080p",
            overwrite=True,
        )
        out_prev_16 = apply_motion_graphics(
            real_slice,
            elements=[
                MotionGraphicSpec(id=1, kind="title_card", title="Value Proposition", subtitle="How Great Firms Win", start_sec=0.5, duration_sec=3.5, preset="food_warm", position="center")
            ],
            aspect_ratio="16:9",
            quality="preview",
            overwrite=True,
        )
        out_9_16 = apply_lower_third(
            real_short,
            title="Portrait Creator Cut",
            subtitle="9:16 Safe-Zone Motion",
            start_sec=0.3,
            duration_sec=3.5,
            preset="tech_neon",
            position="bottom_left",
            aspect_ratio="9:16",
            quality="1080p",
            overwrite=True,
        )
        m16 = extract_metadata(out_16_9)
        mp16 = extract_metadata(out_prev_16)
        m9 = extract_metadata(out_9_16)
        m_short = extract_metadata(real_short)

        assert (m16.video.width, m16.video.height) == (1920, 1080) and m16.has_audio
        assert abs(m16.duration_seconds - m_src_slice.duration_seconds) < 0.2
        assert abs(m16.video.fps - m_src_slice.video.fps) < 0.5
        assert (mp16.video.width, mp16.video.height) == (854, 480)
        assert (m9.video.width, m9.video.height) == (1080, 1920) and m9.is_vertical and m9.has_audio
        assert abs(m9.duration_seconds - m_short.duration_seconds) < 0.2

        log_test(
            "Title Card & Lower Third (Real 16:9 & 9:16)",
            True,
            time.time() - t0,
            f"16:9={m16.resolution_str}@{m16.video.fps}fps ({m16.duration_seconds:.2f}s) | Prev={mp16.resolution_str} | 9:16={m9.resolution_str}"
        )
    except Exception as e:
        log_test("Title Card & Lower Third (Real 16:9 & 9:16)", False, time.time() - t0, str(e))

    # 4. Animated Captions + Intro/Outro Templates (including 4K & synthetic verification)
    t0 = time.time()
    try:
        anim_cap_vid = apply_animated_captions(
            synth_a,
            srt_path=settings.subtitles_dir / "real_sample_1.srt",
            preset="modern_bold",
            caption_style="kinetic_pop",
            position="bottom_center",
            aspect_ratio="9:16",
            quality="preview",
            overwrite=True,
        )
        m_cap = extract_metadata(anim_cap_vid)
        assert (m_cap.video.width, m_cap.video.height) == (480, 854) and m_cap.has_audio

        intro_16 = render_intro_outro_card(
            template_type="intro",
            title="Artisan Flame Grill",
            subtitle="Crafted Over Open Coal",
            duration_sec=2.5,
            preset="food_warm",
            aspect_ratio="16:9",
            quality="1080p",
            overwrite=True,
        )
        outro_4k = render_intro_outro_card(
            template_type="outro",
            title="Order Now",
            subtitle="Taste The Difference",
            duration_sec=1.5,
            preset="minimal_clean",
            aspect_ratio="16:9",
            quality="4k",
            overwrite=True,
        )
        m_in = extract_metadata(intro_16)
        m_4k = extract_metadata(outro_4k)
        assert (m_in.video.width, m_in.video.height) == (1920, 1080) and m_in.has_audio and abs(m_in.duration_seconds - 2.5) < 0.15
        assert (m_4k.video.width, m_4k.video.height) == (3840, 2160) and m_4k.has_audio

        log_test(
            "Animated Captions & Intro/Outro Cards (incl. 4K)",
            True,
            time.time() - t0,
            f"AnimCaps={m_cap.resolution_str} | Intro={m_in.resolution_str} | Outro4K={m_4k.resolution_str}"
        )
    except Exception as e:
        log_test("Animated Captions & Intro/Outro Cards (incl. 4K)", False, time.time() - t0, str(e))

    # 5. Memory bound & Original Footage SHA-256 integrity
    t0 = time.time()
    try:
        peak_mb = _python_memory_mb()
        assert _sha256_upper(real_long) == hash_long_before
        assert _sha256_upper(real_short) == hash_short_before
        assert peak_mb < 900.0, f"Unexpectedly high peak Python RSS: {peak_mb} MB"
        log_test(
            "Original Integrity & Peak Memory Telemetry",
            True,
            time.time() - t0,
            f"SHA-256 unchanged | Peak Python RSS={peak_mb:.1f} MB"
        )
    except Exception as e:
        log_test("Original Integrity & Peak Memory Telemetry", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 11A RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_subphase_11b_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 11B VERIFICATION SUITE: TRANSITIONS, PACING & BEAT SYNC")
    print("=" * 72)

    import math
    import tempfile
    import wave
    import numpy as np
    from core.audio import remove_audio

    settings = get_settings()
    real_long = settings.input_dir / "real_long_sample.mp4"
    real_short = settings.input_dir / "real_sample_1.mp4"
    hash_long_before = _sha256_upper(real_long)
    hash_short_before = _sha256_upper(real_short)

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # Prepare 3 real clips (including one silent clip to prove mixed audio/silent transition sync)
    clip1 = trim_video(real_long, start_time=10.0, end_time=14.0, output_path=settings.clips_dir / "p11b_real1.mp4", exact=True, overwrite=True)
    clip2_raw = trim_video(real_long, start_time=45.0, end_time=49.0, output_path=settings.clips_dir / "p11b_real2.mp4", exact=True, overwrite=True)
    clip2_silent = remove_audio(clip2_raw, output_path=settings.clips_dir / "p11b_real2_silent.mp4", overwrite=True)
    clip3 = trim_video(real_long, start_time=120.0, end_time=124.0, output_path=settings.clips_dir / "p11b_real3.mp4", exact=True, overwrite=True)

    # 1. Crossfade, Slide & Zoom transitions across 3 clips (incl. silent clip) with A/V sync
    t0 = time.time()
    try:
        merged_16 = transition_merge_clips(
            [clip1, clip2_silent, clip3],
            transitions=[("slide_left", 0.5), ("zoom_in", 0.5)],
            aspect_ratio="16:9",
            quality="preview",
            fps=30,
            overwrite=True,
        )
        m16 = extract_metadata(merged_16)
        # Expected duration = 4 + 4 + 4 - 0.5 - 0.5 = 11.0s
        assert (m16.video.width, m16.video.height) == (854, 480)
        assert abs(m16.video.fps - 30.0) < 0.2
        assert m16.has_audio and abs(m16.duration_seconds - 11.0) < 0.25

        merged_9 = transition_merge_clips(
            [clip1, real_short],
            transitions=[("dissolve", 0.4)],
            aspect_ratio="9:16",
            quality="1080p",
            fps=30,
            overwrite=True,
        )
        m9 = extract_metadata(merged_9)
        assert (m9.video.width, m9.video.height) == (1080, 1920) and m9.is_vertical and m9.has_audio
        assert abs(m9.duration_seconds - (4.0 + 6.74 - 0.4)) < 0.3

        log_test(
            "Multi-Clip Transitions (xfade/acrossfade & Silent Mix)",
            True,
            time.time() - t0,
            f"16:9 3-clip={m16.duration_seconds:.2f}s ({m16.resolution_str}) | 9:16 2-clip={m9.duration_seconds:.2f}s ({m9.resolution_str})"
        )
    except Exception as e:
        log_test("Multi-Clip Transitions (xfade/acrossfade & Silent Mix)", False, time.time() - t0, str(e))

    # 2. Fade to black & fade to white
    t0 = time.time()
    try:
        fw = apply_fade_in_out(clip1, fade_in_sec=0.4, fade_out_sec=0.4, color="white", quality="preview", overwrite=True)
        fb = apply_fade_in_out(clip1, fade_in_sec=0.4, fade_out_sec=0.4, color="black", quality="preview", overwrite=True)
        mw = extract_metadata(fw)
        mb = extract_metadata(fb)
        assert mw.has_audio and abs(mw.duration_seconds - 4.0) < 0.2
        assert mb.has_audio and abs(mb.duration_seconds - 4.0) < 0.2
        log_test("Fade In/Out (Black & White + Audio Fades)", True, time.time() - t0, f"Black={mb.duration_seconds:.2f}s | White={mw.duration_seconds:.2f}s")
    except Exception as e:
        log_test("Fade In/Out (Black & White + Audio Fades)", False, time.time() - t0, str(e))

    # 3. Slow motion (0.5x) & multi-segment Speed Ramp with A/V sync
    t0 = time.time()
    try:
        slow = apply_speed_change(clip1, speed=0.5, quality="preview", overwrite=True)
        m_slow = extract_metadata(slow)
        assert m_slow.has_audio and abs(m_slow.duration_seconds - 8.0) < 0.3, f"Expected ~8.0s slow-mo, got {m_slow.duration_seconds}"

        # 1.5s @1.0x (=1.5s) + 1.5s @2.0x (=0.75s) + 1.0s @0.5x (=2.0s) => 4.25s
        ramp = apply_speed_ramp(clip1, segments=[(0.0, 1.5, 1.0), (1.5, 3.0, 2.0), (3.0, 4.0, 0.5)], quality="preview", overwrite=True)
        m_ramp = extract_metadata(ramp)
        assert m_ramp.has_audio and abs(m_ramp.duration_seconds - 4.25) < 0.35, f"Expected ~4.25s ramp, got {m_ramp.duration_seconds}"

        log_test(
            "Slow Motion & Multi-Segment Speed Ramp",
            True,
            time.time() - t0,
            f"0.5x SlowMo={m_slow.duration_seconds:.2f}s | 3-stage Ramp={m_ramp.duration_seconds:.2f}s (has_audio=True)"
        )
    except Exception as e:
        log_test("Slow Motion & Multi-Segment Speed Ramp", False, time.time() - t0, str(e))

    # 4. Dynamic zoom presets (slow_push_in & ken_burns_pan)
    t0 = time.time()
    try:
        z_in = apply_dynamic_zoom(clip1, preset="slow_push_in", zoom_amount=1.20, quality="preview", overwrite=True)
        z_kb = apply_dynamic_zoom(clip1, preset="ken_burns_pan", zoom_amount=1.18, aspect_ratio="9:16", quality="preview", overwrite=True)
        mz1 = extract_metadata(z_in)
        mz2 = extract_metadata(z_kb)
        assert (mz1.video.width, mz1.video.height) == (854, 480) and mz1.has_audio and abs(mz1.duration_seconds - 4.0) < 0.2
        assert (mz2.video.width, mz2.video.height) == (480, 854) and mz2.has_audio and abs(mz2.duration_seconds - 4.0) < 0.2
        log_test("Dynamic Zoom & Ken Burns Motion", True, time.time() - t0, f"PushIn={mz1.resolution_str} | KenBurns={mz2.resolution_str}")
    except Exception as e:
        log_test("Dynamic Zoom & Ken Burns Motion", False, time.time() - t0, str(e))

    # 5. Beat detection accuracy (120 BPM track) & Beat-Synced montage on real clips
    t0 = time.time()
    try:
        sr = 22050
        dur_s = 8.0
        t_arr = np.linspace(0, dur_s, int(sr * dur_s), endpoint=False)
        wave_sig = np.zeros_like(t_arr)
        # Synthesize clean 120 BPM drum pulse every 0.50s
        for beat_t in np.arange(0.0, dur_s, 0.5):
            idx0 = int(beat_t * sr)
            pulse_len = min(int(0.08 * sr), len(t_arr) - idx0)
            env = np.exp(-np.linspace(0, 8, pulse_len))
            wave_sig[idx0 : idx0 + pulse_len] += 0.85 * env * np.sin(2 * math.pi * 110.0 * t_arr[:pulse_len])

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            beat_wav = Path(tf.name)
        try:
            with wave.open(str(beat_wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes((np.clip(wave_sig, -0.95, 0.95) * 32767).astype(np.int16).tobytes())

            bs_out, beat_info = create_beat_synced_edit(
                [clip1, clip2_raw, clip3],
                music_path=beat_wav,
                beats_per_cut=4,
                max_duration_sec=6.5,
                transition_type="crossfade",
                transition_duration_sec=0.2,
                aspect_ratio="16:9",
                quality="preview",
                overwrite=True,
            )
            assert abs(beat_info.estimated_bpm - 120.0) <= 5.0, f"Expected ~120 BPM, got {beat_info.estimated_bpm}"
            m_bs = extract_metadata(bs_out)
            assert m_bs.has_audio and 5.0 <= m_bs.duration_seconds <= 7.0
            log_test(
                "Music Beat Detection & Beat-Synced Cuts",
                True,
                time.time() - t0,
                f"Detected {beat_info.estimated_bpm} BPM ({len(beat_info.beat_timestamps)} beats) | Cut={m_bs.duration_seconds:.2f}s"
            )
        finally:
            if beat_wav.exists():
                beat_wav.unlink()
    except Exception as e:
        log_test("Music Beat Detection & Beat-Synced Cuts", False, time.time() - t0, str(e))

    # 6. Original SHA-256 & Memory check
    t0 = time.time()
    try:
        peak_mb = _python_memory_mb()
        assert _sha256_upper(real_long) == hash_long_before
        assert _sha256_upper(real_short) == hash_short_before
        assert peak_mb < 900.0
        log_test("Subphase 11B Memory & Raw Integrity", True, time.time() - t0, f"SHA-256 unchanged | Peak Python RSS={peak_mb:.1f} MB")
    except Exception as e:
        log_test("Subphase 11B Memory & Raw Integrity", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 11B RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_subphase_11c_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 11C VERIFICATION SUITE: SMART COMPOSITING & OVERLAYS")
    print("=" * 72)

    import tempfile
    from core.ffmpeg_runner import FFmpegRunner
    from core.visual_analyzer import VisualAnalysisReport, SceneDescription

    settings = get_settings()
    runner = FFmpegRunner()
    real_long = settings.input_dir / "real_long_sample.mp4"
    real_short = settings.input_dir / "real_sample_1.mp4"
    hash_long_before = _sha256_upper(real_long)
    hash_short_before = _sha256_upper(real_short)

    base_clip = settings.clips_dir / "p11b_real1.mp4"
    broll_clip = settings.clips_dir / "p11b_real3.mp4"
    if not base_clip.exists():
        base_clip = trim_video(real_long, start_time=10.0, end_time=14.0, output_path=base_clip, exact=True, overwrite=True)
    if not broll_clip.exists():
        broll_clip = trim_video(real_long, start_time=120.0, end_time=124.0, output_path=broll_clip, exact=True, overwrite=True)

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. B-roll cutaway & Rounded PiP overlay on real footage (16:9 & 9:16)
    t0 = time.time()
    try:
        comp_16 = apply_overlays(
            base_clip,
            overlays=[
                OverlaySpec(id=1, source_path=broll_clip, kind="broll", start_sec=0.5, duration_sec=1.5, position="fullscreen", width_ratio=1.0, opacity=0.95),
                OverlaySpec(id=2, source_path=real_short, kind="pip", start_sec=2.0, duration_sec=1.8, position="bottom_right", width_ratio=0.28, opacity=0.9, mask_shape="rounded"),
            ],
            aspect_ratio="16:9",
            quality="preview",
            overwrite=True,
        )
        m16 = extract_metadata(comp_16)
        assert (m16.video.width, m16.video.height) == (854, 480) and m16.has_audio and abs(m16.duration_seconds - 4.0) < 0.25

        comp_9 = apply_overlays(
            real_short,
            overlays=[
                OverlaySpec(id=1, source_path=broll_clip, kind="pip", start_sec=0.5, duration_sec=2.5, position="top_right", width_ratio=0.38, opacity=0.88, mask_shape="circle"),
            ],
            aspect_ratio="9:16",
            quality="preview",
            overwrite=True,
        )
        m9 = extract_metadata(comp_9)
        assert (m9.video.width, m9.video.height) == (480, 854) and m9.is_vertical and m9.has_audio
        log_test("B-Roll Cutaway & Masked PiP (16:9 & 9:16)", True, time.time() - t0, f"16:9={m16.resolution_str} | 9:16 circle-PiP={m9.resolution_str}")
    except Exception as e:
        log_test("B-Roll Cutaway & Masked PiP (16:9 & 9:16)", False, time.time() - t0, str(e))

    # 2. Alpha PNG Image overlay, Chromakey video overlay & Screen Blend mode
    t0 = time.time()
    try:
        with tempfile.TemporaryDirectory(prefix="p11c_assets_") as td_str:
            td = Path(td_str)
            badge_png = td / "badge.png"
            green_vid = td / "greenscreen.mp4"
            # Generate transparent RGBA badge PNG + bright-green synthetic overlay clip
            runner.run_ffmpeg(
                ["-f", "lavfi", "-i", "color=c=0xFF6600@0.85:s=240x80:d=0.04,format=rgba", "-frames:v", "1", str(badge_png)],
                description="Generate RGBA badge PNG",
                show_progress=False,
            )
            runner.run_ffmpeg(
                ["-f", "lavfi", "-i", "color=c=0x00FF00:s=320x180:r=30:d=2.0,drawbox=x=80:y=40:w=160:h=100:color=0xFF2222:t=fill,format=yuv420p", *settings.get_video_encoder(prefer_nvenc=True), str(green_vid)],
                description="Generate chromakey test clip",
                show_progress=False,
            )

            ck_out = apply_overlays(
                base_clip,
                overlays=[
                    OverlaySpec(id=1, source_path=badge_png, kind="image", start_sec=0.2, duration_sec=2.0, position="top_left", width_ratio=0.25, opacity=0.9),
                    OverlaySpec(id=2, source_path=green_vid, kind="video", start_sec=1.0, duration_sec=1.5, position="center", width_ratio=0.4, opacity=1.0, chromakey_color="0x00FF00", chromakey_similarity=0.18),
                ],
                aspect_ratio="16:9",
                quality="preview",
                overwrite=True,
            )
            blend_out = apply_overlays(
                base_clip,
                overlays=[
                    OverlaySpec(id=1, source_path=badge_png, kind="image", start_sec=0.3, duration_sec=1.5, position="center", width_ratio=0.5, opacity=0.65, blend_mode="screen"),
                ],
                aspect_ratio="16:9",
                quality="preview",
                overwrite=True,
            )
            mc = extract_metadata(ck_out)
            mb = extract_metadata(blend_out)
            assert mc.has_audio and abs(mc.duration_seconds - 4.0) < 0.2
            assert mb.has_audio and abs(mb.duration_seconds - 4.0) < 0.2
            log_test("Alpha PNG, Chromakey & Blend Mode", True, time.time() - t0, f"Chromakey={mc.resolution_str} | Blend={mb.resolution_str}")
    except Exception as e:
        log_test("Alpha PNG, Chromakey & Blend Mode", False, time.time() - t0, str(e))

    # 3. Strict Asset Integrity: Never invent missing overlays or substitute footage
    t0 = time.time()
    try:
        missing_raised = False
        try:
            apply_overlays(
                base_clip,
                overlays=[OverlaySpec(id=1, source_path=Path("D:/AI_VIDEO_EDITOR/does_not_exist_overlay.mp4"))],
                overwrite=True,
            )
        except FileNotFoundError:
            missing_raised = True
        assert missing_raised, "apply_overlays did not reject nonexistent asset!"

        with tempfile.TemporaryDirectory(prefix="p11c_match_") as td_str:
            td = Path(td_str)
            verified_steak = td / "sizzling_steak_close_up.png"
            runner.run_ffmpeg(
                ["-f", "lavfi", "-i", "color=c=0x883322:s=320x180:d=0.04", "-frames:v", "1", str(verified_steak)],
                description="Generate mock verified overlay image",
                show_progress=False,
            )
            fixture_rep = VisualAnalysisReport(
                source_file=base_clip,
                api_status="TEST_FIXTURE",
                model_used="fixture",
                video_summary="Food ad fixture",
                scenes=[
                    SceneDescription(start_time=0.0, end_time=2.0, visual_summary="Grill", suggested_broll="Sizzling steak closeup shot"),
                    SceneDescription(start_time=2.0, end_time=4.0, visual_summary="Kitchen", suggested_broll="Drone aerial skyline shot"),
                ],
            )
            plan = suggest_verified_overlays(
                base_clip,
                available_assets=[verified_steak],
                analysis_report=fixture_rep,
                overwrite=True,
            )
            assert plan.suggestions[0].status == "MATCHED" and plan.suggestions[0].matched_asset == verified_steak.resolve()
            assert plan.suggestions[1].status == "ASSET_MISSING" and plan.suggestions[1].matched_asset is None
            log_test(
                "Overlay Planner & Strict Non-Substitution",
                True,
                time.time() - t0,
                f"Matched=1, Missing=1 (refused fake/missing assets reliably)"
            )
    except Exception as e:
        log_test("Overlay Planner & Strict Non-Substitution", False, time.time() - t0, str(e))

    # 4. SHA-256 & Memory check
    t0 = time.time()
    try:
        peak_mb = _python_memory_mb()
        assert _sha256_upper(real_long) == hash_long_before
        assert _sha256_upper(real_short) == hash_short_before
        assert peak_mb < 900.0
        log_test("Subphase 11C Memory & Raw Integrity", True, time.time() - t0, f"SHA-256 unchanged | Peak Python RSS={peak_mb:.1f} MB")
    except Exception as e:
        log_test("Subphase 11C Memory & Raw Integrity", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 11C RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_subphase_11d_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 11D VERIFICATION SUITE: CINEMATIC ENHANCEMENT & LUTs")
    print("=" * 72)

    import tempfile
    from core.ffmpeg_runner import FFmpegRunner

    settings = get_settings()
    runner = FFmpegRunner()
    real_long = settings.input_dir / "real_long_sample.mp4"
    real_short = settings.input_dir / "real_sample_1.mp4"
    hash_long_before = _sha256_upper(real_long)
    hash_short_before = _sha256_upper(real_short)

    base_clip = settings.clips_dir / "p11b_real1.mp4"
    if not base_clip.exists():
        base_clip = trim_video(real_long, start_time=10.0, end_time=14.0, output_path=base_clip, exact=True, overwrite=True)

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Color grading presets + manual WB / exposure / contrast / sharpen / denoise on real footage
    t0 = time.time()
    try:
        assert len(COLOR_PRESETS) >= 6
        out_food = enhance_video(
            base_clip,
            preset="warm_food",
            contrast=1.18,
            temperature=0.28,
            sharpen=0.55,
            denoise=2.0,
            aspect_ratio="16:9",
            quality="1080p",
            overwrite=True,
        )
        out_teal = enhance_video(
            real_short,
            preset="cinematic_teal_orange",
            aspect_ratio="9:16",
            quality="preview",
            overwrite=True,
        )
        mf = extract_metadata(out_food)
        mt = extract_metadata(out_teal)
        assert (mf.video.width, mf.video.height) == (1920, 1080) and mf.has_audio and abs(mf.duration_seconds - 4.0) < 0.25
        assert (mt.video.width, mt.video.height) == (480, 854) and mt.is_vertical and mt.has_audio
        log_test(
            "Color Presets, White Balance, Denoise & Sharpen",
            True,
            time.time() - t0,
            f"warm_food 16:9={mf.resolution_str} | teal_orange 9:16={mt.resolution_str}"
        )
    except Exception as e:
        log_test("Color Presets, White Balance, Denoise & Sharpen", False, time.time() - t0, str(e))

    # 2. .cube 3D LUT import & application
    t0 = time.time()
    try:
        with tempfile.TemporaryDirectory(prefix="p11d_lut_") as td_str:
            lut_src = Path(td_str) / "golden_punch.cube"
            # Generate valid 2x2x2 warm S-curve .cube LUT
            lines = [
                'TITLE "Golden Punch Test"',
                "LUT_3D_SIZE 2",
                "0.00 0.00 0.00",
                "1.00 0.05 0.02",
                "0.05 0.98 0.02",
                "1.00 0.96 0.05",
                "0.02 0.05 0.92",
                "1.00 0.12 0.90",
                "0.06 1.00 0.90",
                "1.00 0.98 0.92",
            ]
            lut_src.write_text("\n".join(lines) + "\n", encoding="utf-8")
            imported_lut = import_lut(lut_src, overwrite=True)
            assert imported_lut.exists()

            lut_vid = enhance_video(
                base_clip,
                preset="clean_neutral",
                lut_path=imported_lut,
                aspect_ratio="16:9",
                quality="preview",
                overwrite=True,
            )
            ml = extract_metadata(lut_vid)
            assert (ml.video.width, ml.video.height) == (854, 480) and ml.has_audio
            log_test(".cube 3D LUT Import & Application", True, time.time() - t0, f"Imported {imported_lut.name} -> {lut_vid.name}")
    except Exception as e:
        log_test(".cube 3D LUT Import & Application", False, time.time() - t0, str(e))

    # 3. 2-Pass Video Stabilization (vidstabdetect + vidstabtransform)
    t0 = time.time()
    try:
        with tempfile.TemporaryDirectory(prefix="p11d_stab_") as td_str:
            shaky = Path(td_str) / "shaky_input.mp4"
            runner.run_ffmpeg(
                [
                    "-f", "lavfi",
                    "-i", "testsrc2=size=640x360:rate=30:d=2.5,crop=w=560:h=315:x='40+20*sin(t*12)':y='22+14*cos(t*10)'",
                    *settings.get_video_encoder(prefer_nvenc=True),
                    str(shaky),
                ],
                description="Generate synthetic shaky clip",
                show_progress=False,
            )
            stab_out = enhance_video(
                shaky,
                preset="crisp_commercial",
                stabilize=True,
                stabilize_smoothing=12,
                aspect_ratio="16:9",
                quality="preview",
                overwrite=True,
            )
            ms = extract_metadata(stab_out)
            assert (ms.video.width, ms.video.height) == (854, 480) and abs(ms.duration_seconds - 2.5) < 0.25
            log_test("2-Pass Video Stabilization (vidstab)", True, time.time() - t0, f"Stabilized -> {ms.resolution_str} ({ms.duration_seconds:.2f}s)")
    except Exception as e:
        log_test("2-Pass Video Stabilization (vidstab)", False, time.time() - t0, str(e))

    # 4. SHA-256 & Memory check
    t0 = time.time()
    try:
        peak_mb = _python_memory_mb()
        assert _sha256_upper(real_long) == hash_long_before
        assert _sha256_upper(real_short) == hash_short_before
        assert peak_mb < 900.0
        log_test("Subphase 11D Memory & Raw Integrity", True, time.time() - t0, f"SHA-256 unchanged | Peak Python RSS={peak_mb:.1f} MB")
    except Exception as e:
        log_test("Subphase 11D Memory & Raw Integrity", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 11D RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_subphase_11e_and_ad_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 11E + 30s REAL-FOOTAGE AD ACCEPTANCE SUITE")
    print("=" * 72)

    import math
    import wave
    import numpy as np

    settings = get_settings()
    real_long = settings.input_dir / "real_long_sample.mp4"
    real_short = settings.input_dir / "real_sample_1.mp4"
    real_short_2 = settings.input_dir / "real_sample_2.mp4"
    bgm = settings.music_dir / "test_bgm.aac"

    assert real_long.exists() and real_short.exists() and real_short_2.exists()
    hash_long_before = _sha256_upper(real_long)
    hash_short_before = _sha256_upper(real_short)
    hash_short2_before = _sha256_upper(real_short_2)

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Sound effects pack, beat analysis, SFX suggestion planner & strict asset verification
    t0 = time.time()
    try:
        sfx_pack = generate_open_source_sfx_pack(overwrite=True)
        assert {"whoosh", "pop", "impact_hit", "riser"}.issubset(sfx_pack.keys())
        assert all(p.exists() for p in sfx_pack.values())

        # Create clean 120 BPM commercial beat bed in music/ for beat-synced SFX + Ad score
        ad_bgm = settings.music_dir / "commercial_120bpm_bed.wav"
        sr = 44100
        dur_bgm = 34.0
        t_arr = np.linspace(0, dur_bgm, int(sr * dur_bgm), endpoint=False)
        chord = (
            0.16 * np.sin(2 * math.pi * 110.0 * t_arr)
            + 0.12 * np.sin(2 * math.pi * 164.81 * t_arr)
            + 0.10 * np.sin(2 * math.pi * 220.0 * t_arr)
        )
        # Kick every 0.5s (120 BPM) + hi-hat offbeat
        for bt in np.arange(0.0, dur_bgm, 0.5):
            idx0 = int(bt * sr)
            k_len = min(int(0.11 * sr), len(t_arr) - idx0)
            k_env = np.exp(-np.linspace(0, 9, k_len))
            k_freq = 115.0 * np.exp(-12.0 * np.linspace(0, 0.11, k_len)) + 45.0
            k_phase = 2 * math.pi * np.cumsum(k_freq) / sr
            chord[idx0 : idx0 + k_len] += 0.48 * k_env * np.sin(k_phase)

        pcm = (np.clip(chord, -0.9, 0.9) * 32767.0).astype(np.int16)
        with wave.open(str(ad_bgm), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm.tobytes())

        beat_info = detect_music_beats(ad_bgm)
        assert abs(beat_info.estimated_bpm - 120.0) <= 5.0

        plan = suggest_sfx_placements(
            duration_seconds=30.0,
            transition_timestamps=[6.0, 12.0, 18.0, 24.0],
            motion_timestamps=[0.4, 7.0, 25.0],
            beat_info=beat_info,
            source_file=real_long,
            overwrite=True,
        )
        assert len(plan.sfx_suggestions) >= 7
        assert all(s.status == "MATCHED" and s.matched_asset and s.matched_asset.exists() for s in plan.sfx_suggestions)

        log_test(
            "SFX Pack, Beat Detection & Verified Placement Plan",
            True,
            time.time() - t0,
            f"BPM={beat_info.estimated_bpm} | Verified SFX cues={len(plan.sfx_suggestions)}"
        )
    except Exception as e:
        log_test("SFX Pack, Beat Detection & Verified Placement Plan", False, time.time() - t0, str(e))

    # 2. Layered audio mixing, sidechain ducking, EBU R128 loudnorm & anti-clipping
    t0 = time.time()
    try:
        clip_4s = settings.clips_dir / "p11b_real1.mp4"
        report = mix_layered_audio(
            clip_4s,
            audio_tracks=[
                AudioTrackSpec(id=1, source_path=ad_bgm, track_type="music", gain=0.4, fade_in_sec=0.4, fade_out_sec=0.6),
                AudioTrackSpec(id=2, source_path=sfx_pack["pop"], track_type="sfx", start_sec=0.5, gain=0.8),
                AudioTrackSpec(id=3, source_path=sfx_pack["whoosh"], track_type="sfx", start_sec=2.0, gain=0.75),
            ],
            duck_to_speech=True,
            target_lufs=-14.0,
            true_peak_db=-1.5,
            overwrite=True,
        )
        assert report.output_file.exists() and abs(report.duration_seconds - 4.0) < 0.25
        assert report.integrated_lufs is not None and -17.0 <= report.integrated_lufs <= -11.0
        assert report.clipping_prevented and (report.true_peak_db is None or report.true_peak_db <= 0.0)
        log_test(
            "Layered Mixing, Loudnorm & Anti-Clipping Master",
            True,
            time.time() - t0,
            f"Integrated={report.integrated_lufs:.1f} LUFS | TruePeak={report.true_peak_db:.2f} dBTP"
        )
    except Exception as e:
        log_test("Layered Mixing, Loudnorm & Anti-Clipping Master", False, time.time() - t0, str(e))

    # 3. ACCEPTANCE CRITERIA: 30s Real-Footage Ad (16:9 + 9:16 Previews & Strict Approval Gate)
    t0 = time.time()
    try:
        # Beat-aligned 30-second commercial timeline (5 clips + 4 transitions -> ~30.0s exact runtime):
        # Clips before overlaps: 6.5s + 6.5s + 6.5s + 6.5s + 6.0s = 32.0s; 4 x 0.5s transitions = -2.0s -> 30.00s!
        ad_proj = create_creative_project(
            project_name="sample_30s_ad",
            aspect_ratio="16:9",
            quality="1080p",
            fps=30.0,
            target_lufs=-14.0,
            overwrite=True,
        )
        ad_proj.global_color_grade = ColorGradeConfig(**COLOR_PRESETS["warm_food"].model_dump())
        ad_proj.clips = [
            TimelineClip(id=1, source_path=real_long, label="Hook Opening", start_in=0.0, end_in=6.5, zoom_preset="slow_push_in", zoom_amount=1.12),
            TimelineClip(id=2, source_path=real_long, label="Problem Framing", start_in=72.0, end_in=78.5, zoom_preset="ken_burns_pan", zoom_amount=1.14),
            TimelineClip(id=3, source_path=real_short, label="Real Feature Cut 1", start_in=0.0, end_in=6.5, speed=1.0),
            TimelineClip(id=4, source_path=real_short_2, label="SlowMo Highlight", start_in=0.5, end_in=3.75, speed=0.5),
            TimelineClip(id=5, source_path=real_long, label="Closing Statement", start_in=336.0, end_in=342.0, zoom_preset="slow_pull_out", zoom_amount=1.12),
        ]
        ad_proj.transitions = [
            TransitionSpec(between_clip_index=0, transition_type="slide_left", duration_sec=0.5),
            TransitionSpec(between_clip_index=1, transition_type="crossfade", duration_sec=0.5),
            TransitionSpec(between_clip_index=2, transition_type="zoom_in", duration_sec=0.5),
            TransitionSpec(between_clip_index=3, transition_type="dissolve", duration_sec=0.5),
        ]
        ad_proj.motion_graphics = [
            MotionGraphicSpec(id=1, kind="title_card", title="Value Architecture", subtitle="Real-World Studio Cut", start_sec=0.3, duration_sec=3.2, anim_in_sec=0.45, anim_out_sec=0.4, preset="food_warm", position="center"),
            MotionGraphicSpec(id=2, kind="lower_third", title="Nine-Variable Blueprint", subtitle="Crafted Motion & Color", start_sec=12.5, duration_sec=4.0, anim_in_sec=0.35, anim_out_sec=0.35, preset="modern_bold", position="bottom_left"),
            MotionGraphicSpec(id=3, kind="outro", title="Build Yours Today", subtitle="Powered by AI Video Editor", start_sec=25.8, duration_sec=3.8, anim_in_sec=0.4, anim_out_sec=0.4, preset="cinema_serif", position="center"),
        ]
        ad_proj.audio_tracks = [
            AudioTrackSpec(id=1, source_path=ad_bgm, track_type="music", start_sec=0.0, gain=0.45, fade_in_sec=0.5, fade_out_sec=1.0, duck_to_speech=True, label="120 BPM Commercial Groove"),
            AudioTrackSpec(id=2, source_path=sfx_pack["impact_hit"], track_type="sfx", start_sec=0.3, gain=0.85, label="Opening Impact"),
            AudioTrackSpec(id=3, source_path=sfx_pack["whoosh"], track_type="sfx", start_sec=5.85, gain=0.80, label="Cut 1 Whoosh"),
            AudioTrackSpec(id=4, source_path=sfx_pack["pop"], track_type="sfx", start_sec=12.5, gain=0.80, label="Lower Third Pop"),
            AudioTrackSpec(id=5, source_path=sfx_pack["riser"], track_type="sfx", start_sec=24.6, gain=0.82, label="Outro CTA Riser"),
        ]
        ad_proj.notes.append("Pending user approval before final 1080p/4K export.")
        save_creative_timeline(ad_proj, overwrite=True)
        assert ad_proj.approval_status == "PENDING_APPROVAL"

        # Verify Approval Gate blocks final 1080p render before approval
        gate_blocked = False
        try:
            render_creative_project(ad_proj, quality="1080p", overwrite=True)
        except PermissionError:
            gate_blocked = True
        assert gate_blocked, "Approval gate failed to block unapproved 1080p render!"

        # Generate both 16:9 and 9:16 30s previews (allowed while PENDING_APPROVAL)
        prev_16 = render_creative_project(ad_proj, aspect_ratio="16:9", quality="preview", overwrite=True)
        prev_9 = render_creative_project(ad_proj, aspect_ratio="9:16", quality="preview", overwrite=True)
        m16 = extract_metadata(prev_16)
        m9 = extract_metadata(prev_9)

        assert (m16.video.width, m16.video.height) == (854, 480) and m16.has_audio and abs(m16.video.fps - 30.0) < 0.2
        assert (m9.video.width, m9.video.height) == (480, 854) and m9.is_vertical and m9.has_audio
        assert 28.5 <= m16.duration_seconds <= 31.5, f"Expected ~30s ad, got {m16.duration_seconds}s"
        assert 28.5 <= m9.duration_seconds <= 31.5, f"Expected ~30s vertical ad, got {m9.duration_seconds}s"

        log_test(
            "30s Real-Footage Ad Previews (16:9 & 9:16) + Approval Gate",
            True,
            time.time() - t0,
            f"16:9={m16.resolution_str} ({m16.duration_seconds:.2f}s) | 9:16={m9.resolution_str} ({m9.duration_seconds:.2f}s) | Status={ad_proj.approval_status}"
        )
    except Exception as e:
        log_test("30s Real-Footage Ad Previews (16:9 & 9:16) + Approval Gate", False, time.time() - t0, str(e))

    # 4. SHA-256 & Peak Memory Telemetry
    t0 = time.time()
    try:
        peak_mb = _python_memory_mb()
        assert _sha256_upper(real_long) == hash_long_before
        assert _sha256_upper(real_short) == hash_short_before
        assert _sha256_upper(real_short_2) == hash_short2_before
        assert peak_mb < 900.0
        log_test("Subphase 11E Memory & Raw Integrity", True, time.time() - t0, f"SHA-256 unchanged | Peak Python RSS={peak_mb:.1f} MB")
    except Exception as e:
        log_test("Subphase 11E Memory & Raw Integrity", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 11E + AD ACCEPTANCE RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_all_phase11_tests():
    total_failed = 0
    _, f11a = run_subphase_11a_tests()
    total_failed += f11a
    _, f11b = run_subphase_11b_tests()
    total_failed += f11b
    _, f11c = run_subphase_11c_tests()
    total_failed += f11c
    _, f11d = run_subphase_11d_tests()
    total_failed += f11d
    _, f11e = run_subphase_11e_and_ad_tests()
    total_failed += f11e
    if total_failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    run_all_phase11_tests()
