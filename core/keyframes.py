"""
Keyframe Interpolation, Effect Stack, Spatial Transform & Inspector Rendering Engine (Phase 13D).
Translates `ClipTransformConfig`, `EffectStackItem`, and `KeyframePoint` dictionaries cleanly
into non-destructive FFmpeg filter pipelines preserving original footage integrity.
"""

from __future__ import annotations

import logging
import math
import tempfile
from pathlib import Path
from typing import Optional, Union

from config.settings import get_settings
from core.color_enhancement import build_enhancement_filter_parts, resolve_grade_config
from core.creative_timeline import (
    ClipTransformConfig,
    ColorGradeConfig,
    EffectStackItem,
    KeyframePoint,
    TimelineClip,
)
from core.ffmpeg_runner import FFmpegRunner, SAR_NORMALIZE_FILTER
from core.metadata import extract_metadata
from core.sound_design import AudioEffectConfig, build_audio_effect_filter

logger = logging.getLogger("KeyframesEffects")

# Supported non-destructive Effect Stack definitions exposed in UI & backend
EFFECT_CATALOG: dict[str, dict] = {
    "gaussian_blur": {
        "label": "Gaussian Blur",
        "default_intensity": 1.0,
        "min": 0.0,
        "max": 4.0,
        "param_name": "sigma",
        "default_params": {"sigma": 4.0},
    },
    "sharpen": {
        "label": "Sharpening",
        "default_intensity": 1.0,
        "min": 0.0,
        "max": 2.0,
        "param_name": "amount",
        "default_params": {"amount": 0.65},
    },
    "denoise": {
        "label": "Denoising (hqdn3d)",
        "default_intensity": 1.0,
        "min": 0.0,
        "max": 4.0,
        "param_name": "strength",
        "default_params": {"strength": 3.0},
        "heavy": True,
    },
    "stabilize": {
        "label": "Video Stabilization",
        "default_intensity": 1.0,
        "min": 0.2,
        "max": 3.0,
        "param_name": "smoothing",
        "default_params": {"smoothing": 10},
        "heavy": True,
    },
    "film_grain": {
        "label": "Film Grain",
        "default_intensity": 1.0,
        "min": 0.0,
        "max": 3.0,
        "param_name": "strength",
        "default_params": {"strength": 8},
    },
    "vignette": {
        "label": "Cinematic Vignette",
        "default_intensity": 1.0,
        "min": 0.1,
        "max": 2.0,
        "param_name": "angle",
        "default_params": {"angle": 0.55},
    },
    "fade_in": {
        "label": "Video Fade In",
        "default_intensity": 1.0,
        "min": 0.1,
        "max": 4.0,
        "param_name": "duration_sec",
        "default_params": {"duration_sec": 0.5, "color": "black"},
    },
    "fade_out": {
        "label": "Video Fade Out",
        "default_intensity": 1.0,
        "min": 0.1,
        "max": 4.0,
        "param_name": "duration_sec",
        "default_params": {"duration_sec": 0.5, "color": "black"},
    },
}


# ---------------------------------------------------------------------------
# Keyframe math & FFmpeg linear expression builders
# ---------------------------------------------------------------------------

def sort_keyframes(points: list[KeyframePoint]) -> list[KeyframePoint]:
    """Return sorted keyframes with deduplicated timestamps (last write wins)."""
    by_t: dict[float, KeyframePoint] = {}
    for pt in points:
        t = round(max(0.0, float(pt.time_sec)), 4)
        by_t[t] = KeyframePoint(time_sec=t, value=float(pt.value), easing="linear")
    return [by_t[t] for t in sorted(by_t.keys())]


def evaluate_keyframes(
    points: list[KeyframePoint],
    time_sec: float,
    default_value: float = 0.0,
) -> float:
    """Evaluate exact piecewise-linear keyframe value at `time_sec`."""
    ordered = sort_keyframes(points)
    if not ordered:
        return float(default_value)
    t = max(0.0, float(time_sec))
    if t <= ordered[0].time_sec:
        return float(ordered[0].value)
    if t >= ordered[-1].time_sec:
        return float(ordered[-1].value)

    for i in range(len(ordered) - 1):
        p0, p1 = ordered[i], ordered[i + 1]
        if p0.time_sec <= t <= p1.time_sec:
            span = p1.time_sec - p0.time_sec
            if span <= 1e-6:
                return float(p1.value)
            alpha = (t - p0.time_sec) / span
            return float(p0.value + (p1.value - p0.value) * alpha)
    return float(ordered[-1].value)


def add_or_update_keyframe(
    kf_map: dict[str, list[KeyframePoint]],
    param: str,
    time_sec: float,
    value: float,
) -> list[KeyframePoint]:
    t = round(max(0.0, float(time_sec)), 4)
    pts = [p for p in kf_map.get(param, []) if abs(float(p.time_sec) - t) > 1e-3]
    pts.append(KeyframePoint(time_sec=t, value=round(float(value), 4), easing="linear"))
    ordered = sort_keyframes(pts)
    kf_map[param] = ordered
    return ordered


def remove_keyframe_at(
    kf_map: dict[str, list[KeyframePoint]],
    param: str,
    time_sec: float,
    tolerance: float = 0.05,
) -> bool:
    pts = kf_map.get(param, [])
    kept = [p for p in pts if abs(float(p.time_sec) - float(time_sec)) > tolerance]
    if len(kept) == len(pts):
        return False
    if kept:
        kf_map[param] = sort_keyframes(kept)
    else:
        kf_map.pop(param, None)
    return True


def move_keyframe_time(
    kf_map: dict[str, list[KeyframePoint]],
    param: str,
    old_time_sec: float,
    new_time_sec: float,
    tolerance: float = 0.05,
) -> bool:
    pts = list(kf_map.get(param, []))
    target_idx = next(
        (i for i, p in enumerate(pts) if abs(float(p.time_sec) - float(old_time_sec)) <= tolerance),
        -1,
    )
    if target_idx < 0:
        return False
    val = pts[target_idx].value
    del pts[target_idx]
    pts.append(KeyframePoint(time_sec=round(max(0.0, float(new_time_sec)), 4), value=float(val), easing="linear"))
    kf_map[param] = sort_keyframes(pts)
    return True


def build_ffmpeg_lerp_expr(
    points: list[KeyframePoint],
    default_value: float,
    time_var: str = "t",
    *,
    min_val: Optional[float] = None,
    max_val: Optional[float] = None,
) -> str:
    """
    Build an FFmpeg expression encoding piecewise-linear keyframe interpolation.
    All commas inside FFmpeg functions are escaped as `\\,` for `-vf` / `-filter_complex`.
    """
    def _clamp(v: float) -> float:
        out = float(v)
        if min_val is not None:
            out = max(min_val, out)
        if max_val is not None:
            out = min(max_val, out)
        return out

    ordered = sort_keyframes(points)
    if not ordered:
        return f"{_clamp(default_value):.4f}"
    if len(ordered) == 1:
        return f"{_clamp(ordered[0].value):.4f}"

    expr = f"{_clamp(ordered[-1].value):.4f}"
    for i in range(len(ordered) - 2, -1, -1):
        p0, p1 = ordered[i], ordered[i + 1]
        v0, v1 = _clamp(p0.value), _clamp(p1.value)
        dt = max(1e-4, p1.time_sec - p0.time_sec)
        dv = v1 - v0
        if abs(dv) <= 1e-6:
            seg = f"{v0:.4f}"
        else:
            seg = f"({v0:.4f}+({dv:.4f})*({time_var}-{p0.time_sec:.4f})/{dt:.4f})"
        expr = f"if(lt({time_var}\\,{p1.time_sec:.4f})\\,{seg}\\,{expr})"

    first_v = _clamp(ordered[0].value)
    return f"if(lt({time_var}\\,{ordered[0].time_sec:.4f})\\,{first_v:.4f}\\,{expr})"


# ---------------------------------------------------------------------------
# Clip State Checks & Effective Filter Composition
# ---------------------------------------------------------------------------

def has_active_transform(tf: ClipTransformConfig) -> bool:
    return any([
        abs(tf.pos_x) > 1e-3,
        abs(tf.pos_y) > 1e-3,
        abs(tf.scale_x - 1.0) > 1e-3,
        abs(tf.scale_y - 1.0) > 1e-3,
        abs(tf.rotation_deg) > 0.05,
        tf.crop_left > 1e-3,
        tf.crop_right > 1e-3,
        tf.crop_top > 1e-3,
        tf.crop_bottom > 1e-3,
        abs(tf.opacity - 1.0) > 1e-3,
        tf.aspect_mode != "contain",
        tf.flip_h,
        tf.flip_v,
    ])


def has_active_effect_stack(stack: list[EffectStackItem]) -> bool:
    return any(bool(item.enabled) for item in stack)


def has_active_keyframes(kf_map: dict[str, list[KeyframePoint]]) -> bool:
    return any(bool(pts) for pts in kf_map.values())


def has_active_audio_effects(af: AudioEffectConfig) -> bool:
    return any([
        af.fade_in_sec > 1e-3,
        af.fade_out_sec > 1e-3,
        abs(af.pan) > 1e-3,
        af.noise_reduction > 1e-3,
        af.voice_enhance,
    ])


def build_effect_stack_filters(
    stack: list[EffectStackItem],
    duration_sec: float,
) -> tuple[list[str], bool, int]:
    """
    Convert enabled `EffectStackItem` nodes in exact stack order into FFmpeg filter segments.
    Returns `(vf_parts, wants_stabilize, stabilize_smoothing)`.
    """
    parts: list[str] = []
    wants_stab = False
    stab_smooth = 10

    for item in stack:
        if not item.enabled:
            continue
        etype = item.effect_type.strip().lower()
        intensity = max(0.0, float(item.intensity))
        params = item.params or {}

        if etype == "gaussian_blur":
            sigma = float(params.get("sigma", 4.0)) * intensity
            if sigma > 0.05:
                parts.append(f"gblur=sigma={min(40.0, sigma):.2f}:steps=2")
        elif etype == "sharpen":
            amt = float(params.get("amount", 0.65)) * intensity
            if amt > 0.05:
                amt_c = min(2.0, amt)
                parts.append(f"unsharp=5:5:{amt_c:.2f}:5:5:{amt_c * 0.35:.2f}")
        elif etype == "denoise":
            d = float(params.get("strength", 3.0)) * intensity
            if d > 0.1:
                dc = min(10.0, d)
                parts.append(f"hqdn3d={dc:.2f}:{dc * 0.75:.2f}:{dc * 1.1:.2f}:{dc * 0.85:.2f}")
        elif etype == "stabilize":
            wants_stab = True
            stab_smooth = max(2, min(40, int(round(float(params.get("smoothing", 10)) * max(0.2, intensity)))))
        elif etype == "film_grain":
            s = float(params.get("strength", 8.0)) * intensity
            if s > 0.2:
                parts.append(f"noise=alls={min(45, int(round(s)))}:allf=t+u")
        elif etype == "vignette":
            ang = max(0.15, min(1.3, float(params.get("angle", 0.55)) * max(0.2, intensity)))
            parts.append(f"vignette=angle={ang:.3f}")
        elif etype == "fade_in":
            fd = min(max(0.05, float(params.get("duration_sec", 0.5)) * max(0.2, intensity)), max(0.1, duration_sec * 0.45))
            col = "white" if str(params.get("color", "black")).lower() == "white" else "black"
            parts.append(f"fade=t=in:st=0:d={fd:.3f}:color={col}")
        elif etype == "fade_out":
            fd = min(max(0.05, float(params.get("duration_sec", 0.5)) * max(0.2, intensity)), max(0.1, duration_sec * 0.45))
            st = max(0.0, duration_sec - fd)
            col = "white" if str(params.get("color", "black")).lower() == "white" else "black"
            parts.append(f"fade=t=out:st={st:.3f}:d={fd:.3f}:color={col}")
        elif etype == "color_grade":
            preset = params.get("preset")
            grade_cfg = resolve_grade_config(preset=str(preset) if preset else None, intensity=intensity)
            parts.extend(build_enhancement_filter_parts(grade_cfg))

    return parts, wants_stab, stab_smooth


def apply_clip_inspector_effects(
    video_path: Union[str, Path],
    clip: TimelineClip,
    *,
    aspect_ratio: str = "16:9",
    quality: str = "1080p",
    fps: int = 30,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = True,
) -> Path:
    """
    Execute all clip-level Phase 13D Inspector adjustments in a clean non-destructive pipeline:
    - Source crop, H/V flip, aspect fit mode (`contain` | `crop` | `stretch`)
    - Spatial transform + animated keyframes (`pos_x`, `pos_y`, `scale_x`, `scale_y`, `rotation_deg`, `opacity`)
    - Ordered Effect Stack (`gaussian_blur`, `sharpen`, `denoise`, `stabilize`, `film_grain`, `vignette`, fades)
    - Color Grading + LUT (.cube)
    - Clip Audio gain, keyframes & effects (`fade_in`, `fade_out`, `pan`, `noise_reduction`, `voice_enhance`)
    """
    settings = get_settings()
    runner = FFmpegRunner()
    src = Path(video_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Clip source not found: {src}")

    meta = extract_metadata(src)
    dur = max(0.1, float(meta.duration_seconds or 1.0))
    tw, th = settings.resolve_canvas_dimensions(aspect_ratio, quality)

    if output_path is None:
        target = settings.clips_dir / f"{src.stem}_insp_{quality}.mp4"
    else:
        target = Path(output_path)
    final_out = settings.get_safe_output_path(target, overwrite=overwrite)

    tf = clip.transform
    kfs = clip.keyframes or {}

    # Base crop + flip + SAR normalize
    pre_filters: list[str] = [SAR_NORMALIZE_FILTER]
    cl = max(0.0, min(0.45, float(tf.crop_left)))
    cr = max(0.0, min(0.45, float(tf.crop_right)))
    ct = max(0.0, min(0.45, float(tf.crop_top)))
    cb = max(0.0, min(0.45, float(tf.crop_bottom)))
    if (cl + cr) < 0.90 and (ct + cb) < 0.90 and any(v > 1e-3 for v in (cl, cr, ct, cb)):
        keep_w = max(0.05, 1.0 - cl - cr)
        keep_h = max(0.05, 1.0 - ct - cb)
        pre_filters.append(f"crop=iw*{keep_w:.4f}:ih*{keep_h:.4f}:iw*{cl:.4f}:ih*{ct:.4f}")
    if tf.flip_h:
        pre_filters.append("hflip")
    if tf.flip_v:
        pre_filters.append("vflip")

    # Fit onto canvas before grading/compositing
    if tf.aspect_mode == "crop":
        pre_filters.append(f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th},setsar=1")
    elif tf.aspect_mode == "stretch":
        pre_filters.append(f"scale={tw}:{th},setsar=1")
    else:
        pre_filters.append(f"scale={tw}:{th}:force_original_aspect_ratio=decrease,pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:black,setsar=1")

    # Stabilization (from color_grade OR enabled effect_stack item)
    stack_parts, stack_stab, stack_smooth = build_effect_stack_filters(clip.effect_stack, dur)
    wants_stab = bool(clip.color_grade.stabilize or stack_stab)
    stab_smooth = max(int(clip.color_grade.stabilize_smoothing), int(stack_smooth))

    grade_parts = build_enhancement_filter_parts(clip.color_grade)

    with tempfile.TemporaryDirectory(prefix="insp_fx_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        if wants_stab:
            trf_path = tmp_dir / "transforms.trf"
            trf_esc = str(trf_path).replace("\\", "/").replace(":", "\\:")
            runner.run_ffmpeg(
                [
                    "-i", str(src),
                    "-vf", f"{','.join(pre_filters)},vidstabdetect=shakiness=5:accuracy=12:result='{trf_esc}'",
                    "-f", "null", "-",
                ],
                description=f"Stabilize pass 1 (motion vectors) for {src.name}",
                total_duration=dur,
            )
            pre_filters.append(
                f"vidstabtransform=input='{trf_esc}':smoothing={stab_smooth}:zoom=2:optzoom=1"
            )

        pre_filters.extend(grade_parts)
        pre_filters.extend(stack_parts)

        # Evaluate whether spatial composite / animated transform is active
        pos_x_kfs = kfs.get("pos_x", [])
        pos_y_kfs = kfs.get("pos_y", [])
        scale_x_kfs = kfs.get("scale_x", [])
        scale_y_kfs = kfs.get("scale_y", [])
        rot_kfs = kfs.get("rotation_deg", [])
        op_kfs = kfs.get("opacity", [])

        needs_transform_composite = any([
            abs(tf.pos_x) > 1e-3,
            abs(tf.pos_y) > 1e-3,
            abs(tf.scale_x - 1.0) > 1e-3,
            abs(tf.scale_y - 1.0) > 1e-3,
            abs(tf.rotation_deg) > 0.05,
            abs(tf.opacity - 1.0) > 1e-3,
            bool(pos_x_kfs),
            bool(pos_y_kfs),
            bool(scale_x_kfs),
            bool(scale_y_kfs),
            bool(rot_kfs),
            bool(op_kfs),
        ])

        cmd: list[str] = []
        if not needs_transform_composite:
            pre_filters.extend([f"fps={fps}", "format=yuv420p"])
            cmd = [
                "-i", str(src),
                "-vf", ",".join(pre_filters),
            ]
            audio_map = "0:a?"
        else:
            sx_expr = (
                build_ffmpeg_lerp_expr(scale_x_kfs, tf.scale_x, "t", min_val=0.1, max_val=4.0)
                if scale_x_kfs
                else f"{max(0.1, min(4.0, tf.scale_x)):.4f}"
            )
            if tf.uniform_scale and scale_x_kfs and not scale_y_kfs:
                sy_expr = sx_expr
            else:
                sy_expr = (
                    build_ffmpeg_lerp_expr(scale_y_kfs, tf.scale_y, "t", min_val=0.1, max_val=4.0)
                    if scale_y_kfs
                    else f"{max(0.1, min(4.0, tf.scale_y)):.4f}"
                )

            px_expr = (
                build_ffmpeg_lerp_expr(pos_x_kfs, tf.pos_x, "t", min_val=-1.0, max_val=1.0)
                if pos_x_kfs
                else f"{max(-1.0, min(1.0, tf.pos_x)):.4f}"
            )
            py_expr = (
                build_ffmpeg_lerp_expr(pos_y_kfs, tf.pos_y, "t", min_val=-1.0, max_val=1.0)
                if pos_y_kfs
                else f"{max(-1.0, min(1.0, tf.pos_y)):.4f}"
            )

            fg_chain = list(pre_filters)
            if scale_x_kfs or scale_y_kfs or abs(tf.scale_x - 1.0) > 1e-3 or abs(tf.scale_y - 1.0) > 1e-3:
                fg_chain.append(
                    f"scale=w='max(16\\,trunc(iw*({sx_expr})/2)*2)':"
                    f"h='max(16\\,trunc(ih*({sy_expr})/2)*2)':eval=frame"
                )

            if rot_kfs or abs(tf.rotation_deg) > 0.05:
                if rot_kfs:
                    rad_pts = [
                        KeyframePoint(time_sec=p.time_sec, value=math.radians(p.value))
                        for p in rot_kfs
                    ]
                    rot_expr = build_ffmpeg_lerp_expr(rad_pts, math.radians(tf.rotation_deg), "t")
                else:
                    rot_expr = f"{math.radians(tf.rotation_deg):.5f}"
                fg_chain.append("format=yuva420p")
                fg_chain.append(f"rotate=a='{rot_expr}':fillcolor=black@0:ow=rotw(0):oh=roth(0)")

            # Static opacity via colorchannelmixer OR animated opacity via blend over black canvas
            fc_lines: list[str] = []
            if not op_kfs:
                op_val = max(0.0, min(1.0, float(tf.opacity)))
                if op_val < 0.999:
                    fg_chain.extend(["format=yuva420p", f"colorchannelmixer=aa={op_val:.3f}"])
                fc_lines.append(f"[0:v]{','.join(fg_chain)}[fg]")
                fc_lines.append(
                    f"[1:v][fg]overlay=x='(W-w)/2+W*({px_expr})':y='(H-h)/2+H*({py_expr})':shortest=1,"
                    f"fps={fps},format=yuv420p[vout]"
                )
            else:
                op_expr = build_ffmpeg_lerp_expr(op_kfs, tf.opacity, "T", min_val=0.0, max_val=1.0)
                fc_lines.append(f"[0:v]{','.join(fg_chain)}[fg_raw]")
                fc_lines.append(
                    f"[1:v][fg_raw]overlay=x='(W-w)/2+W*({px_expr})':y='(H-h)/2+H*({py_expr})':shortest=1,"
                    f"format=yuv420p[comp]"
                )
                fc_lines.append(
                    f"[comp][1:v]blend=all_expr='A*({op_expr})+B*(1-({op_expr}))',fps={fps},format=yuv420p[vout]"
                )

            cmd = [
                "-i", str(src),
                "-f", "lavfi",
                "-i", f"color=c=black:s={tw}x{th}:r={fps}:d={dur:.3f},format=yuv420p,setsar=1",
                "-filter_complex", ";".join(fc_lines),
                "-map", "[vout]",
            ]
            audio_map = "0:a?"

        # Per-clip audio effects & gain/volume keyframes
        af_str = ""
        if meta.has_audio:
            af_str = build_audio_effect_filter(
                clip.audio_effects,
                gain=clip.audio_gain,
                duration_sec=dur,
                volume_keyframes=kfs.get("audio_gain"),
            )

        if meta.has_audio and not needs_transform_composite:
            if af_str:
                cmd.extend(["-af", af_str, "-c:a", "aac", "-b:a", "192k"])
            else:
                cmd.extend(["-c:a", "aac", "-b:a", "192k"])
        elif meta.has_audio and needs_transform_composite:
            cmd.extend(["-map", "0:a:0"])
            if af_str:
                cmd.extend(["-af", af_str])
            cmd.extend(["-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.append("-an")

        cmd.extend([
            *settings.get_video_encoder(prefer_nvenc=True),
            "-movflags", "+faststart",
            str(final_out),
        ])
        runner.run_ffmpeg(
            cmd,
            description=f"Render Inspector effects/transform for {src.name}",
            total_duration=dur,
        )

    return final_out
