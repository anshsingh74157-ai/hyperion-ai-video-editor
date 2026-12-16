import sys
from pathlib import Path

# Add project root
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
from tests.test_media_generator import generate_test_media

def run_all_tests():
    print("=" * 60)
    print("AI VIDEO EDITOR - AUTOMATED TEST SUITE")
    print("=" * 60)
    
    settings = get_settings()
    print(f"Base Directory: {settings.base_dir}")
    print(f"NVENC Hardware Acceleration: {'ENABLED' if settings.is_nvenc_available() else 'DISABLED'}")
    print("-" * 60)

    # 1. Media Generation
    print("[1/7] Ensuring synthetic test media...")
    media = generate_test_media()
    clip_a = media["clip_a"]
    clip_b = media["clip_b"]
    assert clip_a.exists() and clip_b.exists()
    print("  -> Synthetic media confirmed.")

    # 2. Metadata Extraction
    print("[2/7] Testing Metadata Extraction...")
    meta_a = extract_metadata(clip_a)
    assert meta_a.has_video and meta_a.has_audio
    assert meta_a.video.width == 1920 and meta_a.video.height == 1080
    assert abs(meta_a.duration_seconds - 5.0) < 0.2
    print(f"  -> Extracted: {meta_a.resolution_str} @ {meta_a.video.fps}fps, {meta_a.duration_seconds:.2f}s")

    # 3. Thumbnails
    print("[3/7] Testing Thumbnail & Storyboard Generation...")
    thumb = generate_thumbnail(clip_a, timestamp=2.5, width=640, overwrite=True)
    grid = generate_thumbnail_grid(clip_a, rows=2, cols=3, frame_width=320, overwrite=True)
    assert thumb.exists() and thumb.stat().st_size > 0
    assert grid.exists() and grid.stat().st_size > 0
    print(f"  -> Generated single thumb ({thumb.stat().st_size} bytes)")
    print(f"  -> Generated 3x2 storyboard grid ({grid.stat().st_size} bytes)")

    # 4. Trimming & Safety
    print("[4/7] Testing Video Trimming & Safety Checks...")
    exact_trim = trim_video(clip_a, start_time=1.0, end_time=3.5, exact=True, overwrite=True)
    meta_trim = extract_metadata(exact_trim)
    assert abs(meta_trim.duration_seconds - 2.5) < 0.2
    print(f"  -> Exact trim: {exact_trim.name} ({meta_trim.duration_seconds:.2f}s)")

    # Test safety constraint
    try:
        illegal_dest = settings.input_dir / "unsafe_test.mp4"
        trim_video(clip_a, start_time=0.0, duration=1.0, output_path=illegal_dest)
        assert False, "Safety rule failed to block write to raw footage!"
    except PermissionError:
        print("  -> Safety protection confirmed: write to raw_footage successfully blocked.")

    # 5. Merging
    print("[5/7] Testing Video Concatenation...")
    fast_merged = merge_videos([clip_a, clip_b], reencode=False, overwrite=True)
    norm_merged = merge_videos([clip_a, clip_b], reencode=True, target_resolution=(1280, 720), overwrite=True)
    meta_fm = extract_metadata(fast_merged)
    meta_nm = extract_metadata(norm_merged)
    assert abs(meta_fm.duration_seconds - 10.0) < 0.3
    assert abs(meta_nm.duration_seconds - 10.0) < 0.3
    assert meta_nm.video.width == 1280 and meta_nm.video.height == 720
    print(f"  -> Fast merge: {fast_merged.name} ({meta_fm.duration_seconds:.2f}s)")
    print(f"  -> Normalized NVENC merge: {norm_merged.name} ({meta_nm.resolution_str})")

    # 6. Audio Processing
    print("[6/7] Testing Audio Extraction & Manipulation...")
    wav_path = extract_audio(clip_a, audio_format="wav", overwrite=True)
    mp3_path = extract_audio(clip_a, audio_format="mp3", overwrite=True)
    muted_path = remove_audio(clip_a, overwrite=True)
    meta_muted = extract_metadata(muted_path)
    assert meta_muted.has_audio is False
    remixed_path = replace_audio(muted_path, wav_path, overwrite=True)
    meta_remix = extract_metadata(remixed_path)
    assert meta_remix.has_audio is True
    print(f"  -> Extracted WAV: {wav_path.name}")
    print(f"  -> Extracted MP3: {mp3_path.name}")
    print(f"  -> Stripped audio: {muted_path.name} (has_audio={meta_muted.has_audio})")
    print(f"  -> Reattached audio: {remixed_path.name} (has_audio={meta_remix.has_audio})")

    # 7. Preview Generation
    print("[7/7] Testing Preview Generation...")
    proxy_prev = generate_video_preview(clip_b, height=480, overwrite=True)
    scrub_prev = generate_fast_scrub_preview(clip_b, speed_multiplier=4.0, overwrite=True)
    meta_pp = extract_metadata(proxy_prev)
    meta_sp = extract_metadata(scrub_prev)
    assert meta_pp.video.height == 480
    assert abs(meta_sp.duration_seconds - 1.25) < 0.25
    print(f"  -> 480p proxy preview: {proxy_prev.name} ({meta_pp.resolution_str})")
    print(f"  -> 4x scrub timelapse: {scrub_prev.name} ({meta_sp.duration_seconds:.2f}s)")

    print("=" * 60)
    print("ALL TESTS PASSED SUCCESSFULLY! (100% PASS RATE)")
    print("=" * 60)

if __name__ == "__main__":
    run_all_tests()
