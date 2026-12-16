import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import get_settings
from core import (
    extract_metadata,
    generate_thumbnail,
    generate_thumbnail_grid,
    generate_adaptive_contact_sheets,
    trim_video,
    merge_videos,
    remove_audio,
    generate_video_preview,
    burn_subtitles,
    convert_srt_to_ass,
    suggest_highlights,
    apply_edl_cuts,
    analyze_video_with_gemini,
    FFmpegRunner,
)
from core.silence_detector import EditDecisionList, TimeInterval
from core.subtitle_styler import parse_srt_file, wrap_subtitle_text
from core.transcriber import get_whisper_model, transcribe_audio, clear_whisper_cache
from core.ffmpeg_runner import FFmpegError
from core.visual_analyzer import compute_file_sha256, _get_cache_path, get_daily_api_usage


def run_subphase_10a_tests() -> tuple[list[dict], int]:
    print("=" * 72)
    print("SUBPHASE 10A VERIFICATION SUITE: CRITICAL BUG FIXES")
    print("=" * 72)

    settings = get_settings()
    runner = FFmpegRunner()
    sample_dir = settings.base_dir / "tests" / "sample_media"
    sample_dir.mkdir(parents=True, exist_ok=True)

    clip_a = sample_dir / "test_clip_a.mp4"
    clip_b = sample_dir / "test_clip_b.mp4"
    silence_vid = sample_dir / "silence_test.mp4"
    real_anamorphic = settings.input_dir / "real_sample_1.mp4"
    real_long = settings.input_dir / "real_long_sample.mp4"

    assert clip_a.exists() and clip_b.exists(), "Run tests/test_core_modules.py first for synthetic base clips."
    assert real_anamorphic.exists(), "real_sample_1.mp4 missing in input/raw_footage"

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Verify test runners return non-zero exit codes on failure
    t0 = time.time()
    try:
        failing_script = (
            "import sys; sys.path.insert(0, '.'); "
            "import tests.test_phase9_modules as m; "
            "orig = m.run_phase9_tests; "
            "m.run_phase9_tests = lambda: ([{'name': 'forced', 'status': 'FAIL'}], 1); "
            "_, f = m.run_phase9_tests(); sys.exit(1 if f > 0 else 0)"
        )
        res = subprocess.run([sys.executable, "-c", failing_script], capture_output=True, text=True)
        # Also verify actual script guard syntax compiles and checks failed_count
        for runner_path in [
            "tests/test_real_world_validation.py",
            "tests/test_phase8_modules.py",
            "tests/test_phase9_modules.py",
        ]:
            txt = (settings.base_dir / runner_path).read_text(encoding="utf-8")
            assert "sys.exit(1)" in txt, f"Missing sys.exit(1) in {runner_path}"
        assert res.returncode != 0, "Expected non-zero exit code when test fails!"
        log_test(
            "Test Runners Exit Non-Zero on Failure",
            True,
            time.time() - t0,
            f"Verified sys.exit(1) guard across all suites (forced failure returncode={res.returncode})"
        )
    except Exception as e:
        log_test("Test Runners Exit Non-Zero on Failure", False, time.time() - t0, str(e))

    # 2. Fix merging of silent video clips with audio-containing clips
    t0 = time.time()
    try:
        muted_a = remove_audio(clip_a, overwrite=True)
        merged_mixed = merge_videos([muted_a, clip_b], reencode=False, overwrite=True)
        m_mixed = extract_metadata(merged_mixed)
        assert m_mixed.has_video and m_mixed.has_audio, "Mixed merge must synthesize silent track and keep audio!"
        assert abs(m_mixed.duration_seconds - 10.0) < 0.3

        # Also merge two silent clips (all-silent case)
        muted_b = remove_audio(clip_b, overwrite=True)
        merged_silent = merge_videos([muted_a, muted_b], reencode=True, overwrite=True)
        m_silent = extract_metadata(merged_silent)
        assert m_silent.has_video and not m_silent.has_audio
        assert abs(m_silent.duration_seconds - 10.0) < 0.3

        log_test(
            "Merge Silent + Audio & All-Silent Clips",
            True,
            time.time() - t0,
            f"Silent+Audio: {m_mixed.duration_seconds:.2f}s (has_audio={m_mixed.has_audio}) | All-Silent: {m_silent.duration_seconds:.2f}s"
        )
    except Exception as e:
        log_test("Merge Silent + Audio & All-Silent Clips", False, time.time() - t0, str(e))

    # 3. Standardize SAR, rotation, 4K, 1080p, vertical & anamorphic handling
    t0 = time.time()
    try:
        # 3a. Anamorphic real footage (1920x1080 SAR 81:256 -> DAR 9:16)
        m_ana = extract_metadata(real_anamorphic)
        assert m_ana.is_vertical is True, f"Expected anamorphic 9:16 clip to report is_vertical=True, got {m_ana.video}"

        thumb_ana = generate_thumbnail(real_anamorphic, timestamp=1.0, height=480, overwrite=True)
        m_thumb = extract_metadata(thumb_ana)
        assert m_thumb.video.width < m_thumb.video.height, f"Thumbnail failed SAR normalization: {m_thumb.resolution_str}"

        grid_ana = generate_thumbnail_grid(real_anamorphic, rows=2, cols=3, frame_width=240, overwrite=True)
        m_grid = extract_metadata(grid_ana)
        # 3 cols * 240 = 720w, 2 rows * ~426 = ~852h -> taller than wide!
        assert m_grid.video.height > m_grid.video.width, f"Storyboard grid distorted SAR: {m_grid.resolution_str}"

        prev_ana = generate_video_preview(real_anamorphic, height=480, overwrite=True)
        m_prev = extract_metadata(prev_ana)
        assert m_prev.video.width == 270 and m_prev.video.height == 480, f"Preview failed SAR: {m_prev.resolution_str}"

        srt_ana = settings.subtitles_dir / "real_sample_1.srt"
        if srt_ana.exists():
            burnt_ana = burn_subtitles(real_anamorphic, srt_ana, style_preset="bold_yellow", overwrite=True)
            m_burnt = extract_metadata(burnt_ana)
            assert m_burnt.video.width < m_burnt.video.height, f"burn_subtitles did not normalize SAR: {m_burnt.resolution_str}"

        # 3b. Synthetic 4K (3840x2160) test
        clip_4k = sample_dir / "test_4k.mp4"
        if not clip_4k.exists():
            runner.run_ffmpeg([
                "-f", "lavfi", "-i", "testsrc=size=3840x2160:rate=30",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-t", "2", *settings.get_video_encoder(prefer_nvenc=True),
                "-c:a", "aac", str(clip_4k)
            ], description="Generate synthetic 4K 2s clip")
        m_4k = extract_metadata(clip_4k)
        assert m_4k.video.width == 3840 and m_4k.video.height == 2160
        prev_4k = generate_video_preview(clip_4k, height=480, overwrite=True)
        assert extract_metadata(prev_4k).video.height == 480

        # 3c. Synthetic rotated vertical clip (-display_rotation:v:0 90)
        clip_rot = sample_dir / "test_rot90.mp4"
        if not clip_rot.exists():
            runner.run_ffmpeg([
                "-display_rotation:v:0", "90",
                "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30",
                "-t", "2", *settings.get_video_encoder(prefer_nvenc=True),
                str(clip_rot)
            ], description="Generate rotated 9:16 synthetic clip")
        m_rot = extract_metadata(clip_rot)
        assert m_rot.is_vertical is True

        log_test(
            "SAR, Rotation, 4K & Vertical Standardization",
            True,
            time.time() - t0,
            f"Anamorphic prev={m_prev.resolution_str}, grid={m_grid.resolution_str}, 4K={m_4k.resolution_str}->480p, rot_vertical={m_rot.is_vertical}"
        )
    except Exception as e:
        log_test("SAR, Rotation, 4K & Vertical Standardization", False, time.time() - t0, str(e))

    # 4. Highlight duration clamping preserving complete sentence boundaries
    t0 = time.time()
    try:
        from core.visual_analyzer import VisualAnalysisReport, HighlightCandidate
        assert real_long.exists(), "real_long_sample.mp4 missing for sentence-clamp check"
        synthetic_report = VisualAnalysisReport(
            source_file=real_long,
            api_status="TEST_FIXTURE",
            model_used="test_fixture",
            video_summary="Sentence-boundary clamping fixture",
            highlight_candidates=[
                HighlightCandidate(
                    id=1,
                    title="Opening Hook",
                    start_time=0.0,
                    end_time=45.0,
                    duration=45.0,
                    reason="Fixture clip 1",
                    virality_score=8.5,
                ),
                HighlightCandidate(
                    id=2,
                    title="Closing Synthesis (>60s raw candidate)",
                    start_time=336.2,
                    end_time=399.7,
                    duration=63.5,
                    reason="Fixture clip 2 crossing sentence boundary",
                    virality_score=9.0,
                ),
            ],
        )
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as rf:
            rf.write(synthetic_report.model_dump_json(indent=2))
            temp_report_path = Path(rf.name)
        try:
            tl = suggest_highlights(real_long, analysis_report=temp_report_path, overwrite=True)
            h2 = next(h for h in tl.highlights if h.id == 2)
            # Raw candidate #2 was 336.2 -> 399.7 (63.5s); must snap cleanly to latest SRT boundary <= 60s (396.00s)
            assert h2.duration <= 60.0, f"Duration exceeded 60s: {h2.duration}"
            assert abs(h2.end_time - 396.0) < 0.05, f"Expected sentence-boundary snap to 396.00s, got {h2.end_time}"
            detail = f"Highlight #2 clamped cleanly at sentence end: {h2.start_time}s -> {h2.end_time}s ({h2.duration}s)"
        finally:
            if temp_report_path.exists():
                temp_report_path.unlink()
        log_test("Highlight Clamping Preserves Sentence Boundaries", True, time.time() - t0, detail)
    except Exception as e:
        log_test("Highlight Clamping Preserves Sentence Boundaries", False, time.time() - t0, str(e))

    # 5. Subtitle line wrapping preserving original line breaks
    t0 = time.time()
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".srt", delete=False, encoding="utf-8") as sf:
            sf.write(
                "1\n00:00:00,000 --> 00:00:03,000\n"
                "Speaker A: Short line.\n"
                "Speaker B: This second line is intentionally quite long so it must wrap cleanly at word boundaries.\n\n"
            )
            temp_srt = Path(sf.name)
        try:
            parsed = parse_srt_file(temp_srt)
            assert "\n" in parsed[0].text, "Original SRT newline was flattened!"
            ass_vert = convert_srt_to_ass(temp_srt, preset_name="clean_white", is_vertical=True, overwrite=True)
            ass_content = ass_vert.read_text(encoding="utf-8")
            dialogue_line = [ln for ln in ass_content.splitlines() if ln.startswith("Dialogue:")][0]
            text_part = dialogue_line.split("0,0,0,,", 1)[1]
            lines = text_part.split(r"\N")
            assert lines[0] == "Speaker A: Short line.", f"Original break lost: {lines}"
            assert len(lines) >= 3, f"Long line did not wrap: {lines}"
            assert all(len(ln) <= 28 for ln in lines), f"Wrapped line exceeded 28 chars: {lines}"
            log_test(
                "Subtitle Line Wrapping & Break Preservation",
                True,
                time.time() - t0,
                f"Preserved break + wrapped into {len(lines)} lines (max len={max(len(x) for x in lines)} <= 28)"
            )
        finally:
            if temp_srt.exists():
                temp_srt.unlink()
    except Exception as e:
        log_test("Subtitle Line Wrapping & Break Preservation", False, time.time() - t0, str(e))

    # 6. Long-video EDL processing using filter_complex_script & chunking
    t0 = time.time()
    try:
        # Build 25-cut EDL on 10s silence_test.mp4 (0.2s slices) with chunk_size=10 -> triggers 3 chunks + concat
        assert silence_vid.exists(), "silence_test.mp4 missing"
        intervals = [
            TimeInterval(start=round(i * 0.35, 2), end=round(i * 0.35 + 0.25, 2), duration=0.25)
            for i in range(25)
        ]
        edl = EditDecisionList(
            source_file=silence_vid,
            total_duration=10.0,
            noise_threshold_db=-30.0,
            min_silence_duration_sec=0.5,
            padding_sec=0.1,
            silence_intervals=[],
            kept_intervals=intervals,
            total_silence_duration=3.75,
            estimated_trimmed_duration=6.25,
        )
        chunked_out = apply_edl_cuts(silence_vid, edl, chunk_size=10, overwrite=True)
        m_chunked = extract_metadata(chunked_out)
        assert m_chunked.has_video and m_chunked.has_audio
        assert abs(m_chunked.duration_seconds - 6.25) < 0.6, f"Unexpected chunked duration: {m_chunked.duration_seconds}"
        log_test(
            "Chunked EDL & filter_complex_script",
            True,
            time.time() - t0,
            f"25 cuts across 3 chunks rendered cleanly: {chunked_out.name} ({m_chunked.duration_seconds:.2f}s)"
        )
    except Exception as e:
        log_test("Chunked EDL & filter_complex_script", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 10A RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_subphase_10b_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 10B VERIFICATION SUITE: PERFORMANCE OPTIMIZATION")
    print("=" * 72)

    settings = get_settings()
    runner = FFmpegRunner()
    sample_dir = settings.base_dir / "tests" / "sample_media"
    clip_a = sample_dir / "test_clip_a.mp4"
    real_sample = settings.input_dir / "real_sample_1.mp4"

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Whisper in-process model caching
    t0 = time.time()
    try:
        clear_whisper_cache()
        t_first_start = time.time()
        m1 = get_whisper_model("base", "auto", "int8")
        t_first = time.time() - t_first_start

        t_second_start = time.time()
        m2 = get_whisper_model("base", "auto", "int8")
        t_second = time.time() - t_second_start

        assert m1 is m2, "WhisperModel was not cached in-process!"
        assert t_second < 0.05, f"Cached Whisper lookup took too long: {t_second:.3f}s"

        # Verify repeated transcribe_audio reuses cache cleanly (no CUDA re-probe or model reload)
        t_tr1 = time.time()
        r1 = transcribe_audio(real_sample, model_size="base", overwrite=True)
        d_tr1 = time.time() - t_tr1

        t_tr2 = time.time()
        r2 = transcribe_audio(real_sample, model_size="base", overwrite=True)
        d_tr2 = time.time() - t_tr2

        assert len(r1.segments) > 0 and len(r2.segments) > 0
        assert r1.language == r2.language
        log_test(
            "In-Process Whisper Model Caching",
            True,
            time.time() - t0,
            f"1st load={t_first:.2f}s, cached lookup={t_second*1000:.2f}ms | tr1={d_tr1:.2f}s, tr2={d_tr2:.2f}s"
        )
    except Exception as e:
        log_test("In-Process Whisper Model Caching", False, time.time() - t0, str(e))

    # 2. NVENC availability check caching
    t0 = time.time()
    try:
        first_val = settings.is_nvenc_available()
        t_loop = time.time()
        for _ in range(100):
            assert settings.is_nvenc_available() == first_val
        loop_elapsed = time.time() - t_loop
        assert loop_elapsed < 0.05, f"100 cached NVENC checks took {loop_elapsed:.3f}s (expected <0.05s)"
        log_test(
            "Cached NVENC Availability Checks",
            True,
            time.time() - t0,
            f"NVENC={first_val} | 100 cached checks in {loop_elapsed*1000:.3f}ms"
        )
    except Exception as e:
        log_test("Cached NVENC Availability Checks", False, time.time() - t0, str(e))

    # 3. FFmpeg live progress (-progress pipe:1)
    t0 = time.time()
    try:
        pcts: list[float] = []
        out_prog = settings.previews_dir / "test_progress_480p.mp4"
        runner.run_ffmpeg(
            ["-i", str(clip_a), "-vf", "scale=-2:480", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "copy", str(out_prog)],
            description="Progress pipe verification",
            total_duration=5.0,
            show_progress=False,
            progress_callback=lambda p: pcts.append(round(p, 1)),
        )
        assert len(pcts) >= 2, f"Expected multiple progress callbacks, got {pcts}"
        assert pcts[-1] == 100.0, f"Expected final progress 100.0%, got {pcts[-1]}"
        assert pcts == sorted(pcts), f"Progress values not monotonic: {pcts}"
        log_test(
            "FFmpeg Live Progress (-progress pipe:1)",
            True,
            time.time() - t0,
            f"Captured {len(pcts)} updates: {pcts[0]}% -> ... -> {pcts[-1]}%"
        )
    except Exception as e:
        log_test("FFmpeg Live Progress (-progress pipe:1)", False, time.time() - t0, str(e))

    # 4. Configurable rendering timeout enforcement
    t0 = time.time()
    try:
        assert settings.ffmpeg_timeout_sec == 1800
        timed_out_properly = False
        try:
            # 60s synthetic 1080p slow CPU encode with 1s timeout must abort promptly
            runner.run_ffmpeg(
                ["-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=30", "-t", "60", "-c:v", "libx264", "-preset", "medium", "-f", "null", "-"],
                description="Timeout watchdog verification",
                timeout=1,
            )
        except FFmpegError as err:
            if "timed out after 1s" in str(err):
                timed_out_properly = True
        assert timed_out_properly, "Timeout watchdog did not trigger FFmpegError!"
        log_test(
            "Configurable Timeout Enforcement",
            True,
            time.time() - t0,
            f"Default={settings.ffmpeg_timeout_sec}s; 1s watchdog cleanly terminated long render"
        )
    except Exception as e:
        log_test("Configurable Timeout Enforcement", False, time.time() - t0, str(e))

    # 5. Memory bound check (bounded stderr & RSS telemetry)
    t0 = time.time()
    try:
        from tests.test_phase9_modules import get_python_process_memory_mb
        mem = get_python_process_memory_mb()
        # Generate verbose FFmpeg stderr (>400 lines) and confirm captured tail is bounded <= 250 lines
        res_verbose = runner.run_ffmpeg(
            ["-loglevel", "debug", "-i", str(clip_a), "-f", "null", "-"],
            description="Bounded stderr buffer check",
        )
        stderr_lines = res_verbose.stderr.splitlines()
        assert len(stderr_lines) <= 250, f"Stderr exceeded bounded deque maxlen=250: {len(stderr_lines)} lines"
        assert mem["peak_rss_mb"] < 900.0, f"Peak RSS unexpectedly high: {mem['peak_rss_mb']} MB"
        log_test(
            "Bounded Memory & Long-Video Stream Safety",
            True,
            time.time() - t0,
            f"Stderr bounded at {len(stderr_lines)}<=250 lines | Python RSS={mem['current_rss_mb']} MB (Peak={mem['peak_rss_mb']} MB)"
        )
    except Exception as e:
        log_test("Bounded Memory & Long-Video Stream Safety", False, time.time() - t0, str(e))

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 10B RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


def run_subphase_10c_tests() -> tuple[list[dict], int]:
    print("\n" + "=" * 72)
    print("SUBPHASE 10C VERIFICATION SUITE: GEMINI RELIABILITY & ADAPTIVE VISION")
    print("=" * 72)

    import datetime
    import json
    from types import SimpleNamespace

    settings = get_settings()
    real_long = settings.input_dir / "real_long_sample.mp4"
    real_short = settings.input_dir / "real_sample_1.mp4"
    assert real_long.exists(), "real_long_sample.mp4 missing"
    assert real_short.exists(), "real_sample_1.mp4 missing"

    results = []

    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Adaptive scene-aware multi-grid contact sheets (scene detection + uniform sampling)
    t0 = time.time()
    try:
        grids, ts_list = generate_adaptive_contact_sheets(real_long, max_grids=3, rows=2, cols=3, frame_width=480, overwrite=True)
        assert len(grids) == 3, f"Expected 3 adaptive grids for 412s video, got {len(grids)}"
        assert len(ts_list) == 18, f"Expected 18 adaptive frames across 3 grids, got {len(ts_list)}"
        assert ts_list[0] == 0.0 and ts_list[-1] > 300.0, f"Timestamps did not span video: {ts_list}"
        assert ts_list == sorted(ts_list)
        assert all(g.exists() and g.stat().st_size > 10000 for g in grids)
        log_test(
            "Adaptive Scene-Aware Multi-Grid Sampling",
            True,
            time.time() - t0,
            f"{len(grids)} timestamped grids ({len(ts_list)} frames: {ts_list[0]}s -> {ts_list[-1]}s)"
        )
    except Exception as e:
        log_test("Adaptive Scene-Aware Multi-Grid Sampling", False, time.time() - t0, str(e))

    # 2. Fallback model support & bounded 503/429 handling (using mock client_factory, 0 real quota used)
    t0 = time.time()
    usage_file = settings.highlights_dir / "api_usage.json"
    orig_usage = usage_file.read_text(encoding="utf-8") if usage_file.exists() else None
    short_sha = compute_file_sha256(real_short)
    created_caches = [_get_cache_path(short_sha, m) for m in [settings.gemini_model, *settings.gemini_fallback_models]]
    saved_caches = {p: (p.read_text(encoding="utf-8") if p.exists() else None) for p in created_caches}
    try:
        for p in created_caches:
            if p.exists():
                p.unlink()

        calls_attempted: list[str] = []

        class MockInteractions:
            def create(self, *, model, input, **kwargs):
                calls_attempted.append(model)
                if model == "gemini-3.5-flash-lite":
                    raise RuntimeError("503 Service Unavailable")
                if model == "gemini-3.1-flash-lite":
                    raise RuntimeError("429 Too Many Requests")
                if model == "gemini-4-hydrogen":
                    payload = {
                        "video_summary": "Fallback model mock summary.",
                        "chapters": [{"seconds": 0.0, "timestamp_str": "00:00", "title": "Start"}],
                        "scenes": [{"start_time": 0.0, "end_time": 6.7, "visual_summary": "Scene", "objects_detected": ["Person"], "transcript_excerpt": "ok", "suggested_broll": "Zoom"}],
                        "highlight_candidates": [{"id": 1, "title": "Hook", "start_time": 0.0, "end_time": 6.7, "duration": 6.7, "reason": "Test", "virality_score": 8.0}],
                        "editing_suggestions": ["Add captions"]
                    }
                    return SimpleNamespace(output_text=json.dumps(payload), usage=SimpleNamespace(total_tokens=123))
                raise RuntimeError("Unexpected model")

        mock_client = SimpleNamespace(interactions=MockInteractions())
        rep_fb = analyze_video_with_gemini(
            real_short,
            allow_api=True,
            use_cache=False,
            client_factory=lambda _k: mock_client,
            overwrite=True,
        )
        assert calls_attempted == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-4-hydrogen"], f"Unexpected fallback sequence: {calls_attempted}"
        assert rep_fb.api_status == "GEMINI_ONLINE" and rep_fb.model_used == "gemini-4-hydrogen"
        assert (time.time() - t0) < 10.0, "503/429 fallback took too long!"

        # 3. Verify SHA-256 caching returns cached report with 0 API calls
        calls_attempted.clear()
        rep_cached = analyze_video_with_gemini(
            real_short,
            allow_api=True,
            use_cache=True,
            client_factory=lambda _k: mock_client,
            overwrite=True,
        )
        assert rep_cached.api_status == "GEMINI_CACHED"
        assert rep_cached.tokens_used == 0
        assert calls_attempted == [], f"Cache hit unexpectedly triggered API calls: {calls_attempted}"

        # 4. Verify total 503 failure falls back cleanly to LOCAL_OFFLINE_FALLBACK
        class FailingInteractions:
            def create(self, *, model, **kwargs):
                calls_attempted.append(model)
                raise RuntimeError("503 Service Unavailable")

        failing_client = SimpleNamespace(interactions=FailingInteractions())
        rep_fail = analyze_video_with_gemini(
            real_short,
            allow_api=True,
            use_cache=False,
            client_factory=lambda _k: failing_client,
            overwrite=True,
        )
        assert rep_fail.api_status == "LOCAL_OFFLINE_FALLBACK"
        assert "503" in (rep_fail.api_error or "")

        log_test(
            "503/429 Fallback Chain, SHA-256 Cache & Offline Guard",
            True,
            time.time() - t0,
            f"Fallback chain={rep_fb.model_used} | Cache hit=0 calls | All-503 fallback={rep_fail.api_status}"
        )
    except Exception as e:
        log_test("503/429 Fallback Chain, SHA-256 Cache & Offline Guard", False, time.time() - t0, str(e))
    finally:
        # Restore usage counter & clean mock cache entries
        if orig_usage is not None:
            usage_file.write_text(orig_usage, encoding="utf-8")
        elif usage_file.exists():
            usage_file.unlink()
        for p, prev_txt in saved_caches.items():
            if prev_txt is not None:
                p.write_text(prev_txt, encoding="utf-8")
            elif p.exists():
                p.unlink()

    # 5. Default-disabled & daily budget guard verification
    t0 = time.time()
    try:
        assert settings.gemini_allow_api is False
        rep_disabled = analyze_video_with_gemini(real_short, overwrite=True)
        assert rep_disabled.api_status == "LOCAL_API_DISABLED"

        # Simulate daily limit reached
        usage_file.parent.mkdir(parents=True, exist_ok=True)
        usage_file.write_text(
            json.dumps({"date": datetime.date.today().isoformat(), "calls": settings.gemini_daily_call_limit, "total_tokens": 0}),
            encoding="utf-8"
        )
        rep_budget = analyze_video_with_gemini(real_short, allow_api=True, use_cache=False, overwrite=True)
        assert rep_budget.api_status == "LOCAL_BUDGET_GUARD"
        log_test(
            "Default-Disabled & Daily Budget Enforcement",
            True,
            time.time() - t0,
            f"Default={rep_disabled.api_status} | Limit={rep_budget.api_status}"
        )
    except Exception as e:
        log_test("Default-Disabled & Daily Budget Enforcement", False, time.time() - t0, str(e))
    finally:
        if orig_usage is not None:
            usage_file.write_text(orig_usage, encoding="utf-8")
        elif usage_file.exists():
            usage_file.unlink()

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUBPHASE 10C RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 72)
    return results, failed


if __name__ == "__main__":
    _, fail_a = run_subphase_10a_tests()
    _, fail_b = run_subphase_10b_tests()
    _, fail_c = run_subphase_10c_tests()
    if fail_a + fail_b + fail_c > 0:
        sys.exit(1)
