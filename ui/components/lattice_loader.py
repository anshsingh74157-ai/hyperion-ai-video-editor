"""
Native PySide6 recreation of @react-bits/LatticeLoader-JS-CSS.

Lightweight painted 3x3 / 4x4 cell lattice loader for genuine long-running tasks
(Gemini thinking, video analysis, media import, proxy generation, sequence previews,
and render queue stages).

States:
  - "idle":    no animation timer running (optionally hidden via hide_when_idle)
  - "working": animated cell wave + real elapsed-time counter (0.1s resolution)
  - "done":    static checkmark matrix + completion duration (timer stopped)
  - "error":   static X matrix + error message (timer stopped)

Timers stop automatically when status != "working" or when the widget is hidden.
"""

from __future__ import annotations

import math
import time
from typing import Optional

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui.theme import ANIM_DURATIONS_MS, PALETTE, is_reduced_motion_enabled


_PATTERNS: dict[str, dict[int, dict]] = {
    "arrow": {3: {"cells": [1, 2, 3, 0, 1, 2, 1, 2, 3], "loop": 7.2, "scale": 1.0, "lit": 0.62}},
    "dots": {3: {"cells": [0, 1, 2, 0, 1, 2, 0, 1, 2], "loop": 3.0, "scale": 2.4, "lit": 0.62}},
    "ripple": {3: {"cells": [2, 1, 2, 1, 0, 1, 2, 1, 2], "loop": 4.8, "scale": 1.5, "lit": 0.62}},
    "spiral": {3: {"cells": [0, 1, 2, 7, 8, 3, 6, 5, 4], "loop": 9.0, "scale": 1.2, "lit": 0.35}},
    "orbit": {
        3: {"cells": [0, 1, 2, 7, None, 3, 6, 5, 4], "loop": 8.0, "scale": 1.2, "lit": 0.62},
        4: {"cells": [0, 1, 2, 3, 11, None, None, 4, 10, None, None, 5, 9, 8, 7, 6], "loop": 6.0, "scale": 1.2, "lit": 0.45},
    },
    "snake": {
        3: {"cells": [0, 1, 2, 5, 4, 3, 6, 7, 8], "loop": 9.0, "scale": 1.0, "lit": 0.35},
        4: {"cells": [0, 1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11, 15, 14, 13, 12], "loop": 16.0, "scale": 1.0, "lit": 0.25},
    },
    "sweep": {4: {"cells": [0, 1, 2, 3, 1, 2, 3, 4, 2, 3, 4, 5, 3, 4, 5, 6], "loop": 5.0, "scale": 1.0, "lit": 0.45}},
    "spin": {4: {"cells": [0, 0, 1, 1, 0, 0, 1, 1, 3, 3, 2, 2, 3, 3, 2, 2], "loop": 4.0, "scale": 1.6, "lit": 0.35}},
    "rain": {4: {"cells": [0, 2, 1, 3, 1, 3, 2, 4, 2, 4, 3, 5, 3, 5, 4, 6], "loop": 4.0, "scale": 1.2, "lit": 0.35}},
    "pulse": {4: {"cells": [2, 1, 1, 2, 1, 0, 0, 1, 1, 0, 0, 1, 2, 1, 1, 2], "loop": 2.4, "scale": 2.5, "lit": 0.45}},
}

_MARKS = {
    3: {"done": {2, 3, 5, 7}, "error": {0, 2, 4, 6, 8}},
    4: {"done": {7, 8, 10, 13}, "error": {0, 3, 5, 6, 9, 10, 12, 15}},
}


def _fmt_elapsed(sec: float) -> str:
    ds = max(0, int(round(sec * 10.0)))
    if ds < 600:
        return f"{ds / 10.0:.1f}s"
    mins, rem = divmod(ds, 600)
    return f"{mins}m {rem / 10.0:.1f}s"


class LatticeLoader(QWidget):
    """Animated matrix status indicator strictly bound to real task state & elapsed time."""

    def __init__(
        self,
        *,
        pattern: str = "orbit",
        grid: int = 3,
        shape: str = "round",
        cell_size: int = 4,
        gap: int = 2,
        font_pt: int = 8,
        step_ms: int = ANIM_DURATIONS_MS["lattice_step"],
        idle_opacity: float = 0.16,
        show_timer: bool = True,
        hide_when_idle: bool = False,
        color: Optional[str] = None,
        done_color: Optional[str] = None,
        error_color: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._n = 4 if grid == 4 else 3
        pat_map = _PATTERNS.get(pattern, _PATTERNS["orbit"])
        default_key = "orbit" if self._n == 3 else "sweep"
        self._pat = pat_map.get(self._n) or _PATTERNS[default_key][self._n]
        self._marks = _MARKS[self._n]
        self._shape = shape
        self._cell = float(cell_size)
        self._gap = float(gap)
        self._idle_op = float(idle_opacity)
        self._show_timer = show_timer
        self._hide_when_idle = hide_when_idle

        self._step_sec = (max(20, step_ms) * float(self._pat["scale"])) / 1000.0
        self._cycle_sec = max(0.25, float(self._pat["loop"]) * self._step_sec)

        self._color = QColor(color or PALETTE["accent"])
        self._done_color = QColor(done_color or PALETTE["success_text"])
        self._error_color = QColor(error_color or PALETTE["danger"])
        self._text_color = QColor(PALETTE["text_secondary"])
        self._timer_color = QColor(PALETTE["text_muted"])

        self._font = QFont("Segoe UI", font_pt, QFont.Weight.DemiBold)
        self._mono_font = QFont("Cascadia Mono", max(7, font_pt - 1))

        self._status: str = "idle"
        self._label: str = ""
        self._started_at: float = 0.0
        self._elapsed_sec: float = 0.0
        self._phase_sec: float = 0.0
        self._last_tick: float = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._on_tick)

        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(max(18, int(math.ceil(self._grid_px() + 6))))
        self.setAccessibleName("Task Progress Indicator")
        if self._hide_when_idle:
            self.setVisible(False)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def status(self) -> str:
        return self._status

    def label_text(self) -> str:
        return self._label

    def elapsed_seconds(self) -> float:
        return self._elapsed_sec

    def is_animating(self) -> bool:
        return self._timer.isActive()

    def set_status(self, status: str, label: str = "", *, elapsed_sec: Optional[float] = None) -> None:
        st = (status or "idle").lower()
        if st not in ("idle", "working", "done", "error"):
            st = "idle"
        prev = self._status
        self._status = st
        self._label = label

        if st == "working":
            if prev != "working":
                self._started_at = time.monotonic()
                self._elapsed_sec = 0.0 if elapsed_sec is None else float(elapsed_sec)
                self._phase_sec = 0.0
            elif elapsed_sec is not None:
                self._elapsed_sec = float(elapsed_sec)
            if self._hide_when_idle:
                self.setVisible(True)
            self._sync_timer()
        else:
            if elapsed_sec is not None:
                self._elapsed_sec = max(0.0, float(elapsed_sec))
            elif prev == "working" and self._started_at > 0.0:
                self._elapsed_sec = max(0.0, time.monotonic() - self._started_at)
            self._timer.stop()
            if st == "idle" and self._hide_when_idle:
                self.setVisible(False)

        self.setAccessibleDescription(f"{self._status}: {self._label}")
        self.updateGeometry()
        self.update()

    def start(self, label: str = "Working...") -> None:
        self.set_status("working", label)

    def finish(self, label: str = "Done", *, elapsed_sec: Optional[float] = None) -> None:
        self.set_status("done", label, elapsed_sec=elapsed_sec)

    def fail(self, label: str = "Failed", *, elapsed_sec: Optional[float] = None) -> None:
        self.set_status("error", label, elapsed_sec=elapsed_sec)

    def reset(self) -> None:
        self.set_status("idle", "", elapsed_sec=0.0)

    # ------------------------------------------------------------------
    # Sizing & Timer Hygiene
    # ------------------------------------------------------------------
    def _grid_px(self) -> float:
        return self._n * self._cell + (self._n - 1) * self._gap

    def sizeHint(self) -> QSize:
        gp = self._grid_px()
        w = gp
        if self._label:
            w += 7.0 + QFontMetrics(self._font).horizontalAdvance(self._label)
        if self._show_timer and self._status in ("working", "done", "error"):
            w += 6.0 + QFontMetrics(self._mono_font).horizontalAdvance(_fmt_elapsed(self._elapsed_sec))
        return QSize(int(math.ceil(w + 6.0)), max(18, int(math.ceil(gp + 6.0))))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _sync_timer(self) -> None:
        if self._status == "working" and self.isVisible():
            self._last_tick = time.monotonic()
            if not self._timer.isActive():
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()

    def _on_tick(self) -> None:
        if self._status != "working" or not self.isVisible():
            self._timer.stop()
            return
        now = time.monotonic()
        dt = max(0.0, min(0.25, now - self._last_tick))
        self._last_tick = now
        self._phase_sec += dt
        self._elapsed_sec = max(0.0, now - self._started_at)
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:
        if self._timer.isActive():
            self._timer.stop()
        super().hideEvent(event)

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------
    def _cell_opacity(self, unit: Optional[int]) -> float:
        if unit is None:
            return self._idle_op * 0.45
        if is_reduced_motion_enabled():
            # Gentle unified pulse without wave travel
            wave = 0.5 - 0.5 * math.cos(2.0 * math.pi * (self._phase_sec % 1.4) / 1.4)
            return self._idle_op + (0.72 - self._idle_op) * wave
        delay = float(unit) * self._step_sec
        pos = ((self._phase_sec - delay) % self._cycle_sec) / self._cycle_sec
        lit = float(self._pat.get("lit", 0.62))
        peak_start = 0.18 * (lit / 0.62)
        peak_end = 0.42 * (lit / 0.62)
        fade_end = lit
        if pos < peak_start:
            t = pos / max(0.01, peak_start)
            return self._idle_op + (1.0 - self._idle_op) * t
        if pos <= peak_end:
            return 1.0
        if pos < fade_end:
            t = (pos - peak_end) / max(0.01, fade_end - peak_end)
            return 1.0 - (1.0 - self._idle_op) * t
        return self._idle_op

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        gp = self._grid_px()
        gx0 = 2.0
        gy0 = (self.height() - gp) / 2.0
        rad = self._cell / 2.0 if self._shape == "round" else max(1.0, self._cell * 0.25)

        p.setPen(Qt.PenStyle.NoPen)
        cells = self._pat["cells"]
        for i in range(self._n * self._n):
            row, col = divmod(i, self._n)
            rect = QRectF(gx0 + col * (self._cell + self._gap), gy0 + row * (self._cell + self._gap), self._cell, self._cell)
            if self._status == "working":
                c = QColor(self._color)
                c.setAlphaF(self._cell_opacity(cells[i]))
            elif self._status == "done":
                c = QColor(self._done_color)
                c.setAlphaF(1.0 if i in self._marks["done"] else self._idle_op * 0.85)
            elif self._status == "error":
                c = QColor(self._error_color)
                c.setAlphaF(1.0 if i in self._marks["error"] else self._idle_op * 0.85)
            else:
                c = QColor(self._text_color)
                c.setAlphaF(self._idle_op)
            p.setBrush(c)
            p.drawRoundedRect(rect, rad, rad)

        x = gx0 + gp + 7.0
        if self._label:
            p.setFont(self._font)
            if self._status == "done":
                p.setPen(self._done_color)
            elif self._status == "error":
                p.setPen(self._error_color)
            else:
                p.setPen(self._text_color if self._status != "idle" else self._timer_color)
            tw = QFontMetrics(self._font).horizontalAdvance(self._label)
            p.drawText(QRectF(x, 0.0, tw + 2.0, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._label)
            x += tw + 6.0

        if self._show_timer and self._status in ("working", "done", "error"):
            p.setFont(self._mono_font)
            p.setPen(self._timer_color)
            t_str = _fmt_elapsed(self._elapsed_sec)
            mw = QFontMetrics(self._mono_font).horizontalAdvance(t_str)
            p.drawText(QRectF(x, 0.0, mw + 2.0, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, t_str)

        p.end()
