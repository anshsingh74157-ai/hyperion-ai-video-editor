"""
Main Studio Desktop Window (Phase 13A — Application Foundation).
Implements dark NLE workspace, menu bar, toolbar, 5 dockable panels, resizable layout,
project lifecycle (New/Open/Save/Close/Properties), Settings dialog, and layout persistence.
"""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
from typing import Optional
from shiboken6 import isValid as _qt_is_valid
from PySide6.QtCore import QByteArray, QSize, QTimer, Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence
from PySide6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QScrollArea,
    QTabBar,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from config.branding import PRODUCT_FULL_TITLE, PRODUCT_NAME, PRODUCT_TAGLINE, PRODUCT_VERSION, format_window_title
from config.env_check import verify_environment
from config.runtime_paths import get_ffmpeg_availability
from core.project_manager import mark_session_active, was_session_unclean
from core.visual_analyzer import check_gemini_connectivity
from ui.app_state import StudioController
from ui.dialogs import (
    ExportDialog,
    NewProjectDialog,
    ProjectManagerDialog,
    ProjectPropertiesDialog,
    SettingsDialog,
)
from ui.components import BranchedMenu, LatticeLoader, NavItem, NavSection, install_warm_tooltips
from ui.theme import PALETTE, make_studio_icon, update_badge
from ui.widgets import (
    EffectsBrowserPanel,
    GeminiAssistantPanel,
    InspectorPanel,
    MediaLibraryPanel,
    ProgramMonitorPanel,
    RenderQueuePanel,
    TimelineWorkspacePanel,
)
from ui.workers.export_workers import RenderQueueManager


def _enable_windows_dark_titlebar(win_id: int) -> None:
    """Apply native Windows 11 dark titlebar chrome via DWM best-effort (safe no-op elsewhere)."""
    if os.name != "nt":
        return
    try:
        hwnd = int(win_id)
        value = ctypes.c_int(1)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception:
        pass


class StudioMainWindow(QMainWindow):
    """Primary desktop window orchestrating workspace docks, menus, and StudioController."""

    APP_TITLE = PRODUCT_NAME

    def __init__(
        self,
        controller: Optional[StudioController] = None,
        *,
        restore_layout: bool = True,
        prompt_on_close: bool = True,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.controller = controller or StudioController(parent=self)
        self.prompt_on_close = prompt_on_close
        self._last_project_obj_id: Optional[int] = None
        self._autoplay_sequence_after_render: bool = False
        self._factory_state_bytes: Optional[bytes] = None
        self._ghost_tabbars: list[QTabBar] = []

        self.setObjectName("StudioMainWindow")
        self.setMinimumSize(1080, 680)
        self.resize(1440, 860)

        # Configure studio dock mechanics
        self.setDockNestingEnabled(True)
        self.setTabPosition(Qt.DockWidgetArea.AllDockWidgetAreas, QTabWidget.TabPosition.North)
        self.setCorner(Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.BottomDockWidgetArea)
        self.setCorner(Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.BottomDockWidgetArea)
        self.setCorner(Qt.Corner.TopLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea)
        self.setCorner(Qt.Corner.TopRightCorner, Qt.DockWidgetArea.RightDockWidgetArea)

        self._create_panels_and_docks()
        self._create_actions()
        self._create_menus()
        self._create_toolbar()
        self._create_nav_rail()
        self._create_statusbar()
        self._install_warm_tooltips()
        self._connect_signals()

        self.reset_workspace_layout(clear_persisted=False)
        if restore_layout:
            self.restore_saved_layout()

        self._refresh_recent_menu()
        self._refresh_window_title()
        self._refresh_status_pills()

        # Subtle periodic autosave check when project is dirty & has a path
        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self._on_autosave_tick)
        self._sync_autosave_timer()

        if self.prompt_on_close:
            QTimer.singleShot(300, self.check_startup_recovery)

        _enable_windows_dark_titlebar(self.winId())

    def _create_panels_and_docks(self) -> None:
        # Central Workspace: Program Monitor
        self.monitor_panel = ProgramMonitorPanel(self)
        self.setCentralWidget(self.monitor_panel)

        # Left Dock 1: Media Bin (Phase 13B)
        self.media_panel = MediaLibraryPanel(self.controller, self)
        self.dock_media = QDockWidget("Media Bin", self)
        self.dock_media.setObjectName("dock_media_library")
        self.dock_media.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
        )
        self.dock_media.setWidget(self.media_panel)

        # Left Dock 2 (Tabbed): Effects
        self.effects_panel = EffectsBrowserPanel(self)
        self.dock_effects = QDockWidget("Effects", self)
        self.dock_effects.setObjectName("dock_effects_browser")
        self.dock_effects.setFeatures(self.dock_media.features())
        self.dock_effects.setWidget(self.effects_panel)

        # Right Top Dock: Inspector
        self.inspector_panel = InspectorPanel(self)
        self.dock_inspector = QDockWidget("Inspector", self)
        self.dock_inspector.setObjectName("dock_inspector")
        self.dock_inspector.setFeatures(self.dock_media.features())
        self.dock_inspector.setWidget(self.inspector_panel)

        # Right Bottom Dock: HYPERION AI Instructor
        self.ai_panel = GeminiAssistantPanel(self)
        self.dock_ai = QDockWidget("HYPERION AI", self)
        self.dock_ai.setObjectName("dock_gemini_assistant")
        self.dock_ai.setFeatures(self.dock_media.features())
        self.dock_ai.setWidget(self.ai_panel)

        # Bottom Dock: Interactive Multitrack Timeline (Phase 13C)
        self.timeline_panel = TimelineWorkspacePanel(self.controller, self)
        self.dock_timeline = QDockWidget("Timeline", self)
        self.dock_timeline.setObjectName("dock_timeline")
        self.dock_timeline.setFeatures(self.dock_media.features())
        self.dock_timeline.setWidget(self.timeline_panel)

        # Bottom Tabbed Dock: Render Queue (Phase 13F)
        self.render_queue_manager = RenderQueueManager(
            recovery_dir=self.controller.preferences.effective_autosave_dir(),
            parent=self,
        )
        self.render_queue_panel = RenderQueuePanel(self.render_queue_manager, self)
        self.dock_render_queue = QDockWidget("Render Queue", self)
        self.dock_render_queue.setObjectName("dock_render_queue")
        self.dock_render_queue.setFeatures(self.dock_media.features())
        self.dock_render_queue.setWidget(self.render_queue_panel)

        # Canonical 5 NLE docks preserved for layout compatibility
        self.all_docks = [
            self.dock_media,
            self.dock_effects,
            self.dock_inspector,
            self.dock_ai,
            self.dock_timeline,
        ]

    def reset_workspace_layout(self, *, clear_persisted: bool = True) -> None:
        """Restore the canonical multi-panel dark NLE studio arrangement without leaking tab bars."""
        self.setUpdatesEnabled(False)
        try:
            if self._factory_state_bytes is not None:
                self.restoreState(QByteArray(self._factory_state_bytes))
                for dock in (*self.all_docks, self.dock_render_queue):
                    dock.setFloating(False)
                    dock.show()
                self.dock_media.raise_()
                self.dock_timeline.raise_()
            else:
                tl_h = 285 if self.height() >= 860 else 210
                left_w = 262 if self.width() >= 1450 else 242
                right_w = 330 if self.width() >= 1450 else 306

                self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.dock_media)
                self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.dock_effects)
                self.resizeDocks([self.dock_media], [left_w], Qt.Orientation.Horizontal)
                self.tabifyDockWidget(self.dock_media, self.dock_effects)
                self.dock_media.raise_()

                self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_inspector)
                self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_ai)
                self.splitDockWidget(self.dock_inspector, self.dock_ai, Qt.Orientation.Vertical)
                self.resizeDocks([self.dock_inspector], [right_w], Qt.Orientation.Horizontal)
                self.resizeDocks([self.dock_inspector, self.dock_ai], [160, 290], Qt.Orientation.Vertical)

                self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.dock_timeline)
                self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.dock_render_queue)
                self.resizeDocks([self.dock_timeline], [tl_h], Qt.Orientation.Vertical)
                self.tabifyDockWidget(self.dock_timeline, self.dock_render_queue)
                self.dock_timeline.raise_()
                self._factory_state_bytes = bytes(self.saveState().data())

            # Prevent dock tab labels like "Render Queue" from eliding prematurely
            for tb in self.findChildren(QTabBar):
                if tb.parent() is self:
                    tb.setElideMode(Qt.TextElideMode.ElideNone)
                    tb.setExpanding(False)
        finally:
            self.setUpdatesEnabled(True)

        QTimer.singleShot(0, self._prune_ghost_tabbars)
        if clear_persisted:
            self.controller.clear_window_layout()
            self.statusBar().showMessage("Workspace layout reset to factory studio defaults.", 4000)

    def _prune_ghost_tabbars(self) -> None:
        """Scan QTabBars once and hide orphaned duplicates created by Qt 6.12 multi-area tabify."""
        if not self.isVisible():
            return
        groups: dict[tuple[str, ...], list[QTabBar]] = {}
        for tb in self.findChildren(QTabBar):
            if tb.parent() is not self:
                continue
            cnt = tb.count()
            if cnt <= 0:
                continue
            key = tuple(tb.tabText(i) for i in range(cnt))
            groups.setdefault(key, []).append(tb)
        ghosts: list[QTabBar] = []
        for bars in groups.values():
            if len(bars) <= 1:
                continue
            live = next(
                (b for b in reversed(bars) if self.childAt(b.geometry().center()) is b),
                bars[-1],
            )
            for b in bars:
                if b is not live:
                    b.hide()
                    ghosts.append(b)
        self._ghost_tabbars = ghosts

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._prune_ghost_tabbars)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # O(1) hide on cached live ghost QTabBars — guards against Qt dock bar recreation
        if self._ghost_tabbars:
            alive: list[QTabBar] = []
            for b in self._ghost_tabbars:
                if _qt_is_valid(b):
                    if b.isVisible():
                        b.hide()
                    alive.append(b)
            self._ghost_tabbars = alive

    def save_layout(self) -> None:
        """Persist current window geometry and QDockWidget layout to studio state."""
        geom_bytes = bytes(self.saveGeometry().data())
        state_bytes = bytes(self.saveState().data())
        self.controller.save_window_layout(geom_bytes, state_bytes)

    def restore_saved_layout(self) -> bool:
        """Restore persisted QMainWindow geometry and dock layout if available."""
        geom_bytes, state_bytes = self.controller.load_window_layout_bytes()
        restored = False
        if geom_bytes:
            self.restoreGeometry(QByteArray(geom_bytes))
            restored = True
        if state_bytes:
            self.restoreState(QByteArray(state_bytes))
            restored = True
        return restored

    def _create_actions(self) -> None:
        self.act_new = QAction(make_studio_icon("new"), "New Project...", self)
        self.act_new.setIconText("New")
        self.act_new.setShortcut(QKeySequence.StandardKey.New)
        self.act_new.triggered.connect(self.action_new_project)

        self.act_open = QAction(make_studio_icon("open"), "Open Project...", self)
        self.act_open.setIconText("Open")
        self.act_open.setShortcut(QKeySequence.StandardKey.Open)
        self.act_open.triggered.connect(self.action_open_project)

        self.act_save = QAction(make_studio_icon("save"), "Save Project", self)
        self.act_save.setIconText("Save")
        self.act_save.setShortcut(QKeySequence.StandardKey.Save)
        self.act_save.triggered.connect(self.action_save_project)

        self.act_save_as = QAction("Save Project As...", self)
        self.act_save_as.setShortcut(QKeySequence("Ctrl+Shift+S"))
        self.act_save_as.triggered.connect(self.action_save_project_as)

        self.act_close_project = QAction("Close Project", self)
        self.act_close_project.triggered.connect(self.action_close_project)

        self.act_import_media = QAction(make_studio_icon("film"), "Import Media...", self)
        self.act_import_media.setIconText("Import")
        self.act_import_media.setShortcut(QKeySequence("Ctrl+I"))
        self.act_import_media.triggered.connect(self.action_import_media)
        self.act_import_stub = self.act_import_media  # Backward-compatible alias

        self.act_export = QAction(make_studio_icon("export"), "Export Video...", self)
        self.act_export.setIconText("Export")
        self.act_export.setShortcut(QKeySequence("Ctrl+E"))
        self.act_export.triggered.connect(self.action_export_video)
        self.act_export_stub = self.act_export

        self.act_start_queue = QAction("Start Render Queue", self)
        self.act_start_queue.triggered.connect(self.render_queue_manager.start)

        self.act_pause_queue = QAction("Pause Render Queue", self)
        self.act_pause_queue.triggered.connect(self.render_queue_manager.pause)

        self.act_show_queue = QAction("Show Render Queue", self)
        self.act_show_queue.triggered.connect(self.action_show_render_queue)

        self.act_project_manager = QAction("Project Manager...", self)
        self.act_project_manager.triggered.connect(lambda: self.action_open_project_manager(0))

        self.act_relink_media = QAction("Relink Missing Media...", self)
        self.act_relink_media.triggered.connect(lambda: self.action_open_project_manager(1))

        self.act_recovery = QAction("Recovery & Autosave Snapshots...", self)
        self.act_recovery.triggered.connect(lambda: self.action_open_project_manager(2))

        self.act_package_project = QAction("Package Project for Portability...", self)
        self.act_package_project.triggered.connect(lambda: self.action_open_project_manager(3))

        self.act_settings = QAction(make_studio_icon("settings"), "Settings...", self)
        self.act_settings.setIconText("Settings")
        self.act_settings.setShortcut(QKeySequence("Ctrl+,"))
        self.act_settings.triggered.connect(self.action_open_settings)

        self.act_exit = QAction("Exit", self)
        self.act_exit.setShortcut(QKeySequence("Ctrl+Q"))
        self.act_exit.triggered.connect(self.close)

        self.act_undo = QAction("Undo", self)
        self.act_undo.setShortcut(QKeySequence.StandardKey.Undo)
        self.act_undo.setEnabled(False)
        self.act_undo.triggered.connect(self.timeline_panel.model.undo_stack.undo)

        self.act_redo = QAction("Redo", self)
        self.act_redo.setShortcut(QKeySequence("Ctrl+Shift+Z"))
        self.act_redo.setEnabled(False)
        self.act_redo.triggered.connect(self.timeline_panel.model.undo_stack.redo)

        self.act_properties = QAction(make_studio_icon("properties"), "Project Properties...", self)
        self.act_properties.setIconText("Properties")
        self.act_properties.triggered.connect(self.action_project_properties)

        self.act_reset_layout = QAction(make_studio_icon("layout"), "Reset Layout", self)
        self.act_reset_layout.setIconText("Layout")
        self.act_reset_layout.triggered.connect(lambda: self.reset_workspace_layout(clear_persisted=True))

        self.act_toggle_nav = QAction(make_studio_icon("sidebar"), "Navigation", self)
        self.act_toggle_nav.setIconText("Nav")
        self.act_toggle_nav.setCheckable(True)
        self.act_toggle_nav.setChecked(True)
        self.act_toggle_nav.toggled.connect(self._toggle_nav_rail)

        self.act_save_layout = QAction("Save Current Layout", self)
        self.act_save_layout.triggered.connect(self._on_save_layout_clicked)

        self.act_ai_policy = QAction(make_studio_icon("ai"), "Gemini Safety Policy...", self)
        self.act_ai_policy.setIconText("AI Policy")
        self.act_ai_policy.triggered.connect(self.action_show_ai_policy)

        self.act_diagnostics = QAction("System & Hardware Diagnostics...", self)
        self.act_diagnostics.triggered.connect(self.action_show_diagnostics)

        self.act_about = QAction(f"About {PRODUCT_NAME}", self)
        self.act_about.triggered.connect(self.action_show_about)

    def _create_menus(self) -> None:
        mb = self.menuBar()

        # File
        file_menu = mb.addMenu("&File")
        file_menu.addAction(self.act_new)
        file_menu.addAction(self.act_open)
        self.recent_menu = QMenu("Open Recent", self)
        file_menu.addMenu(self.recent_menu)
        file_menu.addAction(self.act_project_manager)
        file_menu.addSeparator()
        file_menu.addAction(self.act_save)
        file_menu.addAction(self.act_save_as)
        file_menu.addAction(self.act_close_project)
        file_menu.addSeparator()
        file_menu.addAction(self.act_import_stub)
        file_menu.addAction(self.act_relink_media)
        file_menu.addAction(self.act_recovery)
        file_menu.addAction(self.act_package_project)
        file_menu.addSeparator()
        file_menu.addAction(self.act_export)
        file_menu.addSeparator()
        file_menu.addAction(self.act_settings)
        file_menu.addSeparator()
        file_menu.addAction(self.act_exit)

        # Edit
        edit_menu = mb.addMenu("&Edit")
        edit_menu.addAction(self.act_undo)
        edit_menu.addAction(self.act_redo)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_properties)

        # View
        view_menu = mb.addMenu("&View")
        panels_menu = view_menu.addMenu("Panels")
        for dock in [*self.all_docks, self.dock_render_queue]:
            panels_menu.addAction(dock.toggleViewAction())
        view_menu.addSeparator()
        view_menu.addAction(self.act_toggle_nav)
        view_menu.addAction(self.act_save_layout)
        view_menu.addAction(self.act_reset_layout)

        # Export
        export_menu = mb.addMenu("&Export")
        export_menu.addAction(self.act_export)
        export_menu.addSeparator()
        export_menu.addAction(self.act_start_queue)
        export_menu.addAction(self.act_pause_queue)
        export_menu.addAction(self.act_show_queue)
        export_menu.addSeparator()
        export_menu.addAction(self.act_package_project)

        # AI
        ai_menu = mb.addMenu("&AI")
        ai_menu.addAction(self.act_ai_policy)

        # Help
        help_menu = mb.addMenu("&Help")
        help_menu.addAction(self.act_diagnostics)
        help_menu.addSeparator()
        help_menu.addAction(self.act_about)

    def _create_toolbar(self) -> None:
        self.main_toolbar = QToolBar("Main Studio Toolbar", self)
        self.main_toolbar.setObjectName("main_toolbar")
        self.main_toolbar.setMovable(False)
        self.main_toolbar.setIconSize(QSize(16, 16))
        self.main_toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.main_toolbar)

        self.main_toolbar.addAction(self.act_toggle_nav)
        self.main_toolbar.addSeparator()
        self.main_toolbar.addAction(self.act_new)
        self.main_toolbar.addAction(self.act_open)
        self.main_toolbar.addAction(self.act_import_media)
        self.main_toolbar.addAction(self.act_save)
        self.main_toolbar.addAction(self.act_export)
        self.main_toolbar.addSeparator()
        self.main_toolbar.addAction(self.act_properties)
        self.main_toolbar.addAction(self.act_reset_layout)
        self.main_toolbar.addSeparator()
        self.main_toolbar.addAction(self.act_ai_policy)
        self.main_toolbar.addAction(self.act_settings)

        # Promote Export as the single unmistakable Coral Orange CTA in the toolbar
        exp_btn = self.main_toolbar.widgetForAction(self.act_export)
        if exp_btn is not None:
            exp_btn.setObjectName("exportToolbarBtn")
            self.act_export.setIcon(make_studio_icon("export", color=PALETTE["text_on_coral"], size=16))

    def _create_nav_rail(self) -> None:
        self.nav_toolbar = QToolBar("Navigation Rail", self)
        self.nav_toolbar.setObjectName("nav_rail_toolbar")
        self.nav_toolbar.setMovable(False)
        self.nav_toolbar.setFloatable(False)
        self.nav_toolbar.setAllowedAreas(Qt.ToolBarArea.LeftToolBarArea)
        nav_lay = self.nav_toolbar.layout()
        if nav_lay is not None:
            nav_lay.setContentsMargins(0, 0, 0, 0)
            nav_lay.setSpacing(0)

        rail = QFrame()
        rail.setObjectName("navRail")
        rail.setFixedWidth(154)
        rl = QVBoxLayout(rail)
        rl.setContentsMargins(5, 7, 5, 7)
        rl.setSpacing(7)

        # Compact studio brand badge — HYPERION wordmark
        brand = QFrame()
        brand.setObjectName("brandBadge")
        bl = QHBoxLayout(brand)
        bl.setContentsMargins(8, 6, 8, 6)
        bl.setSpacing(6)
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {PALETTE['accent']}; font-size: 9pt; background: transparent;")
        brand_lbl = QLabel(PRODUCT_NAME)
        brand_lbl.setStyleSheet(
            f"color: {PALETTE['text_primary']}; font-size: 8.6pt; font-weight: 800; "
            f"letter-spacing: 1.4px; background: transparent;"
        )
        ver_lbl = QLabel("AI")
        ver_lbl.setObjectName("badgeCoral")
        bl.addWidget(dot)
        bl.addWidget(brand_lbl, 1)
        bl.addWidget(ver_lbl)
        rl.addWidget(brand)

        sections = [
            NavSection(
                label="Workspace",
                children=[
                    NavItem("media", "Media Bin", icon="film"),
                    NavItem("effects", "Effects", icon="effects"),
                    NavItem("timeline", "Timeline", icon="timeline"),
                    NavItem("queue", "Render Queue", icon="queue"),
                ],
            ),
            NavSection(
                label="Edit & Grade",
                children=[
                    NavItem("transform", "Transform", icon="properties"),
                    NavItem("color", "Color Grade", icon="color"),
                    NavItem("audio", "Audio Mix", icon="audio"),
                    NavItem("text", "Subtitles", icon="text"),
                    NavItem("keyframes", "Keyframes", icon="keyframe"),
                ],
            ),
            NavSection(
                label="AI & Output",
                children=[
                    NavItem("ai", "AI Director", icon="ai"),
                    NavItem("export", "Export Video", icon="export", shortcut="Ctrl+E"),
                    NavItem("projects", "Projects", icon="folder"),
                    NavItem("settings", "Settings", icon="settings", shortcut="Ctrl+,"),
                ],
            ),
        ]
        self.nav_menu = BranchedMenu(
            sections,
            default_open=[0, 2],
            default_active="media",
            row_height=27,
            head_height=28,
            indent=30,
            trunk=15,
            radius=7.0,
        )
        self.nav_menu.item_selected.connect(self._on_nav_item_selected)

        nav_scroll = QScrollArea()
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
        nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        nav_scroll.setWidget(self.nav_menu)
        rl.addWidget(nav_scroll, 1)

        footer = QLabel("Non-Destructive Engine")
        footer.setObjectName("mutedText")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rl.addWidget(footer)

        self.nav_toolbar.addWidget(rail)
        self.addToolBar(Qt.ToolBarArea.LeftToolBarArea, self.nav_toolbar)

    def _toggle_nav_rail(self, checked: bool) -> None:
        self.nav_toolbar.setVisible(bool(checked))

    def _on_nav_item_selected(self, value: str, _label: str) -> None:
        tab_map = {
            "transform": 0,
            "color": 1,
            "audio": 3,
            "text": 4,
            "keyframes": 5,
        }
        if value == "media":
            self.dock_media.show()
            self.dock_media.raise_()
        elif value == "effects":
            self.dock_effects.show()
            self.dock_effects.raise_()
        elif value == "timeline":
            self.dock_timeline.show()
            self.dock_timeline.raise_()
        elif value == "queue":
            self.action_show_render_queue()
        elif value in tab_map:
            self.dock_inspector.show()
            self.dock_inspector.raise_()
            self.inspector_panel.tabs.setCurrentIndex(tab_map[value])
        elif value == "ai":
            self.dock_ai.show()
            self.dock_ai.raise_()
            if self.dock_ai.height() < 310 and self.dock_inspector.isVisible():
                self.resizeDocks([self.dock_inspector, self.dock_ai], [140, 325], Qt.Orientation.Vertical)
            self.ai_panel.refresh_safety_status()
            if self.controller.active_project is not None:
                self.ai_panel.prompt_input.setFocus()
            else:
                self.statusBar().showMessage("AI Director opened — open or create a project to request suggestions.", 5000)
        elif value == "export":
            self.action_export_video()
        elif value == "projects":
            self.action_open_project_manager(0)
        elif value == "settings":
            self.action_open_settings()

    def _install_warm_tooltips(self) -> None:
        self.tooltip_manager = install_warm_tooltips()
        self.tooltip_manager.register_toolbar(self.main_toolbar, side="bottom")
        # Real registered shortcuts ONLY (verified in timeline_editor.py & main_window.py)
        tp = self.timeline_panel
        self.tooltip_manager.register(tp.undo_btn, "Undo", shortcut="Ctrl+Z", side="top")
        self.tooltip_manager.register(tp.redo_btn, "Redo", shortcut="Ctrl+Shift+Z", side="top")
        self.tooltip_manager.register(tp.split_btn, "Split Clip at Playhead", shortcut="S", side="top")
        self.tooltip_manager.register(tp.dup_btn, "Duplicate Selected", shortcut="Ctrl+D", side="top")
        self.tooltip_manager.register(tp.del_btn, "Delete Selected", shortcut="Del", side="top")
        self.tooltip_manager.register(tp.ripple_btn, "Ripple Delete", shortcut="Shift+Del", side="top")
        self.tooltip_manager.register(tp.marker_btn, "Add Snap Marker", shortcut="M", side="top")
        self.tooltip_manager.register(tp.snap_btn, "Magnetic Snapping", side="top")
        self.tooltip_manager.register(tp.fit_btn, "Fit Sequence", side="top")
        self.tooltip_manager.register(tp.zoom_out_btn, "Zoom Out Timeline", side="top")
        self.tooltip_manager.register(tp.zoom_in_btn, "Zoom In Timeline", side="top")
        self.tooltip_manager.register(tp.preview_seq_btn, "Render Sequence Preview", side="top")

        mp = self.monitor_panel
        self.tooltip_manager.register(mp.start_btn, "Jump to Start", side="top")
        self.tooltip_manager.register(mp.step_back_btn, "Step Back 1 Frame", side="top")
        self.tooltip_manager.register(mp.play_btn, "Play / Pause", side="top")
        self.tooltip_manager.register(mp.stop_btn, "Stop Playback", side="top")
        self.tooltip_manager.register(mp.step_fwd_btn, "Step Forward 1 Frame", side="top")
        self.tooltip_manager.register(mp.end_btn, "Jump to End", side="top")
        self.tooltip_manager.register(mp.mute_btn, "Mute / Unmute", side="top")
        self.tooltip_manager.register(mp.fullscreen_btn, "Fullscreen Preview", shortcut="F11", side="bottom")
        self.tooltip_manager.register(mp.guides_btn, "Safe-Area Guides", side="bottom")

    def _create_statusbar(self) -> None:
        sb = self.statusBar()
        self.status_loader = LatticeLoader(
            pattern="orbit",
            grid=3,
            cell_size=3,
            gap=1,
            hide_when_idle=True,
            show_timer=True,
        )
        self.status_canvas_pill = QLabel("No Project")
        self.status_canvas_pill.setObjectName("badgeInfo")
        self.status_hw_pill = QLabel("HW Check")
        self.status_hw_pill.setObjectName("badgeSuccess")
        self.status_ai_pill = QLabel("AI: OFFLINE SAFE")
        self.status_ai_pill.setObjectName("badgeWarning")

        sb.addPermanentWidget(self.status_loader)
        sb.addPermanentWidget(self.status_canvas_pill)
        sb.addPermanentWidget(self.status_hw_pill)
        sb.addPermanentWidget(self.status_ai_pill)
        sb.showMessage(f"{PRODUCT_FULL_TITLE} ready.", 5000)

    def _connect_signals(self) -> None:
        self.controller.project_changed.connect(self._on_project_changed)
        self.controller.asset_updated.connect(self._on_asset_updated)
        self.controller.import_error.connect(
            lambda fn, err: self.statusBar().showMessage(f"Media notice ({fn}): {err}", 6000)
        )
        self.controller.dirty_changed.connect(lambda _d: self._refresh_window_title())
        self.controller.preferences_changed.connect(self._on_preferences_changed)
        self.controller.recent_projects_changed.connect(lambda _r: self._refresh_recent_menu())
        self.controller.status_message_changed.connect(lambda msg: self.statusBar().showMessage(msg, 5000))

        self.media_panel.import_files_requested.connect(self.action_import_media)
        self.media_panel.asset_selected.connect(self._on_media_asset_selected)
        self.media_panel.asset_activated.connect(self._on_media_asset_activated)
        self.monitor_panel.proxy_preference_toggled.connect(self._on_proxy_preference_toggled)

        self.monitor_panel.new_project_requested.connect(self.action_new_project)
        self.monitor_panel.open_project_requested.connect(self.action_open_project)
        self.monitor_panel.playhead_scrubbed.connect(self._on_monitor_scrubbed)
        self.monitor_panel.sequence_render_requested.connect(self._on_sequence_render_requested)
        self.inspector_panel.bind_timeline(self.timeline_panel.model, self.timeline_panel.workers)
        self.inspector_panel.edit_properties_requested.connect(self.action_project_properties)
        self.inspector_panel.preview_refresh_requested.connect(self._on_inspector_preview_requested)
        self.inspector_panel.heavy_processing_changed.connect(self._on_heavy_fx_changed)
        self.effects_panel.preset_activated.connect(self._on_effect_browser_preset_activated)
        self.ai_panel.bind_timeline(self.timeline_panel.model)
        self.ai_panel.proposal_preview_ready.connect(self._on_ai_proposal_preview_ready)
        self.ai_panel.proposal_applied.connect(lambda _txt: self._on_inspector_preview_requested())
        self.ai_panel.status_notice.connect(lambda msg: self.statusBar().showMessage(msg, 5000))

        self.timeline_panel.playhead_moved_by_user.connect(self._on_timeline_playhead_moved)
        self.timeline_panel.item_selected_for_inspector.connect(self.inspector_panel.show_timeline_item)
        self.timeline_panel.sequence_preview_ready.connect(self._on_sequence_preview_ready)
        self.timeline_panel.sequence_preview_failed.connect(self._on_sequence_preview_failed)
        self.controller.task_manager.active_count_changed.connect(self._on_bg_tasks_changed)
        self.timeline_panel.model.undo_stack.canUndoChanged.connect(self.act_undo.setEnabled)
        self.timeline_panel.model.undo_stack.canRedoChanged.connect(self.act_redo.setEnabled)
        self.timeline_panel.model.undo_stack.undoTextChanged.connect(self._on_undo_text_changed)
        self.timeline_panel.model.undo_stack.redoTextChanged.connect(self._on_redo_text_changed)

        # Render Queue signals (Phase 13F)
        self.render_queue_panel.play_export_requested.connect(self._on_play_export_requested)
        self.render_queue_manager.job_finished.connect(self._on_queue_job_finished)
        self.render_queue_manager.job_failed.connect(self._on_queue_job_failed)

    def _on_undo_text_changed(self, txt: str) -> None:
        self.act_undo.setText(f"Undo {txt}" if txt else "Undo")

    def _on_redo_text_changed(self, txt: str) -> None:
        self.act_redo.setText(f"Redo {txt}" if txt else "Redo")

    def _on_timeline_playhead_moved(self, sec: float) -> None:
        self.monitor_panel.preview_sequence_scrub(self.timeline_panel.model, sec)

    def _on_monitor_scrubbed(self, sec: float) -> None:
        if self.monitor_panel._playback_mode == "sequence":
            fps = max(1.0, self.timeline_panel.model.fps())
            if abs(sec - self.timeline_panel.model.playhead_sec) > (0.5 / fps):
                self.timeline_panel.set_playhead(sec)

    def _on_sequence_render_requested(self) -> None:
        self._autoplay_sequence_after_render = True
        self.timeline_panel.request_sequence_preview()

    def _on_inspector_preview_requested(self) -> None:
        if self.timeline_panel.model.project and self.timeline_panel.model.project.clips:
            self._autoplay_sequence_after_render = False
            self.timeline_panel.request_sequence_preview()

    def _on_ai_proposal_preview_ready(self, video_path_str: str, seek_sec: float) -> None:
        dur = self.timeline_panel.model.sequence_duration()
        self.monitor_panel.load_sequence_preview(
            Path(video_path_str),
            timeline_duration_sec=dur,
            autoplay=False,
            seek_to_ms=int(round(max(0.0, seek_sec) * 1000)),
        )

    def _on_effect_browser_preset_activated(self, group_key: str, preset_name: str) -> None:
        model = self.timeline_panel.model
        if model.project is None:
            return
        applied = False
        if group_key == "color":
            applied = model.apply_color_preset_to_target(preset_name)
        elif group_key == "subtitle":
            applied = model.mutate_project_properties(
                f"Subtitle Style: {preset_name}",
                lambda p: setattr(p.subtitle_style, "preset", preset_name),
            )
        elif group_key == "typography":
            mg_keys = [i for k, i in model.selected_keys if k == "graphic"]
            if mg_keys:
                applied = model.mutate_item_properties(
                    "graphic", mg_keys[0], f"Typography Preset: {preset_name}",
                    lambda o: setattr(o, "preset", preset_name),
                )
        elif group_key == "transition":
            clip_keys = [i for k, i in model.selected_keys if k == "clip"]
            if clip_keys and model.project:
                idx = next((i for i, c in enumerate(model.project.clips) if c.id == clip_keys[0]), -1)
                if 0 <= idx < len(model.project.clips) - 1:
                    applied = model.set_transition(idx, preset_name, 0.45)

        if applied:
            self.statusBar().showMessage(f"Applied {group_key} preset: {preset_name}", 3500)
            self._on_inspector_preview_requested()

    def _on_heavy_fx_changed(self, busy: bool, msg: str) -> None:
        if busy:
            self.status_loader.start("FX Preview")
            self.statusBar().showMessage(msg, 4000)
        else:
            self.status_loader.finish("FX Ready")
            self.statusBar().showMessage("Effect preview ready.", 4000)

    def _on_sequence_preview_failed(self, _err: str) -> None:
        self.inspector_panel.set_heavy_processing_done()
        self.status_loader.fail("Preview Err")

    def _on_bg_tasks_changed(self, count: int) -> None:
        if count > 0:
            self.status_loader.start("Processing")
        elif self.status_loader.status() == "working":
            self.status_loader.reset()

    def _on_sequence_preview_ready(self, video_path_str: str, _tl_hash: str) -> None:
        self.inspector_panel.set_heavy_processing_done()
        self.status_loader.finish("Preview")
        dur = self.timeline_panel.model.sequence_duration()
        auto = self._autoplay_sequence_after_render
        self._autoplay_sequence_after_render = False
        self.monitor_panel.load_sequence_preview(
            Path(video_path_str),
            timeline_duration_sec=dur,
            autoplay=auto,
            seek_to_ms=int(round(self.timeline_panel.model.playhead_sec * 1000)),
        )

    def _on_media_asset_selected(self, asset) -> None:
        self.inspector_panel.show_asset_metadata(asset)
        if asset is not None and not self.monitor_panel.player.isPlaying():
            self.monitor_panel.load_asset(asset, autoplay=False)

    def _on_media_asset_activated(self, asset) -> None:
        self.inspector_panel.show_asset_metadata(asset)
        self.monitor_panel.load_asset(asset, autoplay=True)

    def _on_proxy_preference_toggled(self, asset_id: int, prefer_proxy: bool) -> None:
        self.controller.set_asset_prefer_proxy(asset_id, prefer_proxy)

    def _on_asset_updated(self, asset_id: int) -> None:
        asset = self.controller.get_asset_by_id(asset_id)
        if asset is not None:
            self.inspector_panel.refresh_if_matching(asset)
            self.monitor_panel.refresh_active_asset_if_matching(asset)

    def action_import_media(self) -> int:
        avail = get_ffmpeg_availability()
        if not avail["both_available"]:
            self.statusBar().showMessage(avail["message"], 9000)
            if self.prompt_on_close:
                ans = QMessageBox.warning(
                    self,
                    "External FFmpeg Required",
                    f"{avail['message']}\n\nOpen Studio Settings now to locate ffmpeg.exe?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                )
                if ans == QMessageBox.StandardButton.Yes:
                    self.action_open_settings()
                    avail = get_ffmpeg_availability()
            if not avail["both_available"]:
                return 0
        start_dir = str(self.controller.engine_settings.input_dir)
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Import Video, Audio & Image Assets",
            start_dir,
            "Media Files (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.ts *.wav *.mp3 *.aac *.m4a *.flac *.ogg *.jpg *.jpeg *.png *.webp *.bmp);;All Files (*.*)",
        )
        if not files:
            return 0
        paths = [Path(f) for f in files]
        folder = self.media_panel.selected_folder()
        target_folder = None if folder in ("All Media", "Root") else folder
        self.controller.import_media_paths(paths, target_folder=target_folder)
        return len(paths)

    def _on_project_changed(self, project) -> None:
        proj_obj_id = id(project) if project is not None else None
        if proj_obj_id != self._last_project_obj_id:
            self._last_project_obj_id = proj_obj_id
            self.monitor_panel.load_asset(None)
            self.inspector_panel.show_asset_metadata(None)

        self.monitor_panel.update_project(project)
        self.media_panel.update_project(project)
        self.inspector_panel.update_project(project)
        self.ai_panel.update_project(project)
        self.timeline_panel.update_project(project)

        has_proj = project is not None
        self.act_save.setEnabled(has_proj)
        self.act_save_as.setEnabled(has_proj)
        self.act_close_project.setEnabled(has_proj)
        self.act_properties.setEnabled(has_proj)
        self.act_export.setEnabled(has_proj)
        self.act_package_project.setEnabled(has_proj)
        self._refresh_window_title()
        self._refresh_status_pills()

        if project is not None and self.prompt_on_close:
            missing = self.controller.get_missing_media()
            if missing:
                self.statusBar().showMessage(
                    f"Warning: {len(missing)} missing media asset(s) detected — use File -> Relink Missing Media",
                    7000,
                )

    def _on_preferences_changed(self, _prefs) -> None:
        self._sync_autosave_timer()
        self.render_queue_manager.set_recovery_dir(self.controller.preferences.effective_autosave_dir())
        self.ai_panel.refresh_safety_status()
        self._refresh_status_pills()

    def _sync_autosave_timer(self) -> None:
        interval_ms = max(15, int(self.controller.preferences.autosave_interval_sec)) * 1000
        self.autosave_timer.start(interval_ms)

    def _on_autosave_tick(self) -> None:
        if self.controller.active_project and self.controller.dirty:
            self.controller.create_autosave_snapshot()
            if self.controller.active_project_path:
                self.controller.save_project()
            self.statusBar().showMessage("Autosaved recovery snapshot for active project.", 3000)

    def _refresh_window_title(self) -> None:
        proj = self.controller.active_project
        if proj is None:
            self.setWindowTitle(format_window_title(None))
            return
        self.setWindowTitle(
            format_window_title(
                proj.project_name,
                dirty=self.controller.dirty,
                aspect_ratio=proj.aspect_ratio,
                quality=proj.quality,
            )
        )

    def _refresh_status_pills(self) -> None:
        proj = self.controller.active_project
        if proj is None:
            self.status_canvas_pill.setText("No Active Project")
        else:
            w, h = self.controller.engine_settings.resolve_canvas_dimensions(proj.aspect_ratio, proj.quality)
            self.status_canvas_pill.setText(f"{w}x{h} @ {proj.fps:.0f}fps • {proj.approval_status}")

        avail = get_ffmpeg_availability()
        if not avail["both_available"]:
            update_badge(self.status_hw_pill, "FFmpeg Missing (Configure Settings)", "warning")
            self.status_hw_pill.setToolTip(avail["message"])
            self.statusBar().showMessage(avail["message"], 10000)
        else:
            self.status_hw_pill.setToolTip(avail["message"])
            nvenc = self.controller.engine_settings.is_nvenc_available()
            update_badge(self.status_hw_pill, "RTX NVENC Ready" if nvenc else "CPU Encoder", "success" if nvenc else "warning")

        cfg = self.controller.engine_settings
        gem = check_gemini_connectivity(probe_live=False, allow_api=cfg.gemini_allow_api)
        if gem["api_allowed"] and gem["key_configured"]:
            update_badge(self.status_ai_pill, f"Gemini Opt-In ({gem['daily_calls_used']}/{cfg.gemini_daily_call_limit})", "success")
        else:
            update_badge(self.status_ai_pill, f"AI Offline Safe ({gem['daily_calls_used']}/{cfg.gemini_daily_call_limit})", "warning")

    def _refresh_recent_menu(self) -> None:
        self.recent_menu.clear()
        recents = self.controller.preferences.recent_projects
        if not recents:
            empty = self.recent_menu.addAction("(No recent projects)")
            empty.setEnabled(False)
            return
        for raw_path in recents:
            p = Path(raw_path)
            act = self.recent_menu.addAction(f"{p.name} — {p.parent}")
            act.triggered.connect(lambda checked=False, path=p: self._open_specific_project(path))

    def _open_specific_project(self, path: Path) -> None:
        try:
            self.controller.open_project(path)
        except Exception as exc:
            QMessageBox.warning(self, "Could Not Open Project", str(exc))

    def _on_save_layout_clicked(self) -> None:
        self.save_layout()
        self.statusBar().showMessage("Workspace dock layout saved.", 4000)

    def _show_roadmap_notice(self, feature: str, subphase: str) -> None:
        QMessageBox.information(
            self,
            f"{feature} ({subphase})",
            f"The desktop window & dockable shell is active (Subphase 13A).\n\n"
            f"'{feature}' integrates into this panel in {subphase}.",
        )

    # ---- User Actions ----
    def action_new_project(self) -> Optional[Path]:
        dlg = NewProjectDialog(
            default_aspect_ratio=self.controller.preferences.default_aspect_ratio,
            default_quality=self.controller.preferences.default_quality,
            parent=self,
        )
        if dlg.exec() != NewProjectDialog.DialogCode.Accepted:
            return None
        vals = dlg.values()
        proj = self.controller.new_project(**vals)
        return proj.timeline_path

    def action_open_project(self) -> Optional[Path]:
        start_dir = str(self.controller.engine_settings.projects_dir)
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Open CreativeProject Timeline JSON",
            start_dir,
            "CreativeProject Timelines (*.json);;All Files (*.*)",
        )
        if not selected:
            return None
        try:
            proj = self.controller.open_project(Path(selected))
            return proj.timeline_path
        except Exception as exc:
            QMessageBox.critical(self, "Invalid Timeline File", f"Failed to open project:\n{exc}")
            return None

    def action_save_project(self) -> Optional[Path]:
        if self.controller.active_project is None:
            return None
        try:
            return self.controller.save_project()
        except Exception as exc:
            QMessageBox.critical(self, "Save Failed", str(exc))
            return None

    def action_save_project_as(self) -> Optional[Path]:
        if self.controller.active_project is None:
            return None
        start_dir = str(self.controller.engine_settings.projects_dir)
        selected, _ = QFileDialog.getSaveFileName(
            self,
            "Save CreativeProject Timeline As",
            start_dir,
            "CreativeProject Timelines (*.json)",
        )
        if not selected:
            return None
        try:
            return self.controller.save_project(Path(selected))
        except Exception as exc:
            QMessageBox.critical(self, "Save As Failed", str(exc))
            return None

    def action_close_project(self) -> None:
        if self.controller.dirty and self.prompt_on_close:
            ans = QMessageBox.question(
                self,
                "Unsaved Changes",
                "Save changes to active project before closing?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
            )
            if ans == QMessageBox.StandardButton.Cancel:
                return
            if ans == QMessageBox.StandardButton.Yes:
                self.action_save_project()
        self.controller.close_project()

    def _on_play_export_requested(self, file_path: str) -> None:
        self.monitor_panel.load_exported_video(Path(file_path), autoplay=True)
        self.statusBar().showMessage(f"Playing completed export: {Path(file_path).name}", 4000)

    def _on_queue_job_finished(self, _job_id: str, audit) -> None:
        msg = (
            f"Export completed & QC verified: {audit.file_path.name} "
            f"({audit.resolution_str}, sync {audit.av_sync_diff_sec:.3f}s)"
        )
        self.statusBar().showMessage(msg, 7000)
        if self.prompt_on_close:
            ans = QMessageBox.information(
                self,
                "Export Complete",
                f"{msg}\n\nOutput saved at:\n{audit.file_path}",
                QMessageBox.StandardButton.Ok,
            )
            _ = ans

    def _on_queue_job_failed(self, _job_id: str, error: str) -> None:
        self.statusBar().showMessage(f"Export failed: {error}", 8000)
        if self.prompt_on_close:
            QMessageBox.warning(self, "Export Failed", error)

    def action_export_video(self) -> Optional[str]:
        avail = get_ffmpeg_availability()
        if not avail["both_available"]:
            self.statusBar().showMessage(avail["message"], 9000)
            if self.prompt_on_close:
                ans = QMessageBox.warning(
                    self,
                    "External FFmpeg Required",
                    f"{avail['message']}\n\nOpen Studio Settings now to locate ffmpeg.exe?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                )
                if ans == QMessageBox.StandardButton.Yes:
                    self.action_open_settings()
                    avail = get_ffmpeg_availability()
            if not avail["both_available"]:
                return None
        proj = self.controller.active_project
        if proj is None:
            QMessageBox.information(self, "No Active Project", "Create or open a project before exporting.")
            return None
        dlg = ExportDialog(proj, preferences=self.controller.preferences, parent=self)
        try:
            if dlg.exec() != ExportDialog.DialogCode.Accepted or dlg.result_config is None:
                return None
            result_cfg = dlg.result_config
            result_approved = dlg.result_approved
            result_mode = dlg.result_mode
        finally:
            dlg.deleteLater()

        if result_approved and proj.approval_status == "PENDING_APPROVAL":
            proj.approval_status = "APPROVED"
            self.controller.mark_dirty(True)
            self._refresh_status_pills()
        job = self.render_queue_manager.enqueue(
            proj,
            result_cfg,
            approved=result_approved,
            project_file_path=self.controller.active_project_path,
            auto_start=(result_mode == "now"),
        )
        self.action_show_render_queue()
        self.statusBar().showMessage(
            f"Added '{Path(job.output_path or proj.project_name).name}' to Render Queue.",
            5000,
        )
        return job.job_id

    def action_show_render_queue(self) -> None:
        self.dock_render_queue.show()
        self.dock_render_queue.raise_()

    def action_open_project_manager(self, tab_index: int = 0) -> None:
        dlg = ProjectManagerDialog(self.controller, initial_tab=tab_index, parent=self)
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()

    def check_startup_recovery(self) -> None:
        rec_dir = self.controller.preferences.effective_autosave_dir()
        unclean = was_session_unclean(rec_dir)
        restored_jobs = self.render_queue_manager.restore_interrupted_jobs()
        mark_session_active(True, recovery_dir=rec_dir)
        if restored_jobs > 0:
            self.action_show_render_queue()
            self.statusBar().showMessage(
                f"Recovered {restored_jobs} interrupted render job(s) into Render Queue.",
                7000,
            )
        if unclean:
            snaps = self.controller.list_recovery_snapshots()
            if snaps:
                latest = snaps[0]
                ans = QMessageBox.question(
                    self,
                    "Crash Recovery Available",
                    f"An earlier studio session closed unexpectedly.\n"
                    f"Latest recovery snapshot: {latest['project_name']} ({latest['saved_at']})\n\n"
                    f"Open the Recovery dialog to restore it?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if ans == QMessageBox.StandardButton.Yes:
                    self.action_open_project_manager(2)

    def action_project_properties(self) -> None:
        proj = self.controller.active_project
        if proj is None:
            return
        dlg = ProjectPropertiesDialog(
            project_name=proj.project_name,
            aspect_ratio=proj.aspect_ratio,
            quality=proj.quality,
            fps=proj.fps,
            target_lufs=proj.target_lufs,
            timeline_path=self.controller.active_project_path,
            parent=self,
        )
        try:
            if dlg.exec() == ProjectPropertiesDialog.DialogCode.Accepted:
                self.controller.update_project_properties(**dlg.values())
        finally:
            dlg.deleteLater()

    def action_open_settings(self) -> None:
        dlg = SettingsDialog(self.controller.preferences, parent=self)
        dlg.settings_applied.connect(self.controller.update_preferences)
        try:
            if dlg.exec() == SettingsDialog.DialogCode.Accepted:
                self.controller.update_preferences(dlg.build_preferences())
        finally:
            dlg.deleteLater()

    def action_show_ai_policy(self) -> None:
        cfg = self.controller.engine_settings
        gem = check_gemini_connectivity(probe_live=False, allow_api=cfg.gemini_allow_api)
        QMessageBox.information(
            self,
            "Gemini API Safety & Cost Controls",
            f"Key Configured in .env: {gem['key_configured']} (never exposed)\n"
            f"Online API Calls Allowed: {gem['api_allowed']} (off by default)\n"
            f"Primary Model: {gem['model']}\n"
            f"Daily Calls Used: {gem['daily_calls_used']} / {cfg.gemini_daily_call_limit}\n"
            f"Max Output Tokens: {cfg.gemini_max_output_tokens}\n\n"
            "Paid billing is disabled. Offline heuristics & cached responses remain available.",
        )

    def action_show_diagnostics(self) -> None:
        report = verify_environment()
        lines = [
            f"Python: {report.get('python_version')} | .venv Match: {report.get('in_project_venv')}",
            f"FFmpeg: {report.get('ffmpeg_path')}",
            f"FFprobe: {report.get('ffprobe_path')}",
            f"NVIDIA NVENC: {'ENABLED' if report.get('nvenc_available') else 'DISABLED'}",
            "",
            "Packages:",
        ]
        for pkg in report.get("packages", []):
            status = "PASS" if pkg["ok"] else "FAIL"
            lines.append(f"  [{status}] {pkg['package']} ({pkg['version'] or 'missing'})")
        QMessageBox.information(self, "System & Hardware Diagnostics", "\n".join(lines))

    def action_show_about(self) -> None:
        QMessageBox.about(
            self,
            f"About {PRODUCT_NAME}",
            f"{PRODUCT_NAME}\n{PRODUCT_TAGLINE} — Version {PRODUCT_VERSION}\n\n"
            "Powered by PySide6, Qt Multimedia, FFmpeg/NVENC, Whisper, and Gemini Intelligence.\n"
            "Built directly atop Phases 1–12 non-destructive CreativeProject JSON pipelines.\n\n"
            "Existing user data remains safely stored in %LOCALAPPDATA%\\AI Video Editor\\.",
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        if hasattr(self, "tooltip_manager"):
            self.tooltip_manager.hide_now()
        self.autosave_timer.stop()
        self.inspector_panel._preview_timer.stop()
        self.monitor_panel.stop()
        self.ai_panel.shutdown_workers()
        self.timeline_panel.shutdown_workers()
        self.render_queue_manager.shutdown(wait_ms=4000)
        self.controller.cancel_background_tasks(wait_ms=2500)
        if self.controller.dirty and self.prompt_on_close:
            ans = QMessageBox.question(
                self,
                "Unsaved Changes",
                "Save changes to active project before exiting?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
            )
            if ans == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
            if ans == QMessageBox.StandardButton.Yes:
                self.action_save_project()
        mark_session_active(False, recovery_dir=self.controller.preferences.effective_autosave_dir())
        self.save_layout()
        super().closeEvent(event)
