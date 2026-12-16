import json
import logging
import math
import re
import tempfile
import wave
from pathlib import Path
from typing import Optional, Union

import numpy as np
from pydantic import BaseModel, Field

from config.settings import get_settings
from core.creative_timeline import AudioEffectConfig, AudioTrackSpec, KeyframePoint
from core.ffmpeg_runner import FFmpegRunner
from core.metadata import extract_metadata
from core.transitions_pacing import BeatAnalysisResult, detect_music_beats

logger = logging.getLogger("SoundDesign")

AUDIO_EXTENSIONS = {".wav", ".mp3", ".aac", ".m4a", ".flac", ".ogg"}


def build_audio_effect_filter(
    audio_effects: Optional[AudioEffectConfig],
    *,
    gain: float = 1.0,
    duration_sec: float = 10.0,
    volume_keyframes: Optional[list[KeyframePoint]] = None,
) -> str:
    """
    Build deterministic FFmpeg audio filter chain supporting:
    - Noise reduction (`afftdn`) & Voice Enhancement (`highpass` + presence EQ + `acompressor`)
    - Static gain OR animated `volume` keyframe expressions (`eval=frame`)
    - Stereo balance (`stereotools=balance_out`)
    - Fade in/out (`afade`)
    """
    af = audio_effects or AudioEffectConfig()
    parts: list[str] = ["aresample=44100", "aformat=sample_rates=44100:channel_layouts=stereo"]

    if float(af.noise_reduction) > 1e-3:
        nr_db = 4.0 + min(1.0, max(0.0, float(af.noise_reduction))) * 18.0
        parts.append("highpass=f=75")
        parts.append(f"afftdn=nr={nr_db:.1f}:nf=-42")

    if af.voice_enhance:
        if float(af.noise_reduction) <= 1e-3:
            parts.append("highpass=f=85")
        parts.append("equalizer=f=3200:t=q:w=1.2:g=3.0")
        parts.append("acompressor=threshold=-18dB:ratio=3:attack=10:release=120")

    kfs = sorted(volume_keyframes or [], key=lambda p: float(p.time_sec))
    if kfs:
        # Build piecewise-linear volume expression using `t`
        def _clamp_g(v: float) -> float:
            return max(0.0, min(4.0, float(v)))

        expr = f"{_clamp_g(kfs[-1].value):.4f}"
        for i in range(len(kfs) - 2, -1, -1):
            p0, p1 = kfs[i], kfs[i + 1]
            v0, v1 = _clamp_g(p0.value), _clamp_g(p1.value)
            dt = max(1e-4, float(p1.time_sec) - float(p0.time_sec))
            dv = v1 - v0
            seg = f"{v0:.4f}" if abs(dv) <= 1e-6 else f"({v0:.4f}+({dv:.4f})*(t-{float(p0.time_sec):.4f})/{dt:.4f})"
            expr = f"if(lt(t\\,{float(p1.time_sec):.4f})\\,{seg}\\,{expr})"
        first_v = _clamp_g(kfs[0].value)
        full_expr = f"if(lt(t\\,{float(kfs[0].time_sec):.4f})\\,{first_v:.4f}\\,{expr})"
        parts.append(f"volume=volume='{full_expr}':eval=frame")
    elif abs(float(gain) - 1.0) > 1e-3:
        parts.append(f"volume={max(0.0, min(4.0, float(gain))):.3f}")

    pan = max(-1.0, min(1.0, float(af.pan)))
    if abs(pan) > 1e-3:
        parts.append(f"stereotools=balance_out={pan:.3f}")

    dur = max(0.1, float(duration_sec))
    fin = min(max(0.0, float(af.fade_in_sec)), dur * 0.45)
    fout = min(max(0.0, float(af.fade_out_sec)), dur * 0.45)
    if fin > 1e-3:
        parts.append(f"afade=t=in:st=0:d={fin:.3f}")
    if fout > 1e-3 and dur > fout:
        parts.append(f"afade=t=out:st={max(0.0, dur - fout):.3f}:d={fout:.3f}")

    return ",".join(parts)


class SfxSuggestionItem(BaseModel):
    """Suggested SFX placement tied to transitions, motion graphics, or beat drops."""
    timestamp_sec: float
    sfx_category: str          # "whoosh" | "pop" | "impact_hit" | "riser"
    reason: str
    status: str = "ASSET_MISSING"  # "MATCHED" | "ASSET_MISSING"
    matched_asset: Optional[Path] = None


class SoundDesignPlan(BaseModel):
    """Editable sound design plan pairing beat analysis and verified SFX placements."""
    source_file: Path
    duration_seconds: float
    estimated_bpm: Optional[float] = None
    target_lufs: float = -14.0
    sfx_suggestions: list[SfxSuggestionItem] = Field(default_factory=list)
    plan_path: Optional[Path] = None


class AudioMixReport(BaseModel):
    """Post-mix audio telemetry verifying loudness, peak headroom, and sync."""
    output_file: Path
    duration_seconds: float
    integrated_lufs: Optional[float] = None
    true_peak_db: Optional[float] = None
    tracks_mixed: int = 0
    clipping_prevented: bool = True


def measure_loudness(media_path: Union[str, Path]) -> dict[str, Optional[float]]:
    """Measure integrated LUFS and true-peak dBTP using FFmpeg EBU R128 `loudnorm` analyzer."""
    runner = FFmpegRunner()
    src = Path(media_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Media file not found: {src}")

    meta = extract_metadata(src)
    if not meta.has_audio:
        return {"integrated_lufs": None, "true_peak_db": None, "lra": None}

    res = runner.run_ffmpeg(
        ["-i", str(src), "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
        description=f"Measure EBU R128 loudness for {src.name}",
        show_progress=False,
    )
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", res.stderr, re.DOTALL)
    if not match:
        return {"integrated_lufs": None, "true_peak_db": None, "lra": None}
    try:
        parsed = json.loads(match.group(0))
        return {
            "integrated_lufs": float(parsed["input_i"]),
            "true_peak_db": float(parsed["input_tp"]),
            "lra": float(parsed["input_lra"]),
        }
    except Exception:
        return {"integrated_lufs": None, "true_peak_db": None, "lra": None}


def generate_open_source_sfx_pack(output_dir: Optional[Union[str, Path]] = None, overwrite: bool = False) -> dict[str, Path]:
    """
    Synthesize a lightweight, royalty-free NumPy WAV sound-effects pack
    (whoosh, pop, impact_hit, riser) into writable user-data `assets/sound_effects/`
    without modifying bundled read-only starter assets.
    """
    settings = get_settings()
    target_dir = Path(output_dir) if output_dir else (settings.writable_assets_dir / "sound_effects")
    target_dir.mkdir(parents=True, exist_ok=True)
    sr = 44100
    rng = np.random.default_rng(42)
    created: dict[str, Path] = {}

    def _write_wav(path: Path, samples: np.ndarray) -> Path:
        p = settings.get_safe_output_path(path, overwrite=overwrite)
        clipped = np.clip(samples, -0.92, 0.92)
        pcm = (clipped * 32767.0).astype(np.int16)
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm.tobytes())
        return p

    # 1. Whoosh (band-swept filtered noise envelope, 0.45s)
    t_w = np.linspace(0, 0.45, int(sr * 0.45), endpoint=False)
    noise = rng.normal(0, 0.4, len(t_w))
    win_w = np.sin(math.pi * (t_w / 0.45)) ** 1.6
    whoosh = np.convolve(noise * win_w, np.ones(18) / 18.0, mode="same")
    created["whoosh"] = _write_wav(target_dir / "sfx_whoosh.wav", whoosh * 0.85)

    # 2. Pop (crisp pitch-drop blip for lower-third/caption entry, 0.16s)
    t_p = np.linspace(0, 0.16, int(sr * 0.16), endpoint=False)
    freq_p = 880.0 * np.exp(-16.0 * t_p) + 180.0
    phase_p = 2.0 * math.pi * np.cumsum(freq_p) / sr
    pop = np.sin(phase_p) * np.exp(-26.0 * t_p) * 0.75
    created["pop"] = _write_wav(target_dir / "sfx_pop.wav", pop)

    # 3. Impact hit (sub punch + transient click for brand reveal / beat drop, 0.65s)
    t_i = np.linspace(0, 0.65, int(sr * 0.65), endpoint=False)
    freq_i = 150.0 * np.exp(-7.5 * t_i) + 42.0
    phase_i = 2.0 * math.pi * np.cumsum(freq_i) / sr
    sub = np.sin(phase_i) * np.exp(-5.0 * t_i) * 0.85
    click = rng.normal(0, 0.35, len(t_i)) * np.exp(-45.0 * t_i)
    created["impact_hit"] = _write_wav(target_dir / "sfx_impact_hit.wav", sub + click)

    # 4. Riser (upward swell leading into drop/CTA, 1.20s)
    t_r = np.linspace(0, 1.20, int(sr * 1.20), endpoint=False)
    freq_r = 140.0 * np.exp(1.8 * t_r)
    phase_r = 2.0 * math.pi * np.cumsum(freq_r) / sr
    swell = (t_r / 1.20) ** 2.0
    riser = (0.45 * np.sin(phase_r) + 0.25 * rng.normal(0, 0.3, len(t_r))) * swell
    created["riser"] = _write_wav(target_dir / "sfx_riser.wav", riser * 0.75)

    logger.info("Generated open-source SFX pack (%d files) in %s", len(created), target_dir)
    return created


def suggest_sfx_placements(
    duration_seconds: float,
    transition_timestamps: Optional[list[float]] = None,
    motion_timestamps: Optional[list[float]] = None,
    beat_info: Optional[BeatAnalysisResult] = None,
    available_sfx: Optional[list[Union[str, Path]]] = None,
    source_file: Optional[Union[str, Path]] = None,
    output_plan_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> SoundDesignPlan:
    """
    Recommend SFX placements (whoosh on cuts, pop on graphics, impact on strong beat drops)
    and match them strictly against verified real files in `assets/sound_effects/` or `available_sfx`.
    """
    settings = get_settings()
    pool: list[Path] = []
    if available_sfx:
        for p in available_sfx:
            rp = Path(p).resolve()
            if rp.exists() and rp.is_file():
                pool.append(rp)
    for sfx_dir in (settings.writable_assets_dir / "sound_effects", settings.assets_dir / "sound_effects"):
        if sfx_dir.exists():
            for p in sorted(sfx_dir.iterdir()):
                if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS and p.resolve() not in pool:
                    pool.append(p.resolve())

    def _find_asset(category: str) -> Optional[Path]:
        for p in pool:
            name = p.stem.lower()
            if category in name or (category == "impact_hit" and ("impact" in name or "hit" in name)):
                return p
        return None

    suggestions: list[SfxSuggestionItem] = []
    for t in transition_timestamps or []:
        if 0.05 < t < duration_seconds - 0.1:
            asset = _find_asset("whoosh")
            suggestions.append(
                SfxSuggestionItem(
                    timestamp_sec=round(max(0.0, t - 0.15), 2),
                    sfx_category="whoosh",
                    reason=f"Scene transition at {t:.2f}s",
                    status="MATCHED" if asset else "ASSET_MISSING",
                    matched_asset=asset,
                )
            )

    for t in motion_timestamps or []:
        if 0.0 <= t < duration_seconds - 0.1:
            asset = _find_asset("pop")
            suggestions.append(
                SfxSuggestionItem(
                    timestamp_sec=round(t, 2),
                    sfx_category="pop",
                    reason=f"Motion graphic reveal at {t:.2f}s",
                    status="MATCHED" if asset else "ASSET_MISSING",
                    matched_asset=asset,
                )
            )

    if beat_info and beat_info.beat_timestamps:
        # Place impact on first downbeat and strong mid-point downbeat
        beats = beat_info.beat_timestamps
        key_beats = [beats[0]]
        if len(beats) > 8:
            key_beats.append(beats[len(beats) // 2])
        for bt in key_beats:
            if bt < duration_seconds - 0.2:
                asset = _find_asset("impact_hit")
                suggestions.append(
                    SfxSuggestionItem(
                        timestamp_sec=round(bt, 2),
                        sfx_category="impact_hit",
                        reason=f"Key musical downbeat (~{beat_info.estimated_bpm} BPM)",
                        status="MATCHED" if asset else "ASSET_MISSING",
                        matched_asset=asset,
                    )
                )

    suggestions.sort(key=lambda s: s.timestamp_sec)
    src_p = Path(source_file).resolve() if source_file else (settings.output_dir / "timeline_audio")
    target = Path(output_plan_path) if output_plan_path else settings.projects_dir / f"{src_p.stem}_sound_plan.json"
    final_plan = settings.get_safe_output_path(target, overwrite=overwrite)

    plan = SoundDesignPlan(
        source_file=src_p,
        duration_seconds=round(duration_seconds, 2),
        estimated_bpm=beat_info.estimated_bpm if beat_info else None,
        sfx_suggestions=suggestions,
        plan_path=final_plan,
    )
    with open(final_plan, "w", encoding="utf-8") as f:
        json.dump(plan.model_dump(mode="json"), f, indent=2)
    return plan


def mix_layered_audio(
    video_path: Union[str, Path],
    audio_tracks: list[AudioTrackSpec],
    voice_volume: float = 1.0,
    duck_to_speech: bool = True,
    ducking_level: float = 0.28,
    target_lufs: float = -14.0,
    true_peak_db: float = -1.5,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
    audio_codec: str = "aac",
    audio_bitrate: str = "192k",
    sample_rate: int = 44100,
    channels: int = 2,
    loudness_normalize: bool = True,
    video_encoder_args: Optional[list[str]] = None,
    video_filter: Optional[str] = None,
    progress_callback=None,
    cancel_event=None,
) -> AudioMixReport:
    """
    Mix video audio (voice/dialogue) with layered `music`, timed `sfx`, and `voiceover`
    tracks using dynamic sidechain ducking, smooth fades, EBU R128 loudness normalization,
    and brickwall limiting to prevent clipping/distortion.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Video file not found: {src}")

    for tr in audio_tracks:
        tp = Path(tr.source_path).resolve()
        if not tp.exists() or not tp.is_file():
            raise FileNotFoundError(
                f"Audio track #{tr.id} ({tr.track_type}) missing: {tr.source_path}. Refusing substitution."
            )

    meta = extract_metadata(src)
    dur = max(0.2, meta.duration_seconds)

    if output_path is None:
        target = settings.merged_dir / f"{src.stem}_sound_master.mp4"
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)

    cmd: list[str] = ["-i", str(src)]
    fc_lines: list[str] = []
    speech_legs: list[str] = []
    music_legs: list[str] = []
    sfx_legs: list[str] = []

    sr = int(sample_rate) if int(sample_rate) in (44100, 48000, 96000) else 44100
    ch_layout = "mono" if int(channels) == 1 else "stereo"

    if meta.has_audio:
        # Subtle highpass & gain polish on primary voice/dialogue
        fc_lines.append(
            f"[0:a]aresample={sr},aformat=sample_rates={sr}:channel_layouts={ch_layout},"
            f"highpass=f=80,volume={voice_volume:.3f}[base_speech]"
        )
        speech_legs.append("[base_speech]")

    in_idx = 1
    for i, tr in enumerate(audio_tracks):
        tp = Path(tr.source_path).resolve()
        t_dur = extract_metadata(tp).duration_seconds
        start_ms = max(0, int(round(tr.start_sec * 1000)))
        avail_dur = max(0.1, dur - tr.start_sec)
        clip_dur = min(tr.duration_sec, avail_dur) if tr.duration_sec is not None else avail_dur

        if tr.track_type == "music":
            cmd.extend(["-stream_loop", "-1", "-i", str(tp)])
            f_in = min(max(tr.fade_in_sec, tr.audio_effects.fade_in_sec), clip_dur * 0.35)
            f_out = min(max(tr.fade_out_sec, tr.audio_effects.fade_out_sec), clip_dur * 0.35)
            extra_af = build_audio_effect_filter(
                AudioEffectConfig(
                    fade_in_sec=f_in,
                    fade_out_sec=f_out,
                    pan=tr.audio_effects.pan,
                    noise_reduction=tr.audio_effects.noise_reduction,
                    voice_enhance=tr.audio_effects.voice_enhance,
                ),
                gain=tr.gain,
                duration_sec=clip_dur,
                volume_keyframes=tr.keyframes.get("audio_gain"),
            )
            parts = [
                f"atrim=0:{clip_dur:.3f}",
                "asetpts=PTS-STARTPTS",
                extra_af,
            ]
            if start_ms > 0:
                parts.append(f"adelay={start_ms}:all=1")
            lbl = f"[mus_{i}]"
            fc_lines.append(f"[{in_idx}:a]{','.join(parts)}{lbl}")
            music_legs.append(lbl)
        elif tr.track_type == "voiceover":
            cmd.extend(["-i", str(tp)])
            trim_d = min(t_dur, clip_dur)
            f_in = min(max(0.08, tr.audio_effects.fade_in_sec), trim_d * 0.3)
            f_out = min(max(0.08, tr.audio_effects.fade_out_sec), trim_d * 0.3)
            extra_af = build_audio_effect_filter(
                AudioEffectConfig(
                    fade_in_sec=f_in,
                    fade_out_sec=f_out,
                    pan=tr.audio_effects.pan,
                    noise_reduction=tr.audio_effects.noise_reduction,
                    voice_enhance=True if tr.audio_effects.voice_enhance else False,
                ),
                gain=tr.gain,
                duration_sec=trim_d,
                volume_keyframes=tr.keyframes.get("audio_gain"),
            )
            parts = [
                f"atrim=0:{trim_d:.3f}",
                "asetpts=PTS-STARTPTS",
                "highpass=f=85",
                extra_af,
            ]
            if start_ms > 0:
                parts.append(f"adelay={start_ms}:all=1")
            lbl = f"[vo_{i}]"
            fc_lines.append(f"[{in_idx}:a]{','.join(parts)}{lbl}")
            speech_legs.append(lbl)
        else:  # sfx
            cmd.extend(["-i", str(tp)])
            trim_d = min(t_dur, clip_dur)
            f_in = min(max(tr.fade_in_sec, tr.audio_effects.fade_in_sec), trim_d * 0.35)
            f_out = min(max(tr.fade_out_sec, tr.audio_effects.fade_out_sec), trim_d * 0.4)
            extra_af = build_audio_effect_filter(
                AudioEffectConfig(
                    fade_in_sec=f_in,
                    fade_out_sec=f_out,
                    pan=tr.audio_effects.pan,
                    noise_reduction=tr.audio_effects.noise_reduction,
                    voice_enhance=tr.audio_effects.voice_enhance,
                ),
                gain=tr.gain,
                duration_sec=trim_d,
                volume_keyframes=tr.keyframes.get("audio_gain"),
            )
            parts = [
                f"atrim=0:{trim_d:.3f}",
                "asetpts=PTS-STARTPTS",
                extra_af,
            ]
            if start_ms > 0:
                parts.append(f"adelay={start_ms}:all=1")
            lbl = f"[sfx_{i}]"
            fc_lines.append(f"[{in_idx}:a]{','.join(parts)}{lbl}")
            sfx_legs.append(lbl)
        in_idx += 1

    # Combine speech bus
    bus_inputs: list[str] = []
    if len(speech_legs) == 1:
        fc_lines.append(f"{speech_legs[0]}asplit=2[sp_mix][sp_key]")
        bus_inputs.append("[sp_mix]")
        has_speech = True
    elif len(speech_legs) > 1:
        fc_lines.append(
            f"{''.join(speech_legs)}amix=inputs={len(speech_legs)}:duration=longest:normalize=0,asplit=2[sp_mix][sp_key]"
        )
        bus_inputs.append("[sp_mix]")
        has_speech = True
    else:
        has_speech = False

    # Combine music bus + optional sidechain ducking against speech
    if music_legs:
        if len(music_legs) == 1:
            fc_lines.append(f"{music_legs[0]}anull[mus_bus]")
        else:
            fc_lines.append(
                f"{''.join(music_legs)}amix=inputs={len(music_legs)}:duration=longest:normalize=0[mus_bus]"
            )

        if has_speech and duck_to_speech:
            ratio = max(2.0, min(12.0, round(1.0 / max(0.08, ducking_level), 1)))
            fc_lines.append(
                f"[mus_bus][sp_key]sidechaincompress=threshold=0.04:ratio={ratio:.1f}:attack=120:release=350[mus_ducked]"
            )
            bus_inputs.append("[mus_ducked]")
        else:
            bus_inputs.append("[mus_bus]")
    elif has_speech:
        # Consume unused [sp_key] sink cleanly if there is no music track to sidechain
        fc_lines.append("[sp_key]anullsink")

    bus_inputs.extend(sfx_legs)
    if not bus_inputs:
        raise ValueError("No audio tracks or source audio available to mix.")

    if len(bus_inputs) == 1:
        mix_label = bus_inputs[0]
    else:
        fc_lines.append(
            f"{''.join(bus_inputs)}amix=inputs={len(bus_inputs)}:duration=first:normalize=0[pre_master]"
        )
        mix_label = "[pre_master]"

    # EBU R128 loudness normalization (optional) + brickwall safety limiter
    tail_filters = [
        f"atrim=0:{dur:.3f}",
        "asetpts=PTS-STARTPTS",
        f"aresample={sr}",
        f"aformat=sample_rates={sr}:channel_layouts={ch_layout}",
    ]
    if loudness_normalize:
        tail_filters.append(f"loudnorm=I={target_lufs:.1f}:TP={true_peak_db:.1f}:LRA=11")
    tail_filters.append("alimiter=level_in=1:level_out=0.94:limit=0.80:attack=2:release=50")
    fc_lines.append(f"{mix_label}{','.join(tail_filters)}[aout]")

    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as sf:
        sf.write(";\n".join(fc_lines))
        script_path = Path(sf.name)

    acodec = (audio_codec or "aac").strip().lower()
    if acodec == "wav" and final_out.suffix.lower() in (".mov", ".mkv", ".wav"):
        audio_args = ["-c:a", "pcm_s16le"]
    elif acodec == "wav":
        # MP4 container requires AAC or ALAC; fallback safely to high-bitrate AAC inside MP4
        audio_args = ["-c:a", "aac", "-b:a", "320k"]
    else:
        audio_args = ["-c:a", "aac", "-b:a", audio_bitrate or "192k"]

    v_args = list(video_encoder_args) if video_encoder_args else ["-c:v", "copy"]
    vf_args = ["-vf", video_filter] if video_filter else []
    faststart_args = ["-movflags", "+faststart"] if final_out.suffix.lower() in (".mp4", ".mov", ".m4v") else []

    try:
        runner.run_ffmpeg(
            [
                "-i", str(src),
                *cmd[2:],
                "-/filter_complex", str(script_path),
                *(["-map", "0:v:0"] if final_out.suffix.lower() != ".wav" else ["-vn"]),
                "-map", "[aout]",
                *(v_args if final_out.suffix.lower() != ".wav" else []),
                *(vf_args if final_out.suffix.lower() != ".wav" else []),
                *audio_args,
                "-ar", str(sr),
                "-ac", "1" if int(channels) == 1 else "2",
                "-shortest",
                *faststart_args,
                str(final_out),
            ],
            description=f"Master {len(audio_tracks)} layered audio track(s) onto {src.name}",
            total_duration=dur,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
        )
    finally:
        if script_path.exists():
            script_path.unlink()

    loud_stats = measure_loudness(final_out)
    out_meta = extract_metadata(final_out)
    report = AudioMixReport(
        output_file=final_out,
        duration_seconds=out_meta.duration_seconds,
        integrated_lufs=loud_stats.get("integrated_lufs"),
        true_peak_db=loud_stats.get("true_peak_db"),
        tracks_mixed=len(audio_tracks),
        clipping_prevented=(
            loud_stats.get("true_peak_db") is None or float(loud_stats["true_peak_db"]) <= 0.0
        ),
    )
    logger.info(
        "Audio mastered: %s (LUFS=%s, TruePeak=%s dBTP)",
        final_out, report.integrated_lufs, report.true_peak_db,
    )
    return report
