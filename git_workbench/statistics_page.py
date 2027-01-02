from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QPointF, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractScrollArea, QComboBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QListWidget,
    QSplitter, QTableView, QVBoxLayout, QWidget,
)

from .collaboration import module_name, week_bounds
from .motion import PageReveal
from .widgets import button, label, panel, section_title


from .i18n import tr
def _compact_date(day):
    return f"{day.month}/{day.day}"


def _long_week_range(first, last):
    if first == last:
        return first.isoformat()
    return tr("{0} 至 {1}", first.isoformat(), last.isoformat())


class CommitTrend(QWidget):
    selected = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.weeks = ()
        self.roles = ()
        self.names = {}
        self.colors = {}
        self._bars = []
        self._ranges = {}
        self.setMinimumSize(180, 125)
        self.setMouseTracking(True)
        self.setAccessibleName(tr("每周提交趋势"))

    def set_weeks(self, weeks, roles=(), names=None, colors=None, start="", end=""):
        self.weeks = weeks
        self.roles = roles
        self.names = names or {}
        self.colors = colors or {}
        self._bars.clear()
        self._ranges = {week: week_bounds(week, start, end) for week, _ in weeks}
        self.setToolTip("")
        self.unsetCursor()
        self.update()

    def paintEvent(self, event):
        self._bars.clear()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        largest = max((sum(map(len, groups.values())) for _, groups in self.weeks), default=0)
        if not largest:
            painter.setPen(QColor("#a7a7a7"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, tr("所选范围没有普通提交"))
            return
        graph = QRectF(42, 9, self.width() - 54, self.height() - 46)
        scale = ((largest + 3) // 4) * 4
        slot = graph.width() / len(self.weeks)
        bar_width = min(32, slot * 0.68)
        for step in range(5):
            y = graph.bottom() - graph.height() * step / 4
            painter.setPen(QColor(187, 202, 239, 24))
            painter.drawLine(int(graph.left()), int(y), int(graph.right()), int(y))
            painter.setPen(QColor("#a7a7a7"))
            painter.drawText(QRectF(0, y - 8, 34, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             str(scale * step // 4))
        label_step = max(1, int(44 / max(slot, 1)) + 1)
        for index, (week, groups) in enumerate(self.weeks):
            x = graph.left() + (index + 0.5) * slot
            segments = []
            y = graph.bottom()
            for role in self.roles:
                count = len(groups.get(role, ()))
                if count:
                    height = count * graph.height() / scale
                    block = QRectF(x - bar_width / 2, y - height, bar_width, height)
                    segments.append((block, role))
                    self._bars.append((block, week, role, count))
                    y -= height
            if segments:
                for index, (block, role) in enumerate(segments):
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(self.colors[role]))
                    # Overlap the segment above onto the one below to hide antialiasing seams.
                    painter.drawRect(block if index == 0 else block.adjusted(0, 0, 0, 0.6))
            if index % label_step == 0:
                first, _ = self._ranges[week]
                painter.setPen(QColor("#a7a7a7"))
                painter.drawText(QRectF(x - 28, graph.bottom() + 3, 56, 16),
                                 Qt.AlignmentFlag.AlignCenter, _compact_date(first))

    def _at(self, point):
        return next(((week, role, count) for rect, week, role, count in self._bars if rect.contains(point)), None)

    def mouseMoveEvent(self, event):
        bar = self._at(event.position())
        caption = self.names.get(bar[1], bar[1]) if bar else ""
        if bar:
            first, last = self._ranges[bar[0]]
            self.setToolTip(tr("{0} 当周 · {1} · {2} 次提交", _long_week_range(first, last), caption, bar[2]))
        else:
            self.setToolTip("")
        self.setCursor(Qt.CursorShape.PointingHandCursor if bar else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event):
        bar = self._at(event.position())
        if event.button() == Qt.MouseButton.LeftButton and bar:
            self.selected.emit(bar[0], bar[1])
        super().mousePressEvent(event)


class CommitHeatmap(QAbstractScrollArea):
    """Scrollable rounded-block heatmap: fixed-size cells, one column per week, shared depth scale."""

    selected = Signal(int, int)

    _LEVELS = (0.16, 0.34, 0.55, 0.78, 1.0)
    _EMPTY = QColor(190, 209, 255, 12)
    _MONO = "#77a7ff"
    _TEXT = QColor("#a7a7a7")
    _ACCENT = QColor("#70affe")
    _SPACING = 3
    _SLOT_W = 46
    _SLOT_H = 26
    _HEADER_H = 18
    _LEGEND_H = 22

    def __init__(self):
        super().__init__()
        self.weeks = ()
        self.roles = ()
        self.names = {}
        self.colors = {}
        self.palette_mode = "role"
        self._ranges = {}
        self._peak = 1
        self._cells = []
        self._hover = None
        self._picked = None
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setAutoFillBackground(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.viewport().setMouseTracking(True)
        self.viewport().setAutoFillBackground(False)
        self.setAccessibleName(tr("每周提交热力图"))
        self.setMinimumSize(280, 96)
        for bar in (self.horizontalScrollBar(), self.verticalScrollBar()):
            bar.valueChanged.connect(lambda _: self.viewport().update())

    def _metrics(self):
        metrics = self.fontMetrics()
        label_w = min(96, max((metrics.horizontalAdvance(self.names.get(role, role))
                               for role in self.roles), default=0) + 14)
        return (label_w, label_w + len(self.weeks) * self._SLOT_W,
                self._HEADER_H + len(self.roles) * self._SLOT_H)

    def _sync_bars(self):
        _, content_w, content_h = self._metrics()
        view = self.viewport()
        graph_h = max(0, view.height() - self._LEGEND_H)
        hbar, vbar = self.horizontalScrollBar(), self.verticalScrollBar()
        hbar.setRange(0, max(0, content_w - view.width()))
        hbar.setSingleStep(self._SLOT_W)
        hbar.setPageStep(view.width())
        vbar.setRange(0, max(0, content_h - graph_h))
        vbar.setSingleStep(self._SLOT_H)
        vbar.setPageStep(graph_h)
        view.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_bars()

    def set_palette_mode(self, mode):
        if mode in ("role", "mono") and mode != self.palette_mode:
            self.palette_mode = mode
            self.viewport().update()

    def set_weeks(self, weeks, roles=(), names=None, colors=None, start="", end=""):
        self.weeks = weeks
        self.roles = roles
        self.names = names or {}
        self.colors = colors or {}
        self._ranges = {week: week_bounds(week, start, end) for week, _ in weeks}
        self._peak = max((len(entries) for _, groups in weeks for entries in groups.values()), default=1) or 1
        self._cells = []
        self._hover = None
        self._picked = None
        self.viewport().setToolTip("")
        self.viewport().unsetCursor()
        self.horizontalScrollBar().setValue(0)
        self.verticalScrollBar().setValue(0)
        self._sync_bars()

    def count_at(self, row, column):
        if 0 <= row < len(self.roles) and 0 <= column < len(self.weeks):
            return len(self.weeks[column][1].get(self.roles[row], ()))
        return 0

    def column_label(self, column):
        first, _ = self._ranges[self.weeks[column][0]]
        return _compact_date(first)

    def cell_tooltip(self, row, column):
        first, last = self._ranges[self.weeks[column][0]]
        name = self.names.get(self.roles[row], self.roles[row])
        return tr("{0} 当周 · {1} · {2} 次提交", _long_week_range(first, last), name, self.count_at(row, column))

    def cell_rect(self, row, column):
        """Cell geometry in content coordinates (before scroll offsets)."""
        return next((rect for rect, r, c in self._cells if (r, c) == (row, column)), QRectF())

    def content_width(self):
        return self._metrics()[1]

    def _content_point(self, point):
        return QPointF(point.x() + self.horizontalScrollBar().value(),
                       point.y() + self.verticalScrollBar().value())

    def viewportEvent(self, event):
        kind = event.type()
        if kind == QEvent.Type.Paint:
            self._paint()
            return True
        if kind == QEvent.Type.MouseMove:
            cell = self._cell_at(self._content_point(event.position()))
            if cell != self._hover:
                self._hover = cell
                self.viewport().update()
            if cell:
                self.viewport().setToolTip(self.cell_tooltip(*cell))
                self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.viewport().setToolTip("")
                self.viewport().unsetCursor()
            return True
        if kind == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                cell = self._cell_at(self._content_point(event.position()))
                if cell:
                    self._picked = cell
                    self.viewport().update()
                    self.selected.emit(*cell)
            return True
        if kind == QEvent.Type.Leave:
            if self._hover is not None:
                self._hover = None
                self.viewport().update()
            return True
        return super().viewportEvent(event)

    def _paint(self):
        view = self.viewport()
        painter = QPainter(view)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        metrics = painter.fontMetrics()
        if not self.weeks or not self.roles:
            painter.setPen(self._TEXT)
            painter.drawText(view.rect(), Qt.AlignmentFlag.AlignCenter, tr("所选范围没有普通提交"))
            return
        label_w, _, _ = self._metrics()
        graph_h = max(0, view.height() - self._LEGEND_H)
        painter.save()
        painter.setClipRect(0, 0, view.width(), graph_h)
        painter.translate(-self.horizontalScrollBar().value(), -self.verticalScrollBar().value())
        self._cells = []
        painter.setPen(self._TEXT)
        for column in range(len(self.weeks)):
            x = label_w + column * self._SLOT_W
            painter.drawText(QRectF(x, 1, self._SLOT_W, self._HEADER_H - 3),
                             Qt.AlignmentFlag.AlignCenter, self.column_label(column))
        for row, role in enumerate(self.roles):
            y = self._HEADER_H + row * self._SLOT_H
            name = self.names.get(role, role)
            painter.setPen(self._TEXT)
            painter.drawText(QRectF(0, y, label_w - 9, self._SLOT_H),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             metrics.elidedText(name, Qt.TextElideMode.ElideRight, label_w - 9))
            base = QColor(self._MONO) if self.palette_mode == "mono" else QColor(self.colors[role])
            for column in range(len(self.weeks)):
                rect = QRectF(label_w + column * self._SLOT_W + self._SPACING / 2,
                              y + self._SPACING / 2,
                              self._SLOT_W - self._SPACING, self._SLOT_H - self._SPACING)
                self._cells.append((rect, row, column))
                count = self.count_at(row, column)
                radius = min(5.0, rect.width() / 2, rect.height() / 2)
                if count:
                    fraction = count / self._peak
                    level = next(step for step in self._LEVELS if fraction <= step or step == self._LEVELS[-1])
                    fill = QColor(base)
                    fill.setAlpha(round(level * 255))
                else:
                    fill = QColor(self._EMPTY)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(fill)
                painter.drawRoundedRect(rect, radius, radius)
                if self._hover == (row, column):
                    painter.setBrush(QColor(255, 255, 255, 26))
                    painter.drawRoundedRect(rect, radius, radius)
                if self._picked == (row, column):
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    pen = QPen(self._ACCENT)
                    pen.setWidthF(1.4)
                    painter.setPen(pen)
                    painter.drawRoundedRect(rect.adjusted(0.7, 0.7, -0.7, -0.7), radius, radius)
        painter.restore()
        self._paint_legend(painter, metrics)

    def _paint_legend(self, painter, metrics):
        size = 11
        gap = 4
        swatches = len(self._LEVELS) + 1
        text_less = tr("少")
        text_more = tr("多")
        width = (metrics.horizontalAdvance(text_less) + metrics.horizontalAdvance(text_more)
                 + swatches * size + (swatches + 1) * gap)
        x = self.viewport().width() - width
        y = self.viewport().height() - size - 5
        painter.setPen(self._TEXT)
        painter.drawText(QRectF(x, y - 2, metrics.horizontalAdvance(text_less), size + 4),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text_less)
        x += metrics.horizontalAdvance(text_less) + gap
        base = QColor(self._MONO)
        for index in range(swatches):
            fill = QColor(self._EMPTY) if index == 0 else QColor(base)
            if index:
                fill.setAlpha(round(self._LEVELS[index - 1] * 255))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(x, y, size, size), 3, 3)
            x += size + gap
        painter.setPen(self._TEXT)
        painter.drawText(QRectF(x, y - 2, metrics.horizontalAdvance(text_more), size + 4),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text_more)

    def _cell_at(self, point):
        return next(((row, column) for rect, row, column in self._cells if rect.contains(point)), None)


class ActivityTable(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.entries = ()
        self.module = ""
        self.names = {}
        self.colors = {}

    def show_entries(self, entries, module=""):
        self.beginResetModel()
        self.entries, self.module = entries, module
        self.endResetModel()

    def role_text(self, entry):
        text = " + ".join(self.names.get(role, role) for role in entry.roles)
        if entry.shared:
            text += tr("（共同提交）")
        if entry.unmarked:
            text += tr("（未标记）")
        return text

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 4

    def headerData(self, section, orientation, role):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return (tr("日期"), tr("协作者"), tr("提交"), tr("变更文件"))[section]
        return None

    def data(self, index, role):
        if not index.isValid():
            return None
        entry = self.entries[index.row()]
        activity, author = entry.activity, entry.role
        column = index.column()
        if role == Qt.ItemDataRole.ForegroundRole and column == 1:
            return QColor(self.colors[author])
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return None
        commit = activity.commit
        if column == 0:
            return commit.date
        if column == 1:
            text = self.role_text(entry)
            return f"{commit.author} · {text}" if role == Qt.ItemDataRole.ToolTipRole else text
        if column == 2:
            return f"{commit.oid[:8]} · {commit.subject}"
        files = tuple(path for path in activity.files if not self.module or module_name(path) == self.module)
        if role == Qt.ItemDataRole.ToolTipRole:
            return "\n".join(files)
        if not files:
            return "—"
        return tr("、").join(files[:3]) + (tr(" 等 {0} 项", len(files)) if len(files) > 3 else "")


class StatisticsPage(QWidget):
    filters_changed = Signal()
    commit_requested = Signal(object)
    export_requested = Signal()

    def __init__(self):
        super().__init__()
        self.report = None
        self._reveal = PageReveal(self)
        self.sidebar = QWidget()
        filters = QFormLayout(self.sidebar)
        filters.setContentsMargins(12, 5, 12, 10)
        filters.setSpacing(8)
        self.period = QComboBox()
        for days in (7, 30, 90):
            self.period.addItem(tr("最近 {0} 天", days), days)
        self.period.setCurrentIndex(1)
        self.branch = QComboBox()
        self.set_branches(())
        filters.addRow(tr("时间"), self.period)
        filters.addRow(tr("分支"), self.branch)
        self.period.currentIndexChanged.connect(lambda _: self.filters_changed.emit())
        self.branch.currentIndexChanged.connect(lambda _: self.filters_changed.emit())

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 9)
        root.setSpacing(8)
        header = QHBoxLayout()
        header.addWidget(section_title(tr("提交统计"), "statistics"))
        self.status = label(tr("打开仓库后查看提交统计。"), "quiet")
        header.addWidget(self.status, 1)
        root.addLayout(header)

        self.cards_grid = QGridLayout()
        self.cards_grid.setSpacing(8)
        self.numbers = {}
        root.addLayout(self.cards_grid)

        body = QSplitter(Qt.Orientation.Vertical)
        body.setChildrenCollapsible(False)
        self.charts = QSplitter(Qt.Orientation.Horizontal)
        charts = self.charts
        charts.setChildrenCollapsible(False)
        trend_panel, content = panel(margins=(7, 5, 7, 5), spacing=3)
        content.addWidget(section_title(tr("每周提交趋势"), "statistics"))
        self.trend = CommitTrend()
        self.trend.selected.connect(self._show_week)
        content.addWidget(self.trend, 1)
        charts.addWidget(trend_panel)

        heatmap_panel, content = panel(margins=(7, 5, 7, 5), spacing=3)
        heatmap_header = QHBoxLayout()
        heatmap_header.setSpacing(6)
        heatmap_header.addWidget(section_title(tr("每周提交热力图"), "statistics"), 1)
        self.heatmap_mode = button(tr("单色阶"), self._toggle_heatmap_palette)
        self.heatmap_mode.setObjectName("toolbarButton")
        self.heatmap_mode.setCheckable(True)
        self.heatmap_mode.setToolTip(tr("在角色配色与单色阶之间切换，深浅刻度始终全表统一"))
        heatmap_header.addWidget(self.heatmap_mode)
        content.addLayout(heatmap_header)
        self.heatmap = CommitHeatmap()
        self.heatmap.selected.connect(self._week_selected)
        content.addWidget(self.heatmap, 1)
        charts.addWidget(heatmap_panel)
        charts.setSizes([380, 620])
        body.addWidget(charts)

        changes, content = panel(margins=(7, 5, 7, 5), spacing=4)
        change_grid = QGridLayout()
        change_grid.setHorizontalSpacing(12)
        change_grid.setVerticalSpacing(4)
        change_grid.setColumnStretch(1, 1)
        change_grid.setRowStretch(1, 1)
        content.addLayout(change_grid, 1)
        change_grid.addWidget(section_title(tr("模块改动"), "folder"), 0, 0)
        self.modules = QListWidget()
        self.modules.setAccessibleName(tr("模块改动"))
        self.modules.setMaximumWidth(180)
        self.modules.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.modules.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.modules.currentRowChanged.connect(self._module_selected)
        change_grid.addWidget(self.modules, 1, 0)

        actions = QHBoxLayout()
        self.detail_title = label(tr("提交明细"), "quiet")
        actions.addWidget(self.detail_title, 1)
        self.unmarked_button = button(tr("未标记"), self._show_unmarked, icon_name="warning")
        self.unmarked_button.setToolTip(tr("只看没有 Assisted-by / 旧 Agent 标记或本地归类、且不是本人邮箱确认的普通提交"))
        self.merge_button = button(tr("合并提交"), self._show_merges, icon_name="merge")
        self.reset_button = button(tr("全部普通提交"), self._show_all, icon_name="history")
        self.export_button = button(tr("导出报告…"), self._request_export, icon_name="details")
        self.export_button.setToolTip(tr("导出审计报告（JSON 与 Markdown）"))
        for control in (self.unmarked_button, self.merge_button, self.reset_button, self.export_button):
            control.setObjectName("toolbarButton")
            actions.addWidget(control)
        change_grid.addLayout(actions, 0, 1)
        self.details = QTableView()
        self.details_model = ActivityTable(self.details)
        self.details.setModel(self.details_model)
        self.details.setAlternatingRowColors(True)
        self.details.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.details.verticalHeader().hide()
        self.details.verticalHeader().setDefaultSectionSize(25)
        self.details.setColumnWidth(0, 96)
        self.details.setColumnWidth(1, 86)
        self.details.setColumnWidth(2, 260)
        self.details.horizontalHeader().setStretchLastSection(True)
        self.details.doubleClicked.connect(self._open_entry)
        change_grid.addWidget(self.details, 1, 1)
        body.addWidget(changes)
        body.setSizes([225, 320])
        root.addWidget(body, 1)
        self.clear(tr("打开仓库后查看提交统计。"))

    def set_branches(self, branches):
        previous = self.branch.currentData()
        with QSignalBlocker(self.branch):
            self.branch.clear()
            self.branch.addItem(tr("全部本地分支"), "")
            self.branch.addItem(tr("当前分支"), ".")
            for branch in branches:
                self.branch.addItem(branch.name, branch.ref)
            self.branch.setCurrentIndex(max(0, self.branch.findData(previous)))

    def _set_roles(self, roles, names, colors):
        while self.cards_grid.count():
            item = self.cards_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.numbers = {}
        for index, role in enumerate(roles):
            card = QFrame()
            card.setObjectName("statCard")
            content = QVBoxLayout(card)
            content.setSpacing(1)
            content.setContentsMargins(11, 6, 11, 6)
            content.addWidget(label(names.get(role, role), "quiet"))
            number = label("—", "statNumber")
            number.setStyleSheet(f"color: {colors[role]};")
            content.addWidget(number)
            self.numbers[role] = number
            self.cards_grid.addWidget(card, index // 4, index % 4)
            card.show()  # fresh cards must be on show with their layout at once for the reveal to include them
        self.details_model.names = names
        self.details_model.colors = colors

    def _fit_charts(self):
        """Give the heatmap only the width its content needs, leaving the rest to the trend chart."""
        total = self.charts.width() or 1000
        if not self.heatmap.weeks:
            self.charts.setSizes([380, 620])
            return
        content = self.heatmap.content_width() + 26
        heatmap_width = min(max(content, 300), round(total * 0.62))
        self.charts.setSizes([total - heatmap_width, heatmap_width])

    def _toggle_heatmap_palette(self, checked):
        self.heatmap_mode.setText(tr("角色色") if checked else tr("单色阶"))
        self.heatmap.set_palette_mode("mono" if checked else "role")

    def _show_heatmap(self, weeks, roles, names, colors, start="", end=""):
        self.heatmap.set_weeks(weeks, roles, names, colors, start, end)
        self._fit_charts()

    def clear(self, status):
        self.report = None
        self.status.setText(status)
        self.status.setToolTip("")
        for number in self.numbers.values():
            number.setText("—")
        self.trend.set_weeks(())
        self.heatmap.set_weeks(())
        self._fit_charts()
        self.heatmap_mode.setChecked(False)
        self._toggle_heatmap_palette(False)
        self.modules.clear()
        self._show_all()

    def play_reveal(self):
        """Reveals the report group by group; nothing moves while the page has no report."""
        if self.report is None:
            return
        cards = tuple(number.parentWidget() for number in self.numbers.values())
        self._reveal.play((self.sidebar, *cards), (self.trend.parentWidget().parentWidget(),),
                          (self.modules.parentWidget(),))

    def show_report(self, report, names, colors):
        self.report = report
        roles = report.roles
        self._set_roles(roles, names, colors)
        total = len(report.ordinary)
        ratio = round(report.unmarked * 100 / total) if total else 0
        self.status.setText(tr("共同改动 {0} 个文件 · 未标记 {1}（{2}%）", report.shared_files, report.unmarked, ratio))
        self.status.setToolTip(
            tr("共同改动：所选日期、分支范围内，自己和 Agent 都改动过的路径数。\n未标记：没有有效 Assisted-by 或旧 Agent 标记、也没有本地归类，且不是本人邮箱确认的普通提交；比例按普通提交数计算。")
        )
        for role in roles:
            self.numbers[role].setText(str(report.totals[role]))
        self.trend.set_weeks(report.weeks, roles, names, colors, start=report.start, end=report.end)
        self._show_heatmap(report.weeks, roles, names, colors, report.start, report.end)
        self.modules.clear()
        for row, (folder, _) in enumerate(report.modules):
            self.modules.addItem(folder)
            self.modules.item(row).setToolTip(folder)
        self._show_all()
        self.play_reveal()

    def _show_entries(self, title, entries, module=""):
        if not module:
            self.modules.setCurrentRow(-1)
        self.detail_title.setText(tr("{0} · {1} 项", title, len(entries)))
        self.details_model.show_entries(entries, module)

    def _show_all(self):
        self._show_entries(tr("普通提交"), self.report.ordinary if self.report else ())
        unmarked = self.report.unmarked if self.report else 0
        self.unmarked_button.setEnabled(bool(self.report and unmarked))
        self.unmarked_button.setText(tr("未标记 {0}", unmarked) if self.report else tr("未标记"))
        self.merge_button.setEnabled(bool(self.report and self.report.merges))
        self.merge_button.setText(tr("合并提交 {0}", len(self.report.merges)) if self.report else tr("合并提交"))
        self.reset_button.setEnabled(bool(self.report))
        self.export_button.setEnabled(bool(self.report))

    def _show_unmarked(self):
        if self.report:
            entries = tuple(entry for entry in self.report.ordinary if entry.unmarked)
            self._show_entries(tr("未标记"), entries)

    def _show_merges(self):
        if self.report:
            self._show_entries(tr("合并提交"), self.report.merges)

    def _request_export(self):
        if self.report:
            self.export_requested.emit()

    def _week_selected(self, row, column):
        if not self.report:
            return
        week, _ = self.report.weeks[column]
        self._show_week(week, self.report.roles[row])

    def _show_week(self, week, role):
        if not self.report:
            return
        groups = dict(self.report.weeks)[week]
        caption = self.details_model.names.get(role, role)
        first, last = week_bounds(week, self.report.start, self.report.end)
        self._show_entries(tr("{0} 当周 · {1}", _long_week_range(first, last), caption), groups.get(role, ()))

    def _module_selected(self, row):
        if not self.report or row < 0:
            return
        name, groups = self.report.modules[row]
        seen, entries = set(), []
        for rows in groups.values():
            for entry in rows:
                oid = entry.activity.commit.oid
                if oid not in seen:
                    seen.add(oid)
                    entries.append(entry)
        self._show_entries(name, tuple(entries), name)

    def _open_entry(self, index):
        self.commit_requested.emit(self.details_model.entries[index.row()].activity.commit)
