import json
import logging
import shutil
import zipfile
from pathlib import Path
from typing import Any, Optional, Union

from pydantic import BaseModel, Field

from config.settings import get_settings
from core.autonomous_editor import build_autonomous_timeline
from core.creative_director import CreativeDirectorPlan, create_creative_director_plan
from core.creative_engine import render_creative_project
from core.creative_qc import (
    CreativeQCReport,
    _inspect_video_black_and_luma,
    evaluate_creative_quality,
)
from core.creative_timeline import CreativeProject, load_creative_timeline
from core.ffmpeg_runner import FFmpegRunner
from core.footage_analyzer import FootageUnderstandingReport, analyze_footage
from core.media_ingestion import ProjectManifest, ingest_media
from core.metadata import extract_metadata
from core.sound_design import measure_loudness

logger = logging.getLogger("ExportManager")


class ExportConfig(BaseModel):
    """Phase 13F validated professional video/audio export configuration."""
    preset_name: str = "YouTube 1080p"
    aspect_ratio: str = "16:9"          # 16:9 | 9:16 | custom
    quality: str = "1080p"              # preview | 720p | 1080p | 4k | custom
    custom_width: Optional[int] = None
    custom_height: Optional[int] = None
    fps: float = 30.0
    video_codec: str = "h264"           # h264 | h265
    prefer_nvenc: bool = True
    encoder_preset: str = "p4"          # NVENC p1-p7 or CPU preset
    cq: Optional[int] = 20
    video_bitrate_kbps: Optional[int] = None
    audio_codec: str = "aac"            # aac | wav
    audio_bitrate: str = "192k"
    sample_rate: int = 48000
    channels: int = 2
    loudness_normalize: bool = True
    allow_upscale: bool = False
    output_dir: Optional[Path] = None
    filename: Optional[str] = None
    overwrite: bool = False

    def resolve_dimensions(self) -> tuple[int, int]:
        if self.quality.lower() == "custom" or (self.custom_width and self.custom_height):
            w = max(64, int(self.custom_width or 1920))
            h = max(64, int(self.custom_height or 1080))
            return (w - (w % 2), h - (h % 2))
        ratio = "9:16" if self.aspect_ratio == "9:16" else "16:9"
        return get_settings().resolve_canvas_dimensions(ratio, self.quality)


EXPORT_PRESETS: dict[str, dict[str, Any]] = {
    "YouTube 1080p": {
        "aspect_ratio": "16:9", "quality": "1080p", "fps": 30.0,
        "video_codec": "h264", "cq": 19, "audio_codec": "aac", "audio_bitrate": "192k", "sample_rate": 48000,
    },
    "YouTube 4K": {
        "aspect_ratio": "16:9", "quality": "4k", "fps": 30.0,
        "video_codec": "h265", "cq": 18, "audio_codec": "aac", "audio_bitrate": "256k", "sample_rate": 48000,
    },
    "Instagram Reels": {
        "aspect_ratio": "9:16", "quality": "1080p", "fps": 30.0,
        "video_codec": "h264", "cq": 20, "audio_codec": "aac", "audio_bitrate": "192k", "sample_rate": 48000,
    },
    "YouTube Shorts": {
        "aspect_ratio": "9:16", "quality": "1080p", "fps": 30.0,
        "video_codec": "h264", "cq": 20, "audio_codec": "aac", "audio_bitrate": "192k", "sample_rate": 48000,
    },
    "High-Quality Master": {
        "aspect_ratio": "16:9", "quality": "1080p", "fps": 30.0,
        "video_codec": "h265", "cq": 16, "audio_codec": "wav", "audio_bitrate": "320k", "sample_rate": 48000,
    },
    "Custom Export": {
        "aspect_ratio": "custom", "quality": "custom", "fps": 30.0,
        "video_codec": "h264", "cq": 20, "audio_codec": "aac", "audio_bitrate": "192k", "sample_rate": 48000,
    },
}


class ExportAuditReport(BaseModel):
    """Technical integrity audit of a rendered preview or final export video."""
    file_path: Path
    aspect_ratio: str
    quality: str
    resolution_str: str
    fps: float
    duration_seconds: float
    video_stream_duration_sec: float
    audio_stream_duration_sec: float
    av_sync_diff_sec: float
    has_video: bool
    has_audio: bool
    black_frame_segments: int
    missing_assets: list[str] = Field(default_factory=list)
    integrated_lufs: Optional[float] = None
    true_peak_db: Optional[float] = None
    clipping_detected: bool = False
    passed_audit: bool = False
    video_codec: str = ""
    audio_codec: str = ""
    file_size_bytes: int = 0
    decodable: bool = True
    audit_errors: list[str] = Field(default_factory=list)
    report_path: Optional[Path] = None


class AutonomousProductionPackage(BaseModel):
    """Complete end-to-end Phase 12 autonomous production package awaiting approval."""
    project_name: str
    manifest_path: Optional[Path] = None
    understanding_path: Optional[Path] = None
    director_plan_path: Optional[Path] = None
    timeline_path: Optional[Path] = None
    preview_16_9: Optional[ExportAuditReport] = None
    preview_9_16: Optional[ExportAuditReport] = None
    qc_16_9: Optional[CreativeQCReport] = None
    qc_9_16: Optional[CreativeQCReport] = None
    approval_status: str = "PENDING_APPROVAL"
    package_path: Optional[Path] = None


def detect_missing_media(project: CreativeProject) -> list[dict[str, str]]:
    """Return all missing media, subtitle, LUT, or audio references in a CreativeProject."""
    missing: list[dict[str, str]] = []
    for c in project.clips:
        if not Path(c.source_path).exists():
            missing.append({"kind": "clip", "id": str(c.id), "path": str(c.source_path)})
        lut = getattr(c.color_grade, "lut_path", None)
        if lut and not Path(lut).exists():
            missing.append({"kind": "lut", "id": str(c.id), "path": str(lut)})
    for o in project.overlays:
        if not Path(o.source_path).exists():
            missing.append({"kind": "overlay", "id": str(o.id), "path": str(o.source_path)})
    for a in project.audio_tracks:
        if not Path(a.source_path).exists():
            missing.append({"kind": "audio", "id": str(a.id), "path": str(a.source_path)})
    if project.subtitle_srt and not Path(project.subtitle_srt).exists():
        missing.append({"kind": "subtitle", "id": "subtitle_srt", "path": str(project.subtitle_srt)})
    g_lut = getattr(project.global_color_grade, "lut_path", None)
    if g_lut and not Path(g_lut).exists():
        missing.append({"kind": "global_lut", "id": "global", "path": str(g_lut)})
    return missing


def relink_media(project: CreativeProject, path_mapping: dict[str, Union[str, Path]]) -> int:
    """Relink moved/renamed asset paths on a CreativeProject without altering source files."""
    norm_map = {str(Path(k)): Path(v).resolve() for k, v in path_mapping.items() if Path(v).exists()}
    raw_map = {str(k): Path(v).resolve() for k, v in path_mapping.items() if Path(v).exists()}
    combined = {**raw_map, **norm_map}
    relinked = 0

    for c in project.clips:
        key = str(c.source_path)
        if key in combined or str(Path(key)) in combined:
            c.source_path = combined.get(key) or combined[str(Path(key))]
            relinked += 1
        lut = getattr(c.color_grade, "lut_path", None)
        if lut and (str(lut) in combined or str(Path(lut)) in combined):
            c.color_grade.lut_path = combined.get(str(lut)) or combined[str(Path(lut))]
            relinked += 1
    for o in project.overlays:
        key = str(o.source_path)
        if key in combined or str(Path(key)) in combined:
            o.source_path = combined.get(key) or combined[str(Path(key))]
            relinked += 1
    for a in project.audio_tracks:
        key = str(a.source_path)
        if key in combined or str(Path(key)) in combined:
            a.source_path = combined.get(key) or combined[str(Path(key))]
            relinked += 1
    if project.subtitle_srt and (str(project.subtitle_srt) in combined or str(Path(project.subtitle_srt)) in combined):
        project.subtitle_srt = combined.get(str(project.subtitle_srt)) or combined[str(Path(project.subtitle_srt))]
        relinked += 1
    g_lut = getattr(project.global_color_grade, "lut_path", None)
    if g_lut and (str(g_lut) in combined or str(Path(g_lut)) in combined):
        project.global_color_grade.lut_path = combined.get(str(g_lut)) or combined[str(Path(g_lut))]
        relinked += 1
    return relinked


def check_source_supports_resolution(
    project: CreativeProject, target_w: int, target_h: int
) -> tuple[bool, int, int]:
    """
    Return (supports_target_tier, max_src_long_edge, max_src_short_edge).
    Blocks upscaling low-res footage (<1080px -> 1080p, or <2560px -> 4K) unless explicitly allowed.
    """
    max_long = 0
    max_short = 0
    for cl in project.clips:
        p = Path(cl.source_path).resolve()
        if p.exists():
            m = extract_metadata(p)
            if m.has_video:
                long_e = max(m.video.display_width, m.video.display_height)
                short_e = min(m.video.display_width, m.video.display_height)
                max_long = max(max_long, long_e)
                max_short = max(max_short, short_e)
    req_long = max(target_w, target_h)
    if req_long >= 3000:
        return max_long >= 2560, max_long, max_short
    if req_long >= 1600:
        return max_long >= 1080, max_long, max_short
    if req_long >= 1000:
        return max_long >= 720, max_long, max_short
    return max_long >= req_long, max_long, max_short


def validate_export_config(
    project: CreativeProject,
    config: ExportConfig,
) -> tuple[bool, list[str], list[str]]:
    """Validate ExportConfig against timeline clips, source resolutions, and safety rules."""
    errors: list[str] = []
    warnings: list[str] = []
    settings = get_settings()

    if not project.clips:
        errors.append("Timeline has no clips to export.")

    missing = detect_missing_media(project)
    if missing:
        errors.append(f"Missing media assets ({len(missing)}): " + ", ".join(m["path"] for m in missing[:3]))

    try:
        tw, th = config.resolve_dimensions()
        if tw < 64 or th < 64:
            errors.append(f"Target dimensions {tw}x{th} are too small (minimum 64x64).")
    except Exception as exc:
        errors.append(str(exc))
        tw, th = 1920, 1080

    if config.fps <= 0 or config.fps > 120:
        errors.append(f"Invalid FPS {config.fps}. Supported range is 1–120 fps.")

    if project.clips:
        supports_res, max_long, _max_short = check_source_supports_resolution(project, tw, th)
        req_long = max(tw, th)
        if not supports_res and not config.allow_upscale:
            errors.append(
                f"Upscaling blocked: target {tw}x{th} exceeds source resolution ceiling "
                f"(max source edge {max_long}px). Choose lower quality or explicitly allow upscaling."
            )
        elif req_long > max_long:
            warnings.append(f"Output {tw}x{th} scales above max source edge ({max_long}px).")

    if config.output_dir:
        try:
            settings.assert_safe_destination(Path(config.output_dir))
        except PermissionError as exc:
            errors.append(str(exc))

    if config.prefer_nvenc and not settings.is_nvenc_available():
        warnings.append("NVIDIA NVENC unavailable; CPU software encoder fallback will be used.")
    elif config.video_codec.lower() in ("h265", "hevc") and config.prefer_nvenc and not settings.is_hevc_nvenc_available():
        warnings.append("NVENC HEVC unavailable; CPU libx265/H.264 fallback will be used.")

    return len(errors) == 0, warnings, errors


def audit_rendered_video(
    video_path: Union[str, Path],
    project: Optional[CreativeProject] = None,
    aspect_ratio: str = "16:9",
    quality: str = "preview",
    expected_width: Optional[int] = None,
    expected_height: Optional[int] = None,
    expected_fps: Optional[float] = None,
    require_audio: bool = True,
    save_report: bool = False,
) -> ExportAuditReport:
    """
    Verify rendered A/V sync, FPS, resolution, black frames, missing assets,
    decodability, integrated loudness, and clipping on an exported video.
    """
    runner = FFmpegRunner()
    vp = Path(video_path).resolve()
    if not vp.exists():
        raise FileNotFoundError(f"Rendered video not found: {vp}")

    file_size = vp.stat().st_size
    audit_errors: list[str] = []
    if file_size <= 0:
        audit_errors.append("Output file is empty (0 bytes).")

    meta = extract_metadata(vp)
    raw_probe = runner.run_ffprobe(vp)
    v_dur = 0.0
    a_dur = 0.0
    v_codec = ""
    a_codec = ""
    for st in raw_probe.get("streams", []):
        if st.get("codec_type") == "video" and v_dur == 0.0:
            v_dur = float(st.get("duration") or meta.duration_seconds)
            v_codec = str(st.get("codec_name") or "")
        elif st.get("codec_type") == "audio" and a_dur == 0.0:
            a_dur = float(st.get("duration") or meta.duration_seconds)
            a_codec = str(st.get("codec_name") or "")

    decodable = bool(meta.has_video and meta.duration_seconds > 0.05)
    if not decodable:
        audit_errors.append("Output has no decodable video stream or near-zero duration.")

    sync_diff = round(abs(v_dur - a_dur), 3) if (meta.has_video and meta.has_audio) else 0.0
    if sync_diff > 0.25:
        audit_errors.append(f"Audio/video sync drift {sync_diff:.3f}s exceeds 0.25s tolerance.")

    black_segs, _ = _inspect_video_black_and_luma(vp, runner)
    if black_segs > 0:
        audit_errors.append(f"Detected {black_segs} extended black-frame segment(s).")

    loud = measure_loudness(vp)
    tp = loud.get("true_peak_db")
    lufs = loud.get("integrated_lufs")
    clipping = tp is not None and float(tp) > 0.0
    if clipping:
        audit_errors.append(f"Audio clipping detected (True Peak={tp} dBTP > 0.0).")

    missing: list[str] = []
    if project is not None:
        for m in detect_missing_media(project):
            if m["kind"] in ("clip", "overlay", "audio"):
                missing.append(f"{m['kind'].title()} #{m['id']}: {m['path']}")
    if missing:
        audit_errors.append(f"Project contains {len(missing)} missing source asset(s).")

    settings = get_settings()
    if expected_width and expected_height:
        exp_w, exp_h = int(expected_width), int(expected_height)
    else:
        exp_w, exp_h = settings.resolve_canvas_dimensions(aspect_ratio, quality)

    dim_ok = meta.has_video and (meta.video.width == exp_w and meta.video.height == exp_h)
    if not dim_ok:
        audit_errors.append(f"Dimension mismatch: expected {exp_w}x{exp_h}, got {meta.resolution_str}.")

    if require_audio and not meta.has_audio:
        audit_errors.append("Expected audio stream is missing.")

    fps_ok = True
    if expected_fps and expected_fps > 0 and meta.has_video:
        if abs(meta.video.fps - float(expected_fps)) > 1.0:
            fps_ok = False
            audit_errors.append(f"FPS mismatch: expected ~{expected_fps}, got {meta.video.fps:.2f}.")

    passed = (
        decodable
        and file_size > 0
        and dim_ok
        and fps_ok
        and (meta.has_audio or not require_audio)
        and sync_diff <= 0.25
        and black_segs == 0
        and len(missing) == 0
        and not clipping
    )

    rep_path: Optional[Path] = None
    report = ExportAuditReport(
        file_path=vp,
        aspect_ratio=aspect_ratio,
        quality=quality,
        resolution_str=meta.resolution_str,
        fps=meta.video.fps,
        duration_seconds=round(meta.duration_seconds, 2),
        video_stream_duration_sec=round(v_dur, 3),
        audio_stream_duration_sec=round(a_dur, 3),
        av_sync_diff_sec=sync_diff,
        has_video=meta.has_video,
        has_audio=meta.has_audio,
        black_frame_segments=black_segs,
        missing_assets=missing,
        integrated_lufs=lufs,
        true_peak_db=tp,
        clipping_detected=clipping,
        passed_audit=passed,
        video_codec=v_codec,
        audio_codec=a_codec,
        file_size_bytes=file_size,
        decodable=decodable,
        audit_errors=audit_errors,
    )
    if save_report:
        rep_path = vp.with_name(f"{vp.stem}_audit_report.json")
        report.report_path = rep_path
        with open(rep_path, "w", encoding="utf-8") as f:
            json.dump(report.model_dump(mode="json"), f, indent=2)
    return report


def export_dual_previews(
    project_or_path: Union[str, Path, CreativeProject],
    understanding: Optional[FootageUnderstandingReport] = None,
    user_brief: str = "",
    allow_api: Optional[bool] = None,
    overwrite: bool = True,
) -> tuple[ExportAuditReport, ExportAuditReport, CreativeQCReport, CreativeQCReport]:
    """
    Generate and audit low-resolution 16:9 and 9:16 previews with QC contact sheets
    before requesting final production approval.
    """
    project = (
        project_or_path
        if isinstance(project_or_path, CreativeProject)
        else load_creative_timeline(project_or_path)
    )

    p16 = render_creative_project(project, aspect_ratio="16:9", quality="preview", overwrite=overwrite)
    qc16 = evaluate_creative_quality(
        project,
        preview_video_path=p16,
        understanding=understanding,
        user_brief=user_brief,
        allow_api=allow_api,
        overwrite=True,
    )
    aud16 = audit_rendered_video(p16, project=project, aspect_ratio="16:9", quality="preview")

    p9 = render_creative_project(project, aspect_ratio="9:16", quality="preview", overwrite=overwrite)
    qc9 = evaluate_creative_quality(
        project,
        preview_video_path=p9,
        understanding=understanding,
        user_brief=user_brief,
        allow_api=allow_api,
        overwrite=True,
    )
    aud9 = audit_rendered_video(p9, project=project, aspect_ratio="9:16", quality="preview")

    return aud16, aud9, qc16, qc9


def check_source_supports_quality(project: CreativeProject, quality: str) -> tuple[bool, int]:
    """Verify whether source clip resolution natively supports target export quality (e.g. 4K >= 2560px)."""
    max_dim = 0
    for cl in project.clips:
        p = Path(cl.source_path).resolve()
        if p.exists():
            m = extract_metadata(p)
            if m.has_video:
                max_dim = max(max_dim, m.video.display_width, m.video.display_height)
    if quality.lower() == "4k":
        return max_dim >= 2560, max_dim
    return max_dim >= 640, max_dim


def export_verified_production(
    project_or_path: Union[str, Path, CreativeProject],
    aspect_ratio: str = "16:9",
    quality: str = "1080p",
    approved: bool = False,
    allow_upscale: bool = False,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
    export_config: Optional[ExportConfig] = None,
    progress_callback=None,
    cancel_event=None,
) -> ExportAuditReport:
    """
    Export an explicitly approved master (720p, 1080p, 4K, or custom ExportConfig)
    and run full post-export technical audit.
    """
    settings = get_settings()
    project = (
        project_or_path
        if isinstance(project_or_path, CreativeProject)
        else load_creative_timeline(project_or_path)
    )
    cfg = export_config or ExportConfig(
        aspect_ratio=aspect_ratio,
        quality=quality,
        allow_upscale=allow_upscale,
        overwrite=overwrite,
    )
    if output_path is not None:
        out_target = Path(output_path)
    elif cfg.output_dir and cfg.filename:
        out_target = Path(cfg.output_dir) / cfg.filename
    else:
        out_target = None

    q = cfg.quality.lower()
    if q in ("720p", "1080p", "4k", "custom") and not approved and project.approval_status != "APPROVED":
        raise PermissionError(
            f"Approval required before final {q} export of '{project.project_name}'. "
            f"Inspect previews/QC first and call approve_creative_timeline()."
        )

    ok, _warns, errs = validate_export_config(project, cfg)
    if not ok:
        raise ValueError(" ; ".join(errs))

    tw, th = cfg.resolve_dimensions()
    out_vid = render_creative_project(
        project,
        aspect_ratio=cfg.aspect_ratio,
        quality=q,
        approved=approved or (project.approval_status == "APPROVED"),
        output_path=out_target,
        overwrite=cfg.overwrite if export_config else overwrite,
        custom_width=cfg.custom_width if (q == "custom" or cfg.custom_width) else None,
        custom_height=cfg.custom_height if (q == "custom" or cfg.custom_height) else None,
        fps_override=cfg.fps if export_config else None,
        video_codec=cfg.video_codec,
        prefer_nvenc=cfg.prefer_nvenc,
        encoder_preset=cfg.encoder_preset if export_config else None,
        cq=cfg.cq if export_config else None,
        video_bitrate_kbps=cfg.video_bitrate_kbps,
        audio_codec=cfg.audio_codec,
        audio_bitrate=cfg.audio_bitrate,
        sample_rate=cfg.sample_rate,
        channels=cfg.channels,
        loudness_normalize=cfg.loudness_normalize,
        progress_callback=progress_callback,
        cancel_event=cancel_event,
    )
    audit = audit_rendered_video(
        out_vid,
        project=project,
        aspect_ratio=cfg.aspect_ratio,
        quality=q,
        expected_width=tw,
        expected_height=th,
        expected_fps=cfg.fps if export_config else None,
        save_report=True,
    )

    safe_proj = "".join(c if c.isalnum() or c in "-_" else "_" for c in project.project_name).strip("_") or "project"
    audit_json = settings.exports_dir / f"{safe_proj}_{cfg.aspect_ratio.replace(':', 'x')}_{q}_audit.json"
    with open(audit_json, "w", encoding="utf-8") as f:
        json.dump(audit.model_dump(mode="json"), f, indent=2)

    logger.info(
        "Verified production export: %s (%s, sync_diff=%.3fs, audit_passed=%s)",
        audit.file_path, audit.resolution_str, audit.av_sync_diff_sec, audit.passed_audit,
    )
    return audit


def estimate_package_size_bytes(project: CreativeProject) -> tuple[int, list[Path]]:
    """Compute unique referenced asset paths and total bytes before packaging."""
    seen: dict[str, Path] = {}
    candidates: list[Optional[Path]] = [
        *(c.source_path for c in project.clips),
        *(getattr(c.color_grade, "lut_path", None) for c in project.clips),
        *(o.source_path for o in project.overlays),
        *(a.source_path for a in project.audio_tracks),
        project.subtitle_srt,
        getattr(project.global_color_grade, "lut_path", None),
    ]
    for p in candidates:
        if p:
            rp = Path(p).resolve()
            if rp.exists() and rp.is_file():
                seen[str(rp).lower()] = rp
    files = list(seen.values())
    total = sum(f.stat().st_size for f in files)
    return total, files


def package_project(
    project_or_path: Union[str, Path, CreativeProject],
    destination_dir: Union[str, Path],
    create_zip: bool = False,
    overwrite: bool = False,
    progress_callback=None,
) -> dict[str, Any]:
    """
    Collect all referenced video, audio, image, subtitle, LUT, and project JSON files
    into a portable folder (with relative paths) and optional ZIP archive without
    ever modifying original source files.
    """
    settings = get_settings()
    project = (
        project_or_path
        if isinstance(project_or_path, CreativeProject)
        else load_creative_timeline(project_or_path)
    )
    dest_root = Path(destination_dir).resolve()
    settings.assert_safe_destination(dest_root)

    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in project.project_name).strip("_") or "project"
    pkg_dir = dest_root / f"{safe_name}_package"
    if pkg_dir.exists() and not overwrite:
        idx = 1
        while (dest_root / f"{safe_name}_package_{idx}").exists():
            idx += 1
        pkg_dir = dest_root / f"{safe_name}_package_{idx}"
    media_dir = pkg_dir / "media"
    luts_dir = pkg_dir / "luts"
    subs_dir = pkg_dir / "subtitles"
    for d in (pkg_dir, media_dir, luts_dir, subs_dir):
        d.mkdir(parents=True, exist_ok=True)

    cloned = project.model_copy(deep=True)
    copied_files: list[str] = []
    used_names: dict[str, str] = {}

    def _copy_asset(src: Optional[Path], target_sub: Path) -> Optional[Path]:
        if not src:
            return None
        rp = Path(src).resolve()
        if not rp.exists() or not rp.is_file():
            return src
        key = str(rp).lower()
        if key in used_names:
            return Path(used_names[key])
        out_name = rp.name
        dst = target_sub / out_name
        counter = 1
        while dst.exists():
            dst = target_sub / f"{rp.stem}_{counter}{rp.suffix}"
            counter += 1
        shutil.copy2(rp, dst)
        rel = dst.relative_to(pkg_dir)
        rel_str = rel.as_posix()
        used_names[key] = rel_str
        copied_files.append(rel_str)
        if progress_callback:
            progress_callback(len(copied_files), rp.name)
        return Path(rel_str)

    for c in cloned.clips:
        c.source_path = _copy_asset(c.source_path, media_dir) or c.source_path
        if getattr(c.color_grade, "lut_path", None):
            c.color_grade.lut_path = _copy_asset(c.color_grade.lut_path, luts_dir)
    for o in cloned.overlays:
        o.source_path = _copy_asset(o.source_path, media_dir) or o.source_path
    for a in cloned.audio_tracks:
        a.source_path = _copy_asset(a.source_path, media_dir) or a.source_path
    if cloned.subtitle_srt:
        cloned.subtitle_srt = _copy_asset(cloned.subtitle_srt, subs_dir)
    if getattr(cloned.global_color_grade, "lut_path", None):
        cloned.global_color_grade.lut_path = _copy_asset(cloned.global_color_grade.lut_path, luts_dir)

    proj_json_path = pkg_dir / f"{safe_name}_project.json"
    cloned.timeline_path = Path(proj_json_path.name)
    with open(proj_json_path, "w", encoding="utf-8") as f:
        json.dump(cloned.model_dump(mode="json"), f, indent=2)

    zip_path: Optional[Path] = None
    if create_zip:
        zip_target = dest_root / f"{pkg_dir.name}.zip"
        with zipfile.ZipFile(zip_target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in pkg_dir.rglob("*"):
                if item.is_file():
                    zf.write(item, arcname=item.relative_to(pkg_dir).as_posix())
        zip_path = zip_target

    return {
        "package_dir": str(pkg_dir),
        "project_file": str(proj_json_path),
        "zip_path": str(zip_path) if zip_path else None,
        "assets_copied": copied_files,
        "missing_assets": detect_missing_media(project),
    }


def run_autonomous_production(
    sources: list[Union[str, Path]],
    user_prompt: str,
    project_name: str = "autonomous_production",
    category: Optional[str] = None,
    intended_platform: Optional[str] = None,
    target_duration_sec: Optional[float] = None,
    concept_id: str = "A",
    allow_api: Optional[bool] = None,
    overwrite: bool = False,
) -> AutonomousProductionPackage:
    """
    Complete end-to-end Phase 12 Autonomous AI Video Production Pipeline:
    12A Ingest -> 12B Understand -> 12C Creative Director -> 12D Timeline -> 12E QC -> 12F 16:9 & 9:16 Previews.
    Leaves final high-res rendering gated on user approval (`PENDING_APPROVAL`).
    """
    settings = get_settings()
    safe_proj = "".join(c if c.isalnum() or c in "-_" else "_" for c in project_name).strip("_") or "project"

    manifest = ingest_media(sources=sources, project_name=project_name, generate_previews=True, overwrite=overwrite)
    understanding = analyze_footage(manifest, user_brief=user_prompt, project_name=project_name, allow_api=allow_api, overwrite=overwrite)
    plan = create_creative_director_plan(
        user_prompt=user_prompt,
        understanding=understanding,
        manifest=manifest,
        category=category,
        intended_platform=intended_platform,
        target_duration_sec=target_duration_sec,
        allow_api=allow_api,
        overwrite=overwrite,
    )
    project = build_autonomous_timeline(
        director_plan=plan,
        understanding=understanding,
        manifest=manifest,
        concept_id=concept_id,
        overwrite=overwrite,
    )
    aud16, aud9, qc16, qc9 = export_dual_previews(
        project,
        understanding=understanding,
        user_brief=user_prompt,
        allow_api=allow_api,
        overwrite=True,
    )

    pkg_path = settings.get_safe_output_path(settings.projects_dir / f"{safe_proj}_production_package.json", overwrite=overwrite)
    pkg = AutonomousProductionPackage(
        project_name=project_name,
        manifest_path=manifest.manifest_path,
        understanding_path=understanding.report_path,
        director_plan_path=plan.plan_path,
        timeline_path=project.timeline_path,
        preview_16_9=aud16,
        preview_9_16=aud9,
        qc_16_9=qc16,
        qc_9_16=qc9,
        approval_status=project.approval_status,
        package_path=pkg_path,
    )
    with open(pkg_path, "w", encoding="utf-8") as f:
        json.dump(pkg.model_dump(mode="json"), f, indent=2)

    logger.info("Autonomous production package ready for approval: %s", pkg_path)
    return pkg
