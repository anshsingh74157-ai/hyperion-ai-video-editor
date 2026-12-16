"""
Active Studio Effects Browser Panel.

Note (UI Upgrade 4 cleanup): 7 obsolete Phase 13A stub classes
(_MonitorViewportCanvas, ProgramMonitorPanel, MediaLibraryPanel, InspectorPanel,
GeminiAssistantPanel, _TimelineTracksCanvas, TimelineWorkspacePanel) were removed
after confirming zero remaining references outside their replaced production modules.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.color_enhancement import COLOR_PRESETS
from core.motion_graphics import TYPOGRAPHY_PRESETS
from core.subtitle_styler import STYLE_PRESETS
from core.transitions_pacing import TRANSITION_MAP


class EffectsBrowserPanel(QWidget):
    """Left tabbed dock listing live Phase 11 Transitions, Typography, Subtitle & Color Presets."""

    preset_activated = Signal(str, str)  # (group_key, preset_name)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Filter transitions, LUTs, presets...")
        self.search_input.textChanged.connect(self._populate_tree)
        layout.addWidget(self.search_input)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemDoubleClicked.connect(self._on_item_activated)
        layout.addWidget(self.tree, 1)

        row = QHBoxLayout()
        hint = QLabel("Double-click preset to apply to selection or project.")
        hint.setObjectName("mutedText")
        hint.setWordWrap(True)
        self.apply_btn = QPushButton("Apply Preset")
        self.apply_btn.setObjectName("cyprusButton")
        self.apply_btn.clicked.connect(self._apply_current)
        row.addWidget(hint, 1)
        row.addWidget(self.apply_btn)
        layout.addLayout(row)
        self._populate_tree()

    def _populate_tree(self) -> None:
        query = self.search_input.text().strip().lower()
        self.tree.clear()
        catalog = {
            f"Transitions ({len(TRANSITION_MAP)})": ("transition", sorted(TRANSITION_MAP.keys())),
            f"Typography Presets ({len(TYPOGRAPHY_PRESETS)})": ("typography", sorted(TYPOGRAPHY_PRESETS.keys())),
            f"Color Grading ({len(COLOR_PRESETS)})": ("color", sorted(COLOR_PRESETS.keys())),
            f"Subtitle Styles ({len(STYLE_PRESETS)})": ("subtitle", sorted(STYLE_PRESETS.keys())),
        }
        for group_name, (gkey, entries) in catalog.items():
            matched = [e for e in entries if not query or query in e.lower()]
            if not matched and query:
                continue
            parent_item = QTreeWidgetItem([group_name])
            for name in matched:
                child = QTreeWidgetItem([name])
                child.setData(0, Qt.ItemDataRole.UserRole, (gkey, name))
                parent_item.addChild(child)
            self.tree.addTopLevelItem(parent_item)
            parent_item.setExpanded(True)

    def _on_item_activated(self, item: QTreeWidgetItem, _col: int) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(data, tuple) and len(data) == 2:
            self.preset_activated.emit(data[0], data[1])

    def _apply_current(self) -> None:
        cur = self.tree.currentItem()
        if cur is not None:
            self._on_item_activated(cur, 0)
