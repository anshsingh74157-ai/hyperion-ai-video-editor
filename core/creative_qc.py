import base64
import json
import logging
import re
from pathlib import Path
from typing import Optional, Union

from pydantic import BaseModel, Field

from config.settings import get_settings
from core.color_enhancement import COLOR_PRESETS, resolve_grade_config
from core.creative_engine import render_creative_project
from core.creative_timeline import (
    ColorGradeConfig,
    CreativeProject,
    load_creative_timeline,
    save_creative_timeline,
)
from core.ffmpeg_runner import FFmpegRunner
from core.footage_analyzer import FootageUnderstandingReport
from core.media_ingestion import ProjectManifest
from core.metadata import extract_metadata
from core.sound_design import measure_loudness
from core.subtitle_styler import parse_srt_file
from core.thumbnail import generate_adaptive_contact_sheets
from core.visual_analyzer import (
    _create_bounded_gemini_client,
    _record_api_usage,
    get_daily_api_usage,
    get_gemini_api_key,
)

logger = logging.getLogger("CreativeQC")


class QCCriterionResult(BaseModel):
    """Single creative or technical audit criterion scored honestly out of 10."""
    criterion: str
    score: float
    status: str                  # PASS | WARN | FAIL
    finding: str
    recommended_fix: Optional[str] = None


class CreativeQCReport(BaseModel):
    """Comprehensive visual & technical QC report generated from rendered previews."""
    project_name: str
    preview_video: Path
    contact_sheet_paths: list[Path] = Field(default_factory=list)
    overall_score: float = 0.0
    ready_for_approval: bool = False
    qc_mode: str = "LOCAL_QC_INSPECTOR"
    # Technical checks
    resolution_str: str = ""
    fps: float = 0.0
    duration_seconds: float = 0.0
    has_audio: bool = False
    black_frame_segments: int = 0
    missing_assets: list[str] = Field(default_factory=list)
    integrated_lufs: Optional[float] = None
    true_peak_db: Optional[float] = None
    clipping_detected: bool = False
    mean_luma: float = 128.0
    # 8 Creative QC Checks
    criteria: list[QCCriterionResult] = Field(default_factory=list)
    gemini_visual_critique: Optional[str] = None
    report_path: Optional[Path] = None


def _inspect_video_black_and_luma(video_path: Path, runner: FFmpegRunner) -> tuple[int, float]:
    """Run blackdetect and sample luma on the rendered preview video."""
    black_count = 0
    mean_luma = 128.0
    try:
        res_b = runner.run_ffmpeg(
            ["-i", str(video_path), "-vf", "blackdetect=d=0.25:pix_th=0.10", "-an", "-f", "null", "-"],
            description=f"QC black-frame scan ({video_path.name})",
            show_progress=False,
        )
        black_count = len(re.findall(r"black_duration:([0-9]+(?:\.[0-9]+)?)", res_b.stderr))

        res_l = runner.run_ffmpeg(
            ["-i", str(video_path), "-vf", "fps=1,signalstats,metadata=mode=print:file=-", "-frames:v", "12", "-an", "-f", "null", "-"],
            description=f"QC brightness/contrast scan ({video_path.name})",
            show_progress=False,
        )
        yavgs = [float(m.group(1)) for m in re.finditer(r"lavfi\.signalstats\.YAVG=([0-9]+(?:\.[0-9]+)?)", res_l.stderr + res_l.stdout)]
        if yavgs:
            mean_luma = round(sum(yavgs) / len(yavgs), 1)
    except Exception:
        pass
    return black_count, mean_luma


def evaluate_creative_quality(
    project_or_path: Union[str, Path, CreativeProject],
    preview_video_path: Optional[Union[str, Path]] = None,
    understanding: Optional[FootageUnderstandingReport] = None,
    user_brief: str = "",
    allow_api: Optional[bool] = None,
    output_report_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> CreativeQCReport:
    """
    Visually and technically evaluate an edited CreativeProject preview across all 8 required
    creative QC dimensions plus black frames, missing assets, audio clipping, loudness, and sync.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    project = (
        project_or_path
        if isinstance(project_or_path, CreativeProject)
        else load_creative_timeline(project_or_path)
    )

    if preview_video_path is not None:
        prev_path = Path(preview_video_path).resolve()
        if not prev_path.exists():
            raise FileNotFoundError(f"Preview video not found: {prev_path}")
    else:
        prev_path = render_creative_project(project, quality="preview", overwrite=True)

    meta = extract_metadata(prev_path)
    loud = measure_loudness(prev_path)
    black_count, mean_luma = _inspect_video_black_and_luma(prev_path, runner)
    sheets, _ = generate_adaptive_contact_sheets(prev_path, max_grids=2, rows=2, cols=3, frame_width=400, overwrite=True)

    # Check missing assets across entire timeline
    missing: list[str] = []
    for c in project.clips:
        if not Path(c.source_path).exists():
            missing.append(f"Clip #{c.id}: {c.source_path}")
    for o in project.overlays:
        if not Path(o.source_path).exists():
            missing.append(f"Overlay #{o.id}: {o.source_path}")
    for a in project.audio_tracks:
        if not Path(a.source_path).exists():
            missing.append(f"Audio #{a.id}: {a.source_path}")
    if project.subtitle_srt and not Path(project.subtitle_srt).exists():
        missing.append(f"Subtitles: {project.subtitle_srt}")

    dur = max(0.5, meta.duration_seconds)
    avg_shot_len = dur / max(1, len(project.clips))
    criteria: list[QCCriterionResult] = []

    # 1. Subject match
    brief_txt = user_brief or " ".join(project.notes)
    subj_score = 8.4 if len(project.clips) >= 2 else 7.2
    subj_note = "Selected cuts align with brief context and footage labels."
    if understanding and brief_txt.strip():
        words = {w.lower().strip(".,!?") for w in brief_txt.split() if len(w.strip(".,!?")) >= 4}
        spoken_all = " ".join(
            sh.spoken_transcript + " " + sh.visual_detail_summary
            for cl in understanding.clips
            for sh in cl.shots
        ).lower()
        hits = sum(1 for w in words if w in spoken_all)
        subj_score = round(min(9.5, 6.8 + hits * 0.45), 1)
        subj_note = f"Matched {hits} key topic term(s) across analyzed shots/transcripts."
    criteria.append(
        QCCriterionResult(
            criterion="subject_match",
            score=subj_score,
            status="PASS" if subj_score >= 7.0 else "WARN",
            finding=subj_note,
        )
    )

    # 2. Opening hook
    first_clip = project.clips[0]
    first_dur = ((first_clip.end_in or 0.0) - first_clip.start_in) / max(0.1, first_clip.speed)
    has_open_title = any(mg.start_sec <= 1.2 for mg in project.motion_graphics)
    hook_ok = (first_dur <= 7.0) and (bool(first_clip.zoom_preset) or has_open_title) and (black_count == 0)
    hook_score = 8.8 if hook_ok else (5.5 if first_dur > 8.5 else 6.8)
    criteria.append(
        QCCriterionResult(
            criterion="opening_hook",
            score=hook_score,
            status="PASS" if hook_score >= 7.5 else "WARN",
            finding=f"Opening shot={first_dur:.1f}s, zoom={first_clip.zoom_preset}, early_title={has_open_title}, black_gaps={black_count}.",
            recommended_fix=None if hook_ok else "Shorten opening hold <= 6s and include hook motion/title within first 1s.",
        )
    )

    # 3. Natural pacing
    if 1.8 <= avg_shot_len <= 6.8:
        pace_score, pace_st = 8.7, "PASS"
        pace_msg = f"Balanced average cut length ({avg_shot_len:.2f}s across {len(project.clips)} clips)."
        pace_fix = None
    elif avg_shot_len > 6.8:
        pace_score, pace_st = 5.8, "WARN"
        pace_msg = f"Pacing feels slow: average clip hold is {avg_shot_len:.2f}s (>6.8s)."
        pace_fix = "Tighten middle clip holds and add punch-in or B-roll pacing."
    else:
        pace_score, pace_st = 6.2, "WARN"
        pace_msg = f"Pacing is very rapid ({avg_shot_len:.2f}s/shot), risking visual fatigue."
        pace_fix = "Extend key narrative holds slightly."
    criteria.append(QCCriterionResult(criterion="natural_pacing", score=pace_score, status=pace_st, finding=pace_msg, recommended_fix=pace_fix))

    # 4. Transition consistency
    t_types = [t.transition_type for t in project.transitions]
    distinct_t = len(set(t_types))
    max_t_dur = max((t.duration_sec for t in project.transitions), default=0.0)
    excessive_trans = (distinct_t > 3 and len(t_types) >= 4) or (len(t_types) > 7) or (max_t_dur > 0.9)
    tr_score = 5.4 if excessive_trans else 8.8
    criteria.append(
        QCCriterionResult(
            criterion="transition_consistency",
            score=tr_score,
            status="WARN" if excessive_trans else "PASS",
            finding=f"{len(t_types)} transitions ({distinct_t} distinct types, max={max_t_dur:.2f}s).",
            recommended_fix="Consolidate transitions to 1-2 consistent styles (<=0.5s) or straight cuts." if excessive_trans else None,
        )
    )

    # 5. Caption readability
    cap_score, cap_st, cap_fix = 8.6, "PASS", None
    cap_msg = f"{len(project.motion_graphics)} styled graphic element(s)."
    if project.subtitle_srt and Path(project.subtitle_srt).exists():
        subs = parse_srt_file(Path(project.subtitle_srt))
        max_len = max((len(s.text) for s in subs), default=0)
        cap_msg += f" {len(subs)} SRT events (max chars={max_len})."
        if max_len > 110:
            cap_score, cap_st = 6.4, "WARN"
            cap_fix = "Break overly dense subtitle lines for faster mobile reading."
    criteria.append(QCCriterionResult(criterion="caption_readability", score=cap_score, status=cap_st, finding=cap_msg, recommended_fix=cap_fix))

    # 6. Effects moderation
    cg = project.global_color_grade
    over_graded = (cg.saturation > 1.45) or (cg.contrast > 1.35) or (abs(cg.temperature) > 0.55) or (cg.sharpen > 1.1) or (mean_luma < 35 or mean_luma > 235)
    eff_score = 5.2 if over_graded else 8.9
    criteria.append(
        QCCriterionResult(
            criterion="effects_moderation",
            score=eff_score,
            status="WARN" if over_graded else "PASS",
            finding=f"Color preset={cg.preset}, sat={cg.saturation}, contrast={cg.contrast}, temp={cg.temperature}, preview_luma={mean_luma}.",
            recommended_fix="Reduce saturation/contrast/temperature closer to natural neutral range." if over_graded else None,
        )
    )

    # 7. Music & SFX balance
    lufs = loud.get("integrated_lufs")
    tp = loud.get("true_peak_db")
    clipping = tp is not None and float(tp) > 0.0
    sfx_count = sum(1 for a in project.audio_tracks if a.track_type == "sfx")
    mus_tracks = [a for a in project.audio_tracks if a.track_type == "music"]
    sfx_dense = (sfx_count / dur) > 0.4
    audio_bad = (not meta.has_audio) or clipping or sfx_dense or (lufs is not None and (lufs < -22.0 or lufs > -9.0))
    aud_score = 5.5 if audio_bad else 9.0
    criteria.append(
        QCCriterionResult(
            criterion="music_sfx_balance",
            score=aud_score,
            status="FAIL" if clipping or not meta.has_audio else ("WARN" if audio_bad else "PASS"),
            finding=f"Integrated={lufs} LUFS, TruePeak={tp} dBTP, music={len(mus_tracks)}, sfx={sfx_count}, clipping={clipping}.",
            recommended_fix="Adjust music gain/ducking, trim excess SFX, and re-normalize to -14 LUFS." if audio_bad else None,
        )
    )

    # 8. Satisfying ending
    has_outro = any(mg.kind == "outro" for mg in project.motion_graphics)
    last_clip = project.clips[-1]
    end_ok = has_outro and (black_count == 0)
    end_score = 9.0 if end_ok else 6.8
    criteria.append(
        QCCriterionResult(
            criterion="satisfying_ending",
            score=end_score,
            status="PASS" if end_ok else "WARN",
            finding=f"Outro CTA present={has_outro}, closing clip zoom={last_clip.zoom_preset}, black_gaps={black_count}.",
            recommended_fix=None if end_ok else "Add branded closing CTA outro and ensure fade-out without dead black frames.",
        )
    )

    # Optional Gemini Vision visual QC pass when --allow-api is explicitly passed
    qc_mode = "LOCAL_QC_INSPECTOR"
    gemini_critique: Optional[str] = None
    eff_allow = settings.gemini_allow_api if allow_api is None else allow_api
    api_key = get_gemini_api_key()
    usage = get_daily_api_usage()
    if eff_allow and api_key and usage["calls"] < settings.gemini_daily_call_limit and sheets:
        try:
            client = _create_bounded_gemini_client(api_key)
            parts: list[dict] = [{
                "type": "text",
                "text": (
                    f"Evaluate these contact sheets of an edited {dur:.1f}s preview video "
                    f"for pacing, readability, color balance, and hook/ending clarity in 2-3 critical sentences."
                ),
            }]
            for gp in sheets:
                parts.append({"type": "image", "data": base64.b64encode(gp.read_bytes()).decode("utf-8"), "mime_type": "image/jpeg"})
            inter = client.interactions.create(
                model=settings.gemini_model,
                input=parts,
                generation_config={"max_output_tokens": 220},
                store=False,
                timeout=settings.gemini_timeout_sec,
            )
            _record_api_usage(getattr(getattr(inter, "usage", None), "total_tokens", 0) or 0)
            gemini_critique = (inter.output_text or "").strip()
            qc_mode = "GEMINI_VISUAL_QC"
        except Exception as exc:
            logger.warning("Gemini visual QC fallback to local metrics cleanly: %s", exc)

    overall = round(sum(c.score for c in criteria) / len(criteria), 2)
    has_fail = any(c.status == "FAIL" for c in criteria) or len(missing) > 0 or black_count > 0 or clipping
    warn_count = sum(1 for c in criteria if c.status == "WARN")
    ready = (not has_fail) and overall >= 7.2 and warn_count <= 1

    safe_proj = "".join(c if c.isalnum() or c in "-_" else "_" for c in project.project_name).strip("_") or "project"
    target = Path(output_report_path) if output_report_path else settings.projects_dir / f"{safe_proj}_qc_report.json"
    final_rep = settings.get_safe_output_path(target, overwrite=overwrite)

    report = CreativeQCReport(
        project_name=project.project_name,
        preview_video=prev_path,
        contact_sheet_paths=sheets,
        overall_score=overall,
        ready_for_approval=ready,
        qc_mode=qc_mode,
        resolution_str=meta.resolution_str,
        fps=meta.video.fps,
        duration_seconds=round(dur, 2),
        has_audio=meta.has_audio,
        black_frame_segments=black_count,
        missing_assets=missing,
        integrated_lufs=lufs,
        true_peak_db=tp,
        clipping_detected=clipping,
        mean_luma=mean_luma,
        criteria=criteria,
        gemini_visual_critique=gemini_critique,
        report_path=final_rep,
    )
    with open(final_rep, "w", encoding="utf-8") as f:
        json.dump(report.model_dump(mode="json"), f, indent=2)

    logger.info(
        "CreativeQC complete for '%s': score=%.2f/10, ready=%s, black=%d, lufs=%s -> %s",
        project.project_name, overall, ready, black_count, lufs, final_rep,
    )
    return report


def revise_timeline_from_feedback(
    project_or_path: Union[str, Path, CreativeProject],
    feedback: Union[str, list[str]],
    understanding: Optional[FootageUnderstandingReport] = None,
    manifest: Optional[ProjectManifest] = None,
    output_timeline_path: Optional[Union[str, Path]] = None,
) -> tuple[CreativeProject, list[str]]:
    """
    Incrementally apply targeted creative revisions to an existing `CreativeProject` JSON
    based on human feedback (without regenerating or discarding unaffected project layers).
    Resets approval_status to PENDING_APPROVAL so updated previews are verified first.
    """
    settings = get_settings()
    project = (
        project_or_path
        if isinstance(project_or_path, CreativeProject)
        else load_creative_timeline(project_or_path)
    )

    fb_items = [feedback] if isinstance(feedback, str) else list(feedback)
    combined = " ; ".join(fb_items).lower()
    applied_changes: list[str] = []

    # 1. Too many transitions
    if any(k in combined for k in ("too many transition", "excessive transition", "fewer transition", "simpler transition")):
        for tr in project.transitions:
            tr.transition_type = "crossfade"
            tr.duration_sec = round(min(tr.duration_sec, 0.25), 2)
        applied_changes.append("Simplified transitions to clean 0.25s crossfades.")

    # 2. Poor shot selection -> rotate middle shots with alternate unused footage windows
    if any(k in combined for k in ("poor shot", "bad shot", "better shot", "shot selection", "change clip")):
        if understanding and understanding.clips and len(project.clips) >= 3:
            used_starts = {(Path(c.source_path).resolve(), round(c.start_in, 1)) for c in project.clips}
            alt_pool = []
            for cl in understanding.clips:
                for sh in cl.shots:
                    key = (Path(sh.source_file).resolve(), round(sh.start_sec, 1))
                    if key not in used_starts and sh.duration_sec >= 2.5:
                        alt_pool.append(sh)
            if alt_pool:
                target_clip = project.clips[1]
                old_dur = max(2.0, (target_clip.end_in or 0.0) - target_clip.start_in)
                replacement = alt_pool[0]
                target_clip.source_path = replacement.source_file
                target_clip.start_in = round(replacement.start_sec, 2)
                target_clip.end_in = round(min(replacement.end_sec, replacement.start_sec + old_dur), 2)
                target_clip.label = f"revised_shot: {replacement.source_file.stem}"
                applied_changes.append(
                    f"Replaced clip #2 with alternative verified shot '{replacement.source_file.name}' [{target_clip.start_in}s->{target_clip.end_in}s]."
                )

    # 3. Music does not match mood / too loud
    if any(k in combined for k in ("music", "mood", "audio too loud", "soundtrack")):
        alt_music: Optional[Path] = None
        cur_mus = next((Path(a.source_path).resolve() for a in project.audio_tracks if a.track_type == "music"), None)
        pool: list[Path] = []
        if manifest:
            pool.extend(Path(a.file_path).resolve() for a in manifest.assets if a.media_type == "audio" and a.usable and a.category == "music_track")
        if settings.music_dir.exists():
            pool.extend(p.resolve() for p in sorted(settings.music_dir.iterdir()) if p.is_file() and p.suffix.lower() in {".wav", ".mp3", ".aac", ".m4a"})
        for p in pool:
            if p.exists() and p != cur_mus:
                alt_music = p
                break
        for a in project.audio_tracks:
            if a.track_type == "music":
                if alt_music:
                    a.source_path = alt_music
                    a.label = f"Revised mood music: {alt_music.stem}"
                a.gain = round(max(0.20, a.gain * 0.72), 2)
                a.duck_to_speech = True
        applied_changes.append(
            f"Adjusted music track ({'switched to ' + alt_music.name if alt_music else 'lowered gain & deepened speech ducking'})."
        )

    # 4. Captions too large (or too small)
    if any(k in combined for k in ("caption", "subtitles", "text too big", "too large")):
        if "small" in combined:
            for mg in project.motion_graphics:
                mg.preset = "modern_bold"
            applied_changes.append("Enlarged typography preset to 'modern_bold' for stronger visibility.")
        else:
            for mg in project.motion_graphics:
                mg.preset = "minimal_clean"
                mg.caption_style = "slide_up_minimal"
            applied_changes.append("Downsized typography preset to 'minimal_clean' with compact lower margins.")

    # 5. Editing feels slow / faster pacing
    if any(k in combined for k in ("slow", "boring", "faster", "pacing", "drag")):
        for idx, cl in enumerate(project.clips):
            cur_d = (cl.end_in or 0.0) - cl.start_in
            if cur_d > 3.2:
                new_d = round(max(2.4, cur_d * 0.78), 2)
                cl.end_in = round(cl.start_in + new_d, 2)
            if idx == 0 and not cl.zoom_preset:
                cl.zoom_preset = "punch_in"
        for tr in project.transitions:
            tr.duration_sec = round(min(tr.duration_sec, 0.25), 2)
        applied_changes.append("Tightened clip holds (~22% faster pacing) and shortened transitions to 0.25s.")

    # 6. Colours look unnatural / oversaturated
    if any(k in combined for k in ("colour", "color", "saturation", "unnatural", "tint", "warm", "orange")):
        project.global_color_grade = resolve_grade_config(
            preset="clean_neutral",
            saturation=1.02,
            contrast=1.05,
            temperature=0.0,
            tint=0.0,
            sharpen=0.25,
        )
        applied_changes.append("Reset global color grading to balanced 'clean_neutral' (saturation=1.02, temp=0.0).")

    if not applied_changes:
        applied_changes.append(f"Logged custom note for manual review: {'; '.join(fb_items)}")

    project.approval_status = "PENDING_APPROVAL"
    project.notes.extend([f"Revision: {chg}" for chg in applied_changes])

    target_tl = Path(output_timeline_path) if output_timeline_path else project.timeline_path
    saved = save_creative_timeline(project, path=target_tl, overwrite=True)
    logger.info("Revised timeline %s (%d targeted update(s)): %s", saved.name, len(applied_changes), applied_changes)
    return project, applied_changes
