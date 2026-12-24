import struct
import sys
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF


# Coordinates are in a 24-unit square so the same strokes work at every DPI.
_LINES = {
    "folder": (((3, 19), (3, 6), (9, 6), (11, 8), (21, 8), (21, 19), (3, 19)),),
    "remote": (((4, 12), (20, 12)), ((12, 4), (9, 8), (9, 16), (12, 20)),
               ((12, 4), (15, 8), (15, 16), (12, 20))),
    "push": (((12, 16), (12, 4)), ((7.5, 8.5), (12, 4), (16.5, 8.5)),
             ((4, 14.5), (4, 20), (20, 20), (20, 14.5))),
    "pull": (((12, 4), (12, 15)), ((7.5, 10.5), (12, 15), (16.5, 10.5)),
             ((4, 14.5), (4, 20), (20, 20), (20, 14.5))),
    "workspace": (((3, 5), (21, 5), (21, 19), (3, 19), (3, 5)),
                  ((3, 9), (21, 9)), ((9, 9), (9, 19))),
    "sidebar": (((3, 5), (21, 5), (21, 19), (3, 19), (3, 5)), ((9, 5), (9, 19))),
    "settings": (((10, 3), (14, 3), (14.8, 5.9), (17.1, 7.2), (20, 6.4), (22, 9.8),
                  (19.9, 12), (19.9, 14.3), (21, 16.4), (19, 19.8), (16.2, 19.1), (14, 20.3),
                  (13.8, 22), (10.2, 22), (9.6, 19.4), (7, 18), (4.6, 18.7), (2.5, 15.2),
                  (4.4, 13.3), (4.4, 10.7), (2.5, 8.6), (4.5, 5.3), (7.3, 6), (9.4, 4.8), (10, 3)),),
    "user": (((5, 20), (5, 17), (8, 14.5), (16, 14.5), (19, 17), (19, 20)),),
    "sound": (((3, 9), (7, 9), (12, 5), (12, 19), (7, 15), (3, 15), (3, 9)),
              ((15, 9), (17, 12), (15, 15)), ((18, 6), (21, 12), (18, 18))),
    "refresh": (((15.5, 3.5), (20, 5.5), (20, 11)), ((8.5, 20.5), (4, 18.5), (4, 13))),
    "history": (((4, 5), (4, 10), (9, 10)), ((12.5, 7.5), (12.5, 12), (15.5, 14))),
    "statistics": (((4, 4), (4, 20), (21, 20)), ((8, 17), (8, 12)), ((13, 17), (13, 8)),
                   ((18, 17), (18, 5))),
    "file": (((5, 21), (5, 3), (14, 3), (19, 8), (19, 21), (5, 21)),
             ((14, 3), (14, 8), (19, 8)), ((9, 12), (15, 12)), ((9, 16), (15, 16))),
    "files": (((7, 21), (7, 7), (15, 7), (19, 11), (19, 21), (7, 21)),
              ((4, 17), (4, 3), (13, 3)), ((15, 7), (15, 11), (19, 11))),
    "diff": (((4, 4), (4, 20)), ((20, 4), (20, 20)), ((8, 9), (16, 9)),
             ((12, 5), (12, 13)), ((8, 17), (16, 17))),
    "branch": (((8, 7), (8, 17)), ((16, 7), (16, 10.5), (12, 14), (8, 14))),
    "commit": (((3, 12), (8.5, 12)), ((15.5, 12), (21, 12))),
    "graph": (((6, 6), (6, 10)), ((6, 15), (6, 18)), ((17, 8), (17, 12), (12, 16), (6, 16))),
    "target": (((12, 2.5), (12, 6)), ((12, 18), (12, 21.5)), ((2.5, 12), (6, 12)), ((18, 12), (21.5, 12))),
    "plus": (((12, 4), (12, 20)), ((4, 12), (20, 12))),
    "switch": (((4, 8), (20, 8)), ((16, 4), (20, 8), (16, 12)),
               ((20, 16), (4, 16)), ((8, 12), (4, 16), (8, 20))),
    "merge": (((6, 7), (6, 10), (12, 15), (12, 18)), ((18, 7), (18, 10), (12, 15))),
    "trash": (((4, 6), (20, 6)), ((9, 6), (9, 3.5), (15, 3.5), (15, 6)),
              ((6, 6), (7.5, 20.5), (16.5, 20.5), (18, 6)), ((10, 10), (10.5, 17)), ((14, 10), (13.5, 17))),
    "restore": (((4, 5), (4, 10), (9, 10)), ((12.5, 7.5), (12.5, 12), (15.5, 14))),
    "check": (((5, 12.5), (10, 17.5), (19, 7)),),
    "close": (((6, 6), (18, 18)), ((18, 6), (6, 18))),
    "warning": (((12, 3), (22, 20), (2, 20), (12, 3)), ((12, 9), (12, 13.5)), ((12, 16.6), (12, 17))),
    "info": (((12, 11), (12, 16)), ((12, 7.5), (12, 8))),
    "details": (((3, 5), (21, 5), (21, 19), (3, 19), (3, 5)),
                ((7, 9), (10, 12), (7, 15)), ((13, 15), (17, 15))),
}
_CIRCLES = {
    "remote": ((12, 12, 8),),
    "settings": ((12, 12, 3.1),),
    "user": ((12, 8, 3.1),),
    "branch": ((8, 4.5, 2.25), (16, 4.5, 2.25), (8, 19.5, 2.25)),
    "commit": ((12, 12, 3.5),),
    "graph": ((6, 3.8, 2), (6, 12.5, 2), (6, 20.2, 2), (17, 5.6, 2)),
    "target": ((12, 12, 6),),
    "merge": ((6, 4.7, 2.2), (18, 4.7, 2.2), (12, 20.3, 2.2)),
    "info": ((12, 12, 8.5),),
}
_ARCS = {
    "refresh": ((18, 145), (198, 145)),
    "history": ((200, 300),),
    "restore": ((200, 300),),
}
_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


@lru_cache(maxsize=96)
def toolbar_icon(name: str, color: str = "#bfbfbf") -> QIcon:
    result = QIcon()
    for size in (16, 24, 32, 48):
        image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(size / 24, size / 24)
        painter.setPen(QPen(QColor(color), 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        for points in _LINES[name]:
            painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))
        for x, y, radius in _CIRCLES.get(name, ()):
            painter.drawEllipse(QPointF(x, y), radius, radius)
        for start, sweep in _ARCS.get(name, ()):
            painter.drawArc(QRectF(4, 4, 16, 16), start * 16, sweep * 16)
        painter.end()
        result.addPixmap(QPixmap.fromImage(image))
    return result


def file_icon(path: str) -> QIcon:
    color = {
        ".c": "#75beff", ".h": "#c5a5e5", ".cpp": "#75beff", ".hpp": "#c5a5e5",
        ".py": "#e8be6a", ".md": "#75beff", ".json": "#d4c27e",
        ".js": "#e8be6a", ".ts": "#75beff", ".toml": "#cf987d",
    }.get(Path(path).suffix.lower(), "#bfbfbf")
    return toolbar_icon("file", color)


# The branch on the app mark and the ink it is drawn with, in the tile's 64-unit square.
MARK_STROKES = (((20, 16), (45, 41)), ((28, 24), (28, 46)))
MARK_NODES = ((28, 24), (45, 41), (28, 46))
MARK_INK = "#fff9f0"


def mark_tile_path() -> QPainterPath:
    """The rounded tile behind the branch, in a 64-unit square."""
    tile = QPainterPath()
    tile.moveTo(27, 6)
    tile.quadTo(32, 1, 37, 6)
    tile.lineTo(58, 27)
    tile.quadTo(63, 32, 58, 37)
    tile.lineTo(37, 58)
    tile.quadTo(32, 63, 27, 58)
    tile.lineTo(6, 37)
    tile.quadTo(1, 32, 6, 27)
    tile.closeSubpath()
    return tile


def mark_tile_gradient() -> QLinearGradient:
    gradient = QLinearGradient(13, 9, 52, 56)
    gradient.setColorAt(0, QColor("#ff9461"))
    gradient.setColorAt(0.48, QColor("#f36b44"))
    gradient.setColorAt(1, QColor("#df472c"))
    return gradient


def _git_mark(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 64, size / 64)
    painter.fillPath(mark_tile_path(), mark_tile_gradient())
    ink = QColor(MARK_INK)
    painter.setPen(QPen(ink, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for (x1, y1), (x2, y2) in MARK_STROKES:
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(ink)
    for x, y in MARK_NODES:
        painter.drawEllipse(QPointF(x, y), 4.8, 4.8)
    painter.end()
    return image


@lru_cache(maxsize=1)
def application_icon() -> QIcon:
    result = QIcon()
    for size in _ICON_SIZES:
        result.addPixmap(QPixmap.fromImage(_git_mark(size)))
    return result


def write_windows_icon(path: Path) -> None:
    header = struct.pack("<HHH", 0, 1, len(_ICON_SIZES))
    offset = len(header) + 16 * len(_ICON_SIZES)
    frames = []
    entries = []
    for size in _ICON_SIZES:
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not _git_mark(size).save(buffer, "PNG"):
            raise RuntimeError("Unable to render the Windows app icon.")
        frame = bytes(buffer.data())
        dimension = size % 256
        entries.append(struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32, len(frame), offset))
        frames.append(frame)
        offset += len(frame)
    path.write_bytes(header + b"".join(entries) + b"".join(frames))


if __name__ == "__main__":
    write_windows_icon(Path(sys.argv[1]))
