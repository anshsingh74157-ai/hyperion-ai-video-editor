import logging
import tempfile
from pathlib import Path
from typing import Optional, Union

from config.settings import get_settings
from core.color_enhancement import enhance_video
from core.compositor import apply_overlays
from core.creative_timeline import (
    ColorGradeConfig,
    CreativeProject,
    load_creative_timeline,
    save_creative_timeline,
)
from core.ffmpeg_runner import FFmpegCanceledError, FFmpegRunner, SAR_NORMALIZE_FILTER
from core.keyframes import (
    apply_clip_inspector_effects,
    has_active_audio_effects,
    has_active_effect_stack,
    has_active_keyframes,
    has_active_transform,
)
from core.metadata import extract_metadata
from core.motion_graphics import apply_animated_captions, apply_motion_graphics
from core.sound_design import mix_layered_audio
from core.transitions_pacing import (
    apply_dynamic_zoom,
    apply_speed_change,
    apply_speed_ramp,
    transition_merge_clips,
)
from core.trimmer import trim_video

logger = logging.getLogger("CreativeEngine")


def _has_active_grade(cfg: ColorGradeConfig) -> bool:
    return any([
        bool(cfg.preset),
        abs(getattr(cfg, "exposure", 0.0)) > 1e-4,
        abs(cfg.brightness) > 1e-4,
        abs(cfg.contrast - 1.0) > 1e-4,
        abs(cfg.saturation - 1.0) > 1e-4,
        abs(cfg.gamma - 1.0) > 1e-4,
        abs(cfg.temperature) > 1e-4,
        abs(cfg.tint) > 1e-4,
        abs(getattr(cfg, "highlights", 0.0)) > 1e-4,
        abs(getattr(cfg, "shadows", 0.0)) > 1e-4,
        cfg.lut_path is not None,
        cfg.sharpen > 0.0,
        cfg.denoise > 0.0,
        cfg.stabilize,
    ])


def render_creative_project(
    project_or_path: Union[str, Path, CreativeProject],
    aspect_ratio: Optional[str] = None,
    quality: Optional[str] = None,
    approved: bool = False,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
    custom_width: Optional[int] = None,
    custom_height: Optional[int] = None,
    fps_override: Optional[float] = None,
    video_codec: str = "h264",
    prefer_nvenc: bool = True,
    encoder_preset: Optional[str] = None,
    cq: Optional[int] = None,
    video_bitrate_kbps: Optional[int] = None,
    audio_codec: str = "aac",
    audio_bitrate: str = "192k",
    sample_rate: int = 44100,
    channels: int = 2,
    loudness_normalize: Optional[bool] = None,
    progress_callback=None,
    cancel_event=None,
) -> Path:
    """
    Execute the complete unified Phase 11 creative pipeline (11A Motion Graphics,
    11B Transitions & Pacing, 11C Compositing, 11D Color Enhancement, 11E Sound Design)
    from a non-destructive `CreativeProject` JSON timeline.

    - Preview exports (`quality="preview"`) run freely while `PENDING_APPROVAL`.
    - Final exports (`quality="720p"`, `"1080p"`, `"4k"`, or custom) require
      `approval_status == "APPROVED"` or `approved=True`.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    project = (
        project_or_path
        if isinstance(project_or_path, CreativeProject)
        else load_creative_timeline(project_or_path)
    )
    if not project.clips:
        raise ValueError(f"CreativeProject '{project.project_name}' has no clips on its timeline.")

    def _check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise FFmpegCanceledError("Render canceled by user.")

    def _emit_progress(pct: float, stage: str):
        if progress_callback is not None:
            try:
                progress_callback(max(0.0, min(100.0, float(pct))), stage)
            except Exception:
                pass

    eff_ratio = aspect_ratio or project.aspect_ratio
    eff_quality = (quality or project.quality).lower()

    if custom_width and custom_height:
        tw = int(custom_width) - (int(custom_width) % 2)
        th = int(custom_height) - (int(custom_height) % 2)
        stage_ratio = "9:16" if th > tw else "16:9"
        long_edge = max(tw, th)
        if long_edge >= 2560:
            stage_quality = "4k"
        elif long_edge >= 1600:
            stage_quality = "1080p"
        elif long_edge >= 1000:
            stage_quality = "720p"
        else:
            stage_quality = "preview"
        is_final_render = True
    else:
        stage_ratio = eff_ratio if eff_ratio in ("16:9", "9:16") else ("9:16" if eff_ratio.startswith("9:") else "16:9")
        stage_quality = eff_quality if eff_quality in ("preview", "480p", "720p", "1080p", "4k") else "1080p"
        tw, th = settings.resolve_canvas_dimensions(stage_ratio, stage_quality)
        is_final_render = eff_quality in ("720p", "1080p", "4k", "custom")

    if is_final_render and not approved and project.approval_status != "APPROVED":
        raise PermissionError(
            f"Approval required before final {eff_quality} export of '{project.project_name}'. "
            f"Generate previews first and approve the timeline before final rendering."
        )

    eff_fps_val = float(fps_override) if (fps_override and fps_override > 0) else float(project.fps)
    fps = max(1, int(round(eff_fps_val)))

    if output_path is None:
        ext = ".mov" if audio_codec.strip().lower() == "wav" else ".mp4"
        tag = f"{project.project_name}_{tw}x{th}_{eff_quality}{ext}" if custom_width else f"{project.project_name}_{stage_ratio.replace(':', 'x')}_{eff_quality}{ext}"
        target_dir = settings.previews_dir if eff_quality == "preview" else settings.exports_dir
        target = target_dir / tag
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)
    partial_out = final_out.with_name(f"{final_out.stem}.partial{final_out.suffix}")
    if partial_out.exists():
        partial_out.unlink()

    try:
        with tempfile.TemporaryDirectory(prefix="creative_render_") as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            prepared_clips: list[Path] = []
            n_clips = max(1, len(project.clips))

            # Stage 1: Prepare individual timeline clips (trim -> speed -> zoom -> per-clip grade)
            for idx, clip in enumerate(project.clips):
                _check_cancel()
                _emit_progress(5.0 + (20.0 * idx / n_clips), f"Preparing clip {idx + 1}/{n_clips}")
                src_p = Path(clip.source_path).resolve()
                if not src_p.exists():
                    raise FileNotFoundError(f"Timeline clip #{clip.id} source not found: {clip.source_path}")

                cur = src_p
                clip_meta = extract_metadata(cur)
                trim_end = clip.end_in if clip.end_in is not None else clip_meta.duration_seconds
                if clip.start_in > 0.01 or trim_end < clip_meta.duration_seconds - 0.05:
                    cur = trim_video(
                        cur,
                        start_time=clip.start_in,
                        end_time=trim_end,
                        output_path=tmp_dir / f"c{idx}_trim.mp4",
                        exact=True,
                        overwrite=True,
                    )

                if clip.speed_ramp and isinstance(clip.speed_ramp, dict) and clip.speed_ramp.get("segments"):
                    cur = apply_speed_ramp(
                        cur,
                        segments=clip.speed_ramp["segments"],
                        aspect_ratio=stage_ratio,
                        quality=stage_quality,
                        fps=fps,
                        output_path=tmp_dir / f"c{idx}_ramp.mp4",
                        overwrite=True,
                    )
                elif abs(clip.speed - 1.0) > 0.02:
                    cur = apply_speed_change(
                        cur,
                        speed=clip.speed,
                        aspect_ratio=stage_ratio,
                        quality=stage_quality,
                        target_fps=fps,
                        output_path=tmp_dir / f"c{idx}_spd.mp4",
                        overwrite=True,
                    )

                if clip.zoom_preset:
                    cur = apply_dynamic_zoom(
                        cur,
                        preset=clip.zoom_preset,
                        zoom_amount=clip.zoom_amount,
                        aspect_ratio=stage_ratio,
                        quality=stage_quality,
                        fps=fps,
                        output_path=tmp_dir / f"c{idx}_zoom.mp4",
                        overwrite=True,
                    )

                if (
                    _has_active_grade(clip.color_grade)
                    or has_active_transform(clip.transform)
                    or has_active_effect_stack(clip.effect_stack)
                    or has_active_keyframes(clip.keyframes)
                    or has_active_audio_effects(clip.audio_effects)
                    or abs(float(clip.audio_gain) - 1.0) > 1e-3
                ):
                    cur = apply_clip_inspector_effects(
                        cur,
                        clip=clip,
                        aspect_ratio=stage_ratio,
                        quality=stage_quality,
                        fps=fps,
                        output_path=tmp_dir / f"c{idx}_insp.mp4",
                        overwrite=True,
                    )

                prepared_clips.append(cur)

            # Stage 2: Assemble timeline clips with Phase 11B transitions
            _check_cancel()
            _emit_progress(30.0, "Assembling timeline & transitions")
            if len(prepared_clips) >= 2:
                trans_map = {t.between_clip_index: (t.transition_type, t.duration_sec) for t in project.transitions}
                trans_list = [trans_map.get(i, ("crossfade", 0.4)) for i in range(len(prepared_clips) - 1)]
                cur_video = transition_merge_clips(
                    prepared_clips,
                    transitions=trans_list,
                    aspect_ratio=stage_ratio,
                    quality=stage_quality,
                    fps=fps,
                    output_path=tmp_dir / "stage2_merged.mp4",
                    overwrite=True,
                )
            else:
                cur_video = prepared_clips[0]
                single_meta = extract_metadata(cur_video)
                if (single_meta.video.width, single_meta.video.height) != (tw, th):
                    norm_p = tmp_dir / "stage2_norm.mp4"
                    runner.run_ffmpeg(
                        [
                            "-i", str(cur_video),
                            "-vf", f"{SAR_NORMALIZE_FILTER},scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th},setsar=1,fps={fps},format=yuv420p",
                            *settings.get_video_encoder(prefer_nvenc=prefer_nvenc),
                            *(["-c:a", "aac", "-b:a", "192k"] if single_meta.has_audio else ["-an"]),
                            str(norm_p),
                        ],
                        description="Normalize single-clip creative timeline canvas",
                        total_duration=single_meta.duration_seconds,
                        cancel_event=cancel_event,
                    )
                    cur_video = norm_p

            # Global timeline color grade (Phase 11D)
            _check_cancel()
            _emit_progress(50.0, "Applying color grade & composites")
            if _has_active_grade(project.global_color_grade):
                cur_video = enhance_video(
                    cur_video,
                    config=project.global_color_grade,
                    aspect_ratio=stage_ratio,
                    quality=stage_quality,
                    output_path=tmp_dir / "stage2_graded.mp4",
                    overwrite=True,
                )

            # Stage 3: Smart Compositing overlays (Phase 11C)
            if project.overlays:
                _check_cancel()
                cur_video = apply_overlays(
                    cur_video,
                    overlays=project.overlays,
                    aspect_ratio=stage_ratio,
                    quality=stage_quality,
                    fps=fps,
                    output_path=tmp_dir / "stage3_comp.mp4",
                    overwrite=True,
                )

            # Stage 4: Motion Graphics & Animated Captions (Phase 11A)
            _check_cancel()
            _emit_progress(65.0, "Rendering graphics & subtitles")
            if project.motion_graphics:
                cur_video = apply_motion_graphics(
                    cur_video,
                    elements=project.motion_graphics,
                    aspect_ratio=stage_ratio,
                    quality=stage_quality,
                    output_path=tmp_dir / "stage4_mg.mp4",
                    overwrite=True,
                )

            if project.subtitle_srt and Path(project.subtitle_srt).exists():
                occupied = [
                    (mg.start_sec, mg.start_sec + mg.duration_sec, mg.position)
                    for mg in project.motion_graphics
                ] + [
                    (ov.start_sec, ov.start_sec + (ov.duration_sec or 4.0), ov.position)
                    for ov in project.overlays
                ]
                cur_video = apply_animated_captions(
                    cur_video,
                    srt_path=project.subtitle_srt,
                    aspect_ratio=stage_ratio,
                    quality=stage_quality,
                    output_path=tmp_dir / "stage4_caps.mp4",
                    overwrite=True,
                    style_config=project.subtitle_style,
                    occupied_regions=occupied,
                )

            # Stage 5: Final mastering, audio mix, target encoding & atomic write
            _check_cancel()
            _emit_progress(80.0, "Mastering audio & encoding final stream")
            cur_meta = extract_metadata(cur_video)
            need_video_reencode = (
                video_codec.strip().lower() in ("h265", "hevc")
                or (cur_meta.video.width, cur_meta.video.height) != (tw, th)
                or encoder_preset is not None
                or cq is not None
                or video_bitrate_kbps is not None
                or not prefer_nvenc
                or abs(float(cur_meta.video.fps) - float(fps)) > 0.5
            )
            vf_final = None
            if (cur_meta.video.width, cur_meta.video.height) != (tw, th) or abs(float(cur_meta.video.fps) - float(fps)) > 0.5:
                vf_final = f"{SAR_NORMALIZE_FILTER},scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th},setsar=1,fps={fps},format=yuv420p"

            v_enc_args = (
                settings.get_video_encoder_args(
                    codec=video_codec,
                    prefer_nvenc=prefer_nvenc,
                    preset=encoder_preset,
                    cq=cq,
                    bitrate_kbps=video_bitrate_kbps,
                )
                if need_video_reencode
                else ["-c:v", "copy"]
            )
            want_norm = (
                bool(loudness_normalize)
                if loudness_normalize is not None
                else all(getattr(c.audio_effects, "loudness_normalize", True) for c in project.clips)
            )
            sr = int(sample_rate) if int(sample_rate) in (44100, 48000, 96000) else 44100
            ch = 1 if int(channels) == 1 else 2

            def _stage5_progress(pct: float, _msg: str = ""):
                _emit_progress(80.0 + (pct * 0.19), "Encoding final export")

            if project.audio_tracks:
                mix_layered_audio(
                    cur_video,
                    audio_tracks=project.audio_tracks,
                    target_lufs=project.target_lufs,
                    output_path=partial_out,
                    overwrite=True,
                    audio_codec=audio_codec,
                    audio_bitrate=audio_bitrate,
                    sample_rate=sr,
                    channels=ch,
                    loudness_normalize=want_norm,
                    video_encoder_args=v_enc_args,
                    video_filter=vf_final,
                    progress_callback=_stage5_progress,
                    cancel_event=cancel_event,
                )
            else:
                cmd = ["-i", str(cur_video), *v_enc_args]
                if vf_final:
                    cmd.extend(["-vf", vf_final])
                if cur_meta.has_audio:
                    acodec = (audio_codec or "aac").strip().lower()
                    if acodec == "wav" and partial_out.suffix.lower() in (".mov", ".mkv", ".wav"):
                        a_args = ["-c:a", "pcm_s16le"]
                    elif acodec == "wav":
                        a_args = ["-c:a", "aac", "-b:a", "320k"]
                    else:
                        a_args = ["-c:a", "aac", "-b:a", audio_bitrate or "192k"]

                    af_parts = [f"aresample={sr}", f"aformat=sample_rates={sr}:channel_layouts={'mono' if ch == 1 else 'stereo'}"]
                    if want_norm:
                        af_parts.append(f"loudnorm=I={project.target_lufs:.1f}:TP=-1.5:LRA=11")
                    cmd.extend(["-af", ",".join(af_parts), *a_args, "-ar", str(sr), "-ac", str(ch)])
                else:
                    cmd.append("-an")
                if partial_out.suffix.lower() in (".mp4", ".mov", ".m4v"):
                    cmd.extend(["-movflags", "+faststart"])
                cmd.append(str(partial_out))
                runner.run_ffmpeg(
                    cmd,
                    description=f"Finalize creative output {final_out.name}",
                    total_duration=cur_meta.duration_seconds,
                    progress_callback=_stage5_progress,
                    cancel_event=cancel_event,
                )

        if not partial_out.exists():
            raise RuntimeError(f"Expected rendered file missing: {partial_out}")
        partial_out.replace(final_out)
        _emit_progress(100.0, "Render complete")
    finally:
        if partial_out.exists():
            try:
                partial_out.unlink()
            except Exception:
                pass

    if is_final_render and project.approval_status == "APPROVED" and project.timeline_path:
        project.approval_status = "RENDERED"
        save_creative_timeline(project, path=project.timeline_path, overwrite=True)

    logger.info("Rendered CreativeProject '%s' (%s, %s) -> %s", project.project_name, eff_ratio, eff_quality, final_out)
    return final_out
