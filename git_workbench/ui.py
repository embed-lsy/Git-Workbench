from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from threading import Event
from time import monotonic, time

from PySide6.QtCore import QDir, QEvent, QSettings, QSignalBlocker, QSize, QThreadPool, QTimer, Qt, QUrl, Slot
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
    QHBoxLayout, QHeaderView, QInputDialog, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QSizePolicy, QSlider, QSplitter, QStackedLayout, QStackedWidget,
    QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .boot import BOOT_SETTING, boot_animation_enabled
from .button_sound import play_action_sound
from .claims import ClaimStore
from .collaboration import Agent, Collaborators, activity_report, email_set, unique_id
from .committing import clear_committed_claims, commit_context
from .commit_dialog import CommitDialog
from .external_editor import ExternalEditorError, detect_editors, launch as launch_external_editor
from .files_page import FilesPage
from .gitrepo import (
    ACTION_NAMES as _ACTION_NAMES, CleanupRefused, FileChange, GitFailure, GitTimeout, NotRepository,
    PushContext, Remote, Repository, Snapshot, change_text,
)
from .icons import application_icon, file_icon, toolbar_icon
from .local_state import load_state, path_key
from .motion import PageReveal
from .recent_projects import RecentProjects, project_path_key
from .remote_dialogs import PullDialog, PushDialog, RemoteDialog
from .report import audit_payload, overrides_payload, parse_overrides, write_report
from .statistics_page import StatisticsPage
from .task_panel import TaskPanel
from .widgets import (
    DATA_ROLE, THEME, DiffView, FileReview, GraphDelegate, ProjectPicker, Task, WaveBackground,
    button, collaborator_graph_rows, dark_palette, dialog_buttons, graph_rows, icon_label, label, panel, section_title,
)
from .worktrees import (
    TaskSnapshot, assign_worktree, cleanup_worktree, create_worktree, immediate_task_snapshots,
    metadata_map, remove_agent_assignments, task_commit_details, task_conflicts, task_states,
)


from .i18n import AUTO, EN, LANGUAGE_SETTING as _LANGUAGE_SETTING, ZH, tr
from .updates import UPDATE_FREQUENCIES, UpdateCheckError, check_for_updates, is_check_due
from .version import __version__
_HISTORY_PAGE = 200
_READ_RETRY_DELAY = 15
_REFRESH_INTERVAL = 3.0
_INACTIVE_REFRESH_DELAY = 15.0
_TASK_REFRESH_INTERVAL = 10.0
_INACTIVE_TASK_DELAY = 30.0
_WORKSPACE, _HISTORY, _FILES, _REMOTES, _SETTINGS, _STATISTICS = range(6)
_OPEN_LAST_SETTING = "app/openLastProject"
_SOUND_ENABLED_SETTING = "app/actionSoundEnabled"
_SOUND_VOLUME_SETTING = "app/actionSoundVolume"
_EXTERNAL_EDITOR_COMMAND_SETTING = "app/externalEditorCommand"
_UPDATE_FREQUENCY_SETTING = "app/updateCheckFrequency"
_UPDATE_LAST_CHECK_SETTING = "app/updateLastCheck"
_UPDATE_POLL_INTERVAL_MS = 30 * 60 * 1000
_UPDATE_START_DELAY_MS = 1500
_UPDATE_FREQUENCY_CAPTIONS = (
    ("daily", "每天"),
    ("weekly", "每周"),
    ("monthly", "每月"),
    ("never", "从不"),
)


def table(headers):
    widget = QTreeWidget()
    widget.setHeaderLabels(headers)
    widget.setRootIsDecorated(False)
    widget.setUniformRowHeights(True)
    widget.setAlternatingRowColors(True)
    widget.setMouseTracking(True)
    return widget


class Workbench(QMainWindow):
    def __init__(self, settings: QSettings | None = None, *, auto_update: bool = True):
        super().__init__()
        self.settings = settings
        self.recent_projects = RecentProjects(settings)
        self.repo: Repository | None = None
        self._unverified_folder: Path | None = None
        self.data: Snapshot | None = None
        self.limit = _HISTORY_PAGE
        self.checked: set[str] = set()
        self._epoch = 0
        self._busy = self._polling = self._previewing = self._scan_failed = False
        self._refresh_after = 0.0
        self._refresh_paused = False
        self._window_active = True
        self._last_scan = 0.0
        self._last_task_refresh = 0.0
        self._file_stamp = None
        self._loaded_preview = None
        self._work_diff_path = None
        self._commit_target = self._commit_files_loaded = None
        self._commit_listing = False
        self._history_target = None
        self.collaborators = Collaborators()
        self._statistics_running = False
        self._statistics_key = self._statistics_cache = None
        self._last_output = ""
        self._restore_refresh_pending = False
        self._remote_operation = ""
        self._remotes: tuple[Remote, ...] | GitFailure | None = None
        self._remotes_loading = False
        self._rendered_remotes = None
        self._next_task = 0
        self._tasks = {}
        self._sidebar_width = 290
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._scan_pool = QThreadPool(self)
        self._scan_pool.setMaxThreadCount(2)
        self._scan_request = None
        self._scan_epoch = None
        self._open_pool = QThreadPool(self)
        self._open_pool.setMaxThreadCount(1)
        self._remote_pool = QThreadPool(self)
        self._remote_pool.setMaxThreadCount(1)
        self._statistics_pool = QThreadPool(self)
        self._statistics_pool.setMaxThreadCount(1)
        self._sound_pool = QThreadPool(self)
        self._sound_pool.setMaxThreadCount(1)
        self._sound_generation = 0
        self._update_pool = QThreadPool(self)
        self._update_pool.setMaxThreadCount(1)
        self._update_busy = False
        self._update_auto = False
        self._update_url = ""
        self._task_snapshots: tuple[TaskSnapshot, ...] = ()
        self._task_request = None
        self._task_pool = QThreadPool(self)
        self._task_pool.setMaxThreadCount(2)

        self.setWindowTitle(tr("Git 工作台"))
        self.setWindowIcon(application_icon())
        self.resize(1300, 830)
        self.setMinimumSize(940, 600)
        self.setPalette(dark_palette(self.palette()))
        self.setStyleSheet(THEME)
        self._build()
        self.reveal = PageReveal(self)
        self._enable()

        self.timer = QTimer(self)
        self.timer.setInterval(round(_REFRESH_INTERVAL * 1000))
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.task_timer = QTimer(self)
        self.task_timer.setInterval(round(_TASK_REFRESH_INTERVAL * 1000))
        self.task_timer.timeout.connect(self._refresh_tasks)
        self.task_timer.start()
        self.update_timer = QTimer(self)
        self.update_timer.setInterval(_UPDATE_POLL_INTERVAL_MS)
        self.update_timer.timeout.connect(self._auto_check_updates)
        self._update_start_timer = QTimer(self)
        self._update_start_timer.setSingleShot(True)
        self._update_start_timer.setInterval(_UPDATE_START_DELAY_MS)
        self._update_start_timer.timeout.connect(self._auto_check_updates)
        if auto_update and self.settings is not None:
            self.update_timer.start()
            self._update_start_timer.start()

    def _build(self):
        self.backdrop = WaveBackground()
        self.setCentralWidget(self.backdrop)
        outer = QVBoxLayout(self.backdrop)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        top = QFrame()
        top.setObjectName("topBar")
        bar = QHBoxLayout(top)
        bar.setContentsMargins(10, 4, 8, 4)
        bar.setSpacing(4)
        bar.addWidget(icon_label(application_icon(), 20))
        bar.addSpacing(8)
        self.new_button = button(tr("新建仓库…"), self._new_project_dialog, icon_name="plus")
        self.new_button.setShortcut(QKeySequence(QKeySequence.StandardKey.New))
        self.new_button.setToolTip(tr("新建仓库（Ctrl+N）"))
        self.open_button = button(tr("打开仓库…"), self._choose_repo, icon_name="folder")
        self.open_button.setShortcut(QKeySequence(QKeySequence.StandardKey.Open))
        self.open_button.setToolTip(tr("打开仓库（Ctrl+O）"))
        for control in (self.new_button, self.open_button):
            control.setObjectName("toolbarButton")
            bar.addWidget(control)
        bar.addStretch(1)

        self.project_picker = ProjectPicker()
        self.project_picker.setObjectName("projectPicker")
        self.project_picker.setPlaceholderText(tr("最近项目"))
        self.project_picker.setAccessibleName(tr("最近项目"))
        self.project_picker.setToolTip(tr("切换最近项目（Esc 收起列表）"))
        self.project_picker.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.project_picker.setMinimumWidth(154)
        self.project_picker.setMaximumWidth(410)
        self.project_picker.setMaxVisibleItems(12)
        self.project_picker.activated.connect(self._select_project)
        self._update_project_picker()
        bar.addWidget(self.project_picker, 3)
        bar.addStretch(1)

        self.refresh_button = button(tr("刷新"), self._refresh_now, icon_name="refresh")
        self.refresh_button.setToolTip(tr("立即刷新当前仓库"))
        self.pause_button = button(tr("暂停刷新"), self._toggle_refresh_pause)
        self.pause_button.setCheckable(True)
        self.pause_button.setToolTip(tr("暂停自动刷新（手动刷新仍然可用）"))
        self.pull_button = self._button_with_sound(tr("拉取…"), self._choose_pull, sound="pull", icon_name="pull")
        self.pull_button.setToolTip(tr("将选定的远程分支拉取到当前本地分支"))
        self.push_button = self._button_with_sound(tr("推送…"), self._choose_push, sound="push", icon_name="push")
        self.push_button.setToolTip(tr("推送当前分支到选定的远程仓库"))
        self.remote_target = QPushButton(tr("推送目标"))
        self.remote_target.setIcon(toolbar_icon("remote"))
        self.remote_target.setMaximumWidth(235)
        self.remote_target_menu = QMenu(self.remote_target)
        self.remote_target_menu.setToolTipsVisible(True)
        self.remote_target_menu.aboutToShow.connect(self._fill_remote_target_menu)
        self.remote_target.setMenu(self.remote_target_menu)
        self.sidebar_toggle = button("", self._toggle_sidebar, icon_name="sidebar")
        self.sidebar_toggle.setAccessibleName(tr("切换主侧栏"))
        self.sidebar_toggle.setToolTip(tr("收起主侧栏（Ctrl+B）"))
        for control in (self.refresh_button, self.pause_button, self.pull_button, self.remote_target,
                        self.push_button, self.sidebar_toggle):
            control.setObjectName("toolbarButton")
            bar.addWidget(control)
        outer.addWidget(top)

        self.activity_bar = QProgressBar()
        self.activity_bar.setObjectName("activityBar")
        self.activity_bar.setTextVisible(False)
        self.activity_bar.setRange(0, 0)
        self.activity_bar.setFixedHeight(2)
        outer.addWidget(self.activity_bar)

        main = QHBoxLayout()
        main.setSpacing(0)
        rail = QFrame()
        rail.setObjectName("activityRail")
        rail.setFixedWidth(48)
        navigation = QVBoxLayout(rail)
        navigation.setContentsMargins(0, 0, 1, 2)
        navigation.setSpacing(0)
        self.nav = QButtonGroup(self)
        main.addWidget(rail)
        self.content_splitter = QSplitter()
        self.content_splitter.setHandleWidth(3)
        self.content_splitter.setChildrenCollapsible(False)
        main.addWidget(self.content_splitter, 1)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setMinimumWidth(217)
        self.sidebar.setMaximumWidth(520)
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(0)
        self.page_title = label(tr("源代码管理"), "pageTitle")
        self.page_title.setFixedHeight(35)
        self.page_title.setContentsMargins(14, 0, 8, 0)
        sidebar_layout.addWidget(self.page_title)
        self.sidebar_pages = QStackedWidget()
        sidebar_layout.addWidget(self.sidebar_pages, 1)
        self.content_splitter.addWidget(self.sidebar)

        editor_area = QWidget()
        body = QVBoxLayout(editor_area)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.remote_feedback = label()
        self.remote_feedback.setWordWrap(True)
        self.remote_feedback.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.remote_feedback.hide()
        body.addWidget(self.remote_feedback)
        self.operation_box = QFrame()
        self.operation_box.setObjectName("operation")
        operation = QHBoxLayout(self.operation_box)
        operation.setContentsMargins(11, 4, 8, 4)
        self.operation_label = label()
        self.operation_label.setWordWrap(True)
        operation.addWidget(self.operation_label, 1)
        self.external_button = button(tr("用外部编辑器打开…"), self._show_external_editor_menu, icon_name="files")
        self.external_button.setToolTip(tr("用 VS Code、Trae 或自定义命令打开所选冲突文件，在编辑器中解决冲突"))
        self.resolve_button = button(tr("标记已解决"), self._resolve, icon_name="check")
        self.finish_button = button(tr("完成合并"), self._finish_merge, icon_name="merge")
        self.abort_button = button(tr("取消合并…"), self._abort_merge, icon_name="close")
        for control in (self.external_button, self.resolve_button, self.finish_button, self.abort_button):
            operation.addWidget(control)
        body.addWidget(self.operation_box)
        self.task_notice = label()
        self.task_notice.setObjectName("taskNotice")
        self.task_notice.setWordWrap(True)
        self.task_notice.hide()
        body.addWidget(self.task_notice)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("editors")
        self.tabs.setDocumentMode(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.tabs.setIconSize(QSize(15, 15))
        tab_bar = self.tabs.tabBar()
        tab_bar.setObjectName("editorTabs")
        tab_bar.setDrawBase(False)
        tab_bar.setExpanding(False)
        self.project_files = FilesPage(self._submit)
        self.statistics = StatisticsPage()
        self.statistics.filters_changed.connect(self._refresh_statistics)
        self.statistics.commit_requested.connect(self._open_statistics_commit)
        self.statistics.export_requested.connect(self._export_report)
        self.statistics.details.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.statistics.details.customContextMenuRequested.connect(self._statistics_context_menu)
        pages = (
            (tr("源代码管理"), tr("变更文件"), "branch", *self._build_workspace()),
            (tr("分支与历史"), tr("提交图"), "graph", *self._build_history()),
            (tr("资源管理器"), tr("文件预览"), "files", self.project_files.sidebar, self.project_files),
            (tr("远程仓库"), tr("远程"), "remote", *self._build_remotes()),
            (tr("设置"), tr("设置"), "settings", *self._build_settings()),
            (tr("统计"), tr("统计"), "statistics", self.statistics.sidebar, self.statistics),
        )
        for _, title, icon, side, editor in pages:
            self.sidebar_pages.addWidget(side)
            index = self.tabs.addTab(editor, toolbar_icon(icon), title)
            close_button = QToolButton()
            close_button.setObjectName("tabClose")
            close_button.setIcon(toolbar_icon("close", "#b7b7b7"))
            close_button.setIconSize(QSize(14, 14))
            close_button.setFixedSize(19, 19)
            close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            close_button.setAccessibleName(tr("关闭标签页"))
            close_button.setToolTip(tr("关闭标签页（Ctrl+W）"))
            close_button.clicked.connect(lambda checked=False, target=index: self._close_tab(target))
            tab_bar.setTabButton(index, tab_bar.ButtonPosition.RightSide, close_button)
        for index in (_FILES, _WORKSPACE, _HISTORY, _STATISTICS, _REMOTES, _SETTINGS):
            name, _, icon, _, _ = pages[index]
            control = button("", lambda checked=False, target=index: self._open_view(target, toggle=True))
            control.setObjectName("activityButton")
            control.setCheckable(True)
            control.setFixedSize(47, 47)
            control.setIconSize(QSize(25, 25))
            control.setAccessibleName(name)
            shortcut = "（Ctrl+Shift+E）" if index == _FILES else "（Ctrl+Shift+G）" if index == _WORKSPACE else ""
            control.setToolTip(name + shortcut)
            control.setIcon(toolbar_icon(icon, "#8c8c8c"))
            control.toggled.connect(lambda checked, item=control, glyph=icon: item.setIcon(
                toolbar_icon(glyph, "#e5e5e5" if checked else "#8c8c8c")
            ))
            self.nav.addButton(control, index)
            if index == _SETTINGS:
                navigation.addStretch(1)
            navigation.addWidget(control)
        self.nav.button(_WORKSPACE).setChecked(True)
        self.change_badge = label("", "changeBadge")
        self.change_badge.setParent(self.nav.button(_WORKSPACE))
        self.change_badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.change_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.change_badge.hide()

        editor_content = QWidget()
        self.editor_pages = QStackedLayout(editor_content)
        self.editor_pages.setContentsMargins(0, 0, 0, 0)
        self.editor_empty = label(tr("从左侧打开页面，或按 Ctrl+Shift+E 浏览文件。"), "editorHint")
        self.editor_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.editor_pages.addWidget(self.tabs)
        self.editor_pages.addWidget(self.editor_empty)
        self.tabs.currentChanged.connect(self._page_changed)
        tab_bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tab_bar.customContextMenuRequested.connect(self._tab_menu)
        self.project_files.file_selected.connect(self._file_tab_changed)
        self.work_review.currentChanged.connect(self._selection_changed)
        self.commit_review.currentChanged.connect(self._selection_changed)
        body.addWidget(editor_content, 1)
        self.content_splitter.addWidget(editor_area)
        self.content_splitter.setStretchFactor(0, 0)
        self.content_splitter.setStretchFactor(1, 1)
        self.content_splitter.setSizes([self._sidebar_width, self.width() - 48 - self._sidebar_width])
        outer.addLayout(main, 1)

        footer_panel = QFrame()
        footer_panel.setObjectName("statusBar")
        footer = QHBoxLayout(footer_panel)
        footer.setContentsMargins(9, 1, 6, 1)
        footer.setSpacing(7)
        footer.addWidget(icon_label(toolbar_icon("branch"), 15))
        self.head_badge = label(tr("未打开仓库"), "branchBadge")
        self.head_badge.setMaximumWidth(310)
        footer.addWidget(self.head_badge)
        self.upstream_badge = label("", "branchBadge")
        self.upstream_badge.setMaximumWidth(255)
        self.upstream_badge.hide()
        footer.addWidget(self.upstream_badge)
        footer.addSpacing(10)
        self.notice_icon = icon_label(toolbar_icon("info"), 14)
        footer.addWidget(self.notice_icon)
        self.notice = label(tr("新建仓库或打开本地文件夹开始。"), "quiet")
        self.notice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self.notice, 1)
        self.sync_label = label("", "quiet")
        footer.addWidget(self.sync_label)
        self.details_button = button(tr("操作详情"), self._show_details, icon_name="details")
        self.details_button.setObjectName("statusButton")
        self.details_button.setEnabled(False)
        footer.addWidget(self.details_button)
        outer.addWidget(footer_panel)

        for keys, action in (
            ("Ctrl+B", self._toggle_sidebar),
            ("Ctrl+W", lambda: self._close_tab(self._active_view())),
            ("Ctrl+Shift+E", lambda: self._open_view(_FILES)),
            ("Ctrl+Shift+G", lambda: self._open_view(_WORKSPACE)),
        ):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(action)

        # Blocks each page reveals in order after a switch; the first group is the one to read first.
        self._reveals = {
            _WORKSPACE: ((self.work_review.widget(0),), (self.sidebar_pages.widget(_WORKSPACE),),
                         (self.work_review.widget(1),)),
            _HISTORY: ((self.tabs.widget(_HISTORY).widget(0),), (self.sidebar_pages.widget(_HISTORY),),
                       (self.tabs.widget(_HISTORY).widget(1),)),
            _FILES: ((self.project_files.sidebar,), (self.project_files,)),
            _REMOTES: ((self.tabs.widget(_REMOTES),), (self.sidebar_pages.widget(_REMOTES),)),
            _SETTINGS: ((self.sidebar_pages.widget(_SETTINGS),), (self.auto_open.parentWidget(),),
                        (self.identity_button.parentWidget(),), (self.collaborator_button.parentWidget(),),
                        (self.sound_enabled.parentWidget(),)),
        }

    def _open_view(self, index, *, toggle=False):
        if toggle and index == self._active_view():
            self._toggle_sidebar()
            return
        self._show_sidebar(True)
        self._select_editor_tab(index)

    def _active_view(self):
        index = self.tabs.currentIndex()
        return index if index >= 0 and self.tabs.isTabVisible(index) else -1

    def _select_editor_tab(self, index):
        previous = self._active_view()
        with QSignalBlocker(self.tabs):
            self.tabs.setTabVisible(index, True)
            self.tabs.setCurrentIndex(index)
        if index != previous:
            self._page_changed(index)

    def _close_tab(self, index):
        if index >= 0:
            self._close_tabs((index,))

    def _close_tabs(self, indexes):
        previous = self._active_view()
        with QSignalBlocker(self.tabs), QSignalBlocker(self.work_review), QSignalBlocker(self.commit_review):
            for index in indexes:
                if not self.tabs.isTabVisible(index):
                    continue
                self.tabs.setTabVisible(index, False)
                if index == _FILES:
                    self.project_files.close_preview()
                elif index == _WORKSPACE:
                    self.work_review.show_files()
                elif index == _HISTORY:
                    self.commit_review.show_files()
        current = self._active_view()
        if current != previous:
            self._page_changed(current)
        else:
            self._selection_changed()

    def _tab_menu(self, position):
        tab_bar = self.tabs.tabBar()
        menu = QMenu(tab_bar)
        close_all = menu.addAction(tr("关闭所有标签页"))
        chosen = menu.exec(tab_bar.mapToGlobal(position))
        menu.deleteLater()
        if chosen is close_all:
            self._close_tabs(range(self.tabs.count()))

    def _toggle_sidebar(self):
        self._show_sidebar(self.sidebar.isHidden())

    def _show_sidebar(self, show):
        if show == (not self.sidebar.isHidden()):
            return
        if not show:
            self._sidebar_width = self.content_splitter.sizes()[0] or self._sidebar_width
        self.sidebar.setVisible(show)
        if show:
            available = self.content_splitter.width() - self.content_splitter.handleWidth()
            self.content_splitter.setSizes([self._sidebar_width, available - self._sidebar_width])
        self.sidebar_toggle.setToolTip(tr("{0}主侧栏（Ctrl+B）", tr("收起") if show else tr("展开")))

    def _page_changed(self, index):
        self.backdrop.animate_page_change()
        if index < 0:
            self.editor_pages.setCurrentWidget(self.editor_empty)
            self._selection_changed()
            return
        self.editor_pages.setCurrentWidget(self.tabs)
        self.nav.button(index).setChecked(True)
        self.page_title.setText(self.nav.button(index).accessibleName())
        self.sidebar_pages.setCurrentIndex(index)
        if index == _FILES:
            self.project_files.set_project(self.repo.root if self.repo else self._unverified_folder)
        elif index == _REMOTES:
            self.refresh()
        elif index == _STATISTICS:
            self._refresh_statistics()
        if index == _STATISTICS:
            self.statistics.play_reveal()
        elif self.data is not None:
            groups = self._reveals.get(index)
            if groups:
                self.reveal.play(*groups)
        self._selection_changed()

    def _file_tab_changed(self, path):
        self.tabs.setTabText(_FILES, Path(path).name if path else tr("文件预览"))
        self.tabs.setTabToolTip(_FILES, path)
        self.tabs.setTabIcon(_FILES, file_icon(path) if path else toolbar_icon("files"))
        if path and self.sidebar_pages.currentIndex() == _FILES:
            self._select_editor_tab(_FILES)

    def _build_workspace(self):
        changes = QWidget()
        layout = QVBoxLayout(changes)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        commit = QVBoxLayout()
        commit.setContentsMargins(10, 2, 10, 12)
        commit.setSpacing(6)
        self.message = QPlainTextEdit()
        self.message.setFixedHeight(64)
        self.message.setPlaceholderText(tr("提交说明"))
        self.message.setAccessibleName(tr("提交说明"))
        self.message.textChanged.connect(self._enable)
        commit.addWidget(self.message)
        self.commit_button = self._button_with_sound(tr("提交…"), self._commit, sound="commit", primary=True, icon_name="check")
        commit.addWidget(self.commit_button)
        self.commit_hint = label("", "quiet")
        self.commit_hint.setWordWrap(True)
        commit.addWidget(self.commit_hint)
        layout.addLayout(commit)

        self.task_panel = TaskPanel()
        self.task_panel.open_requested.connect(self._open_task_path)
        self.task_panel.new_requested.connect(self._new_worktree)
        self.task_panel.assign_requested.connect(self._assign_worktree)
        self.task_panel.cleanup_requested.connect(self._cleanup_worktree)
        self.task_panel.clear_claims_requested.connect(self._clear_claims)
        layout.addWidget(self.task_panel)

        row = QHBoxLayout()
        row.setContentsMargins(12, 3, 7, 4)
        row.setSpacing(6)
        row.addWidget(label(tr("变更"), "sidebarSection"))
        self.file_count = label("0", "fileCount")
        self.file_count.setFixedHeight(18)
        self.file_count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.file_count)
        row.addStretch(1)
        self.select_all = button(tr("全部勾选"), self._toggle_all, icon_name="check")
        self.select_all.setObjectName("toolbarButton")
        layout.addLayout(row)
        layout.addStretch(1)

        self.files = table([tr("勾选"), tr("文件路径"), tr("状态")])
        self.files.setAccessibleName(tr("变更文件"))
        self.files.setTextElideMode(Qt.TextElideMode.ElideRight)
        header = self.files.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.files.setColumnWidth(0, 52)
        self.files.setColumnWidth(2, 140)
        self.files.itemChanged.connect(self._file_checked)
        self.files.itemSelectionChanged.connect(self._selection_changed)
        self.work_review = FileReview(self.files, selection_tools=(self.select_all,))
        self.work_review.diff_requested.connect(self._open_work_diff)
        self.file_diff = self.work_review.diff
        return changes, self.work_review

    def _build_history(self):
        branch_panel = QWidget()
        layout = QVBoxLayout(branch_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        branches_title = label(tr("本地分支"), "sidebarSection")
        branches_title.setContentsMargins(12, 4, 8, 4)
        layout.addWidget(branches_title)
        self.branches = QListWidget()
        self.branches.setObjectName("sideList")
        self.branches.setAccessibleName(tr("本地分支"))
        self.branches.setMouseTracking(True)
        self.branches.itemSelectionChanged.connect(self._enable)
        self.create_button = button(tr("新建…"), self._create_branch, icon_name="plus")
        self.switch_button = button(tr("切换"), self._switch_branch, icon_name="switch")
        self.merge_button = button(tr("合并…"), self._merge, icon_name="merge")
        self.delete_button = button(tr("删除…"), self._delete_branch, icon_name="trash")
        row = QHBoxLayout()
        row.setContentsMargins(5, 0, 5, 3)
        row.setSpacing(0)
        for control in (self.create_button, self.switch_button, self.merge_button, self.delete_button):
            control.setObjectName("toolbarButton")
            row.addWidget(control)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addWidget(self.branches, 1)

        vertical = QSplitter(Qt.Orientation.Vertical)
        vertical.setHandleWidth(3)
        log_panel, layout = panel(margins=(12, 7, 12, 7), spacing=5)
        row = QHBoxLayout()
        row.addWidget(section_title(tr("提交图"), "graph"), 1)
        self.graph_mode = QComboBox()
        self.graph_mode.addItems([tr("按分支"), tr("按协作者")])
        self.graph_mode.currentIndexChanged.connect(self._redraw_history)
        row.addWidget(self.graph_mode)
        self.locate_head_button = button(tr("定位当前 HEAD"), self._locate_head, icon_name="target")
        row.addWidget(self.locate_head_button)
        self.more_button = button(tr("加载更多历史"), self._more_history, icon_name="history")
        row.addWidget(self.more_button)
        layout.addLayout(row)

        legend = QHBoxLayout()
        legend.setSpacing(5)
        self.role_focus = QButtonGroup(self)
        self.role_focus.setExclusive(False)
        self.role_chips = {}
        self.role_chips_layout = QHBoxLayout()
        self.role_chips_layout.setSpacing(5)
        legend.addLayout(self.role_chips_layout)
        legend.addStretch(1)
        layout.addLayout(legend)

        self.history = table([tr("图谱"), tr("提交说明"), tr("分支 / 标签"), tr("协作者"), tr("日期"), tr("短哈希")])
        self.history_graph = GraphDelegate(self.history)
        self.history.setItemDelegateForColumn(0, self.history_graph)
        self._rebuild_role_chips()
        header = self.history.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, 67), (2, 153), (3, 112), (4, 98), (5, 81)):
            self.history.setColumnWidth(column, width)
        self.history.itemSelectionChanged.connect(self._selection_changed)
        self.history.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self._show_commit_roles)
        layout.addWidget(self.history)
        vertical.addWidget(log_panel)

        commit_panel, layout = panel(margins=(0, 0, 0, 0), spacing=0)
        row = QHBoxLayout()
        row.setContentsMargins(12, 5, 12, 5)
        row.addWidget(icon_label(toolbar_icon("commit"), 16))
        self.commit_title = label(tr("提交变更"), "quiet")
        self.commit_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.commit_title, 1)
        self.restore_button = button(tr("恢复到此版本…"), self._restore, primary=True, icon_name="restore")
        row.addWidget(self.restore_button)
        layout.addLayout(row)
        self.restore_feedback = label()
        self.restore_feedback.setWordWrap(True)
        self.restore_feedback.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.restore_feedback.hide()
        layout.addWidget(self.restore_feedback)
        self.commit_files = table([tr("文件路径"), tr("变动")])
        self.commit_files.header().setStretchLastSection(False)
        self.commit_files.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.commit_files.setColumnWidth(1, 102)
        self.commit_files.itemSelectionChanged.connect(self._selection_changed)
        self.commit_review = FileReview(self.commit_files)
        self.commit_review.summary.setText(tr("选择提交以查看变更文件"))
        self.commit_review.diff_requested.connect(self._open_commit_diff)
        self.commit_diff = self.commit_review.diff
        layout.addWidget(self.commit_review, 1)
        vertical.addWidget(commit_panel)
        vertical.setChildrenCollapsible(False)
        vertical.setSizes([370, 260])
        return branch_panel, vertical

    def _build_remotes(self):
        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 3, 0, 0)
        self.remote_names = QListWidget()
        self.remote_names.setObjectName("sideList")
        self.remote_names.setAccessibleName(tr("远程仓库"))
        self.remote_names.setMouseTracking(True)
        side_layout.addWidget(self.remote_names)

        frame, layout = panel()
        row = QHBoxLayout()
        self.remote_caption = label(tr("打开仓库后可查看远程。"), "quiet")
        row.addWidget(self.remote_caption, 1)
        self.remote_button = button(tr("配置远程…"), self._manage_remotes, icon_name="remote")
        row.addWidget(self.remote_button)
        layout.addLayout(row)
        self.remote_table = table([tr("名称"), tr("拉取地址"), tr("推送地址")])
        self.remote_table.setColumnWidth(0, 155)
        self.remote_table.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.remote_table, 1)
        self.remote_names.currentRowChanged.connect(
            lambda row: self.remote_table.setCurrentItem(self.remote_table.topLevelItem(row))
        )
        self.remote_table.currentItemChanged.connect(
            lambda item, previous: self.remote_names.setCurrentRow(
                self.remote_table.indexOfTopLevelItem(item) if item is not None else -1
            )
        )
        return side, frame

    def _push_remotes(self) -> tuple[Remote, ...]:
        return tuple(remote for remote in self._remotes if remote.push_urls) if isinstance(self._remotes, tuple) else ()

    def _current_push_remote(self, remotes: tuple[Remote, ...]) -> Remote | None:
        if self.repo is None:
            return None
        remembered = self.recent_projects.remote_for(self.repo.root)
        if self.data is None:
            return next((remote for remote in remotes if remote.name == remembered), None)
        snapshot = self.data
        context = PushContext(
            snapshot.work.head, remotes, snapshot.upstream_remote, snapshot.upstream_ref, snapshot.preferred_remote,
        )
        return context.default_remote(remembered)

    def _update_remote_target(self):
        choices = self._push_remotes()
        current = self._current_push_remote(choices)
        title = tr("推送目标")
        if current:
            title = tr("推送目标 · {0}", current.push_title)
            message = tr("默认推送到 {0}", current.push_title)
            detail = "\n".join((title, *current.display_urls))
        elif self.repo is None:
            message = detail = tr("打开仓库后可查看远程。")
        elif self._remotes is None:
            title = tr("推送目标 · 读取中")
            message = detail = tr("正在读取远程仓库…")
        elif isinstance(self._remotes, GitFailure):
            title = tr("推送目标 · 读取失败")
            message = detail = str(self._remotes)
        else:
            title = tr("推送目标 · 选择远程") if choices else tr("推送目标 · 未配置")
            message = detail = tr("选择当前项目的推送远程。") if choices else tr("当前仓库还未配置可推送的远程。")
        metrics = self.remote_target.fontMetrics()
        caption = current.push_title if current and metrics.horizontalAdvance(title) > 185 else title
        caption = metrics.elidedText(caption, Qt.TextElideMode.ElideMiddle, 185)
        self.remote_target.setText(caption.replace("&", "&&"))
        self.remote_target.setAccessibleName(title)
        self.remote_target.setToolTip(detail)
        self.remote_caption.setText(message)
        self.remote_caption.setToolTip(self._remotes.details if isinstance(self._remotes, GitFailure) else "")

    def _fill_remote_target_menu(self):
        menu = self.remote_target_menu
        menu.clear()
        choices = self._push_remotes()
        current = self._current_push_remote(choices)
        for remote in choices:
            item = menu.addAction(toolbar_icon("remote"), remote.push_title.replace("&", "&&"))
            item.setCheckable(True)
            item.setChecked(remote == current)
            item.setToolTip("\n".join(remote.display_urls))
            item.triggered.connect(lambda _checked=False, name=remote.name: self._select_push_remote(name))
        if choices:
            menu.addSeparator()
        menu.addAction(toolbar_icon("remote"), tr("配置远程…"), self._manage_remotes)

    def _select_push_remote(self, name):
        remote = next((entry for entry in self._push_remotes() if entry.name == name), None)
        if self.repo is None or self._busy or remote is None:
            return
        saved = self.recent_projects.remember_remote(self.repo.root, name)
        self._update_remote_target()
        notice = tr("当前项目的推送目标已切换为 {0}", remote.push_title) if saved else tr("当前项目的推送偏好保存失败。")
        self._set_notice(notice, fail=not saved, success=saved)

    def _refresh_remotes(self):
        repo, epoch = self.repo, self._epoch
        if repo is None or self._busy or self._remotes_loading:
            return
        self._remotes_loading = True

        def loaded(remotes, error):
            if self.repo is not repo:
                return
            self._remotes_loading = False
            if epoch == self._epoch:
                if error and not isinstance(error, GitFailure):
                    error = GitFailure(tr("无法读取远程仓库。"), str(error))
                self._show_remotes(error if error is not None else remotes)
            elif self._remotes is None:
                self._refresh_remotes()

        self._submit(repo.remotes, loaded, pool=self._remote_pool)

    def _show_remotes(self, remotes):
        self._remotes = remotes
        self._update_remote_target()
        remotes = remotes if isinstance(remotes, tuple) else ()
        if self._rendered_remotes == remotes:
            return
        selected = self.remote_names.currentItem()
        selected_name = selected.data(DATA_ROLE) if selected is not None else None
        selected_row = 0
        self._rendered_remotes = remotes
        self.remote_table.clear()
        self.remote_names.clear()
        for index, remote in enumerate(remotes):
            item = QListWidgetItem(toolbar_icon("remote"), remote.title)
            item.setData(DATA_ROLE, remote.name)
            self.remote_names.addItem(item)
            if selected_name == remote.name:
                selected_row = index
            fetch, push = remote.display_fetch_urls, remote.display_urls
            row = QTreeWidgetItem([remote.title, "  ·  ".join(fetch) or "—", "  ·  ".join(push) or "—"])
            row.setIcon(0, toolbar_icon("remote"))
            for column, endpoints in ((1, fetch), (2, push)):
                row.setToolTip(column, "\n".join(endpoints))
            self.remote_table.addTopLevelItem(row)
        if remotes:
            self.remote_names.setCurrentRow(selected_row)

    def _build_settings(self):
        sections = QListWidget()
        sections.setObjectName("sideList")
        sections.setAccessibleName(tr("设置分类"))
        for name, icon in ((tr("启动"), "settings"), (tr("提交身份"), "user"), (tr("协作者"), "user"), (tr("操作音效"), "sound"), (tr("关于"), "info")):
            sections.addItem(QListWidgetItem(toolbar_icon(icon), name))
        sections.setCurrentRow(0)

        page = QScrollArea()
        page.setObjectName("settingsPage")
        page.viewport().setObjectName("settingsViewport")
        page.setWidgetResizable(True)
        page.setFrameShape(QFrame.Shape.NoFrame)
        form = QWidget()
        form.setObjectName("settingsContent")
        layout = QVBoxLayout(form)
        layout.setContentsMargins(26, 20, 26, 20)
        layout.setSpacing(12)
        page.setWidget(form)
        form.setAutoFillBackground(False)
        page.viewport().setAutoFillBackground(False)

        startup, content = panel(margins=(14, 12, 14, 12), spacing=12)
        startup.setObjectName("settingsCard")
        content.addWidget(section_title(tr("启动"), "settings"))
        self.auto_open = QCheckBox(tr("启动时打开最近项目"))
        self.auto_open.setChecked(self.settings.value(_OPEN_LAST_SETTING, True, type=bool)
                                  if self.settings is not None else True)
        self.auto_open.toggled.connect(self._save_auto_open)
        content.addWidget(self.auto_open)
        self.boot_animation = QCheckBox(tr("启动时播放开机动画"))
        self.boot_animation.setChecked(boot_animation_enabled(self.settings))
        self.boot_animation.toggled.connect(self._save_boot_animation)
        content.addWidget(self.boot_animation)
        language_row = QHBoxLayout()
        language_row.addWidget(label(tr("语言")))
        self.language_select = QComboBox()
        self.language_select.addItems([tr("跟随系统"), "简体中文", "English"])
        preference = (self.settings.value(_LANGUAGE_SETTING, AUTO, type=str)
                      if self.settings is not None else AUTO)
        self.language_select.setCurrentIndex((AUTO, ZH, EN).index(preference)
                                             if preference in (AUTO, ZH, EN) else 0)
        self.language_select.currentIndexChanged.connect(self._save_language)
        language_row.addWidget(self.language_select, 1)
        content.addLayout(language_row)
        content.addWidget(label(tr("切换语言后重启应用生效。"), "quiet"))
        layout.addWidget(startup)

        identity, content = panel(margins=(14, 12, 14, 12), spacing=8)
        identity.setObjectName("settingsCard")
        row = QHBoxLayout()
        row.addWidget(section_title(tr("提交身份"), "user"), 1)
        self.identity_button = button(tr("编辑姓名和邮箱…"), self._identity, icon_name="user")
        row.addWidget(self.identity_button)
        content.addLayout(row)
        self.identity_scope = label(tr("打开仓库后可修改当前仓库的提交身份。"), "quiet")
        self.identity_scope.setWordWrap(True)
        content.addWidget(self.identity_scope)
        layout.addWidget(identity)

        collaborators, content = panel(margins=(14, 12, 14, 12), spacing=8)
        collaborators.setObjectName("settingsCard")
        row = QHBoxLayout()
        row.addWidget(section_title(tr("协作者"), "user"), 1)
        self.collaborator_button = button(tr("管理协作者…"), self._configure_collaborators, icon_name="user")
        row.addWidget(self.collaborator_button)
        self.export_overrides_button = button(tr("导出归类表…"), self._export_overrides, icon_name="details")
        self.export_overrides_button.setToolTip(tr("导出当前项目的本机手动归类表（JSON）"))
        row.addWidget(self.export_overrides_button)
        self.import_overrides_button = button(tr("导入归类表…"), self._import_overrides, icon_name="folder")
        self.import_overrides_button.setToolTip(tr("从 JSON 文件导入本机手动归类表"))
        row.addWidget(self.import_overrides_button)
        content.addLayout(row)
        self.collaborator_scope = label("", "quiet")
        self.collaborator_scope.setWordWrap(True)
        content.addWidget(self.collaborator_scope)
        layout.addWidget(collaborators)

        sounds, content = panel(margins=(14, 12, 14, 12), spacing=8)
        sounds.setObjectName("settingsCard")
        content.addWidget(section_title(tr("操作音效"), "sound"))
        self.sound_enabled = QCheckBox(tr("启用提交、推送和拉取音效"))
        self.sound_enabled.setChecked(self.settings.value(_SOUND_ENABLED_SETTING, True, type=bool)
                                      if self.settings is not None else True)
        content.addWidget(self.sound_enabled)

        volume_row = QHBoxLayout()
        volume_row.addWidget(label(tr("音量")))
        self.sound_volume = QSlider(Qt.Orientation.Horizontal)
        self.sound_volume.setAccessibleName(tr("操作音效音量"))
        self.sound_volume.setRange(0, 100)
        self.sound_volume.setPageStep(10)
        self.sound_volume.setTracking(False)
        self.sound_volume.setValue(self.settings.value(_SOUND_VOLUME_SETTING, 35, type=int)
                                   if self.settings is not None else 35)
        volume_row.addWidget(self.sound_volume, 1)
        self.sound_level = label("", "quiet")
        self.sound_level.setMinimumWidth(44)
        self.sound_level.setAlignment(Qt.AlignmentFlag.AlignCenter)
        volume_row.addWidget(self.sound_level)
        self.sound_preview = QPushButton(tr("试听音效"))
        self.sound_preview.setIcon(toolbar_icon("sound"))
        previews = QMenu(self.sound_preview)
        for action, caption in (("commit", tr("提交")), ("push", tr("推送")), ("pull", tr("拉取"))):
            item = previews.addAction(caption)
            item.triggered.connect(lambda _checked=False, sound=action: self._play_action_sound(sound))
        self.sound_preview.setMenu(previews)
        volume_row.addWidget(self.sound_preview)
        content.addLayout(volume_row)
        self.sound_status = label("", "quiet")
        self.sound_status.hide()
        content.addWidget(self.sound_status)
        self.sound_enabled.toggled.connect(self._update_sound_settings)
        self.sound_volume.valueChanged.connect(self._update_sound_settings)
        self.sound_volume.sliderMoved.connect(lambda value: self.sound_level.setText(f"{value}%"))
        self._update_sound_settings(save=False)
        layout.addWidget(sounds)

        about, content = panel(margins=(14, 12, 14, 12), spacing=8)
        about.setObjectName("settingsCard")
        content.addWidget(section_title(tr("关于"), "info"))
        content.addWidget(label(tr("当前版本：{0}", __version__)))
        frequency_row = QHBoxLayout()
        frequency_row.addWidget(label(tr("检查频率")))
        self.update_frequency = QComboBox()
        self.update_frequency.setAccessibleName(tr("自动检查更新频率"))
        for value, caption in _UPDATE_FREQUENCY_CAPTIONS:
            self.update_frequency.addItem(tr(caption), value)
        preference = self._update_frequency()
        self.update_frequency.setCurrentIndex(UPDATE_FREQUENCIES.index(preference))
        self.update_frequency.currentIndexChanged.connect(self._save_update_frequency)
        frequency_row.addWidget(self.update_frequency, 1)
        content.addLayout(frequency_row)
        update_row = QHBoxLayout()
        self.update_button = button(tr("检查更新"), lambda: self._check_updates(), icon_name="refresh")
        self.update_button.setToolTip(tr("从项目发布页检查是否有新版本"))
        update_row.addWidget(self.update_button)
        self.update_page_button = button(tr("打开发布页"), self._open_release_page, icon_name="target")
        self.update_page_button.hide()
        update_row.addWidget(self.update_page_button)
        update_row.addStretch(1)
        content.addLayout(update_row)
        self.update_status = label("", "quiet")
        self.update_status.setWordWrap(True)
        content.addWidget(self.update_status)
        layout.addWidget(about)

        layout.addStretch(1)
        anchors = (startup, identity, collaborators, sounds, about)
        sections.currentRowChanged.connect(lambda row: page.ensureWidgetVisible(anchors[row], 0, 10) if row >= 0 else None)
        return sections, page

    def _update_frequency(self) -> str:
        if self.settings is None:
            return "daily"
        value = self.settings.value(_UPDATE_FREQUENCY_SETTING, "daily", type=str)
        return value if value in UPDATE_FREQUENCIES else "daily"

    def _save_update_frequency(self, index):
        if self.settings is None:
            return
        value = UPDATE_FREQUENCIES[index] if 0 <= index < len(UPDATE_FREQUENCIES) else "daily"
        self.settings.setValue(_UPDATE_FREQUENCY_SETTING, value)
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            self._set_notice(tr("无法保存更新设置。"), fail=True)
            return
        if value != "never":
            QTimer.singleShot(0, self._auto_check_updates)

    def _auto_check_updates(self):
        if self.settings is None or self._update_busy:
            return
        frequency = self._update_frequency()
        if frequency == "never":
            return
        try:
            last = float(self.settings.value(_UPDATE_LAST_CHECK_SETTING, 0.0) or 0.0)
        except (TypeError, ValueError):
            last = 0.0
        if not is_check_due(last, frequency, time()):
            return
        self._check_updates(auto=True)

    def _check_updates(self, *, auto=False):
        if self._update_busy:
            return
        self._update_busy = True
        self._update_auto = auto
        self.update_button.setEnabled(False)
        self.update_page_button.hide()
        self.update_status.setText(tr("正在检查更新…"))
        self._submit(check_for_updates, self._update_checked, pool=self._update_pool)

    def _update_checked(self, info, error):
        auto = self._update_auto
        self._update_auto = False
        self._update_busy = False
        self.update_button.setEnabled(True)
        if self.settings is not None:
            self.settings.setValue(_UPDATE_LAST_CHECK_SETTING, str(time()))
            self.settings.sync()
        if error is not None:
            self._update_url = ""
            self.update_page_button.hide()
            message = str(error) if isinstance(error, UpdateCheckError) else tr("检查更新失败：{0}", error)
            self.update_status.setText(message)
            return
        self._update_url = info.url
        if info.available:
            self.update_status.setText(tr("发现新版本 {0}（当前 {1}）。", info.latest, info.current))
            self.update_page_button.setVisible(bool(info.url))
            if auto:
                self._set_notice(tr("发现新版本 {0}（当前 {1}）。可在 设置 → 关于 查看。", info.latest, info.current))
        else:
            self.update_status.setText(tr("当前已是最新版本（{0}）。", info.current))
            self.update_page_button.hide()

    def _open_release_page(self):
        url = QUrl(self._update_url)
        if url.scheme() in ("http", "https"):
            QDesktopServices.openUrl(url)

    def _save_startup(self, setting, value):
        if self.settings is not None:
            self.settings.setValue(setting, value)
            self.settings.sync()
            if self.settings.status() != QSettings.Status.NoError:
                self._set_notice(tr("无法保存启动设置。"), fail=True)

    def _save_auto_open(self, enabled):
        self._save_startup(_OPEN_LAST_SETTING, enabled)

    def _save_boot_animation(self, enabled):
        self._save_startup(BOOT_SETTING, enabled)

    def _save_language(self, index):
        """Stores the preference; `tr` resolves it on the next start."""
        self._save_startup(_LANGUAGE_SETTING, (AUTO, ZH, EN)[index])
        self._set_notice(tr("切换语言后重启应用生效。"), success=True)

    def _update_sound_settings(self, _value=None, *, save=True):
        self._sound_generation += 1
        enabled, volume = self.sound_enabled.isChecked(), self.sound_volume.value()
        self.sound_volume.setEnabled(enabled)
        self.sound_preview.setEnabled(enabled and volume > 0)
        self.sound_level.setText(f"{volume}%")
        self.sound_status.hide()
        if save and self.settings is not None:
            self.settings.setValue(_SOUND_ENABLED_SETTING, enabled)
            self.settings.setValue(_SOUND_VOLUME_SETTING, volume)
            self.settings.sync()
            if self.settings.status() != QSettings.Status.NoError:
                self._set_notice(tr("无法保存音效设置。"), fail=True)

    def _button_with_sound(self, text, action, *, sound, **options):
        def clicked():
            self._play_action_sound(sound)
            action()

        return button(text, clicked, **options)

    def _play_action_sound(self, action):
        volume = self.sound_volume.value()
        if not self.sound_enabled.isChecked() or not volume:
            return
        generation = self._sound_generation

        def play():
            if generation == self._sound_generation:
                play_action_sound(action, volume)

        def finished(_result, error):
            if generation != self._sound_generation:
                return
            self.sound_status.setText(tr("无法播放音效，请检查 Windows 音频输出。") if error else "")
            self.sound_status.setToolTip(str(error) if error else "")
            self.sound_status.setVisible(error is not None and self.sound_enabled.isChecked())

        self._submit(play, finished, pool=self._sound_pool)

    def _submit(self, work, complete, priority=0, *, pool=None):
        self._next_task += 1
        task = Task(self._next_task, work)
        task.signals.finished.connect(self._complete_task, Qt.ConnectionType.QueuedConnection)
        self._tasks[task.task_id] = (task, complete)
        (self._pool if pool is None else pool).start(task, priority)

    @Slot(int, object, object)
    def _complete_task(self, task_id, value, error):
        _task, callback = self._tasks.pop(task_id)
        callback(value, error)

    def _set_notice(self, text, output="", *, fail=False, success=False):
        self.notice.setText(text)
        self.notice.setToolTip(text)
        tone = "#f48771" if fail else "#89d185" if success else ""
        self.notice.setStyleSheet(f"color: {tone}; font-weight: 600;" if tone else "")
        name = "warning" if fail else "check" if success else "info"
        self.notice_icon.setPixmap(toolbar_icon(name, tone or "#ababab").pixmap(
            QSize(14, 14), self.notice_icon.devicePixelRatioF()
        ))
        self._last_output = output
        self.details_button.setEnabled(bool(output))

    def _error(self, error):
        details = error.details if isinstance(error, GitFailure) else f"{type(error).__name__}: {error}"
        self._set_notice(str(error), details, fail=True)
        if str(error).startswith(tr("合并遇到冲突")):
            self._open_view(_WORKSPACE)

    def _show_details(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("Git 操作详情"))
        dialog.resize(750, 440)
        layout = QVBoxLayout(dialog)
        heading = label(self.notice.text())
        heading.setWordWrap(True)
        layout.addWidget(heading)
        output = DiffView()
        output.display(self._last_output)
        layout.addWidget(output, 1)
        close = button(tr("关闭"), dialog.accept, icon_name="close")
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        dialog.exec()

    def _action(self, heading, work, finished, *, failed=None, pool=None):
        if self._busy:
            return
        self._epoch += 1
        self._cancel_task_refresh()
        self._busy = True
        if not self._remote_operation:
            self.remote_feedback.hide()
        self._set_notice(heading)
        self._enable()

        def done(value, error):
            self._busy = False
            if error is None:
                finished(value)
            else:
                self._error(error)
                if failed:
                    failed(error)
            self._enable()
            self.refresh()
            QTimer.singleShot(0, self._refresh_tasks)

        self._submit(work, done, priority=1, pool=pool)

    def _write(self, work, done_text, *, after=None):
        def done(result):
            self._set_notice(done_text, result.output, success=True)
            if after:
                after()

        self._action(tr("正在执行 Git 操作…"), work, done)

    def _choose_repo(self):
        parent = str(self.repo.root) if self.repo else QDir.currentPath()
        folder = QFileDialog.getExistingDirectory(self, tr("打开本地文件夹"), parent)
        if folder:
            self.open_repo(folder, offer_init=True)

    def _new_project_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("新建 Git 仓库"))
        dialog.setMinimumWidth(550)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        layout.addWidget(section_title(tr("新建 Git 仓库"), "plus"))
        form = QFormLayout()
        name = QLineEdit()
        name.setPlaceholderText(tr("输入新文件夹名称"))
        form.addRow(tr("文件夹名称"), name)
        folder = QLineEdit(str(self.repo.root.parent) if self.repo else QDir.homePath())
        folder.setReadOnly(True)

        def browse():
            destination = QFileDialog.getExistingDirectory(dialog, tr("选择上级文件夹"), folder.text())
            if destination:
                folder.setText(destination)

        row = QHBoxLayout()
        row.addWidget(folder, 1)
        row.addWidget(button(tr("浏览…"), browse, icon_name="folder"))
        form.addRow(tr("保存到"), row)
        layout.addLayout(form)
        layout.addWidget(label(tr("在所选目录下创建新文件夹，初始分支为 main。"), "quiet"))
        buttons = dialog_buttons(dialog, tr("创建仓库"), icon_name="plus")
        confirm = next(widget for widget in buttons.buttons()
                       if buttons.buttonRole(widget) == QDialogButtonBox.ButtonRole.AcceptRole)
        confirm.setEnabled(False)
        name.textChanged.connect(lambda text: confirm.setEnabled(bool(text.strip())))
        layout.addWidget(buttons)
        name.setFocus()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            parent, project_name = folder.text(), name.text()
            self._load_project(tr("正在创建 Git 仓库…"), lambda: Repository.create(parent, project_name), initialized=True)

    def _update_project_picker(self):
        picker = self.project_picker
        entries = self.recent_projects.entries
        counts = Counter(entry.path.name.casefold() for entry in entries)
        folder = self.repo.root if self.repo else self._unverified_folder
        current = project_path_key(folder) if folder is not None else None
        current_index = -1
        picker.blockSignals(True)
        picker.clear()
        for entry in entries:
            title = entry.path.name or str(entry.path)
            if counts[entry.path.name.casefold()] > 1:
                title = f"{title} · {entry.path.parent}"
            picker.addItem(toolbar_icon("folder"), title, str(entry.path))
            index = picker.count() - 1
            picker.setItemData(index, str(entry.path), Qt.ItemDataRole.ToolTipRole)
            if project_path_key(entry.path) == current:
                current_index = index
        picker.setCurrentIndex(current_index)
        picker.setToolTip(tr("最近项目\n{0}", folder) if folder is not None else tr("最近打开的 Git 仓库"))
        picker.blockSignals(False)

    def _select_project(self, index):
        folder = self.project_picker.itemData(index)
        if folder and (self.repo is None or project_path_key(folder) != project_path_key(self.repo.root)):
            self.open_repo(folder)

    def open_last_project(self):
        entries = self.recent_projects.entries
        if self.auto_open.isChecked() and entries:
            self.open_repo(entries[0].path, automatic=True)

    def open_repo(self, folder: str | Path, *, automatic=False, offer_init=False):
        if self._busy:
            return
        key = project_path_key(folder)
        remembered = next((entry.path for entry in self.recent_projects.entries
                           if project_path_key(entry.path) == key), None)
        browsing = self.repo is None and remembered is not None
        if self.repo is None:
            self._refresh_after = 0.0
        if browsing:
            self._unverified_folder = remembered
            self.setWindowTitle(tr("{0} — Git 工作台", remembered.name))
            self.head_badge.setText(tr("正在验证 Git 仓库…"))
            self.sync_label.setText(tr("正在验证 Git…"))
            self.work_review.summary.setText(tr("正在验证 Git 仓库…"))
            self._update_project_picker()
            if self._active_view() == _FILES:
                self.project_files.set_project(remembered)

        def failed(error):
            self._update_project_picker()
            if browsing:
                self.head_badge.setText(tr("Git 验证待刷新"))
                self.sync_label.setText(tr("等待重试"))
                self.work_review.summary.setText(tr("Git 仓库待验证"))
                if isinstance(error, GitTimeout):
                    self._refresh_after = monotonic() + _READ_RETRY_DELAY
            if automatic:
                prefix = tr("已打开项目目录。") if browsing else tr("上次的项目无法打开。")
                self._set_notice(f"{prefix}{error}", self._last_output, fail=True)
            elif offer_init and isinstance(error, NotRepository):
                if self._confirm(
                    tr("初始化 Git 仓库"),
                    tr("{0}\n\n此文件夹尚未用 Git 管理。初始化后可以在 main 分支提交已有文件。", folder),
                    tr("初始化 Git"),
                ):
                    self._load_project(tr("正在初始化 Git 仓库…"), lambda: Repository.initialize(folder), initialized=True)
                else:
                    self._set_notice(tr("已取消初始化 Git。"))

        self._load_project(tr("正在读取仓库…"), lambda: Repository.open(folder), failed=failed)

    def _load_project(self, heading, get_repo, *, initialized=False, failed=None):
        def done(repo):
            keep_view = (self._unverified_folder is not None
                         and project_path_key(self._unverified_folder) == project_path_key(repo.root))
            self._unverified_folder = None
            self.repo = repo
            if self._scan_request is not None:
                self._scan_request.set()
                self._scan_request = None
            self._polling = False
            self.limit = _HISTORY_PAGE
            self.data = None
            self._scan_failed = False
            self._refresh_after = 0.0
            self.collaborators = self.recent_projects.collaborators_for(self.repo.root)
            try:
                self._task_snapshots = immediate_task_snapshots(repo)
            except (GitFailure, OSError, ValueError):
                self._task_snapshots = (TaskSnapshot(repo.root, True, loading=True),)
            self._apply_current_task_state()
            self._rebuild_role_chips()
            self._restore_refresh_pending = False
            self._history_target = None
            self._work_diff_path = self._commit_target = self._commit_files_loaded = None
            self._statistics_key = self._statistics_cache = None
            self.statistics.clear(tr("打开统计以查看提交记录。"))
            self.statistics.set_branches(())
            with QSignalBlocker(self.files), QSignalBlocker(self.branches), QSignalBlocker(self.history):
                self.files.clear()
                self.branches.clear()
                self.history.clear()
            self.work_review.show_files()
            self.work_review.summary.setText(tr("正在读取工作区…"))
            self.commit_review.show_files()
            self.commit_files.clear()
            self.commit_review.summary.setText(tr("选择提交以查看变更文件"))
            self._set_restore_feedback("")
            self.checked.clear()
            self.file_count.setText("—")
            self.change_badge.hide()
            self.message.clear()
            self._file_stamp = self._loaded_preview = None
            saved = self.recent_projects.remember(self.repo.root)
            self._update_project_picker()
            if not keep_view:
                self.project_files.set_project(None)
            self._remotes_loading = False
            self._show_remotes(None)
            self.upstream_badge.hide()
            self.identity_scope.setText(tr("应用于当前仓库\n{0}", self.repo.root))
            self.setWindowTitle(tr("{0} — Git 工作台", self.repo.root.name))
            self.head_badge.setText(tr("正在读取 HEAD…"))
            self.head_badge.setToolTip("")
            self.sync_label.setText(tr("正在读取 Git…"))
            if not keep_view:
                self._select_editor_tab(_WORKSPACE)
            message = tr("Git 已就绪 · {0}", self.repo.root.name) if initialized else tr("已打开 {0}", self.repo.root.name)
            if not saved:
                message += tr(" · 最近项目保存失败")
            self._set_notice(message, fail=not saved, success=saved)

        self._action(heading, get_repo, done, failed=failed, pool=self._open_pool)

    def _cancel_task_refresh(self):
        if self._task_request is not None:
            self._task_request.set()
            self._task_request = None

    def _refresh_tasks(self, *, force: bool = False):
        now = monotonic()
        if not force and not self._window_active and now - self._last_task_refresh < _INACTIVE_TASK_DELAY:
            return
        if self.repo is None or self._task_request is not None or self._busy:
            return
        self._last_task_refresh = now
        repo, profile, epoch = self.repo, self.collaborators, self._epoch
        request = self._task_request = Event()
        previous = self.data if self._scan_epoch == epoch else None
        pending = {}
        remaining = 1

        def active():
            return request is self._task_request and epoch == self._epoch

        def publish(rows, *, final_conflicts: bool = False):
            old = {row.key: row for row in self._task_snapshots}
            merged = []
            for row in rows:
                if not final_conflicts:
                    previous_row = old.get(row.key)
                    if (previous_row is not None and previous_row.head == row.head
                            and previous_row.changed == row.changed):
                        row = replace(row, conflict=row.conflict or previous_row.conflict,
                                      conflict_paths=previous_row.conflict_paths,
                                      conflict_with=previous_row.conflict_with)
                merged.append(replace(row, pending=pending.get(row.key, ())))
            self._task_snapshots = tuple(merged)
            self._apply_current_task_state()

        def finish():
            nonlocal remaining
            remaining -= 1
            if not remaining:
                self._task_request = None

        def read_claims(primary):
            if request.is_set():
                return (), ()
            claims = load_state(primary.repo)["claims"]
            branch = primary.work.head.branch
            if not branch or not any(isinstance(claim, dict) and claim.get("workspace") == primary.snapshot.key
                                     and claim.get("branch") == branch for claim in claims):
                return (), ()
            # A cached workspace scan can precede changes made by another process.
            state = primary.work if previous is None or primary.repo is not repo else None
            return ClaimStore(primary.repo, profile).pending_state(state=state)

        def claims_done(primary, result, error):
            if not active():
                return
            if error is None:
                counts, invalidated = result
                pending[primary.snapshot.key] = counts
                publish(self._task_snapshots)
                if invalidated:
                    self._set_notice(tr("{0}部分文件登记已自动失效：", '；'.join(invalidated)), fail=True)
            finish()

        def states_done(states, error):
            nonlocal remaining
            if not active():
                return
            if error is not None:
                self._task_snapshots = tuple(replace(row, loading=False, error=str(error)) if row.loading else row
                                             for row in self._task_snapshots)
                self._apply_current_task_state()
                finish()
                return
            old = {row.key: row for row in self._task_snapshots}
            for state in states:
                if state.snapshot.key in old:
                    pending[state.snapshot.key] = old[state.snapshot.key].pending
            publish(tuple(state.snapshot for state in states))

            def conflicts_done(rows, error):
                if active():
                    if error is None:
                        publish(rows, final_conflicts=True)
                    finish()

            def details_done(rows, error):
                if not active():
                    return
                if error is not None:
                    finish()
                    return
                publish(rows)
                if sum(bool(row.head) for row in rows) < 2:
                    finish()
                    return
                self._submit(lambda: task_conflicts(rows, states, cancelled=request.is_set),
                             conflicts_done, pool=self._task_pool)

            subjects = {commit.oid: commit.subject for commit in self.data.history} if self.data else {}
            self._submit(lambda: task_commit_details(repo, states, subjects, cancelled=request.is_set),
                         details_done, priority=1, pool=self._task_pool)
            primary = next((state for state in states if state.snapshot.is_main and state.work is not None), None)
            if primary is not None:
                remaining += 1
                self._submit(lambda: read_claims(primary), lambda value, err: claims_done(primary, value, err),
                             pool=self._task_pool)

        self._submit(lambda: task_states(repo, previous.work if previous else None, cancelled=request.is_set),
                     states_done, priority=1, pool=self._task_pool)

    def _apply_current_task_state(self):
        if self.repo is None:
            return
        if self.data is None:
            self.task_panel.set_tasks(self._task_snapshots, self.collaborators, self.repo.root)
            self._mark_occupied_branches()
            key = path_key(self.repo.root)
            self._show_task_notice(next((row for row in self._task_snapshots if row.key == key), None))
            return
        work = self.data.work
        key = path_key(self.repo.root)
        snapshots = []
        current = None
        for snapshot in self._task_snapshots:
            if snapshot.key == key:
                unresolved = any(change.conflicted for change in work.changes) or bool(work.operation)
                same_head = snapshot.head == (work.head.oid or "")
                snapshot = replace(
                    snapshot, head=work.head.oid or "", branch=work.head.branch or "",
                    changed=len(work.changes), clean=not work.changes,
                    unresolved=unresolved, conflict=unresolved or (same_head and bool(snapshot.conflict_paths)),
                    conflict_paths=snapshot.conflict_paths if same_head else (),
                    conflict_with=snapshot.conflict_with if same_head else (),
                    latest=next((commit.subject for commit in self.data.history if commit.oid == work.head.oid),
                                snapshot.latest if same_head else ""),
                    loading=False,
                )
                current = snapshot
            snapshots.append(snapshot)
        self.task_panel.set_tasks(tuple(snapshots), self.collaborators, self.repo.root)
        self._mark_occupied_branches()
        self._show_task_notice(current)

    def _show_task_notice(self, current):
        if current is not None and current.conflict:
            if current.unresolved:
                text = tr("当前工作区存在 Git 冲突。请先解决冲突再继续操作。")
            else:
                paths = "、".join(current.conflict_paths[:3])
                others = "、".join(current.conflict_with[:3])
                text = tr("其他任务修改了相同路径：{0}。涉及 {1}。", paths, others)
            self.task_notice.setText(text)
            self.task_notice.setStyleSheet("padding: 5px 10px; color: #f48771; background: #3a2020;")
            self.task_notice.show()
        else:
            self.task_notice.hide()

    def _refresh_now(self):
        self._refresh_after = 0.0
        if self.repo is None and self._unverified_folder is not None:
            self.open_repo(self._unverified_folder)
            return
        self._statistics_key = None
        self._refresh_statistics()
        self._refresh_remotes()
        self.refresh(force=True)
        self._refresh_tasks(force=True)

    def _refresh_status_text(self) -> str:
        if self._refresh_paused:
            return tr("已暂停自动刷新")
        return tr("自动刷新") if self._window_active else tr("自动刷新（后台降频）")

    def _toggle_refresh_pause(self, checked: bool = False):
        self._refresh_paused = bool(checked)
        self.pause_button.setText(tr("继续刷新") if self._refresh_paused else tr("暂停刷新"))
        self.sync_label.setText(self._refresh_status_text())
        if not self._refresh_paused:
            self.refresh(force=True)

    def _set_window_active(self, active: bool):
        if active == self._window_active:
            return
        self._window_active = active
        self.sync_label.setText(self._refresh_status_text())
        if active:
            self.refresh(force=True)
            self._refresh_tasks(force=True)

    def refresh(self, *, force: bool = False):
        if self._polling or self._busy or monotonic() < self._refresh_after:
            return
        now = monotonic()
        if not force:
            if self._refresh_paused:
                return
            if not self._window_active and now - self._last_scan < _INACTIVE_REFRESH_DELAY:
                return
        self._last_scan = now
        if self.repo is None:
            if self._unverified_folder is not None and self._refresh_after:
                self.open_repo(self._unverified_folder)
            return
        repo, previous, limit, epoch = self.repo, self.data, self.limit, self._epoch
        active = self._active_view()
        current_path = self._work_diff_path if active == _WORKSPACE else None
        if self._remotes is None or active == _REMOTES:
            self._refresh_remotes()
        self._polling = True
        request = self._scan_request = Event()
        if self._scan_failed:
            self.sync_label.setText(tr("正在重试…"))

        def scan():
            if request.is_set():
                return None
            snapshot = repo.snapshot(previous, limit)
            change = next((item for item in snapshot.work.changes if item.path == current_path), None)
            stamp = (current_path, repo.file_stamp(change)) if change else None
            return snapshot, stamp

        def done(result, error):
            if request is not self._scan_request:
                return
            self._scan_request = None
            self._polling = False
            if repo is not self.repo or epoch != self._epoch:
                self.refresh()
                return
            if error:
                self._scan_failed = True
                if isinstance(error, GitTimeout):
                    self._refresh_after = monotonic() + _READ_RETRY_DELAY
                self.sync_label.setText(tr("等待重试"))
                if self.data is None:
                    self.head_badge.setText(tr("Git 状态待刷新"))
                    self.work_review.summary.setText(tr("工作区状态待刷新"))
                self._error(error)
                if self._restore_refresh_pending:
                    self._set_restore_feedback(tr("恢复提交已创建。读取当前 HEAD 失败，等待下次刷新。"), fail=True)
                self._enable()
            else:
                self._refresh_after = 0.0
                if self._scan_failed:
                    self._set_notice(tr("已重新连接到仓库"))
                snapshot, stamp = result
                self._scan_epoch = epoch
                self._apply_scan(snapshot, stamp)
            if self.limit != limit:
                self.refresh()

        self._submit(scan, done, priority=1, pool=self._scan_pool)

    def _apply_scan(self, snapshot, stamp):
        previous = self.data
        self.data = snapshot
        self._scan_failed = False
        self._file_stamp = stamp
        head, old_head = snapshot.work.head, previous.work.head if previous else None
        branch = head.branch or tr("分离 HEAD")
        shown_branch = self.head_badge.fontMetrics().elidedText(branch, Qt.TextElideMode.ElideMiddle, 165)
        suffix = tr(" · 等待第一次提交")
        if head.oid:
            suffix = f" · HEAD {head.oid[:8]}" if head.branch else f" · {head.oid[:8]}"
        self.head_badge.setText(shown_branch + suffix)
        self.head_badge.setToolTip(f"{branch}\nHEAD {head.oid}" if head.oid else branch + suffix)
        source = snapshot.upstream_ref.removeprefix("refs/heads/")
        if snapshot.upstream_remote == "." and source:
            upstream = tr("本地 {0}", source)
        elif snapshot.upstream_remote and source:
            upstream = f"{snapshot.upstream_remote}/{source}"
        else:
            upstream = tr("未设置")
        upstream_text = tr("上游 · {0}", upstream)
        self.upstream_badge.setText(self.upstream_badge.fontMetrics().elidedText(
            upstream_text, Qt.TextElideMode.ElideMiddle, self.upstream_badge.maximumWidth(),
        ))
        self.upstream_badge.setToolTip(upstream_text)
        self.upstream_badge.setVisible(bool(head.branch))
        self._update_remote_target()
        self.sync_label.setText(self._refresh_status_text())
        if old_head != head:
            self.checked.clear()
        if not previous or snapshot.work != previous.work:
            self._fill_files(snapshot)
        if not previous or (snapshot.branches, head.branch) != (previous.branches, old_head.branch):
            self._fill_branches(snapshot)
            self.statistics.set_branches(snapshot.branches)
        if not previous or snapshot.history is not previous.history or head != old_head:
            self._fill_history(snapshot, keep_selection=previous is not None)
        if self._restore_refresh_pending:
            self._restore_refresh_pending = False
            self._select_head()
            position = tr("当前 HEAD {0}。", head.oid[:8]) if head.oid else tr("当前分支还没有提交。")
            self._set_restore_feedback(tr("{0}恢复提交已创建。", position))
        self._seek_statistics_commit()
        if previous is None:  # the first read of a project shows its page group by group
            self.reveal.play(*self._reveals[_WORKSPACE])
        self._selection_changed()
        self._refresh_statistics()
        self._apply_current_task_state()

    def _fill_files(self, snapshot):
        current = self._file()
        old_path = current.path if current else None
        self.checked.intersection_update(change.path for change in snapshot.work.changes)
        self.files.blockSignals(True)
        self.files.clear()
        selected = None
        for change in snapshot.work.changes:
            shown_path = f"{change.original} → {change.path}" if change.original else change.path
            status = change_text(change)
            row = QTreeWidgetItem(["", shown_path, status])
            if change.conflicted:
                color = "#f48771"
                row.setIcon(1, toolbar_icon("warning", color))
            else:
                status_code = change.working if change.working != "." else change.staged
                color = "#89d185" if status_code in {"A", "?"} else "#f48771" if status_code == "D" else "#d7ba7d"
                row.setIcon(1, file_icon(change.path))
            row.setData(0, DATA_ROLE, change)
            row.setToolTip(1, f"{shown_path}\n{status}")
            row.setToolTip(2, tr("{0}\n暂存状态 {1}，工作区状态 {2}", status, change.staged, change.working))
            row.setForeground(2, QColor(color))
            if not change.conflicted and not snapshot.work.operation:
                row.setCheckState(0, Qt.CheckState.Checked if change.path in self.checked else Qt.CheckState.Unchecked)
            self.files.addTopLevelItem(row)
            if change.path == old_path:
                selected = row
        if selected is None and self.files.topLevelItemCount():
            selected = self.files.topLevelItem(0)
        self.files.setCurrentItem(selected)
        self.files.blockSignals(False)
        count = len(snapshot.work.changes)
        self.file_count.setText(str(count))
        self.work_review.summary.setText(tr("{0} 个变更文件", count) if count else tr("工作区没有变更"))
        self.change_badge.setText(str(count) if count < 100 else "99+")
        width = 24 if count >= 100 else 19 if count >= 10 else 16
        self.change_badge.setGeometry(43 - width, 27, width, 16)
        self.change_badge.setVisible(count > 0)

    def _fill_branches(self, snapshot):
        previous = self._branch()
        self.branches.blockSignals(True)
        self.branches.clear()
        active = chosen = None
        for branch in snapshot.branches:
            current = branch.name == snapshot.work.head.branch
            row = QListWidgetItem(toolbar_icon("branch", "#75beff" if current else "#a0a0a0"), branch.name)
            row.setToolTip(f"{branch.name}\n{branch.oid}")
            row.setData(DATA_ROLE, branch)
            self.branches.addItem(row)
            if current:
                row.setForeground(QColor("#75beff"))
                active = row
            if previous and previous.name == branch.name:
                chosen = row
        target = chosen or active
        self.branches.setCurrentItem(target)
        self.branches.blockSignals(False)
        self._mark_occupied_branches()

    def _mark_occupied_branches(self):
        if self.repo is None:
            return
        current = path_key(self.repo.root)
        occupied = {
            snapshot.branch: snapshot for snapshot in self._task_snapshots
            if not snapshot.missing and snapshot.branch and snapshot.key != current
        }
        for index in range(self.branches.count()):
            row = self.branches.item(index)
            branch = row.data(DATA_ROLE)
            if branch is None:
                continue
            snapshot = occupied.get(branch.name)
            if snapshot is None:
                row.setText(branch.name)
                row.setToolTip(f"{branch.name}\n{branch.oid}")
            else:
                row.setText(f"{branch.name} · worktree")
                row.setToolTip(tr("{0}\n已在 {1} 中检出。点击切换会打开该 worktree。", branch.name, snapshot.path))

    def _fill_history(self, snapshot, *, keep_selection):
        previous = self._historical() if keep_selection else None
        selected = head_row = None
        roles = tuple(self.collaborators.role(commit) for commit in snapshot.history)
        order = self.collaborators.role_order()
        colors = {role: self.collaborators.role_color(role) for role in order}
        if self.graph_mode.currentIndex() == 1:
            lanes = {role: index * 2 for index, role in enumerate(order)}
            rows, width = collaborator_graph_rows(snapshot.history, roles, lanes, colors)
        else:
            rows, width = graph_rows(snapshot.history, roles, colors)
        unit = 17 if width <= 9 else 12
        self.history_graph.unit = unit
        self.history.blockSignals(True)
        self.history.clear()
        for commit, graph, role in zip(snapshot.history, rows, roles, strict=True):
            is_head = commit.oid == snapshot.work.head.oid
            refs = commit.refs
            if is_head:
                refs = ", ".join(ref.removeprefix("HEAD -> ") for ref in refs.split(", ") if ref != "HEAD")
                refs = tr("当前 HEAD · {0}", refs) if refs else tr("当前 HEAD")
            name = self.collaborators.role_name(role)
            author = f"{name} · {commit.author}" if commit.author else name
            row = QTreeWidgetItem(["", commit.subject, refs, author, commit.date, commit.oid[:8]])
            if len(commit.parents) > 1:
                row.setIcon(1, toolbar_icon("merge", "#abbbec"))
            row.setData(0, DATA_ROLE, graph)
            row.setData(1, DATA_ROLE, commit)
            row.setToolTip(1, commit.subject)
            row.setToolTip(2, refs)
            row.setToolTip(3, author)
            row.setToolTip(5, commit.oid)
            row.setForeground(2, QColor("#a1c2ff" if is_head else "#82d8bc"))
            row.setForeground(3, QColor(self.collaborators.role_color(role)))
            if is_head:
                head_row = row
                font = row.font(2)
                font.setBold(True)
                row.setFont(2, font)
            self.history.addTopLevelItem(row)
            if previous and previous.oid == commit.oid:
                selected = row
        self.history.setColumnWidth(0, max(64, unit * width + 13))
        self.history.setCurrentItem(selected or head_row or self.history.topLevelItem(0))
        self.history.blockSignals(False)

    def _redraw_history(self):
        if self.data:
            self._fill_history(self.data, keep_selection=True)
            self._selection_changed()

    def _focus_role(self, role, checked):
        self.history_graph.focus_role = role if checked else ""
        for chip_role, chip in self.role_chips.items():
            chip.setChecked(checked and chip_role == role)
        self.history.viewport().update()

    def _rebuild_role_chips(self):
        while self.role_chips_layout.count():
            item = self.role_chips_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                self.role_focus.removeButton(widget)
                widget.deleteLater()
        self.role_chips = {}
        self.history_graph.focus_role = ""
        for role in self.collaborators.role_order():
            name = self.collaborators.role_name(role)
            color = self.collaborators.role_color(role)
            chip = button(name, lambda checked=False, role=role: self._focus_role(role, checked))
            chip.setObjectName("roleChip")
            chip.setStyleSheet(f"color: {color};")
            chip.setIcon(toolbar_icon("commit", color))
            chip.setCheckable(True)
            chip.setToolTip(tr("突出显示{0}提交", name))
            self.role_focus.addButton(chip)
            self.role_chips_layout.addWidget(chip)
            self.role_chips[role] = chip

    def _email_picker(self, field, title, choices):
        picker = QPushButton(tr("已用邮箱"))
        picker.setAccessibleName(tr("{0}，选择已用邮箱", title))
        picker.setEnabled(bool(choices))
        menu = QMenu(picker)
        for address in choices:
            action = menu.addAction(address)
            action.triggered.connect(lambda _checked=False, edit=field, value=address: edit.setText(value))
        picker.setMenu(menu)
        return picker

    def _configure_collaborators(self):
        if self.repo is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("协作者设置"))
        dialog.setMinimumWidth(640)
        dialog.resize(800, 470)
        layout = QVBoxLayout(dialog)
        my_choices, agent_choices = self.recent_projects.author_email_choices()
        mine = QLineEdit(", ".join(sorted(self.collaborators.mine)))
        mine.setAccessibleName(tr("我的作者邮箱"))
        mine.setPlaceholderText(tr("输入作者邮箱"))
        mine_row = QHBoxLayout()
        mine_row.addWidget(mine, 1)
        mine_row.addWidget(self._email_picker(mine, tr("我的作者邮箱"), my_choices))
        form = QFormLayout()
        form.addRow(tr("我的作者邮箱"), mine_row)
        layout.addLayout(form)

        caption = label(tr("Agent（名称 · 正式邮箱 · 历史标记）"), "sidebarSection")
        caption.setContentsMargins(0, 8, 0, 0)
        layout.addWidget(caption)
        rows_box = QWidget()
        rows_box.setObjectName("agentRows")
        rows_box.setAccessibleName(tr("Agent 列表"))
        rows_layout = QVBoxLayout(rows_box)
        rows_layout.setContentsMargins(0, 0, 0, 0)
        rows_layout.setSpacing(6)
        rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(rows_box)
        layout.addWidget(scroll, 1)
        agent_rows = []
        validation = label("", "quiet")
        validation.setWordWrap(True)

        def read_agents():
            names, markers = set(), set()
            taken = {agent.id for agent in self.collaborators.agents}
            agents = []
            for entry in agent_rows:
                name = entry["name"].text().strip()
                official = email_set(entry["emails"].text())
                marker = entry["marker"].text().strip()
                if not name and not official and not marker:
                    continue
                if not name:
                    raise ValueError(tr("请填写 Agent 名称，或删除这一行。"))
                if any(char in name for char in ":<>") or any(ord(char) < 32 for char in name):
                    raise ValueError(tr("Agent 名称「{0}」不能包含冒号、尖括号或换行。", name))
                if name.casefold() in names:
                    raise ValueError(tr("Agent 名称「{0}」已存在。", name))
                if len(official) > 1:
                    raise ValueError(tr("Agent「{0}」只能保留一个正式邮箱，其余旧邮箱会自动作为历史识别信息。", name))
                email = next(iter(official), "")
                if marker and marker.casefold() in markers:
                    raise ValueError(tr("提交标记「{0}」已被其他 Agent 使用。", marker))
                names.add(name.casefold())
                if marker:
                    markers.add(marker.casefold())
                identity = entry["agent"].id if entry["agent"] is not None else unique_id(name, taken)
                taken.add(identity)
                addresses = set(entry["aliases"]) | official
                name_aliases = set(entry["name_aliases"])
                if entry["agent"] is not None and entry["agent"].name.casefold() != name.casefold():
                    name_aliases.add(entry["agent"].name)
                agents.append(Agent(identity, name, addresses, marker, primary_email=email,
                                    name_aliases=name_aliases))
            owners: dict[str, str] = {}
            for agent in agents:
                for value in (agent.name, *agent.name_aliases):
                    key = value.casefold()
                    if key in owners and owners[key] != agent.id:
                        raise ValueError(tr("Agent 名称「{0}」与其他 Agent 的名称或历史名称冲突。", value))
                    owners[key] = agent.id
            return tuple(agents)

        def remove_row(entry):
            agent_rows.remove(entry)
            rows_layout.removeWidget(entry["widget"])
            entry["widget"].hide()
            entry["widget"].deleteLater()

        def append_row(agent=None):
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(5)
            name = QLineEdit(agent.name if agent else "")
            name.setAccessibleName(tr("Agent 名称"))
            name.setPlaceholderText(tr("名称，例如 ZCode"))
            initial_email = (agent.primary_email if agent and agent.primary_email
                             else " ".join(sorted(agent.emails)) if agent else "")
            emails = QLineEdit(initial_email)
            emails.setAccessibleName(tr("Agent 正式邮箱"))
            emails.setPlaceholderText(tr("正式邮箱，用于识别旧提交"))
            marker = QLineEdit(agent.marker if agent else "")
            marker.setAccessibleName(tr("Agent 标记"))
            marker.setPlaceholderText(tr("标记，例如 [ZCode]"))
            picker = self._email_picker(emails, tr("Agent 作者邮箱"), agent_choices)
            entry = {"widget": row, "name": name, "emails": emails, "marker": marker, "agent": agent,
                     "aliases": set(agent.aliases) if agent else set(),
                     "name_aliases": set(agent.name_aliases) if agent else set()}
            remove = button("", lambda checked=False, entry=entry: remove_row(entry), icon_name="trash")
            remove.setAccessibleName(tr("删除 Agent {0}", agent.name if agent else '').strip())
            remove.setToolTip(tr("从协作者名单中移除此 Agent，保存后生效"))
            for widget, stretch in ((name, 3), (emails, 4), (marker, 3), (picker, 0), (remove, 0)):
                line.addWidget(widget, stretch)
            agent_rows.append(entry)
            rows_layout.addWidget(row)
            if agent is None:
                scroll.ensureWidgetVisible(row)
                name.setFocus()

        for agent in self.collaborators.agents:
            append_row(agent)
        layout.addWidget(button(tr("添加 Agent…"), lambda checked=False: append_row(), icon_name="plus"))
        hint = label(tr("Agent 名称唯一，提交说明写入 Assisted-by: <名称>:<模型>；改名后旧名称会自动保留为历史别名。每个 Agent 只填写一个正式邮箱，旧配置中的其他邮箱继续用于识别历史提交；多个 Agent 共用同一邮箱时，旧提交按邮箱无法区分，会归为待归类。协作者名单会在本机共享。"), "quiet")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addWidget(validation)
        buttons = dialog_buttons(dialog, tr("保存"))
        buttons.accepted.disconnect(dialog.accept)

        def save():
            try:
                read_agents()
            except ValueError as error:
                validation.setText(str(error))
            else:
                dialog.accept()

        buttons.accepted.connect(save)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            agents = read_agents()
            profile = Collaborators(email_set(mine.text()), agents)
            roles = profile.role_order()
            profile = replace(profile, overrides={oid: role for oid, role in self.collaborators.overrides.items()
                                                  if role in roles})
            self._save_collaborators(profile)

    def _show_commit_roles(self, position):
        row = self.history.itemAt(position)
        if row is None or self.repo is None:
            return
        commit = row.data(1, DATA_ROLE)
        self._classify_commit(commit, self.history.viewport().mapToGlobal(position))

    def _statistics_context_menu(self, position):
        table = self.statistics.details
        index = table.indexAt(position)
        if not index.isValid() or self.repo is None:
            return
        entry = self.statistics.details_model.entries[index.row()]
        self._classify_commit(entry.activity.commit, table.viewport().mapToGlobal(position))

    def _classify_commit(self, commit, global_position):
        menu = QMenu(self)
        actions = {menu.addAction(tr("归类为{0}", self.collaborators.role_name(role))): role
                   for role in self.collaborators.role_order()}
        if commit.oid in self.collaborators.overrides:
            menu.addSeparator()
            actions[menu.addAction(tr("清除本机归类"))] = ""
        chosen = menu.exec(global_position)
        if chosen in actions:
            self._apply_override(commit.oid, actions[chosen])

    def _apply_override(self, oid: str, role: str):
        overrides = self.collaborators.overrides.copy()
        if role:
            overrides[oid] = role
        else:
            overrides.pop(oid, None)
        self._save_collaborators(replace(self.collaborators, overrides=overrides))

    def _export_report(self):
        report = self.statistics.report
        if report is None or self._statistics_cache is None:
            self._set_notice(tr("统计尚未加载，暂时不能导出报告。"), fail=True)
            return
        directory = QFileDialog.getExistingDirectory(self, tr("选择报告导出目录"))
        if not directory:
            return
        source, _entries = self._statistics_cache
        _repo, _tips, start, end = source
        scope = {
            "days": self.statistics.period.currentData(),
            "branch": self.statistics.branch.currentText(),
        }
        payload = audit_payload(report, self.collaborators, scope)
        try:
            paths = write_report(payload, directory)
        except OSError as error:
            self._set_notice(tr("导出报告失败：{0}", error), fail=True)
            return
        self._set_notice(tr("{0}已导出审计报告：", '、'.join((path.name for path in paths))), success=True)

    def _export_overrides(self):
        path, _filter = QFileDialog.getSaveFileName(
            self, tr("导出归类表"), "git-workbench-overrides.json", tr("JSON 文件 (*.json)"),
        )
        if not path:
            return
        try:
            Path(path).write_text(
                json.dumps(overrides_payload(self.collaborators.overrides), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as error:
            self._set_notice(tr("导出归类表失败：{0}", error), fail=True)
            return
        self._set_notice(tr("已导出 {0} 条本机归类。", len(self.collaborators.overrides)), success=True)

    def _import_overrides(self):
        path, _filter = QFileDialog.getOpenFileName(
            self, tr("导入归类表"), "", tr("JSON 文件 (*.json)"),
        )
        if not path:
            return
        try:
            imported = parse_overrides(Path(path).read_text(encoding="utf-8"), self.collaborators.role_order())
        except (OSError, ValueError) as error:
            self._set_notice(tr("导入归类表失败：{0}", error), fail=True)
            return
        if not imported:
            self._set_notice(tr("归类表中没有可导入的记录。"))
            return
        overrides = {**self.collaborators.overrides, **imported}
        if self._save_collaborators(replace(self.collaborators, overrides=overrides)):
            self._set_notice(tr("已导入 {0} 条本机归类。", len(imported)), success=True)

    def _save_collaborators(self, profile, *, force: bool = False):
        removed = ({agent.id for agent in self.collaborators.agents}
                   - {agent.id for agent in profile.agents})
        if removed and self.repo is not None:
            assigned = {item.agent_id for item in metadata_map(self.repo).values() if item.agent_id}
            claims = ClaimStore(self.repo, self.collaborators)
            busy = sorted(agent_id for agent_id in removed
                          if agent_id in assigned or claims.has_for_agent(agent_id))
            if busy:
                if not force:
                    names = "、".join(agent_id for agent_id in busy)
                    if not self._confirm(
                        tr("Agent 仍在使用"),
                        tr("{0} 还有 worktree 或待提交登记。\n强制删除会解除这些 worktree 的归属，恢复默认 Git 身份，并作废待提交登记。", names),
                        tr("强制删除"),
                    ):
                        return False
                    force = True
                if force:
                    for agent_id in busy:
                        remove_agent_assignments(self.repo, agent_id)
                        claims.remove_agent(agent_id)
        self.collaborators = profile
        saved = self.recent_projects.remember_collaborators(self.repo.root, profile)
        self._rebuild_role_chips()
        self._set_notice(tr("协作者设置已保存，其他项目也会沿用") if saved else tr("协作者设置保存失败"), fail=not saved, success=saved)
        self._redraw_history()
        self._refresh_statistics()
        return saved

    def _statistics_request(self):
        if self._active_view() != _STATISTICS or self.data is None or self.repo is None:
            return None
        scope = self.statistics.branch.currentData()
        if scope == ".":
            tips = (self.data.work.head.oid,) if self.data.work.head.oid else ()
        else:
            tips = tuple(sorted({branch.oid for branch in self.data.branches if not scope or branch.ref == scope}))
        end = date.today()
        start = end - timedelta(days=self.statistics.period.currentData() - 1)
        return (self.repo, tips, start.isoformat(), end.isoformat()), self.collaborators

    def _refresh_statistics(self):
        key = self._statistics_request()
        if key is None or key == self._statistics_key or self._statistics_running:
            return
        source, profile = key
        repo, tips, start, end = source
        cache = self._statistics_cache
        self._statistics_running = True
        self.statistics.clear(tr("正在读取提交和变更文件…"))

        def read():
            if cache and cache[0] == source:
                entries = cache[1]
            elif cache and cache[0][0] is repo and cache[0][2:] == (start, end):
                old_source, old_entries = cache
                entries = repo.commit_activity(
                    tips, start, end, cached=old_entries, cached_tips=old_source[1],
                    cached_start=old_source[2], cached_end=old_source[3],
                )
            else:
                entries = repo.commit_activity(tips, start, end)
            return entries, activity_report(entries, profile, start, end)

        def done(value, error):
            self._statistics_running = False
            if key == self._statistics_request():
                self._statistics_key = key
                if error is None:
                    entries, report = value
                    self._statistics_cache = source, entries
                    order = profile.role_order()
                    self.statistics.show_report(report, {role: profile.role_name(role) for role in order},
                                                {role: profile.role_color(role) for role in order})
                else:
                    self.statistics.clear(str(error))
                    self._error(error)
            self._refresh_statistics()

        self._submit(read, done, pool=self._statistics_pool)

    def _open_statistics_commit(self, commit):
        self._open_view(_HISTORY)
        self._history_target = commit.oid
        self._seek_statistics_commit()
        if self._history_target:
            self.refresh()

    def _seek_statistics_commit(self):
        if not self._history_target or self.data is None:
            return
        for index in range(self.history.topLevelItemCount()):
            row = self.history.topLevelItem(index)
            if row.data(1, DATA_ROLE).oid == self._history_target:
                self._history_target = None
                self.commit_review.show_files()
                self.history.setCurrentItem(row)
                self.history.scrollToItem(row)
                return
        if self.data.more_history:
            if self.limit == self.data.limit:
                self.limit *= 2
        else:
            self._history_target = None
            self._set_notice(tr("该提交已离开当前历史范围，请重新读取分支。"))

    def _select_head(self):
        oid = self.data.work.head.oid
        for index in range(self.history.topLevelItemCount()):
            row = self.history.topLevelItem(index)
            if row.data(1, DATA_ROLE).oid == oid:
                self.history.setCurrentItem(row)
                self.history.scrollToItem(row)
                return True
        return False

    def _locate_head(self):
        if not self._select_head():
            oid = self.data.work.head.oid
            self._set_notice(tr("当前 HEAD {0} 尚未加载。可加载更多历史后定位。", oid[:8]))

    def _file(self):
        row = self.files.currentItem()
        return row.data(0, DATA_ROLE) if row else None

    def _branch(self):
        row = self.branches.currentItem()
        return row.data(DATA_ROLE) if row else None

    def _historical(self):
        row = self.history.currentItem()
        return row.data(1, DATA_ROLE) if row else None

    def _commit_file(self):
        row = self.commit_files.currentItem()
        return row.data(0, DATA_ROLE) if row else None

    def _open_work_diff(self):
        if self.work_review.details_button.isEnabled() and (change := self._file()):
            self._work_diff_path = change.path
            self.work_review.show_diff(change.path)

    def _open_commit_diff(self):
        if self.commit_review.details_button.isEnabled() and (change := self._commit_file()):
            self.commit_review.show_diff(change.path)

    def _load_commit_files(self):
        if self._active_view() != _HISTORY:
            return
        commit = self._historical() if self.data else None
        key = (self.repo, commit.oid) if commit else None
        if key != self._commit_target:
            self._commit_target = key
            self._commit_files_loaded = None
            with QSignalBlocker(self.commit_review), QSignalBlocker(self.commit_files):
                self.commit_review.show_files()
                self.commit_files.clear()
            self.commit_review.summary.setText(tr("正在读取变更文件…") if key else tr("选择提交以查看变更文件"))
        if key is None or self._busy or self._scan_failed or self._commit_listing or key == self._commit_files_loaded:
            return
        repo = self.repo
        self._commit_listing = True

        def done(files, error):
            self._commit_listing = False
            if self._commit_target == key:
                self._commit_files_loaded = key
                if error is not None:
                    self.commit_review.summary.setText(tr("无法读取这次提交的变更文件"))
                    self._error(error)
                else:
                    with QSignalBlocker(self.commit_files):
                        for file in files:
                            path = f"{file.original} → {file.path}" if file.original else file.path
                            status = _ACTION_NAMES.get(file.status, file.status)
                            row = QTreeWidgetItem([path, status])
                            row.setData(0, DATA_ROLE, file)
                            row.setIcon(0, file_icon(file.path))
                            row.setToolTip(0, path)
                            self.commit_files.addTopLevelItem(row)
                        self.commit_files.setCurrentItem(self.commit_files.topLevelItem(0))
                    summary = tr("{0} 个变更文件", len(files)) if files else tr("这条提交没有文件变动")
                    self.commit_review.summary.setText(summary)
            self._selection_changed()

        self._submit(lambda: repo.commit_files(commit), done)

    def _preview_key(self):
        if not self.data or self._scan_failed:
            return None
        index = self._active_view()
        if index == _WORKSPACE and self.work_review.currentIndex() == 1:
            change = self._file()
            if not change:
                return None
            stamp = self._file_stamp if self._file_stamp and self._file_stamp[0] == change.path else None
            return self.repo, _WORKSPACE, change, stamp
        if index == _HISTORY and self.commit_review.currentIndex() == 1:
            if (commit := self._historical()) and (change := self._commit_file()):
                return self.repo, _HISTORY, commit, change
        return None

    def _selection_changed(self):
        file = self._file()
        commit = self._historical()
        if self.work_review.currentIndex() == 1 and (not file or file.path != self._work_diff_path):
            with QSignalBlocker(self.work_review):
                self.work_review.show_files()
        reviewing = self.work_review.currentIndex() == 1
        if not reviewing:
            self._work_diff_path = None
        path = self._work_diff_path or ""
        shown = tr("{0} (差异)", Path(path).name) if reviewing else tr("变更文件")
        if self.tabs.tabText(_WORKSPACE) != shown:
            self.tabs.setTabText(_WORKSPACE, shown)
            self.tabs.setTabIcon(_WORKSPACE, toolbar_icon("diff", "#75beff") if path else toolbar_icon("branch"))
        self.tabs.setTabToolTip(_WORKSPACE, path)
        self.commit_title.setText(f"{commit.oid[:8]} · {commit.subject}" if commit else tr("提交变更"))
        self._load_commit_files()
        self._enable()
        self._load_preview()

    def _load_preview(self):
        key = self._preview_key()
        if self._previewing or self._busy or key is None or key == self._loaded_preview:
            return
        repo, tab, item = key[:3]
        view = self.file_diff if tab == _WORKSPACE else self.commit_diff
        if tab != _WORKSPACE or not self._loaded_preview or self._loaded_preview[:3] != key[:3]:
            view.display(tr("正在读取差异…"))
        self._previewing = True

        def read():
            return repo.file_diff(item) if tab == _WORKSPACE else repo.commit_diff(item, key[3].paths)

        def done(text, error):
            self._previewing = False
            if key == self._preview_key() and not self._busy:
                self._loaded_preview = key
                view.display(text if error is None else str(error))
            self._load_preview()

        self._submit(read, done)

    def _file_checked(self, row, column):
        if column != 0:
            return
        path = row.data(0, DATA_ROLE).path
        if row.checkState(0) == Qt.CheckState.Checked:
            self.checked.add(path)
        else:
            self.checked.discard(path)
        self._enable()

    def _toggle_all(self):
        changes = self.data.work.changes
        if len(self.checked) == len(changes):
            self.checked.clear()
        else:
            self.checked = {change.path for change in changes}
        self._fill_files(self.data)
        self._enable()

    def _enable(self):
        work = self.data.work if self.data else None
        ready = bool(work and not self._scan_failed and not self._busy)
        normal = bool(ready and not work.operation and not any(change.conflicted for change in work.changes))
        on_branch = bool(normal and work.head.branch)
        has_commit = bool(normal and work.head.oid)
        branch = self._branch()
        another_branch = bool(has_commit and branch and branch.name != work.head.branch)
        self.activity_bar.setVisible(self._busy)
        self.remote_button.setEnabled(bool(self.repo) and not self._busy)
        self.remote_target.setEnabled(bool(self.repo) and not self._busy)
        self.push_button.setEnabled(bool(on_branch and has_commit))
        self.push_button.setText(tr("正在推送…") if self._remote_operation == "push" else tr("推送…"))
        self.pull_button.setEnabled(on_branch)
        self.pull_button.setText(tr("正在拉取…") if self._remote_operation == "pull" else tr("拉取…"))
        self.new_button.setEnabled(not self._busy)
        self.open_button.setEnabled(not self._busy)
        self.project_picker.setEnabled(not self._busy and self.project_picker.count() > 0)
        self.refresh_button.setEnabled(bool(self.repo or self._unverified_folder) and not self._busy)
        self.identity_button.setEnabled(bool(self.repo) and not self._busy)
        self.collaborator_button.setEnabled(bool(self.repo) and not self._busy)
        self.export_overrides_button.setEnabled(
            bool(self.repo) and not self._busy and bool(self.collaborators.overrides))
        self.import_overrides_button.setEnabled(bool(self.repo) and not self._busy)
        self.collaborator_scope.setText(
            tr("{0} · 协作者名单在本机共享保存，切换项目后继续使用；手动归类仅用于当前项目。", self.repo.root.name)
            if self.repo else tr("打开仓库后可管理本机共用的协作者名单。")
        )
        self.work_review.details_button.setEnabled(bool(ready and self._file()))
        self.commit_review.details_button.setEnabled(bool(
            ready and self._commit_file() and self._commit_files_loaded == self._commit_target
        ))
        self.select_all.setEnabled(bool(normal and work.changes))
        self.select_all.setText(tr("取消勾选") if self.checked and len(self.checked) == len(work.changes) else tr("全部勾选"))
        self.message.setEnabled(on_branch)
        if self._busy:
            commit_reason = tr("等待当前 Git 操作完成。")
        elif self._scan_failed:
            commit_reason = tr("Git 状态读取失败。点击「刷新」重试。")
        elif work is None:
            commit_reason = tr("等待读取仓库状态。") if self.repo else tr("请先打开仓库。")
        elif not normal:
            commit_reason = tr("请先处理工作区的冲突或正在进行的 Git 操作。")
        elif not on_branch:
            commit_reason = tr("请先切换到一个本地分支。")
        elif not work.changes:
            commit_reason = tr("工作区没有可提交的变更。")
        elif not self.checked:
            commit_reason = tr("请勾选要提交的文件。")
        elif not self.message.toPlainText().strip():
            commit_reason = tr("请填写提交说明。")
        else:
            commit_reason = ""
        self.commit_button.setEnabled(not commit_reason)
        self.commit_button.setToolTip(commit_reason or tr("先选择作者，再确认提交勾选的文件。"))
        self.commit_hint.setText(commit_reason)
        self.commit_hint.setVisible(bool(commit_reason and (self.repo or self._unverified_folder)))
        self.commit_button.setText(tr("提交 {0} 项…", len(self.checked)) if self.checked else tr("提交…"))
        self.create_button.setEnabled(has_commit)
        self.switch_button.setEnabled(another_branch)
        self.merge_button.setEnabled(bool(another_branch and on_branch))
        self.delete_button.setEnabled(bool(another_branch and on_branch))
        self.more_button.setEnabled(bool(ready and self.data.more_history))
        self.locate_head_button.setEnabled(bool(ready and work.head.oid))
        self.restore_button.setEnabled(
            bool(has_commit and on_branch and self._historical() and not self._restore_refresh_pending)
        )

        self.operation_box.setVisible(bool(work and work.operation))
        merging = bool(work and work.merge_heads)
        for control in (self.external_button, self.resolve_button, self.finish_button, self.abort_button):
            control.setVisible(merging)
        if merging:
            conflicts = sum(change.conflicted for change in work.changes)
            self.operation_label.setText(tr("正在合并 · {0} 个冲突文件", conflicts) if conflicts else tr("冲突已处理，可以完成合并。"))
            selected_conflict = bool(
                ready and self._active_view() == _WORKSPACE and self._file() and self._file().conflicted
            )
            self.external_button.setEnabled(selected_conflict)
            self.resolve_button.setEnabled(selected_conflict)
            self.finish_button.setEnabled(ready and conflicts == 0)
            self.abort_button.setEnabled(ready)
        elif work and work.operation:
            self.operation_label.setText(tr("Git 正在处理{0}。请先在发起操作的工具中完成。", work.operation))

    def _commit(self):
        repo, head = self.repo, self.data.work.head
        paths = tuple(sorted(self.checked))
        by_path = {change.path: change for change in self.data.work.changes}
        selected = tuple(by_path[path] for path in paths if path in by_path)
        context = commit_context(repo, self.collaborators, selected)
        dialog = CommitDialog(
            self, head.branch, len(paths), self.message.toPlainText(), self.collaborators,
            forced_agent=context.agent if context.automatic else None,
            attribution_error=context.error,
        )

        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.can_submit():
            return
        message = dialog.commit_message()

        def work():
            result = repo.commit_selected(paths, message, head)
            if context.agent is not None and context.automatic:
                clear_committed_claims(repo, self.collaborators, selected)
            return result

        self._write(work, tr("已创建提交"), after=self.message.clear)

    def _open_task_path(self, path: str):
        if self.repo is None or path_key(path) == path_key(self.repo.root):
            return
        self.open_repo(path)

    def _new_worktree(self):
        if self.repo is None or self.data is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("新建 worktree"))
        dialog.setMinimumWidth(470)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        agent_picker = QComboBox()
        for agent in self.collaborators.agents:
            agent_picker.addItem(agent.name, agent.id)
        module = QLineEdit()
        module.setPlaceholderText(tr("例如 电机驱动"))
        baseline = QComboBox()
        current = self.data.work.head.branch
        if current:
            baseline.addItem(tr("当前分支 {0} 最新", current), f"refs/heads/{current}")
        for branch in sorted(self.data.branches, key=lambda item: item.name.casefold()):
            if branch.name != current:
                baseline.addItem(branch.name, branch.ref)
        if not baseline.count() and self.data.work.head.oid:
            baseline.addItem(tr("当前 HEAD"), self.data.work.head.oid)
        form.addRow("Agent", agent_picker)
        form.addRow(tr("模块"), module)
        form.addRow(tr("基线"), baseline)
        layout.addLayout(form)
        hint = label(tr("一个独立 worktree 只属于一个 Agent 和一个完整模块。创建后会自动切换过去。"), "quiet")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = dialog_buttons(dialog, tr("创建"), icon_name="plus")
        confirm = next(item for item in buttons.buttons()
                       if buttons.buttonRole(item) == QDialogButtonBox.ButtonRole.AcceptRole)
        confirm.setEnabled(bool(self.collaborators.agents))
        module.textChanged.connect(lambda text: confirm.setEnabled(bool(text.strip() and agent_picker.count())))
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        agent_id = agent_picker.currentData()
        module_name = module.text().strip()
        chosen_baseline = baseline.currentData() or ""

        def done(path):
            self._set_notice(tr("已创建 worktree：{0}", path.name), success=True)
            self.open_repo(path)

        self._action(
            tr("正在创建 worktree…"),
            lambda: create_worktree(self.repo, self.collaborators, agent_id, module_name, chosen_baseline),
            done,
        )

    def _assign_worktree(self, path: str):
        snapshot = next((item for item in self._task_snapshots if item.key == path_key(path)), None)
        if snapshot is None or snapshot.is_main:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("分配 worktree"))
        dialog.setMinimumWidth(440)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        agent_picker = QComboBox()
        for agent in self.collaborators.agents:
            agent_picker.addItem(agent.name, agent.id)
        existing = agent_picker.findData(snapshot.agent_id)
        if existing >= 0:
            agent_picker.setCurrentIndex(existing)
        module = QLineEdit(snapshot.module)
        module.setPlaceholderText(tr("这个 worktree 负责的完整模块"))
        form.addRow("Agent", agent_picker)
        form.addRow(tr("模块"), module)
        layout.addLayout(form)
        layout.addWidget(label(tr("已有 Agent 的 worktree 只有在干净且没有新增提交时才能改派。"), "quiet"))
        buttons = dialog_buttons(dialog, tr("保存"))
        confirm = next(item for item in buttons.buttons()
                       if buttons.buttonRole(item) == QDialogButtonBox.ButtonRole.AcceptRole)
        confirm.setEnabled(bool(agent_picker.count()))
        module.textChanged.connect(lambda text: confirm.setEnabled(bool(text.strip() and agent_picker.count())))
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        agent_id = agent_picker.currentData()
        module_name = module.text().strip()

        def done(_value):
            self._set_notice(tr("worktree 归属已保存"), success=True)

        self._action(
            tr("正在保存 worktree 归属…"),
            lambda: assign_worktree(self.repo, self.collaborators, path, agent_id, module_name) or True,
            done,
        )

    def _cleanup_worktree(self, path: str):
        snapshot = next((item for item in self._task_snapshots if item.key == path_key(path)), None)
        if snapshot is None or snapshot.is_main:
            return
        if not self._confirm(
            tr("清理 worktree"),
            tr("清理 {0} 及其分支 {1}？\n只有已经合并且工作区干净的 worktree 才能直接清理。", snapshot.path.name, snapshot.branch),
            tr("清理"),
        ):
            return

        def attempt():
            try:
                cleanup_worktree(self.repo, path, force=False)
                return ""
            except GitFailure as error:
                if isinstance(error, CleanupRefused):
                    return str(error)
                raise

        def checked(reason):
            if not reason:
                self._set_notice(tr("已清理 worktree 和已合并分支"), success=True)
                return
            if self._confirm(
                tr("强制清理 worktree"),
                tr("{0}\n\n强制清理会丢弃该 worktree 中尚未提交的改动，并强制删除它的分支。确定继续？", reason),
                tr("强制清理"),
            ):
                self._action(
                    tr("正在强制清理 worktree…"),
                    lambda: cleanup_worktree(self.repo, path, force=True) or True,
                    lambda _value: self._set_notice(tr("已强制清理 worktree 和分支"), success=True),
                )
            else:
                self._set_notice(tr("已取消清理"))

        self._action(tr("正在检查 worktree…"), attempt, checked)

    def _clear_claims(self):
        if self.repo is None or not self._confirm(
            tr("清除文件登记"), tr("清除当前主工作区和当前分支的全部待提交 Agent 登记？"), tr("清除登记")
        ):
            return

        def done(count):
            self._set_notice(tr("已清除 {0} 个文件登记", count), success=True)

        self._action(
            tr("正在清除文件登记…"),
            lambda: ClaimStore(self.repo, self.collaborators).clear(),
            done,
        )

    def _create_branch(self):
        repo, head = self.repo, self.data.work.head
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("新建分支"))
        layout = QFormLayout(dialog)
        name = QLineEdit()
        name.setPlaceholderText(tr("例如 feature/driver"))
        layout.addRow(tr("分支名"), name)
        switch = QCheckBox(tr("创建后切换"))
        switch.setChecked(True)
        layout.addRow(switch)
        layout.addRow(dialog_buttons(dialog, tr("创建"), icon_name="plus"))
        name.setFocus()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            branch = name.text().strip()
            activate = switch.isChecked()
            self._write(lambda: repo.create_branch(branch, activate, head), tr("已创建分支 {0}", branch))

    def _switch_branch(self):
        repo, head, branch = self.repo, self.data.work.head, self._branch()
        occupied = next((snapshot for snapshot in self._task_snapshots
                         if not snapshot.missing and snapshot.branch == branch.name
                         and snapshot.key != path_key(repo.root)), None)
        if occupied is not None:
            self._set_notice(tr("{0} 正在 worktree 中检出，已打开 {1}", branch.name, occupied.path.name), success=True)
            self.open_repo(occupied.path)
            return
        store = ClaimStore(repo, self.collaborators)
        if store.has_current() and not self._confirm(
            tr("保留文件登记"),
            tr("当前分支 {0} 还有 Agent 文件登记。\n切换后这些登记会在本分支保留但不生效，切回来时会重新检查文件内容。继续切换？", head.branch),
            tr("继续切换"),
        ):
            return
        self._write(lambda: repo.switch_branch(branch, head), tr("已切换到 {0}", branch.name))

    def _confirm(self, title, body, action):
        dialog = QMessageBox(self)
        dialog.setWindowTitle(title)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(body)
        accept = dialog.addButton(action, QMessageBox.ButtonRole.AcceptRole)
        cancel = dialog.addButton(tr("取消"), QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.exec()
        return dialog.clickedButton() is accept

    def _merge(self):
        repo, head, branch = self.repo, self.data.work.head, self._branch()
        if self._confirm(tr("合并本地分支"), tr("把 {0} 合并到当前分支 {1}？", branch.name, head.branch), tr("合并")):
            self._write(lambda: repo.merge_branch(branch, head), tr("已将 {0} 合并到 {1}", branch.name, head.branch))

    def _delete_branch(self):
        repo, head, branch = self.repo, self.data.work.head, self._branch()
        body = tr("删除本地分支 {0}？\nGit 会先检查它是否已合并到 {1}。", branch.name, head.branch)
        if self._confirm(tr("删除本地分支"), body, tr("删除分支")):
            self._write(lambda: repo.delete_branch(branch, head), tr("已删除本地分支 {0}", branch.name))

    def _external_editor_template(self) -> str:
        if self.settings is None:
            return ""
        return self.settings.value(_EXTERNAL_EDITOR_COMMAND_SETTING, "", type=str).strip()

    def _save_external_editor_template(self, template: str) -> None:
        if self.settings is None:
            return
        self.settings.setValue(_EXTERNAL_EDITOR_COMMAND_SETTING, template)
        self.settings.sync()

    def _show_external_editor_menu(self):
        if self.repo is None or self.data is None:
            return
        change = self._file()
        if change is None or not change.conflicted:
            return
        editors = detect_editors()
        menu = QMenu(self)
        for editor in editors:
            action = menu.addAction(tr("{0} 打开", editor.label))
            action.triggered.connect(
                lambda checked=False, eid=editor.id, choices=editors: self._launch_external_editor(eid, change, choices)
            )
        if editors:
            menu.addSeparator()
        system_action = menu.addAction(tr("系统默认程序"))
        system_action.triggered.connect(lambda: self._launch_external_editor("system", change))
        template = self._external_editor_template()
        if template:
            custom_action = menu.addAction(tr("自定义命令"))
            custom_action.setToolTip(template)
            custom_action.triggered.connect(
                lambda: self._launch_external_editor("custom", change, template=template)
            )
        configure_action = menu.addAction(tr("修改自定义命令…") if template else tr("自定义命令…"))
        configure_action.triggered.connect(lambda: self._configure_external_editor(change))
        menu.exec(self.external_button.mapToGlobal(self.external_button.rect().bottomLeft()))

    def _configure_external_editor(self, change: FileChange):
        template, accepted = QInputDialog.getText(
            self, tr("自定义外部编辑器"),
            tr("命令（{file} 为文件路径，{root} 为仓库根目录；未写占位符时自动追加文件路径）："),
            text=self._external_editor_template(),
        )
        if not accepted or not template.strip():
            return
        template = template.strip()
        self._save_external_editor_template(template)
        self._launch_external_editor("custom", change, template=template)

    def _launch_external_editor(self, editor_id: str, change: FileChange, editors=None, *, template: str = ""):
        if self.repo is None or change is None:
            return
        label = next((editor.label for editor in (editors or ()) if editor.id == editor_id), "")
        if not label:
            label = tr("系统默认程序") if editor_id == "system" else tr("自定义命令")
        try:
            launch_external_editor(
                editor_id, self.repo.root / change.path, self.repo.root,
                custom_template=template or self._external_editor_template(), editors=editors,
            )
        except ExternalEditorError as error:
            QMessageBox.warning(self, tr("无法打开外部编辑器"), str(error))
        else:
            self._set_notice(tr("已用 {0} 打开 {1}", label, change.path), success=True)

    def _resolve(self):
        repo, state, path = self.repo, self.data.work, self._file().path
        self._write(lambda: repo.mark_resolved(path, state), tr("已将 {0} 暂存为冲突解决结果", path))

    def _finish_merge(self):
        repo, state = self.repo, self.data.work
        self._write(lambda: repo.finish_merge(state), tr("已创建合并提交"))

    def _abort_merge(self):
        repo, state = self.repo, self.data.work
        body = tr("取消后将尝试回到合并前的状态。本次合并中的冲突编辑可能会丢失。")
        if self._confirm(tr("取消合并"), body, tr("确认取消合并")):
            self._write(lambda: repo.abort_merge(state), tr("已取消合并"))

    def _more_history(self):
        self.limit += _HISTORY_PAGE
        self.refresh()

    def _set_restore_feedback(self, text, *, fail=False):
        colors = "color: #ffb8c0; background: #482e3b;" if fail else "color: #c8dbff; background: #253b5a;"
        self.restore_feedback.setStyleSheet("padding: 6px 8px; border-radius: 4px; " + colors)
        self.restore_feedback.setText(text)
        self.restore_feedback.setVisible(bool(text))

    def _restore_failed(self, error):
        self._set_restore_feedback(tr("恢复未完成。{0}", error), fail=True)

    def _restore(self):
        repo, head, commit = self.repo, self.data.work.head, self._historical()
        self._set_restore_feedback(tr("正在检查是否可以恢复到 {0}…", commit.oid[:8]))
        self._action(tr("正在计算版本差异…"), lambda: repo.plan_restore(commit, head),
                     lambda plan: self._confirm_restore(repo, plan), failed=self._restore_failed)

    def _confirm_restore(self, repo, plan):
        target = plan.target.oid[:8]
        if not plan.files:
            self._set_notice(tr("无需恢复"))
            self._set_restore_feedback(tr("当前文件已与 {0} 一致。", target))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("恢复到指定版本"))
        dialog.resize(690, 480)
        layout = QVBoxLayout(dialog)
        heading = label(f"{plan.target.oid[:8]} · {plan.target.subject}", "sectionTitle")
        heading.setWordWrap(True)
        layout.addWidget(heading)
        summary = label(
            tr("{0} 当前 HEAD {1}。将按 {2} 恢复并新增一条提交。以下 {3} 个文件将变动。", plan.head.branch, plan.head.oid[:8], target, len(plan.files))
        )
        summary.setWordWrap(True)
        layout.addWidget(summary)
        files = DiffView()
        files.display("\n".join(f"{_ACTION_NAMES.get(kind, kind)}   {path}" for kind, path in plan.files))
        layout.addWidget(files, 1)
        controls = dialog_buttons(dialog, tr("确认恢复"), icon_name="restore")
        cancel = controls.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setDefault(True)
        cancel.setFocus()
        layout.addWidget(controls)
        self._set_restore_feedback(tr("等待确认恢复到 {0}。", target))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._set_notice(tr("已取消版本恢复"))
            self._set_restore_feedback(tr("已取消恢复到 {0}。", target))
            return

        def done(result):
            self._set_notice(tr("已恢复到 {0}，并创建恢复提交", target), result.output)
            self._restore_refresh_pending = True
            self._set_restore_feedback(tr("恢复提交已创建，正在定位当前 HEAD…"))

        self._set_restore_feedback(tr("正在恢复到 {0}…", target))
        self._action(tr("正在恢复版本…"), lambda: repo.restore(plan), done, failed=self._restore_failed)

    def _set_remote_feedback(self, text, *, fail=False, success=False):
        colors = ("#ffb4bc", "#462d39") if fail else ("#9ce6cb", "#193932") if success else ("#c5d8ff", "#223756")
        self.remote_feedback.setStyleSheet(
            f"color: {colors[0]}; background: {colors[1]}; padding: 7px 12px; border-radius: 7px;"
        )
        self.remote_feedback.setText(text)
        self.remote_feedback.setVisible(bool(text))

    def _manage_remotes(self):
        repo = self.repo
        self._action(tr("正在读取远程仓库…"), repo.remotes, lambda remotes: self._remote_dialog(repo, remotes))

    def _remote_dialog(self, repo, remotes, *, after_add=None):
        dialog = RemoteDialog(self, remotes, self.recent_projects.remote_for(repo.root))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._set_notice(tr("已关闭远程仓库设置"))
            return
        existing = dialog.selected_remote()
        if existing:
            saved = self.recent_projects.remember_remote(repo.root, existing.name)
            self._show_remotes(remotes)
            notice = tr("当前项目的默认推送远程为 {0}", existing.name) if saved else tr("当前项目的推送偏好保存失败。")
            self._set_notice(notice, fail=not saved, success=saved)
            return

        name, url = dialog.name.currentText().strip(), dialog.address.text().strip()

        def added():
            self._show_remotes(None)
            if not self.recent_projects.remember_remote(repo.root, name):
                self._set_notice(tr("已添加远程 {0}。默认推送偏好保存失败。", name), fail=True)
            if after_add:
                after_add()

        self._write(lambda: repo.add_remote(name, url), tr("已添加远程 {0}", name), after=added)

    def _choose_push(self):
        repo, head = self.repo, self.data.work.head
        self._action(tr("正在读取推送目标…"), lambda: repo.push_context(head), lambda context: self._push_dialog(repo, context))

    def _push_dialog(self, repo, context):
        if not context.remotes:
            self._remote_dialog(repo, (), after_add=self._choose_push)
            return
        dialog = PushDialog(self, context, self.recent_projects.remote_for(repo.root))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._set_notice(tr("已取消推送"))
            return
        request = dialog.request()
        target = f"{request.remote.name}/{request.branch}"
        self._remote_operation = "push"
        waiting = tr("正在向 {0} 推送 {1}…", target, request.head.oid[:8])
        self._set_remote_feedback(waiting)

        def done(result):
            self._remote_operation = ""
            flags = [line[0] for line in result.stdout.splitlines() if line[1:2] == "\t"]
            outcome = tr("远程已是此版本") if flags and all(flag == "=" for flag in flags) else tr("推送成功")
            message = f"{outcome} · {target}"
            if not self.recent_projects.remember_remote(repo.root, request.remote.name):
                message += tr(" · 默认推送偏好保存失败")
            self._update_remote_target()
            self._set_notice(message, result.output, success=True)
            self._set_remote_feedback(message, success=True)

        def failed(error):
            self._remote_operation = ""
            self._set_remote_feedback(f"{target} · {error}", fail=True)

        self._action(waiting, lambda: repo.push_branch(request), done, failed=failed)

    def _choose_pull(self):
        repo, head = self.repo, self.data.work.head
        self._action(tr("正在读取拉取来源…"), lambda: repo.pull_context(head), lambda context: self._pull_dialog(repo, context),
                     failed=lambda error: self._set_remote_feedback(str(error), fail=True))

    def _pull_dialog(self, repo, context):
        if not context.remotes:
            self._remote_dialog(repo, (), after_add=self._choose_pull)
            return
        dialog = PullDialog(self, context, self.recent_projects.remote_for(repo.root))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._set_notice(tr("已取消拉取"))
            return
        request = dialog.request()
        target = f"{request.remote.name}/{request.branch.removeprefix('refs/heads/')}"
        waiting = tr("正在从 {0} 拉取到 {1}…", target, request.head.branch)
        self._remote_operation = "pull"
        self._set_remote_feedback(waiting)

        def done(result):
            self._remote_operation = ""
            outcome = tr("本地已包含远程提交") if "Already up to date." in result.stdout else tr("拉取成功")
            message = f"{outcome} · {target} → {request.head.branch}"
            self._set_notice(message, result.output, success=True)
            self._set_remote_feedback(message, success=True)

        def failed(error):
            self._remote_operation = ""
            self._set_remote_feedback(f"{target} · {error}", fail=True)

        self._action(waiting, lambda: repo.pull_branch(request), done, failed=failed)

    def _identity(self):
        repo = self.repo

        def edit(values):
            dialog = QDialog(self)
            dialog.setWindowTitle(tr("当前仓库的提交身份"))
            layout = QFormLayout(dialog)
            name, email = (QLineEdit(value) for value in values)
            email.setMinimumWidth(260)
            layout.addRow(tr("姓名"), name)
            layout.addRow(tr("邮箱"), email)
            layout.addRow(dialog_buttons(dialog, tr("保存"), icon_name="check"))
            if dialog.exec() == QDialog.DialogCode.Accepted:
                new_name, new_email = name.text(), email.text()
                self._write(lambda: repo.save_identity(new_name, new_email), tr("已保存当前仓库的提交身份"))
            else:
                self._set_notice(tr("已关闭提交身份设置"))

        self._action(tr("正在读取提交身份…"), repo.identity, edit)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.backdrop.sync_animation()
        elif event.type() == QEvent.Type.WindowActivate:
            self._set_window_active(True)
        elif event.type() == QEvent.Type.WindowDeactivate:
            self._set_window_active(False)

    def closeEvent(self, event):
        if self._busy:
            self._set_notice(tr("Git 操作正在执行，完成后可以关闭窗口。"))
            event.ignore()
        else:
            self.timer.stop()
            self.task_timer.stop()
            self.update_timer.stop()
            self._update_start_timer.stop()
            self._cancel_task_refresh()
            if self._scan_request is not None:
                self._scan_request.set()
                self._scan_request = None
            super().closeEvent(event)
