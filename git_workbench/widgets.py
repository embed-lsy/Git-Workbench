from dataclasses import dataclass
from math import cos, pi, sin, tau

from PySide6.QtCore import (
    QEasingCurve, QElapsedTimer, QObject, QPoint, QRect, QRectF, QRunnable, QSize, QTimer, Qt, Signal, Slot,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QRadialGradient, QSyntaxHighlighter,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QComboBox, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSizePolicy, QStackedWidget,
    QStyledItemDelegate, QVBoxLayout, QWidget,
)

from .gitrepo import Commit
from .icons import toolbar_icon


THEME = """
QMainWindow, QDialog { background: #141823; color: #d8deeb; }
QLabel, QCheckBox { color: #d4dbe8; }
QFrame#topBar, QFrame#activityRail, QFrame#statusBar { background: rgba(9, 13, 22, 92); }
QTabBar#editorTabs { background: transparent; }
QTabWidget#editors, QScrollArea#settingsPage, QWidget#settingsViewport, QWidget#settingsContent {
    background: transparent; border: none; }
QFrame#topBar { border-bottom: 1px solid rgba(187, 202, 239, 27); }
QFrame#activityRail { border-right: 1px solid rgba(187, 202, 239, 27); }
QFrame#sidebar { background: rgba(9, 13, 22, 56); }
QFrame#panel { background: transparent; border: none; }
QFrame#settingsCard, QFrame#statCard { background: rgba(9, 14, 25, 63); border-radius: 8px;
    border: 1px solid rgba(187, 202, 239, 38); }
QFrame#statusBar { border-top: 1px solid rgba(187, 202, 239, 27); }
QFrame#operation { background: #352b1b; border-bottom: 1px solid #735627; }
QLabel#branchBadge { color: #d4d4d4; font-size: 12px; }
QLabel#sectionTitle { color: #e3e3e3; font-weight: 600; font-size: 14px; }
QLabel#pageTitle, QLabel#sidebarSection { color: #d9d9d9; font-weight: 600; font-size: 12px; }
QLabel#quiet, QLabel#breadcrumb { color: #afb9cd; font-size: 12px; }
QLabel#breadcrumb { padding: 5px 14px; }
QLabel#editorHint { color: #a6b3c4; font-size: 13px; }
QLabel#endpointCard { color: #b9d8f2; background: #222222; border: 1px solid #3b3b3b;
    border-radius: 4px; padding: 10px 12px; }
QLabel#changeBadge { background: #0078d4; color: #ffffff; border-radius: 8px; font-size: 10px; font-weight: 700; }
QLabel#fileCount { color: #cccccc; background: #333333; border-radius: 8px; padding: 1px 6px; font-size: 11px; }
QLabel#statNumber { font-size: 24px; font-weight: 600; }
QPushButton#roleChip { background: transparent; border-color: transparent; padding: 2px 6px; min-height: 16px; }
QPushButton#roleChip:hover { background: #2b2b2b; }
QPushButton#roleChip:checked { background: #333333; border-color: #676767; }
QPushButton { color: #dddddd; background: #313131; border: 1px solid #454545;
    border-radius: 4px; padding: 4px 9px; min-height: 18px; }
QPushButton:hover { background: #3c3c3c; }
QPushButton:pressed { background: #494949; }
QPushButton:focus { border-color: #62a9e3; }
QPushButton:disabled { color: #868686; border-color: #333333; background: #252525; }
QPushButton#primary { background: #0078d4; color: #ffffff; border-color: #2589d9; }
QPushButton#primary:hover { background: #1684d8; }
QPushButton#primary:pressed { background: #0069ba; }
QPushButton#primary:disabled { background: #27323b; color: #969b9f; border-color: #293b49; }
QPushButton#toolbarButton, QPushButton#statusButton { background: transparent; border-color: transparent;
    padding: 3px 7px; min-height: 16px; }
QPushButton#toolbarButton:hover, QPushButton#statusButton:hover { background: rgba(194, 212, 255, 23); }
QPushButton#toolbarButton:pressed, QPushButton#statusButton:pressed { background: rgba(194, 212, 255, 36); }
QPushButton#toolbarButton:focus, QPushButton#statusButton:focus { border-color: #62a9e3; }
QPushButton#statusButton { padding: 1px 5px; font-size: 12px; }
QPushButton#activityButton { background: transparent; border: 0; border-left: 2px solid transparent;
    border-radius: 0; padding: 0 2px 0 0; min-height: 47px; max-height: 47px; }
QPushButton#activityButton:hover { background: rgba(194, 212, 255, 18); }
QPushButton#activityButton:checked { border-left-color: #0078d4; }
QPushButton#activityButton:focus { background: rgba(194, 212, 255, 25); }
QProgressBar#activityBar { background: transparent; border: none; }
QProgressBar#activityBar::chunk { background: #0078d4; width: 54px; }
QTabWidget::pane { border: none; }
QTabBar#editorTabs::tab { background: rgba(9, 13, 22, 54); color: #aab4c8; border-top: 2px solid transparent;
    border-right: 1px solid rgba(187, 202, 239, 27); border-bottom: 1px solid rgba(187, 202, 239, 27);
    min-height: 31px; padding: 0 13px; }
QTabBar#editorTabs::tab:hover { color: #e5ebf7; background: rgba(194, 212, 255, 16); }
QTabBar#editorTabs::tab:selected { background: rgba(194, 212, 255, 22); color: #ffffff; border-top-color: #70affe;
    border-bottom-color: transparent; }
QToolButton#tabClose { background: transparent; border: none; border-radius: 4px; padding: 0; }
QToolButton#tabClose:hover { background: rgba(194, 212, 255, 30); }
QToolButton#tabClose:pressed { background: rgba(194, 212, 255, 49); }
QTreeView, QTableView, QListWidget { border: none; background: transparent;
    alternate-background-color: rgba(190, 209, 255, 10); color: #d4dbe8; outline: 0;
    selection-background-color: #294966; selection-color: #f1f6ff; }
QTableView { gridline-color: rgba(187, 202, 239, 24); }
QComboBox QAbstractItemView { border: 1px solid #3a4357; background: #1b2130;
    alternate-background-color: #232a3a; color: #d4dbe8; outline: 0;
    selection-background-color: #294966; selection-color: #f1f6ff; }
QTreeView::item, QListWidget::item { min-height: 25px; padding-left: 4px; }
QTreeView::item:hover, QListWidget::item:hover { background: rgba(190, 209, 255, 18); }
QTreeView::item:selected, QListWidget::item:selected { background: #294966; color: #f1f6ff; }
QHeaderView, QTableView QTableCornerButton::section { background: transparent; }
QHeaderView::section { background: rgba(10, 16, 29, 74); color: #cbd4e6; padding: 5px 7px;
    border: none; border-bottom: 1px solid rgba(187, 202, 239, 38); }
QTableView#commitHeatmap QTableCornerButton::section { background: rgba(10, 16, 29, 74);
    border: none; border-bottom: 1px solid rgba(187, 202, 239, 38); }
QPlainTextEdit, QLineEdit, QComboBox { color: #d4d4d4; background: #252526;
    border: 1px solid #414141; border-radius: 4px; padding: 4px 7px;
    selection-background-color: #264f78; selection-color: #ffffff; }
QPlainTextEdit:focus, QLineEdit:focus, QComboBox:focus { border-color: #62a9e3; }
QPlainTextEdit#codeEditor { background: rgba(9, 14, 25, 56); border: none; padding: 0; }
QComboBox::drop-down { width: 25px; border: none; subcontrol-origin: padding; }
QComboBox#projectPicker { combobox-popup: 0; background: #202020; padding: 3px 8px; }
QComboBox#projectPicker:hover { background: #292929; }
QComboBox#projectPicker:disabled { color: #a0a0a0; }
QSplitter::handle { background: rgba(187, 202, 239, 27); }
QSplitter::handle:hover { background: #0078d4; }
QScrollBar:vertical, QScrollBar:horizontal { border: none; background: transparent; margin: 0; }
QScrollBar:vertical { width: 10px; }
QScrollBar:horizontal { height: 10px; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: #505050; min-height: 24px; min-width: 24px; }
QScrollBar::handle:hover { background: #666666; }
QScrollBar::add-line, QScrollBar::sub-line { background: transparent; width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QToolTip { color: #dddddd; background: #252525; border: 1px solid #484848; padding: 4px; }
"""

DATA_ROLE = Qt.ItemDataRole.UserRole
_COLORS = ("#77a7ff", "#4dd4ba", "#efbf6d", "#b695f3", "#ee8b9e", "#6dcfed", "#b4ce84")


def dark_palette(palette):
    colors = {
        "Window": "#1f1f1f", "WindowText": "#cccccc", "Base": "#202020",
        "AlternateBase": "#242424", "Text": "#cccccc", "Button": "#313131",
        "ButtonText": "#dddddd", "PlaceholderText": "#939393",
        "Highlight": "#264f78", "HighlightedText": "#ffffff", "Link": "#75beff",
        "Mid": "#383838", "Light": "#333333", "Dark": "#242424",
    }
    for role, color in colors.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#858585"))
    return palette


class ProjectPicker(QComboBox):
    def showPopup(self):
        super().showPopup()
        QTimer.singleShot(0, self, self._anchor_popup)

    def _anchor_popup(self):
        popup = self.view().window()
        if not popup.isVisible():
            return
        anchor = self.mapToGlobal(QPoint(0, self.height())).y()
        top = popup.mapToGlobal(QPoint(0, 0)).y()
        if top < anchor and anchor + popup.height() - 1 <= self.screen().availableGeometry().bottom():
            popup.move(popup.x(), popup.y() + anchor - top)


class ActionButton(QPushButton):
    def __init__(self, text):
        super().__init__(text)
        self._highlight = 0.0
        self._pulse = QVariantAnimation(self)
        self._pulse.setDuration(145)
        self._pulse.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._pulse.valueChanged.connect(self._update_highlight)
        self.pressed.connect(lambda: self._animate_to(1.65))
        self.released.connect(lambda: self._animate_to(1.0 if self.underMouse() else 0.0))

    def _update_highlight(self, value):
        self._highlight = value
        self.update()

    def _animate_to(self, target):
        if not self.isEnabled():
            return
        self._pulse.stop()
        self._pulse.setStartValue(self._highlight)
        self._pulse.setEndValue(target)
        self._pulse.start()

    def enterEvent(self, event):
        super().enterEvent(event)
        self._animate_to(1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._animate_to(0.0)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isEnabled() or self._highlight < 0.01:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, round(self._highlight * 12)))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 4, 4)
        painter.end()


def label(text="", style=None):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    if style:
        result.setObjectName(style)
    return result



def icon_label(icon, size=16):
    widget = QLabel()
    widget.setFixedSize(size, size)
    widget.setPixmap(icon.pixmap(QSize(size, size), widget.devicePixelRatioF()))
    return widget


def panel(*, margins=(15, 13, 15, 13), spacing=9):
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return frame, layout


def section_title(text, icon_name):
    widget = QWidget()
    row = QHBoxLayout(widget)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(7)
    row.addWidget(icon_label(toolbar_icon(icon_name), 17))
    row.addWidget(label(text, "sectionTitle"), 1)
    return widget


def button(text, action, *, primary=False, icon_name=None):
    result = ActionButton(text)
    if icon_name:
        result.setIcon(toolbar_icon(icon_name))
        result.setIconSize(QSize(16, 16))
    if primary:
        result.setObjectName("primary")
    result.clicked.connect(action)
    return result


def dialog_buttons(dialog, action, *, cancel_text="取消", safe_default=False, icon_name="check"):
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
    cancel.setText(cancel_text)
    confirm = ActionButton(action)
    confirm.setIcon(toolbar_icon(icon_name))
    confirm.setIconSize(QSize(16, 16))
    confirm.setObjectName("primary")
    buttons.addButton(confirm, QDialogButtonBox.ButtonRole.AcceptRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    if safe_default:
        confirm.setAutoDefault(False)
        cancel.setDefault(True)
        cancel.setFocus()
    return buttons


class WaveBackground(QWidget):
    _CYCLE_MS = 32_000
    _PAGE_TRANSITION_MS = 280

    def __init__(self):
        super().__init__()
        # Transparent descendants share this opaque canvas through Qt's backing store.
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._clock = QElapsedTimer()
        self._clock.start()
        self._frame = QImage()
        self._last_page_change = -self._PAGE_TRANSITION_MS
        self._timer = QTimer(self)
        self._timer.setInterval(75)
        self._timer.timeout.connect(self._advance)

    def animate_page_change(self):
        self._last_page_change = self._clock.elapsed()
        self._advance()

    def _advance(self):
        self._frame = QImage()
        self.update()

    def sync_animation(self):
        if self.isVisible() and not self.window().isMinimized():
            if not self._timer.isActive():
                self._advance()
                self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_animation()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        # The soft gradients can be scaled with little loss and rasterized at a fraction of the window size.
        size = QSize(max(1, self.width() // 4), max(1, self.height() // 4))
        if self._frame.size() != size:
            self._frame = self._render_frame(size)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(self.rect(), self._frame)

    def _render_frame(self, size):
        frame = QImage(size, QImage.Format.Format_RGB32)
        painter = QPainter(frame)
        painter.scale(size.width(), size.height())
        canvas = QRectF(0, 0, 1, 1)
        base = QLinearGradient(0, 0, 1, 1)
        base.setColorAt(0, QColor("#111621"))
        base.setColorAt(0.48, QColor("#151c2c"))
        base.setColorAt(1, QColor("#141523"))
        painter.fillRect(canvas, base)

        elapsed = self._clock.elapsed()
        phase = tau * (elapsed % self._CYCLE_MS) / self._CYCLE_MS
        transition = min(1, (elapsed - self._last_page_change) / self._PAGE_TRANSITION_MS)
        pulse = round(16 * sin(pi * transition))
        glows = (
            (0.72 + 0.14 * sin(phase), 0.20 + 0.12 * cos(phase), 0.72, 46, 114, 181, 87 + pulse),
            (0.40 + 0.16 * sin(phase + 2.4), 0.87 + 0.11 * cos(phase + 0.8), 0.69, 112, 70, 184, 88),
        )
        for x, y, radius, red, green, blue, alpha in glows:
            glow = QRadialGradient(x, y, radius)
            glow.setColorAt(0, QColor(red, green, blue, alpha))
            glow.setColorAt(0.52, QColor(red, green, blue, round(alpha * 0.48)))
            glow.setColorAt(1, QColor(red, green, blue, 0))
            painter.fillRect(canvas, glow)
        painter.end()
        return frame


class _Signals(QObject):
    finished = Signal(int, object, object)


class Task(QRunnable):
    def __init__(self, task_id, action):
        super().__init__()
        self.task_id = task_id
        self.action = action
        self.signals = _Signals()

    @Slot()
    def run(self):
        try:
            value = self.action()
        except Exception as error:
            self.signals.finished.emit(self.task_id, None, error)
        else:
            self.signals.finished.emit(self.task_id, value, None)


class _DiffColors(QSyntaxHighlighter):
    def highlightBlock(self, line):
        background = None
        if line.startswith(("diff ", "index ", "--- ", "+++ ")):
            color = "#a0a0a0"
        elif line.startswith("@@"):
            color = "#81b7e6"
        elif line.startswith("+"):
            color, background = "#99c99b", "#233327"
        elif line.startswith("-"):
            color, background = "#efa899", "#392726"
        else:
            return
        style = QTextCharFormat()
        style.setForeground(QColor(color))
        if background:
            style.setBackground(QColor(background))
        self.setFormat(0, len(line), style)


class _LineNumbers(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def paintEvent(self, event):
        editor = self.editor
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(9, 14, 25, 54))
        painter.setPen(QColor("#9ba6bb"))
        block = editor.firstVisibleBlock()
        top = round(editor.blockBoundingGeometry(block).translated(editor.contentOffset()).top())
        height = editor.fontMetrics().height()
        while block.isValid() and top <= event.rect().bottom():
            bottom = top + round(editor.blockBoundingRect(block).height())
            if block.isVisible() and bottom >= event.rect().top():
                painter.drawText(0, top, self.width() - 12, height,
                                 Qt.AlignmentFlag.AlignRight, str(block.blockNumber() + 1))
            block = block.next()
            top = bottom


class CodeView(QPlainTextEdit):
    def __init__(self, *, line_numbers=True, indent_guides=False):
        super().__init__()
        self._indent_guides = indent_guides
        self.setObjectName("codeEditor")
        self.viewport().setAutoFillBackground(False)
        font = QFont()
        font.setFamilies(["Cascadia Mono", "Consolas", "Microsoft YaHei UI"])
        font.setPointSize(10)
        self.setFont(font)
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.document().setDocumentMargin(8)
        self._numbers = _LineNumbers(self) if line_numbers else None
        if self._numbers is not None:
            self.textChanged.connect(self._layout_numbers)
            self.updateRequest.connect(self._update_numbers)
            self._layout_numbers()

    def _layout_numbers(self):
        numbers = self._numbers
        if numbers is None:
            return
        width = 0 if self.document().isEmpty() else 24 + self.fontMetrics().horizontalAdvance("9") * len(str(self.blockCount()))
        if self.viewportMargins().left() != width:
            self.setViewportMargins(width, 0, 0, 0)
        rect = self.contentsRect()
        numbers.setGeometry(QRect(rect.left(), rect.top(), width, rect.height()))
        numbers.setVisible(bool(width))
        numbers.update()

    def _update_numbers(self, rect, dy):
        if dy:
            self._numbers.update()
        else:
            self._numbers.update(0, rect.y(), self._numbers.width(), rect.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_numbers()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._indent_guides or self.document().isEmpty():
            return
        painter = QPainter(self.viewport())
        painter.setPen(QColor(177, 197, 234, 52))
        offset = self.contentOffset()
        origin = offset.x() + self.document().documentMargin()
        step = self.tabStopDistance()
        block = self.firstVisibleBlock()
        while block.isValid():
            bounds = self.blockBoundingGeometry(block).translated(offset)
            if bounds.top() > event.rect().bottom():
                break
            text = block.text()
            prefix = text[:len(text) - len(text.lstrip(" \t"))]
            indent = len(prefix.expandtabs(4))
            last = min(indent // 4, int((event.rect().right() - origin) / step) + 1)
            for column in range(max(0, int(-origin / step)), last):
                x = round(origin + column * step)
                if 0 <= x <= event.rect().right():
                    painter.drawLine(x, round(bounds.top()), x, round(bounds.bottom()))
            block = block.next()

    def display(self, text):
        if self.toPlainText() != text:
            self.setPlainText(text)


class DiffView(CodeView):
    def __init__(self):
        super().__init__(line_numbers=False)
        self.colors = _DiffColors(self.document())


class FileReview(QStackedWidget):
    diff_requested = Signal()

    def __init__(self, files, *, selection_tools=()):
        super().__init__()
        overview, layout = panel(margins=(12, 8, 12, 8), spacing=5)
        row = QHBoxLayout()
        self.summary = label("变更文件", "sectionTitle")
        row.addWidget(self.summary, 1)
        for tool in selection_tools:
            row.addWidget(tool)
        self.details_button = button("查看所选差异", lambda: self.diff_requested.emit(), icon_name="diff")
        self.details_button.setEnabled(False)
        row.addWidget(self.details_button)
        layout.addLayout(row)
        layout.addWidget(files, 1)
        files.itemActivated.connect(lambda *_: self.diff_requested.emit())
        self.addWidget(overview)

        details, layout = panel(margins=(0, 0, 0, 0), spacing=0)
        row = QHBoxLayout()
        row.setContentsMargins(12, 4, 12, 4)
        self.back_button = button("返回文件清单", self.show_files, icon_name="files")
        row.addWidget(self.back_button)
        self.title = label("", "quiet")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.title, 1)
        layout.addLayout(row)
        self.diff = DiffView()
        layout.addWidget(self.diff, 1)
        self.addWidget(details)

    def show_files(self):
        self.setCurrentIndex(0)

    def show_diff(self, path):
        self.title.setText(path)
        self.title.setToolTip(path)
        self.setCurrentIndex(1)


@dataclass(frozen=True)
class _Edge:
    left: float
    right: float
    color: int | str
    start: float
    end: float


@dataclass(frozen=True)
class _GraphRow:
    lane: int
    color: int
    edges: tuple[_Edge, ...]
    role: str = ""
    hue: str = ""


def graph_rows(commits: tuple[Commit, ...], roles: tuple[str, ...] = (),
               role_colors: dict[str, str] | None = None) -> tuple[list[_GraphRow], int]:
    lanes: list[tuple[str, int]] = []
    colors = 0
    width = 1
    rows = []
    for row_index, commit in enumerate(commits):
        before = dict((oid, (column, color)) for column, (oid, color) in enumerate(lanes))
        if commit.oid in before:
            lane, color = before[commit.oid]
            lanes.pop(lane)
        else:
            lane, color = len(lanes), colors
            colors += 1
        for index, parent in enumerate(commit.parents):
            if parent not in {oid for oid, _ in lanes}:
                parent_color = color if index == 0 else colors
                colors += index != 0
                lanes.insert(min(lane + index, len(lanes)), (parent, parent_color))
        after = dict((oid, (column, color)) for column, (oid, color) in enumerate(lanes))
        edges = []
        for oid, (column, edge_color) in before.items():
            if oid == commit.oid:
                edges.append(_Edge(column, lane, edge_color, 0, 0.5))
            else:
                edges.append(_Edge(column, after[oid][0], edge_color, 0, 1))
        for parent in commit.parents:
            column, edge_color = after[parent]
            edges.append(_Edge(lane, column, edge_color, 0.5, 1))
        role = roles[row_index] if roles else ""
        rows.append(_GraphRow(lane, color, tuple(edges), role, role_colors.get(role, "") if role_colors else ""))
        width = max(width, lane + 1, len(lanes))
    return rows, width


def collaborator_graph_rows(commits: tuple[Commit, ...], roles: tuple[str, ...],
                            lanes: dict[str, float], colors: dict[str, str]) -> tuple[list[_GraphRow], int]:
    destinations = dict(zip((commit.oid for commit in commits), roles, strict=True))
    pending: dict[str, tuple[float, str]] = {}
    rows = []
    width = max(lanes.values()) + 1
    for index, (commit, role) in enumerate(zip(commits, roles, strict=True)):
        lane = lanes[role]
        arrival = pending.pop(commit.oid, None)
        edges = [_Edge(rail, rail, color, 0, 1) for rail, color in pending.values()]
        if arrival:
            rail, color = arrival
            edges.append(_Edge(rail, lane, color, 0, 0.5))
        occupied = {rail for rail, _ in pending.values()}
        for parent in commit.parents:
            target = destinations.get(parent, "unknown")
            if parent not in pending:
                column = lanes[target]
                if index + 1 < len(commits) and commits[index + 1].oid == parent:
                    rail = column
                else:
                    # Keep a long-running edge away from unrelated commit dots.
                    choices = (column + 0.45, column + 0.75, column + 1.05, column + 1.35)
                    rail = next((candidate for candidate in choices if candidate not in occupied), None)
                    if rail is None:
                        rail = max(lanes.values()) + 2.0
                        while rail in occupied:
                            rail += 0.35
                color = colors[role] if role == target else "#74818e"
                pending[parent] = rail, color
                occupied.add(rail)
                width = max(width, int(rail + 1.9))
            rail, color = pending[parent]
            edges.append(_Edge(lane, rail, color, 0.5, 1))
        rows.append(_GraphRow(lane, 0, tuple(edges), role, colors[role]))
    return rows, width


class GraphDelegate(QStyledItemDelegate):
    def __init__(self, parent):
        super().__init__(parent)
        self.focus_role = ""
        self.unit = 17

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        row = index.data(DATA_ROLE)
        if row is None:
            return
        painter.save()
        if self.focus_role and row.role != self.focus_role:
            painter.setOpacity(0.27)
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        left = option.rect.left() + 11
        top, height = option.rect.top(), option.rect.height()
        for edge in row.edges:
            x1, x2 = left + edge.left * self.unit, left + edge.right * self.unit
            y1, y2 = top + height * edge.start, top + height * edge.end
            middle = (y1 + y2) / 2
            path = QPainterPath()
            path.moveTo(x1, y1)
            path.cubicTo(x1, middle, x2, middle, x2, y2)
            hue = edge.color if isinstance(edge.color, str) else _COLORS[edge.color % len(_COLORS)]
            painter.setPen(QPen(QColor(hue), 1.8))
            painter.drawPath(path)
        painter.setPen(QPen(QColor("#111a29"), 1.25))
        painter.setBrush(QColor(row.hue) if row.hue else QColor(_COLORS[row.color % len(_COLORS)]))
        painter.drawEllipse(left + row.lane * self.unit - 4, top + height // 2 - 4, 8, 8)
        painter.restore()
