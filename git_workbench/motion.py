from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, QVariantAnimation, Qt
from PySide6.QtWidgets import QApplication, QGraphicsEffect, QStyle, QWidget

BLOCK_MS = 220  # time one block takes to reach its place
STEP_MS = 40  # wait between two consecutive groups
TRAVEL = 10  # pixels a block rises while appearing


def animations_allowed() -> bool:
    """Whether the platform lets widgets animate, e.g. Windows keeps "Animation effects" turned on."""
    style = QApplication.style()
    return style is not None and style.styleHint(QStyle.StyleHint.SH_Widget_Animation_Duration) > 0


class _Entrance(QGraphicsEffect):
    """Paints the block see-through and a little below its place until progress reaches 1.

    The block is drawn once when its group starts; the frames in between only blend that image,
    so a large table or graph costs about the same as a small label."""

    def __init__(self):
        super().__init__()
        self.progress = 0.0
        self.snapshot = None

    def boundingRectFor(self, rect):
        return QRectF(rect).adjusted(0, 0, 0, TRAVEL)

    def draw(self, painter):
        if self.progress <= 0:
            return
        if self.snapshot is None:
            self.snapshot = self.sourcePixmap(
                Qt.CoordinateSystem.LogicalCoordinates, QPoint(), QGraphicsEffect.PixmapPadMode.NoPad,
            )
        painter.setOpacity(self.progress)
        painter.drawPixmap(QPoint(0, round((1 - self.progress) * TRAVEL)), self.snapshot)


class PageReveal(QObject):
    """Shows the blocks of a page group by group, the first group being the one to read first."""

    def __init__(self, parent=None, *, enabled=None):
        super().__init__(parent)
        self.enabled = animations_allowed() if enabled is None else enabled
        self._effects = {}
        self._delays = {}
        self._clock = QVariantAnimation(self)
        self._clock.setStartValue(0.0)
        self._clock.setEndValue(1.0)
        self._clock.valueChanged.connect(self._advance)
        self._clock.finished.connect(self.settle)

    def play(self, *groups):
        """Each group is a batch of widgets that appear together; hidden widgets are skipped."""
        self.settle()
        self._clock.setCurrentTime(0)  # a stopped clock would otherwise resume from where it last ended
        if not self.enabled:
            return
        order = 0
        for group in groups:
            shown = [widget for widget in group if widget is not None and widget.isVisible()]
            if not shown:
                continue
            for widget in shown:
                effect = _Entrance()
                widget.setGraphicsEffect(effect)
                widget.installEventFilter(self)
                widget.destroyed.connect(lambda _=None, target=widget: self._forget(target))
                self._effects[widget] = effect
                self._delays[widget] = order * STEP_MS
            order += 1
        if not self._effects:
            return
        self._clock.stop()
        self._clock.setDuration((order - 1) * STEP_MS + BLOCK_MS)
        self._clock.start()

    def settle(self):
        """Ends a running reveal at once and leaves every block fully shown."""
        self._clock.stop()
        for widget in tuple(self._effects):
            self._finish(widget)

    def running(self):
        return bool(self._effects)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self._effects[watched].snapshot = None  # the block changed size, take a new image
        return False

    def _forget(self, widget):
        self._effects.pop(widget, None)
        self._delays.pop(widget, None)
        if not self._effects:
            try:
                self._clock.stop()
            except RuntimeError:  # the reveal itself can already be gone while the page is torn down
                pass

    def _finish(self, widget):
        widget.removeEventFilter(self)
        widget.setGraphicsEffect(None)
        widget.update()
        self._forget(widget)

    def _advance(self, value):
        elapsed = value * self._clock.duration()
        finished = []
        for widget, effect in self._effects.items():
            step = min(1.0, max(0.0, (elapsed - self._delays[widget]) / BLOCK_MS))
            if step >= 1.0:
                finished.append(widget)  # hand the block back to normal painting without waiting for the page
            else:
                effect.progress = 1 - (1 - step) ** 3  # fast start, gentle stop
                effect.update()
        for widget in finished:
            self._finish(widget)
        if not self._effects:
            self._clock.stop()
