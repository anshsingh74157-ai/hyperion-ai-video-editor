import ctypes
import hashlib
import subprocess
import sys
import time
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import get_settings
from core import (
    extract_metadata,
    merge_videos,
    convert_srt_to_ass,
    burn_subtitles,
    preview_styled_subtitles,
    analyze_video_with_gemini,
    check_gemini_connectivity,
    suggest_highlights,
    approve_highlight,
    render_approved_highlight,
)
from core.transcriber import format_timestamp_srt


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


from ctypes import wintypes


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def get_python_process_memory_mb() -> dict:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.K32GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
        wintypes.DWORD,
    ]
    k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    pmc = PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
    k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return {
        "current_rss_mb": round(pmc.WorkingSetSize / (1024 * 1024), 1),
        "peak_rss_mb": round(pmc.PeakWorkingSetSize / (1024 * 1024), 1),
    }


def get_system_memory_mb() -> dict:
    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
    total_mb = stat.ullTotalPhys / (1024 * 1024)
    avail_mb = stat.ullAvailPhys / (1024 * 1024)
    used_mb = total_mb - avail_mb
    return {
        "total_mb": round(total_mb, 1),
        "used_mb": round(used_mb, 1),
        "avail_mb": round(avail_mb, 1),
        "load_pct": stat.dwMemoryLoad,
    }


def get_gpu_vram_mb() -> dict:
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=False, timeout=5
        )
        if res.returncode == 0 and res.stdout.strip():
            used, total = [int(x.strip()) for x in res.stdout.strip().splitlines()[0].split(",")]
            return {"used_mb": used, "total_mb": total}
    except Exception:
        pass
    return {"used_mb": None, "total_mb": None}


def get_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().upper()


def run_phase9_tests():
    print("=" * 72)
    print("PHASE 9 VERIFICATION SUITE: VISUAL UNDERSTANDING, SUBTITLES & SHORTS")
    print("=" * 72)

    settings = get_settings()
    sample1 = settings.input_dir / "real_sample_1.mp4"
    sample2 = settings.input_dir / "real_sample_2.mp4"
    srt_sample = settings.subtitles_dir / "real_sample_1.srt"

    assert sample1.exists(), "real_sample_1.mp4 missing in input/raw_footage"
    assert sample2.exists(), "real_sample_2.mp4 missing in input/raw_footage"
    assert srt_sample.exists(), "real_sample_1.srt missing in output/subtitles"

    hash1_before = get_file_sha256(sample1)
    hash2_before = get_file_sha256(sample2)
    mem_start = get_system_memory_mb()
    vram_start = get_gpu_vram_mb()
    print(f"Initial System RAM: {mem_start['used_mb']}/{mem_start['total_mb']} MB ({mem_start['load_pct']}%)")
    print(f"Initial GPU VRAM:   {vram_start['used_mb']}/{vram_start['total_mb']} MB")
    print("-" * 72)

    results = []

    def log_test(name: str, status: str, duration: float, info: str):
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Gemini API Config & Default Safety Check (no unnecessary API spend)
    t0 = time.time()
    conn = check_gemini_connectivity(probe_live=False)
    assert settings.gemini_allow_api is False, "gemini_allow_api must remain False by default!"
    log_test(
        "Gemini Config & Default Opt-In Safety",
        "PASS",
        time.time() - t0,
        f"key_configured={conn['key_configured']}, default_allow_api={settings.gemini_allow_api}, model={conn['model']}, calls_today={conn['daily_calls_used']}/{conn['daily_call_limit']}"
    )

    # 2. API Cost & Budget Control Guard (disabled flag + daily limit lockout)
    t0 = time.time()
    import json
    usage_file = settings.highlights_dir / "api_usage.json"
    orig_usage_txt = usage_file.read_text(encoding="utf-8") if usage_file.exists() else None
    try:
        blocked_default = check_gemini_connectivity(probe_live=True)
        assert blocked_default["online_verified"] is False
        assert "disabled" in (blocked_default["error"] or "").lower()

        # Simulate daily call limit reached even when allow_api=True
        usage_file.parent.mkdir(parents=True, exist_ok=True)
        import datetime
        usage_file.write_text(
            json.dumps({"date": datetime.date.today().isoformat(), "calls": settings.gemini_daily_call_limit, "total_tokens": 0}),
            encoding="utf-8"
        )
        blocked_limit = check_gemini_connectivity(probe_live=True, allow_api=True)
        assert blocked_limit["online_verified"] is False
        assert "limit reached" in (blocked_limit["error"] or "").lower()

        log_test(
            "API Usage & Cost Control Guard",
            "PASS",
            time.time() - t0,
            f"Confirmed default opt-in block & daily limit ({settings.gemini_daily_call_limit}/{settings.gemini_daily_call_limit}) lockout; max_output_tokens={settings.gemini_max_output_tokens}"
        )
    except Exception as e:
        log_test("API Usage & Cost Control Guard", "FAIL", time.time() - t0, str(e))
    finally:
        if orig_usage_txt is not None:
            usage_file.write_text(orig_usage_txt, encoding="utf-8")
        elif usage_file.exists():
            usage_file.unlink()

    # 3. Styled ASS Subtitle Conversion & >60s SRT Timestamp Integrity
    t0 = time.time()
    try:
        assert format_timestamp_srt(65.5) == "00:01:05,500", "SRT >60s formatting failed!"
        assert format_timestamp_srt(3661.25) == "01:01:01,250", "SRT >1h formatting failed!"
        ass_16_9 = convert_srt_to_ass(srt_sample, preset_name="bold_yellow", is_vertical=False, overwrite=True)
        ass_9_16 = convert_srt_to_ass(srt_sample, preset_name="neon_cyan", is_vertical=True, overwrite=True)
        c16 = ass_16_9.read_text(encoding="utf-8")
        c9 = ass_9_16.read_text(encoding="utf-8")
        valid_ass = ("PlayResX: 1920" in c16 and "PlayResX: 1080" in c9 and "Style: Default" in c16)
        log_test(
            "Styled ASS Subtitles & Timestamp Sync",
            "PASS" if valid_ass else "FAIL",
            time.time() - t0,
            f"16:9 ({ass_16_9.name}), 9:16 ({ass_9_16.name}), >60s SRT formatting verified"
        )
    except Exception as e:
        log_test("Styled ASS Subtitles & Timestamp Sync", "FAIL", time.time() - t0, str(e))

    # 4. Subtitle Preview & GPU Burn-in on Real Footage
    t0 = time.time()
    try:
        prev_sub = preview_styled_subtitles(sample1, ass_16_9, height=480, overwrite=True)
        meta_prev = extract_metadata(prev_sub)
        burn_sub = burn_subtitles(sample1, ass_16_9, style_preset="bold_yellow", overwrite=True)
        meta_burn = extract_metadata(burn_sub)
        valid_burn = (
            prev_sub.exists() and meta_prev.video.height == 480 and
            burn_sub.exists() and meta_burn.video.height == 1080 and
            meta_burn.is_vertical is True and
            meta_burn.has_audio is True and
            abs(meta_burn.duration_seconds - extract_metadata(sample1).duration_seconds) < 0.2
        )
        log_test(
            "Subtitle Preview & GPU Burn-in",
            "PASS" if valid_burn else "FAIL",
            time.time() - t0,
            f"Preview: {meta_prev.resolution_str} | Burnt: {meta_burn.resolution_str} ({meta_burn.duration_seconds:.2f}s)"
        )
    except Exception as e:
        log_test("Subtitle Preview & GPU Burn-in", "FAIL", time.time() - t0, str(e))

    # 5. Visual Scene Analysis & B-Roll Suggestions on Real Footage
    t0 = time.time()
    try:
        report = analyze_video_with_gemini(sample1, overwrite=True)
        valid_rep = (
            report.report_path.exists() and
            len(report.chapters) > 0 and
            len(report.scenes) > 0 and
            all(bool(s.suggested_broll) for s in report.scenes) and
            len(report.editing_suggestions) > 0
        )
        log_test(
            "Visual Scene & B-Roll Analysis",
            "PASS" if valid_rep else "FAIL",
            time.time() - t0,
            f"Mode: {report.api_status} | Chapters: {len(report.chapters)} | Scenes: {len(report.scenes)} | Model: {report.model_used}"
        )
    except Exception as e:
        log_test("Visual Scene & B-Roll Analysis", "FAIL", time.time() - t0, str(e))

    # 6. Highlight Timeline Suggestion & Approval Gate
    t0 = time.time()
    try:
        timeline = suggest_highlights(sample1, overwrite=True)
        assert timeline.timeline_path.exists()
        assert timeline.highlights[0].status == "PENDING_APPROVAL"

        # Verify unapproved render is blocked
        blocked_unapproved = False
        try:
            render_approved_highlight(sample1, highlight_id=1, timeline_path_or_obj=timeline, approved=False)
        except PermissionError:
            blocked_unapproved = True

        assert blocked_unapproved, "Approval gate failed to block unapproved highlight render!"
        timeline = approve_highlight(timeline, highlight_id=1)
        assert timeline.highlights[0].status == "APPROVED"

        log_test(
            "Highlight Timeline & Approval Gate",
            "PASS",
            time.time() - t0,
            f"Timeline: {timeline.timeline_path.name} | Blocked unapproved: {blocked_unapproved} | Approved #1"
        )
    except Exception as e:
        log_test("Highlight Timeline & Approval Gate", "FAIL", time.time() - t0, str(e))

    # 7. Vertical 9:16 (1080x1920) Short Rendering (blur_background & smart_crop)
    t0 = time.time()
    try:
        short_blur = render_approved_highlight(
            sample1,
            highlight_id=1,
            timeline_path_or_obj=timeline,
            layout="blur_background",
            burn_subtitles=True,
            overwrite=True
        )
        meta_blur = extract_metadata(short_blur)

        short_crop = render_approved_highlight(
            sample1,
            highlight_id=1,
            timeline_path_or_obj=timeline,
            output_path=settings.clips_dir / f"{sample1.stem}_short_1_crop.mp4",
            layout="smart_crop",
            burn_subtitles=True,
            overwrite=True
        )
        meta_crop = extract_metadata(short_crop)

        # Also test merging real_sample_1 + real_sample_2 (13s) -> vertical short
        merged_real = merge_videos([sample1, sample2], reencode=True, target_resolution=(1920, 1080), target_fps=30, overwrite=True)
        tl_merged = suggest_highlights(merged_real, overwrite=True)
        short_merged = render_approved_highlight(
            merged_real,
            highlight_id=1,
            timeline_path_or_obj=tl_merged,
            approved=True,
            overwrite=True
        )
        meta_merged_short = extract_metadata(short_merged)

        valid_v = (
            meta_blur.video.width == 1080 and meta_blur.video.height == 1920 and meta_blur.has_audio and
            meta_crop.video.width == 1080 and meta_crop.video.height == 1920 and meta_crop.has_audio and
            meta_merged_short.video.width == 1080 and meta_merged_short.video.height == 1920
        )
        log_test(
            "Vertical 9:16 (1080x1920) Rendering",
            "PASS" if valid_v else "FAIL",
            time.time() - t0,
            f"Blur: {meta_blur.resolution_str} ({meta_blur.duration_seconds:.2f}s) | Crop: {meta_crop.resolution_str} | 13s Merged Short: {meta_merged_short.resolution_str} ({meta_merged_short.duration_seconds:.2f}s)"
        )
    except Exception as e:
        log_test("Vertical 9:16 (1080x1920) Rendering", "FAIL", time.time() - t0, str(e))

    # 8. Raw Footage Non-Destructive Integrity & Resource Telemetry
    t0 = time.time()
    hash1_after = get_file_sha256(sample1)
    hash2_after = get_file_sha256(sample2)
    mem_end = get_system_memory_mb()
    proc_mem = get_python_process_memory_mb()
    vram_end = get_gpu_vram_mb()
    integrity_ok = (hash1_before == hash1_after) and (hash2_before == hash2_after)
    log_test(
        "Raw Footage Integrity & Memory Telemetry",
        "PASS" if integrity_ok else "FAIL",
        time.time() - t0,
        f"SHA256 intact: {integrity_ok} | Python RSS: {proc_mem['current_rss_mb']} MB (Peak: {proc_mem['peak_rss_mb']} MB) | System RAM: {mem_end['used_mb']}/{mem_end['total_mb']} MB ({mem_end['load_pct']}%) | End VRAM: {vram_end['used_mb']}/{vram_end['total_mb']} MB"
    )

    print("=" * 72)
    passed = sum(1 for r in results if r["status"] == "PASS")
    skipped = sum(1 for r in results if r["status"] == "SKIPPED_NO_KEY")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"PHASE 9 SUMMARY: {passed} Passed, {skipped} Skipped (No API Key), {failed} Failed (out of {len(results)})")
    print("=" * 72)
    return results, failed


if __name__ == "__main__":
    _, failed_count = run_phase9_tests()
    if failed_count > 0:
        sys.exit(1)
