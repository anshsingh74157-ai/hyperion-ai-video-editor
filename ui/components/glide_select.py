"""
Native PySide6 recreation of @react-bits/GlideSelect-JS-CSS.

Features:
  - Rounded Black/Cyprus/Sand trigger matching exact CONTROL_H ("sm"=26, "md"=30)
  - Smooth rotating chevron icon (0 -> 180 deg) when opened
  - Frameless popup menu with auto top/bottom flip & screen-edge clamping
  - Animated gliding highlight pill (`ease-out cubic`) sliding across options
  - Optional secondary muted metadata tags & Sand Dune / Coral check tick
  - Full keyboard accessibility (ArrowUp/Down, Home/End, Enter/Space, Esc, typeahead)
  - Zero running timers when closed/settled; honors reduced-motion preference
  - `GlideSelect.from_combo(combo, ...)` keeps backing QComboBox 100% synced so
    existing callers/tests reading `.currentData()` / `.currentText()` stay untouched
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Optional, Sequence, Union

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import QComboBox, QSizePolicy, QWidget

from ui.theme import ANIM_DURATIONS_MS, CONTROL_H, PALETTE, RADII, is_reduced_motion_enabled


@dataclass
class GlideOption:
    value: str
    label: str
    tag: str = ""
    disabled: bool = False


def _ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


class _GlideMenuPopup(QWidget):
    """Popup option list with gliding highlight pill, optional tags & check ticks."""

    option_chosen = Signal(int)
    dismissed = Signal()

    PAD = 4.0
    ROW_GAP = 1.0

    def __init__(self, owner: "GlideSelect", *, row_height: int, show_tags: bool, font_pt: int):
        super().__init__(
            None,
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.owner = owner
        self.row_h = float(row_height)
        self.step = self.row_h + self.ROW_GAP
        self.show_tags = show_tags
        self._font = QFont("Segoe UI", font_pt, QFont.Weight.Medium)
        self._active_font = QFont("Segoe UI", font_pt, QFont.Weight.DemiBold)
        self._tag_font = QFont("Segoe UI", max(7, font_pt - 1), QFont.Weight.Medium)

        self._surface = QColor(PALETTE["bg_elevated"])
        self._border = QColor(PALETTE["border_strong"])
        self._pill_col = QColor(PALETTE["cyprus"])
        self._selected_bg = QColor(PALETTE["cyprus_soft"])
        self._text = QColor(PALETTE["text_primary"])
        self._tag_col = QColor(PALETTE["text_muted"])
        self._check_col = QColor(PALETTE["accent"])

        self._active_idx: Optional[int] = None
        self._pill_y: float = 0.0
        self._pill_target_y: float = 0.0
        self._pill_alpha: float = 0.0
        self._pill_alpha_target: float = 0.0
        self._open_alpha: float = 0.0
        self._closing: bool = False
        self._last_tick = time.monotonic()

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._on_tick)

    def _compute_size(self, options: list[GlideOption], min_width: int) -> QSize:
        fm = QFontMetrics(self._active_font)
        tfm = QFontMetrics(self._tag_font)
        max_row_w = float(min_width)
        for opt in options:
            w = 10.0 + fm.horizontalAdvance(opt.label) + 26.0
            if self.show_tags and opt.tag:
                w += 10.0 + tfm.horizontalAdvance(opt.tag)
            max_row_w = max(max_row_w, w)
        max_row_w = min(440.0, max_row_w + self.PAD * 2.0)
        h = self.PAD * 2.0 + max(1, len(options)) * self.row_h + max(0, len(options) - 1) * self.ROW_GAP
        return QSize(int(math.ceil(max_row_w)), int(math.ceil(h)))

    def open_for(self, trigger_rect_global: QRectF, options: list[GlideOption], selected_idx: int) -> None:
        sz = self._compute_size(options, max(int(trigger_rect_global.width()), self.owner._menu_min_width))
        self.resize(sz)

        screen = QGuiApplication.screenAt(trigger_rect_global.center().toPoint()) or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QRectF(0, 0, 1920, 1080)
        gap = 5.0

        y_below = trigger_rect_global.bottom() + gap
        if y_below + sz.height() <= avail.bottom() - 8.0:
            y = y_below
        else:
            y = max(avail.top() + 8.0, trigger_rect_global.top() - gap - sz.height())
        x = max(avail.left() + 8.0, min(avail.right() - 8.0 - sz.width(), trigger_rect_global.left()))

        self.move(int(x), int(y))
        self._closing = False
        self._active_idx = selected_idx if 0 <= selected_idx < len(options) else None
        if self._active_idx is not None:
            self._pill_y = self.PAD + self._active_idx * self.step
            self._pill_target_y = self._pill_y
            self._pill_alpha = 1.0
            self._pill_alpha_target = 1.0
        else:
            self._pill_alpha = 0.0
            self._pill_alpha_target = 0.0

        if is_reduced_motion_enabled():
            self._open_alpha = 1.0
            self.setWindowOpacity(1.0)
            self.show()
            self._anim_timer.stop()
        else:
            self._open_alpha = 0.0
            self.setWindowOpacity(0.0)
            self.show()
            self._last_tick = time.monotonic()
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        self.setFocus()
        self.update()

    def set_active_index(self, idx: Optional[int]) -> None:
        if idx == self._active_idx:
            return
        self._active_idx = idx
        if idx is None:
            self._pill_alpha_target = 0.0
        else:
            tgt = self.PAD + idx * self.step
            if self._pill_alpha < 0.1 or is_reduced_motion_enabled():
                self._pill_y = tgt
            self._pill_target_y = tgt
            self._pill_alpha_target = 1.0
        if is_reduced_motion_enabled():
            self._pill_y = self._pill_target_y
            self._pill_alpha = self._pill_alpha_target
            self.update()
        else:
            self._last_tick = time.monotonic()
            if not self._anim_timer.isActive():
                self._anim_timer.start()

    def _on_tick(self) -> None:
        if not self.isVisible():
            self._anim_timer.stop()
            return
        now = time.monotonic()
        dt = max(0.001, min(0.05, now - self._last_tick))
        self._last_tick = now
        moving = False

        # Open fade
        if self._open_alpha < 0.995:
            self._open_alpha = min(1.0, self._open_alpha + dt / (ANIM_DURATIONS_MS["glide_pop"] / 1000.0))
            self.setWindowOpacity(_ease_out_cubic(self._open_alpha))
            moving = True

        # Gliding highlight pill
        alpha_k = 1.0 - math.exp(-dt * 18.0)
        if abs(self._pill_target_y - self._pill_y) > 0.25:
            self._pill_y += (self._pill_target_y - self._pill_y) * alpha_k
            moving = True
        else:
            self._pill_y = self._pill_target_y

        if abs(self._pill_alpha_target - self._pill_alpha) > 0.02:
            self._pill_alpha += (self._pill_alpha_target - self._pill_alpha) * alpha_k
            moving = True
        else:
            self._pill_alpha = self._pill_alpha_target

        self.update()
        if not moving:
            self._anim_timer.stop()

    def is_animating(self) -> bool:
        return self._anim_timer.isActive()

    def _row_at_y(self, y: float) -> Optional[int]:
        opts = self.owner._options
        idx = int((y - self.PAD) // self.step)
        if 0 <= idx < len(opts) and not opts[idx].disabled:
            return idx
        return None

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        p.setBrush(self._surface)
        p.setPen(QPen(self._border, 1.0))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), RADII["lg"], RADII["lg"])

        opts = self.owner._options
        sel_idx = self.owner._selected_idx

        # Subtle resting selected row highlight when pill isn't sitting elsewhere
        if 0 <= sel_idx < len(opts) and self._pill_alpha < 0.2:
            ry = self.PAD + sel_idx * self.step
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._selected_bg)
            p.drawRoundedRect(QRectF(self.PAD, ry, w - self.PAD * 2.0, self.row_h), RADII["sm"] + 1, RADII["sm"] + 1)

        # Gliding highlight pill
        if self._pill_alpha > 0.01:
            pc = QColor(self._pill_col)
            pc.setAlphaF(self._pill_alpha)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(pc)
            p.drawRoundedRect(QRectF(self.PAD, self._pill_y, w - self.PAD * 2.0, self.row_h), RADII["sm"] + 1, RADII["sm"] + 1)

        # Draw option text + optional tag + checkmark
        tfm = QFontMetrics(self._tag_font)
        for i, opt in enumerate(opts):
            ry = self.PAD + i * self.step
            is_sel = i == sel_idx
            is_act = i == self._active_idx
            row_r = QRectF(self.PAD, ry, w - self.PAD * 2.0, self.row_h)

            if opt.disabled:
                p.setOpacity(0.4)
            else:
                p.setOpacity(1.0)

            right_edge = row_r.right() - 8.0
            if is_sel:
                cx = right_edge - 6.0
                cy = row_r.center().y()
                chk_col = QColor(PALETTE["brand_sand"] if is_act else self._check_col)
                p.setPen(QPen(chk_col, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawLine(QPointF(cx - 3.8, cy + 0.2), QPointF(cx - 1.1, cy + 3.0))
                p.drawLine(QPointF(cx - 1.1, cy + 3.0), QPointF(cx + 3.8, cy - 2.8))
            right_edge -= 18.0

            if self.show_tags and opt.tag:
                tw = tfm.horizontalAdvance(opt.tag)
                p.setFont(self._tag_font)
                tc = QColor(PALETTE["text_secondary"] if is_act else self._tag_col)
                p.setPen(tc)
                p.drawText(QRectF(right_edge - tw - 2.0, ry, tw + 2.0, self.row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, opt.tag)
                right_edge -= tw + 10.0

            font = self._active_font if (is_sel or is_act) else self._font
            p.setFont(font)
            p.setPen(QColor(PALETTE["text_on_cyprus"]) if is_act else self._text)
            fm = QFontMetrics(font)
            label_w = max(20, int(right_edge - (row_r.left() + 10.0)))
            elided = fm.elidedText(opt.label, Qt.TextElideMode.ElideRight, label_w)
            p.drawText(QRectF(row_r.left() + 10.0, ry, float(label_w), self.row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        p.end()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.set_active_index(self._row_at_y(event.position().y()))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._row_at_y(event.position().y())
            if idx is not None:
                self.option_chosen.emit(idx)
                self.close()
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        opts = self.owner._options
        if not opts:
            super().keyPressEvent(event)
            return
        k = event.key()
        cur = self._active_idx if self._active_idx is not None else max(0, self.owner._selected_idx)
        if k == Qt.Key.Key_Down:
            nxt = min(len(opts) - 1, cur + 1)
            while nxt < len(opts) - 1 and opts[nxt].disabled:
                nxt += 1
            self.set_active_index(nxt)
            event.accept()
            return
        if k == Qt.Key.Key_Up:
            nxt = max(0, cur - 1)
            while nxt > 0 and opts[nxt].disabled:
                nxt -= 1
            self.set_active_index(nxt)
            event.accept()
            return
        if k == Qt.Key.Key_Home:
            self.set_active_index(0)
            event.accept()
            return
        if k == Qt.Key.Key_End:
            self.set_active_index(len(opts) - 1)
            event.accept()
            return
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if not opts[cur].disabled:
                self.option_chosen.emit(cur)
                self.close()
            event.accept()
            return
        if k == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        txt = event.text()
        if len(txt) == 1 and txt.isprintable():
            ch = txt.lower()
            n = len(opts)
            for off in range(1, n + 1):
                i = (cur + off) % n
                if not opts[i].disabled and opts[i].label.lower().startswith(ch):
                    self.set_active_index(i)
                    break
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:
        if self._anim_timer.isActive():
            self._anim_timer.stop()
        self.dismissed.emit()
        super().hideEvent(event)


class GlideSelect(QWidget):
    """Animated native Qt select trigger paired with `_GlideMenuPopup`."""

    changed = Signal(str, int)  # selected value, selected index

    def __init__(
        self,
        options: Sequence[Union[str, dict, GlideOption]],
        *,
        default_value: Optional[str] = None,
        placeholder: str = "Select...",
        size: str = "sm",
        show_tags: bool = True,
        menu_width: int = 168,
        aria_label: str = "Select",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._options: list[GlideOption] = []
        for o in options:
            if isinstance(o, GlideOption):
                self._options.append(o)
            elif isinstance(o, str):
                self._options.append(GlideOption(value=o, label=o))
            else:
                self._options.append(
                    GlideOption(
                        value=str(o["value"]),
                        label=str(o.get("label", o["value"])),
                        tag=str(o.get("tag", "")),
                        disabled=bool(o.get("disabled", False)),
                    )
                )

        self._placeholder = placeholder
        self._size_key = "md" if size == "md" else "sm"
        self._h = CONTROL_H[self._size_key]
        row_h = 28 if self._size_key == "md" else 25
        font_pt = 8 if self._size_key == "sm" else 9
        self._font = QFont("Segoe UI", font_pt, QFont.Weight.Medium)
        self._menu_min_width = menu_width

        self._selected_idx = 0 if self._options else -1
        if default_value is not None:
            for i, opt in enumerate(self._options):
                if opt.value == str(default_value):
                    self._selected_idx = i
                    break

        self._hovered = False
        self._open = False
        self._bound_combo: Optional[QComboBox] = None
        self._syncing_combo = False

        self._popup = _GlideMenuPopup(self, row_height=row_h, show_tags=show_tags, font_pt=font_pt)
        self._popup.option_chosen.connect(self._on_option_chosen)
        self._popup.dismissed.connect(self._on_popup_closed)

        self.setFixedHeight(self._h)
        self.setMinimumWidth(72)
        self.setSizePolicy(QSizePolicy.Policy.Expanding if self._size_key == "md" else QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(aria_label)

    # ------------------------------------------------------------------
    # Combo-box Drop-in Sync Factory
    # ------------------------------------------------------------------
    @classmethod
    def from_combo(
        cls,
        combo: QComboBox,
        *,
        tags: Optional[dict[str, str]] = None,
        size: str = "sm",
        menu_width: int = 168,
        aria_label: str = "Select",
        parent: Optional[QWidget] = None,
    ) -> "GlideSelect":
        """Wrap an existing QComboBox bidirectionally (hides raw combo, preserves all callers)."""
        opts: list[GlideOption] = []
        tags = tags or {}
        for i in range(combo.count()):
            data = combo.itemData(i)
            val = str(data) if data is not None else combo.itemText(i)
            lbl = combo.itemText(i)
            tag = tags.get(val, tags.get(lbl, ""))
            opts.append(GlideOption(value=val, label=lbl, tag=tag))
        cur_data = combo.currentData()
        cur_val = str(cur_data) if cur_data is not None else combo.currentText()
        widget = cls(opts, default_value=cur_val, size=size, show_tags=bool(tags), menu_width=menu_width, aria_label=aria_label, parent=parent or combo.parentWidget())
        widget.bind_combo_box(combo)
        combo.setVisible(False)
        return widget

    def bind_combo_box(self, combo: QComboBox) -> None:
        self._bound_combo = combo

        def _on_combo_idx(idx: int) -> None:
            if self._syncing_combo or idx < 0 or idx >= len(self._options):
                return
            self._syncing_combo = True
            self._selected_idx = idx
            self.update()
            self._syncing_combo = False

        combo.currentIndexChanged.connect(_on_combo_idx)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def value(self) -> str:
        if 0 <= self._selected_idx < len(self._options):
            return self._options[self._selected_idx].value
        return ""

    def current_text(self) -> str:
        if 0 <= self._selected_idx < len(self._options):
            return self._options[self._selected_idx].label
        return self._placeholder

    def current_index(self) -> int:
        return self._selected_idx

    def is_open(self) -> bool:
        return self._popup.isVisible()

    def popup_widget(self) -> _GlideMenuPopup:
        return self._popup

    def is_animating(self) -> bool:
        return self._popup.is_animating()

    def set_value(self, value: str, *, emit_signal: bool = False) -> None:
        for i, opt in enumerate(self._options):
            if opt.value == str(value):
                self._select_index(i, emit_signal=emit_signal)
                return

    def open_menu(self) -> None:
        if not self.isEnabled() or not self._options:
            return
        self._open = True
        tl = self.mapToGlobal(QPoint(0, 0))
        self._popup.open_for(QRectF(tl.x(), tl.y(), self.width(), self.height()), self._options, self._selected_idx)
        self.update()

    def close_menu(self) -> None:
        if self._popup.isVisible():
            self._popup.close()

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self._font)
        max_tw = max((fm.horizontalAdvance(o.label) for o in self._options), default=60)
        return QSize(max(78, min(280, max_tw + 38)), self._h)

    # ------------------------------------------------------------------
    # Selection & Sync
    # ------------------------------------------------------------------
    def _select_index(self, idx: int, *, emit_signal: bool = True) -> None:
        if idx < 0 or idx >= len(self._options) or self._options[idx].disabled:
            return
        changed = idx != self._selected_idx
        self._selected_idx = idx
        self.update()
        if self._bound_combo is not None and not self._syncing_combo:
            self._syncing_combo = True
            self._bound_combo.setCurrentIndex(idx)
            self._syncing_combo = False
        if emit_signal and changed:
            self.changed.emit(self._options[idx].value, idx)

    def _on_option_chosen(self, idx: int) -> None:
        self._select_index(idx, emit_signal=True)
        self.setFocus()

    def _on_popup_closed(self) -> None:
        self._open = False
        self.update()

    # ------------------------------------------------------------------
    # Painting & Events
    # ------------------------------------------------------------------
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            p.setOpacity(0.45)

        bg = QColor(PALETTE["bg_hover"] if (self._hovered or self._open) else PALETTE["bg_canvas"])
        border = QColor(PALETTE["accent"] if (self.hasFocus() or self._open) else (PALETTE["border_strong"] if self._hovered else PALETTE["border"]))
        p.setBrush(bg)
        p.setPen(QPen(border, 1.0))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), RADII["md"], RADII["md"])

        # Selected text
        p.setFont(self._font)
        is_empty = self._selected_idx < 0
        p.setPen(QColor(PALETTE["text_muted"] if is_empty else PALETTE["text_primary"]))
        fm = QFontMetrics(self._font)
        avail_w = max(20, self.width() - 32)
        elided = fm.elidedText(self.current_text(), Qt.TextElideMode.ElideRight, avail_w)
        p.drawText(QRectF(9.0, 0.0, float(avail_w), float(self.height())), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        # Rotating chevron (points up when open)
        cx = self.width() - 13.0
        cy = self.height() / 2.0
        p.setPen(QPen(QColor(PALETTE["brand_sand"] if self._open else PALETTE["text_secondary"]), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if self._open:
            p.drawLine(QPointF(cx - 3.4, cy + 1.6), QPointF(cx, cy - 1.8))
            p.drawLine(QPointF(cx, cy - 1.8), QPointF(cx + 3.4, cy + 1.6))
        else:
            p.drawLine(QPointF(cx - 3.4, cy - 1.6), QPointF(cx, cy + 1.8))
            p.drawLine(QPointF(cx, cy + 1.8), QPointF(cx + 3.4, cy - 1.6))
        p.end()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.setCursor(Qt.CursorShape.PointingHandCursor if self.isEnabled() else Qt.CursorShape.ArrowCursor)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            if self._open:
                self.close_menu()
            else:
                self.open_menu()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space, Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.open_menu()
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:
        if self._popup.isVisible():
            self._popup.close()
        super().hideEvent(event)
