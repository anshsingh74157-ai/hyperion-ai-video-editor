"""
Phase 13B Media Library Panel (13B.1 & 13B.2):
Drag-and-drop & multi-file import, folder management, thumbnails/waveforms,
search/type-filter/sort, Grid/List view, non-destructive remove & async proxy requests.
"""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
from typing import Optional
from PySide6.QtCore import QMimeData, QPoint, QRectF, QSize, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QColor, QDrag, QDragEnterEvent, QDropEvent, QFont, QFontMetrics, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
import json

from core.creative_timeline import CreativeProject, MediaBinAsset
from ui.app_state import StudioController
from ui.components import GlideSelect, JellyRadio, LatticeLoader, StatefulButton
from ui.theme import CONTROL_H, ICON_SIZES, PALETTE, SPACING, make_studio_icon
from ui.workers.media_workers import ALL_SUPPORTED_MEDIA_EXTENSIONS


def _format_duration_short(sec: float) -> str:
    s = max(0, int(round(sec)))
    return f"{s // 60:02d}:{s % 60:02d}"


def _format_bytes_human(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    if num_bytes < 1024 * 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.1f} MB"
    return f"{num_bytes / (1024 * 1024 * 1024):.2f} GB"


class MediaLibraryPanel(QWidget):
    """Interactive Media Bin backed by StudioController + CreativeProject.media_bin."""

    asset_selected = Signal(object)     # Emits Optional[MediaBinAsset]
    asset_activated = Signal(object)    # Emits MediaBinAsset on double-click
    import_files_requested = Signal()

    MAX_ICON_CACHE = 96

    def __init__(self, controller: StudioController, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.controller = controller
        self.setAcceptDrops(True)

        self._pixmap_cache: OrderedDict[str, QIcon] = OrderedDict()
        self._last_project_obj_id: Optional[int] = None
        self._icon_mode = False
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self.refresh_assets)

        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING["sm"], SPACING["sm"], SPACING["sm"], SPACING["sm"])
        root.setSpacing(SPACING["sm"] - 2)

        # Row 1: Primary Actions (Import, New Folder, View Toggle — uniform 26px)
        top_btns = QHBoxLayout()
        top_btns.setSpacing(SPACING["xs"])

        self.import_btn = StatefulButton("+ Import", role="primaryButton")
        self.import_btn.setFixedHeight(CONTROL_H["sm"])
        self.import_btn.setToolTip("Import video, audio, or image files (or drag & drop here)")
        self.import_btn.clicked.connect(self.import_files_requested.emit)
        top_btns.addWidget(self.import_btn)

        self.folder_btn = QPushButton("+ Folder")
        self.folder_btn.setObjectName("ghostButton")
        self.folder_btn.setFixedHeight(CONTROL_H["sm"])
        self.folder_btn.setToolTip("Create a custom Media Bin folder")
        self.folder_btn.clicked.connect(self._on_new_folder)
        top_btns.addWidget(self.folder_btn)

        top_btns.addStretch(1)

        # Compatibility shim kept synced with animated JellyRadio List|Grid switcher
        self.view_mode_btn = QPushButton("Grid")
        self.view_mode_btn.setCheckable(True)
        self.view_mode_btn.setVisible(False)
        self.view_mode_btn.toggled.connect(self._toggle_view_mode)

        self.view_mode_radio = JellyRadio(
            [
                {"value": "list", "label": "List", "icon": "list"},
                {"value": "grid", "label": "Grid", "icon": "grid"},
            ],
            default_value="list",
            size="sm",
            gap=3,
            radius=5,
            swell=0.06,
            barge=1.5,
            aria_label="Media View Mode",
        )
        self.view_mode_radio.changed.connect(self._on_view_radio_changed)
        top_btns.addWidget(self.view_mode_radio)
        root.addLayout(top_btns)

        # Row 2: Search + GlideSelect Filter & Sort (uniform 26px)
        self.search_input = QLineEdit()
        self.search_input.setFixedHeight(CONTROL_H["sm"])
        self.search_input.setPlaceholderText("Search filename...")
        self.search_input.setClearButtonEnabled(True)
        # Debounce interactive keystrokes cleanly; instant refresh for programmatic setText/clear
        self.search_input.textEdited.connect(lambda _txt: self._search_timer.start())
        self.search_input.textChanged.connect(self._on_search_text_changed)
        root.addWidget(self.search_input)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(SPACING["xs"])
        self.type_combo = QComboBox()
        self.type_combo.addItem("All Types", "all")
        self.type_combo.addItem("Video", "video")
        self.type_combo.addItem("Audio", "audio")
        self.type_combo.addItem("Images", "image")
        self.type_combo.currentIndexChanged.connect(self.refresh_assets)
        self.type_select = GlideSelect.from_combo(
            self.type_combo,
            tags={"video": "MP4/MOV", "audio": "WAV/MP3", "image": "PNG/JPG"},
            size="sm",
            menu_width=148,
            aria_label="Filter Media Type",
        )
        filter_row.addWidget(self.type_select, 1)

        self.sort_combo = QComboBox()
        self.sort_combo.addItem("Sort: Name", "name")
        self.sort_combo.addItem("Sort: Duration", "duration")
        self.sort_combo.addItem("Sort: Date", "date")
        self.sort_combo.addItem("Sort: Size", "size")
        self.sort_combo.currentIndexChanged.connect(self.refresh_assets)
        self.sort_select = GlideSelect.from_combo(
            self.sort_combo,
            tags={"name": "A-Z", "duration": "Sec", "date": "Recent", "size": "Bytes"},
            size="sm",
            menu_width=152,
            aria_label="Sort Media Bin",
        )
        filter_row.addWidget(self.sort_select, 1)
        root.addLayout(filter_row)

        # Folder Tree + Asset View Splitter
        splitter = QSplitter(Qt.Orientation.Vertical)

        self.bin_tree = QTreeWidget()
        self.bin_tree.setHeaderHidden(True)
        self.bin_tree.itemSelectionChanged.connect(self.refresh_assets)
        splitter.addWidget(self.bin_tree)

        class _DraggableMediaListWidget(QListWidget):
            def __init__(self, ctrl: StudioController, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._ctrl = ctrl
                self.setDragEnabled(True)
                self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
                self.setDefaultDropAction(Qt.DropAction.CopyAction)

            def supportedDropActions(self) -> Qt.DropActions:
                return Qt.DropAction.CopyAction

            def mimeData(self, items) -> QMimeData:
                mime = super().mimeData(items)
                ids = [it.data(Qt.ItemDataRole.UserRole) for it in items if isinstance(it.data(Qt.ItemDataRole.UserRole), int)]
                if ids:
                    mime.setData("application/x-ai-veditor-asset-ids", json.dumps(ids).encode("utf-8"))
                    urls = []
                    for aid in ids:
                        a = self._ctrl.get_asset_by_id(aid)
                        if a is not None:
                            urls.append(QUrl.fromLocalFile(str(a.file_path)))
                    if urls:
                        mime.setUrls(urls)
                return mime

            def startDrag(self, _supportedActions) -> None:
                items = [it for it in self.selectedItems() if isinstance(it.data(Qt.ItemDataRole.UserRole), int)]
                if not items:
                    return
                mime = self.mimeData(items)
                drag = QDrag(self)
                drag.setMimeData(mime)

                # Build crisp studio drag preview badge (filename + count if multi-select)
                first_id = int(items[0].data(Qt.ItemDataRole.UserRole))
                first_asset = self._ctrl.get_asset_by_id(first_id)
                label = first_asset.file_name if first_asset else items[0].text().splitlines()[0]
                if len(items) > 1:
                    label = f"{label}  (+{len(items) - 1} more)"
                font = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
                fm = QFontMetrics(font)
                elided = fm.elidedText(label, Qt.TextElideMode.ElideMiddle, 200)
                w = max(110, fm.horizontalAdvance(elided) + 40)
                h = 28
                pm = QPixmap(w, h)
                pm.fill(Qt.GlobalColor.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setBrush(QColor(PALETTE["cyprus"]))
                p.setPen(QPen(QColor(PALETTE["brand_sand"]), 1.2))
                p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 6.0, 6.0)
                ico_kind = "audio" if (first_asset and first_asset.media_type == "audio") else (
                    "image" if (first_asset and first_asset.media_type == "image") else "video"
                )
                ico_pm = make_studio_icon(ico_kind, color=PALETTE["brand_sand"], size=14).pixmap(14, 14)
                p.drawPixmap(8, 7, ico_pm)
                p.setFont(font)
                p.setPen(QColor(PALETTE["text_primary"]))
                p.drawText(QRectF(28, 0, w - 34, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
                p.end()
                drag.setPixmap(pm)
                drag.setHotSpot(QPoint(14, h // 2))
                drag.exec(Qt.DropAction.CopyAction)

        self.asset_list = _DraggableMediaListWidget(self.controller)
        self.asset_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.asset_list.setIconSize(QSize(72, 42))
        self.asset_list.setSpacing(3)
        self.asset_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.asset_list.customContextMenuRequested.connect(self._show_context_menu)
        self.asset_list.itemSelectionChanged.connect(self._on_selection_changed)
        self.asset_list.itemDoubleClicked.connect(self._on_item_double_clicked)
        splitter.addWidget(self.asset_list)
        splitter.setSizes([132, 275])
        root.addWidget(splitter, 1)

        # Row 3: Quick Asset Actions (uniform 26px)
        act_row = QHBoxLayout()
        act_row.setSpacing(SPACING["xs"])
        self.proxy_combo = QComboBox()
        self.proxy_combo.addItem("480p Proxy", 480)
        self.proxy_combo.addItem("360p Proxy", 360)
        self.proxy_combo.addItem("720p Proxy", 720)
        self.proxy_select = GlideSelect.from_combo(
            self.proxy_combo,
            tags={"360": "Light", "480": "Balanced", "720": "Sharp"},
            size="sm",
            menu_width=156,
            aria_label="Proxy Resolution Tier",
        )
        act_row.addWidget(self.proxy_select, 1)

        self.gen_proxy_btn = StatefulButton("Build Proxy", role="cyprusButton")
        self.gen_proxy_btn.setFixedHeight(CONTROL_H["sm"])
        self.gen_proxy_btn.clicked.connect(self._on_build_proxy_clicked)
        act_row.addWidget(self.gen_proxy_btn)

        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setObjectName("dangerButton")
        self.remove_btn.setFixedHeight(CONTROL_H["sm"])
        self.remove_btn.setToolTip("Remove selected asset(s) from project without deleting source files")
        self.remove_btn.clicked.connect(self._on_remove_selected)
        act_row.addWidget(self.remove_btn)
        root.addLayout(act_row)

        # Row 4: Async Progress Bar + LatticeLoader + Cancel (auto-hidden when idle)
        self.progress_bar_widget = QWidget()
        prog_layout = QHBoxLayout(self.progress_bar_widget)
        prog_layout.setContentsMargins(0, 2, 0, 0)
        prog_layout.setSpacing(5)

        self.media_loader = LatticeLoader(pattern="ripple", grid=3, cell_size=4, gap=2, hide_when_idle=True, show_timer=True)
        prog_layout.addWidget(self.media_loader)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(True)
        prog_layout.addWidget(self.progress_bar, 1)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("dangerButton")
        self.cancel_btn.clicked.connect(lambda: self.controller.cancel_background_tasks(wait_ms=300))
        prog_layout.addWidget(self.cancel_btn)
        self.progress_bar_widget.setVisible(False)
        root.addWidget(self.progress_bar_widget)

        self.status_hint = QLabel("Drag & drop video, audio or images here")
        self.status_hint.setObjectName("mutedText")
        self.status_hint.setWordWrap(True)
        root.addWidget(self.status_hint)

        self._connect_controller()
        self.rebuild_folders()
        self.refresh_assets()

    def _connect_controller(self) -> None:
        self.controller.media_bin_changed.connect(self._on_media_bin_changed)
        self.controller.import_progress.connect(self._on_import_progress)
        self.controller.import_finished.connect(self._on_import_finished)
        self.controller.proxy_progress.connect(self._on_proxy_progress)
        self.controller.proxy_finished.connect(self._on_proxy_finished)
        self.controller.task_manager.active_count_changed.connect(self._on_active_jobs_changed)

    def _on_search_text_changed(self, _txt: str) -> None:
        if not self._search_timer.isActive() and not self.search_input.hasFocus():
            self.refresh_assets()

    def evict_icon_cache(self) -> None:
        self._pixmap_cache.clear()

    def update_project(self, project: Optional[CreativeProject]) -> None:
        new_id = id(project) if project is not None else None
        if new_id != self._last_project_obj_id:
            self._last_project_obj_id = new_id
            self.evict_icon_cache()
        self.rebuild_folders()
        self.refresh_assets()

    def _on_media_bin_changed(self) -> None:
        self.rebuild_folders()
        self.refresh_assets()

    def _on_active_jobs_changed(self, count: int) -> None:
        self.progress_bar_widget.setVisible(count > 0)
        if count == 0:
            self.media_loader.reset()
            if self.import_btn.is_loading():
                self.import_btn.set_cancelled()
            if self.gen_proxy_btn.is_loading():
                self.gen_proxy_btn.set_cancelled()
            self.status_hint.setText("Ready • Original media files remain read-only")

    def _on_import_progress(self, done: int, total: int, filename: str) -> None:
        self.progress_bar_widget.setVisible(True)
        self.media_loader.start("Importing")
        if not self.import_btn.is_loading():
            self.import_btn.set_loading("Importing")
        pct = int((done / max(1, total)) * 100)
        self.progress_bar.setValue(pct)
        self.progress_bar.setFormat(f"Importing {done}/{total}: {filename}")
        self.status_hint.setText(f"Analyzing {filename}...")

    def _on_import_finished(self, imported: int, duplicates: int, errors: int) -> None:
        self.progress_bar.setValue(100)
        if errors > 0 and imported == 0:
            self.media_loader.fail("Error")
            self.import_btn.set_error("Failed", auto_reset_ms=2200)
        else:
            self.media_loader.finish("Imported")
            self.import_btn.set_success("Done")
        self.status_hint.setText(f"Imported {imported} asset(s) ({duplicates} duplicate skipped)")

    def _on_proxy_progress(self, src_str: str, height: int, pct: float) -> None:
        self.progress_bar_widget.setVisible(True)
        self.media_loader.start(f"{height}p Proxy")
        if not self.gen_proxy_btn.is_loading():
            self.gen_proxy_btn.set_loading("Encoding")
        self.progress_bar.setValue(max(0, min(100, int(round(pct)))))
        self.progress_bar.setFormat(f"{height}p Proxy {pct:.0f}%: {Path(src_str).name}")
        self.status_hint.setText(f"Encoding {height}p proxy ({pct:.0f}%)...")

    def _on_proxy_finished(self, _src_str: str, height: int, proxy_path_str: str) -> None:
        self.media_loader.finish("Proxy Ready")
        self.gen_proxy_btn.set_success("Ready")
        self.status_hint.setText(f"{height}p proxy active: {Path(proxy_path_str).name}")

    def _on_view_radio_changed(self, value: str, _idx: int) -> None:
        want_grid = value == "grid"
        if self.view_mode_btn.isChecked() != want_grid:
            self.view_mode_btn.setChecked(want_grid)

    # ---- Drag & Drop Import ----
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    p = Path(url.toLocalFile())
                    if p.is_dir() or p.suffix.lower() in ALL_SUPPORTED_MEDIA_EXTENSIONS:
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        if not event.mimeData().hasUrls():
            return
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            active_folder = self.selected_folder()
            target_folder = None if active_folder in ("All Media", "Root") else active_folder
            self.controller.import_media_paths(paths, target_folder=target_folder)
            event.acceptProposedAction()

    # ---- Folders ----
    def selected_folder(self) -> str:
        items = self.bin_tree.selectedItems()
        if not items:
            return "All Media"
        return str(items[0].data(0, Qt.ItemDataRole.UserRole) or "All Media")

    def rebuild_folders(self) -> None:
        current = self.selected_folder()
        self.bin_tree.blockSignals(True)
        self.bin_tree.clear()
        proj = self.controller.active_project
        assets = proj.media_bin if proj else []
        folders = proj.media_folders if proj else ["Root", "Video", "Audio", "Images", "B-Roll"]

        all_item = QTreeWidgetItem([f"All Media ({len(assets)})"])
        all_item.setData(0, Qt.ItemDataRole.UserRole, "All Media")
        self.bin_tree.addTopLevelItem(all_item)

        to_select = all_item
        for folder_name in folders:
            cnt = sum(1 for a in assets if (a.folder or "Root").lower() == folder_name.lower())
            child = QTreeWidgetItem([f"{folder_name} ({cnt})"])
            child.setData(0, Qt.ItemDataRole.UserRole, folder_name)
            all_item.addChild(child)
            if folder_name.lower() == current.lower():
                to_select = child

        all_item.setExpanded(True)
        self.bin_tree.setCurrentItem(to_select)
        self.bin_tree.blockSignals(False)

    def _on_new_folder(self) -> None:
        name, ok = QInputDialog.getText(self, "New Media Folder", "Folder name:")
        if ok and name.strip():
            self.controller.create_media_folder(name.strip())

    # ---- Search / Filter / Sort / Grid & List ----
    def _toggle_view_mode(self, grid: bool) -> None:
        self._icon_mode = bool(grid)
        if grid:
            self.view_mode_btn.setText("List")
            self.asset_list.setViewMode(QListView.ViewMode.IconMode)
            self.asset_list.setResizeMode(QListView.ResizeMode.Adjust)
            self.asset_list.setMovement(QListView.Movement.Static)
            self.asset_list.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
            self.asset_list.setDefaultDropAction(Qt.DropAction.CopyAction)
            self.asset_list.setIconSize(QSize(118, 66))
            self.asset_list.setGridSize(QSize(136, 108))
            self.asset_list.setWordWrap(True)
        else:
            self.view_mode_btn.setText("Grid")
            self.asset_list.setViewMode(QListView.ViewMode.ListMode)
            self.asset_list.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
            self.asset_list.setDefaultDropAction(Qt.DropAction.CopyAction)
            self.asset_list.setGridSize(QSize())
            self.asset_list.setIconSize(QSize(72, 42))
            self.asset_list.setWordWrap(False)
        self.refresh_assets()

    def _icon_for_asset(self, asset: MediaBinAsset) -> QIcon:
        img_path = asset.thumbnail_path or asset.waveform_path or (
            asset.file_path if asset.media_type == "image" else None
        )
        target_sz = QSize(118, 66) if self._icon_mode else QSize(72, 42)
        if img_path and Path(img_path).exists():
            key = f"{img_path}:{Path(img_path).stat().st_mtime_ns}:{self._icon_mode}"
            if key in self._pixmap_cache:
                self._pixmap_cache.move_to_end(key)
                return self._pixmap_cache[key]
            pm = QPixmap(str(img_path))
            if not pm.isNull():
                scaled = pm.scaled(
                    target_sz,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                icon = QIcon(scaled)
                self._pixmap_cache[key] = icon
                while len(self._pixmap_cache) > self.MAX_ICON_CACHE:
                    self._pixmap_cache.popitem(last=False)
                return icon
        # Crisp cached vector fallback when thumbnails haven't rendered yet
        kind = "audio" if asset.media_type == "audio" else ("image" if asset.media_type == "image" else "video")
        ico_col = PALETTE["brand_sand"] if kind == "video" else (PALETTE["cyprus_text"] if kind == "audio" else PALETTE["warning_text"])
        return make_studio_icon(kind, color=ico_col, size=24)

    def get_visible_assets(self) -> list[MediaBinAsset]:
        proj = self.controller.active_project
        if proj is None:
            return []
        query = self.search_input.text().strip().lower()
        mtype = str(self.type_combo.currentData() or "all")
        folder = self.selected_folder()
        sort_by = str(self.sort_combo.currentData() or "name")

        filtered = []
        for a in proj.media_bin:
            if folder != "All Media" and (a.folder or "Root").lower() != folder.lower():
                continue
            if mtype != "all" and a.media_type != mtype:
                continue
            if query and query not in a.file_name.lower() and query not in (a.category or "").lower():
                continue
            filtered.append(a)

        if sort_by == "duration":
            filtered.sort(key=lambda x: x.duration_seconds, reverse=True)
        elif sort_by == "size":
            filtered.sort(key=lambda x: x.file_size_bytes, reverse=True)
        elif sort_by == "date":
            filtered.sort(key=lambda x: x.imported_at, reverse=True)
        else:
            filtered.sort(key=lambda x: x.file_name.lower())
        return filtered

    def refresh_assets(self) -> None:
        selected_ids = set(self.selected_asset_ids())
        self.asset_list.blockSignals(True)
        self.asset_list.clear()

        items = self.get_visible_assets()
        for asset in items:
            if asset.media_type == "video":
                dw = asset.display_width or asset.width
                dh = asset.display_height or asset.height
                dur_part = _format_duration_short(asset.duration_seconds) if asset.duration_seconds > 0 else "Video"
                res_part = f"{dw}x{dh}" if (dw > 0 and dh > 0) else _format_bytes_human(asset.file_size_bytes)
                meta_str = f"{dur_part} • {res_part}"
            elif asset.media_type == "audio":
                ch = f"{asset.audio_channels}ch" if asset.audio_channels else "audio"
                dur_part = _format_duration_short(asset.duration_seconds) if asset.duration_seconds > 0 else _format_bytes_human(asset.file_size_bytes)
                meta_str = f"{dur_part} • {ch}"
            else:
                res_part = f"{asset.width}x{asset.height}" if (asset.width > 0 and asset.height > 0) else "Image"
                meta_str = f"{res_part} • {_format_bytes_human(asset.file_size_bytes)}"

            proxy_tag = " [PROXY]" if asset.proxy_paths and asset.prefer_proxy else (
                f" [{asset.proxy_status}]" if asset.proxy_status not in ("none", "") else ""
            )
            label = (
                f"{asset.file_name}\n{meta_str}{proxy_tag}"
                if not self._icon_mode
                else f"{asset.file_name}\n{meta_str}"
            )
            row_item = QListWidgetItem(self._icon_for_asset(asset), label)
            row_item.setData(Qt.ItemDataRole.UserRole, asset.id)
            row_item.setToolTip(
                f"{asset.file_path}\nType: {asset.media_type} | Folder: {asset.folder}\n"
                f"Codec: {asset.video_codec or asset.audio_codec or 'image'} | Status: {asset.proxy_status}"
            )
            self.asset_list.addItem(row_item)
            if asset.id in selected_ids:
                row_item.setSelected(True)

        if self.asset_list.count() == 0:
            empty = QListWidgetItem(
                "Drop video / audio / image files here\nor click '+ Import' above."
            )
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.asset_list.addItem(empty)

        self.asset_list.blockSignals(False)

    def selected_asset_ids(self) -> list[int]:
        ids: list[int] = []
        for item in self.asset_list.selectedItems():
            aid = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(aid, int):
                ids.append(aid)
        return ids

    def _on_selection_changed(self) -> None:
        ids = self.selected_asset_ids()
        asset = self.controller.get_asset_by_id(ids[0]) if ids else None
        self.asset_selected.emit(asset)

    def _on_item_double_clicked(self, item: QListWidgetItem) -> None:
        aid = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(aid, int):
            asset = self.controller.get_asset_by_id(aid)
            if asset is not None:
                self.asset_activated.emit(asset)

    def _on_build_proxy_clicked(self) -> None:
        ids = self.selected_asset_ids()
        if not ids:
            ids = [a.id for a in self.get_visible_assets() if a.media_type == "video"][:1]
        if not ids:
            self.status_hint.setText("Select at least one video to build a proxy.")
            return
        height = int(self.proxy_combo.currentData() or 480)
        self.controller.request_proxy_generation(ids, height=height)

    def _on_remove_selected(self) -> None:
        ids = self.selected_asset_ids()
        if ids:
            self.controller.remove_media_bin_assets(ids)
            self.asset_selected.emit(None)

    def _show_context_menu(self, pos) -> None:
        ids = self.selected_asset_ids()
        if not ids:
            return
        asset = self.controller.get_asset_by_id(ids[0])
        if asset is None:
            return

        menu = QMenu(self)
        act_open = menu.addAction("Open & Play in Program Monitor")
        act_open.triggered.connect(lambda: self.asset_activated.emit(asset))

        if asset.media_type == "video":
            proxy_menu = menu.addMenu("Generate Proxy")
            for h in (360, 480, 720):
                pa = proxy_menu.addAction(f"{h}p Fast Proxy")
                pa.triggered.connect(lambda checked=False, aid_list=list(ids), hh=h: self.controller.request_proxy_generation(aid_list, height=hh))
            if asset.proxy_paths:
                act_toggle = QAction(
                    "Switch to Original Footage" if asset.prefer_proxy else "Switch to Proxy Playback",
                    self,
                )
                act_toggle.triggered.connect(
                    lambda: self.controller.set_asset_prefer_proxy(asset.id, not asset.prefer_proxy)
                )
                menu.addAction(act_toggle)

        if self.controller.active_project:
            folder_menu = menu.addMenu("Move to Folder")
            for f in self.controller.active_project.media_folders:
                fa = folder_menu.addAction(f)
                fa.triggered.connect(
                    lambda checked=False, aid_list=list(ids), fn=f: self.controller.move_assets_to_folder(aid_list, fn)
                )

        menu.addSeparator()
        act_remove = menu.addAction("Remove from Project (Keep Source File)")
        act_remove.triggered.connect(self._on_remove_selected)
        menu.exec(self.asset_list.mapToGlobal(pos))
