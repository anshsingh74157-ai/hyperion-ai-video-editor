import logging
import re
import textwrap
from pathlib import Path
from typing import Optional, Union
from pydantic import BaseModel, Field

from config.settings import get_settings
from core.creative_timeline import SubtitleStyleConfig
from core.ffmpeg_runner import FFmpegRunner, SAR_NORMALIZE_FILTER
from core.metadata import extract_metadata

logger = logging.getLogger("SubtitleStyler")

class SubtitleStylePreset(BaseModel):
    name: str
    font_name: str
    font_size_16_9: int
    font_size_9_16: int
    primary_color: str   # ASS format: &HAABBGGRR
    outline_color: str
    back_color: str      # Shadow color
    bold: int = 1
    italic: int = 0
    outline: float = 3.0
    shadow: float = 2.0
    alignment_16_9: int = 2   # Bottom center
    alignment_9_16: int = 2    # Bottom center with safe-zone margin
    margin_v_16_9: int = 60
    margin_v_9_16: int = 380  # Safe zone avoiding TikTok/Shorts UI overlay
    animation_prefix: str = "" # e.g. pop-in scaling

STYLE_PRESETS: dict[str, SubtitleStylePreset] = {
    "bold_yellow": SubtitleStylePreset(
        name="bold_yellow",
        font_name="Arial",
        font_size_16_9=48,
        font_size_9_16=66,
        primary_color="&H0000FFFF",  # Bright Yellow
        outline_color="&H00000000",  # Solid Black
        back_color="&H80000000",     # Semi-transparent Black Shadow
        bold=1,
        outline=3.5,
        shadow=2.5,
        animation_prefix=r"{\fscx108\fscy108\t(0,70,\fscx100\fscy100)}"
    ),
    "clean_white": SubtitleStylePreset(
        name="clean_white",
        font_name="Arial",
        font_size_16_9=44,
        font_size_9_16=62,
        primary_color="&H00FFFFFF",  # Pure White
        outline_color="&H00151515",  # Dark Charcoal
        back_color="&HA0000000",
        bold=1,
        outline=2.5,
        shadow=1.5,
        animation_prefix=""
    ),
    "cinema": SubtitleStylePreset(
        name="cinema",
        font_name="Times New Roman",
        font_size_16_9=42,
        font_size_9_16=58,
        primary_color="&H00F0F0F0",  # Warm Off-White
        outline_color="&H00000000",
        back_color="&HB0000000",
        bold=0,
        italic=1,
        outline=1.8,
        shadow=1.5,
        animation_prefix=""
    ),
    "neon_cyan": SubtitleStylePreset(
        name="neon_cyan",
        font_name="Arial",
        font_size_16_9=48,
        font_size_9_16=66,
        primary_color="&H00FFFF00",  # Cyan (&H00FFFF00 in BGR)
        outline_color="&H00600000",  # Deep Blue outline
        back_color="&H4000FFFF",     # Glow shadow
        bold=1,
        outline=3.2,
        shadow=2.0,
        animation_prefix=r"{\fscx106\fscy106\t(0,80,\fscx100\fscy100)}"
    )
}

class ParsedSubtitle(BaseModel):
    index: int
    start_sec: float
    end_sec: float
    text: str

def parse_srt_time(ts: str) -> float:
    """Convert SRT timestamp (00:01:23,456) to seconds."""
    ts = ts.strip().replace(",", ".")
    parts = ts.split(":")
    if len(parts) == 3:
        h, m, s = parts
        return int(h) * 3600 + int(m) * 60 + float(s)
    elif len(parts) == 2:
        m, s = parts
        return int(m) * 60 + float(s)
    return float(ts)

def format_ass_time(seconds: float) -> str:
    """Convert seconds to ASS timestamp: H:MM:SS.cc (centiseconds)"""
    if seconds < 0:
        seconds = 0.0
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    centis = int(round((seconds - int(seconds)) * 100))
    if centis >= 100:
        secs += 1
        centis = 0
    return f"{hours}:{minutes:02d}:{secs:02d}.{centis:02d}"

def parse_srt_file(srt_path: Path) -> list[ParsedSubtitle]:
    """Parse standard SRT file into a list of subtitle objects."""
    if not srt_path.exists():
        raise FileNotFoundError(f"SRT file not found: {srt_path}")

    with open(srt_path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    blocks = re.split(r"\n\s*\n", content.strip())
    subtitles = []

    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        try:
            # First line is index or timestamp
            if "-->" in lines[0]:
                time_line = lines[0]
                text_lines = lines[1:]
                idx = len(subtitles) + 1
            elif "-->" in lines[1]:
                idx = int(lines[0]) if lines[0].isdigit() else len(subtitles) + 1
                time_line = lines[1]
                text_lines = lines[2:]
            else:
                continue

            start_str, end_str = time_line.split("-->")
            start_sec = parse_srt_time(start_str)
            end_sec = parse_srt_time(end_str)
            text = "\n".join(text_lines)

            subtitles.append(
                ParsedSubtitle(
                    index=idx,
                    start_sec=round(start_sec, 3),
                    end_sec=round(end_sec, 3),
                    text=text
                )
            )
        except Exception as e:
            logger.debug("Skipping unparseable subtitle block: %s (%s)", block, e)

    return subtitles

def wrap_subtitle_text(text: str, max_chars_per_line: int = 48) -> str:
    """
    Wrap subtitle text at word boundaries while preserving original line breaks.
    """
    wrapped_lines: list[str] = []
    for raw_line in text.splitlines():
        cleaned = raw_line.strip()
        if not cleaned:
            continue
        chunks = textwrap.wrap(
            cleaned,
            width=max_chars_per_line,
            break_long_words=False,
            break_on_hyphens=False,
        )
        wrapped_lines.extend(chunks if chunks else [cleaned])
    return r"\N".join(wrapped_lines)


def _hex_to_ass(hex_color: str, alpha_hex: str = "00") -> str:
    clean = hex_color.strip().lstrip("#").replace("0x", "").replace("0X", "")
    if len(clean) != 6:
        raise ValueError(f"Expected 6-digit hex color, got: '{hex_color}'")
    r, g, b = clean[0:2], clean[2:4], clean[4:6]
    return f"&H{alpha_hex.upper()}{b.upper()}{g.upper()}{r.upper()}"


_POS_TO_ASS_ALIGN: dict[str, int] = {
    "bottom_left": 1,
    "bottom_center": 2,
    "bottom_right": 3,
    "center_left": 4,
    "center": 5,
    "center_right": 6,
    "top_left": 7,
    "top_center": 8,
    "top_right": 9,
}

_SUB_ANIM_PREFIX: dict[str, str] = {
    "none": "",
    "pop": r"{\fscx108\fscy108\t(0,70,\fscx100\fscy100)}",
    "kinetic_pop": r"{\fscx85\fscy85\t(0,120,\fscx106\fscy106)\t(120,190,\fscx100\fscy100)}",
    "slide_up_minimal": r"{\fad(140,100)\fscx96\fscy96\t(0,140,\fscx100\fscy100)}",
    "impact_ad": r"{\fscx118\fscy118\t(0,140,\fscx100\fscy100)}",
    "typewriter": r"{\fad(80,80)}",
}


def convert_srt_to_ass(
    srt_path: Union[str, Path],
    output_ass_path: Optional[Union[str, Path]] = None,
    preset_name: str = "bold_yellow",
    is_vertical: bool = False,
    max_chars_per_line: Optional[int] = None,
    overwrite: bool = False,
    style_config: Optional[SubtitleStyleConfig] = None,
    occupied_regions: Optional[list[tuple[float, float, str]]] = None,
) -> Path:
    """
    Convert an SRT subtitle file into an ASS file with custom visual styling,
    positioning, letter/line spacing, timing offset, overlap avoidance, and line wrapping.
    """
    settings = get_settings()
    src_srt = Path(srt_path).resolve()
    eff_preset_name = style_config.preset if (style_config and style_config.preset) else preset_name
    preset = STYLE_PRESETS.get(eff_preset_name, STYLE_PRESETS["bold_yellow"])

    if output_ass_path is None:
        vert_tag = "_vert" if is_vertical else ""
        target = settings.subtitles_dir / f"{src_srt.stem}_{preset.name}{vert_tag}.ass"
    else:
        target = Path(output_ass_path)

    final_ass = settings.get_safe_output_path(target, overwrite=overwrite)
    subtitles = parse_srt_file(src_srt)

    # Dimensions & wrapping width
    play_res_x = 1080 if is_vertical else 1920
    play_res_y = 1920 if is_vertical else 1080
    font_name = (style_config.font_family if (style_config and style_config.font_family) else preset.font_name)
    base_size = preset.font_size_9_16 if is_vertical else preset.font_size_16_9
    font_size = int(style_config.font_size) if (style_config and style_config.font_size) else base_size
    primary_color = (
        _hex_to_ass(style_config.text_color_hex)
        if (style_config and style_config.text_color_hex)
        else preset.primary_color
    )
    outline_color = (
        _hex_to_ass(style_config.outline_color_hex)
        if (style_config and style_config.outline_color_hex)
        else preset.outline_color
    )
    back_color = (
        _hex_to_ass(style_config.box_color_hex, "40")
        if (style_config and style_config.box_enabled and style_config.box_color_hex)
        else ("&H500A0A0C" if (style_config and style_config.box_enabled) else preset.back_color)
    )
    bold = (1 if style_config.font_bold else 0) if (style_config and style_config.font_bold is not None) else preset.bold
    italic = (1 if style_config.font_italic else 0) if (style_config and style_config.font_italic is not None) else preset.italic
    outline = float(style_config.outline_thickness) if (style_config and style_config.outline_thickness is not None) else preset.outline
    shadow = float(style_config.shadow_depth) if (style_config and style_config.shadow_depth is not None) else preset.shadow
    border_style = 3 if (style_config and style_config.box_enabled) else 1
    spacing = float(style_config.letter_spacing) if style_config else 0.0
    line_spacer = max(0, int(style_config.line_spacing)) if style_config else 0

    base_margin_v = preset.margin_v_9_16 if is_vertical else preset.margin_v_16_9
    margin_v = int(style_config.margin_v) if (style_config and style_config.margin_v is not None) else base_margin_v
    base_align = preset.alignment_9_16 if is_vertical else preset.alignment_16_9
    alignment = (
        _POS_TO_ASS_ALIGN.get(style_config.position.lower(), base_align)
        if (style_config and style_config.position)
        else base_align
    )
    wrap_width = max_chars_per_line if max_chars_per_line is not None else (28 if is_vertical else 52)

    anim_prefix = preset.animation_prefix
    if style_config and style_config.animation_preset:
        anim_prefix = _SUB_ANIM_PREFIX.get(style_config.animation_preset.lower(), preset.animation_prefix)
    time_offset = float(style_config.time_offset_sec) if style_config else 0.0
    avoid_overlap = bool(style_config.avoid_overlap) if style_config else True

    # Generate ASS content
    ass_lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {play_res_x}",
        f"PlayResY: {play_res_y}",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        (
            f"Style: Default,{font_name},{font_size},"
            f"{primary_color},&H000000FF,{outline_color},{back_color},"
            f"{bold},{italic},0,0,100,100,{spacing:.2f},0,{border_style},{outline:.1f},{shadow:.1f},"
            f"{alignment},40,40,{margin_v},1"
        ),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    for sub in subtitles:
        st_sec = max(0.0, sub.start_sec + time_offset)
        en_sec = max(st_sec + 0.15, sub.end_sec + time_offset)
        start_t = format_ass_time(st_sec)
        end_t = format_ass_time(en_sec)
        wrapped_text = wrap_subtitle_text(sub.text, max_chars_per_line=wrap_width)
        if line_spacer > 0 and r"\N" in wrapped_text:
            spacer_tag = rf"{{\fs{line_spacer}}} \N{{\fs{font_size}}}"
            wrapped_text = wrapped_text.replace(r"\N", r"\N" + spacer_tag)

        # Safe overlap avoidance when another graphic/overlay occupies the bottom band
        override_tag = anim_prefix
        if avoid_overlap and occupied_regions and alignment in (1, 2, 3):
            bottom_busy = any(
                (reg_start < en_sec and reg_end > st_sec) and ("bottom" in reg_pos or reg_pos == "center")
                for reg_start, reg_end, reg_pos in occupied_regions
            )
            if bottom_busy:
                override_tag = rf"{{\an8}}{anim_prefix}"

        styled_text = f"{override_tag}{wrapped_text}"
        ass_lines.append(f"Dialogue: 0,{start_t},{end_t},Default,,0,0,0,,{styled_text}")

    with open(final_ass, "w", encoding="utf-8") as f:
        f.write("\n".join(ass_lines) + "\n")

    logger.info("Generated ASS subtitle file: %s (%d events)", final_ass, len(subtitles))
    return final_ass

def burn_subtitles(
    video_path: Union[str, Path],
    subtitles_path: Union[str, Path],
    output_path: Optional[Union[str, Path]] = None,
    style_preset: str = "bold_yellow",
    is_vertical: bool = False,
    overwrite: bool = False
) -> Path:
    """
    Burn styled subtitles directly into a video file using FFmpeg and GPU NVENC.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src_video = Path(video_path).resolve()
    src_subs = Path(subtitles_path).resolve()

    if not src_video.exists():
        raise FileNotFoundError(f"Video not found: {src_video}")
    if not src_subs.exists():
        raise FileNotFoundError(f"Subtitles not found: {src_subs}")

    meta = extract_metadata(src_video)
    effective_vertical = is_vertical or meta.is_vertical

    # If SRT is provided, convert to ASS for custom styling
    if src_subs.suffix.lower() == ".srt":
        ass_path = convert_srt_to_ass(
            src_subs,
            preset_name=style_preset,
            is_vertical=effective_vertical,
            overwrite=True
        )
    else:
        ass_path = src_subs

    if output_path is None:
        target = settings.clips_dir / f"{src_video.stem}_subbed_{style_preset}{src_video.suffix}"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    # Windows path escape for FFmpeg filter syntax: forward slashes + colon escaped
    escaped_ass = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
    if meta.video and meta.video.sample_aspect_ratio != "1:1":
        vf = f"{SAR_NORMALIZE_FILTER},ass='{escaped_ass}'"
    else:
        vf = f"ass='{escaped_ass}'"

    encoder_args = settings.get_video_encoder(prefer_nvenc=True)

    cmd = [
        "-i", str(src_video),
        "-vf", vf,
        *encoder_args,
        "-c:a", "copy",
        str(final_output)
    ]

    runner.run_ffmpeg(cmd, description=f"Burn styled subtitles ({style_preset}) into {src_video.name}", total_duration=meta.duration_seconds)
    return final_output

def preview_styled_subtitles(
    video_path: Union[str, Path],
    subtitles_path: Union[str, Path],
    style_preset: str = "bold_yellow",
    is_vertical: bool = False,
    height: int = 480,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False
) -> Path:
    """
    Generate a lightweight, low-resolution proxy preview with burnt-in styled subtitles.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src_video = Path(video_path).resolve()
    src_subs = Path(subtitles_path).resolve()

    if not src_video.exists():
        raise FileNotFoundError(f"Video not found: {src_video}")
    if not src_subs.exists():
        raise FileNotFoundError(f"Subtitles not found: {src_subs}")

    meta = extract_metadata(src_video)
    effective_vertical = is_vertical or meta.is_vertical

    # Convert to ASS
    if src_subs.suffix.lower() == ".srt":
        ass_path = convert_srt_to_ass(
            src_subs,
            preset_name=style_preset,
            is_vertical=effective_vertical,
            overwrite=True
        )
    else:
        ass_path = src_subs

    if output_path is None:
        target = settings.previews_dir / f"{src_video.stem}_sub_preview_{style_preset}{src_video.suffix}"
    else:
        target = Path(output_path)

    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    escaped_ass = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
    vf = f"{SAR_NORMALIZE_FILTER},scale=-2:{height},ass='{escaped_ass}'"

    # Fast NVENC preview
    if settings.is_nvenc_available():
        vcodec = ["-c:v", "h264_nvenc", "-preset", "p2", "-b:v", "1200k"]
    else:
        vcodec = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28"]

    cmd = [
        "-i", str(src_video),
        "-vf", vf,
        *vcodec,
        "-c:a", "aac",
        "-b:a", "128k",
        str(final_output)
    ]

    runner.run_ffmpeg(cmd, description=f"Generate styled subtitle preview for {src_video.name}")
    return final_output
