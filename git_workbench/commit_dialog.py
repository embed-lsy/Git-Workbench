from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QRadioButton, QVBoxLayout, QWidget,
)

from .collaboration import Agent, AgentTrailerConflict, Collaborators, agent_trailers, append_assisted_by, assisted_by_trailers
from .widgets import dialog_buttons, label


from .i18n import tr
class CommitDialog(QDialog):
    def __init__(self, parent, branch: str, file_count: int, message: str, collaborators: Collaborators,
                 *, forced_agent: Agent | None = None, attribution_error: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr("确认提交"))
        self.setMinimumWidth(490)
        self._message = message
        self._forced_agent = forced_agent
        self._attribution_error = attribution_error

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        layout.addWidget(label(tr("{0} · {1} 个文件", branch, file_count), "sectionTitle"))

        choices = QHBoxLayout()
        self.mine = QRadioButton(tr("我 · 本人提交"))
        self.agent = QRadioButton("Agent")
        choices.addWidget(self.mine)
        choices.addWidget(self.agent)
        choices.addStretch(1)
        layout.addLayout(choices)

        self.agent_fields = QWidget()
        fields = QFormLayout(self.agent_fields)
        fields.setContentsMargins(0, 0, 0, 0)
        self.agent_picker = QComboBox()
        self.agent_picker.setAccessibleName(tr("选择 Agent"))
        self.agent_picker.setPlaceholderText(tr("请选择本次使用的 Agent"))
        fields.addRow(tr("选择 Agent"), self.agent_picker)
        layout.addWidget(self.agent_fields)

        self.detail = label("", "quiet")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        buttons = dialog_buttons(self, tr("确认提交"), safe_default=True)
        self.confirm = next(item for item in buttons.buttons()
                            if buttons.buttonRole(item) == QDialogButtonBox.ButtonRole.AcceptRole)
        layout.addWidget(buttons)

        self.mine.toggled.connect(self._update)
        self.agent.toggled.connect(self._update)
        self.agent_picker.currentIndexChanged.connect(self._agent_changed)
        self.set_collaborators(collaborators)

    def selected_agent(self) -> Agent | None:
        if self._forced_agent is not None:
            return self._forced_agent
        index = self.agent_picker.currentIndex()
        return self._agents[index] if 0 <= index < len(self._agents) else None

    def set_collaborators(self, collaborators: Collaborators):
        self._collaborators = collaborators
        self._agents = collaborators.agents
        previous = self.agent_picker.currentData()
        with QSignalBlocker(self.agent_picker):
            self.agent_picker.clear()
            for agent in self._agents:
                self.agent_picker.addItem(agent.name, agent.id)
            target = self._forced_agent.id if self._forced_agent else previous
            index = self.agent_picker.findData(target) if target else -1
            self.agent_picker.setCurrentIndex(index if index >= 0 else (0 if len(self._agents) == 1 else -1))
        if self._forced_agent is not None:
            self.agent.setChecked(True)
            self.mine.setEnabled(False)
            self.agent.setEnabled(False)
            self.agent_picker.setEnabled(False)
        self._update()

    def _agent_changed(self, _index):
        self._update()

    def _message_has_agent_trailer(self) -> bool:
        return bool(assisted_by_trailers(self._message) or agent_trailers(self._message))

    def commit_message(self) -> str:
        agent = self.selected_agent() if self.agent.isChecked() else None
        if agent is None:
            return self._message
        return append_assisted_by(self._message, agent.name, legacy_id=agent.id)

    def can_submit(self) -> bool:
        if self._attribution_error:
            return False
        if self.mine.isChecked():
            return not self._message_has_agent_trailer()
        if self.selected_agent() is None:
            return False
        try:
            self.commit_message()
        except AgentTrailerConflict:
            return False
        return True

    def accept(self):
        if self.can_submit():
            super().accept()

    def _update(self):
        self.agent_fields.setVisible(self.agent.isChecked())
        agent = self.selected_agent() if self.agent.isChecked() else None
        conflict = False
        try:
            if agent is not None:
                self.commit_message()
        except AgentTrailerConflict:
            conflict = True
        if self._attribution_error:
            detail = self._attribution_error
        elif self._forced_agent is not None:
            detail = (tr("已按文件登记或 worktree 归属自动使用「{0}」，提交说明会写入 Assisted-by: {1}。作者仍是你本人。", self._forced_agent.name, self._forced_agent.name))
        elif self.mine.isChecked() and self._message_has_agent_trailer():
            detail = tr("提交说明已有 Agent 标记，与本人提交冲突。请清除该标记。")
        elif not self._agents:
            detail = tr("可在「设置 → 协作者」添加 Agent。")
        elif agent is None and self.agent.isChecked():
            detail = tr("请选择本次使用的 Agent。")
        elif conflict:
            detail = tr("提交说明中已经包含其他或冲突的 Agent 标记，请修改后再提交。")
        elif agent is not None:
            detail = tr("提交说明末尾会写入 Assisted-by: {0}。作者和提交者仍记录你本人的 Git 身份。", agent.name)
        elif self.mine.isChecked():
            detail = tr("提交作者和提交者都记录你本人的 Git 身份。")
        else:
            detail = tr("请选择这次提交的归属：本人，或一个 Agent。")
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        self.confirm.setEnabled(self.can_submit())
