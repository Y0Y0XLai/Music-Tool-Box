"""Zero-dependency vector icon factory rendered purely with QPainter."""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def _pen(color_hex: str, width: float = 1.65) -> QPen:
    pen = QPen(QColor(color_hex))
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _draw_glyph(p: QPainter, name: str, color_hex: str) -> None:
    p.setPen(_pen(color_hex))
    p.setBrush(Qt.BrushStyle.NoBrush)

    if name == "search":
        p.drawEllipse(QRectF(4.0, 4.0, 12.0, 12.0))
        p.drawLine(QPointF(14.5, 14.5), QPointF(20.0, 20.0))

    elif name == "music":
        p.drawEllipse(QRectF(4.0, 15.0, 4.8, 4.2))
        p.drawEllipse(QRectF(14.0, 13.5, 4.8, 4.2))
        p.drawLine(QPointF(8.8, 17.0), QPointF(8.8, 5.5))
        p.drawLine(QPointF(18.8, 15.5), QPointF(18.8, 4.0))
        p.drawLine(QPointF(8.8, 5.5), QPointF(18.8, 4.0))

    elif name == "folder":
        path = QPainterPath()
        path.moveTo(3.0, 6.5)
        path.lineTo(9.0, 6.5)
        path.lineTo(11.0, 8.5)
        path.lineTo(21.0, 8.5)
        path.lineTo(21.0, 18.5)
        path.lineTo(3.0, 18.5)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "folder_open":
        path = QPainterPath()
        path.moveTo(3.0, 6.0)
        path.lineTo(8.5, 6.0)
        path.lineTo(10.5, 8.0)
        path.lineTo(19.5, 8.0)
        path.lineTo(19.5, 11.0)
        p.drawPath(path)
        poly = QPainterPath()
        poly.moveTo(3.0, 18.5)
        poly.lineTo(5.2, 11.0)
        poly.lineTo(21.5, 11.0)
        poly.lineTo(19.3, 18.5)
        poly.closeSubpath()
        p.drawPath(poly)

    elif name == "download":
        p.drawLine(QPointF(12.0, 4.0), QPointF(12.0, 15.0))
        p.drawLine(QPointF(8.0, 11.0), QPointF(12.0, 15.2))
        p.drawLine(QPointF(16.0, 11.0), QPointF(12.0, 15.2))
        path = QPainterPath()
        path.moveTo(4.0, 15.5)
        path.lineTo(4.0, 19.5)
        path.lineTo(20.0, 19.5)
        path.lineTo(20.0, 15.5)
        p.drawPath(path)

    elif name == "sidebar":
        p.drawRoundedRect(QRectF(3.5, 4.5, 17.0, 15.0), 2.5, 2.5)
        p.drawLine(QPointF(9.5, 4.5), QPointF(9.5, 19.5))

    elif name == "settings":
        cx, cy = 12.0, 12.0
        r_in, r_out = 6.2, 8.9
        teeth = 8
        path = QPainterPath()
        for i in range(teeth):
            base = (2.0 * math.pi * i) / teeth
            pts = (
                (r_in, base - 0.26),
                (r_out, base - 0.15),
                (r_out, base + 0.15),
                (r_in, base + 0.26),
            )
            for idx, (rad, ang) in enumerate(pts):
                px = cx + rad * math.cos(ang)
                py = cy + rad * math.sin(ang)
                if i == 0 and idx == 0:
                    path.moveTo(px, py)
                else:
                    path.lineTo(px, py)
        path.closeSubpath()
        p.drawPath(path)
        p.drawEllipse(QPointF(cx, cy), 3.1, 3.1)

    elif name == "sliders":
        for y, knob_x in ((6.5, 9.0), (12.0, 15.0), (17.5, 10.5)):
            p.drawLine(QPointF(4.0, y), QPointF(20.0, y))
            p.setBrush(QColor(color_hex))
            p.drawEllipse(QPointF(knob_x, y), 2.0, 2.0)
            p.setBrush(Qt.BrushStyle.NoBrush)

    elif name == "sun":
        p.drawEllipse(QPointF(12.0, 12.0), 4.0, 4.0)
        for dx, dy, ox, oy in (
            (0, -6.8, 0, -9.2),
            (0, 6.8, 0, 9.2),
            (-6.8, 0, -9.2, 0),
            (6.8, 0, 9.2, 0),
            (-4.8, -4.8, -6.5, -6.5),
            (4.8, -4.8, 6.5, -6.5),
            (-4.8, 4.8, -6.5, 6.5),
            (4.8, 4.8, 6.5, 6.5),
        ):
            p.drawLine(QPointF(12.0 + dx, 12.0 + dy), QPointF(12.0 + ox, 12.0 + oy))

    elif name == "moon":
        path = QPainterPath()
        path.moveTo(19.5, 13.8)
        path.cubicTo(17.5, 18.0, 12.4, 20.0, 8.2, 18.0)
        path.cubicTo(4.3, 16.2, 3.0, 11.4, 5.2, 7.6)
        path.cubicTo(6.6, 5.2, 9.2, 3.9, 11.8, 4.0)
        path.cubicTo(9.4, 6.5, 9.6, 10.6, 12.3, 13.0)
        path.cubicTo(14.2, 14.7, 17.0, 15.0, 19.5, 13.8)
        p.drawPath(path)

    elif name == "monitor":
        p.drawRoundedRect(QRectF(3.5, 4.5, 17.0, 11.5), 2.0, 2.0)
        p.drawLine(QPointF(12.0, 16.0), QPointF(12.0, 19.5))
        p.drawLine(QPointF(8.0, 19.5), QPointF(16.0, 19.5))

    elif name == "plus":
        p.drawLine(QPointF(12.0, 5.0), QPointF(12.0, 19.0))
        p.drawLine(QPointF(5.0, 12.0), QPointF(19.0, 12.0))

    elif name == "play":
        path = QPainterPath()
        path.moveTo(7.5, 5.5)
        path.lineTo(18.5, 12.0)
        path.lineTo(7.5, 18.5)
        path.closeSubpath()
        p.setBrush(QColor(color_hex))
        p.drawPath(path)

    elif name == "pause":
        p.drawLine(QPointF(9.0, 5.5), QPointF(9.0, 18.5))
        p.drawLine(QPointF(15.0, 5.5), QPointF(15.0, 18.5))

    elif name == "stop":
        p.setBrush(QColor(color_hex))
        p.drawRoundedRect(QRectF(6.5, 6.5, 11.0, 11.0), 1.8, 1.8)

    elif name == "refresh":
        p.drawArc(QRectF(4.5, 4.5, 15.0, 15.0), 35 * 16, 285 * 16)
        p.drawLine(QPointF(16.5, 5.0), QPointF(19.5, 8.2))
        p.drawLine(QPointF(19.5, 8.2), QPointF(15.8, 9.2))

    elif name == "trash":
        p.drawLine(QPointF(4.5, 6.5), QPointF(19.5, 6.5))
        p.drawLine(QPointF(9.5, 6.5), QPointF(9.5, 4.2))
        p.drawLine(QPointF(14.5, 6.5), QPointF(14.5, 4.2))
        p.drawLine(QPointF(9.5, 4.2), QPointF(14.5, 4.2))
        p.drawRoundedRect(QRectF(6.5, 6.5, 11.0, 13.0), 1.5, 1.5)
        p.drawLine(QPointF(10.0, 10.0), QPointF(10.0, 16.0))
        p.drawLine(QPointF(14.0, 10.0), QPointF(14.0, 16.0))

    elif name == "check":
        p.drawLine(QPointF(5.0, 12.5), QPointF(9.8, 17.2))
        p.drawLine(QPointF(9.8, 17.2), QPointF(19.0, 7.2))

    elif name == "copy":
        p.drawRoundedRect(QRectF(8.5, 8.5, 11.0, 11.0), 2.0, 2.0)
        path = QPainterPath()
        path.moveTo(6.0, 15.5)
        path.lineTo(4.5, 15.5)
        path.lineTo(4.5, 4.5)
        path.lineTo(15.5, 4.5)
        path.lineTo(15.5, 6.0)
        p.drawPath(path)

    elif name == "info":
        p.drawEllipse(QRectF(3.5, 3.5, 17.0, 17.0))
        p.drawLine(QPointF(12.0, 11.0), QPointF(12.0, 16.5))
        p.drawPoint(QPointF(12.0, 8.0))

    elif name == "keyboard":
        p.drawRoundedRect(QRectF(3.0, 6.0, 18.0, 12.0), 2.2, 2.2)
        for x in (6.5, 9.5, 12.5, 15.5, 17.5):
            p.drawPoint(QPointF(x, 10.0))
        p.drawLine(QPointF(7.5, 14.2), QPointF(16.5, 14.2))

    elif name == "palette":
        p.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
        for cx, cy in ((9.0, 9.0), (14.5, 8.8), (8.8, 14.2), (14.5, 14.2)):
            p.drawEllipse(QPointF(cx, cy), 1.3, 1.3)

    elif name == "shield":
        path = QPainterPath()
        path.moveTo(12.0, 3.8)
        path.lineTo(19.0, 6.8)
        path.lineTo(19.0, 12.2)
        path.cubicTo(19.0, 16.2, 15.8, 19.2, 12.0, 20.5)
        path.cubicTo(8.2, 19.2, 5.0, 16.2, 5.0, 12.2)
        path.lineTo(5.0, 6.8)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(9.0, 12.2), QPointF(11.2, 14.4))
        p.drawLine(QPointF(11.2, 14.4), QPointF(15.2, 9.8))

    elif name == "sparkles":
        p.drawLine(QPointF(12.0, 4.0), QPointF(12.0, 20.0))
        p.drawLine(QPointF(4.0, 12.0), QPointF(20.0, 12.0))
        p.drawLine(QPointF(7.5, 7.5), QPointF(16.5, 16.5))
        p.drawLine(QPointF(16.5, 7.5), QPointF(7.5, 16.5))

    elif name == "disc":
        p.drawEllipse(QRectF(3.5, 3.5, 17.0, 17.0))
        p.drawEllipse(QRectF(9.5, 9.5, 5.0, 5.0))

    elif name == "check_all":
        p.drawLine(QPointF(3.5, 12.5), QPointF(7.5, 16.5))
        p.drawLine(QPointF(7.5, 16.5), QPointF(14.5, 8.0))
        p.drawLine(QPointF(11.5, 16.5), QPointF(20.5, 8.0))

    elif name == "panel_right":
        p.drawRoundedRect(QRectF(3.5, 4.5, 17.0, 15.0), 2.5, 2.5)
        p.drawLine(QPointF(14.5, 4.5), QPointF(14.5, 19.5))

    elif name in ("volume_high", "volume_low", "volume_mute"):
        poly = QPainterPath()
        poly.moveTo(4.0, 9.5)
        poly.lineTo(8.0, 9.5)
        poly.lineTo(13.0, 5.5)
        poly.lineTo(13.0, 18.5)
        poly.lineTo(8.0, 14.5)
        poly.lineTo(4.0, 14.5)
        poly.closeSubpath()
        p.drawPath(poly)
        if name == "volume_high":
            p.drawArc(QRectF(14.0, 8.2, 4.0, 7.6), -55 * 16, 110 * 16)
            p.drawArc(QRectF(15.2, 5.5, 5.5, 13.0), -60 * 16, 120 * 16)
        elif name == "volume_low":
            p.drawArc(QRectF(14.0, 8.2, 4.0, 7.6), -55 * 16, 110 * 16)
        else:
            p.drawLine(QPointF(16.0, 9.5), QPointF(20.5, 14.5))
            p.drawLine(QPointF(20.5, 9.5), QPointF(16.0, 14.5))

    elif name == "arrow_up_circle":
        p.drawEllipse(QRectF(3.5, 3.5, 17.0, 17.0))
        p.drawLine(QPointF(12.0, 16.0), QPointF(12.0, 8.0))
        p.drawLine(QPointF(8.5, 11.5), QPointF(12.0, 8.0))
        p.drawLine(QPointF(15.5, 11.5), QPointF(12.0, 8.0))

    elif name == "x":
        p.drawLine(QPointF(6.5, 6.5), QPointF(17.5, 17.5))
        p.drawLine(QPointF(17.5, 6.5), QPointF(6.5, 17.5))

    elif name == "chevron_down":
        p.drawLine(QPointF(6.5, 9.5), QPointF(12.0, 15.0))
        p.drawLine(QPointF(12.0, 15.0), QPointF(17.5, 9.5))

    elif name == "chevron_right":
        p.drawLine(QPointF(9.5, 6.5), QPointF(15.0, 12.0))
        p.drawLine(QPointF(15.0, 12.0), QPointF(9.5, 17.5))

    elif name == "clock":
        p.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
        p.drawLine(QPointF(12.0, 7.5), QPointF(12.0, 12.0))
        p.drawLine(QPointF(12.0, 12.0), QPointF(15.2, 14.0))

    elif name == "terminal":
        p.drawRoundedRect(QRectF(3.5, 4.5, 17.0, 15.0), 2.5, 2.5)
        p.drawLine(QPointF(7.5, 9.5), QPointF(10.5, 12.0))
        p.drawLine(QPointF(10.5, 12.0), QPointF(7.5, 14.5))
        p.drawLine(QPointF(12.5, 14.5), QPointF(16.5, 14.5))

    elif name == "file_audio":
        path = QPainterPath()
        path.moveTo(5.5, 3.5)
        path.lineTo(14.0, 3.5)
        path.lineTo(18.5, 8.0)
        path.lineTo(18.5, 20.5)
        path.lineTo(5.5, 20.5)
        path.closeSubpath()
        p.drawPath(path)
        fold = QPainterPath()
        fold.moveTo(14.0, 3.5)
        fold.lineTo(14.0, 8.0)
        fold.lineTo(18.5, 8.0)
        p.drawPath(fold)
        p.drawEllipse(QRectF(9.0, 14.8, 3.4, 2.6))
        p.drawLine(QPointF(12.4, 16.0), QPointF(12.4, 11.2))
        p.drawLine(QPointF(12.4, 11.2), QPointF(15.2, 12.2))

    elif name == "folder_plus":
        path = QPainterPath()
        path.moveTo(3.0, 6.5)
        path.lineTo(9.0, 6.5)
        path.lineTo(11.0, 8.5)
        path.lineTo(21.0, 8.5)
        path.lineTo(21.0, 18.5)
        path.lineTo(3.0, 18.5)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(12.0, 11.2), QPointF(12.0, 16.0))
        p.drawLine(QPointF(9.6, 13.6), QPointF(14.4, 13.6))

    elif name == "queue":
        p.drawLine(QPointF(4.0, 6.5), QPointF(17.0, 6.5))
        p.drawLine(QPointF(4.0, 11.5), QPointF(13.0, 11.5))
        p.drawLine(QPointF(4.0, 16.5), QPointF(11.0, 16.5))
        p.drawLine(QPointF(17.0, 11.0), QPointF(17.0, 18.2))
        p.drawLine(QPointF(14.5, 15.6), QPointF(17.0, 18.2))
        p.drawLine(QPointF(19.5, 15.6), QPointF(17.0, 18.2))

    elif name == "app_window":
        p.drawRoundedRect(QRectF(3.5, 4.5, 17.0, 15.0), 2.5, 2.5)
        p.drawLine(QPointF(3.5, 9.0), QPointF(20.5, 9.0))
        p.drawPoint(QPointF(6.8, 6.8))
        p.drawPoint(QPointF(9.6, 6.8))

    elif name == "log_out":
        path = QPainterPath()
        path.moveTo(10.5, 4.5)
        path.lineTo(5.5, 4.5)
        path.lineTo(5.5, 19.5)
        path.lineTo(10.5, 19.5)
        p.drawPath(path)
        p.drawLine(QPointF(10.0, 12.0), QPointF(19.0, 12.0))
        p.drawLine(QPointF(15.5, 8.5), QPointF(19.0, 12.0))
        p.drawLine(QPointF(15.5, 15.5), QPointF(19.0, 12.0))


@lru_cache(maxsize=256)
def make_pixmap(name: str, color_hex: str, size: int = 18) -> QPixmap:
    """Render a crisp 2x-DPR QPixmap vector icon in `color_hex`."""
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(dpr)

    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    scale = size / 24.0
    painter.scale(scale, scale)
    _draw_glyph(painter, name, color_hex)
    painter.end()
    return pm


def make_icon(name: str, color_hex: str, size: int = 18) -> QIcon:
    """Return a QIcon wrapping a cached high-DPI QPixmap glyph."""
    return QIcon(make_pixmap(name, color_hex, size=size))


def load_rounded_icon_pixmap(icon_path: Path, size: int = 24, radius: int | None = None) -> QPixmap:
    """Load an app icon at HiDPI resolution and clip cleanly to rounded corners."""
    dpr = 2
    target_px = max(16, size * dpr)
    src = QPixmap(str(icon_path))
    if src.isNull() or src.width() < target_px:
        fallback = QIcon(str(icon_path)).pixmap(256, 256)
        if not fallback.isNull():
            src = fallback
    if src.isNull():
        return QPixmap()

    scaled = src.scaled(
        target_px,
        target_px,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    scaled.setDevicePixelRatio(1.0)

    out = QPixmap(target_px, target_px)
    out.fill(Qt.GlobalColor.transparent)
    out.setDevicePixelRatio(float(dpr))

    r = float(radius if radius is not None else max(4, round(size * 0.24)))
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(0.0, 0.0, float(size), float(size), r, r)
    painter.setClipPath(clip)
    painter.drawPixmap(
        QRectF(0.0, 0.0, float(size), float(size)),
        scaled,
        QRectF(0.0, 0.0, float(scaled.width()), float(scaled.height())),
    )
    painter.end()
    return out
