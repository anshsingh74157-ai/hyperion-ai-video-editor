import json
import logging
import re
from pathlib import Path
from typing import Optional, Union

from pydantic import BaseModel, Field

from config.settings import get_settings
from core.ffmpeg_runner import FFmpegRunner
from core.media_ingestion import IngestedMediaAsset, ProjectManifest
from core.metadata import extract_metadata
from core.thumbnail import detect_scene_timestamps
from core.visual_analyzer import (
    VisualAnalysisReport,
    _load_or_transcribe,
    analyze_video_with_gemini,
)

logger = logging.getLogger("FootageAnalyzer")


class AnalyzedShotSegment(BaseModel):
    """Timestamped visual + speech understanding unit inside a raw video clip."""
    shot_id: str
    source_file: Path
    start_sec: float
    end_sec: float
    duration_sec: float
    shot_type: str = "medium_shot"       # close_up | wide_shot | dynamic_action | static_graphic | medium_shot
    movement_score: float = 0.3          # 0.0 (static) -> 1.0 (high motion / frequent cuts)
    mean_luma: float = 120.0             # 0-255 brightness measure
    visual_detail_summary: str = ""
    objects_detected: list[str] = Field(default_factory=list)
    spoken_transcript: str = ""
    is_broll_candidate: bool = False
    is_highlight_candidate: bool = False
    highlight_score: float = 7.0
    brief_relevance_score: float = 5.0


class ClipUnderstanding(BaseModel):
    """Comprehensive visual + speech analysis summary for a single source video."""
    file_path: Path
    file_name: str
    duration_seconds: float
    aspect_ratio: float
    is_vertical: bool
    has_audio: bool
    speech_language: Optional[str] = None
    speech_segment_count: int = 0
    scene_change_timestamps: list[float] = Field(default_factory=list)
    api_status: str = "LOCAL_API_DISABLED"
    visual_summary: str = ""
    shots: list[AnalyzedShotSegment] = Field(default_factory=list)
    broll_windows: list[tuple[float, float]] = Field(default_factory=list)
    highlight_windows: list[tuple[float, float]] = Field(default_factory=list)


class FootageUnderstandingReport(BaseModel):
    """Project-wide footage understanding report feeding the AI Creative Director (12C)."""
    project_name: str
    user_brief: str = ""
    total_clips_analyzed: int = 0
    total_usable_duration_sec: float = 0.0
    total_shots_indexed: int = 0
    clips: list[ClipUnderstanding] = Field(default_factory=list)
    report_path: Optional[Path] = None


def _measure_luma_and_motion(
    video_path: Path,
    duration: float,
    scene_ts: list[float],
    runner: FFmpegRunner,
) -> tuple[float, float]:
    """
    Estimate average brightness (`mean_luma`) and movement activity (`movement_score`)
    cleanly without loading full uncompressed frames into Python RAM.
    """
    cut_rate = len(scene_ts) / max(1.0, duration / 10.0)
    movement_score = round(min(1.0, max(0.1, cut_rate * 0.32 + (0.25 if scene_ts else 0.0))), 2)

    mean_luma = 128.0
    try:
        # Sample up to 1 frame every 2 seconds via signalstats
        res = runner.run_ffmpeg(
            [
                "-i", str(video_path),
                "-vf", "fps=1,signalstats,metadata=mode=print:file=-",
                "-frames:v", "12",
                "-an", "-f", "null", "-",
            ],
            description=f"Sample luma stats for {video_path.name}",
            show_progress=False,
        )
        yavgs = [float(m.group(1)) for m in re.finditer(r"lavfi\.signalstats\.YAVG=([0-9]+(?:\.[0-9]+)?)", res.stderr + res.stdout)]
        if yavgs:
            mean_luma = round(sum(yavgs) / len(yavgs), 1)
    except Exception:
        mean_luma = 128.0

    return mean_luma, movement_score


def _infer_shot_type(
    visual_summary: str,
    objects: list[str],
    movement_score: float,
    has_audio: bool,
    duration: float,
) -> str:
    txt = (visual_summary + " " + " ".join(objects)).lower()
    if any(k in txt for k in ("close-up", "closeup", "macro", "detail", "plate", "dish", "cpu", "chip", "engine")):
        return "close_up"
    if any(k in txt for k in ("diagram", "chart", "canvas", "slide", "text", "blueprint", "ui")):
        return "static_graphic"
    if any(k in txt for k in ("wide", "skyline", "airplane", "jet", "landscape", "establishing", "street")):
        return "wide_shot"
    if movement_score >= 0.55:
        return "dynamic_action"
    if movement_score >= 0.40 and duration <= 25.0:
        return "broll_motion"
    if not has_audio and duration <= 12.0:
        return "broll_motion" if movement_score >= 0.35 else "close_up"
    return "medium_shot"


def _compute_brief_relevance(brief: str, shot_text: str, duration_sec: float, has_speech: bool) -> float:
    score = 6.0
    if not brief.strip():
        return round(score + (0.8 if has_speech else 0.2), 2)

    words = {
        w.lower().strip(".,!?()[]{}:;\"'")
        for w in brief.split()
        if len(w.strip(".,!?")) >= 4
    }
    low_shot = shot_text.lower()
    hits = sum(1 for w in words if w in low_shot)
    score += min(3.0, hits * 0.9)
    if 2.5 <= duration_sec <= 12.0:
        score += 0.5
    if has_speech:
        score += 0.4
    return round(min(10.0, score), 2)


def analyze_footage(
    manifest_or_paths: Union[ProjectManifest, list[Union[str, Path]]],
    user_brief: str = "",
    project_name: Optional[str] = None,
    allow_api: Optional[bool] = None,
    output_report_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> FootageUnderstandingReport:
    """
    Perform deep visual & speech understanding across ingested footage:
    - Reuses cached/existing Whisper transcription for spoken content and exact timestamps
    - Uses adaptive scene detection + Gemini Vision (opt-in `--allow-api`, cached, offline fallback)
    - Identifies shot framing types, movement intensity, highlights, and B-roll suitability
    - Ranks segments against `user_brief` while keeping timestamps 100% accurate to source clips.
    """
    settings = get_settings()
    runner = FFmpegRunner()

    video_paths: list[Path] = []
    eff_project = project_name or "autonomous_project"

    if isinstance(manifest_or_paths, ProjectManifest):
        eff_project = project_name or manifest_or_paths.project_name
        for asset in manifest_or_paths.assets:
            if asset.media_type == "video" and asset.usable:
                video_paths.append(Path(asset.file_path).resolve())
    else:
        for p in manifest_or_paths:
            rp = Path(p).resolve()
            if rp.exists() and rp.is_file():
                video_paths.append(rp)

    if not video_paths:
        raise ValueError("No usable video paths supplied to analyze_footage.")

    clips_out: list[ClipUnderstanding] = []
    total_dur = 0.0
    total_shots = 0

    for c_idx, vid_p in enumerate(video_paths):
        meta = extract_metadata(vid_p)
        total_dur += meta.duration_seconds
        transcript = _load_or_transcribe(vid_p, None)
        scene_ts = detect_scene_timestamps(vid_p, threshold=0.25)
        vis_report: VisualAnalysisReport = analyze_video_with_gemini(
            vid_p,
            transcript=transcript,
            allow_api=allow_api,
            overwrite=True,
        )
        mean_luma, base_motion = _measure_luma_and_motion(vid_p, meta.duration_seconds, scene_ts, runner)

        shots: list[AnalyzedShotSegment] = []
        broll_wins: list[tuple[float, float]] = []
        hl_wins: list[tuple[float, float]] = []

        # Build shot segments from scenes; refine long offline segments at real scene cuts
        raw_scenes = list(vis_report.scenes or [])
        if vis_report.api_status.startswith("LOCAL_") and meta.duration_seconds > 45.0 and len(scene_ts) >= 4:
            # Partition timeline cleanly at actual detected scene boundaries (min ~10s per shot)
            boundaries = [0.0]
            for ts in scene_ts:
                if ts - boundaries[-1] >= 10.0 and (meta.duration_seconds - ts) >= 6.0:
                    boundaries.append(round(ts, 2))
            boundaries.append(round(meta.duration_seconds, 2))
            refined = []
            for bi in range(len(boundaries) - 1):
                bst, ben = boundaries[bi], boundaries[bi + 1]
                # Inherit matching summary/broll if any
                match_sc = next((s for s in raw_scenes if s.end_time > bst and s.start_time < ben), None)
                from core.visual_analyzer import SceneDescription
                refined.append(
                    SceneDescription(
                        start_time=bst,
                        end_time=ben,
                        visual_summary=match_sc.visual_summary if match_sc else f"Scene cut segment {bi + 1}",
                        objects_detected=match_sc.objects_detected if match_sc else [],
                        transcript_excerpt=match_sc.transcript_excerpt if match_sc else "",
                        suggested_broll=match_sc.suggested_broll if match_sc else "Cutaway overlay",
                    )
                )
            if refined:
                raw_scenes = refined

        for s_idx, sc in enumerate(raw_scenes):
            st = max(0.0, round(float(sc.start_time), 2))
            en = min(meta.duration_seconds, round(float(sc.end_time), 2))
            if en <= st + 0.25:
                continue

            # Gather overlapping spoken text
            spoken = sc.transcript_excerpt or ""
            if transcript and transcript.segments:
                overlapping = [
                    seg.text.strip()
                    for seg in transcript.segments
                    if seg.end > st and seg.start < en
                ]
                if overlapping:
                    spoken = " ".join(overlapping[:4]).strip()

            # Compute local scene density within [st, en]
            local_cuts = [t for t in scene_ts if st <= t <= en]
            local_motion = round(min(1.0, max(base_motion * 0.8, len(local_cuts) / max(1.0, (en - st) / 5.0) * 0.4)), 2)
            shot_type = _infer_shot_type(sc.visual_summary, sc.objects_detected, local_motion, meta.has_audio, en - st)
            is_hl = any(
                (hc.end_time > st and hc.start_time < en)
                for hc in vis_report.highlight_candidates
            )
            hl_score = max(
                [hc.virality_score for hc in vis_report.highlight_candidates if hc.end_time > st and hc.start_time < en],
                default=7.2 if spoken else 6.5,
            )
            is_broll = (
                shot_type in ("close_up", "wide_shot", "dynamic_action", "broll_motion")
                or local_motion >= 0.42
                or (not spoken)
            )

            rel_score = _compute_brief_relevance(
                user_brief,
                f"{sc.visual_summary} {' '.join(sc.objects_detected)} {spoken} {shot_type}",
                en - st,
                bool(spoken),
            )
            shots.append(
                AnalyzedShotSegment(
                    shot_id=f"c{c_idx + 1}_s{s_idx + 1}",
                    source_file=vid_p,
                    start_sec=st,
                    end_sec=en,
                    duration_sec=round(en - st, 2),
                    shot_type=shot_type,
                    movement_score=local_motion,
                    mean_luma=mean_luma,
                    visual_detail_summary=sc.visual_summary,
                    objects_detected=sc.objects_detected,
                    spoken_transcript=spoken,
                    is_broll_candidate=is_broll,
                    is_highlight_candidate=is_hl,
                    highlight_score=round(float(hl_score), 2),
                    brief_relevance_score=rel_score,
                )
            )
            if is_broll:
                broll_wins.append((st, en))
            if is_hl:
                hl_wins.append((st, en))

        total_shots += len(shots)
        clips_out.append(
            ClipUnderstanding(
                file_path=vid_p,
                file_name=vid_p.name,
                duration_seconds=round(meta.duration_seconds, 2),
                aspect_ratio=meta.aspect_ratio,
                is_vertical=meta.is_vertical,
                has_audio=meta.has_audio,
                speech_language=transcript.language if transcript else None,
                speech_segment_count=len(transcript.segments) if transcript else 0,
                scene_change_timestamps=[round(t, 2) for t in scene_ts[:40]],
                api_status=vis_report.api_status,
                visual_summary=vis_report.video_summary,
                shots=shots,
                broll_windows=broll_wins,
                highlight_windows=hl_wins,
            )
        )

    safe_proj = "".join(c if c.isalnum() or c in "-_" else "_" for c in eff_project).strip("_") or "project"
    target = Path(output_report_path) if output_report_path else settings.projects_dir / f"{safe_proj}_understanding.json"
    final_path = settings.get_safe_output_path(target, overwrite=overwrite)

    report = FootageUnderstandingReport(
        project_name=eff_project,
        user_brief=user_brief,
        total_clips_analyzed=len(clips_out),
        total_usable_duration_sec=round(total_dur, 2),
        total_shots_indexed=total_shots,
        clips=clips_out,
        report_path=final_path,
    )
    with open(final_path, "w", encoding="utf-8") as f:
        json.dump(report.model_dump(mode="json"), f, indent=2)

    logger.info(
        "Analyzed %d usable clip(s) (%d shots indexed, %.2fs total) -> %s",
        report.total_clips_analyzed,
        report.total_shots_indexed,
        report.total_usable_duration_sec,
        final_path,
    )
    return report
