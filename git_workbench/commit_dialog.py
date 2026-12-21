from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit, QPushButton,
    QRadioButton, QVBoxLayout, QWidget,
)

from .collaboration import Agent, Collaborators
from .gitrepo import CommitAuthor
from .widgets import dialog_buttons, label


class CommitDialog(QDialog):
    def __init__(self, parent, branch: str, file_count: int, message: str, collaborators: Collaborators):
        super().__init__(parent)
        self.setWindowTitle("确认提交")
        self.setMinimumWidth(490)
        self._message = message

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
        fields.addRow("作者姓名", self.agent_name)
        self.agent_email = QComboBox()
        self.agent_email.setAccessibleName("Agent 作者邮箱")
        fields.addRow("作者邮箱", self.agent_email)
        self.configure = QPushButton("协作者设置…")
        self.configure.setAutoDefault(False)
        fields.addRow("", self.configure)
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
        self.agent_name.textChanged.connect(self._update)
        self.agent_email.currentIndexChanged.connect(self._update)
        self.set_collaborators(collaborators)

    def selected_agent(self) -> Agent | None:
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
            index = self.agent_picker.findData(previous) if previous else -1
            self.agent_picker.setCurrentIndex(index if index >= 0 else (0 if len(self._agents) == 1 else -1))
        self._fill_agent_fields()

    def _fill_agent_fields(self):
        agent = self.selected_agent()
        with QSignalBlocker(self.agent_email), QSignalBlocker(self.agent_name):
            self.agent_email.clear()
            if agent:
                self.agent_email.addItems(sorted(agent.emails))
            self.agent_name.setText(agent.name if agent else "")
        self._update()

    def _agent_changed(self, _index):
        self._fill_agent_fields()

    def author(self) -> CommitAuthor | None:
        if not self.agent.isChecked():
            return None
        return CommitAuthor(self.agent_name.text().strip(), self.agent_email.currentText().strip())

    def can_submit(self) -> bool:
        author = self.author()
        agent = self.selected_agent()
        return self.mine.isChecked() or bool(
            agent and author and author.is_valid()
            and (agent.marker or (len(self._collaborators.email_roles(author.email)) == 1
                                  and not self._contains_other_marker(agent)))
        )

    def _contains_other_marker(self, selected: Agent) -> bool:
        text = self._message.casefold()
        return any(agent.id != selected.id and agent.marker and agent.marker.casefold() in text
                   for agent in self._agents)

    def accept(self):
        if self.can_submit():
            super().accept()

    def commit_message(self) -> str:
        agent = self.selected_agent() if self.agent.isChecked() else None
        marker = agent.marker if agent else ""
        if marker:
            message = self._message.rstrip()
            text = message.casefold()
            if text.endswith("\n\n" + marker.casefold()):
                return self._message
            if self._contains_other_marker(agent) or marker.casefold() not in text:
                return f"{message}\n\n{marker}"
        return self._message

    def _update(self):
        author = self.author()
        self.agent_fields.setVisible(self.agent.isChecked())
        self.confirm.setEnabled(self.can_submit())
        agent = self.selected_agent() if self.agent.isChecked() else None
        marker = agent.marker if agent else ""
        if author is None and not self.mine.isChecked():
            detail = "请选择这次提交的作者。"
        elif author is None:
            names = "、".join(agent.name for agent in self._collaborators.agents
                             if agent.marker and agent.marker.casefold() in self._message.casefold())
            detail = f"提交说明包含 {names} 的标记，提交图会按此标记归类。" if names else ""
        elif not self._agents:
            detail = "可在「协作者设置…」添加 Agent。"
        elif agent is None:
            detail = "请选择本次使用的 Agent。"
        elif not self.agent_email.count():
            detail = f"「{agent.name}」还没有作者邮箱，可在「协作者设置…」填写。"
        elif not author.email:
            detail = "请选择本次使用的 Agent 作者邮箱。"
        elif not author.is_valid():
            detail = "请填写有效的作者姓名并检查邮箱。"
        elif self.commit_message() != self._message:
            detail = f"提交说明末尾会附上「{agent.name}」的标记「{marker}」。Git 提交者记录当前执行提交的身份。"
        elif not marker and len(self._collaborators.email_roles(author.email)) > 1:
            detail = "此邮箱被多个协作者共用。请为该 Agent 设置独立的提交标记。"
        elif not marker and self._contains_other_marker(agent):
            detail = "提交说明包含其他 Agent 的标记。请修改说明，或为当前 Agent 设置自己的标记。"
        else:
            detail = "Git 提交者记录当前执行提交的身份。"
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
