import json
import logging
from pathlib import Path
from typing import Optional, Union
from pydantic import BaseModel, Field

from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner, SAR_NORMALIZE_FILTER
from core.metadata import extract_metadata
from core.subtitle_styler import convert_srt_to_ass, parse_srt_file
from core.transcriber import TranscriptionResult, format_timestamp_srt
from core.visual_analyzer import analyze_video_with_gemini, _load_or_transcribe, VisualAnalysisReport

logger = logging.getLogger("HighlightGenerator")


class HighlightItem(BaseModel):
    id: int
    title: str
    start_time: float
    end_time: float
    duration: float
    reason: str
    virality_score: float = 8.5
    layout: str = "blur_background"  # "blur_background" or "smart_crop"
    burn_subtitles: bool = True
    subtitle_preset: str = "bold_yellow"
    status: str = "PENDING_APPROVAL"  # "PENDING_APPROVAL", "APPROVED", "RENDERED"


class HighlightTimeline(BaseModel):
    source_file: Path
    total_duration: float
    highlights: list[HighlightItem] = Field(default_factory=list)
    timeline_path: Optional[Path] = None


def align_to_sentence_boundary(
    target_time: float,
    transcript: Optional[TranscriptionResult],
    prefer_end: bool = True,
    window_sec: float = 2.0
) -> float:
    """
    Adjust cut timestamp to match the nearest speech sentence/word boundary
    so speech is not sliced awkwardly mid-sentence.
    """
    if not transcript or not transcript.segments:
        return target_time

    best_t = target_time
    min_dist = float("inf")

    for seg in transcript.segments:
        candidate = seg.end if prefer_end else seg.start
        dist = abs(candidate - target_time)
        if dist <= window_sec and dist < min_dist:
            min_dist = dist
            best_t = candidate

    return round(best_t, 2)


def suggest_highlights(
    video_path: Union[str, Path],
    min_duration: float = 5.0,
    max_duration: float = 60.0,
    target_duration: float = 30.0,
    output_timeline_path: Optional[Union[str, Path]] = None,
    analysis_report: Optional[Union[str, Path, VisualAnalysisReport]] = None,
    allow_api: Optional[bool] = None,
    overwrite: bool = False
) -> HighlightTimeline:
    """
    Identify engaging highlight candidates from transcripts and visual analysis,
    generating an editable JSON timeline for user approval.
    """
    settings = get_settings()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Video file not found: {src}")

    meta = extract_metadata(src)
    total_dur = meta.duration_seconds

    transcript = _load_or_transcribe(src, None)
    if isinstance(analysis_report, VisualAnalysisReport):
        report = analysis_report
    elif analysis_report is not None:
        with open(Path(analysis_report), "r", encoding="utf-8") as f:
            report = VisualAnalysisReport(**json.load(f))
    else:
        report = analyze_video_with_gemini(src, transcript=transcript, allow_api=allow_api)

    items = []
    if report.highlight_candidates:
        for idx, hc in enumerate(report.highlight_candidates, start=1):
            st = max(0.0, align_to_sentence_boundary(hc.start_time, transcript, prefer_end=False))
            et = min(round(total_dur, 2), align_to_sentence_boundary(hc.end_time, transcript, prefer_end=True))
            if et <= st:
                et = round(min(total_dur, st + min_duration), 2)
            if et - st > max_duration:
                cap_end = round(min(total_dur, st + max_duration), 2)
                valid_ends = (
                    [seg.end for seg in transcript.segments if (st + min_duration) <= seg.end <= cap_end]
                    if (transcript and transcript.segments) else []
                )
                et = round(max(valid_ends), 2) if valid_ends else cap_end

            dur = round(et - st, 2)
            items.append(
                HighlightItem(
                    id=idx,
                    title=hc.title,
                    start_time=st,
                    end_time=et,
                    duration=dur,
                    reason=hc.reason,
                    virality_score=hc.virality_score,
                    layout="blur_background",
                    burn_subtitles=True,
                    subtitle_preset="bold_yellow",
                    status="PENDING_APPROVAL"
                )
            )

    if not items:
        clip_dur = min(total_dur, target_duration)
        items.append(
            HighlightItem(
                id=1,
                title="Primary Engaging Moment",
                start_time=0.0,
                end_time=round(clip_dur, 2),
                duration=round(clip_dur, 2),
                reason="Opening sequence with highest initial viewer retention",
                virality_score=8.5,
                layout="blur_background",
                burn_subtitles=True,
                subtitle_preset="bold_yellow",
                status="PENDING_APPROVAL"
            )
        )

    if output_timeline_path is None:
        target = settings.highlights_dir / f"{src.stem}_timeline.json"
    else:
        target = Path(output_timeline_path)

    final_timeline_path = settings.get_safe_output_path(target, overwrite=overwrite)
    timeline = HighlightTimeline(
        source_file=src,
        total_duration=round(total_dur, 2),
        highlights=items,
        timeline_path=final_timeline_path
    )

    with open(final_timeline_path, "w", encoding="utf-8") as f:
        json.dump(timeline.model_dump(mode="json"), f, indent=2)

    logger.info("Highlight timeline generated: %s (%d candidates, status: PENDING_APPROVAL)", final_timeline_path, len(items))
    return timeline


def approve_highlight(
    timeline_path_or_obj: Union[str, Path, HighlightTimeline],
    highlight_id: int = 1
) -> HighlightTimeline:
    """Mark a highlight candidate in an editable timeline as APPROVED."""
    if isinstance(timeline_path_or_obj, HighlightTimeline):
        tl_data = timeline_path_or_obj
    else:
        tl_path = Path(timeline_path_or_obj)
        if not tl_path.exists():
            raise FileNotFoundError(f"Timeline file not found: {tl_path}")
        with open(tl_path, "r", encoding="utf-8") as f:
            tl_data = HighlightTimeline(**json.load(f))

    item = next((h for h in tl_data.highlights if h.id == highlight_id), None)
    if not item:
        raise ValueError(f"Highlight ID {highlight_id} not found in timeline!")

    item.status = "APPROVED"
    if tl_data.timeline_path and tl_data.timeline_path.exists():
        with open(tl_data.timeline_path, "w", encoding="utf-8") as f:
            json.dump(tl_data.model_dump(mode="json"), f, indent=2)
    return tl_data


def render_approved_highlight(
    video_path: Union[str, Path],
    highlight_id: int = 1,
    timeline_path_or_obj: Optional[Union[str, Path, HighlightTimeline, dict]] = None,
    output_path: Optional[Union[str, Path]] = None,
    layout: Optional[str] = None,
    burn_subtitles: Optional[bool] = None,
    subtitle_preset: Optional[str] = None,
    target_fps: int = 30,
    approved: bool = False,
    overwrite: bool = False
) -> Path:
    """
    Render an approved highlight segment into vertical 9:16 (1080x1920) format
    with GPU NVENC acceleration, optional subtitles, and SAR-safe scaling.
    Requires explicit approval (item.status == 'APPROVED' or approved=True).
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    if timeline_path_or_obj is None:
        default_tl = settings.highlights_dir / f"{src.stem}_timeline.json"
        if not default_tl.exists():
            raise FileNotFoundError(
                f"No highlight timeline found at {default_tl}. Run 'highlight suggest' first and approve a candidate."
            )
        with open(default_tl, "r", encoding="utf-8") as f:
            tl_data = HighlightTimeline(**json.load(f))
    elif isinstance(timeline_path_or_obj, HighlightTimeline):
        tl_data = timeline_path_or_obj
    elif isinstance(timeline_path_or_obj, dict):
        tl_data = HighlightTimeline(**timeline_path_or_obj)
    else:
        tl_path = Path(timeline_path_or_obj)
        with open(tl_path, "r", encoding="utf-8") as f:
            tl_data = HighlightTimeline(**json.load(f))

    item = next((h for h in tl_data.highlights if h.id == highlight_id), None)
    if not item:
        raise ValueError(f"Highlight ID {highlight_id} not found in timeline!")

    if not approved and item.status not in {"APPROVED", "RENDERED"}:
        raise PermissionError(
            f"Highlight #{highlight_id} status is '{item.status}'. "
            f"Approve the timeline item (status='APPROVED') or pass approved=True / --approve before rendering."
        )

    chosen_layout = layout or item.layout
    do_subtitles = item.burn_subtitles if burn_subtitles is None else burn_subtitles
    chosen_preset = subtitle_preset or item.subtitle_preset

    start_t = item.start_time
    duration = item.duration

    if output_path is None:
        target = settings.clips_dir / f"{src.stem}_short_{highlight_id}_vertical.mp4"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    # 1. Build SAR-normalized vertical video filter graph (1080x1920)
    w_out, h_out = settings.vertical_resolution
    if chosen_layout == "smart_crop":
        vf_base = (
            f"{SAR_NORMALIZE_FILTER},"
            f"scale={w_out}:{h_out}:force_original_aspect_ratio=increase,"
            f"crop={w_out}:{h_out}:(iw-{w_out})/2:(ih-{h_out})/2,setsar=1,fps={target_fps}"
        )
    else:
        # SAR-normalized blur_background: handles widescreen 16:9 AND anamorphic/vertical clips
        vf_base = (
            f"[0:v]{SAR_NORMALIZE_FILTER},split=2[norm_bg][norm_fg];"
            f"[norm_bg]scale={w_out}:{h_out}:force_original_aspect_ratio=increase,"
            f"crop={w_out}:{h_out},boxblur=25:5,setsar=1,fps={target_fps}[bg];"
            f"[norm_fg]scale={w_out}:{h_out}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"setsar=1,fps={target_fps}[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v_layout]"
        )

    # 2. Handle Subtitles
    ass_filter = ""
    if do_subtitles:
        srt_file = settings.subtitles_dir / f"{src.stem}.srt"
        if not srt_file.exists():
            trans = _load_or_transcribe(src, None)
            srt_file = trans.srt_path if trans else None

        if srt_file and srt_file.exists():
            subs = parse_srt_file(srt_file)
            sliced_subs = []
            for s in subs:
                if s.end_sec > start_t and s.start_sec < start_t + duration:
                    rel_start = max(0.0, s.start_sec - start_t)
                    rel_end = min(duration, s.end_sec - start_t)
                    sliced_subs.append(
                        f"{len(sliced_subs) + 1}\n"
                        f"{format_timestamp_srt(rel_start)} --> {format_timestamp_srt(rel_end)}\n"
                        f"{s.text}\n"
                    )

            if sliced_subs:
                temp_srt = settings.subtitles_dir / f"{src.stem}_short_{highlight_id}.srt"
                with open(temp_srt, "w", encoding="utf-8") as f:
                    f.write("\n".join(sliced_subs))
                temp_ass = convert_srt_to_ass(temp_srt, preset_name=chosen_preset, is_vertical=True, overwrite=True)
                escaped_ass = str(temp_ass.resolve()).replace("\\", "/").replace(":", "\\:")
                ass_filter = f",ass='{escaped_ass}'"

    encoder_args = settings.get_video_encoder(prefer_nvenc=True)

    if chosen_layout == "smart_crop":
        full_vf = f"{vf_base}{ass_filter}"
        cmd = [
            "-ss", str(start_t),
            "-i", str(src),
            "-t", str(duration),
            "-vf", full_vf,
            *encoder_args,
            "-c:a", "aac",
            "-b:a", "192k",
            str(final_output)
        ]
    else:
        if ass_filter:
            full_filter = f"{vf_base};[v_layout]{ass_filter.lstrip(',')}[vout]"
            map_v = "[vout]"
        else:
            full_filter = vf_base
            map_v = "[v_layout]"

        cmd = [
            "-ss", str(start_t),
            "-i", str(src),
            "-t", str(duration),
            "-filter_complex", full_filter,
            "-map", map_v,
            "-map", "0:a",
            *encoder_args,
            "-c:a", "aac",
            "-b:a", "192k",
            str(final_output)
        ]

    runner.run_ffmpeg(cmd, description=f"Render vertical highlight #{highlight_id} ({src.name})", total_duration=duration)

    item.status = "RENDERED"
    if tl_data.timeline_path and tl_data.timeline_path.exists():
        with open(tl_data.timeline_path, "w", encoding="utf-8") as f:
            json.dump(tl_data.model_dump(mode="json"), f, indent=2)

    logger.info("Rendered vertical highlight #%d: %s", highlight_id, final_output)
    return final_output
