from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QHeaderView, QLabel, QMenu, QToolButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .collaboration import Collaborators
from .local_state import path_key
from .widgets import button, label
from .worktrees import TaskSnapshot


from .i18n import tr
class TaskPanel(QWidget):
    open_requested = Signal(str)
    new_requested = Signal()
    assign_requested = Signal(str)
    cleanup_requested = Signal(str)
    clear_claims_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._snapshots: dict[str, TaskSnapshot] = {}
        self._current = ""
        self.setObjectName("taskPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 5, 8, 5)
        layout.setSpacing(4)
        header = QHBoxLayout()
        header.setSpacing(4)
        self.toggle = QToolButton()
        self.toggle.setCheckable(True)
        self.toggle.setChecked(True)
        self.toggle.setText(tr("▾ 任务与工作区"))
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.toggle.setStyleSheet("QToolButton { border: none; color: #cfcfcf; font-weight: 600; }")
        self.toggle.clicked.connect(self._toggle)
        header.addWidget(self.toggle, 1)
        self.add = button("", self.new_requested.emit, icon_name="plus")
        self.add.setToolTip(tr("新建 worktree"))
        self.add.setAccessibleName(tr("新建 worktree"))
        header.addWidget(self.add)
        layout.addLayout(header)
        self.body = QWidget()
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(3)
        self.tree = QTreeWidget()
        self.tree.setObjectName("taskTree")
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnCount(2)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self.tree.setMinimumHeight(92)
        self.tree.setMaximumHeight(190)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        body_layout.addWidget(self.tree)
        self.empty = label(tr("打开仓库后显示主工作区和 worktree。"), "quiet")
        self.empty.setWordWrap(True)
        body_layout.addWidget(self.empty)
        layout.addWidget(self.body)

    def _toggle(self):
        visible = self.toggle.isChecked()
        self.toggle.setText(("▾" if visible else "▸") + tr(" 任务与工作区"))
        self.body.setVisible(visible)

    def set_tasks(self, snapshots: tuple[TaskSnapshot, ...], profile: Collaborators,
                  current_path: str | Path | None = None):
        self._snapshots = {snapshot.key: snapshot for snapshot in snapshots}
        self._current = path_key(current_path) if current_path else ""
        self.tree.clear()
        self.empty.setVisible(not snapshots)
        self.tree.setVisible(bool(snapshots))
        agents = {agent.id.casefold(): agent.name for agent in profile.agents}
        for snapshot in snapshots:
            if snapshot.is_main:
                title = tr("主工作区")
            else:
                owner = agents.get(snapshot.agent_id.casefold(), snapshot.agent_id or tr("未分配 Agent"))
                title = tr("{0} · {1}", owner, snapshot.module or '未分配模块')
            status = []
            if snapshot.missing:
                status.append(tr("目录缺失"))
            elif snapshot.unresolved:
                status.append(tr("Git 冲突"))
            elif snapshot.conflict:
                status.append(tr("路径冲突"))
            elif snapshot.loading:
                status.append(tr("正在读取准确信息…"))
            elif snapshot.error and not snapshot.head:
                status.append(tr("读取失败"))
            elif snapshot.clean:
                status.append(tr("干净"))
            else:
                status.append(tr("有改动 {0}", snapshot.changed))
            if not snapshot.is_main and not snapshot.missing:
                if snapshot.ahead or snapshot.behind:
                    status.append(f"↑{snapshot.ahead} ↓{snapshot.behind}")
            if snapshot.pending:
                total = sum(count for _, count in snapshot.pending)
                status.append(tr("待提交 {0}", total))
            item = QTreeWidgetItem([title, " · ".join(status)])
            item.setData(0, Qt.ItemDataRole.UserRole, snapshot.key)
            tooltip = [
                tr("路径：{0}", snapshot.path),
                tr("分支：{0}", snapshot.branch or '游离 HEAD'),
                tr("最近提交：{0}", snapshot.latest or '无'),
            ]
            if snapshot.pending:
                detail = "，".join(f"{agents.get(agent.casefold(), agent)} {count}" for agent, count in snapshot.pending)
                tooltip.append(tr("待提交登记：{0}", detail))
            if snapshot.conflict_paths:
                tooltip.append(tr("{0}冲突路径：", '、'.join(snapshot.conflict_paths)))
                tooltip.append(tr("{0}涉及：", '、'.join(snapshot.conflict_with)))
            if snapshot.error:
                tooltip.append(snapshot.error)
            item.setToolTip(0, "\n".join(tooltip))
            item.setToolTip(1, "\n".join(tooltip))
            color = QColor("#f48771" if snapshot.conflict else "#d7ba7d" if not snapshot.clean else "#9da5ad")
            item.setForeground(1, color)
            if snapshot.key == self._current:
                font = item.font(0)
                font.setBold(True)
                item.setFont(0, font)
            self.tree.addTopLevelItem(item)

    def _snapshot_at(self, item: QTreeWidgetItem | None) -> TaskSnapshot | None:
        if item is None:
            return None
        return self._snapshots.get(str(item.data(0, Qt.ItemDataRole.UserRole)))

    def _clicked(self, item: QTreeWidgetItem, _column: int):
        snapshot = self._snapshot_at(item)
        if snapshot is not None and not snapshot.missing:
            self.open_requested.emit(str(snapshot.path))

    def _menu(self, position: QPoint):
        item = self.tree.itemAt(position)
        snapshot = self._snapshot_at(item)
        if snapshot is None:
            return
        menu = QMenu(self)
        opened = menu.addAction(tr("打开工作区"))
        assign = menu.addAction(tr("分配 / 改派 Agent…")) if not snapshot.is_main else None
        cleanup = menu.addAction(tr("清理已合并 worktree…")) if not snapshot.is_main else None
        clear = menu.addAction(tr("清除本分支登记…")) if snapshot.is_main and snapshot.pending else None
        chosen = menu.exec(self.tree.viewport().mapToGlobal(position))
        if chosen is None:
            return
        if chosen is opened and not snapshot.missing:
            self.open_requested.emit(str(snapshot.path))
        elif chosen is assign:
            self.assign_requested.emit(str(snapshot.path))
        elif chosen is cleanup:
            self.cleanup_requested.emit(str(snapshot.path))
        elif chosen is clear:
            self.clear_claims_requested.emit()
