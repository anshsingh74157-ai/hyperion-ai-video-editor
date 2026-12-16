from pathlib import Path
from typing import Optional, Union
from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner
from core.metadata import extract_metadata

def extract_audio(
    video_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    audio_format: str = "wav",
    sample_rate: int = 48000,
    channels: int = 2,
    overwrite: bool = False
) -> Path:
    """
    Extract the audio track from a video file into WAV, MP3, or AAC format.
    
    Args:
        video_path: Path to the source video.
        output_path: Target path for the extracted audio.
        audio_format: Target format ('wav', 'mp3', 'aac').
        sample_rate: Target audio sample rate (Hz), e.g. 16000 for speech, 48000 for high quality.
        channels: 1 for mono, 2 for stereo.
        overwrite: If True, allows replacing an existing output file.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()

    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    if not meta.has_audio:
        raise ValueError(f"Video contains no audio stream: {src}")

    fmt = audio_format.lower().lstrip(".")
    if output_path is None:
        target = settings.audio_dir / f"{src.stem}_audio.{fmt}"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    cmd = ["-i", str(src), "-vn"]

    if fmt == "wav":
        cmd.extend(["-c:a", "pcm_s16le", "-ar", str(sample_rate), "-ac", str(channels)])
    elif fmt == "mp3":
        cmd.extend(["-c:a", "libmp3lame", "-b:a", "192k", "-ar", str(sample_rate), "-ac", str(channels)])
    elif fmt == "aac":
        cmd.extend(["-c:a", "aac", "-b:a", "192k", "-ar", str(sample_rate), "-ac", str(channels)])
    else:
        raise ValueError(f"Unsupported audio format: {fmt}. Use 'wav', 'mp3', or 'aac'.")

    cmd.append(str(final_output))

    runner.run_ffmpeg(cmd, description=f"Extract audio ({fmt.upper()}) from {src.name}")
    return final_output

def remove_audio(
    video_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False
) -> Path:
    """
    Strip all audio streams from a video without re-encoding video frames.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()

    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    if output_path is None:
        target = settings.clips_dir / f"{src.stem}_muted{src.suffix}"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    cmd = [
        "-i", str(src),
        "-an",
        "-c:v", "copy",
        str(final_output)
    ]

    runner.run_ffmpeg(cmd, description=f"Mute audio in {src.name}")
    return final_output

def replace_audio(
    video_path: Union[str, Path],
    audio_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    shortest: bool = True,
    overwrite: bool = False
) -> Path:
    """
    Replace the audio stream of a video with an external audio file.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src_v = Path(video_path).resolve()
    src_a = Path(audio_path).resolve()

    if not src_v.exists():
        raise FileNotFoundError(f"Source video not found: {src_v}")
    if not src_a.exists():
        raise FileNotFoundError(f"Audio source not found: {src_a}")

    if output_path is None:
        target = settings.merged_dir / f"{src_v.stem}_with_audio{src_v.suffix}"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    cmd = [
        "-i", str(src_v),
        "-i", str(src_a),
        "-c:v", "copy",
        "-c:a", "aac",
        "-b:a", "192k",
        "-map", "0:v:0",
        "-map", "1:a:0"
    ]
    if shortest:
        cmd.append("-shortest")

    cmd.append(str(final_output))

    runner.run_ffmpeg(cmd, description=f"Replace audio in {src_v.name} with {src_a.name}")
    return final_output
