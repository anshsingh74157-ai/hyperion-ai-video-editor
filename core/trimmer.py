from pathlib import Path
from typing import Optional, Union
from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner
from core.metadata import extract_metadata

def trim_video(
    video_path: Union[str, Path],
    start_time: float,
    end_time: Optional[float] = None,
    duration: Optional[float] = None,
    output_path: Optional[Union[str, Path]] = None,
    exact: bool = True,
    overwrite: bool = False
) -> Path:
    """
    Trim a video file from start_time to end_time (or duration).
    
    Args:
        video_path: Path to the input video.
        start_time: Start timestamp in seconds.
        end_time: End timestamp in seconds (optional).
        duration: Duration in seconds (optional, used if end_time is not provided).
        output_path: Target path for the trimmed video.
        exact: If True, uses frame-accurate re-encoding (GPU NVENC).
               If False, uses fast stream-copy (-c copy) snapping to nearest keyframe.
        overwrite: If True, allows replacing an existing output file.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()

    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    total_dur = meta.duration_seconds

    if start_time < 0 or start_time >= total_dur:
        raise ValueError(f"Invalid start_time ({start_time}s) for video of duration {total_dur:.2f}s")

    # Determine cut duration
    if end_time is not None:
        if end_time <= start_time:
            raise ValueError(f"end_time ({end_time}s) must be greater than start_time ({start_time}s)")
        clip_duration = min(end_time - start_time, total_dur - start_time)
        end_val = round(start_time + clip_duration, 2)
    elif duration is not None:
        if duration <= 0:
            raise ValueError(f"duration must be positive, got {duration}")
        clip_duration = min(duration, total_dur - start_time)
        end_val = round(start_time + clip_duration, 2)
    else:
        clip_duration = total_dur - start_time
        end_val = round(total_dur, 2)

    # Determine output path
    start_str = f"{start_time:.2f}".replace(".", "_")
    end_str = f"{end_val:.2f}".replace(".", "_")
    if output_path is None:
        target = settings.clips_dir / f"{src.stem}_trim_{start_str}s_{end_str}s{src.suffix}"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    if exact:
        # Frame-accurate re-encoding
        encoder_args = settings.get_video_encoder(prefer_nvenc=True)
        cmd = [
            "-ss", str(start_time),
            "-i", str(src),
            "-t", str(clip_duration),
            *encoder_args,
            "-c:a", "aac",
            "-b:a", "192k",
            str(final_output)
        ]
        desc = f"Exact trim {src.name} [{start_time:.2f}s -> {end_val:.2f}s]"
    else:
        # Fast stream-copy
        cmd = [
            "-ss", str(start_time),
            "-i", str(src),
            "-t", str(clip_duration),
            "-c", "copy",
            str(final_output)
        ]
        desc = f"Fast copy trim {src.name} [{start_time:.2f}s -> {end_val:.2f}s]"

    runner.run_ffmpeg(cmd, description=desc, total_duration=clip_duration)
    return final_output
