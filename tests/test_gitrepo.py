import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from git_workbench.gitrepo import CommitAuthor, GitFailure, Repository, _git_executable, _run


class GitLaunchTests(unittest.TestCase):
    def test_bundled_git_uses_the_installed_system_config_and_keeps_explicit_overrides(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            installed = root / "Git for Windows"
            system_git = installed / "mingw64" / "bin" / "git.exe"
            system_config = installed / "etc" / "gitconfig"
            bundled = root / "_internal" / "git-runtime"
            entry = bundled / "cmd" / "git.exe"
            program = bundled / "ucrt64" / "bin" / "git.exe"
            for file in (system_git, system_config, entry, program):
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
            env = {"PATH": str(installed / "cmd")}
            with (
                patch("sys.platform", "win32"),
                patch("sys._MEIPASS", str(bundled.parent), create=True),
                patch("shutil.which", return_value=str(installed / "cmd" / "git.exe")),
            ):
                self.assertEqual(_git_executable(env), str(program))
                self.assertEqual(env["GIT_CONFIG_SYSTEM"], str(system_config))
                self.assertEqual(env["PATH"].split(os.pathsep)[:4], [
                    str(program.parent), str(bundled / "usr" / "bin"),
                    str(system_git.parent), str(installed / "usr" / "bin"),
                ])
                env["GIT_CONFIG_SYSTEM"] = "custom-config"
                self.assertEqual(_git_executable(env), str(program))
                self.assertEqual(env["GIT_CONFIG_SYSTEM"], "custom-config")

                chosen = root / "Separate Git" / "ucrt64" / "bin" / "git.exe"
                chosen.parent.mkdir(parents=True)
                chosen.touch()
                preference = bundled.parent.parent / "git-runtime-path.txt"
                preference.write_text(str(chosen), encoding="utf-8")
                self.assertEqual(_git_executable({"PATH": env["PATH"]}), str(chosen))
                preference.write_text(str(chosen.with_name("missing") / "git.exe"), encoding="utf-8")
                self.assertEqual(_git_executable({"PATH": env["PATH"]}), str(program))

    def test_windows_git_forwards_commands_directly_and_keeps_its_helpers(self):
        with tempfile.TemporaryDirectory() as folder:
            installation = Path(folder) / "Git for Windows"
            executable = installation / "mingw64" / "bin" / "git.exe"
            executable.parent.mkdir(parents=True)
            executable.touch()
            helper_dir = installation / "usr" / "bin"
            helper_dir.mkdir(parents=True)
            inherited = os.environ.get("PATH", "")

            for entry in (installation / "cmd" / "git.exe", installation / "bin" / "git.exe", executable):
                with self.subTest(entry=entry), patch("sys.platform", "win32"), patch("shutil.which", return_value=str(entry)):
                    with patch("git_workbench.gitrepo.subprocess.run", return_value=subprocess.CompletedProcess([], 0, b"", b"")) as launch:
                        _run(installation, "rev-parse", "--show-toplevel")
                    self.assertEqual(launch.call_args.args[0][0], str(executable))
                    child_path = launch.call_args.kwargs["env"]["PATH"].split(os.pathsep)
                    self.assertEqual(child_path[:2], [str(executable.parent), str(helper_dir)])
                    for folder_on_path in filter(None, inherited.split(os.pathsep)):
                        self.assertIn(folder_on_path, child_path)
            self.assertEqual(os.environ.get("PATH", ""), inherited)

    def test_standalone_windows_git_keeps_its_entry_and_path(self):
        with tempfile.TemporaryDirectory() as folder:
            executable = Path(folder) / "bin" / "git.exe"
            inherited = os.environ.get("PATH")
            with patch("sys.platform", "win32"), patch("shutil.which", return_value=str(executable)):
                with patch("git_workbench.gitrepo.subprocess.run", return_value=subprocess.CompletedProcess([], 0, b"", b"")) as launch:
                    _run(executable.parent, "rev-parse", "--show-toplevel")
            self.assertEqual(launch.call_args.args[0][0], str(executable))
            self.assertEqual(launch.call_args.kwargs["env"].get("PATH"), inherited)


class RepositoryFixture:
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="git-workbench-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "测试 repository"
        self.root.mkdir()
        config = Path(temp.name) / "empty-gitconfig"
        config.touch()
        environment = patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": str(config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_COUNT": "0",
            "LC_ALL": "C",
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.git("init", "-b", "main")
        self.repo = Repository.open(self.root)
        self.repo.save_identity("Workbench Test", "workbench@example.test")
        self.git("config", "core.autocrlf", "false")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root), *args], check=True,
            capture_output=True, encoding="utf-8", errors="replace",
        ).stdout.strip()

    def write(self, path, content):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content + "\n", encoding="utf-8", newline="\n")

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD")

    def head(self):
        return self.repo.state().head

    def branch(self, name):
        return next(branch for branch in self.repo.snapshot(None, 20).branches if branch.name == name)

    def historical(self, oid):
        return next(commit for commit in self.repo.snapshot(None, 20).history if commit.oid == oid)


class RepositoryTests(RepositoryFixture, unittest.TestCase):
    def test_snapshot_updates_push_and_upstream_configuration_with_the_same_history(self):
        self.write("driver.c", "int driver;")
        revision = self.commit("Initial driver")
        self.git("remote", "add", "github", "https://github.com/example/board.git")
        self.git("remote", "add", "gitee", "https://gitee.com/example/board.git")
        self.git("update-ref", "refs/remotes/github/main", revision)
        self.git("branch", "--set-upstream-to=github/main")
        self.git("config", "branch.main.pushRemote", "gitee")
        first = self.repo.snapshot(None, 20)
        self.assertEqual((first.upstream_remote, first.upstream_ref), ("github", "refs/heads/main"))
        self.assertEqual(first.preferred_remote, "gitee")

        self.git("config", "branch.main.pushRemote", "github")
        refreshed = self.repo.snapshot(first, 20)
        self.assertIs(refreshed.history, first.history)
        self.assertEqual(refreshed.preferred_remote, "github")
        self.assertEqual((refreshed.upstream_remote, refreshed.upstream_ref), ("github", "refs/heads/main"))

    def test_first_commit_only_includes_checked_untracked_path(self):
        chosen = "板级 [A].c"
        self.write(chosen, "int port = 7;")
        self.write("keep.c", "int keep;")
        self.git("add", "keep.c")
        initial = self.repo.snapshot(None, 20)
        self.assertEqual(initial.work.head.branch, "main")
        self.assertIsNone(initial.work.head.oid)
        self.assertEqual(initial.history, ())
        change = next(change for change in initial.work.changes if change.path == chosen)
        self.assertIn("+int port = 7;", self.repo.file_diff(change))
        self.repo.commit_selected((chosen,), "初次提交", initial.work.head)
        self.assertEqual(self.git("show", f"HEAD:{chosen}"), "int port = 7;")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "keep.c")
        self.assertEqual(self.repo.snapshot(None, 20).history[0].subject, "初次提交")

    def test_commit_uses_current_file_and_keeps_other_index_entries(self):
        self.write("a.txt", "base a")
        self.write("b.txt", "base b")
        self.commit("base")
        self.write("a.txt", "staged a")
        self.write("b.txt", "staged b")
        self.git("add", "-A")
        self.write("a.txt", "current a")
        self.write("b.txt", "current b")
        change = next(change for change in self.repo.state().changes if change.path == "a.txt")
        diff = self.repo.file_diff(change)
        self.assertIn("+staged a", diff)
        self.assertIn("+current a", diff)
        self.repo.commit_selected(("a.txt",), "only a", self.head())
        self.assertEqual(self.git("show", "HEAD:a.txt"), "current a")
        self.assertEqual(self.git("show", "HEAD:b.txt"), "base b")
        self.assertEqual(self.git("show", ":b.txt"), "staged b")

    def test_commit_with_agent_author_records_the_current_committer(self):
        self.write("module.c", "int driver;")
        self.write("later.c", "int later;")
        self.git("add", "later.c")
        author = CommitAuthor("Firmware Agent", "agent@example.test")
        self.repo.commit_selected(("module.c",), "Reviewed module\n\n[Agent]", self.head(), author=author)
        self.assertEqual(self.git("log", "-1", "--format=%an%n%ae%n%cn%n%ce%n%B").splitlines(), [
            "Firmware Agent", "agent@example.test", "Workbench Test", "workbench@example.test",
            "Reviewed module", "", "[Agent]",
        ])
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "later.c")
        self.assertEqual(self.repo.identity(), ("Workbench Test", "workbench@example.test"))

    def test_commit_includes_both_paths_of_staged_rename(self):
        self.write("old.c", "hello")
        self.commit("base")
        self.git("mv", "old.c", "new.c")
        self.assertEqual(self.repo.state().changes[0].original, "old.c")
        self.repo.commit_selected(("new.c",), "rename", self.head())
        self.assertEqual(self.git("ls-tree", "--name-only", "HEAD"), "new.c")

    def test_create_switch_fast_forward_and_safe_delete(self):
        self.write("base.txt", "base")
        self.commit("base")
        self.repo.create_branch("feature/driver", True, self.head())
        self.assertEqual(self.head().branch, "feature/driver")
        self.write("driver.c", "new driver")
        topic = self.commit("driver")
        self.repo.switch_branch(self.branch("main"), self.head())
        branch = self.branch("feature/driver")
        with self.assertRaisesRegex(GitFailure, "尚未合并"):
            self.repo.delete_branch(branch, self.head())
        self.repo.merge_branch(branch, self.head())
        self.assertEqual(self.head().oid, topic)
        self.repo.delete_branch(branch, self.head())
        self.assertEqual([branch.name for branch in self.repo.snapshot(None, 20).branches], ["main"])

    def test_conflict_reports_git_details_and_can_abort_or_finish(self):
        self.write("driver.c", "base")
        self.commit("base")
        self.repo.create_branch("feature/driver", False, self.head())
        self.repo.switch_branch(self.branch("feature/driver"), self.head())
        self.write("driver.c", "their code")
        topic = self.commit("their change")
        self.repo.switch_branch(self.branch("main"), self.head())
        self.write("driver.c", "our code")
        main = self.commit("our change")
        branch = self.branch("feature/driver")
        with self.assertRaisesRegex(GitFailure, "冲突") as failure:
            self.repo.merge_branch(branch, self.head())
        self.assertIn("CONFLICT", failure.exception.details)
        state = self.repo.state()
        self.assertEqual([change.path for change in state.changes if change.conflicted], ["driver.c"])
        with self.assertRaisesRegex(GitFailure, "未解决"):
            self.repo.finish_merge(state)
        self.repo.abort_merge(state)
        self.assertEqual(self.head().oid, main)
        self.assertEqual(self.repo.state().changes, ())
        with self.assertRaisesRegex(GitFailure, "冲突"):
            self.repo.merge_branch(branch, self.head())
        self.write("driver.c", "resolved code")
        self.repo.mark_resolved("driver.c", self.repo.state())
        self.repo.finish_merge(self.repo.state())
        self.assertEqual(self.git("show", "-s", "--format=%P"), f"{main} {topic}")
        self.assertEqual(self.git("show", "HEAD:driver.c"), "resolved code")
        self.assertEqual(self.repo.state().operation, "")

    def test_restore_previews_and_recreates_old_tree_with_new_commit(self):
        self.write("board/config.txt", "stable")
        self.write("legacy.txt", "present in stable release")
        stable = self.commit("stable board")
        (self.root / "legacy.txt").unlink()
        self.write("board/config.txt", "experiment")
        self.write("experiment.txt", "new file")
        current = self.commit("experiment")
        old = self.historical(stable)
        expected = self.head()
        plan = self.repo.plan_restore(old, expected)
        self.assertEqual(dict((path, kind) for kind, path in plan.files), {
            "board/config.txt": "M", "experiment.txt": "D", "legacy.txt": "A",
        })
        self.write("unsaved.txt", "do not overwrite")
        with self.assertRaisesRegex(GitFailure, "未提交"):
            self.repo.restore(plan)
        self.assertEqual(self.head(), expected)
        (self.root / "unsaved.txt").unlink()
        self.repo.restore(plan)
        self.assertEqual(self.git("rev-parse", "HEAD^"), current)
        self.assertEqual(self.git("rev-parse", "HEAD^{tree}"), self.git("rev-parse", f"{stable}^{{tree}}"))
        self.assertEqual(self.repo.state().changes, ())

    def test_restore_keeps_an_ignored_file_that_would_be_overwritten(self):
        self.write("local.ini", "old")
        self.write("firmware/generated", "old file")
        old = self.commit("old")
        (self.root / "local.ini").unlink()
        (self.root / "firmware/generated").unlink()
        self.write(".gitignore", "local.ini\nfirmware/generated/*.cfg")
        current = self.commit("ignore local configuration")
        self.write("local.ini", "keep local configuration")
        self.write("firmware/generated/voltage.cfg", "local calibration")
        plan = self.repo.plan_restore(self.historical(old), self.head())
        with self.assertRaisesRegex(GitFailure, "忽略") as failure:
            self.repo.restore(plan)
        self.assertIn("local.ini", failure.exception.details)
        self.assertIn("firmware/generated/voltage.cfg", failure.exception.details)
        self.assertEqual(self.git("rev-parse", "HEAD"), current)
        self.assertEqual((self.root / "local.ini").read_text(encoding="utf-8").strip(), "keep local configuration")
        self.assertEqual((self.root / "firmware/generated/voltage.cfg").read_text(encoding="utf-8").strip(), "local calibration")

    def test_snapshot_updates_external_branch_file_and_commit(self):
        self.write("driver.c", "base")
        base = self.commit("base")
        initial = self.repo.snapshot(None, 1)
        self.git("switch", "-c", "agent/test")
        self.write("driver.c", "agent edit")
        pending = self.repo.snapshot(initial, 1)
        self.assertEqual(pending.work.head.branch, "agent/test")
        self.assertEqual(pending.work.changes[0].path, "driver.c")
        new = self.commit("agent commit")
        advanced = self.repo.snapshot(pending, 1)
        self.assertEqual(advanced.work.head.oid, new)
        self.assertEqual(advanced.work.changes, ())
        self.assertTrue(advanced.more_history)
        self.assertEqual([commit.oid for commit in self.repo.snapshot(advanced, 2).history], [new, base])


if __name__ == "__main__":
    unittest.main()
