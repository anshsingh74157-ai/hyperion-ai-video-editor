from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from typing import Literal, Optional, Union
from pydantic import BaseModel, Field

from config.settings import get_settings

logger = logging.getLogger("CreativeTimeline")


class KeyframePoint(BaseModel):
    """Single linear keyframe value anchored at clip-local `time_sec` (Phase 13D)."""
    time_sec: float = 0.0
    value: float = 0.0
    easing: Literal["linear"] = "linear"


class EffectStackItem(BaseModel):
    """Ordered non-destructive effect node stored on a timeline clip or overlay (Phase 13D)."""
    id: int
    effect_type: str      # gaussian_blur, sharpen, denoise, stabilize, film_grain, vignette, fade_in, fade_out, color_grade, lut
    label: str = ""
    enabled: bool = True
    intensity: float = 1.0
    params: dict[str, Union[float, int, str, bool]] = Field(default_factory=dict)


class ClipTransformConfig(BaseModel):
    """Non-destructive spatial geometry, crop, opacity, flip, and aspect fitting (Phase 13D)."""
    pos_x: float = 0.0           # Normalized canvas offset (-1.0 .. 1.0)
    pos_y: float = 0.0           # Normalized canvas offset (-1.0 .. 1.0)
    scale_x: float = 1.0         # Horizontal scale factor (0.1 .. 4.0)
    scale_y: float = 1.0         # Vertical scale factor (0.1 .. 4.0)
    uniform_scale: bool = True
    rotation_deg: float = 0.0    # Degrees (-180 .. 180)
    crop_left: float = 0.0       # Fraction of frame width (0.0 .. 0.45)
    crop_right: float = 0.0
    crop_top: float = 0.0        # Fraction of frame height (0.0 .. 0.45)
    crop_bottom: float = 0.0
    opacity: float = 1.0         # 0.0 .. 1.0
    aspect_mode: Literal["contain", "crop", "stretch"] = "contain"
    flip_h: bool = False
    flip_v: bool = False


class AudioEffectConfig(BaseModel):
    """Non-destructive clip/track audio fades, balance, noise reduction, voice polish & LUFS toggle (Phase 13D)."""
    fade_in_sec: float = 0.0
    fade_out_sec: float = 0.0
    pan: float = 0.0              # -1.0 (left) .. 0.0 (center) .. 1.0 (right)
    noise_reduction: float = 0.0  # 0.0 .. 1.0 (FFmpeg afftdn)
    voice_enhance: bool = False   # High-pass + mild compressor voice polish
    loudness_normalize: bool = True


class SubtitleStyleConfig(BaseModel):
    """Project-level SRT/ASS subtitle typography, positioning, animation & safe-zone settings (Phase 13D)."""
    preset: str = "bold_yellow"
    font_family: Optional[str] = None
    font_size: Optional[int] = None
    font_bold: Optional[bool] = None
    font_italic: Optional[bool] = None
    text_color_hex: Optional[str] = None
    outline_color_hex: Optional[str] = None
    outline_thickness: Optional[float] = None
    shadow_depth: Optional[float] = None
    box_enabled: bool = False
    box_color_hex: Optional[str] = None
    position: str = "bottom_center"   # top_left, top_center, top_right, center, bottom_left, bottom_center, bottom_right
    margin_v: Optional[int] = None
    line_spacing: int = 0
    letter_spacing: float = 0.0
    animation_preset: str = "none"    # none, kinetic_pop, slide_up_minimal, impact_ad, typewriter
    time_offset_sec: float = 0.0
    avoid_overlap: bool = True


class ColorGradeConfig(BaseModel):
    """Non-destructive color grading, enhancement, and stabilization settings for a clip or timeline."""
    preset: Optional[str] = None
    exposure: float = 0.0         # -2.0 to 2.0 EV (FFmpeg exposure)
    brightness: float = 0.0       # -1.0 to 1.0 (FFmpeg eq)
    contrast: float = 1.0         # 0.0 to 3.0 (FFmpeg eq)
    saturation: float = 1.0       # 0.0 to 3.0 (FFmpeg eq)
    gamma: float = 1.0            # 0.1 to 10.0 (FFmpeg eq)
    temperature: float = 0.0      # -1.0 (cool) to 1.0 (warm) via colorbalance
    tint: float = 0.0             # -1.0 (green) to 1.0 (magenta) via colorbalance
    highlights: float = 0.0       # -1.0 to 1.0 (colorbalance rh/gh/bh)
    shadows: float = 0.0          # -1.0 to 1.0 (colorbalance rs/gs/bs)
    intensity: float = 1.0        # 0.0 to 1.5 overall grade blend scale
    lut_path: Optional[Path] = None
    lut_interp: str = "tetrahedral"
    sharpen: float = 0.0          # 0.0 to 2.0 (unsharp amount)
    denoise: float = 0.0          # 0.0 to 10.0 (hqdn3d strength)
    stabilize: bool = False
    stabilize_smoothing: int = 10


class TimelineClip(BaseModel):
    """A source media segment placed on a creative video track."""
    id: int
    source_path: Path
    label: str = ""
    track_id: str = "V1"
    timeline_start_sec: Optional[float] = None
    start_in: float = 0.0
    end_in: Optional[float] = None
    speed: float = 1.0                 # >1.0 fast forward, <1.0 slow motion
    speed_ramp: Optional[dict] = None  # Optional Phase 11B multi-segment ramp config
    zoom_preset: Optional[str] = None  # e.g., "slow_push_in", "slow_pull_out", "punch_in"
    zoom_amount: float = 1.0           # Peak zoom factor (e.g., 1.15)
    audio_gain: float = 1.0
    color_grade: ColorGradeConfig = Field(default_factory=ColorGradeConfig)
    transform: ClipTransformConfig = Field(default_factory=ClipTransformConfig)
    effect_stack: list[EffectStackItem] = Field(default_factory=list)
    audio_effects: AudioEffectConfig = Field(default_factory=AudioEffectConfig)
    keyframes: dict[str, list[KeyframePoint]] = Field(default_factory=dict)


class TransitionSpec(BaseModel):
    """Transition applied between consecutive clips (index i -> i+1)."""
    between_clip_index: int
    transition_type: str = "crossfade"  # crossfade, dissolve, fade_black, fade_white, slide_left, slide_right, zoom_in
    duration_sec: float = 0.5


class MotionGraphicSpec(BaseModel):
    """Non-destructive animated typography, title card, lower third, caption, or intro/outro overlay."""
    id: int
    kind: Literal["title_card", "lower_third", "animated_caption", "intro", "outro"] = "title_card"
    title: str
    subtitle: str = ""
    track_id: str = "T1"
    start_sec: float = 0.0
    duration_sec: float = 3.0
    anim_in_sec: float = 0.4
    anim_out_sec: float = 0.35
    preset: str = "modern_bold"
    caption_style: str = "kinetic_pop"   # kinetic_pop, slide_up_minimal, impact_ad, typewriter
    position: str = "center"             # top_left, top_center, top_right, center, bottom_left, bottom_center, bottom_right, custom
    custom_x: Optional[int] = None
    custom_y: Optional[int] = None
    accent_color_hex: Optional[str] = None
    text_color_hex: Optional[str] = None
    box_color_hex: Optional[str] = None
    font_family: Optional[str] = None
    font_size: Optional[int] = None
    font_bold: Optional[bool] = None
    outline_color_hex: Optional[str] = None
    outline_thickness: Optional[float] = None
    shadow_depth: Optional[float] = None
    box_enabled: Optional[bool] = None
    letter_spacing: float = 0.0
    line_spacing: int = 0


class OverlaySpec(BaseModel):
    """Smart compositing layer: B-roll overlay, Picture-in-Picture, or alpha-masked image/video."""
    id: int
    source_path: Path
    kind: Literal["broll", "pip", "image", "video"] = "pip"
    track_id: str = "V2"
    start_sec: float = 0.0
    duration_sec: Optional[float] = None
    position: str = "top_right"          # top_left, top_right, bottom_left, bottom_right, center, fullscreen, custom
    custom_x: Optional[int] = None
    custom_y: Optional[int] = None
    width_ratio: float = 0.32            # Relative width compared to canvas
    opacity: float = 1.0                 # 0.0 to 1.0
    chromakey_color: Optional[str] = None
    chromakey_similarity: float = 0.12
    blend_mode: str = "normal"           # normal, screen, multiply, overlay, addition
    mask_shape: str = "rect"             # rect, rounded, circle
    feather_px: int = 0
    transform: ClipTransformConfig = Field(default_factory=ClipTransformConfig)
    effect_stack: list[EffectStackItem] = Field(default_factory=list)
    keyframes: dict[str, list[KeyframePoint]] = Field(default_factory=dict)


class AudioTrackSpec(BaseModel):
    """Layered BGM, SFX, or voiceover audio event on the creative timeline."""
    id: int
    source_path: Path
    track_type: Literal["music", "sfx", "voiceover"] = "music"
    track_id: str = "A2"
    start_sec: float = 0.0
    duration_sec: Optional[float] = None
    gain: float = 0.85
    fade_in_sec: float = 0.5
    fade_out_sec: float = 0.8
    duck_to_speech: bool = True
    label: str = ""
    audio_effects: AudioEffectConfig = Field(default_factory=AudioEffectConfig)
    keyframes: dict[str, list[KeyframePoint]] = Field(default_factory=dict)


class TimelineTrackSpec(BaseModel):
    """Configurable NLE track lane metadata (Phase 13C)."""
    track_id: str
    name: str
    kind: Literal["video", "overlay", "subtitle", "audio"]
    enabled: bool = True
    locked: bool = False
    muted: bool = False
    solo: bool = False
    height_px: int = 56


class TimelineMarker(BaseModel):
    """Named timeline marker for snapping and chapter navigation (Phase 13C)."""
    id: int
    time_sec: float
    label: str = ""
    color_hex: str = "#F59E0B"


class AssistantTurn(BaseModel):
    """Single persisted AI Assistant conversation turn without secrets (Phase 13E)."""
    role: Literal["user", "assistant"]
    text: str
    target_kind: Optional[str] = None
    target_clip_id: Optional[int] = None
    status: str = ""
    source_mode: str = ""
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def default_timeline_tracks() -> list[TimelineTrackSpec]:
    """Return canonical V1/V2/T1/A1/A2 desktop NLE track layout."""
    return [
        TimelineTrackSpec(track_id="V1", name="Primary Video", kind="video", height_px=52),
        TimelineTrackSpec(track_id="V2", name="B-Roll & Overlays", kind="overlay", height_px=44),
        TimelineTrackSpec(track_id="T1", name="Titles & Subtitles", kind="subtitle", height_px=40),
        TimelineTrackSpec(track_id="A1", name="Voice & Narration", kind="audio", height_px=46),
        TimelineTrackSpec(track_id="A2", name="Music & SFX", kind="audio", height_px=46),
    ]


class MediaBinAsset(BaseModel):
    """Project Media Bin item connecting imported video/audio/images & proxies to CreativeProject (Phase 13B)."""
    id: int
    file_path: Path
    file_name: str
    media_type: Literal["video", "audio", "image"]
    folder: str = "Root"
    file_size_bytes: int = 0
    sha256: str = ""
    imported_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    duration_seconds: float = 0.0
    width: int = 0
    height: int = 0
    display_width: int = 0
    display_height: int = 0
    fps: float = 0.0
    video_codec: Optional[str] = None
    audio_codec: Optional[str] = None
    audio_channels: Optional[int] = None
    audio_sample_rate: Optional[int] = None
    category: str = "uncategorized"
    thumbnail_path: Optional[Path] = None
    waveform_path: Optional[Path] = None
    proxy_paths: dict[str, str] = Field(default_factory=dict)  # {"360": "...", "480": "...", "720": "..."}
    prefer_proxy: bool = False
    proxy_status: str = "none"  # none | queued | generating | ready | failed | canceled
    usable: bool = True
    issues: list[str] = Field(default_factory=list)


class CreativeProject(BaseModel):
    """Unified, non-destructive JSON editing timeline across Phases 11A-11E & 13."""
    project_name: str
    aspect_ratio: str = "16:9"            # "16:9" or "9:16"
    quality: str = "1080p"                # "preview", "1080p", or "4k"
    fps: float = 30.0
    target_lufs: float = -14.0
    approval_status: str = "PENDING_APPROVAL"  # "PENDING_APPROVAL" | "APPROVED" | "RENDERED"
    clips: list[TimelineClip] = Field(default_factory=list)
    transitions: list[TransitionSpec] = Field(default_factory=list)
    motion_graphics: list[MotionGraphicSpec] = Field(default_factory=list)
    overlays: list[OverlaySpec] = Field(default_factory=list)
    audio_tracks: list[AudioTrackSpec] = Field(default_factory=list)
    subtitle_srt: Optional[Path] = None
    subtitle_style: SubtitleStyleConfig = Field(default_factory=SubtitleStyleConfig)
    global_color_grade: ColorGradeConfig = Field(default_factory=ColorGradeConfig)
    media_folders: list[str] = Field(default_factory=lambda: ["Root", "Video", "Audio", "Images", "B-Roll"])
    media_bin: list[MediaBinAsset] = Field(default_factory=list)
    timeline_tracks: list[TimelineTrackSpec] = Field(default_factory=default_timeline_tracks)
    markers: list[TimelineMarker] = Field(default_factory=list)
    manifest_path: Optional[Path] = None
    notes: list[str] = Field(default_factory=list)
    assistant_history: list[AssistantTurn] = Field(default_factory=list)
    timeline_path: Optional[Path] = None


def create_creative_project(
    project_name: str,
    aspect_ratio: str = "16:9",
    quality: str = "1080p",
    fps: float = 30.0,
    target_lufs: float = -14.0,
    output_path: Optional[Union[str, Path]] = None,
    overwrite: bool = False,
) -> CreativeProject:
    """Create and persist a new editable creative project timeline (status=PENDING_APPROVAL)."""
    settings = get_settings()
    settings.resolve_canvas_dimensions(aspect_ratio=aspect_ratio, quality=quality)

    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in project_name).strip("_") or "project"
    target = Path(output_path) if output_path else settings.projects_dir / f"{safe_name}_timeline.json"
    final_path = settings.get_safe_output_path(target, overwrite=overwrite)

    project = CreativeProject(
        project_name=project_name,
        aspect_ratio=aspect_ratio,
        quality=quality,
        fps=fps,
        target_lufs=target_lufs,
        timeline_path=final_path,
    )
    save_creative_timeline(project, path=final_path, overwrite=True)
    logger.info("Created CreativeProject '%s' at: %s", project_name, final_path)
    return project


def save_creative_timeline(
    project: CreativeProject,
    path: Optional[Union[str, Path]] = None,
    overwrite: bool = True,
) -> Path:
    """Persist CreativeProject JSON cleanly without mutating any raw source media."""
    settings = get_settings()
    target = Path(path) if path else (project.timeline_path or settings.projects_dir / f"{project.project_name}_timeline.json")
    final_path = settings.get_safe_output_path(target, overwrite=overwrite)
    project.timeline_path = final_path
    final_path.parent.mkdir(parents=True, exist_ok=True)
    with open(final_path, "w", encoding="utf-8") as f:
        json.dump(project.model_dump(mode="json"), f, indent=2)
    return final_path


def load_creative_timeline(path: Union[str, Path]) -> CreativeProject:
    """Load and validate an existing CreativeProject JSON timeline, resolving portable relative paths."""
    p = Path(path).resolve()
    if not p.exists():
        raise FileNotFoundError(f"Creative timeline not found: {p}")
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    project = CreativeProject(**data)

    base_dir = p.parent

    def _resolve_portable(val: Optional[Path]) -> Optional[Path]:
        if val is None:
            return None
        vp = Path(val)
        if not vp.is_absolute():
            candidate = (base_dir / vp).resolve()
            if candidate.exists():
                return candidate
        return vp

    for c in project.clips:
        resolved = _resolve_portable(c.source_path)
        if resolved is not None:
            c.source_path = resolved
        if getattr(c.color_grade, "lut_path", None):
            c.color_grade.lut_path = _resolve_portable(c.color_grade.lut_path)
    for o in project.overlays:
        resolved = _resolve_portable(o.source_path)
        if resolved is not None:
            o.source_path = resolved
    for a in project.audio_tracks:
        resolved = _resolve_portable(a.source_path)
        if resolved is not None:
            a.source_path = resolved
    if project.subtitle_srt:
        project.subtitle_srt = _resolve_portable(project.subtitle_srt)
    if getattr(project.global_color_grade, "lut_path", None):
        project.global_color_grade.lut_path = _resolve_portable(project.global_color_grade.lut_path)

    project.timeline_path = p
    return project


def approve_creative_timeline(timeline_or_path: Union[str, Path, CreativeProject]) -> CreativeProject:
    """Mark a creative project timeline APPROVED for final high-res rendering."""
    project = (
        timeline_or_path
        if isinstance(timeline_or_path, CreativeProject)
        else load_creative_timeline(timeline_or_path)
    )
    project.approval_status = "APPROVED"
    if project.timeline_path:
        save_creative_timeline(project, path=project.timeline_path, overwrite=True)
    logger.info("CreativeProject '%s' approved for final export.", project.project_name)
    return project
