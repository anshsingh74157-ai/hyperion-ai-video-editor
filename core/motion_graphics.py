import logging
import tempfile
import textwrap
from pathlib import Path
from typing import Optional, Union
from pydantic import BaseModel

from config.settings import get_settings
from core.creative_timeline import CreativeProject, MotionGraphicSpec, SubtitleStyleConfig
from core.ffmpeg_runner import FFmpegRunner, SAR_NORMALIZE_FILTER
from core.metadata import extract_metadata
from core.subtitle_styler import convert_srt_to_ass, format_ass_time, parse_srt_file, wrap_subtitle_text

logger = logging.getLogger("MotionGraphics")


class TypographyPreset(BaseModel):
    """Typography, color palette, and default animation profile for motion graphics."""
    name: str
    title_font: str
    subtitle_font: str
    title_size_16_9: int
    title_size_9_16: int
    subtitle_size_16_9: int
    subtitle_size_9_16: int
    text_color_ass: str       # &H00BBGGRR
    subtitle_color_ass: str   # &H00BBGGRR
    accent_color_ass: str     # &H00BBGGRR
    plate_color_ass: str      # &HAABBGGRR (higher AA = more transparent)
    outline_color_ass: str    # &H00BBGGRR
    bold: int = 1
    italic: int = 0
    outline: float = 2.5
    shadow: float = 1.5
    default_bg_hex: str = "0x11151C"


TYPOGRAPHY_PRESETS: dict[str, TypographyPreset] = {
    "modern_bold": TypographyPreset(
        name="modern_bold",
        title_font="Arial",
        subtitle_font="Arial",
        title_size_16_9=74,
        title_size_9_16=64,
        subtitle_size_16_9=40,
        subtitle_size_9_16=36,
        text_color_ass="&H00FFFFFF",
        subtitle_color_ass="&H00E0E4EA",
        accent_color_ass="&H00268BFF",   # Vibrant amber-orange (BGR)
        plate_color_ass="&H28181411",    # Deep charcoal 85% opaque
        outline_color_ass="&H000A0A0A",
        bold=1,
        outline=2.5,
        shadow=1.5,
        default_bg_hex="0x111418",
    ),
    "cinema_serif": TypographyPreset(
        name="cinema_serif",
        title_font="Georgia",
        subtitle_font="Arial",
        title_size_16_9=72,
        title_size_9_16=60,
        subtitle_size_16_9=36,
        subtitle_size_9_16=32,
        text_color_ass="&H00F2F6FA",
        subtitle_color_ass="&H00C8D4E0",
        accent_color_ass="&H0048C8F5",   # Warm metallic gold (BGR)
        plate_color_ass="&H3014100C",
        outline_color_ass="&H00080808",
        bold=0,
        italic=0,
        outline=1.8,
        shadow=2.0,
        default_bg_hex="0x0C1014",
    ),
    "food_warm": TypographyPreset(
        name="food_warm",
        title_font="Arial",
        subtitle_font="Georgia",
        title_size_16_9=76,
        title_size_9_16=64,
        subtitle_size_16_9=40,
        subtitle_size_9_16=36,
        text_color_ass="&H00EBF7FF",   # Warm cream
        subtitle_color_ass="&H00BCE0FF",
        accent_color_ass="&H001F55FF",   # Appetizing chili-terracotta (BGR)
        plate_color_ass="&H24161D2B",    # Deep roasted espresso
        outline_color_ass="&H000B0E14",
        bold=1,
        outline=2.8,
        shadow=2.0,
        default_bg_hex="0x2B1D16",
    ),
    "tech_neon": TypographyPreset(
        name="tech_neon",
        title_font="Bahnschrift",
        subtitle_font="Calibri",
        title_size_16_9=74,
        title_size_9_16=64,
        subtitle_size_16_9=38,
        subtitle_size_9_16=34,
        text_color_ass="&H00FFFF00",   # Electric cyan (BGR)
        subtitle_color_ass="&H00FFFFFF",
        accent_color_ass="&H00D433FF",   # Neon magenta (BGR)
        plate_color_ass="&H28220D14",
        outline_color_ass="&H00401008",
        bold=1,
        outline=3.0,
        shadow=2.0,
        default_bg_hex="0x120B20",
    ),
    "minimal_clean": TypographyPreset(
        name="minimal_clean",
        title_font="Calibri",
        subtitle_font="Calibri",
        title_size_16_9=68,
        title_size_9_16=58,
        subtitle_size_16_9=36,
        subtitle_size_9_16=32,
        text_color_ass="&H00FAFAFA",
        subtitle_color_ass="&H00D0D6DC",
        accent_color_ass="&H009CD410",   # Crisp emerald teal (BGR)
        plate_color_ass="&H361A1A1A",
        outline_color_ass="&H00101010",
        bold=1,
        outline=1.5,
        shadow=1.0,
        default_bg_hex="0x18181A",
    ),
}


def hex_to_ass_color(hex_color: str, alpha_hex: str = "00") -> str:
    """Convert '#RRGGBB' or '0xRRGGBB' to ASS '&HAABBGGRR' format."""
    clean = hex_color.strip().lstrip("#").replace("0x", "").replace("0X", "")
    if len(clean) != 6:
        raise ValueError(f"Expected 6-digit hex color, got: '{hex_color}'")
    r, g, b = clean[0:2], clean[2:4], clean[4:6]
    return f"&H{alpha_hex.upper()}{b.upper()}{g.upper()}{r.upper()}"


def _ass_color_only(ass_color: str) -> str:
    """Strip alpha from '&HAABBGGRR' -> '&H00BBGGRR' for \\1c override tags."""
    c = ass_color.strip()
    if len(c) == 10 and c.upper().startswith("&H"):
        return f"&H00{c[4:]}"
    return c


def _escape_ass_text(text: str) -> str:
    """Escape curly braces and newlines for safe ASS Dialogue rendering."""
    cleaned = text.replace("{", r"\{").replace("}", r"\}").replace("\r\n", "\n")
    return cleaned.replace("\n", r"\N")


def _wrap_for_canvas(text: str, is_vertical: bool, is_subtitle: bool = False) -> str:
    max_chars = (28 if is_subtitle else 20) if is_vertical else (48 if is_subtitle else 32)
    lines = []
    for raw_line in text.replace("\r\n", "\n").splitlines():
        wrapped = textwrap.wrap(raw_line.strip(), width=max_chars)
        lines.extend(wrapped if wrapped else [""])
    return r"\N".join(_escape_ass_text(ln) for ln in lines)


def _resolve_anchor_point(
    position: str,
    play_w: int,
    play_h: int,
    custom_x: Optional[int] = None,
    custom_y: Optional[int] = None,
) -> tuple[int, int, int]:
    """
    Resolve (x, y, ass_alignment) for a given canvas size and named position.
    Respects 9:16 safe margins when positioned near bottom/top edges.
    """
    if position == "custom" and custom_x is not None and custom_y is not None:
        return int(custom_x), int(custom_y), 5

    is_vert = play_h > play_w
    margin_x = int(play_w * 0.07)
    margin_top = int(play_h * (0.10 if is_vert else 0.08))
    margin_bottom = int(play_h * (0.22 if is_vert else 0.11))

    coords = {
        "top_left": (margin_x, margin_top, 7),
        "top_center": (play_w // 2, margin_top, 8),
        "top_right": (play_w - margin_x, margin_top, 9),
        "center": (play_w // 2, play_h // 2, 5),
        "bottom_left": (margin_x, play_h - margin_bottom, 1),
        "bottom_center": (play_w // 2, play_h - margin_bottom, 2),
        "bottom_right": (play_w - margin_x, play_h - margin_bottom, 3),
    }
    return coords.get(position.lower(), coords["center"])


def _append_box_events(
    events: list[str],
    start_str: str,
    end_str: str,
    x: int,
    y: int,
    w: int,
    h: int,
    plate_color: str,
    accent_color: str,
    in_ms: int,
    out_ms: int,
    accent_side: str = "left",
) -> None:
    """Append vector plate (Layer 0) + animated accent bar (Layer 1) to ASS events."""
    plate_rgb = _ass_color_only(plate_color)
    plate_alpha = plate_color[2:4] if len(plate_color) == 10 else "28"
    accent_rgb = _ass_color_only(accent_color)

    # Vector backing plate
    events.append(
        f"Dialogue: 0,{start_str},{end_str},Plate,,0,0,0,,"
        f"{{\\an7\\pos({x},{y})\\p1\\bord0\\shad0\\1c{plate_rgb}\\1a&H{plate_alpha}&\\fad({in_ms},{out_ms})}}"
        f"m 0 0 l {w} 0 l {w} {h} l 0 {h}{{\\p0}}"
    )

    # Animated accent stripe
    bar_w = max(8, int(min(w, h) * 0.08))
    if accent_side == "bottom":
        bar_h = max(6, int(h * 0.08))
        bx, by, bw, bh = x, y + h - bar_h, w, bar_h
        clip_start = f"\\clip({bx},{by},{bx + 4},{by + bh})"
        clip_end = f"\\clip({bx},{by},{bx + bw},{by + bh})"
    elif accent_side == "right":
        bx, by, bw, bh = x + w - bar_w, y, bar_w, h
        clip_start = f"\\clip({bx},{by},{bx + bw},{by + 4})"
        clip_end = f"\\clip({bx},{by},{bx + bw},{by + bh})"
    else:
        bx, by, bw, bh = x, y, bar_w, h
        clip_start = f"\\clip({bx},{by},{bx + bw},{by + 4})"
        clip_end = f"\\clip({bx},{by},{bx + bw},{by + bh})"

    events.append(
        f"Dialogue: 1,{start_str},{end_str},Plate,,0,0,0,,"
        f"{{\\an7\\pos({bx},{by})\\p1\\bord0\\shad0\\1c{accent_rgb}\\1a&H00&"
        f"{clip_start}\\t(0,{max(100, in_ms)},{clip_end})\\fad({in_ms},{out_ms})}}"
        f"m 0 0 l {bw} 0 l {bw} {bh} l 0 {bh}{{\\p0}}"
    )


def build_motion_graphics_ass(
    elements: list[MotionGraphicSpec],
    is_vertical: bool = False,
    output_ass_path: Optional[Union[str, Path]] = None,
    overwrite: bool = True,
) -> Path:
    """
    Compile MotionGraphicSpec elements (title cards, lower thirds, animated captions,
    intro/outro templates) into a unified multi-layer ASS animation script.
    """
    settings = get_settings()
    play_w, play_h = (1080, 1920) if is_vertical else (1920, 1080)

    if output_ass_path is None:
        target = settings.motion_dir / f"motion_graphics_{'9_16' if is_vertical else '16_9'}.ass"
    else:
        target = Path(output_ass_path)
    final_ass = settings.get_safe_output_path(target, overwrite=overwrite)

    styles_block = [
        "[Script Info]",
        "Title: AI Video Editor - Motion Graphics",
        "ScriptType: v4.00+",
        f"PlayResX: {play_w}",
        f"PlayResY: {play_h}",
        "WrapStyle: 1",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
    ]

    for p_name, p in TYPOGRAPHY_PRESETS.items():
        t_size = p.title_size_9_16 if is_vertical else p.title_size_16_9
        s_size = p.subtitle_size_9_16 if is_vertical else p.subtitle_size_16_9
        styles_block.append(
            f"Style: MGTitle_{p_name},{p.title_font},{t_size},{p.text_color_ass},&H000000FF,"
            f"{p.outline_color_ass},&H80000000,{p.bold},{p.italic},0,0,100,100,0,0,1,{p.outline},{p.shadow},5,40,40,40,1"
        )
        styles_block.append(
            f"Style: MGSub_{p_name},{p.subtitle_font},{s_size},{p.subtitle_color_ass},&H000000FF,"
            f"{p.outline_color_ass},&H80000000,0,0,0,0,100,100,0,0,1,1.5,1.0,5,40,40,40,1"
        )

    styles_block.append(
        "Style: Plate,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1"
    )
    styles_block.extend([
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ])

    events: list[str] = []
    for elem in elements:
        p_key = elem.preset if elem.preset in TYPOGRAPHY_PRESETS else "modern_bold"
        preset = TYPOGRAPHY_PRESETS[p_key]

        text_col = hex_to_ass_color(elem.text_color_hex) if elem.text_color_hex else preset.text_color_ass
        accent_col = hex_to_ass_color(elem.accent_color_hex) if elem.accent_color_hex else preset.accent_color_ass
        plate_col = hex_to_ass_color(elem.box_color_hex, "24") if elem.box_color_hex else preset.plate_color_ass
        out_col = _ass_color_only(hex_to_ass_color(elem.outline_color_hex)) if elem.outline_color_hex else _ass_color_only(preset.outline_color_ass)
        custom_tags = ""
        if elem.font_family:
            custom_tags += f"\\fn{elem.font_family}"
        if elem.font_bold is not None:
            custom_tags += f"\\b{1 if elem.font_bold else 0}"
        if elem.outline_thickness is not None:
            custom_tags += f"\\bord{float(elem.outline_thickness):.1f}"
        if elem.shadow_depth is not None:
            custom_tags += f"\\shad{float(elem.shadow_depth):.1f}"
        if elem.outline_color_hex:
            custom_tags += f"\\3c{out_col}"
        if abs(float(getattr(elem, "letter_spacing", 0.0))) > 1e-3:
            custom_tags += f"\\fsp{float(elem.letter_spacing):.1f}"

        t_start = max(0.0, elem.start_sec)
        t_end = max(t_start + 0.3, elem.start_sec + elem.duration_sec)
        start_str = format_ass_time(t_start)
        end_str = format_ass_time(t_end)
        in_ms = max(80, int(elem.anim_in_sec * 1000))
        out_ms = max(80, int(elem.anim_out_sec * 1000))

        t_size = int(elem.font_size) if elem.font_size else (preset.title_size_9_16 if is_vertical else preset.title_size_16_9)
        s_size = max(18, int(t_size * 0.56)) if elem.font_size else (preset.subtitle_size_9_16 if is_vertical else preset.subtitle_size_16_9)
        pos_x, pos_y, align = _resolve_anchor_point(
            elem.position, play_w, play_h, elem.custom_x, elem.custom_y
        )

        title_wrapped = _wrap_for_canvas(elem.title, is_vertical, is_subtitle=False)
        sub_wrapped = _wrap_for_canvas(elem.subtitle, is_vertical, is_subtitle=True) if elem.subtitle else ""

        if elem.kind == "lower_third":
            box_w = int(play_w * (0.82 if is_vertical else 0.46))
            lt_title_h = max(36, int(t_size * 0.62))
            lt_sub_h = max(26, int(s_size * 0.72))
            box_h = int((lt_title_h + (lt_sub_h + 18 if sub_wrapped else 10)) * 1.45)

            if "right" in elem.position.lower():
                bx = pos_x - box_w
                accent_side = "right"
                text_x = pos_x - 32
                t_align = 3
            elif "center" in elem.position.lower():
                bx = pos_x - box_w // 2
                accent_side = "left"
                text_x = pos_x
                t_align = 2
            else:
                bx = pos_x
                accent_side = "left"
                text_x = bx + 36
                t_align = 1

            by = min(play_h - box_h - int(play_h * (0.14 if is_vertical else 0.08)), max(40, pos_y - box_h))
            _append_box_events(events, start_str, end_str, bx, by, box_w, box_h, plate_col, accent_col, in_ms, out_ms, accent_side=accent_side)

            slide_dx = -45 if t_align != 3 else 45
            title_y = by + lt_title_h + 18
            events.append(
                f"Dialogue: 2,{start_str},{end_str},MGTitle_{p_key},,0,0,0,,"
                f"{{\\an{t_align}\\fs{lt_title_h}\\1c{_ass_color_only(text_col)}{custom_tags}"
                f"\\move({text_x + slide_dx},{title_y},{text_x},{title_y},0,{in_ms})\\fad({in_ms},{out_ms})}}"
                f"{title_wrapped}"
            )
            if sub_wrapped:
                sub_y = by + box_h - 18
                events.append(
                    f"Dialogue: 3,{start_str},{end_str},MGSub_{p_key},,0,0,0,,"
                    f"{{\\an{t_align}\\fs{lt_sub_h}\\1c{_ass_color_only(accent_col)}"
                    f"\\move({text_x + slide_dx},{sub_y},{text_x},{sub_y},{int(in_ms * 0.25)},{int(in_ms * 1.15)})\\fad({in_ms},{out_ms})}}"
                    f"{sub_wrapped}"
                )

        elif elem.kind in ("title_card", "intro", "outro"):
            box_w = int(play_w * (0.86 if is_vertical else 0.68))
            has_sub = bool(sub_wrapped)
            box_h = int((t_size * 1.8) + (s_size * 1.7 if has_sub else 30))
            bx = max(20, min(play_w - box_w - 20, pos_x - box_w // 2))
            by = max(20, min(play_h - box_h - 20, pos_y - box_h // 2))

            _append_box_events(events, start_str, end_str, bx, by, box_w, box_h, plate_col, accent_col, in_ms, out_ms, accent_side="bottom")
            center_x = bx + box_w // 2
            title_y = by + int(box_h * (0.42 if has_sub else 0.50))
            events.append(
                f"Dialogue: 2,{start_str},{end_str},MGTitle_{p_key},,0,0,0,,"
                f"{{\\an5\\pos({center_x},{title_y})\\fs{t_size}\\1c{_ass_color_only(text_col)}{custom_tags}"
                f"\\fscx86\\fscy86\\t(0,{in_ms},\\fscx103\\fscy103)\\t({in_ms},{in_ms + 90},\\fscx100\\fscy100)"
                f"\\fad({in_ms},{out_ms})}}{title_wrapped}"
            )
            if has_sub:
                sub_y = by + int(box_h * 0.74)
                events.append(
                    f"Dialogue: 3,{start_str},{end_str},MGSub_{p_key},,0,0,0,,"
                    f"{{\\an5\\1c{_ass_color_only(preset.subtitle_color_ass)}"
                    f"\\move({center_x},{sub_y + 22},{center_x},{sub_y},{int(in_ms * 0.2)},{int(in_ms * 1.1)})"
                    f"\\fad({in_ms},{out_ms})}}{sub_wrapped}"
                )

        else:  # animated_caption
            cap_style = elem.caption_style.lower()
            cap_size = t_size if is_vertical else int(t_size * 0.78)
            if cap_style == "slide_up_minimal":
                anim_tag = f"\\move({pos_x},{pos_y + 30},{pos_x},{pos_y},0,{in_ms})\\fad({in_ms},{out_ms})"
            elif cap_style == "impact_ad":
                anim_tag = (
                    f"\\pos({pos_x},{pos_y})\\1c{_ass_color_only(accent_col)}"
                    f"\\fscx118\\fscy118\\t(0,{in_ms},\\fscx100\\fscy100)\\fad({in_ms},{out_ms})"
                )
            elif cap_style == "typewriter":
                half_w = int(play_w * 0.44)
                anim_tag = (
                    f"\\pos({pos_x},{pos_y})\\clip({pos_x - half_w},{pos_y - 120},{pos_x - half_w + 10},{pos_y + 120})"
                    f"\\t(0,{in_ms},\\clip({pos_x - half_w},{pos_y - 120},{pos_x + half_w},{pos_y + 120}))\\fad(40,{out_ms})"
                )
            else:  # kinetic_pop
                anim_tag = (
                    f"\\pos({pos_x},{pos_y})\\fscx85\\fscy85\\t(0,{in_ms},\\fscx106\\fscy106)"
                    f"\\t({in_ms},{in_ms + 70},\\fscx100\\fscy100)\\fad({in_ms},{out_ms})"
                )

            events.append(
                f"Dialogue: 2,{start_str},{end_str},MGTitle_{p_key},,0,0,0,,"
                f"{{\\an{align}\\fs{cap_size}\\1c{_ass_color_only(text_col)}{custom_tags}{anim_tag}}}{title_wrapped}"
            )

    with open(final_ass, "w", encoding="utf-8") as f:
        f.write("\n".join(styles_block + events) + "\n")

    logger.info("Compiled %d motion graphic element(s) to ASS: %s", len(elements), final_ass)
    return final_ass


def convert_srt_to_animated_ass(
    srt_path: Union[str, Path],
    preset: str = "modern_bold",
    caption_style: str = "kinetic_pop",
    position: str = "bottom_center",
    is_vertical: bool = False,
    anim_in_sec: float = 0.16,
    anim_out_sec: float = 0.12,
    output_ass_path: Optional[Union[str, Path]] = None,
    overwrite: bool = True,
) -> Path:
    """Convert a timecoded .srt file into animated MotionGraphics captions (.ass)."""
    subtitles = parse_srt_file(Path(srt_path).resolve())
    elements = []
    for sub in subtitles:
        wrapped_raw = wrap_subtitle_text(
            sub.text,
            max_chars_per_line=26 if is_vertical else 44,
        ).replace(r"\N", "\n")
        dur = max(0.35, sub.end_sec - sub.start_sec)
        elements.append(
            MotionGraphicSpec(
                id=sub.index,
                kind="animated_caption",
                title=wrapped_raw,
                start_sec=sub.start_sec,
                duration_sec=dur,
                anim_in_sec=min(anim_in_sec, dur * 0.45),
                anim_out_sec=min(anim_out_sec, dur * 0.35),
                preset=preset,
                caption_style=caption_style,
                position=position,
            )
        )
    return build_motion_graphics_ass(
        elements,
        is_vertical=is_vertical,
        output_ass_path=output_ass_path,
        overwrite=overwrite,
    )


def apply_motion_graphics(
    video_path: Union[str, Path],
    elements: list[MotionGraphicSpec],
    output_path: Optional[Union[str, Path]] = None,
    aspect_ratio: str = "auto",
    quality: str = "1080p",
    fit_mode: str = "contain",
    overwrite: bool = False,
) -> Path:
    """
    Burn one or more animated MotionGraphicSpec elements cleanly onto a video
    while normalizing SAR, respecting 16:9 or 9:16 canvas dimensions, and preserving audio sync.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    if aspect_ratio == "auto":
        effective_ratio = "9:16" if meta.is_vertical else "16:9"
    else:
        effective_ratio = aspect_ratio
    is_vertical = (effective_ratio == "9:16")
    target_w, target_h = settings.resolve_canvas_dimensions(effective_ratio, quality)

    if output_path is None:
        target = settings.motion_dir / f"{src.stem}_mg_{effective_ratio.replace(':', 'x')}_{quality}.mp4"
    else:
        target = Path(output_path)
    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    with tempfile.TemporaryDirectory(prefix="mg_ass_") as tmp_dir:
        ass_path = build_motion_graphics_ass(
            elements,
            is_vertical=is_vertical,
            output_ass_path=Path(tmp_dir) / "overlay.ass",
            overwrite=True,
        )
        ass_escaped = str(ass_path).replace("\\", "/").replace(":", "\\:")

        if fit_mode == "crop":
            scale_expr = (
                f"{SAR_NORMALIZE_FILTER},"
                f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
                f"crop={target_w}:{target_h},setsar=1"
            )
            vf_str = f"{scale_expr},ass='{ass_escaped}'"
            cmd_filter = ["-vf", vf_str]
        else:
            # Pad to exact canvas with black (or source aspect already matches)
            scale_expr = (
                f"{SAR_NORMALIZE_FILTER},"
                f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
                f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
            )
            vf_str = f"{scale_expr},ass='{ass_escaped}'"
            cmd_filter = ["-vf", vf_str]

        cmd = [
            "-i", str(src),
            *cmd_filter,
            *settings.get_video_encoder(prefer_nvenc=True),
        ]
        if meta.has_audio:
            cmd.extend(["-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.append("-an")
        cmd.extend(["-movflags", "+faststart", str(final_output)])

        runner.run_ffmpeg(
            cmd,
            description=f"Apply {len(elements)} motion graphic(s) to {src.name}",
            total_duration=meta.duration_seconds,
        )

    logger.info("Motion graphics rendered successfully: %s (%dx%d)", final_output, target_w, target_h)
    return final_output


def render_intro_outro_card(
    template_type: str = "intro",
    title: str = "Brand Showcase",
    subtitle: str = "Freshly Crafted Every Day",
    duration_sec: float = 3.0,
    preset: str = "modern_bold",
    aspect_ratio: str = "16:9",
    quality: str = "1080p",
    fps: int = 30,
    bg_color: Optional[str] = None,
    anim_in_sec: float = 0.5,
    anim_out_sec: float = 0.4,
    include_silent_audio: bool = True,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> Path:
    """
    Generate a standalone animated Intro or Outro title card clip in 16:9 or 9:16
    (preview, 1080p, or 4K) with optional silent stereo AAC for seamless concatenation.
    """
    settings = get_settings()
    runner = FFmpegRunner()
    p_key = preset if preset in TYPOGRAPHY_PRESETS else "modern_bold"
    p_cfg = TYPOGRAPHY_PRESETS[p_key]

    is_vertical = (aspect_ratio == "9:16")
    target_w, target_h = settings.resolve_canvas_dimensions(aspect_ratio, quality)
    bg_hex = bg_color or p_cfg.default_bg_hex

    if output_path is None:
        target = settings.motion_dir / f"{template_type}_{p_key}_{aspect_ratio.replace(':', 'x')}_{quality}.mp4"
    else:
        target = Path(output_path)
    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    kind = "outro" if template_type.lower() == "outro" else "intro"
    elem = MotionGraphicSpec(
        id=1,
        kind=kind,
        title=title,
        subtitle=subtitle,
        start_sec=0.05,
        duration_sec=max(0.5, duration_sec - 0.1),
        anim_in_sec=anim_in_sec,
        anim_out_sec=anim_out_sec,
        preset=p_key,
        position="center",
    )

    with tempfile.TemporaryDirectory(prefix="intro_outro_") as tmp_dir:
        ass_path = build_motion_graphics_ass(
            [elem],
            is_vertical=is_vertical,
            output_ass_path=Path(tmp_dir) / "card.ass",
            overwrite=True,
        )
        ass_escaped = str(ass_path).replace("\\", "/").replace(":", "\\:")

        cmd = [
            "-f", "lavfi",
            "-i", f"color=c={bg_hex}:s={target_w}x{target_h}:r={fps}:d={duration_sec:.3f},format=yuv420p,setsar=1",
        ]
        if include_silent_audio:
            cmd.extend([
                "-f", "lavfi",
                "-i", f"anullsrc=channel_layout=stereo:sample_rate=44100",
                "-t", f"{duration_sec:.3f}",
            ])
        cmd.extend([
            "-vf", f"ass='{ass_escaped}'",
            "-map", "0:v:0",
        ])
        if include_silent_audio:
            cmd.extend(["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-shortest"])
        else:
            cmd.append("-an")

        cmd.extend([
            *settings.get_video_encoder(prefer_nvenc=True),
            "-movflags", "+faststart",
            str(final_output),
        ])

        runner.run_ffmpeg(
            cmd,
            description=f"Render {kind} card ({p_key}, {aspect_ratio}, {quality})",
            total_duration=duration_sec,
        )

    logger.info("Rendered %s card: %s (%dx%d, %.2fs)", kind, final_output, target_w, target_h, duration_sec)
    return final_output


def apply_lower_third(
    video_path: Union[str, Path],
    title: str,
    subtitle: str = "",
    start_sec: float = 0.5,
    duration_sec: float = 4.0,
    preset: str = "modern_bold",
    position: str = "bottom_left",
    anim_in_sec: float = 0.4,
    anim_out_sec: float = 0.35,
    aspect_ratio: str = "auto",
    quality: str = "1080p",
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> Path:
    """Convenience wrapper to overlay an animated lower-third plate onto a video."""
    elem = MotionGraphicSpec(
        id=1,
        kind="lower_third",
        title=title,
        subtitle=subtitle,
        start_sec=start_sec,
        duration_sec=duration_sec,
        anim_in_sec=anim_in_sec,
        anim_out_sec=anim_out_sec,
        preset=preset,
        position=position,
    )
    return apply_motion_graphics(
        video_path=video_path,
        elements=[elem],
        output_path=output_path,
        aspect_ratio=aspect_ratio,
        quality=quality,
        overwrite=overwrite,
    )


def apply_animated_captions(
    video_path: Union[str, Path],
    srt_path: Union[str, Path],
    preset: str = "modern_bold",
    caption_style: str = "kinetic_pop",
    position: str = "bottom_center",
    anim_in_sec: float = 0.16,
    anim_out_sec: float = 0.12,
    aspect_ratio: str = "auto",
    quality: str = "1080p",
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
    style_config: Optional[SubtitleStyleConfig] = None,
    occupied_regions: Optional[list[tuple[float, float, str]]] = None,
) -> Path:
    """Burn animated captions or custom Phase 13D styled subtitles from `.srt` cleanly onto video."""
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source video not found: {src}")

    meta = extract_metadata(src)
    effective_ratio = ("9:16" if meta.is_vertical else "16:9") if aspect_ratio == "auto" else aspect_ratio
    is_vertical = (effective_ratio == "9:16")
    target_w, target_h = settings.resolve_canvas_dimensions(effective_ratio, quality)

    if output_path is None:
        target = settings.motion_dir / f"{src.stem}_animcaps_{caption_style}_{quality}.mp4"
    else:
        target = Path(output_path)
    final_output = settings.get_safe_output_path(target, overwrite=overwrite)

    with tempfile.TemporaryDirectory(prefix="anim_caps_") as tmp_dir:
        if style_config is not None:
            ass_path = convert_srt_to_ass(
                srt_path=srt_path,
                output_ass_path=Path(tmp_dir) / "captions.ass",
                preset_name=style_config.preset or "bold_yellow",
                is_vertical=is_vertical,
                overwrite=True,
                style_config=style_config,
                occupied_regions=occupied_regions,
            )
        else:
            ass_path = convert_srt_to_animated_ass(
                srt_path=srt_path,
                preset=preset,
                caption_style=caption_style,
                position=position,
                is_vertical=is_vertical,
                anim_in_sec=anim_in_sec,
                anim_out_sec=anim_out_sec,
                output_ass_path=Path(tmp_dir) / "captions.ass",
                overwrite=True,
            )
        ass_escaped = str(ass_path).replace("\\", "/").replace(":", "\\:")
        vf_str = (
            f"{SAR_NORMALIZE_FILTER},"
            f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,"
            f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,"
            f"ass='{ass_escaped}',format=yuv420p"
        )
        cmd = ["-i", str(src), "-vf", vf_str, *settings.get_video_encoder(prefer_nvenc=True)]
        if meta.has_audio:
            cmd.extend(["-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.append("-an")
        cmd.extend(["-movflags", "+faststart", str(final_output)])
        runner.run_ffmpeg(
            cmd,
            description=f"Burn animated captions ({caption_style}) onto {src.name}",
            total_duration=meta.duration_seconds,
        )
    return final_output

