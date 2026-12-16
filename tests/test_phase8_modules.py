import hashlib
import sys
import time
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import get_settings
from core import (
    extract_metadata,
    transcribe_audio,
    detect_silence,
    apply_edl_cuts,
    mix_background_music,
)
from core.ffmpeg_runner import FFmpegRunner

def get_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().upper()

def run_phase8_tests():
    print("=" * 70)
    print("PHASE 8 AUTOMATED TEST SUITE: SPEECH & AUDIO INTELLIGENCE")
    print("=" * 70)

    settings = get_settings()
    sample1 = settings.input_dir / "real_sample_1.mp4"
    silence_sample = settings.base_dir / "tests" / "sample_media" / "silence_test.mp4"
    bgm_sample = settings.base_dir / "music" / "test_bgm.aac"

    assert sample1.exists(), "real_sample_1.mp4 missing in input/raw_footage"
    assert silence_sample.exists(), "silence_test.mp4 missing in tests/sample_media"
    assert bgm_sample.exists(), "test_bgm.aac missing in music/"

    hash_before = get_file_sha256(sample1)

    results = []
    def log_test(name: str, passed: bool, duration: float, info: str):
        status = "PASS" if passed else "FAIL"
        results.append({"name": name, "status": status, "duration": duration, "info": info})
        print(f"[{status}] {name} ({duration:.2f}s) - {info}")

    # 1. Automatic Speech-to-Text
    t0 = time.time()
    try:
        trans = transcribe_audio(sample1, model_size="base", device="auto", overwrite=True)
        valid_srt = trans.srt_path.exists() and trans.srt_path.stat().st_size > 0
        valid_segs = len(trans.segments) > 0
        log_test(
            "Speech-to-Text (Whisper Base)",
            valid_srt and valid_segs,
            time.time() - t0,
            f"Language: {trans.language} ({trans.language_probability*100:.1f}%), {len(trans.segments)} segments, SRT: {trans.srt_path.name}"
        )
    except Exception as e:
        log_test("Speech-to-Text (Whisper Base)", False, time.time() - t0, str(e))

    # 2. Silence Detection & EDL Export
    t0 = time.time()
    try:
        edl = detect_silence(silence_sample, noise_threshold_db=-30.0, min_silence_duration_sec=0.5, padding_sec=0.1, overwrite=True)
        valid_edl = (
            edl.edl_path.exists() and
            len(edl.silence_intervals) == 1 and
            abs(edl.silence_intervals[0].duration - 3.0) < 0.2 and
            len(edl.kept_intervals) == 2
        )
        log_test(
            "Silence Detection & Editable EDL",
            valid_edl,
            time.time() - t0,
            f"Found {len(edl.silence_intervals)} silence pauses ({edl.total_silence_duration}s), kept {len(edl.kept_intervals)} segments, EDL: {edl.edl_path.name}"
        )
    except Exception as e:
        log_test("Silence Detection & Editable EDL", False, time.time() - t0, str(e))

    # 3. EDL Jump-Cut Execution
    t0 = time.time()
    try:
        jumpcut = apply_edl_cuts(silence_sample, edl, overwrite=True)
        meta_jc = extract_metadata(jumpcut)
        valid_jc = abs(meta_jc.duration_seconds - 7.2) < 0.4 and meta_jc.has_video and meta_jc.has_audio
        log_test(
            "EDL Jump-Cut Video Rendering",
            valid_jc,
            time.time() - t0,
            f"Cut output: {jumpcut.name} ({meta_jc.duration_seconds:.2f}s, original 10.0s)"
        )
    except Exception as e:
        log_test("EDL Jump-Cut Video Rendering", False, time.time() - t0, str(e))

    # 4. Background Music Mixing & Sidechain Ducking
    t0 = time.time()
    try:
        mixed = mix_background_music(
            sample1,
            bgm_sample,
            music_volume=0.25,
            speech_volume=1.0,
            ducking=True,
            fade_in_sec=0.5,
            fade_out_sec=1.0,
            overwrite=True
        )
        meta_mixed = extract_metadata(mixed)
        meta_src = extract_metadata(sample1)
        valid_mix = (
            abs(meta_mixed.duration_seconds - meta_src.duration_seconds) < 0.2 and
            meta_mixed.has_video and meta_mixed.has_audio
        )
        log_test(
            "BGM Mixing with Sidechain Ducking",
            valid_mix,
            time.time() - t0,
            f"Mixed output: {mixed.name} ({meta_mixed.duration_seconds:.2f}s, res: {meta_mixed.resolution_str})"
        )
    except Exception as e:
        log_test("BGM Mixing with Sidechain Ducking", False, time.time() - t0, str(e))

    # 5. Non-Destructive Integrity Guard
    t0 = time.time()
    try:
        hash_after = get_file_sha256(sample1)
        assert hash_before == hash_after, "SAFETY VIOLATION: Source footage hash changed!"
        log_test(
            "Non-Destructive Integrity Guard",
            hash_before == hash_after,
            time.time() - t0,
            f"SHA256 verified unchanged: {hash_after[:16]}..."
        )
    except Exception as e:
        log_test("Non-Destructive Integrity Guard", False, time.time() - t0, str(e))

    print("=" * 70)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    print(f"PHASE 8 TEST RESULT: {passed}/{len(results)} Passed ({failed} Failed)")
    print("=" * 70)
    return results, failed

if __name__ == "__main__":
    _, failed_count = run_phase8_tests()
    if failed_count > 0:
        sys.exit(1)
