import codecs
import os
import stat
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from .icons import file_icon, toolbar_icon
from .source_syntax import SourceSyntax
from .widgets import DATA_ROLE, CodeView, label


from .i18n import tr
_PREVIEW_BYTES = 256 * 1024
_DIRECTORY_ROLE = Qt.ItemDataRole.UserRole + 1


class FilesPage(QWidget):
    file_selected = Signal(str)

    def __init__(self, submit):
        super().__init__()
        self._root: Path | None = None
        self._directories: dict[str, QTreeWidgetItem] = {}
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._directory_changed)

        self.sidebar = QWidget()
        layout = QVBoxLayout(self.sidebar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.location = label(tr("未打开项目"), "sidebarSection")
        self.location.setContentsMargins(12, 7, 8, 7)
        self.location.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.location)
        self.tree = QTreeWidget()
        self.tree.setObjectName("sideList")
        self.tree.setColumnCount(1)
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(14)
        self.tree.setMouseTracking(True)
        self.tree.itemExpanded.connect(self._expand_directory)
        self.tree.currentItemChanged.connect(self._select_file)
        layout.addWidget(self.tree, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.filename = label(tr("文件预览"), "breadcrumb")
        self.filename.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.filename)
        self.empty_preview = label(tr("在资源管理器中选择文件。"), "editorHint")
        self.empty_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty_preview, 1)
        self.preview = CodeView(indent_guides=True)
        self.syntax = SourceSyntax(self.preview.document(), submit)
        self.preview.hide()
        layout.addWidget(self.preview, 1)

    def set_project(self, root: Path | None):
        if root == self._root and (root is None or str(root) in self._directories):
            return
        watched = self._watcher.directories()
        if watched:
            self._watcher.removePaths(watched)
        self._directories.clear()
        with QSignalBlocker(self.tree):
            self.tree.clear()
        self._root = None
        self._select_file(None)
        self.location.setText((root.name or str(root)) if root else tr("未打开项目"))
        self.location.setToolTip(str(root) if root else "")
        if root is None:
            return
        try:
            self._root = root.resolve(strict=True)
        except OSError:
            self.location.setText(tr("无法读取项目目录。"))
            return
        self._read_directory(self._root, self.tree.invisibleRootItem())

    def close_preview(self):
        with QSignalBlocker(self.tree):
            self.tree.setCurrentItem(None)
        self._select_file(None)

    def _expand_directory(self, item):
        path = item.data(0, DATA_ROLE)
        if item.data(0, _DIRECTORY_ROLE) and path not in self._directories:
            self._read_directory(Path(path), item)

    def _directory_changed(self, path):
        item = self._directories.get(path)
        if item is not None:
            self._read_directory(Path(path), item)

    def _read_directory(self, path, parent):
        try:
            if path.resolve(strict=True) != path:
                return
            with os.scandir(path) as directory:
                entries = []
                for entry in directory:
                    if entry.name.casefold() == ".git" or entry.is_symlink():
                        continue
                    if os.name == "nt" and entry.stat(follow_symlinks=False).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT:
                        continue
                    entries.append((entry.name, entry.is_dir(follow_symlinks=False)))
        except OSError:
            if path == self._root:
                self.location.setText(tr("无法读取项目目录。"))
            return

        entries.sort(key=lambda info: (not info[1], info[0].casefold(), info[0]))
        available = set(entries)
        retained = set()
        for row in range(parent.childCount() - 1, -1, -1):
            child = parent.child(row)
            key = child.text(0), bool(child.data(0, _DIRECTORY_ROLE))
            if key in available:
                retained.add(key)
            else:
                if key[1]:
                    self._forget_directory(path / key[0])
                parent.takeChild(row)
        for row, (name, folder) in enumerate(entries):
            if (name, folder) in retained:
                continue
            item = QTreeWidgetItem([name])
            item.setData(0, DATA_ROLE, str(path / name))
            item.setData(0, _DIRECTORY_ROLE, folder)
            item.setIcon(0, toolbar_icon("folder", "#dcb67a") if folder else file_icon(name))
            if folder:
                item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            parent.insertChild(row, item)
        if path != self._root:
            parent.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)
        key = str(path)
        self._directories[key] = parent
        if key not in self._watcher.directories():
            self._watcher.addPath(key)

    def _forget_directory(self, path):
        for key in tuple(self._directories):
            if Path(key).is_relative_to(path):
                self._directories.pop(key)
                self._watcher.removePath(key)

    def _select_file(self, item):
        if not self._root or item is None:
            self.filename.setText(tr("文件预览"))
            self.filename.setToolTip("")
            self.syntax.display("", "")
            self.preview.hide()
            self.empty_preview.show()
            self.file_selected.emit("")
            return
        if item.data(0, _DIRECTORY_ROLE):
            return
        path = Path(item.data(0, DATA_ROLE))
        relative = path.relative_to(self._root)
        self.filename.setText("  ›  ".join((self._root.name or str(self._root), *relative.parts)))
        self.filename.setToolTip(str(path))
        self.empty_preview.hide()
        self.preview.show()
        self.file_selected.emit(relative.as_posix())
        try:
            root = self._root.resolve(strict=True)
            resolved = path.resolve(strict=True)
            if (any(part.casefold() == ".git" for part in resolved.relative_to(root).parts)
                    or not stat.S_ISREG(resolved.stat().st_mode)):
                self.syntax.display("", tr("所选路径无法预览。"))
                return
            with resolved.open("rb") as file:
                data = file.read(_PREVIEW_BYTES + 1)
        except (OSError, ValueError) as error:
            self.syntax.display("", tr("无法预览所选文件。\n{0}", error))
            return

        truncated = len(data) > _PREVIEW_BYTES
        data = data[:_PREVIEW_BYTES]
        filename = relative.name
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16", errors="replace")
        elif b"\0" in data:
            text = tr("二进制文件无法以文本预览。")
            filename = ""
        else:
            for encoding in ("utf-8-sig", "gb18030"):
                try:
                    text = codecs.getincrementaldecoder(encoding)().decode(data, final=not truncated)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                text = tr("无法识别该文件的文本编码。")
                filename = ""
        if truncated:
            text += tr("\n\n[仅显示文件开头 256 KiB]")
        self.syntax.display(filename, text)
