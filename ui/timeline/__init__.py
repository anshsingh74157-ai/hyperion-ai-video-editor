"""Non-destructive NLE timeline model, frame snapping, and Undo/Redo commands (Phase 13C)."""

from .timeline_model import (
    MIN_CLIP_DURATION_SEC,
    TimelineItemRef,
    TimelineModel,
    quantize_to_frame,
)

__all__ = [
    "MIN_CLIP_DURATION_SEC",
    "TimelineItemRef",
    "TimelineModel",
    "quantize_to_frame",
]
