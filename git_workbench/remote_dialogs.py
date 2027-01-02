from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QVBoxLayout

from .gitrepo import PullContext, PullRequest, PushContext, PushRequest, Remote
from .icons import toolbar_icon
from .widgets import dialog_buttons, label, section_title


from .i18n import tr
def _remote_picker(remotes, *preferences, for_push=False):
    picker = QComboBox()
    for entry in remotes:
        picker.addItem(toolbar_icon("remote"), entry.push_title if for_push else entry.title, entry)
    by_name = {entry.name: index for index, entry in enumerate(remotes)}
    for name in preferences:
        if name in by_name:
            picker.setCurrentIndex(by_name[name])
            break
    return picker


class RemoteDialog(QDialog):
    def __init__(self, parent, remotes: tuple[Remote, ...], remembered_remote: str = ""):
        super().__init__(parent)
        self.setWindowTitle(tr("远程仓库"))
        self.setMinimumWidth(540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        layout.addWidget(section_title(tr("远程仓库"), "remote"))

        form = QFormLayout()
        self._existing = {name: remote for remote in remotes for name in (remote.name, remote.title)}
        self.name = QComboBox()
        self.name.setEditable(True)
        self.name.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.name.lineEdit().setPlaceholderText(tr("选择现有远程，或输入新名称"))
        for entry in remotes:
            self.name.addItem(toolbar_icon("remote"), entry.title, entry.name)
        for name in ("origin", "github", "gitee"):
            if name not in self._existing:
                self.name.addItem(name)
        preferred = self.name.findData(remembered_remote)
        if preferred >= 0:
            self.name.setCurrentIndex(preferred)

        self.address = QLineEdit()
        self.address.setPlaceholderText("https://github.com/owner/project.git")
        self.address_label = label(tr("仓库地址"))
        form.addRow(tr("远程名称"), self.name)
        form.addRow(self.address_label, self.address)
        layout.addLayout(form)
        self.addresses = label("", "endpointCard")
        self.addresses.setWordWrap(True)
        self.addresses.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.addresses)
        buttons = dialog_buttons(self, tr("添加远程"), cancel_text=tr("关闭"), icon_name="plus")
        self.confirm_button = next(
            item for item in buttons.buttons() if buttons.buttonRole(item) == QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.name.currentTextChanged.connect(self._update_selection)
        self.address.textChanged.connect(self._update_selection)
        layout.addWidget(buttons)
        self._update_selection()

    def selected_remote(self) -> Remote | None:
        return self._existing.get(self.name.currentText().strip())

    def _update_selection(self):
        remote = self.selected_remote()
        adding = remote is None
        self.address_label.setVisible(adding)
        self.address.setVisible(adding)
        self.addresses.setVisible(not adding)
        self.addresses.setText(
            tr("拉取地址\n") + ("\n".join(remote.display_fetch_urls) or tr("未配置"))
            + tr("\n\n推送地址\n") + ("\n".join(remote.display_urls) or tr("未配置"))
            if remote else ""
        )
        self.confirm_button.setText(tr("添加远程") if adding else tr("设为默认推送"))
        self.confirm_button.setIcon(toolbar_icon("plus" if adding else "check"))
        self.confirm_button.setEnabled(
            not adding or bool(self.name.currentText().strip() and self.address.text().strip())
        )


class PushDialog(QDialog):
    def __init__(self, parent, context: PushContext, remembered_remote: str = ""):
        super().__init__(parent)
        self.context = context
        self.setWindowTitle(tr("推送当前分支"))
        self.setMinimumWidth(565)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        layout.addWidget(section_title(tr("推送当前分支"), "push"))
        form = QFormLayout()
        form.addRow(tr("本地分支"), label(f"{context.head.branch} · {context.head.oid[:8]}"))
        default = context.default_remote(remembered_remote)
        self.remote = _remote_picker(context.remotes, default.name if default else "", for_push=True)
        form.addRow(tr("推送到"), self.remote)
        self.branch = QLineEdit()
        form.addRow(tr("目标分支"), self.branch)
        layout.addLayout(form)

        self.endpoints = label("", "endpointCard")
        self.endpoints.setWordWrap(True)
        self.endpoints.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.endpoints)
        self.set_upstream = QCheckBox(tr("将目标设为当前分支的上游"))
        self.set_upstream.setChecked(not context.upstream_remote)
        layout.addWidget(self.set_upstream)
        if context.upstream_remote:
            current_upstream = context.upstream_ref.removeprefix("refs/heads/")
            layout.addWidget(label(tr("当前上游  {0}/{1}", context.upstream_remote, current_upstream), "quiet"))

        buttons = dialog_buttons(self, tr("推送"), safe_default=True, icon_name="push")
        self.confirm_button = next(
            item for item in buttons.buttons() if buttons.buttonRole(item) == QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.branch.textChanged.connect(self._enable_push)
        self.remote.currentIndexChanged.connect(self._update_target)
        self._update_target()
        layout.addWidget(buttons)

    def _update_target(self):
        remote = self.remote.currentData()
        ref = self.context.upstream_ref if remote.name == self.context.upstream_remote else ""
        self.branch.setText(ref.removeprefix("refs/heads/") or self.context.head.branch)
        self.endpoints.setText("\n".join(remote.display_urls))
        self._enable_push()

    def _enable_push(self):
        self.confirm_button.setEnabled(bool(self.branch.text().strip()))

    def request(self) -> PushRequest:
        return PushRequest(self.context.head, self.remote.currentData(),
                           self.branch.text().strip().removeprefix("refs/heads/"), self.set_upstream.isChecked())


class PullDialog(QDialog):
    def __init__(self, parent, context: PullContext, remembered_remote: str = ""):
        super().__init__(parent)
        self.context = context
        self.setWindowTitle(tr("拉取到当前分支"))
        self.setMinimumWidth(565)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        layout.addWidget(section_title(tr("拉取到当前分支"), "pull"))
        form = QFormLayout()
        revision = context.head.oid[:8] if context.head.oid else tr("暂无提交")
        form.addRow(tr("本地分支"), label(f"{context.head.branch} · {revision}"))
        self.remote = _remote_picker(context.remotes, context.upstream_remote, remembered_remote, "origin")
        form.addRow(tr("远程仓库"), self.remote)
        self.branch = QLineEdit()
        form.addRow(tr("来源分支"), self.branch)
        layout.addLayout(form)

        self.endpoints = label("", "endpointCard")
        self.endpoints.setWordWrap(True)
        self.endpoints.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.endpoints)
        self.allow_merge = QCheckBox(tr("本地和远程分支已分叉时，允许创建合并提交"))
        layout.addWidget(self.allow_merge)
        layout.addWidget(label(tr("默认只执行快进更新。"), "quiet"))
        buttons = dialog_buttons(self, tr("拉取"), safe_default=True, icon_name="pull")
        self.confirm_button = next(
            item for item in buttons.buttons() if buttons.buttonRole(item) == QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.remote.currentIndexChanged.connect(self._update_target)
        self.branch.textChanged.connect(lambda text: self.confirm_button.setEnabled(bool(text.strip())))
        self._update_target()
        layout.addWidget(buttons)

    def _update_target(self):
        remote = self.remote.currentData()
        ref = self.context.upstream_ref if remote.name == self.context.upstream_remote else ""
        self.branch.setText(ref.removeprefix("refs/heads/") or self.context.head.branch)
        self.endpoints.setText("\n".join(remote.display_fetch_urls))

    def request(self) -> PullRequest:
        return PullRequest(self.context.head, self.remote.currentData(),
                           self.branch.text().strip(), self.allow_merge.isChecked())
