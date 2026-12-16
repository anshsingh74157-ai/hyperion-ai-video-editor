"""
Native PySide6 recreation of @react-bits/BranchedMenu-JS-CSS.

Features:
  - Vertical rail with gliding Coral active-section marker
  - Expandable/collapsible sections with smooth cubic-ease-out folding
  - Rounded QPainter branch trunk & arcs with animated stroke-reach highlight
  - Cached crisp vector icons, hover states, full keyboard navigation
  - Zero running timers when idle/settled or hidden; respects reduced motion
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui.theme import ANIM_DURATIONS_MS, PALETTE, is_reduced_motion_enabled, make_studio_icon


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


@dataclass
class NavItem:
    value: str
    label: str
    icon: str = ""
    tooltip: str = ""
    shortcut: str = ""


@dataclass
class NavSection:
    label: str
    children: list[NavItem] = field(default_factory=list)
    value: str = ""
    icon: str = ""


class BranchedMenu(QWidget):
    """Compact branch-style expandable navigation rail painted natively with QPainter."""

    item_selected = Signal(str, str)       # value, label
    section_toggled = Signal(int, bool)    # section_index, is_open

    PAD_Y = 5.0
    MARK_H = 16.0
    LEFT_RAIL_X = 6.0
    HEAD_X = 16.0

    def __init__(
        self,
        sections: list[NavSection],
        *,
        default_open: Optional[list[int]] = None,
        default_active: str = "",
        row_height: int = 29,
        head_height: int = 30,
        indent: int = 34,
        trunk: int = 18,
        radius: float = 8.0,
        line_width: float = 1.4,
        draw_duration_ms: int = ANIM_DURATIONS_MS["menu_draw"],
        fold_duration_ms: int = ANIM_DURATIONS_MS["menu_fold"],
        marker_duration_ms: int = ANIM_DURATIONS_MS["menu_marker"],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.sections = list(sections)
        self.row_height = float(row_height)
        self.head_height = float(head_height)
        self.indent = float(indent)
        self.trunk = float(trunk)
        self.radius = float(min(radius, self.row_height / 2.0 - 2.0))
        self.line_width = float(line_width)
        self.draw_duration = max(1, draw_duration_ms) / 1000.0
        self.fold_duration = max(1, fold_duration_ms) / 1000.0
        self.marker_duration = max(1, marker_duration_ms) / 1000.0

        self._ink = QColor(PALETTE["text_primary"])
        self._muted = QColor(PALETTE["text_muted"])
        self._secondary = QColor(PALETTE["text_secondary"])
        self._accent = QColor(PALETTE["accent"])
        self._line = QColor(PALETTE["border_strong"])
        self._hover_bg = QColor(PALETTE["bg_elevated"])
        self._active_bg = QColor(PALETTE["cyprus_soft"])

        self._head_font = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        self._item_font = QFont("Segoe UI", 8, QFont.Weight.Medium)
        self._item_active_font = QFont("Segoe UI", 8, QFont.Weight.DemiBold)

        open_set = set(default_open if default_open is not None else [0])
        self._open_sections: set[int] = {i for i in open_set if 0 <= i < len(self.sections)}
        self._fold_progress: list[float] = [
            1.0 if i in self._open_sections else 0.0 for i in range(len(self.sections))
        ]
        self._fold_target: list[float] = list(self._fold_progress)

        self._active_value: str = default_active
        if not self._active_value:
            for i in sorted(self._open_sections):
                if self.sections[i].children:
                    self._active_value = self.sections[i].children[0].value
                    break

        self._reach_progress: dict[str, float] = {}
        if self._active_value:
            self._reach_progress[self._active_value] = 1.0

        self._marker_y: float = 0.0
        self._marker_y_target: float = 0.0
        self._marker_opacity: float = 0.0
        self._marker_opacity_target: float = 0.0

        self._hovered_hit: Optional[tuple[str, int, int]] = None  # ("head", sec_i, -1) | ("item", sec_i, kid_i)
        self._focus_idx: int = 0
        self._hit_regions: list[tuple[QRectF, str, int, int]] = []

        self._last_tick = time.monotonic()
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._on_tick)

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.MinimumExpanding)
        self.setAccessibleName("Workspace Navigation Menu")
        self.setMinimumWidth(152)

        self._recompute_layout_targets(snap=True)
        self._update_minimum_height()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def active_value(self) -> str:
        return self._active_value

    def is_section_open(self, index: int) -> bool:
        return index in self._open_sections

    def set_active(self, value: str, *, emit_signal: bool = False, animate: bool = True) -> None:
        if not value:
            return
        changed = value != self._active_value
        self._active_value = value
        # Auto-expand section containing the selected child
        sec_idx, kid_item = self._locate_item(value)
        if sec_idx >= 0 and sec_idx not in self._open_sections and self.sections[sec_idx].children:
            self._open_sections.add(sec_idx)
            self._fold_target[sec_idx] = 1.0
            if not animate or is_reduced_motion_enabled():
                self._fold_progress[sec_idx] = 1.0
        if animate and not is_reduced_motion_enabled():
            if changed:
                self._reach_progress[value] = 0.0
            self._recompute_layout_targets(snap=False)
            self._start_anim()
        else:
            self._reach_progress[value] = 1.0
            self._recompute_layout_targets(snap=True)
            self._update_minimum_height()
            self.update()
        if emit_signal and changed and kid_item is not None:
            self.item_selected.emit(kid_item.value, kid_item.label)

    def toggle_section(self, index: int, *, animate: bool = True) -> None:
        if not (0 <= index < len(self.sections)) or not self.sections[index].children:
            return
        is_open = index not in self._open_sections
        if is_open:
            self._open_sections.add(index)
            self._fold_target[index] = 1.0
        else:
            self._open_sections.discard(index)
            self._fold_target[index] = 0.0
        self.section_toggled.emit(index, is_open)
        if animate and not is_reduced_motion_enabled():
            self._recompute_layout_targets(snap=False)
            self._start_anim()
        else:
            self._fold_progress[index] = self._fold_target[index]
            self._recompute_layout_targets(snap=True)
            self._update_minimum_height()
            self.update()

    def is_animating(self) -> bool:
        return self._anim_timer.isActive()

    def sizeHint(self) -> QSize:
        return QSize(166, max(160, int(math.ceil(self._total_height()))))

    # ------------------------------------------------------------------
    # Internals & Animation
    # ------------------------------------------------------------------
    def _locate_item(self, value: str) -> tuple[int, Optional[NavItem]]:
        for si, sec in enumerate(self.sections):
            if not sec.children and (sec.value or sec.label) == value:
                return si, NavItem(value=sec.value or sec.label, label=sec.label, icon=sec.icon)
            for kid in sec.children:
                if kid.value == value:
                    return si, kid
        return -1, None

    def _active_section_index(self) -> int:
        sec_idx, _ = self._locate_item(self._active_value)
        return sec_idx

    def _section_body_full_height(self, sec: NavSection) -> float:
        return self.PAD_Y * 2.0 + len(sec.children) * self.row_height if sec.children else 0.0

    def _total_height(self) -> float:
        y = 4.0
        for i, sec in enumerate(self.sections):
            y += self.head_height
            if sec.children:
                y += self._section_body_full_height(sec) * _ease_out_cubic(self._fold_progress[i])
        return y + 8.0

    def _update_minimum_height(self) -> None:
        h = int(math.ceil(self._total_height()))
        self.setMinimumHeight(max(120, h))
        self.updateGeometry()

    def _recompute_layout_targets(self, *, snap: bool) -> None:
        act_sec = self._active_section_index()
        marker_on = False
        target_y = self._marker_y_target
        y = 4.0
        for i, sec in enumerate(self.sections):
            if i == act_sec:
                has_kids = bool(sec.children)
                if (has_kids and i in self._open_sections) or (not has_kids):
                    marker_on = True
                    target_y = y + (self.head_height - self.MARK_H) / 2.0
            y += self.head_height
            if sec.children:
                y += self._section_body_full_height(sec) * _ease_out_cubic(self._fold_target[i])
        self._marker_y_target = target_y
        self._marker_opacity_target = 1.0 if marker_on else 0.0
        if snap:
            self._marker_y = target_y
            self._marker_opacity = self._marker_opacity_target

    def _start_anim(self) -> None:
        if not self.isVisible():
            for i in range(len(self.sections)):
                self._fold_progress[i] = self._fold_target[i]
            self._marker_y = self._marker_y_target
            self._marker_opacity = self._marker_opacity_target
            if self._active_value:
                self._reach_progress[self._active_value] = 1.0
            self._update_minimum_height()
            return
        self._last_tick = time.monotonic()
        if not self._anim_timer.isActive():
            self._anim_timer.start()

    def _on_tick(self) -> None:
        now = time.monotonic()
        dt = max(0.001, min(0.05, now - self._last_tick))
        self._last_tick = now
        active = False

        # Fold progress
        fold_step = dt / self.fold_duration
        for i in range(len(self.sections)):
            cur, tgt = self._fold_progress[i], self._fold_target[i]
            if abs(tgt - cur) > 0.002:
                self._fold_progress[i] = min(tgt, cur + fold_step) if tgt > cur else max(tgt, cur - fold_step)
                active = True
            else:
                self._fold_progress[i] = tgt

        # Active reach stroke progress
        draw_step = dt / self.draw_duration
        for sec in self.sections:
            for kid in sec.children:
                tgt = 1.0 if kid.value == self._active_value else 0.0
                cur = self._reach_progress.get(kid.value, 0.0)
                if abs(tgt - cur) > 0.003:
                    nxt = min(tgt, cur + draw_step) if tgt > cur else max(tgt, cur - draw_step * 1.4)
                    self._reach_progress[kid.value] = nxt
                    active = True
                else:
                    self._reach_progress[kid.value] = tgt

        # Gliding Coral marker
        alpha = 1.0 - math.exp(-dt * 14.0)
        if abs(self._marker_y_target - self._marker_y) > 0.25:
            self._marker_y += (self._marker_y_target - self._marker_y) * alpha
            active = True
        else:
            self._marker_y = self._marker_y_target

        op_step = dt / 0.16
        if abs(self._marker_opacity_target - self._marker_opacity) > 0.01:
            self._marker_opacity = (
                min(self._marker_opacity_target, self._marker_opacity + op_step)
                if self._marker_opacity_target > self._marker_opacity
                else max(self._marker_opacity_target, self._marker_opacity - op_step)
            )
            active = True
        else:
            self._marker_opacity = self._marker_opacity_target

        self._update_minimum_height()
        self.update()
        if not active:
            self._anim_timer.stop()

    def _build_branch_path(self, row_mid_y: float, *, from_top: bool) -> QPainterPath:
        r = self.radius
        end_x = self.indent - 7.0
        tx = self.trunk
        path = QPainterPath()
        if from_top:
            path.moveTo(tx, 0.0)
            path.lineTo(tx, row_mid_y - r)
        else:
            path.moveTo(tx, row_mid_y - r)
        path.quadTo(tx, row_mid_y, tx + r, row_mid_y)
        path.lineTo(end_x, row_mid_y)
        return path

    def _clip_path_by_progress(self, path: QPainterPath, progress: float) -> QPainterPath:
        if progress >= 0.999:
            return path
        if progress <= 0.001:
            return QPainterPath()
        steps = 20
        sub = QPainterPath()
        max_steps = max(1, int(round(steps * progress)))
        pt0 = path.pointAtPercent(0.0)
        sub.moveTo(pt0)
        for s in range(1, max_steps + 1):
            pct = min(progress, s / steps)
            sub.lineTo(path.pointAtPercent(pct))
        return sub

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(PALETTE["bg_canvas"]))

        w = float(self.width())
        self._hit_regions.clear()

        # Left master rail spine
        rail_bottom = max(16.0, self._total_height() - 10.0)
        p.setPen(QPen(self._line, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(self.LEFT_RAIL_X, 10.0), QPointF(self.LEFT_RAIL_X, rail_bottom))

        # Active gliding Coral marker on master rail
        if self._marker_opacity > 0.01:
            mc = QColor(self._accent)
            mc.setAlphaF(self._marker_opacity)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(mc)
            p.drawRoundedRect(QRectF(self.LEFT_RAIL_X - 1.1, self._marker_y, 2.2, self.MARK_H), 1.1, 1.1)

        y = 4.0
        for i, sec in enumerate(self.sections):
            is_open = i in self._open_sections
            has_kids = bool(sec.children)
            leaf_val = sec.value or sec.label
            leaf_active = (not has_kids) and (leaf_val == self._active_value)
            head_rect = QRectF(self.HEAD_X - 4.0, y + 1.0, w - self.HEAD_X - 4.0, self.head_height - 2.0)
            self._hit_regions.append((head_rect, "head", i, -1))

            is_hovered = self._hovered_hit == ("head", i, -1)
            if is_hovered or leaf_active:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self._active_bg if leaf_active else self._hover_bg)
                p.drawRoundedRect(head_rect, 5.0, 5.0)

            p.setFont(self._head_font)
            p.setPen(self._ink if (is_open or leaf_active or is_hovered) else self._secondary)
            text_rect = QRectF(self.HEAD_X + 3.0, y, w - self.HEAD_X - 24.0, self.head_height)
            p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, sec.label.upper())

            # Subtle fold chevron
            if has_kids:
                cx = w - 14.0
                cy = y + self.head_height / 2.0
                fold_t = _ease_out_cubic(self._fold_progress[i])
                p.setPen(QPen(self._muted if not is_open else self._secondary, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                dy = 2.0 if fold_t > 0.5 else -1.5
                if fold_t > 0.5:
                    p.drawLine(QPointF(cx - 3.2, cy - 1.2), QPointF(cx, cy + 2.0))
                    p.drawLine(QPointF(cx, cy + 2.0), QPointF(cx + 3.2, cy - 1.2))
                else:
                    p.drawLine(QPointF(cx - 1.2, cy - 3.2), QPointF(cx + 2.0, cy))
                    p.drawLine(QPointF(cx + 2.0, cy), QPointF(cx - 1.2, cy + 3.2))

            y += self.head_height

            # Folded children with animated rounded branches
            if has_kids and self._fold_progress[i] > 0.002:
                fold_t = _ease_out_cubic(self._fold_progress[i])
                full_h = self._section_body_full_height(sec)
                vis_h = full_h * fold_t
                p.save()
                p.setClipRect(QRectF(0.0, y, w, vis_h))
                p.translate(0.0, y)

                # Base trunk + branches
                last_mid = self.PAD_Y + (len(sec.children) - 1) * self.row_height + self.row_height / 2.0
                base_pen = QPen(self._line, self.line_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                base_c = QColor(self._line)
                base_c.setAlphaF(min(1.0, fold_t * 1.15))
                base_pen.setColor(base_c)
                p.setPen(base_pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawLine(QPointF(self.trunk, 0.0), QPointF(self.trunk, max(0.0, last_mid - self.radius)))
                for k in range(len(sec.children)):
                    mid_y = self.PAD_Y + k * self.row_height + self.row_height / 2.0
                    p.drawPath(self._build_branch_path(mid_y, from_top=False))

                # Animated active Coral reach stroke
                for k, kid in enumerate(sec.children):
                    rp = self._reach_progress.get(kid.value, 0.0)
                    if rp > 0.005:
                        mid_y = self.PAD_Y + k * self.row_height + self.row_height / 2.0
                        reach_pen = QPen(self._accent, self.line_width + 0.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                        p.setPen(reach_pen)
                        p.drawPath(self._clip_path_by_progress(self._build_branch_path(mid_y, from_top=True), _ease_out_cubic(rp)))

                # Child items
                for k, kid in enumerate(sec.children):
                    row_top = self.PAD_Y + k * self.row_height
                    item_rect = QRectF(self.indent - 4.0, row_top + 1.0, w - self.indent, self.row_height - 2.0)
                    if fold_t > 0.65:
                        # Map back to widget coords for mouse hit test
                        self._hit_regions.append((item_rect.translated(0.0, y), "item", i, k))

                    is_active = kid.value == self._active_value
                    is_hov = self._hovered_hit == ("item", i, k)
                    if is_active or is_hov:
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(self._active_bg if is_active else self._hover_bg)
                        p.drawRoundedRect(item_rect, 5.0, 5.0)

                    ix = self.indent + 1.0
                    if kid.icon:
                        ico_color = PALETTE["accent"] if is_active else (PALETTE["text_primary"] if is_hov else PALETTE["text_secondary"])
                        ico = make_studio_icon(kid.icon, color=ico_color, size=14)
                        ico.paint(p, int(ix), int(row_top + (self.row_height - 14.0) / 2.0), 14, 14)
                        ix += 19.0

                    p.setFont(self._item_active_font if is_active else self._item_font)
                    p.setPen(self._accent if is_active else (self._ink if is_hov else self._secondary))
                    fm = QFontMetrics(p.font())
                    elided = fm.elidedText(kid.label, Qt.TextElideMode.ElideRight, max(20, int(w - ix - 6.0)))
                    p.drawText(
                        QRectF(ix, row_top, max(20.0, w - ix - 4.0), self.row_height),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                        elided,
                    )

                p.restore()
                y += vis_h

        # Subtle keyboard focus indicator
        if self.hasFocus() and self._hit_regions:
            idx = self._focus_idx % len(self._hit_regions)
            f_rect = self._hit_regions[idx][0]
            p.setPen(QPen(QColor(PALETTE["accent"]), 1.0, Qt.PenStyle.DotLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(f_rect.adjusted(1.0, 1.0, -1.0, -1.0), 4.0, 4.0)

        p.end()

    # ------------------------------------------------------------------
    # Mouse, Keyboard & Lifecycle Events
    # ------------------------------------------------------------------
    def _hit_test(self, pos: QPointF) -> Optional[tuple[str, int, int]]:
        for rect, kind, si, ki in self._hit_regions:
            if rect.contains(pos):
                return (kind, si, ki)
        return None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        hit = self._hit_test(event.position())
        if hit != self._hovered_hit:
            self._hovered_hit = hit
            self.setCursor(Qt.CursorShape.PointingHandCursor if hit else Qt.CursorShape.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered_hit is not None:
            self._hovered_hit = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_test(event.position())
            if hit:
                self._activate_hit(hit)
                event.accept()
                return
        super().mousePressEvent(event)

    def _activate_hit(self, hit: tuple[str, int, int]) -> None:
        kind, si, ki = hit
        sec = self.sections[si]
        if kind == "head":
            if sec.children:
                self.toggle_section(si)
            else:
                val = sec.value or sec.label
                self.set_active(val, emit_signal=True)
        elif kind == "item" and 0 <= ki < len(sec.children):
            kid = sec.children[ki]
            self.set_active(kid.value, emit_signal=True)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._hit_regions:
            super().keyPressEvent(event)
            return
        k = event.key()
        if k in (Qt.Key.Key_Down, Qt.Key.Key_J):
            self._focus_idx = (self._focus_idx + 1) % len(self._hit_regions)
            self.update()
            event.accept()
            return
        if k in (Qt.Key.Key_Up, Qt.Key.Key_K):
            self._focus_idx = (self._focus_idx - 1) % len(self._hit_regions)
            self.update()
            event.accept()
            return
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            _, kind, si, ki = self._hit_regions[self._focus_idx % len(self._hit_regions)]
            self._activate_hit((kind, si, ki))
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:
        if self._anim_timer.isActive():
            self._anim_timer.stop()
        super().hideEvent(event)
