"""Desktop studio modal dialogs (Phase 13A)."""

from .export_dialog import ExportDialog
from .project_dialog import NewProjectDialog, ProjectPropertiesDialog
from .project_manager_dialog import ProjectManagerDialog
from .settings_dialog import SettingsDialog

__all__ = [
    "ExportDialog",
    "NewProjectDialog",
    "ProjectManagerDialog",
    "ProjectPropertiesDialog",
    "SettingsDialog",
]
