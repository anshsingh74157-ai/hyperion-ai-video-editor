import threading
from pathlib import Path
from typing import Callable, Optional, Union
from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner, SAR_NORMALIZE_FILTER
from core.metadata import extract_metadata

def generate_video_preview(
    video_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    height: int = 480,
    fps: int = 30,
    bitrate: str = "1M",
    overwrite: bool = False,
    progress_callback: Optional[Callable[[float], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    show_progress: bool = True,
) -> Path:
    """
    Generate a lightweight, low-resolution proxy video for fast iteration and smooth playback.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()

    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    if not meta.has_video:
        raise ValueError(f"File contains no video stream: {src}")

    if output_path is None:
        target = settings.previews_dir / f"{src.stem}_preview_{height}p{src.suffix}"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    # Fast video filter: normalize SAR, scale to requested height maintaining aspect ratio, fix fps
    vf = f"{SAR_NORMALIZE_FILTER},scale=-2:{height},fps={fps}"

    # Use fast NVENC preset (p2 = fast) or ultrafast CPU
    if settings.is_nvenc_available():
        vcodec = ["-c:v", "h264_nvenc", "-preset", "p2", "-b:v", bitrate]
    else:
        vcodec = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28"]

    cmd = [
        "-i", str(src),
        "-vf", vf,
        *vcodec,
        "-c:a", "aac",
        "-b:a", "128k",
        str(final_output)
    ]

    runner.run_ffmpeg(
        cmd,
        description=f"Generate {height}p preview for {src.name}",
        total_duration=meta.duration_seconds,
        show_progress=show_progress,
        progress_callback=progress_callback,
        cancel_event=cancel_event,
    )
    return final_output

def generate_fast_scrub_preview(
    video_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    speed_multiplier: float = 4.0,
    height: int = 360,
    overwrite: bool = False
) -> Path:
    """
    Generate an accelerated timelapse proxy (e.g. 4x speed) for rapid skimming of raw footage.
    """
    if speed_multiplier <= 1.0:
        raise ValueError("Speed multiplier must be greater than 1.0")

    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()

    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    if not meta.has_video:
        raise ValueError(f"File contains no video stream: {src}")

    if output_path is None:
        speed_int = int(speed_multiplier)
        target = settings.previews_dir / f"{src.stem}_scrub_{speed_int}x{src.suffix}"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    # Accelerated video: normalize SAR, setpts=PTS/multiplier
    inv_speed = 1.0 / speed_multiplier
    vf = f"setpts={inv_speed:.4f}*PTS,{SAR_NORMALIZE_FILTER},scale=-2:{height},fps=30"

    # Audio atempo filter (or muted if accelerated video is just visual)
    # Fast proxy scrubbing is most reliable with muted visual skimming
    cmd = [
        "-i", str(src),
        "-vf", vf,
        "-an",  # Scrub preview is purely visual
        "-c:v", "h264_nvenc" if settings.is_nvenc_available() else "libx264",
        "-preset", "p2" if settings.is_nvenc_available() else "ultrafast",
        "-b:v", "800k",
        str(final_output)
    ]

    runner.run_ffmpeg(cmd, description=f"Generate {speed_multiplier}x scrub preview for {src.name}")
    return final_output
