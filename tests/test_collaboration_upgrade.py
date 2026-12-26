from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from git_workbench.claims import ClaimStore
from git_workbench.cli import main as cli_main
from git_workbench.collaboration import (
    Agent, AgentTrailerConflict, Collaborators, append_assisted_by, email_set,
)
from git_workbench.committing import clear_committed_claims, commit_context
from git_workbench.gitrepo import Commit, GitFailure, Repository
from git_workbench.worktrees import (
    assign_worktree, cleanup_worktree, create_worktree, metadata_for, task_snapshots,
)


def git(cwd: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, encoding="utf-8", errors="replace",
    )
    return completed.stdout.strip()


class IdentityTests(unittest.TestCase):
    def test_structured_trailer_precedes_legacy_marker_and_email(self):
        profile = Collaborators(
            email_set("me@example.test"),
            (Agent("codex", "Codex", email_set("codex@example.test"), "[Codex]"),
             Agent("claude", "Claude", email_set("claude@example.test"), "[Claude]")),
        )
        commit = Commit("a" * 40, (), "Codex", "2026-01-01", "", "work", "codex@example.test",
                        "work\n\n[Claude]\n\nAgent: codex")
        self.assertEqual(profile.role(commit), "agent:codex")
        self.assertEqual(profile.role(replace(commit, message="work\n\nAgent: missing")), "unknown")
        self.assertEqual(profile.role(replace(commit, message="work\n\nAgent: codex\nAgent: claude")), "unknown")
        self.assertEqual(profile.role(replace(commit, message="work\n\n[Claude]", email="codex@example.test")),
                         "agent:claude")

    def test_one_official_email_keeps_legacy_aliases(self):
        legacy = Collaborators(
            email_set("me@example.test"),
            (Agent("codex", "Codex", email_set("old@example.test, new@example.test"), "[Codex]"),),
        ).encode()
        decoded = Collaborators.decode(legacy)
        self.assertTrue(decoded.agents[0].needs_email_choice)
        chosen = decoded.agents[0].with_primary_email("new@example.test")
        self.assertEqual(chosen.primary_email, "new@example.test")
        self.assertEqual(chosen.aliases, frozenset({"old@example.test"}))
        self.assertEqual(Collaborators.decode(replace(decoded, agents=(chosen,)).encode()).agents[0], chosen)

    def test_append_assisted_by_rejects_conflicts(self):
        self.assertEqual(append_assisted_by("work", "Codex"), "work\n\nAssisted-by: Codex")
        self.assertEqual(append_assisted_by("work", "Codex", "gpt-5"), "work\n\nAssisted-by: Codex:gpt-5")
        self.assertEqual(append_assisted_by("work\n\nAssisted-by: Codex", "Codex", "gpt-5"),
                         "work\n\nAssisted-by: Codex")
        self.assertEqual(append_assisted_by("work\n\nAgent: codex", "Codex", legacy_id="codex"),
                         "work\n\nAgent: codex")
        with self.assertRaises(AgentTrailerConflict):
            append_assisted_by("work\n\nAssisted-by: Claude", "Codex")
        with self.assertRaises(AgentTrailerConflict):
            append_assisted_by("work\n\nAgent: claude", "Codex")
        with self.assertRaises(ValueError):
            append_assisted_by("work", "Bad:Name")
        with self.assertRaises(ValueError):
            append_assisted_by("work", "Codex", "bad\nmodel")


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="workbench-upgrade-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "project"
        self.root.mkdir()
        config = Path(self.temporary.name) / "empty-gitconfig"
        config.touch()
        environment = patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": str(config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_COUNT": "0",
        })
        environment.start()
        self.addCleanup(environment.stop)
        git(self.root, "init", "-b", "main")
        git(self.root, "config", "user.name", "Project User")
        git(self.root, "config", "user.email", "user@example.test")
        (self.root / "README.md").write_text("base\n", encoding="utf-8")
        git(self.root, "add", "README.md")
        git(self.root, "commit", "-m", "base")
        self.repo = Repository.open(self.root)
        self.profile = Collaborators(
            email_set("user@example.test"),
            (Agent("codex", "Codex", email_set("codex@example.test"), "[Codex]"),
             Agent("claude", "Claude", email_set("claude@example.test"), "[Claude]")),
        )

    def test_worktree_create_wrapper_commit_assign_and_cleanup(self):
        path = create_worktree(self.repo, self.profile, "codex", "motor")
        self.assertEqual(path.parent, self.root.parent)
        self.assertIn("codex", path.name)
        self.assertEqual(git(path, "config", "--local", "user.name"), "Project User")
        self.assertEqual(git(path, "config", "--local", "user.email"), "user@example.test")
        metadata = metadata_for(self.repo, path)
        self.assertEqual((metadata.agent_id, metadata.module), ("codex", "motor"))
        (path / "motor.c").write_text("void run(void) {}\n", encoding="utf-8")
        git(path, "add", "motor.c")
        previous = os.getcwd()
        try:
            os.chdir(path)
            self.assertEqual(cli_main(["collaborators", "--current", "--json"], profile_loader=lambda: self.profile), 0)
            self.assertEqual(cli_main(["commit", "-m", "add motor", "--model", "gpt-5"],
                                      profile_loader=lambda: self.profile), 0)
        finally:
            os.chdir(previous)
        message = git(path, "log", "-1", "--format=%B")
        self.assertIn("Assisted-by: Codex:gpt-5", message)
        self.assertEqual(git(path, "log", "-1", "--format=%an <%ae>|%cn <%ce>"),
                         "Project User <user@example.test>|Project User <user@example.test>")
        snapshots = task_snapshots(self.repo, self.profile)
        linked = next(item for item in snapshots if not item.is_main)
        self.assertEqual((linked.agent_id, linked.ahead, linked.clean), ("codex", 1, True))
        with self.assertRaises(GitFailure):
            assign_worktree(self.repo, self.profile, path, "claude", "motor")
        with self.assertRaises(GitFailure):
            cleanup_worktree(self.repo, path)
        git(self.root, "merge", "--no-ff", metadata.branch, "-m", "merge motor")
        cleanup_worktree(self.repo, path)
        self.assertFalse(path.exists())

    def test_claim_invalidation_mixed_refusal_and_commit_cleanup(self):
        git(self.root, "switch", "-c", "task/user")
        (self.root / "a.c").write_text("one\n", encoding="utf-8")
        (self.root / "b.c").write_text("two\n", encoding="utf-8")
        git(self.root, "add", "a.c", "b.c")
        store = ClaimStore(self.repo, self.profile)
        store.claim("codex", ["a.c"])
        with self.assertRaises(GitFailure):
            store.claim("claude", ["a.c"])
        changes = self.repo.state().changes
        self.assertEqual(commit_context(self.repo, self.profile, changes).error[:7], "选中的文件混有")
        (self.root / "a.c").write_text("changed\n", encoding="utf-8")
        active, invalidated = store.validate_current()
        self.assertEqual(active, ())
        self.assertTrue(any("内容或状态已变化" in item for item in invalidated))
        store.claim("codex", ["a.c"])
        only_a = tuple(item for item in self.repo.state().changes if item.path == "a.c")
        context = commit_context(self.repo, self.profile, only_a)
        self.assertEqual(context.agent.id, "codex")
        message = append_assisted_by("change a", context.agent.name)
        git(self.root, "commit", "--only", "a.c", "-m", message)
        clear_committed_claims(self.repo, self.profile, only_a)
        remaining = store.pending_summary()
        self.assertEqual(remaining, ())

    def test_delete_and_rename_claims_validate(self):
        git(self.root, "switch", "-c", "task/rename")
        (self.root / "old.txt").write_text("old\n", encoding="utf-8")
        git(self.root, "add", "old.txt")
        git(self.root, "commit", "-m", "add old")
        git(self.root, "mv", "old.txt", "new.txt")
        store = ClaimStore(self.repo, self.profile)
        store.claim("codex", ["old.txt", "new.txt"])
        active, invalidated = store.validate_current()
        self.assertEqual({item.path for item in active}, {"old.txt", "new.txt"})
        self.assertEqual(invalidated, ())

    def test_overlapping_changes_are_reported_without_blocking(self):
        path = create_worktree(self.repo, self.profile, "codex", "motor")
        (path / "README.md").write_text("agent\n", encoding="utf-8")
        (self.root / "README.md").write_text("user\n", encoding="utf-8")
        snapshots = task_snapshots(self.repo, self.profile)
        self.assertTrue(all(item.conflict for item in snapshots))
        self.assertTrue(all("README.md" in item.conflict_paths for item in snapshots))

    def test_cli_commit_in_main_worktree_keeps_human_author(self):
        git(self.root, "switch", "-c", "task/main-cli")
        (self.root / "a.c").write_text("one\n", encoding="utf-8")
        git(self.root, "add", "a.c")
        store = ClaimStore(self.repo, self.profile)
        store.claim("codex", ["a.c"])
        previous = os.getcwd()
        try:
            os.chdir(self.root)
            self.assertEqual(cli_main(["commit", "-m", "change a"], profile_loader=lambda: self.profile), 0)
        finally:
            os.chdir(previous)
        self.assertEqual(git(self.root, "log", "-1", "--format=%B"), "change a\n\nAssisted-by: Codex")
        self.assertEqual(git(self.root, "log", "-1", "--format=%an <%ae>"), "Project User <user@example.test>")
        self.assertEqual(store.pending_summary(), ())

    def test_cli_report_exports_json_and_markdown(self):
        git(self.root, "switch", "-c", "task/report")
        (self.root / "a.c").write_text("one\n", encoding="utf-8")
        git(self.root, "add", "a.c")
        git(self.root, "commit", "-m", append_assisted_by("add a", "Codex", "gpt-5"))
        output = Path(self.temporary.name) / "reports"
        previous = os.getcwd()
        try:
            os.chdir(self.root)
            self.assertEqual(cli_main(["report", "--days", "30", "--output", str(output)],
                                      profile_loader=lambda: self.profile), 0)
        finally:
            os.chdir(previous)
        files = sorted(output.iterdir())
        self.assertEqual([path.suffix for path in files], [".json", ".md"])
        payload = json.loads(next(path for path in files if path.suffix == ".json").read_text(encoding="utf-8"))
        self.assertEqual(payload["totals"]["mine"], 1)
        self.assertEqual(payload["totals"]["agent:codex"], 1)
        self.assertEqual(payload["unmarked"]["count"], 0)
        markdown = next(path for path in files if path.suffix == ".md").read_text(encoding="utf-8")
        self.assertIn("| Codex | 1 |", markdown)


if __name__ == "__main__":
    unittest.main()
