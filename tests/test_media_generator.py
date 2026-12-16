import sys
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.ffmpeg_runner import FFmpegRunner
from config.settings import get_settings

def generate_test_media() -> dict[str, Path]:
    settings = get_settings()
    runner = FFmpegRunner()
    
    test_media_dir = settings.base_dir / "tests" / "sample_media"
    test_media_dir.mkdir(parents=True, exist_ok=True)
    
    clip_a = test_media_dir / "test_clip_a.mp4"
    clip_b = test_media_dir / "test_clip_b.mp4"
    
    # Choose video encoder (NVENC or libx264)
    encoder_args = settings.get_video_encoder(prefer_nvenc=True)
    print(f"Using video encoder: {encoder_args}")

    # Clip A: 5 seconds, 1080p 30fps, SMPTE color bars + sine tone 440Hz
    if not clip_a.exists():
        print(f"Generating synthetic test clip: {clip_a.name}...")
        runner.run_ffmpeg(
            [
                "-f", "lavfi", "-i", "smptebars=size=1920x1080:rate=30",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-t", "5",
                *encoder_args,
                "-c:a", "aac",
                "-b:a", "192k",
                clip_a
            ],
            description="Generate test clip A (SMPTE bars)"
        )
    
    # Clip B: 5 seconds, 1080p 30fps, testsrc pattern with built-in timecode + sine tone 880Hz
    if not clip_b.exists():
        print(f"Generating synthetic test clip: {clip_b.name}...")
        runner.run_ffmpeg(
            [
                "-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=30",
                "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000",
                "-t", "5",
                *encoder_args,
                "-c:a", "aac",
                "-b:a", "192k",
                clip_b
            ],
            description="Generate test clip B (Testsrc with timer)"
        )
        
    print(f"Synthetic test media ready in: {test_media_dir}")
    return {"clip_a": clip_a, "clip_b": clip_b}

if __name__ == "__main__":
    generate_test_media()
