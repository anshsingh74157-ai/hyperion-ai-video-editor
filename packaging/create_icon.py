"""Generate a crisp multi-resolution .ico studio icon using PySide6 QPainter."""

from __future__ import annotations

import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF


def _render_icon_png(size: int) -> bytes:
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    margin = size * 0.06
    rect = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    rad = size * 0.20

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#182235"))
    grad.setColorAt(1.0, QColor("#0d1118"))
    p.setBrush(grad)
    p.setPen(QPen(QColor("#3b82f6"), max(1.5, size * 0.04)))
    p.drawRoundedRect(rect, rad, rad)

    # Timeline accent bar at bottom
    bar_y = size * 0.74
    bar_h = max(2.0, size * 0.08)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#22d3ee"))
    p.drawRoundedRect(QRectF(size * 0.22, bar_y, size * 0.28, bar_h), bar_h * 0.4, bar_h * 0.4)
    p.setBrush(QColor("#60a5fa"))
    p.drawRoundedRect(QRectF(size * 0.54, bar_y, size * 0.24, bar_h), bar_h * 0.4, bar_h * 0.4)

    # Play triangle centerpiece
    tri = QPolygonF(
        [
            QPointF(size * 0.37, size * 0.25),
            QPointF(size * 0.71, size * 0.46),
            QPointF(size * 0.37, size * 0.67),
        ]
    )
    path = QPainterPath()
    path.addPolygon(tri)
    p.setBrush(QColor("#f8fafc"))
    p.drawPath(path)
    p.end()

    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def generate_ico(output_path: Path) -> Path:
    app = QGuiApplication.instance() or QGuiApplication([])
    _ = app
    sizes = [16, 32, 48, 64, 128, 256]
    png_blobs = [(sz, _render_icon_png(sz)) for sz in sizes]

    count = len(png_blobs)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries = []
    data_chunks = []
    for sz, blob in png_blobs:
        dim_byte = 0 if sz >= 256 else sz
        entry = struct.pack("<BBBBHHII", dim_byte, dim_byte, 0, 0, 1, 32, len(blob), offset)
        entries.append(entry)
        data_chunks.append(blob)
        offset += len(blob)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(header + b"".join(entries) + b"".join(data_chunks))
    return output_path


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "app_icon.ico"
    generate_ico(out)
    print(f"Generated icon: {out} ({out.stat().st_size} bytes)")
