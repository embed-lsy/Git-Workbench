"""The opening animation: a commit graph lights up, collapses into the app mark and uncovers the main window."""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot, sqrt

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QApplication

from .collaboration import AGENT_ROLE_COLORS, FIXED_ROLE_COLORS
from .icons import MARK_INK, MARK_NODES, MARK_STROKES, mark_tile_gradient, mark_tile_path
from .motion import animations_allowed
from .widgets import WaveBackground

BOOT_SETTING = "app/bootAnimation"
TOTAL_MS = 1900  # from the first streak to the main window being uncovered
REVEAL_MS = 1600  # the stage starts to uncover the main window

_LANE_GAP = 34  # pixels between two lanes of the graph
_MARK_SIZE = 112  # edge of the app mark in the centre of the stage
_FOLD_START = 660  # the lit graph starts to collapse into the centre
_FOLD_END = 940
_MARK_AT = 920  # the app mark pops up where the graph collapsed
_GLYPH_AT = 980  # the branch is drawn onto the mark
_TITLE_AT = 1160

_TRAVEL = 540  # ms the head of the trunk takes from the first to the last commit
_TRAVEL_SHORT = 180  # travel time left for a short line
_LINEAR = 0.35  # part of a head's speed that stays; the rest eases out
_TAIL = 260  # pixels behind a head over which its line brightens towards it
_TRAIL = 0.58  # opacity a line keeps once its head has passed
_HEAD_FADE = 220  # ms a head keeps glowing after it arrived
_NODE_POP = 180  # ms a commit takes to pop up
_NODE_WAVE = 420  # ms the ring around a new commit widens
_GHOSTS = (1.0, 0.42, 0.2)  # weight of the collapsing graph and of its two afterimages
_GHOST_LAG = 0.06  # share of the collapse an afterimage trails behind
_POP_MS = 340  # ms the app mark takes to pop up
_WAVE_MS = 520  # ms the shockwave of the mark takes to fade
_STROKES = (0, 120)  # ms after _GLYPH_AT when each stroke of the branch sets out
_STROKE_MS = 200
_TITLE_MS = 280
_SKIP_SHARE = 0.6  # part of the uncovering that is left out when the animation is skipped

# A commit graph growing from left to right: the colour, its (column, lane) corners, the column of the
# trunk a line branches off and how many ms after the trunk it sets out.
_ROUTES = (
    (FIXED_ROLE_COLORS["mine"], ((0, 2), (1, 2), (2, 2), (3, 2), (4, 2), (5, 2), (6, 2)), None, 0),
    (AGENT_ROLE_COLORS[1], ((0, 1), (1, 1), (2, 2)), None, 40),
    (AGENT_ROLE_COLORS[2], ((0, 3), (1, 3), (2, 4), (3, 4), (4, 2)), None, 90),
    (AGENT_ROLE_COLORS[0], ((2, 2), (3, 0), (4, 0), (5, 2)), 2, 0),
    (AGENT_ROLE_COLORS[3], ((4, 2), (5, 4), (6, 4)), 4, 0),
)


def boot_animation_enabled(settings) -> bool:
    """Whether the user asked for the opening animation."""
    if settings is None:
        return True
    return settings.value(BOOT_SETTING, True, type=bool)


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def _ease(step: float) -> float:
    """Fast start, gentle stop; the curve the page reveal uses as well."""
    return 1 - (1 - _clamp(step)) ** 3


def _ease_out_back(step: float) -> float:
    """Overshoots its target a little and settles on it."""
    rest = _clamp(step) - 1
    return 1 + 2.70158 * rest ** 3 + 1.70158 * rest ** 2


def _covered(time: float) -> float:
    """Part of a line covered by a head after this share of its travel time."""
    return _LINEAR * time + (1 - _LINEAR) * (1 - (1 - time) ** 2)


def _spent(part: float) -> float:
    """Share of the travel time a head needs to cover this part of its line."""
    return 1 - (-_LINEAR + sqrt(_LINEAR ** 2 + 4 * (1 - _LINEAR) * (1 - part))) / (2 * (1 - _LINEAR))


def _veiled(color: QColor, alpha: int) -> QColor:
    return QColor(color.red(), color.green(), color.blue(), alpha)


def _reveal(time: float) -> float:
    return _clamp((time - REVEAL_MS) / (TOTAL_MS - REVEAL_MS))


def _births() -> tuple[float, ...]:
    """When each node of the mark appears: as soon as the stroke through it has reached it."""
    result = []
    for x, y in MARK_NODES:
        for index, ((ax, ay), (bx, by)) in enumerate(MARK_STROKES):
            dx, dy = bx - ax, by - ay
            part = ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)
            if 0 <= part <= 1 and abs((x - ax) * dy - (y - ay) * dx) < 1e-6:
                result.append(_GLYPH_AT + _STROKES[index] + (1 - (1 - part) ** (1 / 3)) * _STROKE_MS)
                break
        else:
            result.append(_GLYPH_AT + _STROKES[-1] + _STROKE_MS)
    return tuple(result)


_BIRTHS = _births()


@dataclass(frozen=True)
class _Line:
    color: QColor
    corners: tuple[QPointF, ...]
    lengths: tuple[float, ...]  # distance from the start to each corner
    length: float
    start: float  # ms after the animation began
    travel: float  # ms the head takes from the first to the last corner


@dataclass(frozen=True)
class _Commit:
    color: QColor
    place: QPointF
    reached: float  # ms after the animation began


def _layout(width: float, height: float) -> tuple[tuple[_Line, ...], tuple[_Commit, ...]]:
    """Places the graph on a stage of this size: five lanes around the centre, seven columns across."""
    column = min(150.0, max(92.0, width / 9.5))  # distance between two columns
    middle_x, middle_y = width / 2, height / 2
    placed = []
    for _color, corners, _fork, _delay in _ROUTES:
        points = tuple(QPointF(middle_x + (x - 3) * column, middle_y + (lane - 2) * _LANE_GAP) for x, lane in corners)
        lengths = [0.0]
        for a, b in zip(points, points[1:]):
            lengths.append(lengths[-1] + hypot(b.x() - a.x(), b.y() - a.y()))
        placed.append((points, lengths))

    trunk = placed[0][1][-1]
    lines = []
    for (color, _corners, fork, delay), (points, lengths) in zip(_ROUTES, placed):
        travel = _TRAVEL_SHORT + (_TRAVEL - _TRAVEL_SHORT) * lengths[-1] / trunk
        start = delay if fork is None else lines[0].start + _spent(fork * column / trunk) * lines[0].travel
        lines.append(_Line(QColor(color), points, tuple(lengths), lengths[-1], start, travel))
    commits = tuple(_Commit(line.color, point, line.start + _spent(reach / line.length) * line.travel)
                    for line in lines for point, reach in zip(line.corners, line.lengths))
    return tuple(lines), commits


def _paint_line(painter: QPainter, line: _Line, time: float) -> None:
    reach = _covered(_clamp((time - line.start) / line.travel)) * line.length
    if reach <= 0:
        return
    points = QPolygonF([line.corners[0]])
    for index in range(1, len(line.corners)):
        a, b = line.corners[index - 1], line.corners[index]
        if line.lengths[index] <= reach:
            points.append(b)
        else:
            points.append(a + (b - a) * ((reach - line.lengths[index - 1]) / (line.lengths[index] - line.lengths[index - 1])))
            break
    head = points.last()
    glow = 1.0 - _clamp((time - line.start - line.travel) / _HEAD_FADE)
    for width, strength in ((9, 0.2), (2.4, 1.0)):
        fade = QLinearGradient(head.x() - _TAIL, head.y(), head.x(), head.y())
        fade.setColorAt(0, _veiled(line.color, round(_TRAIL * strength * 255)))
        fade.setColorAt(1, _veiled(line.color, round((_TRAIL + (1 - _TRAIL) * glow) * strength * 255)))
        painter.setPen(QPen(QBrush(fade), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPolyline(points)
    if glow > 0:
        halo = QRadialGradient(head, 20)
        halo.setColorAt(0, QColor(255, 255, 255, round(235 * glow)))
        halo.setColorAt(0.4, _veiled(line.color, round(140 * glow)))
        halo.setColorAt(1, _veiled(line.color, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(head, 20, 20)


def _paint_commit(painter: QPainter, commit: _Commit, time: float) -> None:
    age = time - commit.reached
    if age < 0:
        return
    size = 5 * _ease_out_back(age / _NODE_POP)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(commit.color)
    painter.drawEllipse(commit.place, size, size)
    painter.setBrush(QColor(255, 255, 255, 215))
    painter.drawEllipse(commit.place, size * 0.42, size * 0.42)
    wave = age / _NODE_WAVE
    if wave < 1:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(_veiled(commit.color, round(170 * (1 - wave))), 1.6))
        radius = 5 + 22 * _ease(wave)
        painter.drawEllipse(commit.place, radius, radius)


def _paint_graph(painter: QPainter, width: float, height: float, time: float) -> None:
    lines, commits = _layout(width, height)
    centre = QPointF(width / 2, height / 2)
    fold = (time - _FOLD_START) / (_FOLD_END - _FOLD_START)
    for afterimage in range(len(_GHOSTS) - 1, -1, -1):
        progress = _clamp(fold - afterimage * _GHOST_LAG)
        if progress >= 1 or (afterimage and not progress):
            continue
        painter.save()
        shrink = 1 - progress * progress  # a slow start, then everything rushes into the centre
        painter.translate(centre)
        painter.scale(shrink, shrink)
        painter.translate(-centre)
        painter.setOpacity(_GHOSTS[afterimage] * (1 - progress))
        for line in lines:
            _paint_line(painter, line, time)
        for commit in commits:
            _paint_commit(painter, commit, time)
        painter.restore()
    if 0 < fold < 1:
        radius = (2 + 9 * fold) * 4
        core = QRadialGradient(centre, radius)
        core.setColorAt(0, QColor(255, 244, 236, round(255 * fold)))
        core.setColorAt(0.25, QColor(255, 190, 150, round(170 * fold)))
        core.setColorAt(1, QColor(255, 160, 120, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(core)
        painter.drawEllipse(centre, radius, radius)


def _paint_mark(painter: QPainter, width: float, height: float, time: float) -> None:
    since = time - _MARK_AT
    centre = QPointF(width / 2, height / 2)
    for lag, strength in ((0, 170), (80, 90)):
        wave = (since - lag) / _WAVE_MS
        if 0 < wave < 1:
            radius = _MARK_SIZE * (0.3 + 2.3 * _ease(wave))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 214, 196, round(strength * (1 - wave))), 2.5 - 1.5 * wave))
            painter.drawEllipse(centre, radius, radius)
    scale = (0.45 + 0.55 * _ease_out_back(since / _POP_MS)) * (1 + 0.05 * _reveal(time)) * _MARK_SIZE / 64
    painter.save()
    painter.translate(centre)
    painter.scale(scale, scale)
    painter.translate(-32, -32)
    painter.setOpacity(_clamp(since / 110))
    light = QRadialGradient(32, 32, 56)
    light.setColorAt(0, QColor(255, 170, 130, 110))
    light.setColorAt(1, QColor(255, 150, 110, 0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(light)
    painter.drawEllipse(QPointF(32, 32), 56, 56)
    painter.fillPath(mark_tile_path(), mark_tile_gradient())
    ink = QColor(MARK_INK)
    painter.setPen(QPen(ink, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for index, ((ax, ay), (bx, by)) in enumerate(MARK_STROKES):
        step = _ease((since - (_GLYPH_AT - _MARK_AT) - _STROKES[index]) / _STROKE_MS)
        if step > 0:
            start, end = QPointF(ax, ay), QPointF(bx, by)
            painter.drawLine(start, start + (end - start) * step)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(ink)
    for (x, y), born in zip(MARK_NODES, _BIRTHS):
        if time >= born:
            size = 4.8 * _ease_out_back((time - born) / _NODE_POP)
            painter.drawEllipse(QPointF(x, y), size, size)
    painter.restore()


def _paint_title(painter: QPainter, width: float, height: float, time: float, title: str) -> None:
    step = _clamp((time - _TITLE_AT) / _TITLE_MS)
    if step <= 0 or not title:
        return
    shown = _ease(step)
    push = 1 + 0.05 * _reveal(time)
    painter.save()
    painter.translate(width / 2, height / 2)
    painter.scale(push, push)
    painter.translate(-width / 2, -height / 2)
    font = painter.font()
    font.setPointSizeF(23)
    font.setWeight(QFont.Weight.DemiBold)
    font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 100 + 30 * (1 - shown))
    painter.setFont(font)
    painter.setOpacity(shown)
    painter.setPen(QColor("#e9eef8"))
    top = height / 2 + _MARK_SIZE * 0.55 + 10 * (1 - shown)
    painter.drawText(QRectF(0, top, width, 46), Qt.AlignmentFlag.AlignCenter, title)
    painter.restore()


def _paint_scene(painter: QPainter, width: float, height: float, time: float, title: str) -> None:
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    if time < _FOLD_END:
        _paint_graph(painter, width, height, time)
    if time >= _MARK_AT:
        _paint_mark(painter, width, height, time)
        _paint_title(painter, width, height, time, title)


class _Stage(WaveBackground):
    """The surface the animation is painted on. It keeps the animated background of the main window,
    so the window seems to emerge from the stage."""

    skipped = Signal()

    def __init__(self, title: str):
        super().__init__()
        self.title = title
        self.time = 0
        self.setWindowFlags(Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def advance(self, time: float) -> None:
        self.time = time
        self.update()

    def mousePressEvent(self, event):
        self.skipped.emit()

    def keyPressEvent(self, event):
        self.skipped.emit()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        _paint_scene(painter, self.width(), self.height(), self.time, self.title)
        painter.end()


class BootAnimation(QObject):
    """Covers the main window with a stage, plays the opening animation on it and uncovers the window.

    The window is shown first, hidden under the stage, so the stage takes exactly the place and size
    the window has."""

    def __init__(self, window, settings=None, *, enabled=None):
        super().__init__(window)
        self.window = window
        self.enabled = (boot_animation_enabled(settings) and animations_allowed()) if enabled is None else enabled
        self.stage: _Stage | None = None
        self._opened = None
        self.clock = QVariantAnimation(self)
        self.clock.setStartValue(0)
        self.clock.setEndValue(TOTAL_MS)
        self.clock.setDuration(TOTAL_MS)
        self.clock.valueChanged.connect(self._advance)
        self.clock.finished.connect(self._uncovered)

    def start(self, opened) -> None:
        """Shows the window; `opened` runs once the window is on screen."""
        if not self.enabled:
            self.window.show()
            QTimer.singleShot(0, opened)
            return
        self._opened = opened
        self.window.setWindowOpacity(0.0)
        self.window.show()
        QApplication.processEvents()  # the window system places the window before the stage covers it
        stage = self.stage = _Stage(self.window.windowTitle())
        stage.skipped.connect(self.skip)
        stage.setGeometry(self.window.frameGeometry())
        stage.show()
        QApplication.processEvents()
        self.window.setWindowOpacity(1.0)  # nobody sees it appear under the stage
        self.clock.start()

    def skip(self) -> None:
        """Ends the animation at once and uncovers the window."""
        if self.stage is not None:
            target = REVEAL_MS + round((TOTAL_MS - REVEAL_MS) * _SKIP_SHARE)
            self.clock.setCurrentTime(max(self.clock.currentTime(), target))

    def _advance(self, value):
        time = round(value)
        self.stage.advance(time)
        self.stage.setWindowOpacity(1 - _reveal(time))

    def _uncovered(self):
        stage, self.stage = self.stage, None
        stage.close()
        stage.deleteLater()
        self.window.activateWindow()
        self._opened()
