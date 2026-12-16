"""
Native PySide6 recreation of @react-bits/JellyRadio-JS-CSS.

Single-choice segmented radio strip using semi-rigid spring physics (swell, barge,
neighbor shrink, subtle squash/stretch jelly) painted smoothly inside one QWidget
so parent QLayouts never jitter or reflow during animations.
Timers stop immediately when springs settle or the widget is hidden.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Optional, Sequence, Union

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeyEvent, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui.theme import CONTROL_H, PALETTE, is_reduced_motion_enabled, make_studio_icon


@dataclass
class _SpringState:
    pos: float = 0.0
    vel: float = 0.0
    target: float = 0.0
    delay: float = 0.0

    def snap(self, value: float) -> None:
        self.pos = value
        self.target = value
        self.vel = 0.0
        self.delay = 0.0


@dataclass
class _ChipItem:
    value: str
    label: str
    icon: str = ""
    disabled: bool = False


_SIZES = {
    "sm": (CONTROL_H["sm"] - 4, 8, 9),   # total widget height = 26px exact
    "md": (CONTROL_H["md"] - 4, 8, 12),  # total widget height = 30px exact
    "lg": (CONTROL_H["lg"] - 4, 9, 15),  # total widget height = 34px exact
}


class JellyRadio(QWidget):
    """Animated segmented radio group with restrained spring physics and full keyboard support."""

    changed = Signal(str, int)  # selected value, selected index

    def __init__(
        self,
        items: Sequence[Union[str, dict]],
        *,
        default_value: Optional[str] = None,
        size: str = "sm",
        gap: int = 5,
        radius: int = 6,
        swell: float = 0.09,
        barge: float = 2.5,
        shrink: float = 0.03,
        jelly: float = 0.65,
        bounce: float = 0.22,
        stagger_ms: int = 18,
        stiffness: float = 520.0,
        chip_color: Optional[str] = None,
        active_color: Optional[str] = None,
        text_color: Optional[str] = None,
        active_text_color: Optional[str] = None,
        aria_label: str = "Options",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._items: list[_ChipItem] = []
        for it in items:
            if isinstance(it, str):
                self._items.append(_ChipItem(value=it, label=it))
            else:
                self._items.append(
                    _ChipItem(
                        value=str(it["value"]),
                        label=str(it.get("label", it["value"])),
                        icon=str(it.get("icon", "")),
                        disabled=bool(it.get("disabled", False)),
                    )
                )

        h, font_pt, pad_x = _SIZES.get(size, _SIZES["sm"])
        self._chip_h = float(h)
        self._font = QFont("Segoe UI", font_pt, QFont.Weight.DemiBold)
        self._pad_x = float(pad_x)
        self._gap = float(gap)
        self._radius = float(radius)
        self._swell = float(swell)
        self._barge = float(barge)
        self._shrink = float(shrink)
        self._jelly = float(jelly)
        self._bounce = float(bounce)
        self._stagger = float(stagger_ms) / 1000.0
        self._stiffness = float(stiffness)

        self._chip_bg = QColor(chip_color or PALETTE["bg_surface"])
        self._active_bg = QColor(active_color or PALETTE["cyprus"])
        self._text_col = QColor(text_color or PALETTE["text_secondary"])
        self._active_text_col = QColor(active_text_color or PALETTE["text_on_cyprus"])
        self._border_col = QColor(PALETTE["border_strong"])
        self._active_border_col = QColor(PALETTE["cyprus_border"] if not active_color else active_color)
        self._hover_overlay = QColor(PALETTE["brand_sand"])
        self._hover_overlay.setAlpha(24)

        self._active_idx = 0
        if default_value is not None:
            for i, it in enumerate(self._items):
                if it.value == default_value:
                    self._active_idx = i
                    break

        self._hovered_idx: int = -1
        self._pressed_idx: int = -1
        self._widths: list[float] = []
        self._base_rects: list[QRectF] = []
        self._sx: list[_SpringState] = [_SpringState(1.0, 0.0, 1.0) for _ in self._items]
        self._sy: list[_SpringState] = [_SpringState(1.0, 0.0, 1.0) for _ in self._items]
        self._tx: list[_SpringState] = [_SpringState(0.0, 0.0, 0.0) for _ in self._items]

        self._pad_outer_x = 6.0
        self._pad_outer_y = 4.0

        self._last_tick = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_tick)

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(aria_label)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._measure()
        self._apply_targets(self._active_idx, instant=True)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def value(self) -> str:
        return self._items[self._active_idx].value if self._items else ""

    def current_index(self) -> int:
        return self._active_idx

    def set_value(self, value: str, *, emit_signal: bool = False, animate: bool = False) -> None:
        for i, it in enumerate(self._items):
            if it.value == value:
                self._commit(i, instant=not animate, emit_signal=emit_signal)
                return

    def set_enabled_items(self, disabled_values: set[str]) -> None:
        for it in self._items:
            it.disabled = it.value in disabled_values
        self.update()

    def is_animating(self) -> bool:
        return self._timer.isActive()

    def sizeHint(self) -> QSize:
        total_w = sum(self._widths) + max(0, len(self._widths) - 1) * self._gap + self._pad_outer_x * 2.0
        return QSize(int(math.ceil(total_w)), int(math.ceil(self._chip_h + self._pad_outer_y * 2.0)))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    # ------------------------------------------------------------------
    # Geometry & Springs
    # ------------------------------------------------------------------
    def _measure(self) -> None:
        fm = QFontMetrics(self._font)
        self._widths = []
        for it in self._items:
            tw = float(fm.horizontalAdvance(it.label))
            ico_w = 17.0 if it.icon else 0.0
            self._widths.append(max(34.0, tw + ico_w + self._pad_x * 2.0))
        max_w = max(self._widths) if self._widths else 40.0
        self._pad_outer_x = math.ceil((max_w * self._swell * 1.15) / 2.0 + self._barge) + 2.0
        self._pad_outer_y = 2.0
        self._base_rects = []
        x = self._pad_outer_x
        y = self._pad_outer_y
        for w in self._widths:
            self._base_rects.append(QRectF(x, y, w, self._chip_h))
            x += w + self._gap
        target_h = int(self._chip_h + self._pad_outer_y * 2.0)
        self.setFixedHeight(target_h)
        self.updateGeometry()

    def _apply_targets(self, sel: int, *, instant: bool) -> None:
        if not self._items:
            return
        sel_w = self._widths[sel] if sel < len(self._widths) else 0.0
        push = (sel_w * self._swell) / 2.0 + self._barge
        use_instant = instant or is_reduced_motion_enabled() or not self.isVisible()
        for i in range(len(self._items)):
            on = i == sel
            far = abs(i - sel)
            direction = -1.0 if i < sel else (1.0 if i > sel else 0.0)
            tx_t = direction * push
            s_t = (1.0 + self._swell) if on else (1.0 - self._shrink)
            if use_instant:
                self._tx[i].snap(tx_t)
                self._sx[i].snap(s_t)
                self._sy[i].snap(s_t)
            else:
                delay = far * self._stagger
                self._tx[i].target = tx_t
                self._tx[i].delay = delay
                self._sx[i].target = s_t
                self._sx[i].delay = delay
                self._sy[i].target = s_t
                self._sy[i].delay = delay + 0.035 * self._jelly
        if use_instant:
            self._timer.stop()
            self.update()
        else:
            self._last_tick = time.monotonic()
            if not self._timer.isActive():
                self._timer.start()

    def _step_spring(self, st: _SpringState, k: float, mass: float, bounce: float, dt: float) -> bool:
        if st.delay > 0.0:
            st.delay = max(0.0, st.delay - dt)
            return True
        c = 2.0 * math.sqrt(k * mass) * max(0.18, 1.0 - bounce)
        force = -k * (st.pos - st.target) - c * st.vel
        st.vel += (force / mass) * dt
        st.pos += st.vel * dt
        if abs(st.pos - st.target) < 0.002 and abs(st.vel) < 0.015:
            st.pos = st.target
            st.vel = 0.0
            return False
        return True

    def _on_tick(self) -> None:
        now = time.monotonic()
        dt = max(0.001, min(0.032, now - self._last_tick))
        self._last_tick = now
        moving = False
        for i in range(len(self._items)):
            far = abs(i - self._active_idx)
            k = self._stiffness * (1.0 - 0.12 * min(far, 3))
            j = self._jelly
            if self._step_spring(self._tx[i], k, 0.9, self._bounce, dt):
                moving = True
            if self._step_spring(self._sx[i], k * (1.0 + 0.22 * j), max(0.5, 0.9 - 0.1 * j), min(0.75, self._bounce + 0.24 * j), dt):
                moving = True
            if self._step_spring(self._sy[i], k * (1.0 - 0.14 * j), 0.9 + 0.05 * j, self._bounce, dt):
                moving = True
        self.update()
        if not moving:
            self._timer.stop()

    def _commit(self, idx: int, *, instant: bool, emit_signal: bool = True) -> None:
        if not self.isEnabled() or idx < 0 or idx >= len(self._items):
            return
        if self._items[idx].disabled:
            return
        if idx == self._active_idx:
            return
        self._active_idx = idx
        self._apply_targets(idx, instant=instant)
        if emit_signal:
            self.changed.emit(self._items[idx].value, idx)

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not self.isEnabled():
            p.setOpacity(0.45)

        p.setFont(self._font)
        # Draw unselected chips first, selected chip last so swell stays crisp on top
        order = [i for i in range(len(self._items)) if i != self._active_idx] + [self._active_idx]
        for i in order:
            if i < 0 or i >= len(self._base_rects):
                continue
            it = self._items[i]
            base = self._base_rects[i]
            on = i == self._active_idx
            tx = self._tx[i].pos
            sx = self._sx[i].pos
            sy = self._sy[i].pos
            if i == self._pressed_idx:
                sx *= 0.97
                sy *= 0.97

            p.save()
            cx = base.center().x() + tx
            cy = base.center().y()
            p.translate(cx, cy)
            p.scale(sx, sy)
            r = QRectF(-base.width() / 2.0, -base.height() / 2.0, base.width(), base.height())

            if it.disabled:
                p.setOpacity(0.4)

            p.setBrush(self._active_bg if on else self._chip_bg)
            border_c = self._active_border_col if on else self._border_col
            if self.hasFocus() and on:
                border_c = QColor(PALETTE["accent"])
            p.setPen(QPen(border_c, 1.0))
            p.drawRoundedRect(r, self._radius, self._radius)

            if not on and i == self._hovered_idx and not it.disabled:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self._hover_overlay)
                p.drawRoundedRect(r, self._radius, self._radius)

            txt_c = self._active_text_col if on else (QColor(PALETTE["text_primary"]) if i == self._hovered_idx else self._text_col)
            x_cur = r.left() + self._pad_x
            if it.icon:
                ico = make_studio_icon(it.icon, color=txt_c.name(), size=13)
                ico.paint(p, int(x_cur), int(-6.5), 13, 13)
                x_cur += 17.0
            p.setPen(txt_c)
            p.drawText(
                QRectF(x_cur, r.top(), r.right() - x_cur - self._pad_x + 2.0, r.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter,
                it.label,
            )
            p.restore()
        p.end()

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------
    def _hit_index(self, pos: QPointF) -> int:
        for i, base in enumerate(self._base_rects):
            tx = self._tx[i].pos
            r = base.translated(tx, 0.0).adjusted(-2.0, -3.0, 2.0, 3.0)
            if r.contains(pos):
                return i
        return -1

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        idx = self._hit_index(event.position())
        if idx != self._hovered_idx:
            self._hovered_idx = idx
            valid = idx >= 0 and idx != self._active_idx and not self._items[idx].disabled
            self.setCursor(Qt.CursorShape.PointingHandCursor if valid else Qt.CursorShape.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered_idx != -1 or self._pressed_idx != -1:
            self._hovered_idx = -1
            self._pressed_idx = -1
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._hit_index(event.position())
            if idx >= 0 and not self._items[idx].disabled:
                self._pressed_idx = idx
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._pressed_idx >= 0:
            idx = self._hit_index(event.position())
            pressed = self._pressed_idx
            self._pressed_idx = -1
            if idx == pressed:
                self._commit(idx, instant=False)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._items:
            super().keyPressEvent(event)
            return
        n = len(self._items)

        def _step(start: int, direction: int) -> int:
            j = start
            for _ in range(n):
                j = (j + direction) % n
                if not self._items[j].disabled:
                    return j
            return self._active_idx

        k = event.key()
        if k in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self._commit(_step(self._active_idx, 1), instant=False)
            event.accept()
            return
        if k in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self._commit(_step(self._active_idx, -1), instant=False)
            event.accept()
            return
        if k == Qt.Key.Key_Home:
            self._commit(_step(-1, 1), instant=False)
            event.accept()
            return
        if k == Qt.Key.Key_End:
            self._commit(_step(n, -1), instant=False)
            event.accept()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event) -> None:
        if self._timer.isActive():
            self._timer.stop()
        super().hideEvent(event)
