import logging
from pathlib import Path
from typing import Optional, Union

from config.settings import get_settings
from core.color_enhancement import COLOR_PRESETS, resolve_grade_config
from core.creative_director import CreativeDirectorPlan, EditingConcept
from core.creative_timeline import (
    AudioTrackSpec,
    CreativeProject,
    MotionGraphicSpec,
    OverlaySpec,
    TimelineClip,
    TransitionSpec,
    save_creative_timeline,
)
from core.footage_analyzer import FootageUnderstandingReport
from core.media_ingestion import AUDIO_EXTENSIONS, IMAGE_EXTENSIONS, ProjectManifest
from core.sound_design import AUDIO_EXTENSIONS as SOUND_EXTS
from core.sound_design import suggest_sfx_placements
from core.subtitle_styler import parse_srt_file
from core.transcriber import SubtitleSegment, format_timestamp_srt
from core.transitions_pacing import detect_music_beats

logger = logging.getLogger("AutonomousEditor")


def _find_matching_srt(video_path: Path) -> Optional[Path]:
    settings = get_settings()
    cand = settings.subtitles_dir / f"{video_path.stem}.srt"
    return cand if cand.exists() else None


def _build_timeline_mapped_srt(
    clips: list[TimelineClip],
    transitions: list[TransitionSpec],
    output_srt_path: Path,
) -> Optional[Path]:
    """
    Project source Whisper SRT segments from each cut's [start_in, end_in] window
    onto exact edited output timeline timestamps (accounting for clip speed and xfade overlaps).
    """
    mapped: list[SubtitleSegment] = []
    cur_offset = 0.0
    trans_map = {t.between_clip_index: t.duration_sec for t in transitions}

    for idx, clip in enumerate(clips):
        src_p = Path(clip.source_path).resolve()
        raw_dur = max(0.2, (clip.end_in or 0.0) - clip.start_in)
        play_dur = raw_dur / max(0.1, clip.speed)
        srt_p = _find_matching_srt(src_p)
        if srt_p:
            try:
                parsed = parse_srt_file(srt_p)
                for psub in parsed:
                    # Overlap check inside [start_in, end_in]
                    ov_start = max(clip.start_in, psub.start_sec)
                    ov_end = min(clip.end_in or psub.end_sec, psub.end_sec)
                    if ov_end - ov_start >= 0.35:
                        out_s = cur_offset + (ov_start - clip.start_in) / max(0.1, clip.speed)
                        out_e = cur_offset + (ov_end - clip.start_in) / max(0.1, clip.speed)
                        mapped.append(
                            SubtitleSegment(
                                id=len(mapped) + 1,
                                start=round(out_s, 3),
                                end=round(out_e, 3),
                                text=psub.text.strip(),
                            )
                        )
            except Exception:
                pass
        overlap = trans_map.get(idx, 0.0) if idx < len(clips) - 1 else 0.0
        cur_offset += max(0.2, play_dur - overlap)

    if not mapped:
        return None

    output_srt_path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for i, seg in enumerate(mapped, start=1):
        lines.append(str(i))
        lines.append(f"{format_timestamp_srt(seg.start)} --> {format_timestamp_srt(seg.end)}")
        lines.append(seg.text)
        lines.append("")
    output_srt_path.write_text("\n".join(lines), encoding="utf-8")
    return output_srt_path


def _collect_verified_sfx(manifest: Optional[ProjectManifest]) -> list[Path]:
    settings = get_settings()
    pool: list[Path] = []
    if manifest:
        for asset in manifest.assets:
            if asset.media_type == "audio" and asset.usable and asset.category == "sound_effect":
                p = Path(asset.file_path).resolve()
                if p.exists():
                    pool.append(p)
    for sfx_dir in (settings.writable_assets_dir / "sound_effects", settings.assets_dir / "sound_effects"):
        if sfx_dir.exists():
            for p in sorted(sfx_dir.iterdir()):
                if p.is_file() and p.suffix.lower() in SOUND_EXTS and p.resolve() not in pool:
                    pool.append(p.resolve())
    return pool


def build_autonomous_timeline(
    director_plan: CreativeDirectorPlan,
    understanding: FootageUnderstandingReport,
    manifest: Optional[ProjectManifest] = None,
    concept_id: Optional[str] = None,
    aspect_ratio: Optional[str] = None,
    quality: str = "1080p",
    include_subtitles: bool = True,
    output_timeline_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> CreativeProject:
    """
    Assemble a complete, non-destructive, editable `CreativeProject` JSON timeline
    from the AI Creative Director's chosen concept using verified footage, music,
    SFX, typography, transitions, color grading, and beat synchronization.
    """
    settings = get_settings()
    chosen_id = concept_id or director_plan.recommended_concept_id
    concept: EditingConcept = next(
        (c for c in director_plan.concepts if c.concept_id.upper() == chosen_id.upper()),
        director_plan.concepts[0],
    )

    if not concept.clip_ordering:
        raise ValueError(f"Concept '{concept.concept_id}' contains no clip beats.")

    eff_ratio = aspect_ratio or director_plan.brief.preferred_aspect_ratio
    safe_proj = "".join(
        c if c.isalnum() or c in "-_" else "_" for c in director_plan.project_name
    ).strip("_") or "project"

    # 1. Verify music path & compute beat grid if available
    mus_str = concept.music_strategy.get("music_path")
    music_path: Optional[Path] = Path(mus_str).resolve() if mus_str and Path(mus_str).exists() else None
    beat_info = detect_music_beats(music_path) if music_path else None
    beat_period = (60.0 / beat_info.estimated_bpm) if (beat_info and beat_info.estimated_bpm > 0) else 0.5

    # 2. Build trimmed, beat-quantized TimelineClip entries (100% real verified files)
    trans_types = concept.transition_strategy.get("types") or ["crossfade"]
    trans_dur = float(concept.transition_strategy.get("duration_sec", 0.4))

    clips: list[TimelineClip] = []
    for idx, beat in enumerate(concept.clip_ordering):
        src_p = Path(beat.source_file).resolve()
        if not src_p.exists():
            raise FileNotFoundError(f"Selected footage missing on disk: {src_p}")

        # Snap played duration closely to nearest multiple of beat_period when beat-synced
        raw_play_dur = max(1.5, beat.duration_sec)
        if beat_info and concept.transition_strategy.get("beat_synced", True):
            beats_count = max(3, int(round(raw_play_dur / beat_period)))
            snapped_play = round(beats_count * beat_period, 2)
        else:
            snapped_play = raw_play_dur

        clip_meta = next((c for c in understanding.clips if Path(c.file_path).resolve() == src_p), None)
        max_avail = clip_meta.duration_seconds if clip_meta else beat.end_sec
        needed_raw = snapped_play * beat.speed
        end_in = round(min(max_avail, beat.start_sec + needed_raw), 2)
        start_in = round(max(0.0, min(beat.start_sec, end_in - 1.0)), 2)

        clips.append(
            TimelineClip(
                id=idx + 1,
                source_path=src_p,
                label=f"{beat.story_role}: {src_p.stem}",
                start_in=start_in,
                end_in=end_in,
                speed=beat.speed,
                zoom_preset=beat.zoom_preset,
                zoom_amount=1.14 if beat.story_role == "opening_hook" else 1.12,
            )
        )

    # 3. Build Transitions between consecutive clips
    transitions: list[TransitionSpec] = []
    transition_timestamps: list[float] = []
    cum_t = 0.0
    for i, cl in enumerate(clips):
        dur_i = ((cl.end_in or 0.0) - cl.start_in) / max(0.1, cl.speed)
        if i < len(clips) - 1:
            t_type = trans_types[i % len(trans_types)]
            d_clamped = round(min(trans_dur, dur_i * 0.35), 2)
            transitions.append(
                TransitionSpec(
                    between_clip_index=i,
                    transition_type=t_type,
                    duration_sec=max(0.15, d_clamped),
                )
            )
            cum_t += max(0.2, dur_i - max(0.15, d_clamped))
            transition_timestamps.append(round(cum_t, 2))
        else:
            cum_t += dur_i

    total_est_dur = round(max(2.0, cum_t), 2)

    # 4. Build Subtitles & Motion Graphics (avoid overlapping bottom-center captions and lower-thirds)
    sub_srt_path: Optional[Path] = None
    if include_subtitles:
        sub_srt_path = _build_timeline_mapped_srt(
            clips,
            transitions,
            settings.subtitles_dir / f"{safe_proj}_c{concept.concept_id.lower()}_auto.srt",
        )

    typo = concept.typography_strategy
    typo_preset = typo.get("preset", "modern_bold")
    cap_style = typo.get("caption_style", "kinetic_pop")
    hook_title = typo.get("hook_title", "Featured Showcase")
    lt_title = typo.get("lower_third_title", director_plan.brief.category.replace("_", " ").title())
    cta_title = typo.get("cta_title", "Learn More Today")

    hook_dur = round(min(3.4, max(1.8, total_est_dur * 0.14)), 2)
    mid_t = round(total_est_dur * 0.42, 2)
    outro_dur = round(min(3.6, max(2.0, total_est_dur * 0.15)), 2)
    outro_t = round(max(hook_dur + 1.0, total_est_dur - outro_dur - 0.15), 2)
    lt_pos = "top_left" if sub_srt_path else "bottom_left"

    motion_graphics: list[MotionGraphicSpec] = [
        MotionGraphicSpec(
            id=1,
            kind="title_card",
            title=hook_title,
            subtitle=director_plan.brief.intended_platform.replace("_", " ").title(),
            start_sec=0.25,
            duration_sec=hook_dur,
            anim_in_sec=0.4,
            anim_out_sec=0.35,
            preset=typo_preset,
            caption_style=cap_style,
            position="center",
        ),
        MotionGraphicSpec(
            id=2,
            kind="lower_third",
            title=lt_title,
            subtitle=f"Concept {concept.concept_id} • {director_plan.brief.category.replace('_', ' ').title()}",
            start_sec=mid_t,
            duration_sec=min(3.6, max(1.8, total_est_dur * 0.15)),
            anim_in_sec=0.35,
            anim_out_sec=0.35,
            preset=typo_preset,
            position=lt_pos,
        ),
        MotionGraphicSpec(
            id=3,
            kind="outro",
            title=cta_title,
            subtitle="Crafted Autonomously",
            start_sec=outro_t,
            duration_sec=outro_dur,
            anim_in_sec=0.4,
            anim_out_sec=0.35,
            preset=typo_preset,
            position="center",
        ),
    ]

    # 5. Verified Image/Logo or B-roll Overlays ONLY from verified manifest assets (never invent!)
    overlays: list[OverlaySpec] = []
    if manifest:
        verified_imgs = [a for a in manifest.assets if a.media_type == "image" and a.usable and Path(a.file_path).exists()]
        if verified_imgs:
            logo = verified_imgs[0]
            overlays.append(
                OverlaySpec(
                    id=1,
                    source_path=Path(logo.file_path).resolve(),
                    kind="image",
                    start_sec=round(total_est_dur * 0.65, 2),
                    duration_sec=min(3.0, total_est_dur * 0.14),
                    position="top_right",
                    width_ratio=0.18 if eff_ratio == "16:9" else 0.28,
                    opacity=0.9,
                )
            )

    # 6. Global Color Grading from concept strategy
    cg_strat = concept.color_grading_strategy
    global_grade = resolve_grade_config(
        preset=cg_strat.get("preset", "clean_neutral"),
        contrast=cg_strat.get("contrast"),
        saturation=cg_strat.get("saturation"),
        sharpen=cg_strat.get("sharpen"),
    )

    # 8. Sound Design: Verified Music + Beat/Transition/Motion SFX
    audio_tracks: list[AudioTrackSpec] = []
    track_id = 1
    if music_path:
        m_strat = concept.music_strategy
        audio_tracks.append(
            AudioTrackSpec(
                id=track_id,
                source_path=music_path,
                track_type="music",
                start_sec=0.0,
                gain=float(m_strat.get("gain", 0.42)),
                fade_in_sec=float(m_strat.get("fade_in_sec", 0.45)),
                fade_out_sec=float(m_strat.get("fade_out_sec", 1.0)),
                duck_to_speech=bool(m_strat.get("duck_to_speech", True)),
                label=f"{music_path.stem} (~{beat_info.estimated_bpm if beat_info else '?'} BPM)",
            )
        )
        track_id += 1

    verified_sfx = _collect_verified_sfx(manifest)
    if verified_sfx:
        sfx_plan = suggest_sfx_placements(
            duration_seconds=total_est_dur,
            transition_timestamps=transition_timestamps[:3],
            motion_timestamps=[0.25, mid_t, outro_t],
            beat_info=beat_info,
            available_sfx=verified_sfx,
            source_file=clips[0].source_path,
            overwrite=True,
        )
        # Keep up to 5 clean, balanced SFX hits so mix stays tasteful rather than cluttered
        for s_item in sfx_plan.sfx_suggestions[:5]:
            if s_item.status == "MATCHED" and s_item.matched_asset and Path(s_item.matched_asset).exists():
                audio_tracks.append(
                    AudioTrackSpec(
                        id=track_id,
                        source_path=Path(s_item.matched_asset).resolve(),
                        track_type="sfx",
                        start_sec=s_item.timestamp_sec,
                        gain=0.78,
                        label=f"{s_item.sfx_category} ({s_item.reason})",
                    )
                )
                track_id += 1

    target_tl = (
        Path(output_timeline_path)
        if output_timeline_path
        else settings.projects_dir / f"{safe_proj}_concept_{concept.concept_id.lower()}_timeline.json"
    )
    final_tl_path = settings.get_safe_output_path(target_tl, overwrite=overwrite)

    project = CreativeProject(
        project_name=f"{safe_proj}_c{concept.concept_id.lower()}",
        aspect_ratio=eff_ratio,
        quality=quality,
        fps=30.0,
        target_lufs=float(concept.sound_design_strategy.get("target_lufs", -14.0)),
        approval_status="PENDING_APPROVAL",
        clips=clips,
        transitions=transitions,
        motion_graphics=motion_graphics,
        overlays=overlays,
        audio_tracks=audio_tracks,
        subtitle_srt=sub_srt_path,
        global_color_grade=global_grade,
        notes=[
            f"Generated autonomously from Concept {concept.concept_id}: {concept.concept_name}",
            f"User Brief: {director_plan.brief.user_prompt}",
            f"Category: {director_plan.brief.category} | Est Duration: {total_est_dur:.2f}s",
        ],
        timeline_path=final_tl_path,
    )
    save_creative_timeline(project, path=final_tl_path, overwrite=True)

    logger.info(
        "Built autonomous CreativeProject '%s': %d clips, %d transitions, %d graphics, %d audio tracks -> %s",
        project.project_name,
        len(clips),
        len(transitions),
        len(motion_graphics),
        len(audio_tracks),
        final_tl_path,
    )
    return project
