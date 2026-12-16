import logging
import shutil
import tempfile
from pathlib import Path
from typing import Optional, Union

from config.settings import get_settings
from core.creative_timeline import ColorGradeConfig
from core.ffmpeg_runner import FFmpegRunner, SAR_NORMALIZE_FILTER
from core.metadata import extract_metadata

logger = logging.getLogger("ColorEnhancement")

SUPPORTED_LUT_EXTENSIONS = {".cube", ".3dl", ".dat", ".m3d"}

COLOR_PRESETS: dict[str, ColorGradeConfig] = {
    "clean_neutral": ColorGradeConfig(
        preset="clean_neutral",
        brightness=0.01,
        contrast=1.05,
        saturation=1.05,
        gamma=1.0,
        temperature=0.0,
        tint=0.0,
        sharpen=0.25,
        denoise=0.0,
    ),
    "warm_food": ColorGradeConfig(
        preset="warm_food",
        brightness=0.03,
        contrast=1.14,
        saturation=1.22,
        gamma=1.02,
        temperature=0.22,   # Appetizing golden highlights & rich warm midtones
        tint=0.02,
        sharpen=0.45,
        denoise=1.5,
    ),
    "cinematic_teal_orange": ColorGradeConfig(
        preset="cinematic_teal_orange",
        brightness=-0.01,
        contrast=1.18,
        saturation=1.12,
        gamma=0.96,
        temperature=0.14,
        tint=-0.04,
        sharpen=0.35,
        denoise=1.5,
    ),
    "crisp_commercial": ColorGradeConfig(
        preset="crisp_commercial",
        brightness=0.04,
        contrast=1.15,
        saturation=1.15,
        gamma=1.03,
        temperature=0.05,
        tint=0.0,
        sharpen=0.60,
        denoise=2.0,
    ),
    "moody_film": ColorGradeConfig(
        preset="moody_film",
        brightness=-0.04,
        contrast=1.24,
        saturation=0.88,
        gamma=0.92,
        temperature=-0.10,
        tint=0.03,
        sharpen=0.25,
        denoise=2.5,
    ),
    "vibrant_social": ColorGradeConfig(
        preset="vibrant_social",
        brightness=0.03,
        contrast=1.16,
        saturation=1.28,
        gamma=1.04,
        temperature=0.08,
        tint=0.0,
        sharpen=0.50,
        denoise=1.0,
    ),
}


def validate_lut_file(lut_path: Union[str, Path]) -> Path:
    """Validate that a LUT file exists and uses a supported extension (.cube, .3dl)."""
    p = Path(lut_path).resolve()
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"LUT file not found: {p}")
    if p.suffix.lower() not in SUPPORTED_LUT_EXTENSIONS:
        raise ValueError(
            f"Unsupported LUT format '{p.suffix}'. Supported: {sorted(SUPPORTED_LUT_EXTENSIONS)}"
        )
    return p


def import_lut(lut_path: Union[str, Path], overwrite: bool = False) -> Path:
    """Import an external .cube/.3dl LUT non-destructively into writable user-data `assets/luts/`."""
    settings = get_settings()
    src = validate_lut_file(lut_path)
    luts_dir = settings.writable_assets_dir / "luts"
    luts_dir.mkdir(parents=True, exist_ok=True)
    target = settings.get_safe_output_path(luts_dir / src.name, overwrite=overwrite)
    shutil.copy2(src, target)
    logger.info("Imported LUT to writable user library: %s", target)
    return target


def resolve_grade_config(
    preset: Optional[str] = None,
    config: Optional[ColorGradeConfig] = None,
    **overrides,
) -> ColorGradeConfig:
    """
    Merge a base color preset (or explicit ColorGradeConfig) with manual parameter overrides.
    """
    if config is not None:
        base_data = config.model_dump()
    elif preset:
        key = preset.strip().lower()
        if key not in COLOR_PRESETS:
            raise ValueError(f"Unknown color preset '{preset}'. Available: {list(COLOR_PRESETS.keys())}")
        base_data = COLOR_PRESETS[key].model_dump()
    else:
        base_data = ColorGradeConfig().model_dump()

    for k, v in overrides.items():
        if v is not None and k in base_data:
            base_data[k] = v
    return ColorGradeConfig(**base_data)


def build_enhancement_filter_parts(cfg: ColorGradeConfig) -> list[str]:
    """Build deterministic FFmpeg video filter stages for grading, exposure, highlights/shadows, WB, LUT, denoise & sharpen."""
    parts: list[str] = []
    scale = max(0.0, min(1.5, float(getattr(cfg, "intensity", 1.0))))

    # 1. Denoise early before sharpening & color expansion
    if cfg.denoise > 0.0:
        d = min(10.0, max(0.2, float(cfg.denoise)))
        parts.append(f"hqdn3d={d:.2f}:{d * 0.75:.2f}:{d * 1.1:.2f}:{d * 0.85:.2f}")

    # 2. Optional 3D LUT application
    if cfg.lut_path is not None:
        lut = validate_lut_file(cfg.lut_path)
        lut_esc = str(lut).replace("\\", "/").replace(":", "\\:")
        interp = cfg.lut_interp if cfg.lut_interp in ("nearest", "trilinear", "tetrahedral") else "tetrahedral"
        parts.append(f"lut3d=file='{lut_esc}':interp={interp}")

    # 3. Exposure correction (EV stops)
    exp_ev = max(-2.5, min(2.5, float(getattr(cfg, "exposure", 0.0)) * scale))
    if abs(exp_ev) > 1e-4:
        parts.append(f"exposure=exposure={exp_ev:.3f}:black=0.0")

    # 4. Brightness, contrast, saturation & gamma (blended around neutral by `intensity`)
    br_eff = float(cfg.brightness) * scale
    ct_eff = 1.0 + (float(cfg.contrast) - 1.0) * scale
    sat_eff = 1.0 + (float(cfg.saturation) - 1.0) * scale
    gam_eff = 1.0 + (float(cfg.gamma) - 1.0) * scale

    has_eq = (
        abs(br_eff) > 1e-4
        or abs(ct_eff - 1.0) > 1e-4
        or abs(sat_eff - 1.0) > 1e-4
        or abs(gam_eff - 1.0) > 1e-4
    )
    if has_eq:
        br = max(-1.0, min(1.0, br_eff))
        ct = max(0.0, min(3.0, ct_eff))
        sat = max(0.0, min(3.0, sat_eff))
        gam = max(0.1, min(10.0, gam_eff))
        parts.append(f"eq=brightness={br:.3f}:contrast={ct:.3f}:saturation={sat:.3f}:gamma={gam:.3f}")

    # 5. White balance (temperature & tint), highlights, shadows + teal-orange styling
    temp = max(-1.0, min(1.0, float(cfg.temperature) * scale))
    tint = max(-1.0, min(1.0, float(cfg.tint) * scale))
    hi = max(-1.0, min(1.0, float(getattr(cfg, "highlights", 0.0)) * scale))
    sh = max(-1.0, min(1.0, float(getattr(cfg, "shadows", 0.0)) * scale))
    is_teal_orange = (cfg.preset or "").lower() == "cinematic_teal_orange"
    if abs(temp) > 1e-4 or abs(tint) > 1e-4 or abs(hi) > 1e-4 or abs(sh) > 1e-4 or is_teal_orange:
        rs = max(-1.0, min(1.0, (-0.10 * scale if is_teal_orange else 0.0) + temp * 0.14 + sh * 0.28))
        gs = max(-1.0, min(1.0, -tint * 0.12 + sh * 0.28))
        bs = max(-1.0, min(1.0, (0.12 * scale if is_teal_orange else 0.0) - temp * 0.16 + sh * 0.28))
        rm = max(-1.0, min(1.0, temp * 0.22))
        gm = max(-1.0, min(1.0, -tint * 0.22))
        bm = max(-1.0, min(1.0, -temp * 0.22))
        rh = max(-1.0, min(1.0, temp * 0.26 + hi * 0.28))
        gh = max(-1.0, min(1.0, -tint * 0.12 + hi * 0.28))
        bh = max(-1.0, min(1.0, -temp * 0.24 + hi * 0.28))
        parts.append(
            f"colorbalance=rs={rs:.3f}:gs={gs:.3f}:bs={bs:.3f}:"
            f"rm={rm:.3f}:gm={gm:.3f}:bm={bm:.3f}:"
            f"rh={rh:.3f}:gh={gh:.3f}:bh={bh:.3f}"
        )

    # 6. Sharpening
    if cfg.sharpen > 0.0:
        amt = max(0.1, min(2.0, float(cfg.sharpen)))
        parts.append(f"unsharp=5:5:{amt:.2f}:5:5:{amt * 0.35:.2f}")

    return parts


def _write_compare_ass(ass_path: Path, width: int, height: int, left_label: str = "BEFORE", right_label: str = "AFTER") -> None:
    """Write a crisp 2-panel ASS caption overlay labeling left/right halves cleanly without Fontconfig."""
    w = max(320, int(width))
    h = max(180, int(height))
    q1 = w // 4
    q3 = (3 * w) // 4
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {w}",
        f"PlayResY: {h}",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: TagL,Arial,18,&H00F7F2EE,&H000000FF,&H000A0A0A,&HC0101418,1,0,0,0,100,100,0,0,3,6,0,8,10,10,12,1",
        "Style: TagR,Arial,18,&H00FDC593,&H000000FF,&H000A0A0A,&HC0101418,1,0,0,0,100,100,0,0,3,6,0,8,10,10,12,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        f"Dialogue: 0,0:00:00.00,0:00:10.00,TagL,,0,0,0,,{{\\an7\\pos(10,8)}}{left_label}",
        f"Dialogue: 0,0:00:00.00,0:00:10.00,TagR,,0,0,0,,{{\\an7\\pos({w // 2 + 10},8)}}{right_label}",
    ]
    ass_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def render_color_before_after_preview(
    video_path: Union[str, Path],
    config: Optional[ColorGradeConfig] = None,
    preset: Optional[str] = None,
    time_sec: Optional[float] = None,
    width: int = 854,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = True,
) -> Path:
    """
    Generate a side-by-side BEFORE vs AFTER still image preview comparing
    original ungraded pixels (left half) against graded pixels (right half).
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    cfg = resolve_grade_config(preset=preset, config=config)
    meta = extract_metadata(src)
    seek_t = max(0.0, float(time_sec if time_sec is not None else min(1.5, meta.duration_seconds * 0.35)))
    half_w = max(160, (int(width) // 2) & ~1)
    tot_w = half_w * 2
    half_h = max(120, int(round(half_w * 9 / 16)) & ~1)

    if output_path is None:
        target = settings.previews_dir / f"{src.stem}_grade_compare.png"
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)

    grade_parts = build_enhancement_filter_parts(cfg)
    after_chain = ",".join(grade_parts) if grade_parts else "null"
    with tempfile.TemporaryDirectory(prefix="cmp_ass_") as tmp_d:
        ass_p = Path(tmp_d) / "labels.ass"
        _write_compare_ass(ass_p, tot_w, half_h, "BEFORE", "AFTER")
        ass_esc = str(ass_p).replace("\\", "/").replace(":", "\\:")
        fc = (
            f"[0:v]{SAR_NORMALIZE_FILTER},scale={half_w}:{half_h}:force_original_aspect_ratio=decrease,"
            f"pad={half_w}:{half_h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,split=2[orig][aft_src];"
            f"[aft_src]{after_chain}[aft];"
            f"[orig][aft]hstack=inputs=2,drawbox=x={half_w - 1}:y=0:w=2:h=ih:color=0x3B82F6:t=fill,"
            f"ass='{ass_esc}',format=rgb24[out]"
        )
        runner.run_ffmpeg(
            [
                "-ss", f"{seek_t:.3f}",
                "-i", str(src),
                "-filter_complex", fc,
                "-map", "[out]",
                "-frames:v", "1",
                str(final_out),
            ],
            description=f"Generate before/after grade comparison for {src.name}",
            show_progress=False,
        )
    return final_out


def enhance_video(
    video_path: Union[str, Path],
    preset: Optional[str] = "clean_neutral",
    config: Optional[ColorGradeConfig] = None,
    aspect_ratio: str = "auto",
    quality: str = "1080p",
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
    **overrides,
) -> Path:
    """
    Apply non-destructive cinematic enhancement: color grading preset + manual overrides,
    white balance, LUT (.cube/.3dl), denoise, sharpening, and optional 2-pass vidstab stabilization.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    cfg = resolve_grade_config(preset=preset, config=config, **overrides)
    meta = extract_metadata(src)
    eff_ratio = ("9:16" if meta.is_vertical else "16:9") if aspect_ratio == "auto" else aspect_ratio
    tw, th = settings.resolve_canvas_dimensions(eff_ratio, quality)

    if output_path is None:
        tag = cfg.preset or "graded"
        target = settings.clips_dir / f"{src.stem}_{tag}_{eff_ratio.replace(':', 'x')}_{quality}.mp4"
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)

    enhance_parts = build_enhancement_filter_parts(cfg)
    base_scale = (
        f"{SAR_NORMALIZE_FILTER},"
        f"scale={tw}:{th}:force_original_aspect_ratio=decrease,"
        f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
    )

    with tempfile.TemporaryDirectory(prefix="vidstab_") as tmp_dir:
        vf_chain: list[str] = [base_scale]

        if cfg.stabilize:
            trf_path = Path(tmp_dir) / "transforms.trf"
            trf_esc = str(trf_path).replace("\\", "/").replace(":", "\\:")
            # Pass 1: Analyze camera motion vectors
            runner.run_ffmpeg(
                [
                    "-i", str(src),
                    "-vf", f"{base_scale},vidstabdetect=shakiness=5:accuracy=12:result='{trf_esc}'",
                    "-f", "null", "-",
                ],
                description=f"Stabilize pass 1 (motion vectors) for {src.name}",
                total_duration=meta.duration_seconds,
            )
            vf_chain.append(
                f"vidstabtransform=input='{trf_esc}':smoothing={int(cfg.stabilize_smoothing)}:zoom=2:optzoom=1"
            )

        vf_chain.extend(enhance_parts)
        vf_chain.append("format=yuv420p")

        cmd = [
            "-i", str(src),
            "-vf", ",".join(vf_chain),
            *settings.get_video_encoder(prefer_nvenc=True),
        ]
        if meta.has_audio:
            cmd.extend(["-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.append("-an")
        cmd.extend(["-movflags", "+faststart", str(final_out)])

        runner.run_ffmpeg(
            cmd,
            description=f"Apply cinematic enhancement ({cfg.preset or 'custom'}) to {src.name}",
            total_duration=meta.duration_seconds,
        )

    logger.info("Enhanced video saved: %s (%dx%d)", final_out, tw, th)
    return final_out
