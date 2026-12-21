from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QSplitter,
    QTableView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .collaboration import module_name
from .widgets import button, label, panel, section_title


class CommitTrend(QWidget):
    selected = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.weeks = ()
        self.roles = ()
        self.names = {}
        self._colors = {}
        self._bars = []
        self.setMinimumHeight(125)
        self.setMouseTracking(True)
        self.setAccessibleName("每周提交趋势")

    def set_weeks(self, weeks, roles=(), names=None):
        self.weeks = weeks
        self.roles = roles
        self.names = names or {}
        self._bars.clear()
        self.update()

    def paintEvent(self, event):
        self._bars.clear()
        painter = QPainter(self)
        if not self.weeks or not any(groups for _, groups in self.weeks):
            painter.setPen(QColor("#a7a7a7"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "所选范围没有普通提交")
            return
        graph = QRectF(42, 9, self.width() - 54, self.height() - 34)
        largest = max(sum(map(len, groups.values())) for _, groups in self.weeks)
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
        label_step = max(1, int(43 / max(slot, 1)) + 1)
        for index, (week, groups) in enumerate(self.weeks):
            x = graph.left() + (index + 0.5) * slot
            y = graph.bottom()
            for role in self.roles:
                count = len(groups.get(role, ()))
                if count:
                    height = count * graph.height() / scale
                    block = QRectF(x - bar_width / 2, y - height, bar_width, height)
                    painter.fillRect(block, QColor(self._colors[role]))
                    self._bars.append((block, week, role, count))
                    y -= height
            if index % label_step == 0:
                painter.setPen(QColor("#a7a7a7"))
                painter.drawText(QRectF(x - 25, graph.bottom() + 3, 50, 17),
                                 Qt.AlignmentFlag.AlignCenter, week[5:])

    def set_colors(self, colors):
        self._colors = colors

    def _at(self, point):
        return next(((week, role, count) for rect, week, role, count in self._bars if rect.contains(point)), None)

    def mouseMoveEvent(self, event):
        bar = self._at(event.position())
        caption = self.names.get(bar[1], bar[1]) if bar else ""
        self.setToolTip(f"{bar[0]} 当周 · {caption} · {bar[2]} 次提交" if bar else "")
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
            return commit.author if role == Qt.ItemDataRole.ToolTipRole else self.names.get(author, author)
        if column == 2:
            return f"{commit.oid[:8]} · {commit.subject}"
        files = tuple(path for path in activity.files if not self.module or module_name(path) == self.module)
        if role == Qt.ItemDataRole.ToolTipRole:
            return "\n".join(files)
        return "、".join(files[:3]) + (f" 等 {len(files)} 项" if len(files) > 3 else "") if files else "—"


class StatisticsPage(QWidget):
    filters_changed = Signal()
    commit_requested = Signal(object)

    def __init__(self, configure):
        super().__init__()
        self.report = None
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
        self.configure = button("协作者设置…", configure, icon_name="user")
        header.addWidget(self.configure)
        root.addLayout(header)

        self.cards_grid = QGridLayout()
        self.cards_grid.setSpacing(8)
        self.numbers = {}
        root.addLayout(self.cards_grid)

        body = QSplitter(Qt.Orientation.Vertical)
        body.setChildrenCollapsible(False)
        charts = QSplitter()
        charts.setChildrenCollapsible(False)
        trend_panel, content = panel(margins=(7, 5, 7, 5), spacing=3)
        content.addWidget(section_title("每周提交", "statistics"))
        self.trend = CommitTrend()
        self.trend.selected.connect(self._week_selected)
        content.addWidget(self.trend, 1)
        charts.addWidget(trend_panel)

        modules_panel, content = panel(margins=(7, 5, 7, 5), spacing=3)
        content.addWidget(section_title("模块改动", "folder"))
        self.modules = QTableWidget(0, 1)
        self.modules.setHorizontalHeaderLabels(["模块"])
        self.modules.verticalHeader().hide()
        self.modules.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.modules.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.modules.cellClicked.connect(self._module_selected)
        content.addWidget(self.modules, 1)
        charts.addWidget(modules_panel)
        charts.setSizes([460, 420])
        body.addWidget(charts)

        detail, content = panel(margins=(4, 4, 4, 3), spacing=4)
        actions = QHBoxLayout()
        self.detail_title = label("提交明细", "quiet")
        actions.addWidget(self.detail_title, 1)
        self.merge_button = button("合并提交", self._show_merges, icon_name="merge")
        self.reset_button = button("全部普通提交", self._show_all, icon_name="history")
        for control in (self.merge_button, self.reset_button):
            control.setObjectName("toolbarButton")
            actions.addWidget(control)
        content.addLayout(actions)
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
        content.addWidget(self.details, 1)
        body.addWidget(detail)
        body.setSizes([220, 260])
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
        self.modules.setColumnCount(1 + len(roles))
        self.modules.setHorizontalHeaderLabels(["模块", *(names.get(role, role) for role in roles)])
        for column in range(1, 1 + len(roles)):
            self.modules.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.details_model.names = names
        self.details_model.colors = colors
        self.trend.set_colors(colors)
        self.trend.set_weeks(self.trend.weeks, roles, names)

    def clear(self, status):
        self.report = None
        self.status.setText(status)
        self.status.setToolTip("")
        for number in self.numbers.values():
            number.setText("—")
        self.trend.set_weeks(())
        self.modules.setRowCount(0)
        self._show_all()

    def show_report(self, report, names, colors):
        self.report = report
        roles = report.roles
        self._set_roles(roles, names, colors)
        self.status.setText(f"共同改动 {report.shared_files} 个文件")
        self.status.setToolTip("所选日期、分支范围内，自己和 Agent 都改动过的路径数。")
        for role in roles:
            self.numbers[role].setText(str(report.totals[role]))
        self.trend.set_weeks(report.weeks, roles, names)
        self.modules.setRowCount(len(report.modules))
        peak = max((len(entries) for _, groups in report.modules for entries in groups.values()), default=1)
        for row, (folder, groups) in enumerate(report.modules):
            self.modules.setItem(row, 0, QTableWidgetItem(folder))
            for column, role in enumerate(roles, 1):
                count = len(groups.get(role, ()))
                item = QTableWidgetItem(str(count))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if count:
                    hue = QColor(colors[role])
                    fraction = 0.18 + 0.37 * count / peak
                    item.setBackground(QColor(*(round(32 + (channel - 32) * fraction)
                                                for channel in (hue.red(), hue.green(), hue.blue()))))
                self.modules.setItem(row, column, item)
        self._show_all()

    def _show_entries(self, title, entries, module=""):
        self.detail_title.setText(f"{title} · {len(entries)} 项")
        self.details_model.show_entries(entries, module)

    def _show_all(self):
        self._show_entries("普通提交", self.report.ordinary if self.report else ())
        self.merge_button.setEnabled(bool(self.report and self.report.merges))
        self.merge_button.setText(f"合并提交 {len(self.report.merges)}" if self.report else "合并提交")
        self.reset_button.setEnabled(bool(self.report))

    def _show_merges(self):
        if self.report:
            self._show_entries("合并提交", self.report.merges)

    def _week_selected(self, week, role):
        groups = dict(self.report.weeks)[week]
        caption = self.details_model.names.get(role, role)
        self._show_entries(f"{week} 当周 · {caption}", groups.get(role, ()))

    def _module_selected(self, row, column):
        if not self.report:
            return
        name, groups = self.report.modules[row]
        if column:
            role = self.report.roles[column - 1]
            caption = self.details_model.names.get(role, role)
            self._show_entries(f"{name} · {caption}", groups.get(role, ()), name)
        else:
            self._show_entries(name, tuple(entry for rows in groups.values() for entry in rows), name)

    def _open_entry(self, index):
        self.commit_requested.emit(self.details_model.entries[index.row()].activity.commit)
