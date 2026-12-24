from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit,
    QRadioButton, QVBoxLayout, QWidget,
)

from .collaboration import Agent, AgentTrailerConflict, Collaborators, agent_trailers, append_agent_trailer
from .gitrepo import CommitAuthor
from .widgets import dialog_buttons, label


class CommitDialog(QDialog):
    def __init__(self, parent, branch: str, file_count: int, message: str, collaborators: Collaborators,
                 *, forced_agent: Agent | None = None, attribution_error: str = ""):
        super().__init__(parent)
        self.setWindowTitle("确认提交")
        self.setMinimumWidth(490)
        self._message = message
        self._forced_agent = forced_agent
        self._attribution_error = attribution_error

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        layout.addWidget(label(f"{branch} · {file_count} 个文件", "sectionTitle"))

        choices = QHBoxLayout()
        self.mine = QRadioButton("我 · 当前 Git 作者")
        self.agent = QRadioButton("Agent")
        choices.addWidget(self.mine)
        choices.addWidget(self.agent)
        choices.addStretch(1)
        layout.addLayout(choices)

        self.agent_fields = QWidget()
        fields = QFormLayout(self.agent_fields)
        fields.setContentsMargins(0, 0, 0, 0)
        self.agent_picker = QComboBox()
        self.agent_picker.setAccessibleName("选择 Agent")
        self.agent_picker.setPlaceholderText("请选择本次使用的 Agent")
        fields.addRow("选择 Agent", self.agent_picker)
        self.agent_name = QLineEdit("Agent")
        self.agent_name.setReadOnly(True)
        fields.addRow("作者姓名", self.agent_name)
        self.agent_email = QComboBox()
        self.agent_email.setAccessibleName("Agent 正式邮箱")
        fields.addRow("正式邮箱", self.agent_email)
        layout.addWidget(self.agent_fields)

        self.detail = label("", "quiet")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        buttons = dialog_buttons(self, "确认提交", safe_default=True)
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
        self._fill_agent_fields()

    def _fill_agent_fields(self):
        agent = self.selected_agent()
        with QSignalBlocker(self.agent_email), QSignalBlocker(self.agent_name):
            self.agent_email.clear()
            if agent and agent.primary_email:
                self.agent_email.addItem(agent.primary_email)
            self.agent_name.setText(agent.name if agent else "")
        self._update()

    def _agent_changed(self, _index):
        self._fill_agent_fields()

    def author(self) -> CommitAuthor | None:
        if not self.agent.isChecked():
            return None
        agent = self.selected_agent()
        if agent is None or not agent.primary_email:
            return None
        return CommitAuthor(agent.name, agent.primary_email)

    def commit_message(self) -> str:
        agent = self.selected_agent() if self.agent.isChecked() else None
        if agent is None:
            return self._message
        return append_agent_trailer(self._message, agent.id)

    def can_submit(self) -> bool:
        if self._attribution_error:
            return False
        if self.mine.isChecked():
            return not agent_trailers(self._message)
        author = self.author()
        if not (self.selected_agent() and author and author.is_valid()):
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
        author = self.author()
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
            detail = f"已按文件登记或 worktree 归属自动使用「{self._forced_agent.name}」，提交说明会写入 Agent: {self._forced_agent.id}。"
        elif author is None and not self.mine.isChecked():
            detail = "请选择这次提交的作者。"
        elif self.mine.isChecked() and agent_trailers(self._message):
            detail = "提交说明已有 Agent 标记，与本人提交冲突。请清除该标记。"
        elif author is None and not self.mine.isChecked():
            detail = "请选择这次提交的作者。"
        elif not self._agents:
            detail = "可在「设置 → 协作者」添加 Agent。"
        elif agent is None:
            detail = "请选择本次使用的 Agent。"
        elif not agent.primary_email:
            detail = f"「{agent.name}」还没有正式邮箱，可在「设置 → 协作者」填写。"
        elif not author or not author.is_valid():
            detail = "请检查 Agent 姓名和正式邮箱。"
        elif conflict:
            detail = "提交说明中已经包含其他或冲突的 Agent 标记，请修改后再提交。"
        elif agent is not None:
            detail = f"提交说明末尾会写入结构化标记 Agent: {agent.id}。"
        else:
            detail = "Git 提交者记录当前执行提交的身份。"
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        self.confirm.setEnabled(self.can_submit())
