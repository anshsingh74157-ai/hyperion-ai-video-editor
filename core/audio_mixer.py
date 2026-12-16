import logging
from pathlib import Path
from typing import Optional, Union
from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner
from core.metadata import extract_metadata

logger = logging.getLogger("AudioMixer")

def mix_background_music(
    media_path: Union[str, Path],
    music_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    music_volume: float = 0.25,
    speech_volume: float = 1.0,
    ducking: bool = True,
    ducking_threshold: float = 0.05,
    ducking_ratio: float = 8.0,
    ducking_attack_ms: int = 120,
    ducking_release_ms: int = 400,
    fade_in_sec: float = 1.0,
    fade_out_sec: float = 2.0,
    loop_music: bool = True,
    overwrite: bool = False
) -> Path:
    """
    Mix background music into video or speech audio with sidechain ducking,
    fade transitions, and anti-clipping limiter.
    
    Args:
        media_path: Source video or voice audio track (Primary content).
        music_path: Background music audio track.
        output_path: Target path for the mixed output.
        music_volume: Baseline background music volume multiplier (e.g. 0.25 = 25%).
        speech_volume: Primary voice track volume multiplier (default 1.0).
        ducking: If True, activates dynamic sidechain compression (lowers music when speaking).
        ducking_threshold: Audio amplitude threshold to trigger ducking (0.01 to 0.2).
        ducking_ratio: Compression ratio when ducking (e.g. 6 to 12).
        ducking_attack_ms: Time in milliseconds to lower music when speech begins.
        ducking_release_ms: Time in milliseconds to restore music when speech pauses.
        fade_in_sec: Music intro fade duration in seconds.
        fade_out_sec: Music outro fade duration in seconds.
        loop_music: Automatically loop music if shorter than video.
        overwrite: Allow replacing existing output file.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src_media = Path(media_path).resolve()
    src_music = Path(music_path).resolve()

    if not src_media.exists():
        raise FileNotFoundError(f"Source media not found: {src_media}")
    if not src_music.exists():
        raise FileNotFoundError(f"Music file not found: {src_music}")

    meta = extract_metadata(src_media)
    total_dur = meta.duration_seconds
    if not meta.has_audio:
        raise ValueError(f"Primary media has no audio track to mix: {src_media}")

    # Determine output path
    if output_path is None:
        if meta.has_video:
            target = settings.merged_dir / f"{src_media.stem}_with_bgm{src_media.suffix}"
        else:
            target = settings.audio_dir / f"{src_media.stem}_with_bgm.mp3"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    # Calculate fade out timestamp
    fade_out_start = max(0.0, total_dur - fade_out_sec)
    actual_fade_out = min(fade_out_sec, total_dur - fade_out_start)

    # Build filter complex
    # 1. Format and adjust speech volume
    filter_parts = [
        f"[0:a]volume={speech_volume:.2f},aformat=sample_rates=48000:channel_layouts=stereo[speech];"
    ]

    # 2. Format music with volume and fades
    music_filter = f"[1:a]volume={music_volume:.2f}"
    if fade_in_sec > 0:
        music_filter += f",afade=t=in:ss=0:d={fade_in_sec:.2f}"
    if actual_fade_out > 0:
        music_filter += f",afade=t=out:st={fade_out_start:.2f}:d={actual_fade_out:.2f}"
    music_filter += ",aformat=sample_rates=48000:channel_layouts=stereo[music_faded];"
    filter_parts.append(music_filter)

    # 3. Apply sidechain ducking or direct mix
    if ducking:
        # Music is ducked based on speech presence
        duck_filter = (
            f"[music_faded][speech]sidechaincompress="
            f"threshold={ducking_threshold:.3f}:"
            f"ratio={ducking_ratio:.1f}:"
            f"attack={ducking_attack_ms}:"
            f"release={ducking_release_ms}[ducked_music];"
        )
        filter_parts.append(duck_filter)
        mix_inputs = "[speech][ducked_music]"
    else:
        mix_inputs = "[speech][music_faded]"

    # 4. Mix tracks and apply anti-clipping brickwall limiter
    mix_filter = (
        f"{mix_inputs}amix=inputs=2:duration=first:dropout_transition=2,"
        f"alimiter=limit=-1dB:level=false:attack=5:release=50[aout]"
    )
    filter_parts.append(mix_filter)

    full_filter = "".join(filter_parts)

    cmd = ["-i", str(src_media)]
    if loop_music:
        cmd.extend(["-stream_loop", "-1"])
    cmd.extend(["-i", str(src_music)])

    cmd.extend([
        "-filter_complex", full_filter,
        "-t", f"{total_dur:.3f}"
    ])

    if meta.has_video:
        # Preserve video with lossless stream copy
        cmd.extend([
            "-map", "0:v:0",
            "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "192k"
        ])
    else:
        cmd.extend([
            "-map", "[aout]",
            "-c:a", "libmp3lame" if final_output.suffix.lower() == ".mp3" else "aac",
            "-b:a", "192k"
        ])

    cmd.append(str(final_output))

    runner.run_ffmpeg(cmd, description=f"Mix background music into {src_media.name} (ducking={ducking})", total_duration=total_dur)
    return final_output
