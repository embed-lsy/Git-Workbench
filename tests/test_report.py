import json
import tempfile
import unittest
from pathlib import Path

from git_workbench.collaboration import Agent, Collaborators, activity_report, email_set
from git_workbench.gitrepo import Commit, CommitActivity
from git_workbench.report import audit_payload, overrides_payload, parse_overrides, render_markdown, write_report


class AuditReportTests(unittest.TestCase):
    def setUp(self):
        profile = Collaborators(
            email_set("me@example.test"),
            (Agent("claude", "Claude Code", email_set("claude@example.test")),
             Agent("codex", "Codex", email_set("codex@example.test"))),
        )
        shared = Commit("a" * 40, (), "Me", "2026-12-07", "", "一起改", "me@example.test",
                        "一起改\n\nAssisted-by: Claude Code:claude-sonnet-4-6\nAssisted-by: Codex:gpt-5")
        own = Commit("b" * 40, (), "Me", "2026-12-08", "", "自己改", "me@example.test", "自己改")
        unknown = Commit("c" * 40, (), "Someone", "2026-12-09", "", "来路不明", "other@example.test", "来路不明")
        merge = Commit("d" * 40, ("e" * 40, "f" * 40), "Me", "2026-12-09", "", "合并", "me@example.test", "合并")
        entries = (
            CommitActivity(shared, ("src/a.c",)),
            CommitActivity(own, ("README.md",)),
            CommitActivity(unknown, ("src/b.c",)),
            CommitActivity(merge, ()),
        )
        self.report = activity_report(entries, profile, "2026-12-07", "2026-12-13")
        self.profile = profile

    def test_payload_carries_caliber_scope_roles_and_unmarked_list(self):
        payload = audit_payload(self.report, self.profile, {"days": 7, "branch": "全部本地分支"},
                                generated_at="2026-12-26T12:00:00+08:00")
        self.assertEqual(payload["caliberVersion"], 1)
        self.assertEqual(payload["generatedAt"], "2026-12-26T12:00:00+08:00")
        self.assertEqual(payload["scope"], {"start": "2026-12-07", "end": "2026-12-13",
                                            "days": 7, "branch": "全部本地分支"})
        self.assertEqual(payload["totals"]["agent:claude"], 1)
        self.assertEqual(payload["totals"]["agent:codex"], 1)
        self.assertEqual(payload["totals"]["mine"], 1)
        self.assertEqual(payload["totals"]["other"], 1)
        self.assertEqual(payload["totals"]["unknown"], 0)
        self.assertEqual(payload["sharedCommits"], 1)
        self.assertEqual(payload["merges"], 1)
        self.assertEqual(payload["unmarked"]["count"], 1)
        self.assertEqual(payload["unmarked"]["total"], 3)
        self.assertEqual(payload["unmarked"]["ratio"], 0.3333)
        self.assertEqual([item["subject"] for item in payload["unmarked"]["commits"]], ["来路不明"])
        shared = next(item for item in payload["commits"] if item["subject"] == "一起改")
        self.assertEqual(shared["roles"], ["Claude Code", "Codex"])
        self.assertTrue(shared["coauthored"])
        self.assertEqual(shared["modules"], ["src"])

    def test_markdown_and_files_share_the_same_payload(self):
        payload = audit_payload(self.report, self.profile, {"branch": "全部本地分支"},
                                generated_at="2026-12-26T12:00:00+08:00")
        markdown = render_markdown(payload)
        self.assertIn("# Git 工作台审计报告", markdown)
        self.assertIn("口径版本：1", markdown)
        self.assertIn("| Claude Code | 1 |", markdown)
        self.assertIn("共同提交（1）", markdown)
        self.assertIn("来路不明", markdown)
        self.assertIn("未标记提交（1 / 3，33%）", markdown)
        with tempfile.TemporaryDirectory(prefix="workbench-report-test-") as temporary:
            json_path, markdown_path = write_report(payload, temporary)
            self.assertEqual(json.loads(json_path.read_text(encoding="utf-8")), payload)
            self.assertEqual(markdown_path.read_text(encoding="utf-8"), markdown)
            self.assertEqual(Path(temporary).joinpath(json_path.name).exists(), True)

    def test_overrides_payload_roundtrip_and_validation(self):
        payload = overrides_payload({"b" * 40: "agent:codex", "a" * 40: "mine"})
        self.assertEqual(list(payload["overrides"]), ["a" * 40, "b" * 40])
        roles = ("mine", "agent:codex", "other", "unknown")
        self.assertEqual(parse_overrides(json.dumps(payload), roles), {"a" * 40: "mine", "b" * 40: "agent:codex"})
        with self.assertRaisesRegex(ValueError, "JSON"):
            parse_overrides("not json", roles)
        with self.assertRaisesRegex(ValueError, "overrides"):
            parse_overrides(json.dumps({"schemaVersion": 1}), roles)
        with self.assertRaisesRegex(ValueError, "提交 ID"):
            parse_overrides(json.dumps({"overrides": {"short": "mine"}}), roles)
        with self.assertRaisesRegex(ValueError, "未知归类"):
            parse_overrides(json.dumps({"overrides": {"a" * 40: "agent:missing"}}), roles)


if __name__ == "__main__":
    unittest.main()
