"""
Context-Aware Gemini AI Video Editing Copilot & Structured Whitelisted Action Engine (Phase 13E).

Safety & Architecture Guarantees:
- Never executes arbitrary Python, shell, or FFmpeg strings.
- Validates every proposed AI operation against `SUPPORTED_AI_OPERATIONS` & strict bounds.
- Never sends complete raw videos; uses structured timeline/clip context + optional <=480px frame.
- Respects `gemini_allow_api=False` default, daily API quota, bounded retries/429/503 handling,
  and deterministic offline category-aware fallback.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Literal, Optional, Union
from pydantic import BaseModel, Field

from config.settings import get_settings
from core.color_enhancement import COLOR_PRESETS, resolve_grade_config
from core.creative_director import CATEGORY_PROFILES
from core.creative_timeline import (
    AssistantTurn,
    AudioTrackSpec,
    ColorGradeConfig,
    CreativeProject,
    EffectStackItem,
    MotionGraphicSpec,
    TimelineClip,
    TransitionSpec,
)
from core.ffmpeg_runner import FFmpegRunner
from core.keyframes import EFFECT_CATALOG, add_or_update_keyframe
from core.motion_graphics import TYPOGRAPHY_PRESETS
from core.silence_detector import detect_silence
from core.subtitle_styler import STYLE_PRESETS
from core.transitions_pacing import TRANSITION_MAP
from core.transcriber import transcribe_audio
from core.visual_analyzer import (
    _create_bounded_gemini_client,
    _is_retryable_or_transient_error,
    _record_api_usage,
    get_daily_api_usage,
    get_gemini_api_key,
)

logger = logging.getLogger("AIAssistant")

# Category styles extending CreativeDirector's profiles (13E.5)
AI_DIRECTOR_CATEGORIES: dict[str, dict[str, str]] = {
    "auto": {"label": "Auto Detect", "color": "clean_neutral", "typo": "modern_bold", "subtitle": "bold_yellow", "transition": "crossfade"},
    "food_commercial": {"label": "Food Advertisement", "color": "warm_food", "typo": "food_warm", "subtitle": "bold_yellow", "transition": "dissolve"},
    "cinematic_montage": {"label": "Cinematic Montage", "color": "cinematic_teal_orange", "typo": "cinema_serif", "subtitle": "cinema", "transition": "fade_black"},
    "product_ad": {"label": "Product Commercial", "color": "crisp_commercial", "typo": "modern_bold", "subtitle": "clean_white", "transition": "slide_left"},
    "youtube": {"label": "YouTube Video", "color": "crisp_commercial", "typo": "minimal_clean", "subtitle": "bold_yellow", "transition": "crossfade"},
    "instagram_reel": {"label": "Instagram Reel / Short", "color": "vibrant_social", "typo": "modern_bold", "subtitle": "neon_cyan", "transition": "zoom_in"},
    "corporate": {"label": "Corporate Video", "color": "clean_neutral", "typo": "cinema_serif", "subtitle": "clean_white", "transition": "crossfade"},
    "tech_launch": {"label": "Tech Product Launch", "color": "cinematic_teal_orange", "typo": "tech_neon", "subtitle": "neon_cyan", "transition": "zoom_in"},
    "travel": {"label": "Travel Film", "color": "vibrant_social", "typo": "cinema_serif", "subtitle": "clean_white", "transition": "dissolve"},
}

SUPPORTED_AI_OPERATIONS: frozenset[str] = frozenset({
    "set_transform",
    "set_speed",
    "set_dynamic_zoom",
    "set_color_grade",
    "add_effect",
    "remove_effect",
    "set_audio_adjustments",
    "set_subtitle_style",
    "add_or_update_title",
    "generate_subtitles",
    "set_keyframe",
    "set_project_aspect",
    "set_transition",
    "move_or_trim_clip",
    "reorder_clips",
    "detect_pauses",
})

# Parameter bounds for strict validation (prevents invalid filter inputs)
_NUMERIC_BOUNDS: dict[str, tuple[float, float]] = {
    "pos_x": (-1.0, 1.0),
    "pos_y": (-1.0, 1.0),
    "scale_x": (0.1, 4.0),
    "scale_y": (0.1, 4.0),
    "rotation_deg": (-180.0, 180.0),
    "crop_left": (0.0, 0.45),
    "crop_right": (0.0, 0.45),
    "crop_top": (0.0, 0.45),
    "crop_bottom": (0.0, 0.45),
    "opacity": (0.0, 1.0),
    "speed": (0.25, 4.0),
    "zoom_amount": (1.0, 1.6),
    "exposure": (-2.5, 2.5),
    "brightness": (-1.0, 1.0),
    "contrast": (0.1, 3.0),
    "saturation": (0.0, 3.0),
    "gamma": (0.1, 5.0),
    "temperature": (-1.0, 1.0),
    "tint": (-1.0, 1.0),
    "highlights": (-1.0, 1.0),
    "shadows": (-1.0, 1.0),
    "intensity": (0.0, 4.0),
    "gain": (0.0, 2.5),
    "fade_in_sec": (0.0, 5.0),
    "fade_out_sec": (0.0, 5.0),
    "pan": (-1.0, 1.0),
    "noise_reduction": (0.0, 1.0),
    "target_lufs": (-24.0, -9.0),
    "font_size": (14.0, 140.0),
    "outline_thickness": (0.0, 10.0),
    "shadow_depth": (0.0, 8.0),
    "letter_spacing": (0.0, 15.0),
    "line_spacing": (0.0, 60.0),
    "time_offset_sec": (-10.0, 10.0),
    "duration_sec": (0.15, 60.0),
    "time_sec": (0.0, 3600.0),
    "start_in": (0.0, 36000.0),
    "end_in": (0.2, 36000.0),
    "new_start_sec": (0.0, 36000.0),
}

_VALID_KEYFRAME_PARAMS = {"pos_x", "pos_y", "scale_x", "scale_y", "rotation_deg", "opacity", "audio_gain"}
_VALID_ZOOM_PRESETS = {"none", "slow_push_in", "slow_pull_out", "punch_in"}
_VALID_POSITIONS = {
    "top_left", "top_center", "top_right",
    "center", "center_left", "center_right",
    "bottom_left", "bottom_center", "bottom_right",
}


class AIAction(BaseModel):
    """Single validated whitelisted AI editing instruction."""
    operation: str
    target_kind: Literal["clip", "overlay", "graphic", "audio", "project"] = "clip"
    target_id: Optional[int] = None
    params: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""


class AIEditProposal(BaseModel):
    """Structured AI response containing explanation, category strategy, actions & before/after diffs."""
    user_instruction: str
    category: str = "auto"
    source_mode: str = "OFFLINE_FALLBACK"  # "GEMINI_ONLINE" | "GEMINI_CACHED" | "OFFLINE_FALLBACK" | "API_DISABLED_OFFLINE" | "BUDGET_GUARD_OFFLINE" | "RATE_LIMITED_OFFLINE"
    explanation: str
    creative_notes: list[str] = Field(default_factory=list)
    actions: list[AIAction] = Field(default_factory=list)
    rejected_actions: list[str] = Field(default_factory=list)
    diff_lines: list[str] = Field(default_factory=list)
    advisory_notes: list[str] = Field(default_factory=list)
    is_major_change: bool = True
    tokens_used: int = 0
    model_used: str = "offline_director"
    error_detail: Optional[str] = None
    anchor_clip_id: Optional[int] = None


# Flat JSON Schema compatible with Google Interactions API
AI_EDIT_RESPONSE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "explanation": {"type": "string"},
        "category": {"type": "string"},
        "creative_notes": {"type": "array", "items": {"type": "string"}},
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "operation": {"type": "string"},
                    "target_kind": {"type": "string"},
                    "target_id": {"type": "integer"},
                    "params_json": {"type": "string"},
                    "summary": {"type": "string"},
                },
                "required": ["operation", "target_kind", "params_json", "summary"],
            },
        },
        "advisory_notes": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["explanation", "actions"],
}


# ---------------------------------------------------------------------------
# 13E.1 — Context Serialization (No raw videos!) & Optional Low-Res Frame
# ---------------------------------------------------------------------------

def _clip_duration_est(clip: TimelineClip) -> float:
    if clip.end_in is not None:
        raw = max(0.2, float(clip.end_in) - float(clip.start_in))
    else:
        raw = 5.0
    return round(raw / max(0.1, float(clip.speed or 1.0)), 3)


def build_editing_context(
    project: CreativeProject,
    *,
    selected_keys: Optional[list[tuple[str, int]]] = None,
    playhead_sec: float = 0.0,
    category_hint: str = "auto",
) -> dict[str, Any]:
    """Build a compact, metadata-rich JSON context summarizing project, selection & playhead."""
    sel_list = list(selected_keys or [])
    sel_set = set(sel_list)

    clips_ctx: list[dict] = []
    selected_clips: list[dict] = []
    for idx, c in enumerate(project.clips):
        c_dict = {
            "index": idx,
            "id": c.id,
            "track_id": c.track_id,
            "label": c.label or Path(c.source_path).name,
            "source_name": Path(c.source_path).name,
            "timeline_start_sec": c.timeline_start_sec,
            "start_in": c.start_in,
            "end_in": c.end_in,
            "duration_sec": _clip_duration_est(c),
            "speed": c.speed,
            "zoom_preset": c.zoom_preset,
            "zoom_amount": c.zoom_amount,
            "audio_gain": c.audio_gain,
            "transform": c.transform.model_dump(mode="json"),
            "color_grade": c.color_grade.model_dump(mode="json"),
            "effect_stack": [
                {"id": e.id, "type": e.effect_type, "enabled": e.enabled, "intensity": e.intensity}
                for e in c.effect_stack
            ],
            "audio_effects": c.audio_effects.model_dump(mode="json"),
            "keyframe_params": list(c.keyframes.keys()),
        }
        clips_ctx.append(c_dict)
        if ("clip", c.id) in sel_set:
            selected_clips.append(c_dict)

    selected_audio = [
        {
            "id": a.id,
            "track_id": a.track_id,
            "track_type": a.track_type,
            "label": a.label or Path(a.source_path).name,
            "gain": a.gain,
            "fade_in_sec": a.fade_in_sec,
            "fade_out_sec": a.fade_out_sec,
            "duck_to_speech": a.duck_to_speech,
        }
        for a in project.audio_tracks
        if ("audio", a.id) in sel_set
    ]

    selected_graphics = [
        m.model_dump(mode="json")
        for m in project.motion_graphics
        if ("graphic", m.id) in sel_set
    ]

    selected_overlays = [
        {
            "id": o.id,
            "kind": o.kind,
            "position": o.position,
            "opacity": o.opacity,
            "width_ratio": o.width_ratio,
        }
        for o in project.overlays
        if ("overlay", o.id) in sel_set
    ]

    seq_dur = max(
        [0.0]
        + [float(c.timeline_start_sec or 0.0) + _clip_duration_est(c) for c in project.clips]
        + [m.start_sec + m.duration_sec for m in project.motion_graphics]
        + [a.start_sec + (a.duration_sec or 0.0) for a in project.audio_tracks]
    )

    return {
        "project_name": project.project_name,
        "aspect_ratio": project.aspect_ratio,
        "quality": project.quality,
        "fps": project.fps,
        "target_lufs": project.target_lufs,
        "sequence_duration_sec": round(seq_dur, 2),
        "playhead_sec": round(float(playhead_sec), 3),
        "category": category_hint,
        "tracks": [
            {
                "track_id": t.track_id,
                "name": t.name,
                "kind": t.kind,
                "enabled": t.enabled,
                "locked": t.locked,
                "muted": t.muted,
                "solo": t.solo,
            }
            for t in project.timeline_tracks
        ],
        "selected_keys": [[k, i] for k, i in sel_list],
        "selected_clips": selected_clips,
        "selected_audio": selected_audio,
        "selected_graphics": selected_graphics,
        "selected_overlays": selected_overlays,
        "clips": clips_ctx,
        "transitions": [t.model_dump(mode="json") for t in project.transitions],
        "motion_graphics": [
            {"id": m.id, "kind": m.kind, "title": m.title, "preset": m.preset, "start_sec": m.start_sec}
            for m in project.motion_graphics
        ],
        "overlays": [{"id": o.id, "kind": o.kind, "start_sec": o.start_sec} for o in project.overlays],
        "audio_tracks": [
            {
                "id": a.id,
                "track_id": a.track_id,
                "track_type": a.track_type,
                "label": a.label or Path(a.source_path).name,
                "gain": a.gain,
                "duck_to_speech": a.duck_to_speech,
            }
            for a in project.audio_tracks
        ],
        "subtitle_srt": str(project.subtitle_srt.name) if project.subtitle_srt else None,
        "subtitle_style": project.subtitle_style.model_dump(mode="json"),
        "global_color_grade": project.global_color_grade.model_dump(mode="json"),
        "available_presets": {
            "color_presets": sorted(COLOR_PRESETS.keys()),
            "typography_presets": sorted(TYPOGRAPHY_PRESETS.keys()),
            "subtitle_presets": sorted(STYLE_PRESETS.keys()),
            "transitions": sorted(TRANSITION_MAP.keys()),
            "effects": sorted(EFFECT_CATALOG.keys()),
        },
        "recent_conversation": [
            {"role": t.role, "text": t.text, "clip_id": t.target_clip_id}
            for t in project.assistant_history[-6:]
        ],
    }


def extract_lowres_context_frame(clip: TimelineClip, at_local_sec: float = 0.5) -> Optional[Path]:
    """Extract ONE small (426px) JPEG frame for visual context without reading raw video into prompt."""
    src = Path(clip.source_path)
    if not src.exists():
        return None
    settings = get_settings()
    frame_dir = settings.previews_dir / "ai_frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    seek_t = max(0.0, float(clip.start_in) + max(0.0, float(at_local_sec)))
    out_jpg = frame_dir / f"ctx_clip_{clip.id}_{int(seek_t * 10)}.jpg"
    try:
        runner = FFmpegRunner()
        runner.run_ffmpeg(
            ["-ss", f"{seek_t:.2f}", "-i", str(src), "-vf", "scale=426:-2", "-frames:v", "1", "-q:v", "6", str(out_jpg)],
            description=f"Extract lightweight AI context frame for clip {clip.id}",
            show_progress=False,
            timeout=15,
        )
        return out_jpg if out_jpg.exists() else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 13E.3 — Strict Whitelisted Schema Validation
# ---------------------------------------------------------------------------

def _resolve_clip(project: CreativeProject, target_id: Optional[int]) -> Optional[TimelineClip]:
    if target_id is not None:
        return next((c for c in project.clips if c.id == target_id), None)
    return project.clips[0] if project.clips else None


def validate_ai_actions(
    actions: list[AIAction],
    project: CreativeProject,
) -> tuple[list[AIAction], list[str]]:
    """
    Validate every proposed AIAction against strict whitelists, existing asset/clip IDs,
    and safe parameter bounds. Returns `(valid_actions, rejected_reasons)`.
    """
    valid: list[AIAction] = []
    rejected: list[str] = []

    for act in actions:
        op = (act.operation or "").strip()
        if op not in SUPPORTED_AI_OPERATIONS:
            rejected.append(f"Rejected unsupported operation '{op}'.")
            continue

        params = dict(act.params or {})
        bad_param = False

        # Validate common numeric bounds
        for k, v in list(params.items()):
            if k in _NUMERIC_BOUNDS and v is not None:
                try:
                    num = float(v)
                except (TypeError, ValueError):
                    rejected.append(f"Rejected '{op}': non-numeric value for '{k}' ({v!r}).")
                    bad_param = True
                    break
                lo, hi = _NUMERIC_BOUNDS[k]
                if num < lo or num > hi:
                    rejected.append(
                        f"Rejected '{op}': parameter '{k}'={num} outside safe range [{lo}, {hi}]."
                    )
                    bad_param = True
                    break
                params[k] = num
        if bad_param:
            continue

        # Operation-specific validation
        if op == "set_transform":
            if act.target_kind == "clip" and act.target_id is not None and _resolve_clip(project, act.target_id) is None:
                rejected.append(f"Rejected 'set_transform': clip id #{act.target_id} not found.")
                continue
            am = params.get("aspect_mode")
            if am is not None and am not in ("contain", "crop", "stretch"):
                rejected.append(f"Rejected 'set_transform': invalid aspect_mode '{am}'.")
                continue

        elif op in ("set_speed", "set_dynamic_zoom"):
            if act.target_id is not None and _resolve_clip(project, act.target_id) is None:
                rejected.append(f"Rejected '{op}': clip id #{act.target_id} not found.")
                continue
            if op == "set_dynamic_zoom":
                zp = str(params.get("zoom_preset", "slow_push_in"))
                if zp not in _VALID_ZOOM_PRESETS:
                    rejected.append(f"Rejected 'set_dynamic_zoom': unsupported preset '{zp}'.")
                    continue

        elif op == "set_color_grade":
            preset = params.get("preset")
            if preset and str(preset) not in COLOR_PRESETS:
                rejected.append(f"Rejected 'set_color_grade': unknown preset '{preset}'.")
                continue
            lut_p = params.get("lut_path")
            if lut_p is not None and str(lut_p).strip():
                if not Path(str(lut_p)).exists():
                    rejected.append(f"Rejected 'set_color_grade': LUT file not found '{lut_p}'.")
                    continue

        elif op in ("add_effect", "remove_effect"):
            eff_type = str(params.get("effect_type", "")).strip().lower()
            if eff_type not in EFFECT_CATALOG:
                rejected.append(f"Rejected '{op}': unsupported effect '{eff_type}'.")
                continue
            params["effect_type"] = eff_type

        elif op == "set_subtitle_style":
            sp = params.get("preset")
            if sp and str(sp) not in STYLE_PRESETS:
                rejected.append(f"Rejected 'set_subtitle_style': unknown subtitle style '{sp}'.")
                continue
            pos = params.get("position")
            if pos and str(pos).lower() not in _VALID_POSITIONS:
                rejected.append(f"Rejected 'set_subtitle_style': invalid position '{pos}'.")
                continue

        elif op == "set_keyframe":
            kf_p = str(params.get("param", ""))
            if kf_p not in _VALID_KEYFRAME_PARAMS:
                rejected.append(f"Rejected 'set_keyframe': unsupported keyframeable property '{kf_p}'.")
                continue

        elif op == "set_project_aspect":
            ar = str(params.get("aspect_ratio", ""))
            if ar not in ("16:9", "9:16"):
                rejected.append(f"Rejected 'set_project_aspect': invalid aspect_ratio '{ar}'.")
                continue

        elif op == "set_transition":
            tt = str(params.get("transition_type", "crossfade"))
            if tt not in TRANSITION_MAP:
                rejected.append(f"Rejected 'set_transition': unknown transition '{tt}'.")
                continue

        elif op == "reorder_clips":
            order = params.get("clip_order")
            existing_ids = sorted(c.id for c in project.clips)
            if not isinstance(order, list) or sorted(int(x) for x in order) != existing_ids:
                rejected.append("Rejected 'reorder_clips': clip_order must be an exact permutation of project clip IDs.")
                continue

        valid.append(
            AIAction(
                operation=op,
                target_kind=act.target_kind,
                target_id=act.target_id,
                params=params,
                summary=act.summary,
            )
        )

    return valid, rejected


# ---------------------------------------------------------------------------
# 13E.2 & 13E.5 — Natural-Language Offline Planner (Category- & Memory-Aware)
# ---------------------------------------------------------------------------

def _infer_target_clip_from_text(
    lower: str,
    context: dict[str, Any],
    anchor_clip_id: Optional[int],
) -> Optional[dict]:
    clips = context.get("clips", [])
    if not clips:
        return None
    # Explicit "clip 2" / "clip #2" mention
    m = re.search(r"\bclip\s*#?\s*(\d+)\b", lower)
    if m:
        wanted = int(m.group(1))
        found = next((c for c in clips if c["id"] == wanted or c["index"] + 1 == wanted), None)
        if found:
            return found

    if context.get("selected_clips"):
        return context["selected_clips"][0]
    if anchor_clip_id is not None:
        found = next((c for c in clips if c["id"] == anchor_clip_id), None)
        if found:
            return found
    return clips[0]


def _last_referenced_clip_id(project: CreativeProject) -> Optional[int]:
    for turn in reversed(project.assistant_history):
        if turn.target_clip_id is not None:
            return turn.target_clip_id
    return None


def _detect_category(lower: str, hint: str) -> str:
    if hint and hint != "auto" and hint in AI_DIRECTOR_CATEGORIES:
        return hint
    if any(k in lower for k in ("food", "dish", "recipe", "restaurant", "warm appetizing", "brew", "coffee")):
        return "food_commercial"
    if any(k in lower for k in ("reel", "reels", "short", "tiktok", "vertical", "9:16")):
        return "instagram_reel"
    if any(k in lower for k in ("tech", "launch", "gadget", "futuristic", "software")):
        return "tech_launch"
    if any(k in lower for k in ("youtube", "tutorial", "explainer")):
        return "youtube"
    if any(k in lower for k in ("corporate", "executive", "business")):
        return "corporate"
    if any(k in lower for k in ("travel", "vacation", "vlog")):
        return "travel"
    if any(k in lower for k in ("cinematic", "film", "moody", "teal", "movie")):
        return "cinematic_montage"
    return "product_ad"


def offline_interpret_instruction(
    instruction: str,
    project: CreativeProject,
    context: dict[str, Any],
    *,
    category_hint: str = "auto",
) -> AIEditProposal:
    """
    Deterministic, category-aware offline planner mapping natural-language editing instructions
    to validated structured `AIAction` steps backed strictly by Phase 1–13D capabilities.
    """
    text = (instruction or "").strip()
    lower = text.lower()
    anchor_id = _last_referenced_clip_id(project)
    target_clip = _infer_target_clip_from_text(lower, context, anchor_id)
    clip_id = target_clip["id"] if target_clip else None
    cur_grade = (target_clip or {}).get("color_grade") or context.get("global_color_grade", {})
    cur_tf = (target_clip or {}).get("transform") or {}

    cat_key = _detect_category(lower, category_hint)
    cat_meta = AI_DIRECTOR_CATEGORIES.get(cat_key, AI_DIRECTOR_CATEGORIES["product_ad"])
    actions: list[AIAction] = []
    notes: list[str] = []
    advisory: list[str] = []
    explanations: list[str] = []

    # Reject obvious unsafe requests cleanly rather than guessing
    if any(tok in lower for tok in ("execute bash", "run shell", "powershell", "rm -rf", "os.system", "subprocess", "delete original", "overwrite raw")):
        return AIEditProposal(
            user_instruction=text,
            category=cat_key,
            source_mode="OFFLINE_FALLBACK",
            explanation="Safety guard: arbitrary shell/Python execution and raw footage deletion are forbidden.",
            rejected_actions=["Rejected unsafe instruction outside whitelisted editing actions."],
            is_major_change=False,
        )

    # --- 1. Color Grading & LUT ---
    color_params: dict[str, Any] = {}
    wants_color = False

    if "teal" in lower and "orange" in lower:
        color_params["preset"] = "cinematic_teal_orange"
        wants_color = True
        explanations.append("Apply Cinematic Teal & Orange preset.")
    elif "cinematic" in lower or "moody" in lower or "film" in lower:
        p = "moody_film" if "moody" in lower else "cinematic_teal_orange"
        color_params["preset"] = p
        color_params["contrast"] = 1.18
        wants_color = True
        explanations.append(f"Apply '{p}' color grade with elevated cinematic contrast.")
    elif "premium commercial" in lower or ("commercial" in lower and "colour" in lower or "color" in lower):
        color_params["preset"] = cat_meta["color"]
        wants_color = True
        explanations.append(f"Apply '{cat_meta['color']}' category commercial color grade.")

    # Relative warmth adjustments (13E.7 conversational memory!)
    if any(k in lower for k in ("reduce warmth", "less warm", "cooler", "cool down", "reduce the warmth")):
        cur_temp = float(cur_grade.get("temperature", 0.0))
        color_params["temperature"] = round(max(-1.0, cur_temp - 0.12), 2)
        wants_color = True
        explanations.append(f"Reduce warmth from {cur_temp:+.2f} -> {color_params['temperature']:+.2f}.")
    elif any(k in lower for k in ("warmer", "warmth", "warm", "golden")):
        cur_temp = float(cur_grade.get("temperature", 0.0))
        color_params["temperature"] = round(min(1.0, max(0.22, cur_temp + 0.18)), 2)
        if cat_key == "food_commercial" and "preset" not in color_params:
            color_params["preset"] = "warm_food"
        wants_color = True
        explanations.append(f"Increase warmth to {color_params['temperature']:+.2f}.")

    if "contrast" in lower:
        cur_ct = float(cur_grade.get("contrast", 1.0))
        delta = -0.10 if any(k in lower for k in ("lower", "reduce", "less", "soften")) else (0.08 if "slightly" in lower else 0.14)
        color_params["contrast"] = round(max(0.5, min(2.2, cur_ct + delta)), 2)
        wants_color = True
        explanations.append(f"Adjust contrast to {color_params['contrast']:.2f}.")

    if "saturation" in lower or "vibrant" in lower or "desaturate" in lower:
        cur_sat = float(cur_grade.get("saturation", 1.0))
        if any(k in lower for k in ("reduce", "less", "desaturate", "muted")):
            color_params["saturation"] = round(max(0.2, cur_sat - 0.18), 2)
        else:
            color_params["saturation"] = round(min(2.2, max(1.18, cur_sat + 0.15)), 2)
        wants_color = True
        explanations.append(f"Set saturation to {color_params['saturation']:.2f}.")

    if "exposure" in lower or "brighter" in lower or "darker" in lower:
        cur_exp = float(cur_grade.get("exposure", 0.0))
        if "darker" in lower or "lower exposure" in lower:
            color_params["exposure"] = round(max(-1.5, cur_exp - 0.25), 2)
        else:
            color_params["exposure"] = round(min(1.5, cur_exp + 0.25), 2)
        wants_color = True
        explanations.append(f"Set exposure to {color_params['exposure']:+.2f} EV.")

    if wants_color:
        scope_is_global = ("all clip" in lower or "entire video" in lower or "whole project" in lower or clip_id is None)
        actions.append(
            AIAction(
                operation="set_color_grade",
                target_kind="project" if scope_is_global else "clip",
                target_id=None if scope_is_global else clip_id,
                params=color_params,
                summary="Color grading adjustment",
            )
        )

    # --- 2. Transform / Zoom / Speed ---
    if clip_id is not None:
        if any(k in lower for k in ("50% slower", "half speed", "slow motion", "slower", "slow down")):
            spd = 0.5 if ("50%" in lower or "half" in lower or "slow motion" in lower) else 0.75
            actions.append(AIAction(operation="set_speed", target_kind="clip", target_id=clip_id, params={"speed": spd}, summary=f"Set clip #{clip_id} speed to {spd}x"))
            explanations.append(f"Set playback speed to {spd}x slow motion.")
        elif any(k in lower for k in ("faster", "speed up", "timelapse", "2x speed")):
            spd = 2.0 if "2x" in lower else 1.4
            actions.append(AIAction(operation="set_speed", target_kind="clip", target_id=clip_id, params={"speed": spd}, summary=f"Speed up clip #{clip_id} to {spd}x"))
            explanations.append(f"Speed up playback to {spd}x.")

        if any(k in lower for k in ("zoom out", "pull out")):
            actions.append(AIAction(operation="set_dynamic_zoom", target_kind="clip", target_id=clip_id, params={"zoom_preset": "slow_pull_out", "zoom_amount": 1.12}, summary=f"Apply slow pull-out zoom to clip #{clip_id}"))
            explanations.append("Add subtle slow pull-out dynamic zoom (1.12x).")
        elif any(k in lower for k in ("zoom", "push in", "dynamic zoom")):
            amt = 1.12 if ("subtle" in lower or "slight" in lower or "smooth" in lower) else 1.22
            actions.append(AIAction(operation="set_dynamic_zoom", target_kind="clip", target_id=clip_id, params={"zoom_preset": "slow_push_in", "zoom_amount": amt}, summary=f"Apply dynamic push-in zoom ({amt:.2f}x) to clip #{clip_id}"))
            explanations.append(f"Apply smooth slow push-in zoom ({amt:.2f}x).")

        tf_params: dict[str, Any] = {}
        if "rotate" in lower:
            rm = re.search(r"(-?\d+(?:\.\d+)?)\s*(?:deg|degree)", lower)
            tf_params["rotation_deg"] = float(rm.group(1)) if rm else 5.0
        if "opacity" in lower:
            om = re.search(r"opacity\s*(?:to)?\s*(\d+(?:\.\d+)?)", lower)
            if om:
                val = float(om.group(1))
                tf_params["opacity"] = val / 100.0 if val > 1.0 else val
        if "flip" in lower:
            tf_params["flip_h"] = "vertical" not in lower
            if "vertical" in lower:
                tf_params["flip_v"] = True
        if any(k in lower for k in ("reposition", "move left", "move right", "shift up", "shift down")):
            if "left" in lower:
                tf_params["pos_x"] = round(max(-0.5, float(cur_tf.get("pos_x", 0.0)) - 0.10), 2)
            elif "right" in lower:
                tf_params["pos_x"] = round(min(0.5, float(cur_tf.get("pos_x", 0.0)) + 0.10), 2)
            if "up" in lower:
                tf_params["pos_y"] = round(max(-0.5, float(cur_tf.get("pos_y", 0.0)) - 0.10), 2)
            elif "down" in lower:
                tf_params["pos_y"] = round(min(0.5, float(cur_tf.get("pos_y", 0.0)) + 0.10), 2)
        if "crop" in lower:
            tf_params.update({"crop_left": 0.08, "crop_right": 0.08, "aspect_mode": "crop"})
        if tf_params:
            actions.append(AIAction(operation="set_transform", target_kind="clip", target_id=clip_id, params=tf_params, summary=f"Adjust transform on clip #{clip_id}"))
            explanations.append(f"Update spatial transform ({', '.join(tf_params.keys())}).")

    # --- 3. Effects Stack ---
    if clip_id is not None:
        if "vignette" in lower:
            ang = 0.45 if ("subtle" in lower or "slight" in lower) else 0.70
            actions.append(AIAction(operation="add_effect", target_kind="clip", target_id=clip_id, params={"effect_type": "vignette", "intensity": 0.85 if "subtle" in lower else 1.15, "angle": ang}, summary="Add cinematic vignette"))
            explanations.append("Add non-destructive vignette effect.")
        if "blur" in lower:
            actions.append(AIAction(operation="add_effect", target_kind="clip", target_id=clip_id, params={"effect_type": "gaussian_blur", "intensity": 0.85, "sigma": 3.5}, summary="Add Gaussian blur"))
            explanations.append("Add Gaussian blur effect.")
        if "sharpen" in lower or "crisp" in lower:
            actions.append(AIAction(operation="add_effect", target_kind="clip", target_id=clip_id, params={"effect_type": "sharpen", "intensity": 1.0, "amount": 0.65}, summary="Add sharpening"))
            explanations.append("Add unsharp detail sharpening.")
        if "stabilize" in lower or "shaky" in lower:
            actions.append(AIAction(operation="add_effect", target_kind="clip", target_id=clip_id, params={"effect_type": "stabilize", "intensity": 1.0, "smoothing": 10}, summary="Enable 2-pass video stabilization"))
            explanations.append("Enable 2-pass vidstab stabilization.")
        if "grain" in lower or "retro" in lower:
            actions.append(AIAction(operation="add_effect", target_kind="clip", target_id=clip_id, params={"effect_type": "film_grain", "intensity": 0.9, "strength": 7}, summary="Add subtle film grain"))
            explanations.append("Add film grain texture.")

    # --- 4. Audio ---
    if any(k in lower for k in ("lower background music", "lower music", "quieter music", "music quieter")):
        mus = next((a for a in project.audio_tracks if a.track_type == "music"), None)
        if mus:
            new_g = round(max(0.10, mus.gain * 0.65), 2)
            actions.append(AIAction(operation="set_audio_adjustments", target_kind="audio", target_id=mus.id, params={"gain": new_g, "duck_to_speech": True}, summary=f"Lower BGM gain {mus.gain:.2f} -> {new_g:.2f}"))
            explanations.append(f"Lower background music gain to {new_g:.2f} with speech ducking.")
    if any(k in lower for k in ("increase voice", "boost voice", "louder voice", "voice volume")):
        if clip_id is not None:
            actions.append(AIAction(operation="set_audio_adjustments", target_kind="clip", target_id=clip_id, params={"gain": 1.30, "voice_enhance": True}, summary=f"Boost voice clarity on clip #{clip_id}"))
            explanations.append("Boost voice gain to 1.30x and enable voice polish EQ/compressor.")
    if "audio fade" in lower or ("fade" in lower and "audio" in lower):
        if clip_id is not None:
            actions.append(AIAction(operation="set_audio_adjustments", target_kind="clip", target_id=clip_id, params={"fade_in_sec": 0.4, "fade_out_sec": 0.6}, summary="Add smooth audio fades"))
            explanations.append("Add 0.4s fade-in and 0.6s fade-out.")
    if "reduce noise" in lower or "denoise audio" in lower:
        if clip_id is not None:
            actions.append(AIAction(operation="set_audio_adjustments", target_kind="clip", target_id=clip_id, params={"noise_reduction": 0.45}, summary="Apply FFT audio noise reduction"))
            explanations.append("Enable audio noise reduction (0.45).")
    if "normalize" in lower or "loudness" in lower:
        actions.append(AIAction(operation="set_audio_adjustments", target_kind="project", params={"target_lufs": -14.0, "loudness_normalize": True}, summary="Normalize project loudness to -14.0 LUFS"))
        explanations.append("Normalize EBU R128 loudness target to -14.0 LUFS.")

    # --- 5. Text, Titles & Subtitles ---
    if any(k in lower for k in ("subtitle", "caption", "captions", "font", "typography")):
        sub_params: dict[str, Any] = {}
        if any(k in lower for k in ("animated", "improve", "stylish", "dynamic", "professional", "better")):
            sub_params.update({
                "preset": cat_meta["subtitle"],
                "font_bold": True,
                "outline_thickness": 3.0,
                "shadow_depth": 2.0,
                "box_enabled": True,
                "animation_preset": "kinetic_pop",
                "avoid_overlap": True,
            })
        if "top" in lower and ("caption" in lower or "subtitle" in lower):
            sub_params["position"] = "top_center"
        elif "center" in lower and ("caption" in lower or "subtitle" in lower):
            sub_params["position"] = "center"
        elif "bottom" in lower:
            sub_params["position"] = "bottom_center"
        if "larger" in lower or "bigger" in lower:
            cur_sz = project.subtitle_style.font_size or 52
            sub_params["font_size"] = min(96, cur_sz + 8)
        elif "smaller" in lower:
            cur_sz = project.subtitle_style.font_size or 52
            sub_params["font_size"] = max(24, cur_sz - 8)
        if "georgia" in lower:
            sub_params["font_family"] = "Georgia"
        if "cyan" in lower:
            sub_params["text_color_hex"] = "#00FFCC"
        elif "yellow" in lower:
            sub_params["text_color_hex"] = "#FFE135"

        if sub_params:
            actions.append(AIAction(operation="set_subtitle_style", target_kind="project", params=sub_params, summary="Upgrade animated subtitle styling"))
            explanations.append("Update animated caption style, readability outline/box, and safe positioning.")
        if ("generate" in lower or "transcribe" in lower) and project.subtitle_srt is None and clip_id is not None:
            actions.append(AIAction(operation="generate_subtitles", target_kind="clip", target_id=clip_id, summary="Transcribe clip speech into SRT captions"))
            explanations.append("Generate speech-to-text SRT captions.")

    if "add title" in lower or "opening title" in lower or "make the opening stronger" in lower or "stronger opening" in lower:
        has_title = any(m.start_sec <= 1.5 for m in project.motion_graphics)
        title_text = "Crafted To Stand Out" if cat_key == "product_ad" else (
            "Freshly Roasted Craft" if cat_key == "food_commercial" else "Discover The Story"
        )
        actions.append(
            AIAction(
                operation="add_or_update_title",
                target_kind="graphic",
                params={
                    "title": title_text,
                    "subtitle": f"{cat_meta['label']} Edit",
                    "kind": "title_card" if not has_title else "lower_third",
                    "preset": cat_meta["typo"],
                    "position": "center" if not has_title else "bottom_left",
                    "start_sec": 0.2,
                    "duration_sec": 3.0,
                },
                summary="Add high-impact opening hook title",
            )
        )
        if clip_id is not None and not any(a.operation == "set_dynamic_zoom" for a in actions):
            actions.append(AIAction(operation="set_dynamic_zoom", target_kind="clip", target_id=project.clips[0].id if project.clips else clip_id, params={"zoom_preset": "punch_in", "zoom_amount": 1.15}, summary="Add punch-in kinetic energy to opening clip"))
        explanations.append("Strengthen the first 3 seconds with an opening title card and kinetic punch-in zoom.")

    # --- 6. Timeline / Aspect / Transitions / Pauses / Reorder / Premium ---
    if "9:16" in lower or "vertical" in lower or "reels" in lower or "shorts" in lower:
        if project.aspect_ratio != "9:16":
            actions.append(AIAction(operation="set_project_aspect", target_kind="project", params={"aspect_ratio": "9:16"}, summary="Reframe project canvas to 9:16 vertical"))
            explanations.append("Switch project canvas to 9:16 vertical with safe-zone caption margins.")

    if "reduce" in lower and "transition" in lower and project.transitions:
        for t in project.transitions:
            actions.append(AIAction(operation="set_transition", target_kind="project", params={"between_clip_index": t.between_clip_index, "transition_type": "crossfade", "duration_sec": 0.25}, summary=f"Simplify transition #{t.between_clip_index} to 0.25s crossfade"))
        explanations.append("Simplify transitions to clean 0.25s crossfades.")
    elif ("suggest transition" in lower or "add transition" in lower) and len(project.clips) >= 2:
        for i in range(len(project.clips) - 1):
            actions.append(AIAction(operation="set_transition", target_kind="project", params={"between_clip_index": i, "transition_type": cat_meta["transition"], "duration_sec": 0.45}, summary=f"Set '{cat_meta['transition']}' between clip {i}->{i+1}"))
        explanations.append(f"Apply cohesive '{cat_meta['transition']}' pacing transitions.")

    if any(k in lower for k in ("unnecessary pause", "detect pause", "find pause", "check pause", "long pause", "remove pause", "silence")):
        actions.append(AIAction(operation="detect_pauses", target_kind="clip", target_id=clip_id, params={"noise_db": -30.0, "min_silence_sec": 0.55}, summary="Scan clip audio for long pauses (non-destructive EDL suggestion)"))
        explanations.append("Analyze speech track for long silences without deleting anything automatically.")

    if ("shot order" in lower or "better order" in lower or "reorder" in lower or "storytelling" in lower) and len(project.clips) >= 2:
        # Suggest putting shortest high-energy hook first if currently longer than clip 2
        durs = [(c.id, _clip_duration_est(c)) for c in project.clips]
        if len(durs) >= 2 and durs[0][1] > durs[1][1] * 1.4:
            reordered = [durs[1][0], durs[0][0]] + [d[0] for d in durs[2:]]
            actions.append(AIAction(operation="reorder_clips", target_kind="project", params={"clip_order": reordered}, summary="Move brisk shorter clip first to sharpen opening hook"))
            explanations.append("Lead with the snappier shorter shot to improve hook retention.")
        else:
            advisory.append("Current shot order already places shorter opening hook shots before longer story segments.")

    if "premium commercial" in lower or ("cinematic" in lower and not actions):
        if clip_id is not None:
            actions.append(AIAction(operation="set_color_grade", target_kind="clip", target_id=clip_id, params={"preset": cat_meta["color"], "contrast": 1.15}, summary=f"Apply '{cat_meta['color']}' look"))
            actions.append(AIAction(operation="add_effect", target_kind="clip", target_id=clip_id, params={"effect_type": "vignette", "intensity": 0.8, "angle": 0.48}, summary="Add subtle vignette"))
            actions.append(AIAction(operation="set_dynamic_zoom", target_kind="clip", target_id=clip_id, params={"zoom_preset": "slow_push_in", "zoom_amount": 1.12}, summary="Add subtle slow push-in"))
            explanations.append(f"Apply {cat_meta['label']} cinematic commercial polish.")

    # Open-ended AI Director analysis/suggestion requests inspect actual project state
    is_open_suggest = any(
        k in lower for k in (
            "suggest", "recommend", "analyze", "analyse", "review", "improve",
            "what should i", "give me ideas", "editing plan", "ai director",
            "make it better", "make this better", "polish", "optimize", "overall",
        )
    )
    if is_open_suggest and not actions:
        if clip_id is not None:
            target_clip = _resolve_clip(project, clip_id)
            if target_clip is not None:
                if not target_clip.color_grade.preset and abs(target_clip.color_grade.contrast - 1.0) < 0.02:
                    actions.append(
                        AIAction(
                            operation="set_color_grade",
                            target_kind="clip",
                            target_id=clip_id,
                            params={"preset": cat_meta["color"], "contrast": 1.12},
                            summary=f"Apply '{cat_meta['color']}' grade to clip #{clip_id}",
                        )
                    )
                    explanations.append(f"Clip #{clip_id} has neutral grading — recommend '{cat_meta['color']}'.")
                if not target_clip.zoom_preset or target_clip.zoom_preset == "none":
                    actions.append(
                        AIAction(
                            operation="set_dynamic_zoom",
                            target_kind="clip",
                            target_id=clip_id,
                            params={"zoom_preset": "slow_push_in", "zoom_amount": 1.10},
                            summary=f"Add gentle push-in zoom (1.10x) on clip #{clip_id}",
                        )
                    )
                    explanations.append(f"Add subtle kinetic motion (1.10x slow push-in) to clip #{clip_id}.")
            if len(project.clips) >= 2 and not project.transitions:
                actions.append(
                    AIAction(
                        operation="set_transition",
                        target_kind="project",
                        params={"between_clip_index": 0, "transition_type": cat_meta["transition"], "duration_sec": 0.4},
                        summary=f"Add '{cat_meta['transition']}' transition (clip 0->1)",
                    )
                )
                explanations.append(f"No transitions configured — recommend '{cat_meta['transition']}' (0.4s) between opening shots.")
            if not project.motion_graphics:
                actions.append(
                    AIAction(
                        operation="add_or_update_title",
                        target_kind="graphic",
                        params={
                            "title": project.project_name.replace("_", " ").title() or "Opening Hook",
                            "subtitle": f"{cat_meta['label']} Edit",
                            "kind": "title_card",
                            "preset": cat_meta["typo"],
                            "position": "center",
                            "start_sec": 0.2,
                            "duration_sec": 3.0,
                        },
                        summary="Add opening hook title card",
                    )
                )
                explanations.append("No title/graphics found — recommend an opening hook title card.")
            if abs(float(project.target_lufs or -14.0) - (-14.0)) > 0.5:
                actions.append(
                    AIAction(
                        operation="set_audio_adjustments",
                        target_kind="project",
                        params={"target_lufs": -14.0, "loudness_normalize": True},
                        summary="Normalize loudness target to -14.0 LUFS",
                    )
                )
                explanations.append("Align target loudness to -14.0 LUFS for web/social playback.")
            if not actions:
                actions.append(
                    AIAction(
                        operation="set_subtitle_style",
                        target_kind="project",
                        params={
                            "preset": cat_meta["subtitle"],
                            "font_bold": True,
                            "outline_thickness": 3.0,
                            "shadow_depth": 2.0,
                            "animation_preset": "kinetic_pop",
                            "avoid_overlap": True,
                        },
                        summary=f"Refine captions with '{cat_meta['subtitle']}' preset",
                    )
                )
                explanations.append(
                    f"Clip #{clip_id} already has grading and motion — recommend refining animated captions ('{cat_meta['subtitle']}')."
                )
            if len(project.media_bin) > 0:
                advisory.append(
                    f"Context inspected: {len(project.media_bin)} media asset(s), {len(project.clips)} timeline clip(s), {project.aspect_ratio} @ {project.fps:.0f}fps."
                )
        else:
            advisory.append(
                f"Project '{project.project_name}' has 0 clips on the timeline ({len(project.media_bin)} media asset(s) in Media Bin). "
                "Drag a video clip from Media Bin onto V1 first so AI Director can inspect frames and suggest edits."
            )

    valid, rejected = validate_ai_actions(actions, project)
    diff_lines = summarize_action_diffs(valid, project)
    if not explanations and advisory:
        explanations = advisory
    elif not explanations:
        explanations = [
            f"No destructive changes required; ready to inspect clip #{clip_id} ({cat_meta['label']} profile)."
            if clip_id is not None
            else "Project ready. Specify a transformation, color look, audio, subtitle, or pacing request."
        ]

    return AIEditProposal(
        user_instruction=text,
        category=cat_key,
        source_mode="OFFLINE_FALLBACK",
        explanation=" ".join(explanations),
        creative_notes=[f"Category Strategy: {cat_meta['label']} (color={cat_meta['color']}, transition={cat_meta['transition']})"],
        actions=valid,
        rejected_actions=rejected,
        diff_lines=diff_lines,
        advisory_notes=advisory,
        is_major_change=bool(valid),
        anchor_clip_id=clip_id,
    )


# ---------------------------------------------------------------------------
# 13E.8 — Gemini Model Catalog, Effort Support & Online Planner
# ---------------------------------------------------------------------------

MODEL_EFFORT_LEVELS: dict[str, list[tuple[str, str]]] = {
    "offline_planner": [],
    "gemini-3.5-flash-lite": [("minimal", "Minimal"), ("low", "Low"), ("medium", "Medium"), ("high", "High")],
    "gemini-3.1-flash-lite": [("minimal", "Minimal"), ("low", "Low"), ("medium", "Medium"), ("high", "High")],
    "gemini-4-hydrogen": [("low", "Low"), ("medium", "Medium"), ("high", "High"), ("xhigh", "XHigh")],
    "gemini-3.6-flash": [("minimal", "Minimal"), ("low", "Low"), ("medium", "Medium"), ("high", "High")],
}

MODEL_DEFAULT_EFFORT: dict[str, str] = {
    "gemini-3.5-flash-lite": "minimal",
    "gemini-3.1-flash-lite": "minimal",
    "gemini-4-hydrogen": "high",
    "gemini-3.6-flash": "medium",
}

SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
SUPPORTED_TEXT_EXTS = {".txt", ".md", ".srt", ".ass", ".json", ".csv"}


def get_supported_efforts(model_key: str) -> list[tuple[str, str]]:
    """Return officially supported Interactions thinking_level tuples (value, label)."""
    return list(MODEL_EFFORT_LEVELS.get(model_key, []))


def list_configured_ai_models() -> list[dict[str, str]]:
    """Return ONLY genuinely configured models (offline planner + settings Gemini models)."""
    settings = get_settings()
    key_ok = bool(get_gemini_api_key())
    online_ready = bool(settings.gemini_allow_api and key_ok)
    items: list[dict[str, str]] = [
        {
            "key": "offline_planner",
            "name": "Offline Planner",
            "tag": "Local • Safe",
            "description": "Deterministic local action planner (zero API calls)",
        }
    ]
    seen = {"offline_planner"}
    for idx, mdl in enumerate([settings.gemini_model, *settings.gemini_fallback_models]):
        if not mdl or mdl in seen:
            continue
        seen.add(mdl)
        role_tag = "Primary" if idx == 0 else ("Thinking" if mdl == "gemini-4-hydrogen" else "Fallback")
        items.append(
            {
                "key": mdl,
                "name": mdl,
                "tag": role_tag if online_ready else "Opt-in Off",
                "description": (
                    "Live Gemini Interactions model" if online_ready else "Requires Opt-in in Settings + API key"
                ),
            }
        )
    return items


def _summarize_attachments(attachments: Optional[list[str]]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Validate attachments safely into bounded context entries + optional low-res image parts."""
    meta_entries: list[dict[str, str]] = []
    img_parts: list[dict[str, str]] = []
    for raw_path in attachments or []:
        p = Path(raw_path)
        if not p.exists() or not p.is_file():
            meta_entries.append({"name": p.name, "status": "missing"})
            continue
        ext = p.suffix.lower()
        size_kb = max(1, int(round(p.stat().st_size / 1024.0)))
        if ext in SUPPORTED_TEXT_EXTS:
            try:
                snippet = p.read_text(encoding="utf-8", errors="replace")[:4000]
            except Exception:
                snippet = ""
            meta_entries.append({"name": p.name, "kind": "text", "size_kb": str(size_kb), "excerpt": snippet})
        elif ext in SUPPORTED_IMAGE_EXTS:
            meta_entries.append({"name": p.name, "kind": "image", "size_kb": str(size_kb)})
            if p.stat().st_size <= 2 * 1024 * 1024:
                try:
                    mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
                    img_parts.append({"type": "image", "data": base64.b64encode(p.read_bytes()).decode("utf-8"), "mime_type": mime})
                except Exception:
                    pass
        else:
            meta_entries.append({"name": p.name, "kind": "metadata_only", "size_kb": str(size_kb)})
    return meta_entries, img_parts


def _get_ai_cache_file(cache_key: str) -> Path:
    settings = get_settings()
    cdir = settings.highlights_dir / "cache"
    cdir.mkdir(parents=True, exist_ok=True)
    return cdir / f"ai_edit_{cache_key}.json"


def summarize_action_diffs(actions: list[AIAction], project: CreativeProject) -> list[str]:
    """Generate human-readable before -> after parameter diff lines for the Proposal Card."""
    diffs: list[str] = []
    for act in actions:
        op = act.operation
        if op == "set_color_grade":
            target = project.global_color_grade if act.target_kind == "project" else getattr(_resolve_clip(project, act.target_id), "color_grade", project.global_color_grade)
            parts = []
            for k in ("preset", "exposure", "brightness", "contrast", "saturation", "temperature", "tint", "intensity"):
                if k in act.params and act.params[k] is not None:
                    old_v = getattr(target, k, None)
                    parts.append(f"{k}: {old_v} -> {act.params[k]}")
            diffs.append(f"[Color #{act.target_id or 'Global'}] " + (", ".join(parts) or act.summary))
        elif op == "set_speed":
            c = _resolve_clip(project, act.target_id)
            diffs.append(f"[Speed Clip #{c.id if c else act.target_id}] {c.speed if c else 1.0:.2f}x -> {act.params['speed']:.2f}x")
        elif op == "set_dynamic_zoom":
            c = _resolve_clip(project, act.target_id)
            old_z = f"{c.zoom_preset or 'none'} ({c.zoom_amount:.2f}x)" if c else "none"
            diffs.append(f"[Zoom Clip #{c.id if c else act.target_id}] {old_z} -> {act.params.get('zoom_preset')} ({act.params.get('zoom_amount', 1.15):.2f}x)")
        elif op == "set_transform":
            diffs.append(f"[Transform Clip #{act.target_id}] " + ", ".join(f"{k}={v}" for k, v in act.params.items()))
        elif op == "add_effect":
            diffs.append(f"[+Effect Clip #{act.target_id}] {act.params.get('effect_type')} (intensity={act.params.get('intensity', 1.0)})")
        elif op == "set_audio_adjustments":
            diffs.append(f"[Audio {act.target_kind} #{act.target_id or 'Project'}] " + ", ".join(f"{k}={v}" for k, v in act.params.items()))
        elif op == "set_subtitle_style":
            diffs.append("[Subtitle Style] " + ", ".join(f"{k}={v}" for k, v in act.params.items()))
        else:
            diffs.append(f"[{op}] {act.summary or json.dumps(act.params)}")
    return diffs


def plan_ai_edits(
    instruction: str,
    project: CreativeProject,
    *,
    selected_keys: Optional[list[tuple[str, int]]] = None,
    playhead_sec: float = 0.0,
    category_hint: str = "auto",
    allow_api: Optional[bool] = None,
    use_cache: bool = True,
    include_frame_context: bool = False,
    model_override: Optional[str] = None,
    thinking_level: Optional[str] = None,
    attachments: Optional[list[str]] = None,
    cancel_event=None,
    client_factory=None,
) -> AIEditProposal:
    """
    Interpret user editing instructions using Gemini Interactions API (when opted in & within budget)
    or deterministic category-aware offline planner. Never leaks API keys or executes unsafe code.
    """
    settings = get_settings()
    context = build_editing_context(
        project,
        selected_keys=selected_keys,
        playhead_sec=playhead_sec,
        category_hint=category_hint,
    )
    attach_meta, attach_imgs = _summarize_attachments(attachments)
    if attach_meta:
        context["attachments"] = attach_meta

    if cancel_event is not None and cancel_event.is_set():
        return AIEditProposal(
            user_instruction=instruction.strip(),
            category=category_hint,
            source_mode="CANCELED",
            explanation="Request canceled before execution.",
            is_major_change=False,
        )

    eff_allow = settings.gemini_allow_api if allow_api is None else bool(allow_api)
    api_key = get_gemini_api_key()
    usage = get_daily_api_usage()

    # Explicit local Offline Planner choice overrides API call completely
    if model_override == "offline_planner":
        prop = offline_interpret_instruction(instruction, project, context, category_hint=category_hint)
        prop.source_mode = "OFFLINE_FALLBACK"
        prop.model_used = "offline_planner"
        if attach_meta:
            prop.advisory_notes.append(f"Attached context noted ({len(attach_meta)} file(s)); processed locally.")
        return prop

    # Check disabled / missing key / daily budget guard before any network call
    if not eff_allow or not api_key:
        prop = offline_interpret_instruction(instruction, project, context, category_hint=category_hint)
        prop.source_mode = "API_DISABLED_OFFLINE"
        if not eff_allow:
            prop.advisory_notes.append("Gemini online mode disabled (gemini_allow_api=False); running offline planner cleanly.")
        else:
            prop.advisory_notes.append("GEMINI_API_KEY not configured; running offline planner cleanly.")
        return prop

    if usage["calls"] >= settings.gemini_daily_call_limit:
        prop = offline_interpret_instruction(instruction, project, context, category_hint=category_hint)
        prop.source_mode = "BUDGET_GUARD_OFFLINE"
        prop.error_detail = f"Daily API budget limit reached ({usage['calls']}/{settings.gemini_daily_call_limit})."
        prop.advisory_notes.append(prop.error_detail)
        return prop

    # Build bounded candidate model chain honoring configured model_override
    configured_chain = [settings.gemini_model, *settings.gemini_fallback_models]
    if model_override and model_override in configured_chain:
        candidate_models = [model_override, *[m for m in configured_chain if m != model_override]]
    else:
        candidate_models = list(configured_chain)

    # Cache lookup keyed by instruction + context + category + primary model + effort
    cache_payload = json.dumps(
        {
            "instruction": instruction.strip(),
            "context": context,
            "category": category_hint,
            "model": candidate_models[0],
            "thinking_level": thinking_level or "",
        },
        sort_keys=True,
    )
    cache_key = hashlib.sha256(cache_payload.encode("utf-8")).hexdigest()[:16]
    cache_file = _get_ai_cache_file(cache_key)
    if use_cache and cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            cached_prop = AIEditProposal(**cached)
            cached_prop.source_mode = "GEMINI_CACHED"
            cached_prop.tokens_used = 0
            valid, rej = validate_ai_actions(cached_prop.actions, project)
            cached_prop.actions = valid
            cached_prop.rejected_actions.extend(rej)
            cached_prop.diff_lines = summarize_action_diffs(valid, project)
            cached_prop.is_major_change = bool(valid)
            return cached_prop
        except Exception:
            pass

    prompt = (
        "You are an expert non-linear video editor inside HYPERION (AI Video Editor).\n"
        f"User instruction: {instruction.strip()}\n"
        f"Video category preference: {category_hint}\n\n"
        f"Current Editor Context JSON (NEVER invent paths or unsupported operations):\n"
        f"{json.dumps(context, indent=2)}\n\n"
        f"Allowed `operation` values ONLY: {sorted(SUPPORTED_AI_OPERATIONS)}.\n"
        "Return strict JSON matching the schema. Each item in `actions` has `operation`, `target_kind`, "
        "`target_id` (clip/audio/graphic id or 0 for project), `params_json` (JSON object string of parameters), and `summary`."
    )

    parts: list[dict[str, str]] = [{"type": "text", "text": prompt}]
    if include_frame_context and context.get("selected_clips"):
        first_id = context["selected_clips"][0]["id"]
        c_obj = _resolve_clip(project, first_id)
        if c_obj is not None:
            jpg = extract_lowres_context_frame(c_obj, max(0.0, playhead_sec - float(c_obj.timeline_start_sec or 0.0)))
            if jpg is not None:
                b64 = base64.b64encode(jpg.read_bytes()).decode("utf-8")
                parts.append({"type": "image", "data": b64, "mime_type": "image/jpeg"})
    parts.extend(attach_imgs[:3])
    input_parts: Any = parts if len(parts) > 1 else prompt

    client = client_factory(api_key) if client_factory else _create_bounded_gemini_client(api_key)
    last_err = None
    saw_rate_or_503 = False

    for model_name in candidate_models:
        if cancel_event is not None and cancel_event.is_set():
            return AIEditProposal(
                user_instruction=instruction.strip(),
                category=category_hint,
                source_mode="CANCELED",
                explanation="Request canceled before API call.",
                is_major_change=False,
            )
        cur_usage = get_daily_api_usage()
        if cur_usage["calls"] >= settings.gemini_daily_call_limit:
            last_err = f"Daily limit reached ({cur_usage['calls']}/{settings.gemini_daily_call_limit})."
            break
        try:
            gen_cfg: dict[str, Any] = {"max_output_tokens": min(1200, settings.gemini_max_output_tokens)}
            supported_efforts = {k for k, _lbl in MODEL_EFFORT_LEVELS.get(model_name, [])}
            if thinking_level and thinking_level in supported_efforts:
                gen_cfg["thinking_level"] = thinking_level
            inter = client.interactions.create(
                model=model_name,
                input=input_parts,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": AI_EDIT_RESPONSE_SCHEMA,
                },
                generation_config=gen_cfg,
                store=False,
                timeout=settings.gemini_timeout_sec,
            )
            tokens_used = int(getattr(getattr(inter, "usage", None), "total_tokens", 0) or 0)
            _record_api_usage(tokens_used)

            parsed = json.loads(inter.output_text)
            raw_actions: list[AIAction] = []
            for raw in parsed.get("actions", []):
                pjson = raw.get("params_json", "{}")
                try:
                    pdict = json.loads(pjson) if isinstance(pjson, str) else dict(pjson or {})
                except Exception:
                    pdict = {}
                tid = raw.get("target_id")
                eff_tid = None if (tid in (None, 0) and raw.get("target_kind") == "project") else tid
                raw_actions.append(
                    AIAction(
                        operation=str(raw.get("operation", "")),
                        target_kind=raw.get("target_kind", "clip") if raw.get("target_kind") in ("clip", "overlay", "graphic", "audio", "project") else "clip",
                        target_id=eff_tid,
                        params=pdict,
                        summary=str(raw.get("summary", "")),
                    )
                )

            valid, rej = validate_ai_actions(raw_actions, project)
            anchor = next((a.target_id for a in valid if a.target_kind == "clip" and a.target_id is not None), None)
            proposal = AIEditProposal(
                user_instruction=instruction.strip(),
                category=str(parsed.get("category") or category_hint),
                source_mode="GEMINI_ONLINE",
                explanation=str(parsed.get("explanation") or "Gemini AI generated editing proposal."),
                creative_notes=[str(x) for x in parsed.get("creative_notes", [])],
                actions=valid,
                rejected_actions=rej,
                diff_lines=summarize_action_diffs(valid, project),
                advisory_notes=[str(x) for x in parsed.get("advisory_notes", [])],
                is_major_change=bool(valid),
                tokens_used=tokens_used,
                model_used=model_name,
                anchor_clip_id=anchor,
            )
            try:
                cache_file.write_text(json.dumps(proposal.model_dump(mode="json"), indent=2), encoding="utf-8")
            except Exception:
                pass
            return proposal
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            if _is_retryable_or_transient_error(exc):
                saw_rate_or_503 = True
                logger.warning("Transient Gemini 429/503 on '%s', trying next fallback: %s", model_name, exc)
                time.sleep(0.05)  # Short bounded backoff
                continue
            logger.warning("Gemini AI Assistant error on '%s': %s", model_name, exc)
            break

    # Graceful offline fallback if Gemini API failed or hit 429/503 across chain
    fb = offline_interpret_instruction(instruction, project, context, category_hint=category_hint)
    fb.source_mode = "RATE_LIMITED_OFFLINE" if saw_rate_or_503 else "OFFLINE_FALLBACK"
    fb.error_detail = last_err
    if last_err:
        fb.advisory_notes.append(f"Fell back cleanly offline ({last_err}).")
    return fb


def revise_ai_proposal(
    feedback: str,
    previous_proposal: AIEditProposal,
    project: CreativeProject,
    *,
    selected_keys: Optional[list[tuple[str, int]]] = None,
    playhead_sec: float = 0.0,
    allow_api: Optional[bool] = None,
    include_frame_context: bool = False,
    model_override: Optional[str] = None,
    thinking_level: Optional[str] = None,
    attachments: Optional[list[str]] = None,
    cancel_event=None,
    client_factory=None,
) -> AIEditProposal:
    """Revise the previous proposal incrementally using follow-up feedback & prior anchor clip."""
    eff_keys = list(selected_keys or [])
    if not eff_keys and previous_proposal.anchor_clip_id is not None:
        eff_keys = [("clip", previous_proposal.anchor_clip_id)]
    combined_prompt = (
        f"Revise previous edit ('{previous_proposal.user_instruction}') with feedback: {feedback.strip()}"
    )
    revised = plan_ai_edits(
        combined_prompt,
        project,
        selected_keys=eff_keys,
        playhead_sec=playhead_sec,
        category_hint=previous_proposal.category,
        allow_api=allow_api,
        include_frame_context=include_frame_context,
        model_override=model_override,
        thinking_level=thinking_level,
        attachments=attachments,
        cancel_event=cancel_event,
        client_factory=client_factory,
    )
    revised.anchor_clip_id = revised.anchor_clip_id or previous_proposal.anchor_clip_id
    return revised


# ---------------------------------------------------------------------------
# 13E.3 / 13E.4 / 13E.6 — Whitelisted Execution onto CreativeProject
# ---------------------------------------------------------------------------

def apply_actions_to_project(
    project: CreativeProject,
    actions: list[AIAction],
    *,
    execute_heavy_subtitles_or_silence: bool = True,
) -> tuple[bool, list[str]]:
    """
    Execute ONLY pre-validated whitelisted `AIAction` items against `project` (either live inside
    a `QUndoStack` transaction OR on an isolated preview copy). Returns `(changed, notes)`.
    """
    valid, rejected = validate_ai_actions(actions, project)
    if not valid:
        return False, rejected

    changed = False
    exec_notes: list[str] = []

    for act in valid:
        op = act.operation
        p = act.params

        if op == "set_transform":
            clip = _resolve_clip(project, act.target_id)
            if clip is not None:
                for field in (
                    "pos_x", "pos_y", "scale_x", "scale_y", "uniform_scale",
                    "rotation_deg", "crop_left", "crop_right", "crop_top", "crop_bottom",
                    "opacity", "aspect_mode", "flip_h", "flip_v",
                ):
                    if field in p and p[field] is not None:
                        setattr(clip.transform, field, p[field])
                if clip.transform.uniform_scale and "scale_x" in p and "scale_y" not in p:
                    clip.transform.scale_y = clip.transform.scale_x
                changed = True

        elif op == "set_speed":
            clip = _resolve_clip(project, act.target_id)
            if clip is not None and "speed" in p:
                clip.speed = round(float(p["speed"]), 3)
                changed = True

        elif op == "set_dynamic_zoom":
            clip = _resolve_clip(project, act.target_id)
            if clip is not None:
                zp = str(p.get("zoom_preset", "slow_push_in"))
                clip.zoom_preset = None if zp == "none" else zp
                if "zoom_amount" in p:
                    clip.zoom_amount = round(float(p["zoom_amount"]), 3)
                changed = True

        elif op == "set_color_grade":
            target_cfg: Optional[ColorGradeConfig] = None
            clip = None
            if act.target_kind == "project" or act.target_id is None:
                target_cfg = project.global_color_grade
            else:
                clip = _resolve_clip(project, act.target_id)
                if clip is not None:
                    target_cfg = clip.color_grade
            if target_cfg is not None:
                preset = p.get("preset")
                overrides = {
                    k: v
                    for k, v in p.items()
                    if k != "preset" and v is not None and k in target_cfg.model_fields
                }
                if "lut_path" in overrides:
                    overrides["lut_path"] = Path(str(overrides["lut_path"]))
                merged = resolve_grade_config(
                    preset=str(preset) if preset else None,
                    config=target_cfg if not preset else None,
                    **overrides,
                )
                if clip is not None:
                    clip.color_grade = merged
                else:
                    project.global_color_grade = merged
                changed = True

        elif op == "add_effect":
            clip = _resolve_clip(project, act.target_id)
            if clip is not None:
                etype = str(p["effect_type"])
                cat = EFFECT_CATALOG[etype]
                nid = max((e.id for e in clip.effect_stack), default=0) + 1
                eparams = dict(cat.get("default_params", {}))
                for pk in eparams:
                    if pk in p:
                        eparams[pk] = p[pk]
                clip.effect_stack.append(
                    EffectStackItem(
                        id=nid,
                        effect_type=etype,
                        label=str(cat.get("label", etype)),
                        enabled=True,
                        intensity=round(float(p.get("intensity", cat.get("default_intensity", 1.0))), 3),
                        params=eparams,
                    )
                )
                changed = True

        elif op == "remove_effect":
            clip = _resolve_clip(project, act.target_id)
            if clip is not None:
                before_n = len(clip.effect_stack)
                clip.effect_stack = [e for e in clip.effect_stack if e.effect_type != p["effect_type"]]
                if len(clip.effect_stack) != before_n:
                    changed = True

        elif op == "set_audio_adjustments":
            if "target_lufs" in p and p["target_lufs"] is not None:
                project.target_lufs = float(p["target_lufs"])
                changed = True
            if act.target_kind == "audio" and act.target_id is not None:
                atr = next((a for a in project.audio_tracks if a.id == act.target_id), None)
                if atr is not None:
                    if "gain" in p:
                        atr.gain = float(p["gain"])
                    if "fade_in_sec" in p:
                        atr.fade_in_sec = float(p["fade_in_sec"])
                        atr.audio_effects.fade_in_sec = float(p["fade_in_sec"])
                    if "fade_out_sec" in p:
                        atr.fade_out_sec = float(p["fade_out_sec"])
                        atr.audio_effects.fade_out_sec = float(p["fade_out_sec"])
                    if "duck_to_speech" in p:
                        atr.duck_to_speech = bool(p["duck_to_speech"])
                    changed = True
            elif act.target_kind == "clip":
                clip = _resolve_clip(project, act.target_id)
                if clip is not None:
                    if "gain" in p:
                        clip.audio_gain = float(p["gain"])
                    for f in ("fade_in_sec", "fade_out_sec", "pan", "noise_reduction", "voice_enhance", "loudness_normalize"):
                        if f in p and p[f] is not None:
                            setattr(clip.audio_effects, f, p[f])
                    changed = True

        elif op == "set_subtitle_style":
            st = project.subtitle_style
            for f in (
                "preset", "font_family", "font_size", "font_bold", "font_italic",
                "text_color_hex", "outline_color_hex", "outline_thickness",
                "shadow_depth", "box_enabled", "box_color_hex", "position",
                "letter_spacing", "line_spacing", "animation_preset",
                "time_offset_sec", "avoid_overlap",
            ):
                if f in p and p[f] is not None:
                    setattr(st, f, p[f])
            changed = True

        elif op == "add_or_update_title":
            nid = max((m.id for m in project.motion_graphics), default=0) + 1
            mg = MotionGraphicSpec(
                id=nid,
                kind=p.get("kind", "title_card") if p.get("kind") in ("title_card", "lower_third", "animated_caption", "intro", "outro") else "title_card",
                title=str(p.get("title", "Featured Showcase")),
                subtitle=str(p.get("subtitle", "")),
                track_id="T1",
                start_sec=float(p.get("start_sec", 0.2)),
                duration_sec=float(p.get("duration_sec", 3.0)),
                preset=str(p.get("preset", "modern_bold")) if str(p.get("preset", "")) in TYPOGRAPHY_PRESETS else "modern_bold",
                position=str(p.get("position", "center")),
                text_color_hex=p.get("text_color_hex"),
            )
            project.motion_graphics.append(mg)
            changed = True

        elif op == "generate_subtitles" and execute_heavy_subtitles_or_silence:
            clip = _resolve_clip(project, act.target_id)
            if clip is not None and Path(clip.source_path).exists():
                settings = get_settings()
                existing = settings.subtitles_dir / f"{Path(clip.source_path).stem}.srt"
                if existing.exists():
                    project.subtitle_srt = existing
                    changed = True
                else:
                    try:
                        res = transcribe_audio(clip.source_path, model_size="base")
                        project.subtitle_srt = res.srt_path
                        changed = True
                    except Exception as exc:
                        exec_notes.append(f"Transcription note: {exc}")

        elif op == "set_keyframe":
            clip = _resolve_clip(project, act.target_id)
            if clip is not None:
                add_or_update_keyframe(
                    clip.keyframes,
                    str(p["param"]),
                    float(p.get("time_sec", 0.0)),
                    float(p.get("value", 0.0)),
                )
                changed = True

        elif op == "set_project_aspect":
            project.aspect_ratio = str(p["aspect_ratio"])
            changed = True

        elif op == "set_transition":
            bi = int(p.get("between_clip_index", 0))
            if 0 <= bi < len(project.clips) - 1:
                tt = str(p.get("transition_type", "crossfade"))
                dur = float(p.get("duration_sec", 0.45))
                ex = next((t for t in project.transitions if t.between_clip_index == bi), None)
                if ex:
                    ex.transition_type = tt
                    ex.duration_sec = dur
                else:
                    project.transitions.append(TransitionSpec(between_clip_index=bi, transition_type=tt, duration_sec=dur))
                changed = True

        elif op == "move_or_trim_clip":
            clip = _resolve_clip(project, act.target_id or p.get("clip_id"))
            if clip is not None:
                if "start_in" in p:
                    clip.start_in = float(p["start_in"])
                if "end_in" in p:
                    clip.end_in = float(p["end_in"])
                if "new_start_sec" in p:
                    clip.timeline_start_sec = float(p["new_start_sec"])
                changed = True

        elif op == "reorder_clips":
            id_map = {c.id: c for c in project.clips}
            new_order = [id_map[int(cid)] for cid in p["clip_order"] if int(cid) in id_map]
            if len(new_order) == len(project.clips):
                cursor = 0.0
                for c in new_order:
                    c.timeline_start_sec = round(cursor, 4)
                    cursor += _clip_duration_est(c)
                project.clips = new_order
                changed = True

        elif op == "detect_pauses" and execute_heavy_subtitles_or_silence:
            clip = _resolve_clip(project, act.target_id)
            if clip is not None and Path(clip.source_path).exists():
                try:
                    edl = detect_silence(
                        clip.source_path,
                        noise_threshold_db=float(p.get("noise_db", -30.0)),
                        min_silence_duration=float(p.get("min_silence_sec", 0.55)),
                    )
                    exec_notes.append(
                        f"Detected {len(edl.silence_segments)} pause(s) ({edl.total_silence_seconds:.2f}s total). "
                        f"EDL saved to {edl.edl_path.name if edl.edl_path else 'edl/'} (never auto-deleted)."
                    )
                except Exception as exc:
                    exec_notes.append(f"Silence detection skipped cleanly: {exc}")

    return changed, exec_notes + rejected
