"""Dockable studio workspace widgets (Phase 13)."""

from .ai_assistant_panel import GeminiAssistantPanel
from .inspector_panel import BeforeAfterCompareDialog, InspectorPanel
from .media_library import MediaLibraryPanel
from .program_monitor import ProgramMonitorPanel
from .render_queue_panel import RenderQueuePanel
from .timeline_editor import TimelineEditorPanel
from .workspace_stubs import (
    EffectsBrowserPanel,
)

# Backward-compatible alias from 13A
TimelineWorkspacePanel = TimelineEditorPanel

__all__ = [
    "BeforeAfterCompareDialog",
    "EffectsBrowserPanel",
    "GeminiAssistantPanel",
    "InspectorPanel",
    "MediaLibraryPanel",
    "ProgramMonitorPanel",
    "RenderQueuePanel",
    "TimelineEditorPanel",
    "TimelineWorkspacePanel",
]
