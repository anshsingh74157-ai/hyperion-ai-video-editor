import json
import logging
import tempfile
from pathlib import Path
from typing import Optional, Union
from pydantic import BaseModel, Field

from config.settings import get_settings
from core.creative_timeline import OverlaySpec
from core.ffmpeg_runner import FFmpegRunner, SAR_NORMALIZE_FILTER
from core.metadata import extract_metadata
from core.visual_analyzer import VisualAnalysisReport, analyze_video_with_gemini

logger = logging.getLogger("Compositor")

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}
SUPPORTED_BLEND_MODES = {"normal", "screen", "multiply", "overlay", "addition"}


class OverlaySuggestionItem(BaseModel):
    """Gemini/offline-suggested B-roll or overlay slot mapped strictly against verified real files."""
    scene_start: float
    scene_end: float
    suggestion_text: str
    visual_context: str = ""
    status: str = "ASSET_MISSING"  # "MATCHED" | "ASSET_MISSING"
    matched_asset: Optional[Path] = None


class OverlaySuggestionPlan(BaseModel):
    """Non-destructive B-roll / overlay recommendation plan (never invents missing files)."""
    source_file: Path
    api_status: str
    suggestions: list[OverlaySuggestionItem] = Field(default_factory=list)
    available_assets_checked: list[Path] = Field(default_factory=list)
    plan_path: Optional[Path] = None


def _compute_overlay_xy(
    position: str,
    canvas_w: int,
    canvas_h: int,
    ov_w_expr: str = "overlay_w",
    ov_h_expr: str = "overlay_h",
    custom_x: Optional[int] = None,
    custom_y: Optional[int] = None,
) -> tuple[str, str]:
    """Compute FFmpeg overlay x/y expressions respecting canvas safe margins."""
    pos = position.lower()
    if pos == "custom" and custom_x is not None and custom_y is not None:
        return str(int(custom_x)), str(int(custom_y))
    if pos == "fullscreen":
        return "0", "0"

    mx = int(canvas_w * 0.05)
    my_top = int(canvas_h * 0.05)
    my_bot = int(canvas_h * (0.14 if canvas_h > canvas_w else 0.06))

    mapping = {
        "top_left": (str(mx), str(my_top)),
        "top_right": (f"main_w-{ov_w_expr}-{mx}", str(my_top)),
        "bottom_left": (str(mx), f"main_h-{ov_h_expr}-{my_bot}"),
        "bottom_right": (f"main_w-{ov_w_expr}-{mx}", f"main_h-{ov_h_expr}-{my_bot}"),
        "center": (f"(main_w-{ov_w_expr})/2", f"(main_h-{ov_h_expr})/2"),
    }
    return mapping.get(pos, mapping["top_right"])


def _generate_shape_mask(
    width: int,
    height: int,
    mask_shape: str,
    feather_px: int,
    out_mask_path: Path,
    runner: FFmpegRunner,
) -> Path:
    """
    Pre-render a 1-frame grayscale alpha mask (for rounded corners or circular PiP)
    so runtime `alphamerge` runs at full speed without per-frame `geq` overhead.
    """
    radius = max(12, min(width, height) // 8)
    if mask_shape == "circle":
        cx, cy = width / 2.0, height / 2.0
        r = min(width, height) / 2.0 - 2.0
        edge = max(2.0, float(feather_px) + 2.0)
        expr = f"clip(255*(({r:.1f}-hypot(X-{cx:.1f},Y-{cy:.1f}))/{edge:.1f}+0.5),0,255)"
    else:  # rounded rectangle
        r = float(radius)
        # Signed distance to inset rectangle
        hx = width / 2.0 - r
        hy = height / 2.0 - r
        edge = max(2.0, float(feather_px) + 2.0)
        expr = (
            f"clip(255*(({r:.1f}-hypot(max(0,abs(X-{width/2.0:.1f})-{hx:.1f}),"
            f"max(0,abs(Y-{height/2.0:.1f})-{hy:.1f})))/{edge:.1f}+0.5),0,255)"
        )

    runner.run_ffmpeg(
        [
            "-f", "lavfi",
            "-i", f"color=c=black:s={width}x{height}:d=0.04,format=gray,geq='{expr}'",
            "-frames:v", "1",
            str(out_mask_path),
        ],
        description=f"Generate {mask_shape} alpha mask ({width}x{height})",
        show_progress=False,
    )
    return out_mask_path


def apply_overlays(
    base_video_path: Union[str, Path],
    overlays: list[OverlaySpec],
    aspect_ratio: str = "auto",
    quality: str = "1080p",
    fps: int = 30,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> Path:
    """
    Composite B-roll, Picture-in-Picture, or image/video overlays onto a base video
    with alpha transparency, chroma/color keying, masking, blend modes, and
    strict validation (never invents or substitutes missing overlay assets).
    """
    if not overlays:
        raise ValueError("apply_overlays requires at least one OverlaySpec.")

    settings = get_settings()
    runner = FFmpegRunner()
    base_src = Path(base_video_path).resolve()
    if not base_src.exists():
        raise FileNotFoundError(f"Base video not found: {base_src}")

    # Strict validation: never silently skip or substitute missing overlay files
    for ov in overlays:
        ov_p = Path(ov.source_path).resolve()
        if not ov_p.exists() or not ov_p.is_file():
            raise FileNotFoundError(
                f"Overlay asset #{ov.id} does not exist: {ov.source_path}. "
                f"Refusing to substitute missing asset."
            )
        if ov.blend_mode.lower() not in SUPPORTED_BLEND_MODES:
            raise ValueError(f"Unsupported blend_mode '{ov.blend_mode}'. Allowed: {sorted(SUPPORTED_BLEND_MODES)}")

    base_meta = extract_metadata(base_src)
    eff_ratio = ("9:16" if base_meta.is_vertical else "16:9") if aspect_ratio == "auto" else aspect_ratio
    tw, th = settings.resolve_canvas_dimensions(eff_ratio, quality)

    if output_path is None:
        target = settings.clips_dir / f"{base_src.stem}_composited_{eff_ratio.replace(':', 'x')}_{quality}.mp4"
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)

    with tempfile.TemporaryDirectory(prefix="comp_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        cmd: list[str] = ["-i", str(base_src)]
        fc_lines: list[str] = [
            f"[0:v]{SAR_NORMALIZE_FILTER},"
            f"scale={tw}:{th}:force_original_aspect_ratio=decrease,"
            f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={fps},format=yuv420p[base0]"
        ]

        cur_stream = "[base0]"
        input_idx = 1

        for idx, ov in enumerate(overlays):
            ov_p = Path(ov.source_path).resolve()
            is_image = ov_p.suffix.lower() in IMAGE_EXTENSIONS
            ov_meta = None if is_image else extract_metadata(ov_p)
            ov_dur = ov.duration_sec if ov.duration_sec is not None else (
                3.0 if is_image else max(0.5, min(ov_meta.duration_seconds, base_meta.duration_seconds - ov.start_sec))
            )
            start_s = max(0.0, float(ov.start_sec))
            end_s = min(base_meta.duration_seconds, start_s + max(0.2, float(ov_dur)))
            seg_dur = max(0.2, end_s - start_s)

            if is_image:
                cmd.extend(["-loop", "1", "-t", f"{seg_dur:.3f}", "-i", str(ov_p)])
            else:
                cmd.extend(["-i", str(ov_p)])
            ov_in_idx = input_idx
            input_idx += 1

            is_full = ov.position.lower() == "fullscreen" or ov.kind == "broll" and ov.width_ratio >= 0.98
            target_ov_w = tw if is_full else max(64, int(tw * max(0.1, min(1.0, ov.width_ratio))) // 2 * 2)

            ov_filters: list[str] = []
            if not is_image:
                ov_filters.append(f"trim=start=0:duration={seg_dur:.3f},setpts=PTS-STARTPTS")
                ov_filters.append(SAR_NORMALIZE_FILTER)

            if is_full:
                ov_filters.append(
                    f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th},setsar=1"
                )
                target_ov_h = th
            else:
                ov_filters.append(f"scale={target_ov_w}:-2,setsar=1")
                # Precompute approximate target_ov_h if shape masking is needed
                if is_image:
                    m_img = extract_metadata(ov_p)
                    src_w = max(1, m_img.video.width if m_img.has_video else target_ov_w)
                    src_h = max(1, m_img.video.height if m_img.has_video else int(target_ov_w * 9 / 16))
                else:
                    src_w = max(1, ov_meta.video.display_width)
                    src_h = max(1, ov_meta.video.display_height)
                target_ov_h = max(32, int(round(target_ov_w * (src_h / float(src_w)))) // 2 * 2)
                if ov.mask_shape in ("rounded", "circle"):
                    ov_filters.append(f"scale={target_ov_w}:{target_ov_h}")

            ov_filters.append("format=yuva420p")
            if ov.chromakey_color:
                ck_col = ov.chromakey_color if ov.chromakey_color.startswith("0x") else f"0x{ov.chromakey_color.lstrip('#')}"
                ov_filters.append(f"chromakey=color={ck_col}:similarity={ov.chromakey_similarity:.3f}:blend=0.05")

            ov_filters.append(f"fps={fps}")
            ov_filters.append(f"setpts=PTS+{start_s:.3f}/TB")

            ov_tag = f"[ov_prep_{idx}]"
            fc_lines.append(f"[{ov_in_idx}:v]{','.join(ov_filters)}{ov_tag}")

            # Optional rounded/circle static mask
            if ov.mask_shape in ("rounded", "circle"):
                mask_p = tmp_dir / f"mask_{idx}.png"
                _generate_shape_mask(target_ov_w, target_ov_h, ov.mask_shape, ov.feather_px, mask_p, runner)
                cmd.extend(["-loop", "1", "-t", f"{seg_dur:.3f}", "-i", str(mask_p)])
                m_idx = input_idx
                input_idx += 1
                fc_lines.append(
                    f"[{m_idx}:v]format=gray,fps={fps},setpts=PTS+{start_s:.3f}/TB[msk_{idx}]"
                )
                fc_lines.append(f"{ov_tag}[msk_{idx}]alphamerge[ov_masked_{idx}]")
                ov_tag = f"[ov_masked_{idx}]"

            opacity = max(0.0, min(1.0, float(ov.opacity)))
            if opacity < 0.999:
                fc_lines.append(f"{ov_tag}colorchannelmixer=aa={opacity:.3f}[ov_alpha_{idx}]")
                ov_tag = f"[ov_alpha_{idx}]"

            x_expr, y_expr = _compute_overlay_xy(
                ov.position, tw, th, custom_x=ov.custom_x, custom_y=ov.custom_y
            )
            next_stream = f"[comp_{idx + 1}]" if idx < len(overlays) - 1 else "[vout]"

            mode = ov.blend_mode.lower()
            if mode == "normal":
                fc_lines.append(
                    f"{cur_stream}{ov_tag}overlay=x={x_expr}:y={y_expr}:"
                    f"enable='between(t,{start_s:.3f},{end_s:.3f})':eof_action=pass{next_stream}"
                )
            else:
                neutral = "white" if mode == "multiply" else ("gray" if mode == "overlay" else "black")
                fc_lines.append(f"color=c={neutral}:s={tw}x{th}:r={fps}:d={base_meta.duration_seconds:.3f},format=yuva420p[padbg_{idx}]")
                fc_lines.append(
                    f"[padbg_{idx}]{ov_tag}overlay=x={x_expr}:y={y_expr}:eof_action=pass,format=yuv420p[ovfull_{idx}]"
                )
                fc_lines.append(
                    f"{cur_stream}format=yuv420p[b_rgb_{idx}];"
                    f"[b_rgb_{idx}][ovfull_{idx}]blend=all_mode={mode}:all_opacity={opacity:.3f}:"
                    f"enable='between(t,{start_s:.3f},{end_s:.3f})'{next_stream}"
                )

            cur_stream = next_stream

        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as sf:
            sf.write(";\n".join(fc_lines))
            script_path = Path(sf.name)

        try:
            cmd.extend(["-/filter_complex", str(script_path), "-map", "[vout]"])
            if base_meta.has_audio:
                cmd.extend(["-map", "0:a:0", "-c:a", "aac", "-b:a", "192k"])
            else:
                cmd.append("-an")
            cmd.extend([*settings.get_video_encoder(prefer_nvenc=True), "-movflags", "+faststart", str(final_out)])
            runner.run_ffmpeg(
                cmd,
                description=f"Composite {len(overlays)} overlay(s) onto {base_src.name}",
                total_duration=base_meta.duration_seconds,
            )
        finally:
            if script_path.exists():
                script_path.unlink()

    logger.info("Composited video saved: %s (%dx%d)", final_out, tw, th)
    return final_out


def suggest_verified_overlays(
    video_path: Union[str, Path],
    available_assets: Optional[list[Union[str, Path]]] = None,
    analysis_report: Optional[Union[str, Path, VisualAnalysisReport]] = None,
    allow_api: Optional[bool] = None,
    output_plan_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> OverlaySuggestionPlan:
    """
    Generate scene-aware overlay/B-roll suggestions from Gemini Vision (or offline fallback)
    and match them strictly against real existing files in `available_assets` or `assets/images/`.
    Never invents unavailable files or silently substitutes unrelated footage.
    """
    settings = get_settings()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Video file not found: {src}")

    if isinstance(analysis_report, VisualAnalysisReport):
        report = analysis_report
    elif analysis_report is not None:
        with open(Path(analysis_report), "r", encoding="utf-8") as f:
            report = VisualAnalysisReport(**json.load(f))
    else:
        report = analyze_video_with_gemini(src, allow_api=allow_api, overwrite=True)

    # Collect ONLY real verified files on disk
    verified_pool: list[Path] = []
    if available_assets:
        for item in available_assets:
            p = Path(item).resolve()
            if p.exists() and p.is_file():
                verified_pool.append(p)
    img_dir = settings.assets_dir / "images"
    if img_dir.exists():
        for p in sorted(img_dir.iterdir()):
            if p.is_file() and p.resolve() not in verified_pool:
                verified_pool.append(p.resolve())

    suggestions: list[OverlaySuggestionItem] = []
    for scene in report.scenes:
        sugg_txt = (scene.suggested_broll or "").strip()
        if not sugg_txt:
            continue
        keywords = {
            w.lower().strip(".,!?()[]{}")
            for w in (sugg_txt + " " + " ".join(scene.objects_detected)).split()
            if len(w) >= 4
        }
        matched: Optional[Path] = None
        for cand in verified_pool:
            stem_words = set(cand.stem.lower().replace("-", "_").split("_"))
            if keywords & stem_words:
                matched = cand
                break

        suggestions.append(
            OverlaySuggestionItem(
                scene_start=scene.start_time,
                scene_end=scene.end_time,
                suggestion_text=sugg_txt,
                visual_context=scene.visual_summary,
                status="MATCHED" if matched else "ASSET_MISSING",
                matched_asset=matched,
            )
        )

    target = Path(output_plan_path) if output_plan_path else settings.projects_dir / f"{src.stem}_overlay_plan.json"
    final_plan = settings.get_safe_output_path(target, overwrite=overwrite)
    plan = OverlaySuggestionPlan(
        source_file=src,
        api_status=report.api_status,
        suggestions=suggestions,
        available_assets_checked=verified_pool,
        plan_path=final_plan,
    )
    with open(final_plan, "w", encoding="utf-8") as f:
        json.dump(plan.model_dump(mode="json"), f, indent=2)

    logger.info("Overlay plan generated (%d suggestions, %d verified assets): %s", len(suggestions), len(verified_pool), final_plan)
    return plan
