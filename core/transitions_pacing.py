import logging
import math
import tempfile
import wave
from pathlib import Path
from typing import Optional, Union

import numpy as np
from pydantic import BaseModel, Field

from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner, SAR_NORMALIZE_FILTER
from core.metadata import extract_metadata

logger = logging.getLogger("TransitionsPacing")

TRANSITION_MAP: dict[str, str] = {
    "crossfade": "fade",
    "dissolve": "dissolve",
    "fade_black": "fadeblack",
    "fade_white": "fadewhite",
    "slide_left": "slideleft",
    "slide_right": "slideright",
    "slide_up": "slideup",
    "slide_down": "slidedown",
    "zoom_in": "zoomin",
    "wipe_left": "wipeleft",
    "smooth_left": "smoothleft",
    "smooth_right": "smoothright",
    "radial": "radial",
}


class BeatAnalysisResult(BaseModel):
    """Detected tempo and musical beat timestamps for pacing and sound design."""
    source_file: Path
    duration_seconds: float
    estimated_bpm: float
    beat_timestamps: list[float] = Field(default_factory=list)
    onset_timestamps: list[float] = Field(default_factory=list)


def _build_atempo_chain(speed: float) -> str:
    """Build chained FFmpeg atempo filter string for arbitrary positive speed."""
    if speed <= 0:
        raise ValueError(f"Speed must be > 0, got {speed}")
    filters: list[str] = []
    remaining = float(speed)
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    if abs(remaining - 1.0) > 1e-4:
        filters.append(f"atempo={remaining:.6f}")
    return ",".join(filters) if filters else "anull"


def detect_music_beats(
    media_path: Union[str, Path],
    min_bpm: float = 70.0,
    max_bpm: float = 175.0,
    hop_ms: float = 10.0,
) -> BeatAnalysisResult:
    """
    Lightweight, offline beat & transient onset detector using FFmpeg PCM decode + NumPy
    spectral/energy flux autocorrelation.
    """
    runner = FFmpegRunner()
    src = Path(media_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Audio/video source not found: {src}")

    meta = extract_metadata(src)
    with tempfile.TemporaryDirectory(prefix="beats_") as tmp_dir:
        wav_path = Path(tmp_dir) / "mono_22k.wav"
        runner.run_ffmpeg(
            ["-i", str(src), "-vn", "-ac", "1", "-ar", "22050", "-acodec", "pcm_s16le", str(wav_path)],
            description=f"Decode audio for beat detection ({src.name})",
            show_progress=False,
        )
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    dur = len(samples) / float(sr) if len(samples) > 0 else meta.duration_seconds
    if len(samples) < sr * 0.5:
        return BeatAnalysisResult(
            source_file=src,
            duration_seconds=round(dur, 3),
            estimated_bpm=120.0,
            beat_timestamps=[0.0],
            onset_timestamps=[],
        )

    hop_samples = max(64, int(sr * (hop_ms / 1000.0)))
    win_samples = hop_samples * 2
    n_frames = max(1, (len(samples) - win_samples) // hop_samples)

    # Low-mid energy emphasizes kick/percussion beats cleanly
    energy = np.empty(n_frames, dtype=np.float32)
    for i in range(n_frames):
        s_idx = i * hop_samples
        seg = samples[s_idx : s_idx + win_samples]
        energy[i] = float(np.sqrt(np.mean(seg * seg)) + 1e-8)

    onset_env = np.maximum(0.0, np.diff(energy, prepend=energy[0]))
    if np.max(onset_env) > 0:
        onset_env = onset_env / np.max(onset_env)

    # Local peak picking for raw onset transients
    min_peak_dist = max(1, int(0.18 / (hop_ms / 1000.0)))
    thresh = max(0.18, float(np.mean(onset_env) + 0.8 * np.std(onset_env)))
    onsets: list[float] = []
    last_idx = -min_peak_dist
    for i in range(1, len(onset_env) - 1):
        if (
            onset_env[i] >= thresh
            and onset_env[i] >= onset_env[i - 1]
            and onset_env[i] >= onset_env[i + 1]
            and (i - last_idx) >= min_peak_dist
        ):
            onsets.append(round(i * (hop_ms / 1000.0), 3))
            last_idx = i

    # Estimate global tempo via normalized autocorrelation of onset envelope
    frame_rate = 1000.0 / hop_ms
    min_lag = int(round((60.0 / max_bpm) * frame_rate))
    max_lag = int(round((60.0 / min_bpm) * frame_rate))
    centered = onset_env - np.mean(onset_env)
    ac = np.correlate(centered, centered, mode="full")[len(centered) - 1 :]

    if max_lag < len(ac) and max_lag > min_lag:
        best_lag = int(min_lag + np.argmax(ac[min_lag : max_lag + 1]))
        bpm = round(60.0 * frame_rate / max(1, best_lag), 1)
    else:
        bpm = 120.0

    # Fold tempo if detected at half/double harmonic vs common commercial range [85, 165]
    while bpm < 80.0 and bpm * 2.0 <= max_bpm:
        bpm = round(bpm * 2.0, 1)
    while bpm > 165.0 and bpm / 2.0 >= min_bpm:
        bpm = round(bpm / 2.0, 1)

    beat_period = 60.0 / bpm
    first_beat = 0.0
    if onsets:
        # Align beat grid phase to strongest early onset within first beat period
        early = [t for t in onsets if t <= beat_period * 1.5]
        if early:
            best_t = max(
                early,
                key=lambda t: onset_env[min(len(onset_env) - 1, int(round(t * frame_rate)))],
            )
            first_beat = best_t % beat_period

    beats: list[float] = []
    t_cur = first_beat
    while t_cur < dur - 0.05:
        beats.append(round(t_cur, 3))
        t_cur += beat_period

    logger.info(
        "Detected ~%.1f BPM (%d beats, %d onsets) for %s (%.2fs)",
        bpm, len(beats), len(onsets), src.name, dur,
    )
    return BeatAnalysisResult(
        source_file=src,
        duration_seconds=round(dur, 3),
        estimated_bpm=bpm,
        beat_timestamps=beats,
        onset_timestamps=onsets,
    )


def _normalize_video_expr(
    target_w: int,
    target_h: int,
    fps: int,
    fit_mode: str = "crop",
) -> str:
    """Standard SAR + scale/crop/pad + constant fps + AVTB timebase filter chain."""
    if fit_mode == "pad":
        scale_part = (
            f"{SAR_NORMALIZE_FILTER},"
            f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
            f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black"
        )
    else:
        scale_part = (
            f"{SAR_NORMALIZE_FILTER},"
            f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
            f"crop={target_w}:{target_h}"
        )
    return f"{scale_part},setsar=1,fps={fps},format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS"


def apply_fade_in_out(
    video_path: Union[str, Path],
    fade_in_sec: float = 0.5,
    fade_out_sec: float = 0.5,
    color: str = "black",
    fade_audio: bool = True,
    aspect_ratio: str = "auto",
    quality: str = "1080p",
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> Path:
    """Apply smooth fade-in and fade-out to black or white with synchronized audio fades."""
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    dur = meta.duration_seconds
    eff_ratio = ("9:16" if meta.is_vertical else "16:9") if aspect_ratio == "auto" else aspect_ratio
    tw, th = settings.resolve_canvas_dimensions(eff_ratio, quality)

    fin = min(max(0.0, fade_in_sec), dur * 0.4)
    fout = min(max(0.0, fade_out_sec), dur * 0.4)
    fade_col = "white" if color.strip().lower() == "white" else "black"

    if output_path is None:
        target = settings.clips_dir / f"{src.stem}_fade_{fade_col}_{quality}.mp4"
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)

    vf_parts = [
        SAR_NORMALIZE_FILTER,
        f"scale={tw}:{th}:force_original_aspect_ratio=decrease",
        f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:{fade_col}",
        "setsar=1",
    ]
    if fin > 0:
        vf_parts.append(f"fade=t=in:st=0:d={fin:.3f}:color={fade_col}")
    if fout > 0 and dur > fout:
        vf_parts.append(f"fade=t=out:st={max(0.0, dur - fout):.3f}:d={fout:.3f}:color={fade_col}")

    cmd = ["-i", str(src), "-vf", ",".join(vf_parts), *settings.get_video_encoder(prefer_nvenc=True)]
    if meta.has_audio:
        af_parts = []
        if fade_audio and fin > 0:
            af_parts.append(f"afade=t=in:st=0:d={fin:.3f}")
        if fade_audio and fout > 0 and dur > fout:
            af_parts.append(f"afade=t=out:st={max(0.0, dur - fout):.3f}:d={fout:.3f}")
        if af_parts:
            cmd.extend(["-af", ",".join(af_parts)])
        cmd.extend(["-c:a", "aac", "-b:a", "192k"])
    else:
        cmd.append("-an")

    cmd.extend(["-movflags", "+faststart", str(final_out)])
    runner.run_ffmpeg(cmd, description=f"Apply {fade_col} fades to {src.name}", total_duration=dur)
    return final_out


def apply_speed_change(
    video_path: Union[str, Path],
    speed: float = 0.5,
    aspect_ratio: str = "auto",
    quality: str = "1080p",
    target_fps: Optional[int] = None,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> Path:
    """
    Apply smooth slow motion (<1.0x) or speed-up (>1.0x) while keeping
    video and audio durations synchronized.
    """
    if speed <= 0.1 or speed > 8.0:
        raise ValueError(f"Speed must be between 0.1 and 8.0, got {speed}")

    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    eff_ratio = ("9:16" if meta.is_vertical else "16:9") if aspect_ratio == "auto" else aspect_ratio
    tw, th = settings.resolve_canvas_dimensions(eff_ratio, quality)
    out_fps = target_fps or int(round(meta.video.fps if meta.has_video else 30)) or 30
    expected_dur = meta.duration_seconds / float(speed)

    tag = f"slow_{speed:.2f}x" if speed < 1.0 else f"fast_{speed:.2f}x"
    if output_path is None:
        target = settings.clips_dir / f"{src.stem}_{tag.replace('.', '_')}_{quality}.mp4"
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)

    pts_factor = 1.0 / float(speed)
    vf = (
        f"{SAR_NORMALIZE_FILTER},"
        f"scale={tw}:{th}:force_original_aspect_ratio=decrease,"
        f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:black,"
        f"setsar=1,setpts={pts_factor:.6f}*PTS,fps={out_fps}"
    )
    cmd = ["-i", str(src), "-vf", vf, *settings.get_video_encoder(prefer_nvenc=True)]
    if meta.has_audio:
        atempo = _build_atempo_chain(speed)
        cmd.extend(["-af", f"{atempo},asetpts=PTS-STARTPTS", "-c:a", "aac", "-b:a", "192k", "-shortest"])
    else:
        cmd.append("-an")
    cmd.extend(["-movflags", "+faststart", str(final_out)])

    runner.run_ffmpeg(cmd, description=f"Speed scale {speed:.2f}x on {src.name}", total_duration=expected_dur)
    return final_out


def apply_speed_ramp(
    video_path: Union[str, Path],
    segments: list[tuple[float, float, float]],
    aspect_ratio: str = "auto",
    quality: str = "1080p",
    fps: int = 30,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> Path:
    """
    Apply multi-segment speed ramping to a video clip:
    `segments` is a list of `(start_sec, end_sec, speed)` tuples processed and
    rejoined with synchronized video PTS and chained `atempo` audio.
    """
    if not segments:
        raise ValueError("Speed ramp requires at least one (start_sec, end_sec, speed) segment.")

    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    eff_ratio = ("9:16" if meta.is_vertical else "16:9") if aspect_ratio == "auto" else aspect_ratio
    tw, th = settings.resolve_canvas_dimensions(eff_ratio, quality)

    if output_path is None:
        target = settings.clips_dir / f"{src.stem}_speedramp_{quality}.mp4"
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)

    fc_lines: list[str] = []
    v_labels: list[str] = []
    a_labels: list[str] = []
    expected_total = 0.0

    for idx, (s_in, e_in, spd) in enumerate(segments):
        s_clamped = max(0.0, min(float(s_in), meta.duration_seconds))
        e_clamped = max(s_clamped + 0.1, min(float(e_in), meta.duration_seconds))
        if spd <= 0.1 or spd > 8.0:
            raise ValueError(f"Segment {idx} speed out of range (0.1-8.0): {spd}")
        pts_factor = 1.0 / float(spd)
        expected_total += (e_clamped - s_clamped) / float(spd)

        norm_v = (
            f"{SAR_NORMALIZE_FILTER},"
            f"scale={tw}:{th}:force_original_aspect_ratio=decrease,"
            f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
        )
        fc_lines.append(
            f"[0:v]trim=start={s_clamped:.3f}:end={e_clamped:.3f},"
            f"setpts=PTS-STARTPTS,{norm_v},setpts={pts_factor:.6f}*PTS,fps={fps},format=yuv420p[vr{idx}]"
        )
        v_labels.append(f"[vr{idx}]")

        if meta.has_audio:
            atempo = _build_atempo_chain(spd)
            fc_lines.append(
                f"[0:a]atrim=start={s_clamped:.3f}:end={e_clamped:.3f},"
                f"asetpts=PTS-STARTPTS,{atempo},aformat=sample_rates=44100:channel_layouts=stereo[ar{idx}]"
            )
            a_labels.append(f"[ar{idx}]")

    if meta.has_audio:
        pair_inputs = "".join(f"{v_labels[i]}{a_labels[i]}" for i in range(len(segments)))
        fc_lines.append(f"{pair_inputs}concat=n={len(segments)}:v=1:a=1[vout][aout]")
    else:
        fc_lines.append(f"{''.join(v_labels)}concat=n={len(segments)}:v=1:a=0[vout]")

    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as sf:
        sf.write(";\n".join(fc_lines))
        script_path = Path(sf.name)

    try:
        cmd = ["-i", str(src), "-/filter_complex", str(script_path), "-map", "[vout]"]
        if meta.has_audio:
            cmd.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.append("-an")
        cmd.extend([*settings.get_video_encoder(prefer_nvenc=True), "-movflags", "+faststart", str(final_out)])
        runner.run_ffmpeg(cmd, description=f"Apply {len(segments)}-stage speed ramp to {src.name}", total_duration=expected_total)
    finally:
        if script_path.exists():
            script_path.unlink()

    return final_out


def apply_dynamic_zoom(
    video_path: Union[str, Path],
    preset: str = "slow_push_in",
    zoom_amount: float = 1.18,
    aspect_ratio: str = "auto",
    quality: str = "1080p",
    fps: int = 30,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> Path:
    """
    Apply smooth expression-driven dynamic camera motion (push-in, pull-out, punch-in,
    or Ken Burns pan) while keeping native FPS and exact audio synchronization.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    dur = max(0.5, meta.duration_seconds)
    eff_ratio = ("9:16" if meta.is_vertical else "16:9") if aspect_ratio == "auto" else aspect_ratio
    tw, th = settings.resolve_canvas_dimensions(eff_ratio, quality)
    z_max = max(1.02, min(1.8, float(zoom_amount)))

    if output_path is None:
        target = settings.clips_dir / f"{src.stem}_zoom_{preset}_{quality}.mp4"
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)

    p = preset.lower()
    if p == "slow_pull_out":
        z_expr = f"{z_max:.4f}-({z_max - 1.0:.4f})*min(1\\,t/{dur:.3f})"
        x_expr = f"(iw-{tw})/2"
        y_expr = f"(ih-{th})/2"
    elif p == "punch_in":
        punch_dur = min(0.6, dur * 0.35)
        z_expr = f"1+({z_max - 1.0:.4f})*min(1\\,t/{punch_dur:.3f})"
        x_expr = f"(iw-{tw})/2"
        y_expr = f"(ih-{th})/2"
    elif p == "ken_burns_pan":
        z_expr = f"{z_max:.4f}"
        x_expr = f"(iw-{tw})*min(1\\,t/{dur:.3f})"
        y_expr = f"(ih-{th})/2"
    else:  # slow_push_in
        z_expr = f"1+({z_max - 1.0:.4f})*min(1\\,t/{dur:.3f})"
        x_expr = f"(iw-{tw})/2"
        y_expr = f"(ih-{th})/2"

    ar_val = f"{tw}/{th}"
    vf = (
        f"{SAR_NORMALIZE_FILTER},"
        f"crop=w='if(gt(a,{ar_val}),trunc(ih*({ar_val})/2)*2,iw)':"
        f"h='if(gt(a,{ar_val}),ih,trunc(iw/({ar_val})/2)*2)',"
        f"scale=w='max({tw},trunc(({tw}*({z_expr}))/2)*2)':"
        f"h='max({th},trunc(({th}*({z_expr}))/2)*2)':eval=frame:flags=lanczos,"
        f"crop={tw}:{th}:'{x_expr}':'{y_expr}',"
        f"setsar=1,fps={fps},format=yuv420p"
    )
    cmd = ["-i", str(src), "-vf", vf, *settings.get_video_encoder(prefer_nvenc=True)]
    if meta.has_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "192k"])
    else:
        cmd.append("-an")
    cmd.extend(["-movflags", "+faststart", str(final_out)])

    runner.run_ffmpeg(cmd, description=f"Apply dynamic zoom ({preset}) to {src.name}", total_duration=dur)
    return final_out


def transition_merge_clips(
    clip_paths: list[Union[str, Path]],
    transitions: Optional[list[tuple[str, float]]] = None,
    default_transition: str = "crossfade",
    default_duration_sec: float = 0.5,
    aspect_ratio: str = "16:9",
    quality: str = "1080p",
    fps: int = 30,
    fit_mode: str = "crop",
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> Path:
    """
    Merge multiple clips using adjustable FFmpeg `xfade` video transitions and
    synchronized `acrossfade` audio transitions, synthesizing silent audio for silent clips.
    """
    if len(clip_paths) < 2:
        raise ValueError("transition_merge_clips requires at least 2 input clips.")

    settings = get_settings()
    runner = FFmpegRunner()
    paths = [Path(p).resolve() for p in clip_paths]
    for p in paths:
        if not p.exists():
            raise FileNotFoundError(f"Clip not found: {p}")

    metas = [extract_metadata(p) for p in paths]
    tw, th = settings.resolve_canvas_dimensions(aspect_ratio, quality)

    if output_path is None:
        target = settings.merged_dir / f"transition_merge_{aspect_ratio.replace(':', 'x')}_{quality}.mp4"
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)

    any_audio = any(m.has_audio for m in metas)
    fc_lines: list[str] = []
    cmd: list[str] = []

    for idx, (p, m) in enumerate(zip(paths, metas)):
        cmd.extend(["-i", str(p)])
        v_norm = _normalize_video_expr(tw, th, fps=fps, fit_mode=fit_mode)
        fc_lines.append(f"[{idx}:v]{v_norm}[v{idx}]")
        if any_audio:
            if m.has_audio:
                fc_lines.append(
                    f"[{idx}:a]asetpts=PTS-STARTPTS,aformat=sample_rates=44100:channel_layouts=stereo[a{idx}]"
                )
            else:
                fc_lines.append(
                    f"anullsrc=channel_layout=stereo:sample_rate=44100:d={m.duration_seconds:.3f},asetpts=PTS-STARTPTS[a{idx}]"
                )

    cur_v = "[v0]"
    cur_a = "[a0]"
    cum_dur = metas[0].duration_seconds

    for idx in range(1, len(paths)):
        t_name, t_dur = (
            transitions[idx - 1]
            if (transitions and idx - 1 < len(transitions))
            else (default_transition, default_duration_sec)
        )
        xfade_name = TRANSITION_MAP.get(t_name.lower(), "fade")
        # Guarantee transition overlap never exceeds 42% of either adjacent leg
        max_safe_dur = min(cum_dur * 0.42, metas[idx].duration_seconds * 0.42)
        d_clamped = max(0.1, min(float(t_dur), max_safe_dur))
        offset = max(0.05, cum_dur - d_clamped)

        next_v = f"[vx{idx}]" if idx < len(paths) - 1 else "[vout]"
        fc_lines.append(
            f"{cur_v}[v{idx}]xfade=transition={xfade_name}:duration={d_clamped:.3f}:offset={offset:.3f}{next_v}"
        )
        cur_v = next_v

        if any_audio:
            next_a = f"[ax{idx}]" if idx < len(paths) - 1 else "[aout]"
            fc_lines.append(f"{cur_a}[a{idx}]acrossfade=d={d_clamped:.3f}:c1=tri:c2=tri{next_a}")
            cur_a = next_a

        cum_dur = cum_dur + metas[idx].duration_seconds - d_clamped

    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as sf:
        sf.write(";\n".join(fc_lines))
        script_path = Path(sf.name)

    try:
        cmd.extend(["-/filter_complex", str(script_path), "-map", "[vout]"])
        if any_audio:
            cmd.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.append("-an")
        cmd.extend([*settings.get_video_encoder(prefer_nvenc=True), "-movflags", "+faststart", str(final_out)])
        runner.run_ffmpeg(cmd, description=f"Merge {len(paths)} clips with transitions", total_duration=cum_dur)
    finally:
        if script_path.exists():
            script_path.unlink()

    logger.info("Transition merge complete: %s (expected %.2fs)", final_out, cum_dur)
    return final_out


def create_beat_synced_edit(
    clip_paths: list[Union[str, Path]],
    music_path: Union[str, Path],
    beats_per_cut: int = 4,
    max_duration_sec: float = 30.0,
    transition_type: str = "crossfade",
    transition_duration_sec: float = 0.25,
    music_volume: float = 0.75,
    aspect_ratio: str = "16:9",
    quality: str = "1080p",
    fps: int = 30,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> tuple[Path, BeatAnalysisResult]:
    """
    Analyze beat intervals in `music_path`, trim/pace `clip_paths` so every cut aligns
    directly to musical beats, transition smoothly across clips, and mux the synced music track.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    beat_info = detect_music_beats(music_path)
    beats = beat_info.beat_timestamps
    if len(beats) < 2:
        raise ValueError("Could not detect sufficient beats in music track.")

    # Pick beat boundaries spaced every `beats_per_cut` beats up to `max_duration_sec`
    step = max(1, beats_per_cut)
    grid = [beats[i] for i in range(0, len(beats), step) if beats[i] <= max_duration_sec]
    if len(grid) < 2:
        grid = [0.0, min(max_duration_sec, beat_info.duration_seconds)]

    if output_path is None:
        target = settings.merged_dir / f"beat_sync_{aspect_ratio.replace(':', 'x')}_{quality}.mp4"
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)

    paths = [Path(p).resolve() for p in clip_paths]
    metas = [extract_metadata(p) for p in paths]

    with tempfile.TemporaryDirectory(prefix="beatsync_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        cut_segments: list[Path] = []
        cut_durations: list[float] = []

        for idx in range(len(grid) - 1):
            src_idx = idx % len(paths)
            src_p = paths[src_idx]
            src_m = metas[src_idx]
            seg_len = max(0.8, grid[idx + 1] - grid[idx])
            # Pad each clip slightly so xfade overlaps land strictly on musical beats
            pad_extra = transition_duration_sec if idx < (len(grid) - 2) else 0.0
            want_dur = min(src_m.duration_seconds, seg_len + pad_extra)
            seg_out = tmp_dir / f"seg_{idx:03d}.mp4"

            runner.run_ffmpeg(
                [
                    "-ss", "0.0",
                    "-i", str(src_p),
                    "-t", f"{want_dur:.3f}",
                    "-vf", f"{SAR_NORMALIZE_FILTER},fps={fps}",
                    *settings.get_video_encoder(prefer_nvenc=True),
                    *(["-c:a", "aac", "-b:a", "192k"] if src_m.has_audio else ["-an"]),
                    str(seg_out),
                ],
                description=f"Trim beat-sync leg {idx + 1}/{len(grid) - 1}",
                show_progress=False,
            )
            cut_segments.append(seg_out)
            cut_durations.append(want_dur)

        if len(cut_segments) == 1:
            assembled = cut_segments[0]
        else:
            assembled = transition_merge_clips(
                cut_segments,
                default_transition=transition_type,
                default_duration_sec=transition_duration_sec,
                aspect_ratio=aspect_ratio,
                quality=quality,
                fps=fps,
                output_path=tmp_dir / "assembled_visuals.mp4",
                overwrite=True,
            )

        asm_meta = extract_metadata(assembled)
        fade_out_d = min(1.0, asm_meta.duration_seconds * 0.2)
        fade_start = max(0.0, asm_meta.duration_seconds - fade_out_d)
        runner.run_ffmpeg(
            [
                "-i", str(assembled),
                "-stream_loop", "-1",
                "-i", str(Path(music_path).resolve()),
                "-t", f"{asm_meta.duration_seconds:.3f}",
                "-filter_complex",
                f"[1:a]volume={music_volume:.3f},afade=t=in:st=0:d=0.25,afade=t=out:st={fade_start:.3f}:d={fade_out_d:.3f}[music]",
                "-map", "0:v:0",
                "-map", "[music]",
                "-c:v", "copy",
                "-c:a", "aac",
                "-b:a", "192k",
                "-shortest",
                "-movflags", "+faststart",
                str(final_out),
            ],
            description=f"Mux beat-synced music onto {final_out.name}",
            total_duration=asm_meta.duration_seconds,
        )

    return final_out, beat_info
