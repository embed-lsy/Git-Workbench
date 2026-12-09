from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit, QListWidget, QPushButton,
    QRadioButton, QVBoxLayout, QWidget,
)

from .collaboration import Collaborators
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
        self.agent_name = QLineEdit("Agent")
        fields.addRow("作者姓名", self.agent_name)
        self.agent_emails = QListWidget()
        self.agent_emails.setAccessibleName("Agent 作者邮箱")
        self.agent_emails.setMaximumHeight(94)
        fields.addRow("作者邮箱", self.agent_emails)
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
        self.agent_name.textChanged.connect(self._update)
        self.agent_emails.currentItemChanged.connect(self._update)
        self.set_collaborators(collaborators)

    def set_collaborators(self, collaborators: Collaborators):
        self._collaborators = collaborators
        previous = self.agent_emails.currentItem()
        previous_address = previous.text() if previous else ""
        addresses = sorted(collaborators.agent)
        with QSignalBlocker(self.agent_emails):
            self.agent_emails.clear()
            self.agent_emails.addItems(addresses)
            if previous_address in addresses:
                self.agent_emails.setCurrentRow(addresses.index(previous_address))
            elif len(addresses) == 1:
                self.agent_emails.setCurrentRow(0)
        self._update()

    def author(self) -> CommitAuthor | None:
        if not self.agent.isChecked():
            return None
        selected = self.agent_emails.currentItem()
        return CommitAuthor(self.agent_name.text().strip(), selected.text() if selected else "")

    def can_submit(self) -> bool:
        author = self.author()
        return self.mine.isChecked() or (author is not None and author.is_valid())

    def accept(self):
        if self.can_submit():
            super().accept()

    def commit_message(self) -> str:
        marker = self._collaborators.marker
        if self.agent.isChecked() and marker and marker.casefold() not in self._message.casefold():
            return f"{self._message.rstrip()}\n\n{marker}"
        return self._message

    def _update(self):
        author = self.author()
        self.agent_fields.setVisible(author is not None)
        self.confirm.setEnabled(self.can_submit())
        marker = self._collaborators.marker
        if author is None and not self.mine.isChecked():
            detail = "请选择这次提交的作者。"
        elif author is None:
            detail = "提交说明包含 Agent 标记，提交图会按此标记归类。" if (
                marker and marker.casefold() in self._message.casefold()
            ) else ""
        elif not self.agent_emails.count():
            detail = "可在「协作者设置…」添加 Agent 作者邮箱。"
        elif not author.email:
            detail = "请选择本次使用的 Agent 作者邮箱。"
        elif not author.is_valid():
            detail = "请填写有效的作者姓名并检查邮箱。"
        elif self.commit_message() != self._message:
            detail = f"提交说明末尾会附上项目标记「{marker}」。Git 提交者记录当前执行提交的身份。"
        elif author.email.casefold() in self._collaborators.mine and not marker:
            detail = "双方共用作者邮箱，配置 Agent 标记后，提交图可以自动区分。"
        else:
            detail = "Git 提交者记录当前执行提交的身份。"
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
