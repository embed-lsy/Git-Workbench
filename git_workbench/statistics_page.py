from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QListWidget, QSplitter,
    QTableView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .collaboration import module_name, week_bounds
from .motion import PageReveal
from .widgets import button, label, panel, section_title


def _short_week_range(first, last):
    if first == last:
        return first.strftime("%m-%d")
    return f"{first.strftime('%m-%d')}~{last.strftime('%m-%d')}"


def _long_week_range(first, last):
    if first == last:
        return first.isoformat()
    return f"{first.isoformat()} 至 {last.isoformat()}"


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
        self.setAccessibleName("每周提交趋势")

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
        largest = max((sum(map(len, groups.values())) for _, groups in self.weeks), default=0)
        if not largest:
            painter.setPen(QColor("#a7a7a7"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "所选范围没有普通提交")
            return
        graph = QRectF(42, 9, self.width() - 54, self.height() - 46)
        scale = ((largest + 3) // 4) * 4
        slot = graph.width() / len(self.weeks)
        bar_width = min(32, slot * 0.68)
        for step in range(5):
            y = graph.bottom() - graph.height() * step / 4
            painter.setPen(QColor("#383838"))
            painter.drawLine(int(graph.left()), int(y), int(graph.right()), int(y))
            painter.setPen(QColor("#a7a7a7"))
            painter.drawText(QRectF(0, y - 8, 34, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             str(scale * step // 4))
        label_step = max(1, int(44 / max(slot, 1)) + 1)
        for index, (week, groups) in enumerate(self.weeks):
            x = graph.left() + (index + 0.5) * slot
            y = graph.bottom()
            for role in self.roles:
                count = len(groups.get(role, ()))
                if count:
                    height = count * graph.height() / scale
                    block = QRectF(x - bar_width / 2, y - height, bar_width, height)
                    painter.fillRect(block, QColor(self.colors[role]))
                    self._bars.append((block, week, role, count))
                    y -= height
            if index % label_step == 0:
                first, last = self._ranges[week]
                painter.setPen(QColor("#a7a7a7"))
                if first == last:
                    painter.drawText(QRectF(x - 28, graph.bottom() + 3, 56, 28),
                                     Qt.AlignmentFlag.AlignCenter, _short_week_range(first, last))
                else:
                    painter.drawText(QRectF(x - 28, graph.bottom() + 3, 56, 14),
                                     Qt.AlignmentFlag.AlignCenter, first.strftime("%m-%d"))
                    painter.drawText(QRectF(x - 28, graph.bottom() + 17, 56, 14),
                                     Qt.AlignmentFlag.AlignCenter, "~" + last.strftime("%m-%d"))

    def _at(self, point):
        return next(((week, role, count) for rect, week, role, count in self._bars if rect.contains(point)), None)

    def mouseMoveEvent(self, event):
        bar = self._at(event.position())
        caption = self.names.get(bar[1], bar[1]) if bar else ""
        if bar:
            first, last = self._ranges[bar[0]]
            self.setToolTip(f"{_long_week_range(first, last)} 当周 · {caption} · {bar[2]} 次提交")
        else:
            self.setToolTip("")
        self.setCursor(Qt.CursorShape.PointingHandCursor if bar else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event):
        bar = self._at(event.position())
        if event.button() == Qt.MouseButton.LeftButton and bar:
            self.selected.emit(bar[0], bar[1])
        super().mousePressEvent(event)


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
            text += "（共同提交）"
        if entry.unmarked:
            text += "（未标记）"
        return text

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 4

    def headerData(self, section, orientation, role):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return ("日期", "协作者", "提交", "变更文件")[section]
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
        return "、".join(files[:3]) + (f" 等 {len(files)} 项" if len(files) > 3 else "") if files else "—"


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
            self.period.addItem(f"最近 {days} 天", days)
        self.period.setCurrentIndex(1)
        self.branch = QComboBox()
        self.set_branches(())
        filters.addRow("时间", self.period)
        filters.addRow("分支", self.branch)
        self.period.currentIndexChanged.connect(lambda _: self.filters_changed.emit())
        self.branch.currentIndexChanged.connect(lambda _: self.filters_changed.emit())

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 9)
        root.setSpacing(8)
        header = QHBoxLayout()
        header.addWidget(section_title("提交统计", "statistics"))
        self.status = label("打开仓库后查看提交统计。", "quiet")
        header.addWidget(self.status, 1)
        root.addLayout(header)

        self.cards_grid = QGridLayout()
        self.cards_grid.setSpacing(8)
        self.numbers = {}
        root.addLayout(self.cards_grid)

        body = QSplitter(Qt.Orientation.Vertical)
        body.setChildrenCollapsible(False)
        charts = QSplitter(Qt.Orientation.Horizontal)
        charts.setChildrenCollapsible(False)
        trend_panel, content = panel(margins=(7, 5, 7, 5), spacing=3)
        content.addWidget(section_title("每周提交趋势", "statistics"))
        self.trend = CommitTrend()
        self.trend.selected.connect(self._show_week)
        content.addWidget(self.trend, 1)
        charts.addWidget(trend_panel)

        heatmap_panel, content = panel(margins=(7, 5, 7, 5), spacing=3)
        content.addWidget(section_title("每周提交热力图", "statistics"))
        self.heatmap = QTableWidget()
        self.heatmap.setObjectName("commitHeatmap")
        self.heatmap.setAccessibleName("每周提交热力图")
        self.heatmap.setCornerButtonEnabled(False)
        self.heatmap.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.heatmap.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.heatmap.horizontalHeader().setMinimumSectionSize(84)
        self.heatmap.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.heatmap.verticalHeader().setDefaultSectionSize(24)
        self.heatmap.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.heatmap.cellClicked.connect(self._week_selected)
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
        change_grid.addWidget(section_title("模块改动", "folder"), 0, 0)
        self.modules = QListWidget()
        self.modules.setAccessibleName("模块改动")
        self.modules.setMaximumWidth(180)
        self.modules.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.modules.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.modules.currentRowChanged.connect(self._module_selected)
        change_grid.addWidget(self.modules, 1, 0)

        actions = QHBoxLayout()
        self.detail_title = label("提交明细", "quiet")
        actions.addWidget(self.detail_title, 1)
        self.unmarked_button = button("未标记", self._show_unmarked, icon_name="warning")
        self.unmarked_button.setToolTip("只看没有 Assisted-by / 旧 Agent 标记或本地归类、且不是本人邮箱确认的普通提交")
        self.merge_button = button("合并提交", self._show_merges, icon_name="merge")
        self.reset_button = button("全部普通提交", self._show_all, icon_name="history")
        self.export_button = button("导出报告…", self._request_export, icon_name="details")
        self.export_button.setToolTip("导出审计报告（JSON 与 Markdown）")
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
        self.clear("打开仓库后查看提交统计。")

    def set_branches(self, branches):
        previous = self.branch.currentData()
        with QSignalBlocker(self.branch):
            self.branch.clear()
            self.branch.addItem("全部本地分支", "")
            self.branch.addItem("当前分支", ".")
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

    def _show_heatmap(self, weeks, roles, names, colors, start="", end=""):
        self.heatmap.clear()
        self.heatmap.setRowCount(len(roles))
        self.heatmap.setColumnCount(len(weeks))
        ranges = {week: week_bounds(week, start, end) for week, _ in weeks}
        self.heatmap.setHorizontalHeaderLabels([_short_week_range(*ranges[week]) for week, _ in weeks])
        self.heatmap.setVerticalHeaderLabels([names.get(role, role) for role in roles])
        peak = max((len(entries) for _, groups in weeks for entries in groups.values()), default=1)
        for row, role in enumerate(roles):
            hue = QColor(colors[role])
            channels = (hue.red(), hue.green(), hue.blue())
            name = names.get(role, role)
            for column, (week, groups) in enumerate(weeks):
                count = len(groups.get(role, ()))
                item = QTableWidgetItem(str(count))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                first, last = ranges[week]
                item.setToolTip(f"{_long_week_range(first, last)} 当周 · {name} · {count} 次提交")
                if count:
                    fraction = 0.18 + 0.37 * count / peak
                    item.setBackground(QColor(*(round(32 + (channel - 32) * fraction) for channel in channels)))
                self.heatmap.setItem(row, column, item)

    def clear(self, status):
        self.report = None
        self.status.setText(status)
        self.status.setToolTip("")
        for number in self.numbers.values():
            number.setText("—")
        self.trend.set_weeks(())
        self.heatmap.setRowCount(0)
        self.heatmap.setColumnCount(0)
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
        self.status.setText(f"共同改动 {report.shared_files} 个文件 · 未标记 {report.unmarked}（{ratio}%）")
        self.status.setToolTip(
            "共同改动：所选日期、分支范围内，自己和 Agent 都改动过的路径数。\n"
            "未标记：没有有效 Assisted-by 或旧 Agent 标记、也没有本地归类，且不是本人邮箱确认的普通提交；"
            "比例按普通提交数计算。"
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
        self.detail_title.setText(f"{title} · {len(entries)} 项")
        self.details_model.show_entries(entries, module)

    def _show_all(self):
        self._show_entries("普通提交", self.report.ordinary if self.report else ())
        unmarked = self.report.unmarked if self.report else 0
        self.unmarked_button.setEnabled(bool(self.report and unmarked))
        self.unmarked_button.setText(f"未标记 {unmarked}" if self.report else "未标记")
        self.merge_button.setEnabled(bool(self.report and self.report.merges))
        self.merge_button.setText(f"合并提交 {len(self.report.merges)}" if self.report else "合并提交")
        self.reset_button.setEnabled(bool(self.report))
        self.export_button.setEnabled(bool(self.report))

    def _show_unmarked(self):
        if self.report:
            entries = tuple(entry for entry in self.report.ordinary if entry.unmarked)
            self._show_entries("未标记", entries)

    def _show_merges(self):
        if self.report:
            self._show_entries("合并提交", self.report.merges)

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
        self._show_entries(f"{_long_week_range(first, last)} 当周 · {caption}", groups.get(role, ()))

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
