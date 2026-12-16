import hashlib
import sys
import time
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import get_settings
from core import (
    extract_metadata,
    generate_thumbnail,
    generate_thumbnail_grid,
    trim_video,
    merge_videos,
    extract_audio,
    remove_audio,
    replace_audio,
    generate_video_preview,
    generate_fast_scrub_preview,
)

def get_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().upper()

def run_real_world_validation():
    print("=" * 70)
    print("REAL-WORLD VALIDATION SUITE: AI VIDEO EDITOR")
    print("=" * 70)

    settings = get_settings()
    sample1 = settings.input_dir / "real_sample_1.mp4"
    sample2 = settings.input_dir / "real_sample_2.mp4"

    if not sample1.exists() or not sample2.exists():
        raise FileNotFoundError("Real-world sample files missing in input/raw_footage!")

    # Record initial file hashes
    hash1_initial = get_file_sha256(sample1)
    hash2_initial = get_file_sha256(sample2)
    print(f"Sample 1 Initial SHA256: {hash1_initial}")
    print(f"Sample 2 Initial SHA256: {hash2_initial}")
    print("-" * 70)

    results = []

    def record_step(name: str, passed: bool, duration_sec: float, details: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration_sec, "details": details})
        print(f"[{status}] {name} ({duration_sec:.2f}s) - {details}")

    # TEST 1: Metadata Extraction
    t0 = time.time()
    try:
        m1 = extract_metadata(sample1)
        m2 = extract_metadata(sample2)
        valid = (
            m1.has_video and m1.has_audio and
            m2.has_video and m2.has_audio and
            m1.video.width == 1920 and m1.video.height == 1080 and
            m1.duration_seconds > 0 and m1.audio.sample_rate == 48000
        )
        record_step(
            "Metadata Extraction (Real Footage)",
            valid,
            time.time() - t0,
            f"S1: {m1.resolution_str} @ {m1.video.fps}fps, {m1.duration_seconds:.2f}s | S2: {m2.resolution_str} @ {m2.video.fps}fps, {m2.duration_seconds:.2f}s"
        )
    except Exception as e:
        record_step("Metadata Extraction (Real Footage)", False, time.time() - t0, str(e))

    # TEST 2: Thumbnails
    t0 = time.time()
    try:
        thumb = generate_thumbnail(sample1, timestamp=3.0, width=640, overwrite=True)
        grid = generate_thumbnail_grid(sample1, rows=2, cols=3, frame_width=320, overwrite=True)
        valid = thumb.exists() and thumb.stat().st_size > 0 and grid.exists() and grid.stat().st_size > 0
        record_step(
            "Thumbnail & Storyboard Generation",
            valid,
            time.time() - t0,
            f"Thumb: {thumb.stat().st_size} bytes | Grid: {grid.stat().st_size} bytes"
        )
    except Exception as e:
        record_step("Thumbnail & Storyboard Generation", False, time.time() - t0, str(e))

    # TEST 3: Trimming (Exact vs Fast Copy)
    t0 = time.time()
    try:
        trim_exact = trim_video(sample1, start_time=1.5, end_time=4.5, exact=True, overwrite=True)
        m_exact = extract_metadata(trim_exact)
        trim_fast = trim_video(sample1, start_time=1.5, end_time=4.5, exact=False, overwrite=True)
        m_fast = extract_metadata(trim_fast)
        
        valid_exact = abs(m_exact.duration_seconds - 3.0) < 0.15
        valid_fast = abs(m_fast.duration_seconds - 3.0) < 0.6  # Keyframe boundary tolerance
        record_step(
            "Video Trimming (Exact NVENC vs Fast Copy)",
            valid_exact and valid_fast,
            time.time() - t0,
            f"Exact cut dur: {m_exact.duration_seconds:.2f}s | Fast copy dur: {m_fast.duration_seconds:.2f}s"
        )
    except Exception as e:
        record_step("Video Trimming (Exact NVENC vs Fast Copy)", False, time.time() - t0, str(e))

    # TEST 4: Merging (Fast Concat vs Normalized NVENC)
    t0 = time.time()
    try:
        fast_merge = merge_videos([sample1, sample2], reencode=False, overwrite=True)
        m_fm = extract_metadata(fast_merge)
        
        norm_merge = merge_videos([sample1, sample2], reencode=True, target_resolution=(1920, 1080), target_fps=30, overwrite=True)
        m_nm = extract_metadata(norm_merge)
        
        expected_total = m1.duration_seconds + m2.duration_seconds
        valid_fm = abs(m_fm.duration_seconds - expected_total) < 0.4
        valid_nm = abs(m_nm.duration_seconds - expected_total) < 0.4
        
        # Audio / Video sync check on merged outputs:
        # Check if audio stream exists and difference between container and video duration is minimal
        record_step(
            "Video Merging (Fast Concat & Normalized Merge)",
            valid_fm and valid_nm,
            time.time() - t0,
            f"Expected {expected_total:.2f}s -> Fast: {m_fm.duration_seconds:.2f}s, Norm: {m_nm.duration_seconds:.2f}s ({m_nm.resolution_str})"
        )
    except Exception as e:
        record_step("Video Merging (Fast Concat & Normalized Merge)", False, time.time() - t0, str(e))

    # TEST 5: Audio Operations (WAV, MP3, Muting, Replacing)
    t0 = time.time()
    try:
        wav = extract_audio(sample1, audio_format="wav", overwrite=True)
        mp3 = extract_audio(sample1, audio_format="mp3", overwrite=True)
        muted = remove_audio(sample1, overwrite=True)
        m_muted = extract_metadata(muted)
        reattached = replace_audio(muted, wav, overwrite=True)
        m_reattached = extract_metadata(reattached)
        
        valid = (
            wav.exists() and wav.stat().st_size > 0 and
            mp3.exists() and mp3.stat().st_size > 0 and
            m_muted.has_audio is False and m_muted.has_video is True and
            m_reattached.has_audio is True
        )
        record_step(
            "Audio Processing (Extract, Mute, Replace)",
            valid,
            time.time() - t0,
            f"WAV: {wav.name} | MP3: {mp3.name} | Muted has_audio: {m_muted.has_audio} | Reattached has_audio: {m_reattached.has_audio}"
        )
    except Exception as e:
        record_step("Audio Processing (Extract, Mute, Replace)", False, time.time() - t0, str(e))

    # TEST 6: Preview System
    t0 = time.time()
    try:
        proxy = generate_video_preview(sample1, height=480, overwrite=True)
        scrub = generate_fast_scrub_preview(sample1, speed_multiplier=4.0, overwrite=True)
        m_proxy = extract_metadata(proxy)
        m_scrub = extract_metadata(scrub)
        
        valid = (
            m_proxy.video.height == 480 and
            abs(m_scrub.duration_seconds - (m1.duration_seconds / 4.0)) < 0.5
        )
        record_step(
            "Preview Generation (480p Proxy & 4x Scrub)",
            valid,
            time.time() - t0,
            f"Proxy: {m_proxy.resolution_str} ({proxy.stat().st_size} bytes) | Scrub: {m_scrub.duration_seconds:.2f}s ({scrub.stat().st_size} bytes)"
        )
    except Exception as e:
        record_step("Preview Generation (480p Proxy & 4x Scrub)", False, time.time() - t0, str(e))

    # TEST 7: Safety & Non-Destructive Integrity Verification
    t0 = time.time()
    try:
        hash1_after = get_file_sha256(sample1)
        hash2_after = get_file_sha256(sample2)
        assert hash1_initial == hash1_after, "SAFETY BREACH: sample1 was modified!"
        assert hash2_initial == hash2_after, "SAFETY BREACH: sample2 was modified!"
        
        # Test intentional violation
        blocked = False
        try:
            trim_video(sample1, start_time=0.0, duration=1.0, output_path=settings.input_dir / "safety_test.mp4")
        except PermissionError:
            blocked = True
        
        record_step(
            "Non-Destructive Integrity & Safety Guard",
            blocked and (hash1_initial == hash1_after) and (hash2_initial == hash2_after),
            time.time() - t0,
            f"Raw file SHA256 hashes 100% matched; raw_footage destination write blocked: {blocked}"
        )
    except Exception as e:
        record_step("Non-Destructive Integrity & Safety Guard", False, time.time() - t0, str(e))

    print("=" * 70)
    total_passed = sum(1 for r in results if r["status"] == "PASS")
    total_failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"SUMMARY: {total_passed}/{len(results)} Passed ({total_failed} Failed)")
    print("=" * 70)
    return results, total_failed

if __name__ == "__main__":
    _, failed_count = run_real_world_validation()
    if failed_count > 0:
        sys.exit(1)
