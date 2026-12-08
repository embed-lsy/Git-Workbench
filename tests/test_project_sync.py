import unittest

from git_workbench.gitrepo import GitFailure, Head, NotRepository, PullRequest, Repository
from test_gitrepo import RepositoryFixture


class ProjectSetupTests(RepositoryFixture, unittest.TestCase):
    def test_create_empty_project_and_keep_existing_files_on_init(self):
        parent = self.root.parent
        empty = Repository.create(parent, "新项目")
        self.assertEqual(empty.state().head, Head("main", None))
        self.assertEqual(empty.snapshot(None, 20).history, ())
        with self.assertRaisesRegex(GitFailure, "已存在"):
            Repository.create(parent, "新项目")

        existing = parent / "existing"
        existing.mkdir()
        driver = existing / "driver.c"
        driver.write_text("int port;", encoding="utf-8")
        with self.assertRaises(NotRepository):
            Repository.open(existing)
        initialized = Repository.initialize(existing)
        self.assertEqual(initialized.state().head, Head("main", None))
        self.assertEqual([change.path for change in initialized.state().changes], ["driver.c"])
        self.assertEqual(driver.read_text(encoding="utf-8"), "int port;")

    def test_refuses_new_nested_repo_and_does_not_replace_bad_git_metadata(self):
        with self.assertRaisesRegex(GitFailure, "上级仓库"):
            Repository.create(self.root, "nested")
        self.assertFalse((self.root / "nested").exists())
        with self.assertRaisesRegex(GitFailure, "有效的文件夹"):
            Repository.create(self.root.parent, "..")

        existing = self.root.parent / "bad-meta"
        existing.mkdir()
        marker = existing / ".git"
        marker.write_text("invalid gitfile", encoding="utf-8")
        with self.assertRaises(GitFailure) as failure:
            Repository.initialize(existing)
        self.assertNotIsInstance(failure.exception, NotRepository)
        self.assertEqual(marker.read_text(encoding="utf-8"), "invalid gitfile")


class PullTests(RepositoryFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("driver.c", "int port = 7;")
        self.base = self.commit("first commit")
        self.local = Repository.create(self.root.parent, "local clone")
        self.local.add_remote("origin", self.root.as_posix())
        self.local.save_identity("Workbench Test", "workbench@example.test")

    def pull(self, *, allow_merge=False):
        context = self.local.pull_context(self.local.state().head)
        request = PullRequest(context.head, context.remotes[0], "main", allow_merge)
        return self.local.pull_branch(request)

    def test_pull_first_commit_then_fast_forward_using_fetch_endpoint(self):
        self.local._git("remote", "set-url", "--push", "origin", "https://example.test/other.git", write=True)
        self.pull()
        self.assertEqual(self.local.state().head, Head("main", self.base))
        self.local._git("branch", "--set-upstream-to=origin/main", write=True)
        context = self.local.pull_context(self.local.state().head)
        self.assertEqual((context.upstream_remote, context.upstream_ref), ("origin", "refs/heads/main"))

        self.write("driver.c", "int port = 8;")
        latest = self.commit("remote update")
        self.pull()
        self.assertEqual(self.local.state().head.oid, latest)
        self.assertIn("int port = 8;", (self.local.root / "driver.c").read_text(encoding="utf-8"))
        self.assertEqual(self.local._git("rev-parse", "refs/remotes/origin/main").stdout.strip(), latest)
        self.assertIn("Already up to date.", self.pull().stdout)
        self.assertFalse((self.local.git_dir / "FETCH_HEAD").exists())
        self.assertEqual(self.local._git("for-each-ref", "refs/git-workbench").stdout, "")

    def test_diverged_branch_requires_merge_and_reuses_conflict_workflow(self):
        self.pull()
        file = self.local.root / "driver.c"
        file.write_text("int port = 6;\n", encoding="utf-8")
        self.local.commit_selected(("driver.c",), "local edit", self.local.state().head)
        before = self.local.state().head
        self.write("driver.c", "int port = 5;")
        self.commit("remote edit")

        with self.assertRaisesRegex(GitFailure, "已分叉") as blocked:
            self.pull()
        self.assertIn("fast-forward", blocked.exception.details)
        self.assertEqual(self.local.state().head, before)
        self.assertEqual(file.read_text(encoding="utf-8"), "int port = 6;\n")

        with self.assertRaisesRegex(GitFailure, "合并遇到冲突") as conflict:
            self.pull(allow_merge=True)
        self.assertIn("CONFLICT", conflict.exception.details)
        state = self.local.state()
        self.assertTrue(state.merge_heads)
        self.assertTrue(state.changes[0].conflicted)
        self.local.abort_merge(state)
        self.assertEqual(self.local.state().head, before)
        self.assertEqual(self.local._git("for-each-ref", "refs/git-workbench").stdout, "")

    def test_first_pull_protects_ignored_file_that_git_merge_would_overwrite(self):
        (self.local.git_dir / "info" / "exclude").write_text("driver.c\n", encoding="utf-8")
        file = self.local.root / "driver.c"
        file.write_text("local fixture", encoding="utf-8")
        with self.assertRaisesRegex(GitFailure, "覆盖被 Git 忽略") as blocked:
            self.pull()
        self.assertIn("driver.c", blocked.exception.details)
        self.assertEqual(self.local.state().head, Head("main", None))
        self.assertEqual(file.read_text(encoding="utf-8"), "local fixture")
        self.assertEqual(self.local._git("for-each-ref", "refs/git-workbench").stdout, "")
