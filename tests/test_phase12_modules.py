import hashlib
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner
from core.media_ingestion import ingest_media
from core.footage_analyzer import analyze_footage
from core.creative_director import create_creative_director_plan
from core.autonomous_editor import build_autonomous_timeline
from core.creative_engine import render_creative_project
from core.metadata import extract_metadata
from core.creative_qc import evaluate_creative_quality, revise_timeline_from_feedback
from core.export_manager import (
    export_verified_production,
    run_autonomous_production,
)
from tests.test_phase9_modules import get_python_process_memory_mb


def _sha256_upper(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().upper()


def _peak_rss_mb() -> float:
    return float(get_python_process_memory_mb().get("peak_rss_mb") or 0.0)


def run_subphase_12a_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 12A VERIFICATION SUITE: INTELLIGENT MEDIA INGESTION")
    print("=" * 72)

    settings = get_settings()
    runner = FFmpegRunner()
    real_long = settings.input_dir / "real_long_sample.mp4"
    real_s1 = settings.input_dir / "real_sample_1.mp4"
    real_s2 = settings.input_dir / "real_sample_2.mp4"
    bgm = settings.music_dir / "commercial_120bpm_bed.wav"
    assert real_long.exists() and real_s1.exists() and real_s2.exists() and bgm.exists()

    hash_long_before = _sha256_upper(real_long)
    hash_s1_before = _sha256_upper(real_s1)
    hash_s2_before = _sha256_upper(real_s2)

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Mixed ingestion of real videos, audio, image, SHA-256 duplicate, black video & corrupt file
    t0 = time.time() if "time" in globals() else __import__("time").time()
    import shutil
    import time

    t0 = time.time()
    try:
        with tempfile.TemporaryDirectory(prefix="p12a_ingest_") as td_str:
            td = Path(td_str)
            dup_s1 = td / "copy_of_real_sample_1.mp4"
            shutil.copy2(real_s1, dup_s1)

            black_vid = td / "unusable_all_black.mp4"
            runner.run_ffmpeg(
                ["-f", "lavfi", "-i", "color=c=black:s=640x360:r=30:d=2.0", *settings.get_video_encoder(prefer_nvenc=True), str(black_vid)],
                description="Generate black unusable test clip",
                show_progress=False,
            )

            corrupt_vid = td / "corrupt_broken.mp4"
            corrupt_vid.write_bytes(b"NOT_A_REAL_MP4_HEADER_BYTES")

            logo_img = td / "brand_logo.png"
            runner.run_ffmpeg(
                ["-f", "lavfi", "-i", "color=c=0xFF8800@0.9:s=320x120:d=0.04,format=rgba", "-frames:v", "1", str(logo_img)],
                description="Generate test brand logo PNG",
                show_progress=False,
            )

            sfx_wav = settings.assets_dir / "sound_effects" / "sfx_pop.wav"
            manifest = ingest_media(
                sources=[real_long, real_s1, real_s2, dup_s1, black_vid, corrupt_vid, bgm, sfx_wav, logo_img],
                project_name="p12a_mixed_test",
                generate_previews=True,
                overwrite=True,
            )

            assert manifest.manifest_path and manifest.manifest_path.exists()
            assert manifest.usable_videos == 3, f"Expected 3 usable videos, got {manifest.usable_videos}"
            assert manifest.usable_audios == 2, f"Expected 2 usable audios, got {manifest.usable_audios}"
            assert manifest.usable_images == 1, f"Expected 1 usable image, got {manifest.usable_images}"
            assert manifest.duplicate_count == 1, f"Expected 1 duplicate, got {manifest.duplicate_count}"
            assert manifest.unusable_count == 2, f"Expected 2 unusable clips (black + corrupt), got {manifest.unusable_count}"

            usable_vid_assets = [a for a in manifest.assets if a.media_type == "video" and a.usable]
            assert all(a.thumbnail_path and a.thumbnail_path.exists() for a in usable_vid_assets)
            assert all(a.contact_sheet_path and a.contact_sheet_path.exists() for a in usable_vid_assets)
            assert any(a.category == "vertical_reel_clip" for a in usable_vid_assets)
            assert any(a.category == "long_form_presenter" for a in usable_vid_assets)

            log_test(
                "Mixed Media Ingestion, Thumbnails & Dedupe/Corrupt Filter",
                True,
                time.time() - t0,
                f"Scanned={manifest.total_files_scanned} | UsableV={manifest.usable_videos}, A={manifest.usable_audios}, I={manifest.usable_images}, Dup={manifest.duplicate_count}, Bad={manifest.unusable_count}"
            )
    except Exception as e:
        log_test("Mixed Media Ingestion, Thumbnails & Dedupe/Corrupt Filter", False, time.time() - t0, str(e))

    # 2. Original file SHA-256 & memory bound check
    t0 = time.time()
    try:
        peak_mb = _peak_rss_mb()
        assert _sha256_upper(real_long) == hash_long_before
        assert _sha256_upper(real_s1) == hash_s1_before
        assert _sha256_upper(real_s2) == hash_s2_before
        assert peak_mb < 900.0
        log_test("Subphase 12A Raw Integrity & Memory", True, time.time() - t0, f"SHA-256 unchanged | Peak RSS={peak_mb:.1f} MB")
    except Exception as e:
        log_test("Subphase 12A Raw Integrity & Memory", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 12A RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_subphase_12b_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 12B VERIFICATION SUITE: ADVANCED FOOTAGE UNDERSTANDING")
    print("=" * 72)

    import time
    settings = get_settings()
    real_long = settings.input_dir / "real_long_sample.mp4"
    real_s1 = settings.input_dir / "real_sample_1.mp4"
    real_s2 = settings.input_dir / "real_sample_2.mp4"
    hash_long_before = _sha256_upper(real_long)
    hash_s1_before = _sha256_upper(real_s1)

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Analyze real multi-clip footage manifest (Whisper + adaptive scenes + shot types + brief relevance)
    t0 = time.time()
    try:
        manifest = ingest_media(
            sources=[real_long, real_s1, real_s2],
            project_name="p12b_test",
            generate_previews=False,
            overwrite=True,
        )
        rep = analyze_footage(
            manifest,
            user_brief="Create a sharp 30-second commercial explaining business model value creation and iPod growth",
            allow_api=False,
            overwrite=True,
        )
        assert rep.report_path and rep.report_path.exists()
        assert rep.total_clips_analyzed == 3
        assert rep.total_shots_indexed >= 6
        long_clip = next(c for c in rep.clips if c.file_name == "real_long_sample.mp4")
        assert long_clip.speech_segment_count >= 100
        assert len(long_clip.scene_change_timestamps) >= 5
        assert len(long_clip.broll_windows) >= 1, f"Expected >=1 B-roll windows, got {long_clip.broll_windows}"
        assert len(long_clip.highlight_windows) >= 1, f"Expected >=1 highlight windows, got {long_clip.highlight_windows}"
        assert all(0.0 <= sh.start_sec < sh.end_sec <= long_clip.duration_seconds + 0.1 for sh in long_clip.shots)
        assert all(sh.shot_type in {"close_up", "wide_shot", "dynamic_action", "static_graphic", "medium_shot", "broll_motion"} for sh in long_clip.shots)

        log_test(
            "Multi-Clip Visual, Scene, Shot-Type & Whisper Understanding",
            True,
            time.time() - t0,
            f"Clips={rep.total_clips_analyzed} | Shots={rep.total_shots_indexed} | LongScenes={len(long_clip.scene_change_timestamps)}, SpeechSegs={long_clip.speech_segment_count}"
        )
    except Exception as e:
        log_test("Multi-Clip Visual, Scene, Shot-Type & Whisper Understanding", False, time.time() - t0, str(e))

    # 2. Raw SHA-256 & Memory Check
    t0 = time.time()
    try:
        peak_mb = _peak_rss_mb()
        assert _sha256_upper(real_long) == hash_long_before
        assert _sha256_upper(real_s1) == hash_s1_before
        assert peak_mb < 900.0
        log_test("Subphase 12B Raw Integrity & Memory", True, time.time() - t0, f"SHA-256 unchanged | Peak RSS={peak_mb:.1f} MB")
    except Exception as e:
        log_test("Subphase 12B Raw Integrity & Memory", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 12B RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_subphase_12c_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 12C VERIFICATION SUITE: AI CREATIVE DIRECTOR")
    print("=" * 72)

    import time
    from core.footage_analyzer import FootageUnderstandingReport
    import json

    settings = get_settings()
    real_long = settings.input_dir / "real_long_sample.mp4"
    hash_long_before = _sha256_upper(real_long)

    und_json = settings.projects_dir / "p12b_test_understanding.json"
    man_json = settings.projects_dir / "p12b_test_manifest.json"
    assert und_json.exists() and man_json.exists()

    from core.media_ingestion import ProjectManifest
    understanding = FootageUnderstandingReport(**json.loads(und_json.read_text(encoding="utf-8")))
    manifest = ProjectManifest(**json.loads(man_json.read_text(encoding="utf-8")))

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Category differentiation (food_commercial vs tech_launch vs youtube_explainer)
    t0 = time.time()
    try:
        plan_food = create_creative_director_plan(
            user_prompt="Create an appetizing 30s artisan food commercial for Instagram Reels",
            understanding=understanding,
            manifest=manifest,
            allow_api=False,
            output_plan_path=settings.projects_dir / "p12c_food_plan.json",
            overwrite=True,
        )
        plan_tech = create_creative_director_plan(
            user_prompt="Create a sleek 30s SaaS tech app launch promo for YouTube",
            understanding=understanding,
            manifest=manifest,
            allow_api=False,
            output_plan_path=settings.projects_dir / "p12c_tech_plan.json",
            overwrite=True,
        )
        plan_edu = create_creative_director_plan(
            user_prompt="Create a clear 45s YouTube explainer tutorial breaking down the 9-block business model",
            understanding=understanding,
            manifest=manifest,
            allow_api=False,
            output_plan_path=settings.projects_dir / "p12c_edu_plan.json",
            overwrite=True,
        )

        assert plan_food.brief.category == "food_commercial" and plan_food.brief.preferred_aspect_ratio == "9:16", f"Bad food plan: {plan_food.brief}"
        assert plan_tech.brief.category == "tech_launch" and plan_tech.brief.preferred_aspect_ratio == "16:9", f"Bad tech plan: {plan_tech.brief}"
        assert plan_edu.brief.category == "youtube_explainer" and abs(plan_edu.brief.target_duration_sec - 45.0) < 0.1, f"Bad edu plan: {plan_edu.brief}"

        # Confirm two distinct concepts per plan with distinct visual/audio templates (no cookie-cutter reuse)
        for pl in (plan_food, plan_tech, plan_edu):
            assert len(pl.concepts) == 2, f"Expected 2 concepts for {pl.brief.category}"
            ca, cb = pl.concepts[0], pl.concepts[1]
            assert ca.opening_hook and ca.ending_and_cta and len(ca.story_structure) == 3
            assert len(ca.clip_ordering) >= 3 and len(ca.selected_footage) >= 1
            assert all(Path(p).exists() for p in ca.selected_footage)
            assert ca.color_grading_strategy["preset"] != cb.color_grading_strategy["preset"] or ca.typography_strategy["preset"] != cb.typography_strategy["preset"]

        assert plan_food.concepts[0].color_grading_strategy["preset"] == "warm_food"
        assert plan_tech.concepts[0].typography_strategy["preset"] == "tech_neon"
        assert plan_edu.concepts[0].typography_strategy["preset"] == "minimal_clean"

        log_test(
            "Category-Specific Strategies & Two Alternative Concepts",
            True,
            time.time() - t0,
            f"Food({plan_food.concepts[0].color_grading_strategy['preset']}) != Tech({plan_tech.concepts[0].typography_strategy['preset']}) != Edu({plan_edu.concepts[0].typography_strategy['preset']})"
        )
    except Exception as e:
        log_test("Category-Specific Strategies & Two Alternative Concepts", False, time.time() - t0, str(e))

    # 2. Raw Integrity & Memory Check
    t0 = time.time()
    try:
        peak_mb = _peak_rss_mb()
        assert _sha256_upper(real_long) == hash_long_before
        assert peak_mb < 900.0
        log_test("Subphase 12C Raw Integrity & Memory", True, time.time() - t0, f"SHA-256 unchanged | Peak RSS={peak_mb:.1f} MB")
    except Exception as e:
        log_test("Subphase 12C Raw Integrity & Memory", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 12C RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_subphase_12d_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 12D VERIFICATION SUITE: AUTONOMOUS EDITING ENGINE")
    print("=" * 72)

    import json
    import time
    from core.creative_director import CreativeDirectorPlan
    from core.footage_analyzer import FootageUnderstandingReport
    from core.media_ingestion import ProjectManifest
    from core.subtitle_styler import parse_srt_file

    settings = get_settings()
    real_long = settings.input_dir / "real_long_sample.mp4"
    hash_long_before = _sha256_upper(real_long)

    und = FootageUnderstandingReport(**json.loads((settings.projects_dir / "p12b_test_understanding.json").read_text(encoding="utf-8")))
    man = ProjectManifest(**json.loads((settings.projects_dir / "p12b_test_manifest.json").read_text(encoding="utf-8")))
    plan_edu = CreativeDirectorPlan(**json.loads((settings.projects_dir / "p12c_edu_plan.json").read_text(encoding="utf-8")))
    plan_food = CreativeDirectorPlan(**json.loads((settings.projects_dir / "p12c_food_plan.json").read_text(encoding="utf-8")))

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Autonomous timeline assembly for two distinct concepts + asset validation + preview render
    t0 = time.time()
    try:
        proj_a = build_autonomous_timeline(plan_edu, und, man, concept_id="A", aspect_ratio="16:9", overwrite=True)
        proj_b = build_autonomous_timeline(plan_food, und, man, concept_id="B", aspect_ratio="9:16", overwrite=True)

        assert proj_a.timeline_path and proj_a.timeline_path.exists()
        assert proj_b.timeline_path and proj_b.timeline_path.exists()
        assert proj_a.approval_status == "PENDING_APPROVAL"
        assert proj_a.global_color_grade.preset != proj_b.global_color_grade.preset
        assert all(Path(c.source_path).exists() for c in proj_a.clips)
        assert all(Path(a.source_path).exists() for a in proj_a.audio_tracks)
        assert len(proj_a.motion_graphics) >= 3 and len(proj_a.transitions) >= 2
        if proj_a.subtitle_srt:
            subs = parse_srt_file(proj_a.subtitle_srt)
            assert len(subs) >= 1 and subs[0].start_sec >= 0.0

        prev_path = render_creative_project(proj_a, quality="preview", overwrite=True)
        m_prev = extract_metadata(prev_path)
        assert (m_prev.video.width, m_prev.video.height) == (854, 480)
        assert abs(m_prev.video.fps - 30.0) < 0.2 and m_prev.has_audio and m_prev.duration_seconds > 12.0

        log_test(
            "Autonomous Timeline Synthesis (Concept A/B) & Preview Render",
            True,
            time.time() - t0,
            f"ProjA({proj_a.global_color_grade.preset}) -> {m_prev.resolution_str} ({m_prev.duration_seconds:.2f}s) | Clips={len(proj_a.clips)}, Tracks={len(proj_a.audio_tracks)}"
        )
    except Exception as e:
        log_test("Autonomous Timeline Synthesis (Concept A/B) & Preview Render", False, time.time() - t0, str(e))

    # 2. Raw SHA-256 & Memory check
    t0 = time.time()
    try:
        peak_mb = _peak_rss_mb()
        assert _sha256_upper(real_long) == hash_long_before
        assert peak_mb < 900.0
        log_test("Subphase 12D Raw Integrity & Memory", True, time.time() - t0, f"SHA-256 unchanged | Peak RSS={peak_mb:.1f} MB")
    except Exception as e:
        log_test("Subphase 12D Raw Integrity & Memory", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 12D RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_subphase_12e_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 12E VERIFICATION SUITE: CREATIVE QC & FEEDBACK REVISION")
    print("=" * 72)

    import copy
    import json
    import time
    from core.creative_timeline import load_creative_timeline
    from core.footage_analyzer import FootageUnderstandingReport
    from core.media_ingestion import ProjectManifest

    settings = get_settings()
    real_long = settings.input_dir / "real_long_sample.mp4"
    hash_long_before = _sha256_upper(real_long)

    und = FootageUnderstandingReport(**json.loads((settings.projects_dir / "p12b_test_understanding.json").read_text(encoding="utf-8")))
    man = ProjectManifest(**json.loads((settings.projects_dir / "p12b_test_manifest.json").read_text(encoding="utf-8")))
    tl_path = settings.projects_dir / "p12b_test_concept_a_timeline.json"
    prev_path = settings.previews_dir / "p12b_test_ca_16x9_preview.mp4"
    assert tl_path.exists() and prev_path.exists()

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Honest QC evaluation across 8 criteria + detection of over-grading & transition spam
    t0 = time.time()
    try:
        qc_clean = evaluate_creative_quality(
            tl_path,
            preview_video_path=prev_path,
            understanding=und,
            user_brief="business model value creation tutorial",
            allow_api=False,
            overwrite=True,
        )
        assert qc_clean.report_path and qc_clean.report_path.exists()
        assert len(qc_clean.criteria) == 8
        assert len(qc_clean.contact_sheet_paths) >= 1 and all(p.exists() for p in qc_clean.contact_sheet_paths)
        assert qc_clean.black_frame_segments == 0 and not qc_clean.clipping_detected

        # Deliberately stress QC with extreme oversaturation + excessive varied transitions
        bad_proj = copy.deepcopy(load_creative_timeline(tl_path))
        bad_proj.project_name = "p12e_overcooked_test"
        bad_proj.global_color_grade.saturation = 2.35
        bad_proj.global_color_grade.contrast = 1.65
        for idx, tr in enumerate(bad_proj.transitions):
            tr.transition_type = ["slide_left", "zoom_in", "wipe_left", "radial"][idx % 4]
        qc_bad = evaluate_creative_quality(
            bad_proj,
            preview_video_path=prev_path,
            understanding=und,
            allow_api=False,
            overwrite=True,
        )
        eff_item = next(c for c in qc_bad.criteria if c.criterion == "effects_moderation")
        tr_item = next(c for c in qc_bad.criteria if c.criterion == "transition_consistency")
        assert eff_item.status == "WARN", f"QC missed over-saturation: {eff_item}"
        assert tr_item.status == "WARN", f"QC missed transition inconsistency: {tr_item}"
        assert qc_bad.ready_for_approval is False, f"QC wrongly approved overcooked timeline: {qc_bad.overall_score}"

        log_test(
            "8-Point Creative QC & Honest Defect Detection",
            True,
            time.time() - t0,
            f"CleanScore={qc_clean.overall_score}/10 (sheets={len(qc_clean.contact_sheet_paths)}) | Caught oversaturation & mixed transitions honestly"
        )
    except Exception as e:
        log_test("8-Point Creative QC & Honest Defect Detection", False, time.time() - t0, str(e))

    # 2. Targeted incremental feedback revision + revised preview render
    t0 = time.time()
    try:
        orig_proj = load_creative_timeline(tl_path)
        orig_clip2 = orig_proj.clips[1].start_in
        revised_proj, applied = revise_timeline_from_feedback(
            orig_proj,
            feedback=[
                "Too many transitions",
                "Poor shot selection",
                "Music does not match the mood",
                "Captions are too large",
                "Editing feels slow",
                "Colours look unnatural",
            ],
            understanding=und,
            manifest=man,
            output_timeline_path=settings.projects_dir / "p12e_revised_timeline.json",
        )
        assert len(applied) == 6, f"Expected all 6 feedback intents applied, got {applied}"
        assert revised_proj.approval_status == "PENDING_APPROVAL"
        assert revised_proj.global_color_grade.preset == "clean_neutral"
        assert all(t.transition_type == "crossfade" and t.duration_sec <= 0.25 for t in revised_proj.transitions)
        assert all(mg.preset == "minimal_clean" for mg in revised_proj.motion_graphics)
        assert revised_proj.clips[1].start_in != orig_clip2 or revised_proj.clips[1].label.startswith("revised_shot")

        rev_prev = render_creative_project(revised_proj, quality="preview", overwrite=True)
        rev_qc = evaluate_creative_quality(revised_proj, preview_video_path=rev_prev, understanding=und, allow_api=False, overwrite=True)
        assert rev_qc.ready_for_approval is True, f"Revised QC not ready: {rev_qc.criteria}"

        log_test(
            "Targeted Feedback Revision & Re-Evaluation",
            True,
            time.time() - t0,
            f"Applied 6 targeted revisions | RevisedPreview={rev_qc.resolution_str} ({rev_qc.duration_seconds}s) | Score={rev_qc.overall_score}/10"
        )
    except Exception as e:
        log_test("Targeted Feedback Revision & Re-Evaluation", False, time.time() - t0, str(e))

    # 3. Raw Integrity & Memory Check
    t0 = time.time()
    try:
        peak_mb = _peak_rss_mb()
        assert _sha256_upper(real_long) == hash_long_before
        assert peak_mb < 900.0
        log_test("Subphase 12E Raw Integrity & Memory", True, time.time() - t0, f"SHA-256 unchanged | Peak RSS={peak_mb:.1f} MB")
    except Exception as e:
        log_test("Subphase 12E Raw Integrity & Memory", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 12E RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_subphase_12f_and_acceptance_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 12F VERIFICATION SUITE: PREVIEWS, FINAL EXPORT & REAL AD")
    print("=" * 72)

    import copy
    import time
    from core.creative_timeline import TimelineClip, approve_creative_timeline, create_creative_project, load_creative_timeline

    settings = get_settings()
    runner = FFmpegRunner()
    real_long = settings.input_dir / "real_long_sample.mp4"
    real_s1 = settings.input_dir / "real_sample_1.mp4"
    real_s2 = settings.input_dir / "real_sample_2.mp4"
    bgm = settings.music_dir / "commercial_120bpm_bed.wav"

    hash_long_before = _sha256_upper(real_long)
    hash_s1_before = _sha256_upper(real_s1)
    hash_s2_before = _sha256_upper(real_s2)

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. End-to-End Autonomous Ad Production from coherent multi-scene footage (12A->12B->12C->12D->12E->12F Previews)
    t0 = time.time()
    try:
        pkg = run_autonomous_production(
            sources=[real_long, bgm],
            user_prompt="Create a persuasive 30s product commercial showcasing value architecture and customer growth for YouTube and Reels",
            project_name="phase12_real_ad",
            target_duration_sec=30.0,
            concept_id="A",
            allow_api=False,
            overwrite=True,
        )
        assert pkg.package_path and pkg.package_path.exists()
        assert pkg.approval_status == "PENDING_APPROVAL"
        assert pkg.preview_16_9 and pkg.preview_16_9.passed_audit
        assert pkg.preview_9_16 and pkg.preview_9_16.passed_audit
        assert pkg.preview_16_9.resolution_str == "854x480"
        assert pkg.preview_9_16.resolution_str == "480x854"
        assert pkg.preview_16_9.av_sync_diff_sec <= 0.25 and pkg.preview_16_9.black_frame_segments == 0
        assert pkg.preview_9_16.av_sync_diff_sec <= 0.25 and pkg.preview_9_16.black_frame_segments == 0
        assert pkg.qc_16_9 and len(pkg.qc_16_9.contact_sheet_paths) >= 1 and len(pkg.qc_16_9.criteria) == 8

        # Approval gate must block unapproved 1080p export on phase12_real_ad
        blocked = False
        try:
            export_verified_production(pkg.timeline_path, aspect_ratio="16:9", quality="1080p", overwrite=True)
        except PermissionError:
            blocked = True
        assert blocked, "Final 1080p export succeeded without explicit approval!"

        log_test(
            "End-to-End Autonomous Real Ad (16:9 & 9:16 Previews + Gate)",
            True,
            time.time() - t0,
            f"16:9={pkg.preview_16_9.resolution_str}({pkg.preview_16_9.duration_seconds}s, sync={pkg.preview_16_9.av_sync_diff_sec}s) | 9:16={pkg.preview_9_16.resolution_str}({pkg.preview_9_16.duration_seconds}s) | QC={pkg.qc_16_9.overall_score}/10"
        )
    except Exception as e:
        log_test("End-to-End Autonomous Real Ad (16:9 & 9:16 Previews + Gate)", False, time.time() - t0, str(e))

    # 2. Final Approved 1080p Export & Source-Resolution 4K Guard
    t0 = time.time()
    try:
        # Clone approved copy of phase12_real_ad timeline so user's original remains PENDING_APPROVAL
        approved_proj = copy.deepcopy(load_creative_timeline(settings.projects_dir / "phase12_real_ad_concept_a_timeline.json"))
        approved_proj.project_name = "phase12_real_ad_approved_test"
        approve_creative_timeline(approved_proj)

        # Verify 4K export is rejected cleanly when source footage is < 2560px unless allow_upscale=True
        fourk_blocked = False
        try:
            export_verified_production(approved_proj, aspect_ratio="16:9", quality="4k", approved=True, overwrite=True)
        except ValueError:
            fourk_blocked = True
        assert fourk_blocked, "4K export did not warn/block on 720p/1080p source clips!"

        # Verified 1080p export
        aud_1080 = export_verified_production(approved_proj, aspect_ratio="16:9", quality="1080p", approved=True, overwrite=True)
        assert aud_1080.passed_audit and aud_1080.resolution_str == "1920x1080"
        assert aud_1080.av_sync_diff_sec <= 0.25 and aud_1080.black_frame_segments == 0 and not aud_1080.clipping_detected

        # True 4K export check with synthetic 4K (3840x2160) source clip
        with tempfile.TemporaryDirectory(prefix="p12f_4k_") as td_str:
            src_4k = Path(td_str) / "native_4k.mp4"
            runner.run_ffmpeg(
                [
                    "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=30:d=2.0",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2.0",
                    *settings.get_video_encoder(prefer_nvenc=True), "-c:a", "aac", "-shortest", str(src_4k),
                ],
                description="Generate native 4K test source",
                show_progress=False,
            )
            proj_4k = create_creative_project("p12f_native_4k", aspect_ratio="16:9", quality="4k", overwrite=True)
            proj_4k.clips = [TimelineClip(id=1, source_path=src_4k, start_in=0.0, end_in=2.0)]
            approve_creative_timeline(proj_4k)
            aud_4k = export_verified_production(proj_4k, aspect_ratio="16:9", quality="4k", approved=True, overwrite=True)
            assert aud_4k.passed_audit and aud_4k.resolution_str == "3840x2160"

        log_test(
            "Approved 1080p Export & Native 4K Validation",
            True,
            time.time() - t0,
            f"1080p={aud_1080.resolution_str} (sync={aud_1080.av_sync_diff_sec}s, LUFS={aud_1080.integrated_lufs}) | 4K={aud_4k.resolution_str}"
        )
    except Exception as e:
        log_test("Approved 1080p Export & Native 4K Validation", False, time.time() - t0, str(e))

    # 3. Original SHA-256 & Memory Check
    t0 = time.time()
    try:
        peak_mb = _peak_rss_mb()
        assert _sha256_upper(real_long) == hash_long_before
        assert _sha256_upper(real_s1) == hash_s1_before
        assert _sha256_upper(real_s2) == hash_s2_before
        assert peak_mb < 900.0
        log_test("Subphase 12F Raw Integrity & Memory", True, time.time() - t0, f"SHA-256 unchanged | Peak RSS={peak_mb:.1f} MB")
    except Exception as e:
        log_test("Subphase 12F Raw Integrity & Memory", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 12F + ACCEPTANCE RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_all_phase12_tests():
    total_failed = 0
    _, f12a = run_subphase_12a_tests()
    total_failed += f12a
    _, f12b = run_subphase_12b_tests()
    total_failed += f12b
    _, f12c = run_subphase_12c_tests()
    total_failed += f12c
    _, f12d = run_subphase_12d_tests()
    total_failed += f12d
    _, f12e = run_subphase_12e_tests()
    total_failed += f12e
    _, f12f = run_subphase_12f_and_acceptance_tests()
    total_failed += f12f
    if total_failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    run_all_phase12_tests()
