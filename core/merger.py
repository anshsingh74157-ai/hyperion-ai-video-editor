import logging
import tempfile
import time
from pathlib import Path
from typing import Optional, Sequence, Union
from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner, SAR_NORMALIZE_FILTER
from core.metadata import extract_metadata

logger = logging.getLogger("Merger")

def check_concat_compatibility(paths: Sequence[Path]) -> bool:
    """
    Check if video files share identical resolution, SAR, rotation, video codec,
    audio presence, and similar frame rates.
    """
    try:
        metas = [extract_metadata(p) for p in paths]
        if not all(m.has_video for m in metas):
            return False
        first = metas[0]
        for m in metas[1:]:
            if m.video.width != first.video.width or m.video.height != first.video.height:
                return False
            if m.video.sample_aspect_ratio != first.video.sample_aspect_ratio:
                return False
            if m.video.rotation != first.video.rotation:
                return False
            if m.video.codec_name != first.video.codec_name:
                return False
            if m.has_audio != first.has_audio:
                return False
            if abs(m.video.fps - first.video.fps) > 1.5:
                return False
        return True
    except Exception:
        return False

def merge_videos(
    video_paths: Sequence[Union[str, Path]],
    output_path: Optional[Union[str, Path]] = None,
    reencode: bool = False,
    target_resolution: tuple[int, int] = (1920, 1080),
    target_fps: int = 30,
    overwrite: bool = False
) -> Path:
    """
    Concatenate multiple video files in sequence.
    
    Args:
        video_paths: Ordered list of input video paths.
        output_path: Target path for the merged output.
        reencode: If False, attempts fast stream copy concat (if compatible).
                  If True, normalizes resolution, fps, and audio via filter_complex and NVENC.
        target_resolution: (width, height) to normalize clips when reencode is True.
        target_fps: Target frame rate when reencode is True.
        overwrite: If True, allows replacing an existing output file.
    """
    if len(video_paths) < 2:
        raise ValueError("At least two videos are required for merging.")

    settings = get_settings()
    runner = FFmpegRunner()
    resolved_paths = [Path(p).resolve() for p in video_paths]

    for p in resolved_paths:
        if not p.exists():
            raise FileNotFoundError(f"Input video file not found: {p}")

    # Determine output path
    if output_path is None:
        timestamp_str = int(time.time())
        target = settings.merged_dir / f"merged_{timestamp_str}.mp4"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    # Check compatibility for stream-copy concat
    if not reencode:
        if not check_concat_compatibility(resolved_paths):
            logger.info("Clips have differing video parameters (resolution, codec, or FPS). Automatically using normalized NVENC merge for seamless playback.")
            reencode = True

    if not reencode:
        # Check if stream-copy concat is viable
        # Fast concat demuxer via temporary text file
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as f:
            for p in resolved_paths:
                # Concat demuxer syntax requires forward slashes or escaped backslashes
                clean_path = str(p).replace("\\", "/")
                f.write(f"file '{clean_path}'\n")
            concat_list_path = Path(f.name)

        try:
            cmd = [
                "-f", "concat",
                "-safe", "0",
                "-i", str(concat_list_path),
                "-c", "copy",
                str(final_output)
            ]
            runner.run_ffmpeg(cmd, description=f"Fast merge {len(resolved_paths)} clips")
            return final_output
        except Exception:
            # If fast concat fails (e.g. slight codec/timebase difference), fallback to normalized reencode
            if final_output.exists():
                final_output.unlink()
            reencode = True
        finally:
            if concat_list_path.exists():
                concat_list_path.unlink()

    # Normalized filter_complex merge (handles SAR, mixed silent + audio clips, or all-silent clips)
    metas = [extract_metadata(p) for p in resolved_paths]
    any_audio = any(m.has_audio for m in metas)

    w, h = target_resolution
    cmd = []
    for p in resolved_paths:
        cmd.extend(["-i", str(p)])

    filter_complex_parts = []
    concat_inputs = []

    for idx, meta in enumerate(metas):
        # Normalize non-square SAR first, then scale with pillarbox/letterbox and force consistent fps
        v_filter = (
            f"[{idx}:v]{SAR_NORMALIZE_FILTER},"
            f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={target_fps}[v{idx}];"
        )
        filter_complex_parts.append(v_filter)

        if any_audio:
            if meta.has_audio:
                a_filter = f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{idx}];"
            else:
                # Synthesize matching silent stereo track for clips missing an audio stream
                dur = max(0.05, meta.duration_seconds)
                a_filter = (
                    f"anullsrc=channel_layout=stereo:sample_rate=48000,"
                    f"atrim=duration={dur:.3f},asetpts=PTS-STARTPTS[a{idx}];"
                )
            filter_complex_parts.append(a_filter)
            concat_inputs.append(f"[v{idx}][a{idx}]")
        else:
            concat_inputs.append(f"[v{idx}]")

    a_out_count = 1 if any_audio else 0
    out_pads = "[vout][aout]" if any_audio else "[vout]"
    concat_filter = f"{''.join(concat_inputs)}concat=n={len(resolved_paths)}:v=1:a={a_out_count}{out_pads}"
    filter_complex_parts.append(concat_filter)

    full_filter = "".join(filter_complex_parts)
    encoder_args = settings.get_video_encoder(prefer_nvenc=True)

    cmd.extend([
        "-filter_complex", full_filter,
        "-map", "[vout]",
    ])
    if any_audio:
        cmd.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"])
    cmd.extend([*encoder_args, str(final_output)])

    runner.run_ffmpeg(cmd, description=f"Normalized merge {len(resolved_paths)} clips")
    return final_output
