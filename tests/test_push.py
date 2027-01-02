import unittest
from pathlib import Path
from unittest.mock import patch

from git_workbench.gitrepo import GitFailure, GitResult, Head, PushRequest, Remote, Repository, WorkState


class PushTests(unittest.TestCase):
    def setUp(self):
        self.repo = Repository(Path("."), Path(".git"))
        self.head = Head("feature/driver", "a" * 40)
        self.gh = Remote("github", ("https://github.com/example/workbench.git",))
        self.gt = Remote("gitee", ("git@gitee.com:example/workbench.git",))

    def test_lists_effective_push_urls_and_uses_existing_upstream(self):
        git_output = (
            "github\thttps://github.com/example/source.git (fetch)\n"
            "github\thttps://github.com/example/workbench.git (push)\n"
            "gitee\tgit@gitee.com:example/workbench.git (push)\n"
        )
        with patch.object(self.repo, "_git", side_effect=[
            GitResult(0, git_output, ""), GitResult(0, "github\0refs/heads/driver\0gitee\n", ""),
        ]):
            context = self.repo.push_context(self.head)
        self.assertEqual(context.remotes, (
            Remote(self.gh.name, self.gh.push_urls, ("https://github.com/example/source.git",)), self.gt,
        ))
        self.assertEqual(context.upstream_ref, "refs/heads/driver")
        self.assertEqual(context.preferred_remote, "gitee")
        self.assertEqual(self.gh.title, "github · GitHub")
        self.assertEqual(self.gt.title, "gitee · Gitee")

    def test_push_targets_one_branch_with_explicit_tracking_choice(self):
        def fake_git(*args, **_kwargs):
            if args and args[0] == "rev-parse":
                return GitResult(0, self.head.oid + "\n", "")
            return GitResult(0, "", "")

        with patch.object(self.repo, "remotes", return_value=(self.gh, self.gt)), patch.object(
            self.repo, "state", return_value=WorkState(self.head, ()),
        ), patch.object(self.repo, "_git", side_effect=fake_git) as command:
            self.repo.push_branch(PushRequest(self.head, self.gt, self.head.branch, False))
            args = command.call_args.args
            self.assertIn("--no-force", args)
            self.assertIn("--no-mirror", args)
            self.assertIn("--no-follow-tags", args)
            self.assertNotIn("--set-upstream", args)
            self.assertEqual(args[-2:], ("gitee", f"{self.head.oid}:refs/heads/{self.head.branch}"))

            self.repo.push_branch(PushRequest(self.head, self.gh, self.head.branch, True))
            args = command.call_args.args
            self.assertIn("--set-upstream", args)
            self.assertEqual(args[-2:], ("github", "refs/heads/feature/driver:refs/heads/feature/driver"))

    def test_push_uses_selected_source_branch(self):
        calls = []
        def fake_git(*args, **_kwargs):
            calls.append(args)
            if args and args[0] == "rev-parse":
                return GitResult(0, self.head.oid + "\n", "")
            return GitResult(0, "", "")

        with patch.object(self.repo, "remotes", return_value=(self.gh,)), patch.object(
            self.repo, "state", return_value=WorkState(self.head, ()),
        ), patch.object(self.repo, "_git", side_effect=fake_git):
            self.repo.push_branch(PushRequest(self.head, self.gh, "main", True, "release"))
        push_args = next(args for args in calls if args and args[0] == "push")
        self.assertIn("refs/heads/release:refs/heads/main", push_args)

    def test_blocks_changed_destination_and_sanitizes_rejection_details(self):
        with patch.object(self.repo, "remotes", return_value=(self.gh,)), patch.object(self.repo, "_git") as command:
            with self.assertRaisesRegex(GitFailure, "地址已变化"):
                self.repo.push_branch(PushRequest(self.head, self.gt, self.head.branch, False))
            command.assert_not_called()

        endpoint = "https://synthetic-user:example-secret@github.com/example/test.git?token=unshared"
        remote = Remote("origin", (endpoint,))
        self.assertEqual(remote.display_urls, ("https://github.com/example/test.git",))
        error = GitFailure("Git 操作失败", f"To {endpoint}\n! [rejected] (non-fast-forward)")
        def fail_push(*args, **_kwargs):
            if args and args[0] == "rev-parse":
                return GitResult(0, self.head.oid + "\n", "")
            raise error

        with patch.object(self.repo, "remotes", return_value=(remote,)), patch.object(
            self.repo, "state", return_value=WorkState(self.head, ()),
        ), patch.object(self.repo, "_git", side_effect=fail_push):
            with self.assertRaisesRegex(GitFailure, "有新提交") as failure:
                self.repo.push_branch(PushRequest(self.head, remote, self.head.branch, False))
        self.assertIn("non-fast-forward", failure.exception.details)
        self.assertNotIn("example-secret", failure.exception.details)
        self.assertNotIn("token=", failure.exception.details)
