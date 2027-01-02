import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from subprocess import TimeoutExpired
from threading import Event
from unittest.mock import Mock, call, patch

from PySide6.QtCore import QPoint, QRect, QSettings, QTimer, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFormLayout, QLabel, QListWidget, QPushButton, QStyle, QStyleOptionViewItem, QWidget,
)

from git_workbench.collaboration import Agent, Collaborators, activity_report, email_set
from git_workbench.external_editor import EditorChoice
from git_workbench.gitrepo import _run
from git_workbench.gitrepo import (
    Branch, Commit, CommitActivity, CommitFile, FileChange, GitFailure, GitResult, Head, NotRepository, PullContext, PullRequest,
    PushContext, PushRequest, Remote, Repository, RestorePlan, Snapshot, WorkState,
)
from git_workbench.recent_projects import RecentProjects
from git_workbench.remote_dialogs import RemoteDialog
from git_workbench.statistics_page import CommitHeatmap
from git_workbench.ui import Workbench, _INACTIVE_REFRESH_DELAY
from git_workbench.updates import UpdateCheckError, UpdateInfo
from git_workbench.widgets import DiffView
from git_workbench.worktrees import TaskSnapshot, TaskState


def commit(digit, subject, *parents):
    return Commit(digit * 40, tuple(parent.oid for parent in parents), "Workbench Test", "2026-01-01", "", subject)


class UserFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        sound = patch("git_workbench.ui.play_action_sound", return_value=None)
        self.play_sound = sound.start()
        self.addCleanup(sound.stop)
        self.window = Workbench()
        self.window.timer.setInterval(40)
        self.addCleanup(self.close_window)
        self.window.show()
        self.repo = Mock(spec=Repository)
        self.repo.root = Path("firmware-demo")
        self.repo.git_dir = self.repo.root / ".git"
        self.repo.remotes.return_value = ()
        self.repo.snapshot.side_effect = lambda *_: self.snapshot
        self.repo.file_diff.side_effect = lambda _: self.preview
        self.repo.file_stamp.side_effect = lambda _: (self.preview,)
        self.repo.commit_files.return_value = ()
        self.repo.commit_activity.return_value = ()
        self.repo.commit_diff.return_value = "diff --git a/driver.c b/driver.c"

    def close_window(self):
        self.window.timer.stop()
        self.window.task_timer.stop()
        self.window._open_pool.waitForDone()
        self.window._scan_pool.waitForDone()
        self.window._pool.waitForDone()
        self.window._remote_pool.waitForDone()
        self.window._statistics_pool.waitForDone()
        self.window._sound_pool.waitForDone()
        self.window._update_pool.waitForDone()
        self.app.processEvents()
        self.window.close()
        self.window._pool.waitForDone()
        self.window._task_pool.waitForDone()
        self.app.processEvents()

    def show_state(self, name, history, changes=(), preview=""):
        head = Head(name, history[0].oid)
        self.preview = preview
        self.snapshot = Snapshot(WorkState(head, changes), (Branch(name, head.oid),), (), history, 200, False)
        return head

    def wait_for(self, condition, expected):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if condition():
                return
            self.app.processEvents()
            time.sleep(0.02)
        self.fail(f"Timed out: {expected}. Last status: {self.window.notice.text()}")

    def test_recent_project_menu_opens_below_picker_with_dark_edges(self):
        for name in ("one", "two", "three"):
            self.window.recent_projects.remember(Path(tempfile.gettempdir()) / name)
        self.window._update_project_picker()
        self.window._enable()
        picker = self.window.project_picker
        picker.setCurrentIndex(1)
        picker.showPopup()
        self.app.processEvents()
        try:
            popup = picker.view().window()
            self.assertTrue(popup.isVisible())
            self.assertGreaterEqual(popup.mapToGlobal(QPoint()).y(),
                                    picker.mapToGlobal(QPoint(0, picker.height() - 1)).y())
            rendered = popup.grab().toImage()
            self.assertLess(rendered.pixelColor(1, 1).lightness(), 100)
            QTest.keyClick(picker.view(), Qt.Key.Key_Escape)
            self.assertFalse(popup.isVisible())
            picker.showPopup()
            self.app.processEvents()
            outside = self.window.nav.button(0)
            QTest.mouseClick(popup, Qt.MouseButton.LeftButton,
                             pos=popup.mapFromGlobal(outside.mapToGlobal(outside.rect().center())))
            self.assertFalse(popup.isVisible())
            self.assertEqual(picker.currentIndex(), 1)
        finally:
            picker.hidePopup()

    def test_editor_tabs_can_close_and_reopen_from_the_activity_bar(self):
        tabs = self.window.tabs
        tab_bar = tabs.tabBar()
        closer = tab_bar.tabButton(0, tab_bar.ButtonPosition.RightSide)
        self.assertIsNotNone(closer)
        QTest.mouseClick(closer, Qt.MouseButton.LeftButton)
        self.assertFalse(tabs.isTabVisible(0))
        QTest.mouseClick(self.window.nav.button(0), Qt.MouseButton.LeftButton)
        self.assertTrue(tabs.isTabVisible(0))
        self.assertEqual(tabs.currentIndex(), 0)

        # Closing the last visible tab shows the editor background.
        self.app.processEvents()
        for _ in range(tabs.count()):
            QTest.keyClick(self.window, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(tabs.isVisible())
        self.assertTrue(self.window.editor_empty.isVisible())
        first = self.window.backdrop.grab().toImage()
        QTest.qWait(220)
        self.assertNotEqual(first, self.window.backdrop.grab().toImage())

        QTest.mouseClick(self.window.nav.button(0), Qt.MouseButton.LeftButton)
        self.assertTrue(tabs.isVisible())
        self.assertTrue(tabs.isTabVisible(0))
        self.assertEqual(tabs.currentIndex(), 0)
        self.assertEqual(self.window.page_title.text(), "源代码管理")

    def test_switching_from_settings_repaints_the_remote_table_over_the_background(self):
        window = self.window
        window.tabs.setCurrentIndex(4)
        QTest.qWait(220)
        checkbox = window.auto_open
        marker = QLabel(checkbox.parentWidget())
        marker.setStyleSheet("background: #ff0000;")
        marker.setGeometry(checkbox.x(), checkbox.y(), 170, checkbox.height())
        marker.show()
        QTest.qWait(40)
        position = marker.mapTo(window, marker.rect().center())

        def frame():
            if self.app.platformName() == "windows":
                return window.screen().grabWindow(window.winId()).toImage()
            return window.grab().toImage()

        def color_at_marker():
            image = frame()
            scale = image.devicePixelRatio()
            return image.pixelColor(round(position.x() * scale), round(position.y() * scale))

        self.assertGreater(color_at_marker().red(), 200)
        window.tabs.setCurrentIndex(3)
        self.app.processEvents()
        self.assertFalse(marker.isVisible())
        pixel = color_at_marker()
        self.assertLess(pixel.red() - pixel.blue(), 25, "The red settings marker is visible on the remote page")

        viewport = window.remote_table.viewport()
        center = viewport.mapTo(window, viewport.rect().center())

        def table_background():
            image = frame()
            scale = image.devicePixelRatio()
            return image.copy(round(center.x() * scale) - 30, round(center.y() * scale) - 30, 60, 60)

        QTest.qWait(300)
        first = table_background()
        QTest.qWait(360)
        self.assertNotEqual(first, table_background(), "The remote table masks the animated background")

    def test_page_switch_reveals_blocks_in_order_and_settles_without_residue(self):
        window = self.window
        temporary = tempfile.TemporaryDirectory(prefix="workbench-reveal-")
        self.addCleanup(temporary.cleanup)
        self.repo.root = Path(temporary.name)
        self.show_state("main", (commit("a", "base"), commit("b", "older")))
        with patch.object(Repository, "open", return_value=self.repo):
            window.open_repo(self.repo.root)
            self.wait_for(lambda: window.data is not None, "load repository state")
        self.assertTrue(window.reveal.running(), "the first read of a project reveals the workspace")
        self.wait_for(lambda: not window.reveal.running(), "workspace reveal finished")

        window._select_editor_tab(4)
        self.assertTrue(window.reveal.running(), "switching pages reveals the new page")
        delays = window.reveal._delays
        self.assertEqual(delays[window.sidebar_pages.widget(4)], 0)
        self.assertLess(delays[window.auto_open.parentWidget()], delays[window.sound_enabled.parentWidget()])
        self.wait_for(lambda: not window.reveal.running(), "settings reveal finished")
        self.assertFalse(any(child.graphicsEffect() for child in window.findChildren(QWidget)))

        for step in range(6):
            window._select_editor_tab(3 if step % 2 else 4)
            QTest.qWait(30)
        self.wait_for(lambda: not window.reveal.running(), "last reveal finished")
        self.assertFalse(any(child.graphicsEffect() for child in window.findChildren(QWidget)),
                         "rapid switching leaves no effect behind")

        window.reveal.enabled = False
        window._select_editor_tab(1)
        self.assertFalse(window.reveal.running())
        self.assertFalse(any(child.graphicsEffect() for child in window.findChildren(QWidget)))
        window.reveal.enabled = True

    def test_statistics_reveals_its_report_when_data_arrives(self):
        window = self.window
        temporary = tempfile.TemporaryDirectory(prefix="workbench-reveal-")
        self.addCleanup(temporary.cleanup)
        self.repo.root = Path(temporary.name)
        self.repo.commit_activity.return_value = tuple(
            CommitActivity(commit("a", f"调整 {index}"), (f"src/mod/{index}.c",)) for index in range(3)
        )
        self.show_state("main", (commit("a", "调整 0"),))
        with patch.object(Repository, "open", return_value=self.repo):
            window.open_repo(self.repo.root)
            self.wait_for(lambda: window.data is not None, "load repository state")
        self.wait_for(lambda: not window.reveal.running(), "workspace reveal finished")

        window._select_editor_tab(5)
        self.wait_for(lambda: window.statistics.report is not None, "statistics report")
        self.wait_for(lambda: window.statistics._reveal.running(), "statistics reveal started")
        cards = tuple(number.parentWidget() for number in window.statistics.numbers.values())
        self.assertTrue(any(card.graphicsEffect() for card in cards))
        self.wait_for(lambda: not window.statistics._reveal.running(), "statistics reveal finished")
        self.assertFalse(any(child.graphicsEffect() for child in window.findChildren(QWidget)))

    def test_statistics_incrementally_reads_new_commits_from_cache(self):
        window = self.window
        temporary = tempfile.TemporaryDirectory(prefix="workbench-stats-incremental-")
        self.addCleanup(temporary.cleanup)
        self.repo.root = Path(temporary.name)
        day = date.today().isoformat()
        first = replace(commit("a", "first"), date=day)
        second = replace(commit("b", "second", first), date=day)
        self.repo.commit_activity.return_value = (CommitActivity(first, ("src/a.c",)),)
        self.show_state("main", (first,))
        with patch.object(Repository, "open", return_value=self.repo):
            window.open_repo(self.repo.root)
            self.wait_for(lambda: window.data is not None, "load repository state")
        window._select_editor_tab(5)
        self.wait_for(lambda: window.statistics.report is not None, "initial statistics")
        self.repo.commit_activity.reset_mock()
        self.repo.commit_activity.return_value = (CommitActivity(second, ("src/b.c",)),)
        self.show_state("main", (second, first))
        window.refresh(force=True)
        self.wait_for(lambda: any(call.kwargs.get("cached_tips") == (first.oid,)
                                  for call in self.repo.commit_activity.call_args_list),
                      "incremental statistics read")
        self.wait_for(lambda: window.statistics.report is not None
                      and any(entry.activity.commit.oid == second.oid
                              for entry in window.statistics.report.ordinary),
                      "updated statistics report")

    def test_recent_project_files_open_before_git_verification_and_survive_retry(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-recent-timeout-")
        self.addCleanup(temporary.cleanup)
        root = self.repo.root = Path(temporary.name)
        (root / "main.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
        self.window.recent_projects.remember(root)
        self.show_state("main", (commit("a", "base"),))
        self.window.timer.stop()
        release = Event()

        def slow_open(_path):
            if not release.wait(8):
                raise AssertionError("The test did not release Git verification")
            with patch("git_workbench.gitrepo.subprocess.run", side_effect=TimeoutExpired("git rev-parse", 30)):
                _run(root, "rev-parse", purpose="无法读取所选文件夹的 Git 仓库。")

        with patch.object(Repository, "open", side_effect=slow_open) as opened:
            try:
                self.window.open_last_project()
                self.assertTrue(self.window._busy)
                self.assertIsNone(self.window.repo)
                self.window.nav.button(2).click()
                tree = self.window.project_files.tree
                self.wait_for(lambda: tree.topLevelItemCount() == 1, "browse before Git verification")
                tree.setCurrentItem(tree.topLevelItem(0))
                self.assertIn("int main", self.window.project_files.preview.toPlainText())
            finally:
                release.set()

            self.wait_for(lambda: not self.window._busy, "display Git verification timeout")
            self.assertIsNone(self.window.repo)
            self.assertIn("git rev-parse", self.window.notice.text())
            self.assertTrue(self.window.details_button.isEnabled())
            self.assertTrue(self.window.refresh_button.isEnabled())
            self.assertFalse(self.window.commit_button.isEnabled())
            self.window.refresh()
            opened.assert_called_once()
            opened.side_effect = None
            opened.return_value = self.repo
            self.window.refresh_button.click()
            self.wait_for(lambda: self.window.data is self.snapshot, "validate Git on retry")

        self.assertIs(self.window.repo, self.repo)
        self.assertEqual(self.window.tabs.currentIndex(), 2)
        self.assertIn("int main", self.window.project_files.preview.toPlainText())

    def test_initial_git_timeout_keeps_project_open_and_refresh_can_retry(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-timeout-")
        self.addCleanup(temporary.cleanup)
        root = self.repo.root = Path(temporary.name)
        (root / "driver.c").write_text("int port = 7;\n", encoding="utf-8")
        self.show_state("main", (commit("a", "base"),))
        self.window.timer.stop()
        release = Event()

        def delayed_status(*_):
            if not release.wait(8):
                raise AssertionError("The test did not release the first status read")
            with patch("git_workbench.gitrepo.subprocess.run", side_effect=TimeoutExpired("git status", 30)):
                _run(root, "status", purpose="无法读取工作区状态。")

        self.repo.snapshot.side_effect = delayed_status
        try:
            with patch.object(Repository, "open", return_value=self.repo):
                self.window.open_repo(root)
                self.wait_for(lambda: self.window.repo is self.repo and self.window._polling, "open before slow status")
            self.assertIsNone(self.window.data)
            self.assertFalse(self.window.commit_button.isEnabled())
            self.window.nav.button(2).click()
            tree = self.window.project_files.tree
            self.wait_for(lambda: tree.topLevelItemCount() == 1, "browse the project during Git read")
            tree.setCurrentItem(tree.topLevelItem(0))
            self.assertIn("int port = 7;", self.window.project_files.preview.toPlainText())
        finally:
            release.set()

        self.wait_for(lambda: self.window._scan_failed, "report the timed-out Git step")
        self.assertIs(self.window.repo, self.repo)
        self.assertIn("git status", self.window.notice.text())
        self.assertIn("无法读取工作区状态", self.window._last_output)
        self.assertIn("30 秒", self.window._last_output)
        self.assertTrue(self.window.details_button.isEnabled())
        self.assertTrue(self.window.refresh_button.isEnabled())
        self.window.refresh()
        self.assertEqual(self.repo.snapshot.call_count, 1)

        self.repo.snapshot.side_effect = None
        self.repo.snapshot.return_value = self.snapshot
        self.window.refresh_button.click()
        self.wait_for(lambda: self.window.data is self.snapshot, "retry promptly on manual refresh")
        self.assertFalse(self.window._scan_failed)
        self.assertIn("HEAD aaaaaaaa", self.window.head_badge.text())

    def test_project_switch_can_open_while_an_old_git_read_is_running(self):
        self.window.timer.stop()
        self.show_state("main", (commit("a", "old project"),), (FileChange("old.c", working="M"),))
        old_snapshot = self.snapshot
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(self.repo.root)
            self.wait_for(lambda: self.window.data is old_snapshot, "load first project")
        started, release = Event(), Event()

        def slow_old_refresh(*_):
            started.set()
            if not release.wait(8):
                raise AssertionError("The test did not release the old status read")
            return old_snapshot

        self.repo.snapshot.side_effect = slow_old_refresh
        other = Mock(spec=Repository)
        other.root = self.repo.root.with_name("other-project")
        self.show_state("feature", (commit("b", "other project"),))
        other.snapshot.return_value = self.snapshot
        try:
            self.window.refresh()
            self.wait_for(started.is_set, "start old refresh")
            with patch.object(Repository, "open", return_value=other):
                self.window.open_repo(other.root)
                self.wait_for(lambda: self.window.repo is other, "open another project while old refresh waits")
            self.wait_for(lambda: self.window.data is self.snapshot, "load new status before old refresh returns")
            self.assertEqual(self.window.files.topLevelItemCount(), 0)
            self.assertIn("HEAD bbbbbbbb", self.window.head_badge.text())
        finally:
            release.set()

        self.window._scan_pool.waitForDone()
        self.app.processEvents()
        self.assertIs(self.window.data, self.snapshot)
        self.assertIn("HEAD bbbbbbbb", self.window.head_badge.text())

    def test_switching_branch_owned_by_worktree_opens_that_worktree(self):
        self.window.timer.stop()
        self.show_state("main", (commit("a", "main"),))
        self.snapshot = replace(
            self.snapshot,
            branches=(*self.snapshot.branches, Branch("task/chatgpt/电机驱动", self.snapshot.work.head.oid)),
        )
        self.repo.snapshot.side_effect = lambda *_: self.snapshot
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(self.repo.root)
            self.wait_for(lambda: self.window.data is self.snapshot, "open repository with worktree branch")
        worktree_path = Path("worktree-demo")
        self.window._task_snapshots = (TaskSnapshot(
            path=worktree_path, is_main=False, agent_id="chatgpt", module="电机驱动",
            branch="task/chatgpt/电机驱动",
        ),)
        self.window._fill_branches(self.window.data)
        rows = [self.window.branches.item(index) for index in range(self.window.branches.count())]
        occupied = next(row for row in rows if row.data(Qt.ItemDataRole.UserRole).name == "task/chatgpt/电机驱动")
        self.assertIn("worktree", occupied.text())
        self.window.branches.setCurrentItem(occupied)
        with patch.object(self.window, "open_repo") as open_repo:
            self.window._switch_branch()
            open_repo.assert_called_once_with(worktree_path)
        self.repo.switch_branch.assert_not_called()

    def test_new_task_status_appears_while_old_project_details_wait(self):
        self.window.timer.stop()
        self.window.task_timer.stop()
        old = self.repo
        new = Mock(spec=Repository)
        new.root = old.root.with_name("new-project")
        self.show_state("main", (commit("a", "old project"),), (FileChange("old.c", working="M"),))
        new.snapshot.return_value = replace(
            self.snapshot, work=WorkState(Head("new", "b" * 40), (FileChange("new.c", working="M"),)),
        )
        started, release = Event(), Event()

        def rows(repo):
            branch = "old" if repo is old else "new"
            return (TaskSnapshot(repo.root, True, branch=branch, loading=True),)

        def states(repo, *_args, **_kwargs):
            row = rows(repo)[0]
            return (TaskState(replace(row, loading=False, changed=1, clean=False)),)

        def details(repo, states, *_args, **_kwargs):
            if repo is old:
                started.set()
                if not release.wait(8):
                    raise AssertionError("The test did not release old task details")
            return (replace(states[0].snapshot, latest=repo.root.name),)

        with (
            patch.object(Repository, "open", side_effect=[old, new]),
            patch("git_workbench.ui.immediate_task_snapshots", side_effect=rows),
            patch("git_workbench.ui.task_states", side_effect=states),
            patch("git_workbench.ui.task_commit_details", side_effect=details),
        ):
            try:
                self.window.open_repo(old.root)
                self.wait_for(started.is_set, "start delayed task details")
                self.assertIn("有改动 1", self.window.task_panel.tree.topLevelItem(0).text(1))
                self.window.open_repo(new.root)
                self.wait_for(lambda: self.window._task_snapshots[0].latest == new.root.name,
                              "publish new task details while old project waits")
            finally:
                release.set()
            self.window._task_pool.waitForDone()
            self.app.processEvents()
            self.assertEqual(self.window._task_snapshots[0].latest, new.root.name)

    def test_task_conflict_stays_visible_while_refresh_recomputes(self):
        self.window.timer.stop()
        self.window.task_timer.stop()
        self.window.repo = self.repo
        self.window.collaborators = Collaborators()
        initial = (
            TaskSnapshot(self.repo.root, True, branch="main", head="a" * 40, changed=1, clean=False,
                         conflict=True, conflict_paths=("control/pid.c",), conflict_with=("control",)),
            TaskSnapshot(Path("control-wt"), False, agent_id="deepseek", module="control",
                         branch="task/deepseek/control", head="b" * 40, changed=1, clean=False,
                         conflict=True, conflict_paths=("control/pid.c",), conflict_with=("主工作区",)),
        )
        self.window._task_snapshots = initial
        self.window._apply_current_task_state()
        started, release = Event(), Event()

        def states(*_args, **_kwargs):
            return tuple(TaskState(replace(row, conflict=False, conflict_paths=(), conflict_with=()))
                         for row in initial)

        def details(_repo, state_rows, *_args, **_kwargs):
            started.set()
            if not release.wait(8):
                raise AssertionError("The test did not release conflict recomputation")
            return tuple(row.snapshot for row in state_rows)

        def conflicts(rows, *_args, **_kwargs):
            return tuple(replace(row, conflict=True, conflict_paths=("control/pid.c",),
                                 conflict_with=("主工作区",)) for row in rows)

        with (
            patch("git_workbench.ui.task_states", side_effect=states),
            patch("git_workbench.ui.task_commit_details", side_effect=details),
            patch("git_workbench.ui.task_conflicts", side_effect=conflicts),
        ):
            try:
                self.window._refresh_tasks(force=True)
                self.wait_for(started.is_set, "start task conflict recomputation")
                self.app.processEvents()
                self.assertTrue(self.window._task_snapshots[0].conflict)
                self.assertEqual(self.window._task_snapshots[0].conflict_paths, ("control/pid.c",))
                self.assertIn("路径冲突", self.window.task_panel.tree.topLevelItem(0).text(1))
            finally:
                release.set()
            self.wait_for(lambda: self.window._task_request is None, "finish task refresh")
            self.app.processEvents()
            self.assertTrue(self.window._task_snapshots[0].conflict)
            self.assertIn("路径冲突", self.window.task_panel.tree.topLevelItem(0).text(1))

    def test_open_commit_external_refresh_and_restore_through_window(self):
        path = "firmware/driver.c"
        change = FileChange(path, working="M")
        baseline = commit("a", "board booted")
        committed = commit("b", "Commit from window", baseline)
        initial = self.show_state("main", (baseline,), (change,), "+checked edit")
        with patch.object(Repository, "open", return_value=self.repo), patch.object(
            QFileDialog, "getExistingDirectory", return_value="firmware-demo",
        ):
            QTest.mouseClick(self.window.open_button, Qt.MouseButton.LeftButton)
            self.wait_for(lambda: self.window.files.topLevelItemCount() == 1, "open repository")

        def save_checked(*_, **_options):
            self.show_state("main", (committed, baseline))
            return GitResult(0, "", "")

        self.repo.commit_selected.side_effect = save_checked
        self.window.files.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
        self.window.message.setPlainText(committed.subject)
        self.assertTrue(self.window.commit_button.isEnabled())

        def choose_current_author(dialog):
            dialog.mine.setChecked(True)
            dialog.accept()
            return dialog.result()

        with patch.object(QDialog, "exec", new=choose_current_author):
            QTest.mouseClick(self.window.commit_button, Qt.MouseButton.LeftButton)
        self.wait_for(lambda: self.window.data.history[0] == committed, "commit button refresh")
        self.repo.commit_selected.assert_called_once_with((path,), committed.subject, initial)

        self.show_state("agent/driver", (committed, baseline), (change,), "+agent edit")
        self.wait_for(lambda: self.window.head_badge.text() == "agent/driver · HEAD bbbbbbbb" and
                      self.window.files.topLevelItemCount() == 1, "external branch and file overview")
        self.repo.file_diff.assert_not_called()
        self.assertEqual(self.window.files.topLevelItem(0).text(1), path)
        QTest.mouseClick(self.window.work_review.details_button, Qt.MouseButton.LeftButton)
        self.wait_for(lambda: "+agent edit" in self.window.file_diff.toPlainText(), "open the selected file diff")
        self.preview = "+second edit"
        self.wait_for(lambda: "+second edit" in self.window.file_diff.toPlainText(), "edit with same status")

        agent = commit("c", "Agent commit", committed)
        head = self.show_state("agent/driver", (agent, committed, baseline))
        self.wait_for(lambda: self.window.data.history[0] == agent and
                      not self.window.data.work.changes, "external commit")
        self.assertEqual(self.window.work_review.currentIndex(), 0)
        plan = RestorePlan(head, baseline, "e" * 40, (("M", path),))
        self.repo.plan_restore.return_value = plan
        restored = commit("d", "恢复到基线", agent)

        def save_restore(_):
            self.show_state("agent/driver", (restored, agent, committed, baseline))
            return GitResult(0, "", "")

        self.repo.restore.side_effect = save_restore
        self.window.tabs.setCurrentIndex(1)
        self.window.history.setCurrentItem(self.window.history.topLevelItem(2))
        confirmations = []

        def confirm(dialog):
            confirmations.append(dialog.findChild(DiffView).toPlainText())
            accept = next(button for button in dialog.findChildren(QPushButton) if button.text() == "确认恢复")
            accept.click()
            return dialog.result()

        with patch.object(QDialog, "exec", new=confirm):
            QTest.mouseClick(self.window.restore_button, Qt.MouseButton.LeftButton)
            self.wait_for(lambda: self.window.data.history[0] == restored, "restore button refresh")
        self.assertEqual(confirmations, [f"修改   {path}"])
        self.repo.plan_restore.assert_called_once_with(baseline, head)
        self.repo.restore.assert_called_once_with(plan)
        self.assertEqual(self.window._historical(), restored)
        self.assertIn(restored.oid[:8], self.window.restore_feedback.text())
        self.assertIn("当前 HEAD", self.window.history.currentItem().text(2))

    def test_choose_agent_author_for_reviewed_files_and_cancel_keeps_draft(self):
        path = "src/driver.c"
        base = commit("a", "baseline")
        change = FileChange(path, working="M")
        head = self.show_state("main", (base,), (change,))
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(self.repo.root)
            self.wait_for(lambda: self.window.data is not None, "open firmware project")
        self.window._save_collaborators(Collaborators(
            frozenset({"user@example.test"}),
            (Agent("chatgpt", "ChatGPT", email_set("chatgpt@example.test"), "[ChatGPT]"),
             Agent("zcode", "ZCode", email_set("zcode@example.test, agent-alt@example.test"), "[Agent]",
                   primary_email="zcode@example.test")),
        ))
        self.window.files.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
        self.window.message.setPlainText("Review driver module")

        def try_submit_without_a_choice(dialog):
            self.assertFalse(dialog.mine.isChecked())
            self.assertFalse(dialog.agent.isChecked())
            self.assertFalse(dialog.confirm.isEnabled())
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
            return QDialog.DialogCode.Accepted

        with patch.object(QDialog, "exec", new=try_submit_without_a_choice):
            self.window.commit_button.click()
        self.repo.commit_selected.assert_not_called()
        self.assertEqual(self.window.checked, {path})
        self.assertEqual(self.window.message.toPlainText(), "Review driver module")

        confirmation = []

        def choose_agent(dialog):
            dialog.agent.click()
            self.assertEqual(dialog.agent_picker.currentIndex(), -1)
            self.assertFalse(dialog.confirm.isEnabled())
            dialog.agent_picker.setCurrentIndex(dialog.agent_picker.findData("chatgpt"))
            self.assertEqual(dialog.agent_picker.currentText(), "ChatGPT")
            self.assertTrue(dialog.confirm.isEnabled())
            dialog.agent_picker.setCurrentIndex(dialog.agent_picker.findData("zcode"))
            self.assertEqual(dialog.agent_picker.currentText(), "ZCode")
            self.assertEqual(dialog.commit_message(), "Review driver module\n\nAssisted-by: ZCode")
            dialog.confirm.click()
            confirmation.append((dialog.result(), dialog.detail.text()))
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, "exec", new=choose_agent):
            self.window.commit_button.click()
        self.assertEqual(len(confirmation), 1)
        self.assertEqual(confirmation[0][0], QDialog.DialogCode.Accepted)
        self.assertIn("Assisted-by: ZCode", confirmation[0][1])
        self.repo.commit_selected.assert_not_called()

        revised = replace(commit("b", "Review driver module", base), email="user@example.test",
                          message="Review driver module\n\nAssisted-by: ZCode")

        def save_checked(*_, **_options):
            self.show_state("main", (revised, base))
            return GitResult(0, "", "")

        def accept_agent(dialog):
            dialog.agent.click()
            dialog.agent_picker.setCurrentIndex(dialog.agent_picker.findData("zcode"))
            dialog.confirm.click()
            return QDialog.DialogCode.Accepted

        self.repo.commit_selected.side_effect = save_checked
        with patch.object(QDialog, "exec", new=accept_agent):
            self.window.commit_button.click()
        self.wait_for(lambda: self.window.data.history[0] == revised, "refresh reviewed Agent commit")
        self.repo.commit_selected.assert_called_once_with((path,), revised.message, head)
        self.assertEqual(self.window.collaborators.role(revised), "agent:zcode")

    def test_action_sound_plays_at_configured_volume_and_settings_survive_restart(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-audio-")
        self.addCleanup(temporary.cleanup)
        settings_path = str(Path(temporary.name) / "preferences.ini")
        self.close_window()
        self.window = Workbench(QSettings(settings_path, QSettings.Format.IniFormat), auto_update=False)
        self.window.show()
        change = FileChange("driver.c", working="M")
        self.show_state("main", (commit("a", "baseline"),), (change,))
        self.repo.push_context.side_effect = GitFailure("test push context")
        self.repo.pull_context.side_effect = GitFailure("test pull context")
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(self.repo.root)
            self.wait_for(lambda: self.window.data is not None, "open repository for sound buttons")

        self.window.files.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
        self.window.message.setPlainText("driver change")
        self.window.sound_volume.setValue(57)
        operations = ((self.window.commit_button, "commit"), (self.window.push_button, "push"),
                      (self.window.pull_button, "pull"))
        with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            for button, action in operations:
                self.assertTrue(button.isEnabled())
                self.play_sound.reset_mock()
                button.click()
                self.window._sound_pool.waitForDone()
                self.wait_for(lambda: not self.window._busy, "finish button action")
                self.play_sound.assert_called_once_with(action, 57)

        self.play_sound.reset_mock()
        started, release = Event(), Event()

        def hold_first_clip(action, _volume):
            if action == "commit":
                started.set()
                if not release.wait(8):
                    raise AssertionError("The test did not release audio playback")

        self.play_sound.side_effect = hold_first_clip
        previews = self.window.sound_preview.menu().actions()
        try:
            previews[0].trigger()
            self.wait_for(started.is_set, "start the first preview")
            previews[1].trigger()
            previews[2].trigger()
            self.play_sound.assert_called_once_with("commit", 57)
        finally:
            release.set()
        self.window._sound_pool.waitForDone()
        self.assertEqual(self.play_sound.call_args_list, [call("commit", 57), call("push", 57), call("pull", 57)])
        self.play_sound.side_effect = None

        self.play_sound.reset_mock()
        self.window.sound_enabled.setChecked(False)
        self.assertFalse(self.window.sound_preview.isEnabled())
        self.window.pull_button.click()
        self.window._sound_pool.waitForDone()
        self.wait_for(lambda: not self.window._busy, "finish muted pull action")
        self.play_sound.assert_not_called()
        self.assertEqual(self.repo.pull_context.call_count, 2)

        self.close_window()
        self.window = Workbench(QSettings(settings_path, QSettings.Format.IniFormat), auto_update=False)
        self.assertFalse(self.window.sound_enabled.isChecked())
        self.assertEqual(self.window.sound_volume.value(), 57)
        self.assertEqual(self.window.sound_level.text(), "57%")

    def test_commit_graph_nodes_use_collaborator_colors_in_both_views(self):
        day = date.today().isoformat()
        gpt = replace(commit("a", "Agent 一"), email="gpt@example.test", date=day,
                      message="Agent 一\n\n[ChatGPT]")
        zcode = replace(commit("b", "Agent 二", gpt), email="zcode@example.test", date=day,
                        message="Agent 二\n\n[ZCode]")
        head = replace(commit("c", "本人提交", zcode), email="me@example.test", date=day)
        self.show_state("main", (head, zcode, gpt))
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(self.repo.root)
            self.wait_for(lambda: self.window.data is not None, "open project")
        self.window._save_collaborators(Collaborators(
            email_set("me@example.test"),
            (Agent("chatgpt", "ChatGPT", email_set("gpt@example.test"), "[ChatGPT]"),
             Agent("zcode", "ZCode", email_set("zcode@example.test"), "[ZCode]")),
        ))
        self.window.nav.button(1).click()

        expected_roles = ["mine", "agent:zcode", "agent:chatgpt"]
        expected_colors = ["#63adff", "#4dd4ba", "#c29bf2"]

        def graph_rows():
            return [self.window.history.topLevelItem(row).data(0, Qt.ItemDataRole.UserRole)
                    for row in range(self.window.history.topLevelItemCount())]

        def painted_node_colors(rows):
            colors = []
            for index_in_tree, graph in enumerate(rows):
                option = QStyleOptionViewItem()
                option.rect = QRect(0, 0, 110, 30)
                option.state = QStyle.StateFlag.State_Enabled
                image = QImage(110, 30, QImage.Format.Format_ARGB32_Premultiplied)
                image.fill(Qt.GlobalColor.transparent)
                painter = QPainter(image)
                item = self.window.history.topLevelItem(index_in_tree)
                index = self.window.history.indexFromItem(item, 0)
                self.window.history_graph.paint(painter, option, index)
                painter.end()
                x = 11 + round(graph.lane * self.window.history_graph.unit)
                colors.append(image.pixelColor(x, 15).name())
            return colors

        self.window.graph_mode.setCurrentIndex(0)
        branch_rows = graph_rows()
        self.assertEqual([row.role for row in branch_rows], expected_roles)
        self.assertEqual([row.hue for row in branch_rows], expected_colors)
        self.assertEqual(painted_node_colors(branch_rows), expected_colors)

        self.window.graph_mode.setCurrentIndex(1)
        collaborator_rows = graph_rows()
        self.assertEqual([row.lane for row in collaborator_rows], [0, 4, 2])
        self.assertEqual([row.role for row in collaborator_rows], expected_roles)
        self.assertEqual([row.hue for row in collaborator_rows], expected_colors)
        self.assertEqual(painted_node_colors(collaborator_rows), expected_colors)

    def test_collaborator_lanes_statistics_and_file_first_commit_review(self):
        day = date.today().isoformat()
        base = replace(commit("a", "基线"), email="me@example.test", date=day)
        agent = replace(commit("b", "加驱动", base), email="agent@example.test", date=day)
        head = replace(commit("c", "补接线", agent), email="me@example.test", date=day)
        self.show_state("main", (head, agent, base))
        self.repo.commit_files.return_value = (CommitFile("src/driver.c", "M"), CommitFile("README.md", "A"))
        self.repo.commit_activity.return_value = (
            CommitActivity(head, ("src/driver.c", "README.md")),
            CommitActivity(agent, ("src/driver.c", "src/session.c")),
            CommitActivity(base, ("README.md",)),
        )
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(self.repo.root)
            self.wait_for(lambda: self.window.data is not None, "open project")
        self.window._save_collaborators(Collaborators(
            frozenset({"me@example.test"}), (Agent("bot", "Bot", email_set("agent@example.test")),),
        ))
        self.window.nav.button(1).click()
        self.window.graph_mode.setCurrentIndex(1)
        graph_rows = [self.window.history.topLevelItem(row).data(0, Qt.ItemDataRole.UserRole) for row in range(3)]
        self.assertEqual([row.lane for row in graph_rows], [0, 2, 0])
        self.assertEqual([row.role for row in graph_rows], ["mine", "agent:bot", "mine"])
        self.assertTrue(any(edge.left == 0 and edge.right == 2 for edge in graph_rows[0].edges))
        self.window.role_chips["agent:bot"].click()
        self.assertEqual(self.window.history_graph.focus_role, "agent:bot")
        self.wait_for(lambda: self.window.commit_files.topLevelItemCount() == 2, "list changed commit files")
        self.assertEqual(self.window.commit_review.currentIndex(), 0)
        self.repo.commit_diff.assert_not_called()
        self.window.commit_files.setCurrentItem(self.window.commit_files.topLevelItem(1))
        QTest.mouseClick(self.window.commit_review.details_button, Qt.MouseButton.LeftButton)
        self.wait_for(lambda: "diff --git" in self.window.commit_diff.toPlainText(), "open selected commit file diff")
        self.repo.commit_diff.assert_called_once_with(head, ("README.md",))
        self.window.commit_review.back_button.click()
        self.assertEqual(self.window.commit_review.currentIndex(), 0)

        self.window.nav.button(5).click()
        stats = self.window.statistics
        self.wait_for(lambda: stats.report is not None, "read submission statistics")
        self.assertEqual(stats.numbers["mine"].text(), "2")
        self.assertEqual(stats.numbers["agent:bot"].text(), "1")
        self.assertEqual(stats.report.shared_files, 1)
        heatmap_panel = stats.heatmap.parentWidget()
        trend_panel = stats.trend.parentWidget()
        charts = heatmap_panel.parentWidget()
        changes = stats.modules.parentWidget()
        self.assertIs(trend_panel.parentWidget(), charts)
        self.assertLess(trend_panel.geometry().right(), heatmap_panel.geometry().left())
        self.assertIs(stats.details.parentWidget(), changes)
        self.assertLess(stats.modules.geometry().right(), stats.details.geometry().left())
        self.assertEqual(stats.modules.geometry().top(), stats.details.geometry().top())
        self.assertIs(charts.parentWidget(), changes.parentWidget())
        self.assertLess(charts.geometry().bottom(), changes.geometry().top())
        self.assertEqual(stats.heatmap.palette_mode, "role")
        self.wait_for(lambda: bool(stats.trend._bars), "paint the commit trend")
        bar = next(rect for rect, _, role, _ in stats.trend._bars if role == "agent:bot")
        QTest.mouseClick(stats.trend, Qt.MouseButton.LeftButton, pos=bar.center().toPoint())
        self.assertIn("当周 · Bot", stats.detail_title.text())
        self.assertEqual(stats.details_model.rowCount(), 1)
        stats.reset_button.click()
        self.assertEqual(len(stats.heatmap.roles), len(stats.report.roles))
        self.assertEqual(len(stats.heatmap.weeks), len(stats.report.weeks))
        author_row = stats.report.roles.index("agent:bot")
        active_week = next(column for column, (_, groups) in enumerate(stats.report.weeks) if groups)
        self.assertEqual(stats.heatmap.count_at(author_row, active_week), 1)
        self.assertIn("Bot · 1 次提交", stats.heatmap.cell_tooltip(author_row, active_week))
        self.wait_for(lambda: bool(stats.heatmap._cells), "paint the commit heatmap")
        activity_cell = stats.heatmap.cell_rect(author_row, active_week)
        point = activity_cell.center().toPoint() - QPoint(
            stats.heatmap.horizontalScrollBar().value(), stats.heatmap.verticalScrollBar().value())
        QTest.mouseClick(stats.heatmap.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertIn("当周 · Bot", stats.detail_title.text())
        self.assertEqual(stats.details_model.rowCount(), 1)
        modules = [stats.modules.item(row).text() for row in range(stats.modules.count())]
        self.assertEqual(modules, [folder for folder, _ in stats.report.modules])
        module_item = stats.modules.item(modules.index("src"))
        QTest.mouseClick(stats.modules.viewport(), Qt.MouseButton.LeftButton,
                         pos=stats.modules.visualItemRect(module_item).center())
        self.assertIn("src", stats.detail_title.text())
        self.assertEqual(stats.details_model.rowCount(), 2)
        head_files = stats.details_model.index(0, 3).data(Qt.ItemDataRole.ToolTipRole)
        self.assertEqual(head_files, "src/driver.c")
        stats.reset_button.click()
        self.assertEqual(stats.modules.currentRow(), -1)
        self.assertEqual(stats.details_model.rowCount(), 3)
        stats.modules.setCurrentItem(module_item)
        agent_row = next(row for row, entry in enumerate(stats.details_model.entries) if entry.activity.commit == agent)
        stats.details.doubleClicked.emit(stats.details_model.index(agent_row, 2))
        self.assertEqual(self.window.tabs.currentIndex(), 1)
        self.assertEqual(self.window._historical(), agent)
        self.assertEqual(self.window.commit_review.currentIndex(), 0)

    def test_unmarked_statistics_filter_override_and_report_export(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-report-")
        self.addCleanup(temporary.cleanup)
        day = date.today().isoformat()
        mine = replace(commit("a", "本人提交"), email="me@example.test", date=day, message="本人提交")
        assisted = replace(commit("b", "Agent 提交", mine), email="me@example.test", date=day,
                           message="Agent 提交\n\nAssisted-by: Bot:model-x")
        unmarked = replace(commit("c", "未知提交", assisted), date=day)
        self.show_state("main", (unmarked, assisted, mine))
        self.repo.commit_activity.return_value = (
            CommitActivity(unmarked, ("src/a.c",)), CommitActivity(assisted, ("src/a.c",)),
            CommitActivity(mine, ("README.md",)),
        )
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(self.repo.root)
            self.wait_for(lambda: self.window.data is not None, "open project")
        self.window._save_collaborators(Collaborators(
            frozenset({"me@example.test"}), (Agent("bot", "Bot", email_set("bot@example.test")),),
        ))
        self.window.nav.button(5).click()
        stats = self.window.statistics
        self.wait_for(lambda: stats.report is not None, "read statistics")
        self.assertEqual(stats.report.unmarked, 1)
        self.assertIn("未标记 1（33%）", stats.status.text())
        self.assertTrue(stats.unmarked_button.isEnabled())
        self.assertEqual(stats.unmarked_button.text(), "未标记 1")
        stats.unmarked_button.click()
        self.assertIn("未标记 · 1 项", stats.detail_title.text())
        self.assertEqual(stats.details_model.rowCount(), 1)
        self.assertEqual(stats.details_model.role_text(stats.details_model.entries[0]), "待归类（未标记）")
        with patch.object(QFileDialog, "getExistingDirectory", return_value=temporary.name):
            stats.export_button.click()
        self.wait_for(lambda: "已导出审计报告" in self.window.notice.text(), "export report")
        files = sorted(Path(temporary.name).iterdir())
        self.assertEqual([path.suffix for path in files], [".json", ".md"])
        payload = json.loads(next(path for path in files if path.suffix == ".json").read_text(encoding="utf-8"))
        self.assertEqual(payload["caliberVersion"], 1)
        self.assertEqual(payload["totals"]["agent:bot"], 1)
        self.assertEqual(payload["unmarked"]["count"], 1)
        self.assertEqual([item["subject"] for item in payload["unmarked"]["commits"]], ["未知提交"])
        self.assertIn("未标记提交（1 / 3", next(path for path in files if path.suffix == ".md").read_text(encoding="utf-8"))
        self.window._apply_override(unmarked.oid, "agent:bot")
        self.wait_for(lambda: stats.report is not None and stats.report.unmarked == 0, "override clears unmarked")
        self.assertEqual(stats.report.totals["agent:bot"], 2)
        self.assertEqual(stats.unmarked_button.text(), "未标记 0")
        self.assertFalse(stats.unmarked_button.isEnabled())

    def test_pause_and_inactive_refresh_throttle(self):
        self.show_state("main", (commit("a", "base"),))
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(self.repo.root)
            self.wait_for(lambda: self.window.data is not None, "open project")
        self.wait_for(lambda: not self.window._polling, "initial scan finished")
        self.window.timer.stop()
        self.window.pause_button.click()
        self.assertTrue(self.window._refresh_paused)
        self.assertEqual(self.window.sync_label.text(), "已暂停自动刷新")
        self.repo.snapshot.reset_mock()
        self.window.refresh()
        self.app.processEvents()
        self.repo.snapshot.assert_not_called()
        self.window._refresh_now()
        self.wait_for(lambda: self.repo.snapshot.called, "manual refresh while paused")
        self.wait_for(lambda: not self.window._polling, "manual scan finished")
        self.window.pause_button.click()
        self.assertFalse(self.window._refresh_paused)
        self.wait_for(lambda: not self.window._polling, "resumed scan finished")
        self.window._set_window_active(False)
        self.assertEqual(self.window.sync_label.text(), "自动刷新（后台降频）")
        self.window._last_scan = time.monotonic()
        self.repo.snapshot.reset_mock()
        self.window.refresh()
        self.app.processEvents()
        self.repo.snapshot.assert_not_called()
        self.window._last_scan = time.monotonic() - _INACTIVE_REFRESH_DELAY - 1
        self.window.refresh()
        self.wait_for(lambda: self.repo.snapshot.called, "background refresh after throttle window")
        self.wait_for(lambda: not self.window._polling, "background scan finished")

    def test_weekly_statistics_dates_show_the_selected_week_range(self):
        tuesday = Commit("a" * 40, (), "Me", "2026-12-08", "", "周二提交", "me@example.test", "周二提交")
        wednesday = replace(tuesday, oid="b" * 40, date="2026-12-09", subject="周三提交", message="周三提交")
        profile = Collaborators(email_set("me@example.test"))
        report = activity_report(
            (CommitActivity(tuesday, ("src/a.c",)), CommitActivity(wednesday, ("src/b.c",))),
            profile, "2026-12-01", "2026-12-15",
        )
        stats = self.window.statistics
        stats._reveal.enabled = False
        stats.show_report(
            report,
            {role: profile.role_name(role) for role in report.roles},
            {role: profile.role_color(role) for role in report.roles},
        )
        self.assertEqual([stats.heatmap.column_label(column) for column in range(3)],
                         ["12/1", "12/7", "12/14"])
        self.assertEqual(stats.heatmap.horizontalScrollBar().maximum(), 0)
        self.assertLessEqual(stats.charts.sizes()[1], max(300, stats.heatmap.content_width() + 40))
        self.assertEqual(stats.trend._ranges["2026-12-07"], (date(2026, 12, 7), date(2026, 12, 13)))
        cell_row = report.roles.index("mine")
        self.assertIn("2026-12-07 至 2026-12-13 当周", stats.heatmap.cell_tooltip(cell_row, 1))
        stats._week_selected(report.roles.index("mine"), 1)
        self.assertEqual(stats.detail_title.text(), "2026-12-07 至 2026-12-13 当周 · 我的 · 2 项")
        self.assertEqual([stats.details_model.index(row, 0).data() for row in range(2)],
                         ["2026-12-09", "2026-12-08"])

    def test_heatmap_scrolls_instead_of_squeezing_many_weeks(self):
        heatmap = CommitHeatmap()
        heatmap.resize(320, 120)
        heatmap.show()
        weeks = tuple((f"2026-{month:02d}-{day:02d}", {"mine": (1,)}) for month, day in
                      ((10, 5), (10, 12), (10, 19), (10, 26), (11, 2), (11, 9), (11, 16), (11, 23),
                       (11, 30), (12, 7), (12, 14), (12, 21), (12, 28)))
        roles = tuple(f"role{index}" for index in range(8))
        heatmap.set_weeks(weeks, roles, {role: role for role in roles},
                          {role: "#77a7ff" for role in roles}, "2026-10-05", "2027-01-03")
        self.app.processEvents()
        self.assertGreater(heatmap.horizontalScrollBar().maximum(), 0)
        self.assertGreater(heatmap.verticalScrollBar().maximum(), 0)
        self.assertEqual(heatmap.cell_rect(0, 0).width(), heatmap.cell_rect(0, 12).width())
        picked = []
        heatmap.selected.connect(lambda row, column: picked.append((row, column)))
        heatmap.horizontalScrollBar().setValue(heatmap.horizontalScrollBar().maximum())
        heatmap.verticalScrollBar().setValue(heatmap.verticalScrollBar().maximum())
        self.app.processEvents()
        target = heatmap.cell_rect(7, 12)
        point = target.center().toPoint() - QPoint(heatmap.horizontalScrollBar().value(),
                                                   heatmap.verticalScrollBar().value())
        QTest.mouseClick(heatmap.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(picked, [(7, 12)])
        heatmap.deleteLater()

    def test_head_is_marked_and_can_be_located_when_other_branch_is_first(self):
        old = commit("a", "older version")
        current = replace(commit("b", "current branch", old), refs="HEAD -> main, tag: board-v1")
        other = commit("c", "another branch", old)
        self.show_state("main", (other, current, old))
        self.snapshot = replace(self.snapshot, work=WorkState(Head("main", current.oid), ()),
                                branches=(Branch("main", current.oid),))
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo("firmware-demo")
            self.wait_for(lambda: self.window.data is not None, "open repository")

        self.window.tabs.setCurrentIndex(1)
        self.assertEqual(self.window.head_badge.text(), "main · HEAD bbbbbbbb")
        self.assertEqual(self.window._historical(), current)
        self.window.history.setCurrentItem(self.window.history.topLevelItem(0))
        row = self.window.history.topLevelItem(1)
        self.assertIn("当前 HEAD", row.text(2))
        self.assertTrue(row.font(2).bold())
        QTest.mouseClick(self.window.locate_head_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.window._historical(), current)

    def test_restore_shows_pending_no_change_blocked_and_cancelled(self):
        target = commit("a", "selected version")
        current = commit("b", "current version", target)
        head = self.show_state("main", (current, target))
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo("firmware-demo")
            self.wait_for(lambda: self.window.data is not None, "open repository")
        self.window.tabs.setCurrentIndex(1)
        self.window.history.setCurrentItem(self.window.history.topLevelItem(1))

        release = Event()
        self.addCleanup(release.set)

        def no_change(*_):
            release.wait(2)
            return RestorePlan(head, target, "e" * 40, ())

        self.repo.plan_restore.side_effect = no_change
        QTest.mouseClick(self.window.restore_button, Qt.MouseButton.LeftButton)
        self.assertTrue(self.window.restore_feedback.isVisible())
        self.assertIn("正在检查", self.window.restore_feedback.text())
        release.set()
        self.wait_for(lambda: not self.window._busy, "same files")
        self.assertIn("一致", self.window.restore_feedback.text())

        self.repo.plan_restore.side_effect = GitFailure("工作区有未提交的改动。请先处理改动，再恢复旧版本。")
        QTest.mouseClick(self.window.restore_button, Qt.MouseButton.LeftButton)
        self.wait_for(lambda: not self.window._busy, "blocked restore")
        self.assertIn("未提交", self.window.restore_feedback.text())
        self.assertTrue(self.window.restore_feedback.isVisible())

        self.repo.plan_restore.side_effect = None
        self.repo.plan_restore.return_value = RestorePlan(head, target, "e" * 40, (("M", "driver.c"),))
        with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            QTest.mouseClick(self.window.restore_button, Qt.MouseButton.LeftButton)
            self.wait_for(lambda: not self.window._busy, "cancelled restore")
        self.assertIn("已取消", self.window.restore_feedback.text())
        self.repo.restore.assert_not_called()

    def test_toolbar_switches_push_target_and_shows_the_branch_upstream(self):
        head = self.show_state("main", (commit("a", "Driver"),))
        github = Remote("origin", ("https://github.com/example/board.git",))
        mirror = Remote("mirror", ("git@gitee.com:example/board.git",), github.push_urls)
        self.repo.remotes.return_value = (github, mirror)
        self.snapshot = replace(self.snapshot, upstream_remote="origin", upstream_ref="refs/heads/release")
        self.repo.push_context.return_value = PushContext(head, (github, mirror), "origin", "refs/heads/release")

        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo("firmware-demo")
            self.wait_for(lambda: "origin · GitHub" in self.window.remote_target.text(), "current push target")
        self.assertEqual(self.window.upstream_badge.text(), "上游 · origin/release")

        menu = self.window.remote_target_menu
        button = self.window.remote_target
        menu.popup(button.mapToGlobal(QPoint(0, button.height())))
        try:
            self.assertTrue(menu.isVisible())
            targets = {item.text(): item for item in menu.actions() if item.isCheckable()}
            self.assertEqual(set(targets), {"origin · GitHub", "mirror · Gitee"})
            self.assertTrue(targets["origin · GitHub"].isChecked())
            targets["mirror · Gitee"].trigger()
        finally:
            menu.hide()
        self.assertIn("mirror · Gitee", self.window.remote_target.text())
        self.assertIn("gitee.com", self.window.remote_target.toolTip())
        self.assertEqual(self.window.recent_projects.remote_for(self.repo.root), "mirror")
        self.assertEqual(self.window.upstream_badge.text(), "上游 · origin/release")
        self.repo.push_branch.assert_not_called()

        def inspect(dialog):
            self.assertEqual(dialog.remote.currentData(), mirror)
            self.assertEqual(dialog.branch.text(), "main")
            self.assertEqual(dialog.endpoints.text(), mirror.push_urls[0])
            self.assertFalse(dialog.set_upstream.isChecked())
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, "exec", new=inspect):
            self.window.push_button.click()
            self.wait_for(lambda: self.window.notice.text() == "已取消推送", "push confirmation")
        self.repo.push_branch.assert_not_called()

    def test_push_dialog_selects_gitee_and_shows_activity_and_result(self):
        latest = commit("b", "PWM driver")
        head = self.show_state("main", (latest,))
        github = Remote("github", ("https://github.com/example/board.git",))
        gitee = Remote("gitee", ("git@gitee.com:example/board.git",))
        self.repo.push_context.return_value = PushContext(head, (github, gitee), "github", "refs/heads/main")
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo("firmware-demo")
            self.wait_for(lambda: self.window.data is not None, "open repository")

        release = Event()
        self.addCleanup(release.set)

        def push(_):
            release.wait(4)
            return GitResult(0, "*\trefs/heads/main:refs/heads/main\t[new branch]\n", "")

        self.repo.push_branch.side_effect = push

        def confirm(dialog):
            self.assertEqual(dialog.remote.currentText(), "github · GitHub")
            dialog.remote.setCurrentIndex(1)
            self.assertIn("gitee.com", dialog.endpoints.text())
            self.assertFalse(dialog.set_upstream.isChecked())
            dialog.confirm_button.click()
            return dialog.result()

        with patch.object(QDialog, "exec", new=confirm):
            QTest.mouseClick(self.window.push_button, Qt.MouseButton.LeftButton)
            self.wait_for(lambda: self.window.push_button.text().startswith("正在推送"), "start push")
        self.assertTrue(self.window.activity_bar.isVisible())
        self.assertIn("gitee/main", self.window.remote_feedback.text())
        release.set()
        self.wait_for(lambda: self.window.remote_feedback.text().startswith("推送成功"), "push result")
        self.repo.push_branch.assert_called_once_with(PushRequest(head, gitee, "main", False))
        self.assertTrue(self.window.details_button.isEnabled())
        self.assertFalse(self.window.activity_bar.isVisible())
        self.assertEqual(self.window.recent_projects.remote_for(self.repo.root), "gitee")

    def test_pull_dialog_prefers_upstream_fetch_url_and_refreshes_head(self):
        head = self.show_state("main", (commit("a", "base"),))
        github = Remote("github", ("git@github.com:example/board.git",), ("https://github.com/example/board.git",))
        gitee = Remote("gitee", ("git@gitee.com:example/push.git",), ("https://gitee.com/example/fetch.git",))
        self.repo.pull_context.return_value = PullContext(head, (github, gitee), "gitee", "refs/heads/firmware")
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo("firmware-demo")
            self.wait_for(lambda: self.window.data is not None, "open repository")
        self.window.recent_projects.remember_remote(self.repo.root, "github")

        release = Event()
        self.addCleanup(release.set)

        def pull(_):
            release.wait(4)
            self.show_state("main", (commit("b", "remote update"),))
            return GitResult(0, "Fast-forward", "")

        self.repo.pull_branch.side_effect = pull

        def confirm(dialog):
            self.assertEqual(dialog.remote.currentData(), gitee)
            self.assertEqual(dialog.branch.text(), "firmware")
            self.assertEqual(dialog.endpoints.text(), gitee.fetch_urls[0])
            self.assertFalse(dialog.allow_merge.isChecked())
            dialog.confirm_button.click()
            return dialog.result()

        with patch.object(QDialog, "exec", new=confirm):
            QTest.mouseClick(self.window.pull_button, Qt.MouseButton.LeftButton)
            self.wait_for(lambda: self.window.pull_button.text().startswith("正在拉取"), "start pull")
        self.assertTrue(self.window.activity_bar.isVisible())
        release.set()
        self.wait_for(lambda: self.window.head_badge.text().endswith("bbbbbbbb"), "refresh pulled HEAD")
        self.repo.pull_branch.assert_called_once_with(PullRequest(head, gitee, "firmware"))
        self.assertIn("拉取成功", self.window.remote_feedback.text())
        self.assertTrue(self.window.details_button.isEnabled())

    def test_sidebar_animates_and_shows_project_files_and_remote_endpoints(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-files-")
        self.addCleanup(temporary.cleanup)
        root = self.repo.root = Path(temporary.name)
        (root / ".git").mkdir()
        (root / "src").mkdir()
        (root / "src" / "driver.c").write_text("int port = 7;\n", encoding="utf-8")
        self.show_state("main", (commit("a", "base"),))
        self.repo.remotes.return_value = (
            Remote("origin", ("git@example.test:push",), ("https://example.test/fetch",)),
        )
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(root)
            self.wait_for(lambda: self.window.data is not None, "open repository")

        QTest.mouseClick(self.window.nav.button(2), Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.page_title.text(), "资源管理器")
        self.assertTrue(self.window.tabs.tabBar().isVisible())
        tree = self.window.project_files.tree
        model = tree.model()
        self.wait_for(lambda: model.rowCount(tree.rootIndex()) > 0, "load project contents")
        self.assertEqual(model.rowCount(tree.rootIndex()), 1)
        source = model.index(0, 0, tree.rootIndex())
        self.assertEqual(source.data(), "src")
        tree.expand(source)
        self.wait_for(lambda: model.rowCount(source) == 1, "expand a nested directory")
        driver = model.index(0, 0, source)
        self.assertEqual(driver.data(), "driver.c")
        tree.setCurrentIndex(driver)
        self.assertEqual(self.window.project_files.preview.toPlainText(), "int port = 7;\n")
        def colored():
            ranges = self.window.project_files.preview.document().firstBlock().layout().formats()
            return len({item.format.foreground().color().name() for item in ranges}) >= 2
        self.wait_for(colored, "color keywords and numbers in the source preview")

        self.assertEqual(self.window.tabs.tabText(2), "driver.c")
        self.assertTrue(self.window.project_files.preview.isReadOnly())
        self.assertGreater(self.window.project_files.preview.viewportMargins().left(), 0)
        header = root / "src" / "driver.h"
        header.write_text("int port;\n", encoding="utf-8")
        self.wait_for(lambda: model.rowCount(source) == 2, "show an externally created file")
        header.unlink()
        self.wait_for(lambda: model.rowCount(source) == 1, "remove a deleted file")
        self.window.content_splitter.setSizes([330, 700])
        width = self.window.content_splitter.sizes()[0]
        QTest.keyClick(self.window, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        self.wait_for(lambda: self.window.sidebar.isHidden(), "hide sidebar with Ctrl+B")
        self.assertEqual(self.window.tabs.currentIndex(), 2)
        QTest.mouseClick(self.window.nav.button(2), Qt.MouseButton.LeftButton)
        self.assertFalse(self.window.sidebar.isHidden())
        self.assertEqual(self.window.content_splitter.sizes()[0], width)
        self.assertEqual(tree.currentIndex(), driver)

        tab_bar = self.window.tabs.tabBar()
        QTest.mouseClick(tab_bar, Qt.MouseButton.LeftButton, pos=tab_bar.tabRect(3).center())
        self.assertEqual(self.window.page_title.text(), "远程仓库")
        self.assertEqual(self.window.sidebar_pages.currentIndex(), 3)
        self.wait_for(lambda: self.window.remote_table.topLevelItemCount() == 1, "load project remotes")
        entry = self.window.remote_table.topLevelItem(0)
        self.assertEqual(entry.text(1), "https://example.test/fetch")
        self.assertEqual(entry.text(2), "git@example.test:push")

        QTest.mouseClick(self.window.nav.button(4), Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.tabs.currentIndex(), 4)
        self.app.processEvents()
        background = self.window.tabs.currentWidget().viewport().grab().toImage()
        self.assertLess(background.pixelColor(12, background.height() - 12).lightness(), 100)

        QTest.mouseClick(self.window.nav.button(2), Qt.MouseButton.LeftButton)
        closer = tab_bar.tabButton(2, tab_bar.ButtonPosition.RightSide)
        self.assertIsNotNone(closer)
        QTest.mouseClick(closer, Qt.MouseButton.LeftButton)
        self.assertFalse(self.window.tabs.isTabVisible(2))
        self.assertFalse(tree.currentIndex().isValid())
        self.assertEqual(self.window.project_files.preview.toPlainText(), "")
        QTest.mouseClick(self.window.nav.button(2), Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.tabs.tabText(2), "文件预览")
        tree.setCurrentIndex(driver)
        self.assertEqual(self.window.tabs.tabText(2), "driver.c")
        self.assertEqual(self.window.project_files.preview.toPlainText(), "int port = 7;\n")

    def test_open_folder_offers_init_only_for_user_selected_directory(self):
        folder = "firmware-demo"
        self.snapshot = Snapshot(WorkState(Head("main", None), ()), (), (), (), 200, False)
        with (
            patch.object(Repository, "open", side_effect=NotRepository("尚未初始化")),
            patch.object(Repository, "initialize", return_value=self.repo) as initialize,
            patch.object(self.window, "_confirm", return_value=True) as confirm,
        ):
            self.window.open_repo(folder, automatic=True)
            self.wait_for(lambda: not self.window._busy, "handle unavailable recent project")
            initialize.assert_not_called()
            confirm.assert_not_called()
            with patch.object(QFileDialog, "getExistingDirectory", return_value=folder):
                QTest.mouseClick(self.window.open_button, Qt.MouseButton.LeftButton)
                self.wait_for(lambda: self.window.repo is self.repo and self.window.data is not None,
                              "initialize selected directory")
            confirm.assert_called_once()
            initialize.assert_called_once_with(folder)
        self.assertIn("等待第一次提交", self.window.head_badge.text())


    def test_recent_project_opens_after_restart_and_keeps_its_remote(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-preferences-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        older, recent = root / "alpha" / "board", root / "beta" / "board"
        settings_path = str(root / "preferences.ini")
        saved = RecentProjects(QSettings(settings_path, QSettings.Format.IniFormat))
        saved.remember(older)
        saved.remember_remote(older, "github")
        saved.remember(recent)
        saved.remember_remote(recent, "gitee")

        self.close_window()
        self.window = Workbench(QSettings(settings_path, QSettings.Format.IniFormat), auto_update=False)
        self.window.show()
        self.repo.root = recent
        head = self.show_state("main", (commit("b", "test"),))
        other_repo = Mock(spec=Repository)
        other_repo.root = older
        other_repo.snapshot.return_value = self.snapshot
        github = Remote("github", ("https://github.com/example/board.git",))
        gitee = Remote("gitee", ("git@gitee.com:example/board.git",))
        self.repo.push_context.return_value = PushContext(head, (github, gitee), "github", "refs/heads/main")
        other_repo.push_context.return_value = PushContext(head, (github, gitee), "gitee", "refs/heads/main")

        repositories = {recent: self.repo, older: other_repo}
        selected = []

        def dismiss(dialog):
            selected.append(dialog.remote.currentData().name)
            return QDialog.DialogCode.Rejected

        with patch.object(Repository, "open", side_effect=lambda path: repositories[Path(path)]), patch.object(
            QDialog, "exec", new=dismiss,
        ):
            QTimer.singleShot(0, self.window.open_last_project)
            self.wait_for(lambda: self.window.repo is self.repo and self.window.data is not None,
                          "reopen latest project")
            self.assertEqual(self.window.project_picker.currentData(), str(recent))
            self.assertIn(str(recent.parent), self.window.project_picker.currentText())
            self.window.push_button.click()
            self.wait_for(lambda: selected == ["gitee"], "select the recent project's saved remote")

            index = self.window.project_picker.findData(str(older))
            self.window.project_picker.activated.emit(index)
            self.wait_for(lambda: self.window.repo is other_repo and self.window.data is not None,
                          "switch from recent projects")
            self.window.push_button.click()
            self.wait_for(lambda: selected == ["gitee", "github"], "select the other project's saved remote")

        reopened = RecentProjects(QSettings(settings_path, QSettings.Format.IniFormat))
        self.assertEqual([entry.path for entry in reopened.entries], [older, recent])
        self.assertEqual(reopened.remote_for(recent), "gitee")
        self.assertEqual(reopened.remote_for(older), "github")

        self.window.nav.button(4).click()
        self.assertTrue(self.window.auto_open.isChecked())
        self.window.auto_open.click()
        self.close_window()
        self.window = Workbench(QSettings(settings_path, QSettings.Format.IniFormat), auto_update=False)
        self.assertFalse(self.window.auto_open.isChecked())
        with patch.object(self.window, "open_repo") as open_repo:
            self.window.open_last_project()
            open_repo.assert_not_called()

    def test_saved_collaborators_are_reused_by_another_project_and_keep_local_overrides(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-collaborators-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        settings_path = str(root / "preferences.ini")
        profile = Collaborators(
            frozenset({"me@example.test"}),
            (Agent("zcode", "ZCode", email_set("old-agent@example.test"), "[ZCode]"),),
            {"a" * 40: "mine"},
        )
        saved = RecentProjects(QSettings(settings_path, QSettings.Format.IniFormat))
        saved.remember(root / "alpha")
        self.assertTrue(saved.remember_collaborators(root / "alpha", profile))

        beta = saved.collaborators_for(root / "beta")
        self.assertEqual(beta.mine, profile.mine)
        self.assertEqual(beta.agents, profile.agents)
        self.assertEqual(beta.overrides, {})
        updated = replace(
            profile,
            mine=frozenset({"me@example.test", "alias@example.test"}),
            agents=(replace(profile.agents[0], emails=email_set("agent@example.test"), marker="[ZCode v2]"),),
            overrides={"b" * 40: "agent:zcode"},
        )
        self.assertTrue(saved.remember_collaborators(root / "beta", updated))

        alpha = saved.collaborators_for(root / "alpha")
        self.assertEqual(alpha.mine, updated.mine)
        self.assertEqual(alpha.agents, updated.agents)
        self.assertEqual(alpha.overrides, profile.overrides)
        reopened = RecentProjects(QSettings(settings_path, QSettings.Format.IniFormat))
        self.assertEqual(reopened.collaborators_for(root / "alpha"), alpha)
        self.assertEqual(reopened.collaborators_for(root / "beta"), updated)
        self.assertEqual(reopened.collaborators_for(root / "gamma").mine, updated.mine)
        self.assertEqual(reopened.author_email_choices(),
                         (["alias@example.test", "me@example.test"],
                          ["agent@example.test", "old-agent@example.test"]))

    def test_legacy_per_project_profiles_migrate_to_the_most_recent_project(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-collaborators-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        settings_path = str(root / "preferences.ini")
        settings = QSettings(settings_path, QSettings.Format.IniFormat)
        saved = RecentProjects(settings)
        older, recent = root / "older-board", root / "recent-board"
        legacy = Collaborators(
            frozenset({"me@example.test"}),
            (Agent("zcode", "ZCode", email_set("agent@example.test"), "[old]"),),
            {"a" * 40: "mine"},
        )
        current = replace(legacy, agents=(replace(legacy.agents[0], marker="[recent]"),),
                          overrides={"b" * 40: "agent:zcode"})
        saved.remember(older)
        saved.remember_collaborators(older, legacy)
        settings.remove("collaborators/profile")
        saved.remember(recent)
        saved.remember_collaborators(recent, current)
        settings.remove("collaborators/profile")
        settings.sync()

        reopened = RecentProjects(QSettings(settings_path, QSettings.Format.IniFormat))
        shared = reopened.collaborators_for(root / "new-board")
        self.assertEqual((shared.mine, shared.agents), (current.mine, current.agents))
        self.assertEqual(shared.overrides, {})
        self.assertEqual(reopened.collaborators_for(older).overrides, legacy.overrides)
        self.assertEqual(reopened.collaborators_for(recent).overrides, current.overrides)
        self.assertTrue(QSettings(settings_path, QSettings.Format.IniFormat).value(
            "collaborators/profile", "", type=str))

    def test_collaborator_dialog_uses_shared_profile_and_keeps_project_overrides(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-collaborators-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        settings_path = str(root / "preferences.ini")
        saved = RecentProjects(QSettings(settings_path, QSettings.Format.IniFormat))
        defaults = Collaborators.decode("").agents
        original = Collaborators(
            frozenset({"me@example.test", "lab@example.test"}),
            (replace(defaults[0], emails=email_set("agent@example.test"), marker="[old project]"),
             *defaults[1:]),
            {"a" * 40: "mine"},
        )
        latest = replace(original, agents=(replace(original.agents[0], marker="[other project]"),
                                          *original.agents[1:]), overrides={"b" * 40: "mine"})
        saved.remember(root / "old-board")
        saved.remember_collaborators(root / "old-board", original)
        saved.remember(root / "another-board")
        saved.remember_collaborators(root / "another-board", latest)

        self.close_window()
        self.window = Workbench(QSettings(settings_path, QSettings.Format.IniFormat), auto_update=False)
        self.window.show()
        self.repo.root = root / "new-board"
        self.show_state("main", (commit("b", "new project"),))
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(self.repo.root)
            self.wait_for(lambda: self.window.data is not None, "open a new project")

        def choose_emails(dialog):
            form = dialog.findChild(QFormLayout)
            field_role = QFormLayout.ItemRole.FieldRole
            mine_row = form.itemAt(0, field_role).layout()
            mine, my_picker = (mine_row.itemAt(i).widget() for i in range(2))
            row = dialog.findChild(QWidget, "agentRows").layout().itemAt(0).widget().layout()
            name, emails, marker, agent_picker = (row.itemAt(i).widget() for i in range(4))
            self.assertEqual([action.text() for action in my_picker.menu().actions()],
                             ["lab@example.test", "me@example.test"])
            self.assertEqual([action.text() for action in agent_picker.menu().actions()], ["agent@example.test"])
            self.assertEqual(mine.text(), "lab@example.test, me@example.test")
            self.assertEqual(name.text(), "ChatGPT")
            self.assertEqual((emails.text(), marker.text()), ("agent@example.test", "[other project]"))
            my_picker.menu().actions()[1].trigger()
            self.assertEqual(mine.text(), "me@example.test")
            mine.setText(mine.text() + ", alias@example.test")
            agent_picker.menu().actions()[0].trigger()
            self.assertEqual(emails.text(), "agent@example.test")
            marker.setText("[new project]")
            rows = dialog.findChild(QWidget, "agentRows").layout()
            rows.itemAt(2).widget().layout().itemAt(4).widget().click()
            next(button for button in dialog.findChildren(QPushButton) if button.text() == "添加 Agent…").click()
            new_row = rows.itemAt(rows.count() - 1).widget().layout()
            new_row.itemAt(0).widget().setText("chatgpt")
            save = next(button for button in dialog.findChildren(QPushButton) if button.text() == "保存")
            save.click()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
            self.assertTrue(any("已存在" in label.text() for label in dialog.findChildren(QLabel)))
            new_row.itemAt(0).widget().setText("Firmware Bot")
            new_row.itemAt(1).widget().setText("bot@example.test")
            new_row.itemAt(2).widget().setText("[Firmware Bot]")
            save.click()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
            return QDialog.DialogCode.Accepted

        for index in (1, 5):
            self.window.nav.button(index).click()
            self.assertFalse(self.window.collaborator_button.isVisible())
            self.assertFalse(any(button.isVisible() and "协作者设置" in button.text()
                                 for button in self.window.findChildren(QPushButton)))
        self.window.nav.button(4).click()
        categories = self.window.sidebar_pages.currentWidget()
        self.assertIsInstance(categories, QListWidget)
        category = categories.findItems("协作者", Qt.MatchFlag.MatchExactly)[0]
        categories.setCurrentItem(category)
        self.assertTrue(self.window.collaborator_button.isVisible())
        with patch.object(QDialog, "exec", new=choose_emails):
            self.window.collaborator_button.click()
        reopened = RecentProjects(QSettings(settings_path, QSettings.Format.IniFormat))
        profile = reopened.collaborators_for(self.repo.root)
        self.assertEqual(profile.mine, frozenset({"me@example.test", "alias@example.test"}))
        self.assertEqual([agent.id for agent in profile.agents], ["chatgpt", "deepseek", "zcode", "firmware-bot"])
        first = profile.agents[0]
        self.assertEqual((first.name, first.emails, first.marker),
                         ("ChatGPT", frozenset({"agent@example.test"}), "[new project]"))
        self.assertEqual([agent.emails for agent in profile.agents[1:3]], [frozenset()] * 2)
        self.assertEqual(profile.agents[-1].marker, "[Firmware Bot]")
        old_profile = reopened.collaborators_for(root / "old-board")
        self.assertEqual((old_profile.mine, old_profile.agents), (profile.mine, profile.agents))
        self.assertEqual(old_profile.overrides, {"a" * 40: "mine"})
        other_profile = reopened.collaborators_for(root / "another-board")
        self.assertEqual((other_profile.mine, other_profile.agents), (profile.mine, profile.agents))
        self.assertEqual(other_profile.overrides, {"b" * 40: "mine"})
        self.assertIn("alias@example.test", reopened.author_email_choices()[0])

    def test_collaborator_dialog_allows_shared_official_email(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-collaborators-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        settings_path = str(root / "preferences.ini")
        saved = RecentProjects(QSettings(settings_path, QSettings.Format.IniFormat))
        shared = Collaborators(
            frozenset({"me@example.test"}),
            (Agent("chatgpt", "ChatGPT", email_set("shared@example.test"), "[ChatGPT]"),
             Agent("trae", "Trae", email_set("shared@example.test"), "[Trae]")),
        )
        saved.remember(root / "project")
        self.assertTrue(saved.remember_collaborators(root / "project", shared))
        self.close_window()
        self.window = Workbench(QSettings(settings_path, QSettings.Format.IniFormat), auto_update=False)
        self.window.show()
        self.repo.root = root / "project"
        self.show_state("main", (commit("a", "base"),))
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(self.repo.root)
            self.wait_for(lambda: self.window.data is not None, "open project")

        def save_shared(dialog):
            save = next(button for button in dialog.findChildren(QPushButton) if button.text() == "保存")
            save.click()
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
            return QDialog.DialogCode.Accepted

        with patch.object(QDialog, "exec", new=save_shared):
            self.window._configure_collaborators()
        profile = self.window.collaborators
        self.assertEqual([agent.primary_email for agent in profile.agents],
                         ["shared@example.test", "shared@example.test"])
        legacy = replace(commit("b", "legacy", commit("a", "base")), email="shared@example.test")
        self.assertEqual(profile.role(legacy), "unknown")

    def test_settings_checks_for_updates_and_reports_the_result(self):
        window = self.window
        window.nav.button(4).click()
        categories = window.sidebar_pages.currentWidget()
        category = categories.findItems("关于", Qt.MatchFlag.MatchExactly)[0]
        categories.setCurrentItem(category)
        self.assertTrue(window.update_button.isVisible())
        self.assertTrue(window.update_page_button.isHidden())

        info = UpdateInfo("0.5.0", "0.6.0", True, "https://example.test/releases/v0.6.0")
        with patch("git_workbench.ui.check_for_updates", return_value=info) as checker:
            window.update_button.click()
            self.wait_for(lambda: window.update_status.text().startswith("发现新版本"), "update result")
        checker.assert_called_once_with()
        self.assertIn("0.6.0", window.update_status.text())
        self.assertFalse(window.update_page_button.isHidden())

        with patch("git_workbench.ui.check_for_updates", side_effect=UpdateCheckError("无法连接更新服务器。")):
            window.update_button.click()
            self.wait_for(lambda: window.update_status.text() == "无法连接更新服务器。", "update error")
        self.assertTrue(window.update_page_button.isHidden())

        latest = UpdateInfo("0.5.0", "0.5.0", False, "")
        with patch("git_workbench.ui.check_for_updates", return_value=latest):
            window.update_button.click()
            self.wait_for(lambda: window.update_status.text().startswith("当前已是最新版本"), "up to date")
        self.assertTrue(window.update_page_button.isHidden())

    def test_update_check_frequency_controls_automatic_checks(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-update-")
        self.addCleanup(temporary.cleanup)
        settings_path = Path(temporary.name) / "preferences.ini"
        settings = QSettings(str(settings_path), QSettings.Format.IniFormat)
        self.close_window()
        self.window = Workbench(settings, auto_update=False)
        self.window.show()
        self.addCleanup(lambda: self.window.update_timer.stop())
        self.addCleanup(lambda: self.window._update_start_timer.stop())

        self.assertEqual(settings.value("app/updateCheckFrequency", "daily", type=str), "daily")
        self.assertEqual(self.window.update_frequency.currentIndex(), 0)
        self.window.nav.button(4).click()
        categories = self.window.sidebar_pages.currentWidget()
        categories.setCurrentItem(categories.findItems("关于", Qt.MatchFlag.MatchExactly)[0])

        info = UpdateInfo("0.5.0", "0.6.0", True, "https://example.test/releases/v0.6.0")
        with patch("git_workbench.ui.check_for_updates", return_value=info) as checker:
            self.window._auto_check_updates()
            self.wait_for(lambda: checker.call_count == 1, "start automatic check")
            self.wait_for(lambda: "0.6.0" in self.window.notice.text(), "automatic update notice")
            self.assertIn("0.6.0", self.window.update_status.text())
            self.window._auto_check_updates()
            self.app.processEvents()
            checker.assert_called_once_with()
            saved = float(settings.value("app/updateLastCheck", 0.0) or 0.0)
            self.assertGreater(saved, 0.0)

        self.window.update_frequency.setCurrentIndex(2)
        self.assertEqual(settings.value("app/updateCheckFrequency", "", type=str), "monthly")
        self.window.update_frequency.setCurrentIndex(3)
        self.assertEqual(settings.value("app/updateCheckFrequency", "", type=str), "never")
        settings.setValue("app/updateLastCheck", "0")
        with patch("git_workbench.ui.check_for_updates", return_value=info) as checker:
            self.window._auto_check_updates()
            self.app.processEvents()
            checker.assert_not_called()
            latest = UpdateInfo("0.5.0", "0.5.0", False, "")
            with patch("git_workbench.ui.check_for_updates", return_value=latest):
                self.window.update_button.click()
                self.wait_for(lambda: self.window.update_status.text().startswith("当前已是最新版本"),
                              "manual update check when automatic is never")

    def test_remote_name_dropdown_shows_saved_address_and_allows_new_name(self):
        github = Remote("github", ("https://github.com/example/board.git",))
        gitee = Remote("gitee", ("git@gitee.com:example/board.git",))
        dialog = RemoteDialog(self.window, (github, gitee), "gitee")
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.selected_remote(), gitee)
        self.assertIn("推送地址\ngit@gitee.com:example/board.git", dialog.addresses.text())
        self.assertEqual(dialog.confirm_button.text(), "设为默认推送")

        dialog.name.setCurrentIndex(dialog.name.findText("origin"))
        self.assertIsNone(dialog.selected_remote())
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.name.setEditText("release")
        dialog.address.setText("https://github.com/example/release.git")
        self.assertEqual(dialog.confirm_button.text(), "添加远程")
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_conflict_external_editor_button_and_open_choices(self):
        conflict = FileChange("driver.c", "U", "U", conflicted=True)
        history = (commit("a", "base"),)
        head = Head("main", history[0].oid)
        self.preview = ""
        self.snapshot = Snapshot(
            WorkState(head, (conflict,), "合并", "b" * 40), (Branch("main", head.oid),), (), history, 200, False,
        )
        temporary = tempfile.TemporaryDirectory(prefix="workbench-external-")
        self.addCleanup(temporary.cleanup)
        self.repo.root = Path(temporary.name)
        (self.repo.root / "driver.c").write_text("conflict markers\n", encoding="utf-8")
        with patch.object(Repository, "open", return_value=self.repo):
            self.window.open_repo(self.repo.root)
            self.wait_for(lambda: self.window.files.topLevelItemCount() == 1, "open conflict repository")
        self.assertTrue(self.window.external_button.isVisible())
        self.assertTrue(self.window.external_button.isEnabled())

        editors = (EditorChoice("vscode", "VS Code", "C:/Editor/Code.exe"),)
        seen = []

        class FakeAction:
            def __init__(self, label):
                self._label = label
                self.triggered = Mock()

            def text(self):
                return self._label

            def setToolTip(self, _text):
                pass

        class FakeMenu:
            def __init__(self, _parent=None):
                self._actions = []

            def addAction(self, label):
                action = FakeAction(label)
                self._actions.append(action)
                return action

            def addSeparator(self):
                return None

            def exec(self, *_args):
                seen.extend(action.text() for action in self._actions)
                return None

        with patch("git_workbench.ui.detect_editors", return_value=editors), \
                patch("git_workbench.ui.QMenu", FakeMenu):
            self.window._show_external_editor_menu()
        self.assertIn("VS Code 打开", seen)
        self.assertIn("系统默认程序", seen)
        self.assertTrue(any("自定义命令" in label for label in seen))

        launched = []

        def record_launch(*args, **kwargs):
            launched.append((args, kwargs))

        with patch("git_workbench.ui.launch_external_editor", side_effect=record_launch):
            self.window._launch_external_editor("vscode", conflict, editors)
        self.assertEqual(launched[0][0][0], "vscode")
        self.assertEqual(launched[0][0][1], self.repo.root / "driver.c")
        self.assertEqual(launched[0][1]["editors"], editors)
        self.assertIn("VS Code", self.window.notice.text())
