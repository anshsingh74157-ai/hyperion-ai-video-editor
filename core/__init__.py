from .ffmpeg_runner import FFmpegRunner, FFmpegError, FFmpegCanceledError
from .metadata import extract_metadata, MediaMetadata, VideoStreamInfo, AudioStreamInfo
from .thumbnail import (
    generate_thumbnail,
    generate_thumbnail_grid,
    generate_adaptive_contact_sheets,
    generate_image_thumbnail,
    generate_audio_waveform_thumbnail,
)
from .trimmer import trim_video
from .merger import merge_videos
from .audio import extract_audio, remove_audio, replace_audio
from .preview import generate_video_preview, generate_fast_scrub_preview

# Phase 8: AI Speech & Audio Intelligence
from .transcriber import transcribe_audio, clear_whisper_cache, TranscriptionResult, SubtitleSegment
from .silence_detector import detect_silence, apply_edl_cuts, EditDecisionList, TimeInterval
from .audio_mixer import mix_background_music

# Phase 9: AI Visual Understanding & Smart B-Roll / Overlays
from .subtitle_styler import (
    SubtitleStylePreset,
    STYLE_PRESETS,
    convert_srt_to_ass,
    burn_subtitles,
    preview_styled_subtitles,
)
from .visual_analyzer import (
    Chapter,
    SceneDescription,
    HighlightCandidate,
    VisualAnalysisReport,
    analyze_video_with_gemini,
    is_gemini_available,
    check_gemini_connectivity,
    get_daily_api_usage,
)
from .highlight_generator import (
    HighlightItem,
    HighlightTimeline,
    suggest_highlights,
    approve_highlight,
    render_approved_highlight,
)

# Phase 11: Unified Creative Editing Engine
from .creative_timeline import (
    AssistantTurn,
    AudioEffectConfig,
    ClipTransformConfig,
    ColorGradeConfig,
    EffectStackItem,
    KeyframePoint,
    MediaBinAsset,
    SubtitleStyleConfig,
    TimelineClip,
    TransitionSpec,
    MotionGraphicSpec,
    OverlaySpec,
    AudioTrackSpec,
    TimelineTrackSpec,
    TimelineMarker,
    default_timeline_tracks,
    CreativeProject,
    create_creative_project,
    save_creative_timeline,
    load_creative_timeline,
    approve_creative_timeline,
)
from .keyframes import (
    EFFECT_CATALOG,
    evaluate_keyframes,
    add_or_update_keyframe,
    remove_keyframe_at,
    move_keyframe_time,
    build_ffmpeg_lerp_expr,
    apply_clip_inspector_effects,
)
from .motion_graphics import (
    TypographyPreset,
    TYPOGRAPHY_PRESETS,
    build_motion_graphics_ass,
    convert_srt_to_animated_ass,
    apply_motion_graphics,
    render_intro_outro_card,
    apply_lower_third,
    apply_animated_captions,
)
from .transitions_pacing import (
    TRANSITION_MAP,
    BeatAnalysisResult,
    detect_music_beats,
    apply_fade_in_out,
    apply_speed_change,
    apply_speed_ramp,
    apply_dynamic_zoom,
    transition_merge_clips,
    create_beat_synced_edit,
)
from .compositor import (
    OverlaySuggestionItem,
    OverlaySuggestionPlan,
    apply_overlays,
    suggest_verified_overlays,
)
from .color_enhancement import (
    COLOR_PRESETS,
    validate_lut_file,
    import_lut,
    resolve_grade_config,
    build_enhancement_filter_parts,
    enhance_video,
    render_color_before_after_preview,
)
from .sound_design import (
    SfxSuggestionItem,
    SoundDesignPlan,
    AudioMixReport,
    measure_loudness,
    generate_open_source_sfx_pack,
    suggest_sfx_placements,
    build_audio_effect_filter,
    mix_layered_audio,
)
from .creative_engine import render_creative_project

# Phase 12: Autonomous AI Video Production Engine
from .media_ingestion import (
    IngestedMediaAsset,
    ProjectManifest,
    ingest_media,
    inspect_single_media_file,
)
from .footage_analyzer import (
    AnalyzedShotSegment,
    ClipUnderstanding,
    FootageUnderstandingReport,
    analyze_footage,
)
from .creative_director import (
    CATEGORY_PROFILES,
    ProductionBrief,
    PlannedClipBeat,
    EditingConcept,
    CreativeDirectorPlan,
    infer_production_brief,
    create_creative_director_plan,
)
from .autonomous_editor import build_autonomous_timeline
from .creative_qc import (
    QCCriterionResult,
    CreativeQCReport,
    evaluate_creative_quality,
    revise_timeline_from_feedback,
)
from .export_manager import (
    ExportAuditReport,
    AutonomousProductionPackage,
    audit_rendered_video,
    export_dual_previews,
    check_source_supports_quality,
    export_verified_production,
    run_autonomous_production,
)
from .ai_assistant import (
    AI_DIRECTOR_CATEGORIES,
    SUPPORTED_AI_OPERATIONS,
    AIAction,
    AIEditProposal,
    build_editing_context,
    validate_ai_actions,
    offline_interpret_instruction,
    plan_ai_edits,
    revise_ai_proposal,
    apply_actions_to_project,
)

__all__ = [
    "FFmpegRunner",
    "FFmpegError",
    "FFmpegCanceledError",
    "extract_metadata",
    "MediaMetadata",
    "VideoStreamInfo",
    "AudioStreamInfo",
    "generate_thumbnail",
    "generate_thumbnail_grid",
    "generate_adaptive_contact_sheets",
    "generate_image_thumbnail",
    "generate_audio_waveform_thumbnail",
    "trim_video",
    "merge_videos",
    "extract_audio",
    "remove_audio",
    "replace_audio",
    "generate_video_preview",
    "generate_fast_scrub_preview",
    # Phase 8
    "transcribe_audio",
    "clear_whisper_cache",
    "TranscriptionResult",
    "SubtitleSegment",
    "detect_silence",
    "apply_edl_cuts",
    "EditDecisionList",
    "TimeInterval",
    "mix_background_music",
    # Phase 9
    "SubtitleStylePreset",
    "STYLE_PRESETS",
    "convert_srt_to_ass",
    "burn_subtitles",
    "preview_styled_subtitles",
    "Chapter",
    "SceneDescription",
    "HighlightCandidate",
    "VisualAnalysisReport",
    "analyze_video_with_gemini",
    "is_gemini_available",
    "check_gemini_connectivity",
    "get_daily_api_usage",
    "HighlightItem",
    "HighlightTimeline",
    "suggest_highlights",
    "approve_highlight",
    "render_approved_highlight",
    # Phase 11A
    "ColorGradeConfig",
    "TimelineClip",
    "TransitionSpec",
    "MotionGraphicSpec",
    "OverlaySpec",
    "AudioTrackSpec",
    "TimelineTrackSpec",
    "TimelineMarker",
    "default_timeline_tracks",
    "CreativeProject",
    "create_creative_project",
    "save_creative_timeline",
    "load_creative_timeline",
    "approve_creative_timeline",
    "TypographyPreset",
    "TYPOGRAPHY_PRESETS",
    "build_motion_graphics_ass",
    "convert_srt_to_animated_ass",
    "apply_motion_graphics",
    "render_intro_outro_card",
    "apply_lower_third",
    "apply_animated_captions",
    # Phase 11B
    "TRANSITION_MAP",
    "BeatAnalysisResult",
    "detect_music_beats",
    "apply_fade_in_out",
    "apply_speed_change",
    "apply_speed_ramp",
    "apply_dynamic_zoom",
    "transition_merge_clips",
    "create_beat_synced_edit",
    # Phase 11C
    "OverlaySuggestionItem",
    "OverlaySuggestionPlan",
    "apply_overlays",
    "suggest_verified_overlays",
    # Phase 11D & 13D
    "AudioEffectConfig",
    "AssistantTurn",
    "ClipTransformConfig",
    "EffectStackItem",
    "KeyframePoint",
    "SubtitleStyleConfig",
    "EFFECT_CATALOG",
    "evaluate_keyframes",
    "add_or_update_keyframe",
    "remove_keyframe_at",
    "move_keyframe_time",
    "build_ffmpeg_lerp_expr",
    "apply_clip_inspector_effects",
    "COLOR_PRESETS",
    "validate_lut_file",
    "import_lut",
    "resolve_grade_config",
    "build_enhancement_filter_parts",
    "enhance_video",
    "render_color_before_after_preview",
    # Phase 11E & Creative Engine
    "SfxSuggestionItem",
    "SoundDesignPlan",
    "AudioMixReport",
    "measure_loudness",
    "generate_open_source_sfx_pack",
    "suggest_sfx_placements",
    "mix_layered_audio",
    "render_creative_project",
    # Phase 12A
    "IngestedMediaAsset",
    "ProjectManifest",
    "ingest_media",
    # Phase 12B
    "AnalyzedShotSegment",
    "ClipUnderstanding",
    "FootageUnderstandingReport",
    "analyze_footage",
    # Phase 12C
    "CATEGORY_PROFILES",
    "ProductionBrief",
    "PlannedClipBeat",
    "EditingConcept",
    "CreativeDirectorPlan",
    "infer_production_brief",
    "create_creative_director_plan",
    # Phase 12D
    "build_autonomous_timeline",
    # Phase 12E
    "QCCriterionResult",
    "CreativeQCReport",
    "evaluate_creative_quality",
    "revise_timeline_from_feedback",
    # Phase 12F
    "ExportAuditReport",
    "AutonomousProductionPackage",
    "audit_rendered_video",
    "export_dual_previews",
    "check_source_supports_quality",
    "export_verified_production",
    "run_autonomous_production",
    # Phase 13E
    "AI_DIRECTOR_CATEGORIES",
    "SUPPORTED_AI_OPERATIONS",
    "AIAction",
    "AIEditProposal",
    "build_editing_context",
    "validate_ai_actions",
    "offline_interpret_instruction",
    "plan_ai_edits",
    "revise_ai_proposal",
    "apply_actions_to_project",
]
