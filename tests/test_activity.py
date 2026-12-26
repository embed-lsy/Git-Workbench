import json
import os
import subprocess
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

from git_workbench.collaboration import Agent, Collaborators, activity_report, email_set, week_bounds
from git_workbench.gitrepo import Commit, CommitActivity, CommitFile, Repository


class GitActivityTests(unittest.TestCase):
    def test_reachable_commits_and_file_lists_in_a_real_repository(self):
        with tempfile.TemporaryDirectory(prefix="workbench-activity-test-") as temporary:
            base = Path(temporary)
            root = base / "firmware"
            root.mkdir()
            config = base / "gitconfig"
            config.touch()
            with patch.dict(os.environ, {"GIT_CONFIG_COUNT": "0", "GIT_CONFIG_NOSYSTEM": "1",
                                         "GIT_CONFIG_GLOBAL": str(config)}):
                repo = Repository.initialize(root)
                source = [b"feature done\n"]

                def commit(branch, revision, author, message, *, parent="", changes=b""):
                    text = message.encode("utf-8")
                    source.append(
                        f"commit refs/heads/{branch}\nmark :{revision}\nauthor {author} 1730000000 +0000\n"
                        f"committer {author} 1730000000 +0000\ndata {len(text)}\n".encode("utf-8")
                        + text + b"\n" + parent.encode("ascii") + changes
                    )

                mine = "Me <me@example.test>"
                agent = "Agent <shared@example.test>"
                commit("main", 1, mine, "基线", changes=b"M 100644 inline src/old.c\ndata 10\nint port;\n")
                commit("main", 2, mine, "重命名", parent="from :1\n", changes=b"R src/old.c src/new.c\n")
                commit("feature", 3, agent, "调试\n\n[Agent]", parent="from :1\n",
                       changes=b"M 100644 inline docs/check.txt\ndata 3\nok\n")
                commit("main", 4, mine, "合并", parent="from :2\nmerge :3\n",
                       changes=b"M 100644 inline docs/check.txt\ndata 3\nok\n")
                commit("main", 5, mine, "空提交", parent="from :4\n")
                source.append(b"done\n")
                result = subprocess.run(["git", "-C", str(root), "fast-import", "--quiet"], input=b"".join(source),
                                        capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8"))

                history = {entry.subject: entry for entry in repo._history(None, 40)}
                self.assertEqual(history["调试"].email, "shared@example.test")
                self.assertIn("[Agent]", history["调试"].message)
                self.assertEqual(repo.commit_files(history["重命名"]), (CommitFile("src/new.c", "R", "src/old.c"),))
                self.assertEqual(repo.commit_files(history["合并"]), (CommitFile("docs/check.txt", "A"),))
                self.assertEqual(repo.commit_files(history["空提交"]), ())
                self.assertIn("src/new.c", repo.commit_diff(history["重命名"], ("src/old.c", "src/new.c")))

                rows = repo.commit_activity((history["空提交"].oid, history["调试"].oid), "2024-10-27", "2024-10-27")
                self.assertEqual(len(rows), 5)
                self.assertEqual({row.commit.subject: row.files for row in rows}, {
                    "基线": ("src/old.c",), "重命名": ("src/new.c", "src/old.c"),
                    "调试": ("docs/check.txt",), "合并": (), "空提交": (),
                })
                profile = Collaborators(email_set("me@example.test, shared@example.test"),
                                        (Agent("agent", "Agent", email_set("shared@example.test"), "[Agent]"),))
                report = activity_report(rows, profile, "2024-10-27", "2024-10-27")
                self.assertEqual(report.roles, ("mine", "agent:agent", "other", "unknown"))
                self.assertEqual(report.totals["mine"], 3)
                self.assertEqual(report.totals["agent:agent"], 1)
                self.assertEqual(len(report.merges), 1)
                self.assertEqual(len(dict(report.modules)["src"]["mine"]), 2)
                self.assertEqual(repo.commit_activity((history["空提交"].oid,), "2024-10-28", "2024-10-28"), ())

    def test_activity_report_keeps_week_bounds_inside_the_selected_range(self):
        monday = Commit("a" * 40, (), "Me", "2026-12-07", "", "周一开始", "me@example.test", "周一开始")
        sunday = replace(monday, oid="b" * 40, date="2026-12-13", subject="周日结束", message="周日结束")
        profile = Collaborators(email_set("me@example.test"))
        report = activity_report(
            (CommitActivity(monday, ("src/a.c",)), CommitActivity(sunday, ("src/b.c",))),
            profile, "2026-12-08", "2026-12-15",
        )
        self.assertEqual((report.start, report.end), ("2026-12-08", "2026-12-15"))
        self.assertEqual(week_bounds("2026-12-07"), (date(2026, 12, 7), date(2026, 12, 13)))
        self.assertEqual(week_bounds("2026-12-07", report.start, report.end),
                         (date(2026, 12, 8), date(2026, 12, 13)))
        self.assertEqual(week_bounds("2026-12-14", report.start, report.end),
                         (date(2026, 12, 14), date(2026, 12, 15)))

    def test_shared_identity_marker_and_local_override(self):
        email = "shared@example.test"
        value = Commit("a" * 40, (), "Shared", "2024-10-27", "", "整理代码", email, "整理代码")
        base = Collaborators(email_set(email), (Agent("agent", "Agent", email_set(email.upper()), "[Agent]"),))
        self.assertEqual(base.role(value), "unknown")
        override = Collaborators(base.mine, base.agents, {value.oid: "mine"})
        self.assertEqual(Collaborators.decode(override.encode()).role(value), "mine")

    def test_fresh_profile_seeds_default_agents_and_saved_empty_list_is_kept(self):
        fresh = Collaborators.decode("")
        self.assertEqual([agent.id for agent in fresh.agents], ["chatgpt", "deepseek", "trae", "zcode"])
        self.assertEqual([agent.name for agent in fresh.agents], ["ChatGPT", "DeepSeek", "Trae", "ZCode"])
        empty = Collaborators.decode(json.dumps({"mine": [], "agents": [], "overrides": {}}))
        self.assertEqual(empty.agents, ())

    def test_legacy_profile_becomes_one_named_agent(self):
        legacy = json.dumps({"mine": ["me@example.test"], "agent": ["agent@example.test"],
                             "marker": "[Agent]", "overrides": {"a" * 40: "agent", "b" * 40: "mine"}})
        profile = Collaborators.decode(legacy)
        self.assertEqual(tuple(agent.name for agent in profile.agents),
                         ("Agent", "ChatGPT", "DeepSeek", "Trae", "ZCode"))
        agent = profile.agents[0]
        self.assertEqual((agent.id, agent.name, agent.emails, agent.marker),
                         ("agent", "Agent", frozenset({"agent@example.test"}), "[Agent]"))
        self.assertEqual(profile.overrides, {"a" * 40: "agent:agent", "b" * 40: "mine"})
        self.assertEqual(Collaborators.decode(profile.encode()), profile)

    def test_named_agents_match_email_marker_and_survive_removed_agent(self):
        value = Commit("a" * 40, (), "Bot", "2026-01-01", "", "do work", "zcode@example.test")
        profile = Collaborators(
            email_set("me@example.test"),
            (Agent("zcode", "ZCode", email_set("zcode@example.test"), "[ZCode]"),
             Agent("gpt", "ChatGPT", email_set("gpt@example.test"), "[ChatGPT]")),
        )
        self.assertEqual(profile.role(value), "agent:zcode")
        self.assertEqual(profile.role_name("agent:zcode"), "ZCode")
        self.assertEqual(profile.role_color("mine"), "#63adff")
        self.assertEqual(profile.role_color("agent:zcode"), "#c29bf2")
        self.assertEqual(profile.role_color("agent:gpt"), "#4dd4ba")
        marked = replace(value, message="do work\n\n[ChatGPT]", email="me@example.test")
        self.assertEqual(profile.role(marked), "agent:gpt")
        stale = replace(profile, overrides={value.oid: "agent:gone"})
        self.assertEqual(stale.role(value), "agent:zcode")
        shared = replace(profile, agents=(profile.agents[0], replace(profile.agents[1], emails=profile.agents[0].emails)))
        self.assertEqual(shared.role(value), "unknown")
        ambiguous = replace(value, message="Review [ZCode] and [ChatGPT]")
        self.assertEqual(shared.role(ambiguous), "unknown")
        self.assertEqual(shared.role(replace(ambiguous, message=ambiguous.message + "\n\n[ChatGPT]")), "agent:gpt")

    def test_assisted_by_resolves_display_name_model_and_aliases(self):
        profile = Collaborators(
            email_set("me@example.test"),
            (Agent("claude", "Claude Code", email_set("claude@example.test"), name_aliases=("Claude",)),
             Agent("codex", "Codex", email_set("codex@example.test"))),
        )
        base = Commit("a" * 40, (), "Me", "2026-01-01", "", "work", "me@example.test")
        self.assertEqual(profile.role(replace(base, message="work\n\nAssisted-by: Claude Code:claude-sonnet-4-6")),
                         "agent:claude")
        self.assertEqual(profile.role(replace(base, message="work\n\nAssisted-by: claude")), "agent:claude")
        self.assertEqual(profile.role(replace(base, message="work\n\nAssisted-by: Missing:model")), "unknown")
        both = replace(base, message="work\n\nAgent: claude\n\nAssisted-by: Codex")
        self.assertEqual(profile.role(both), "agent:codex")
        shared = replace(base, message="work\n\nAssisted-by: Claude Code:claude-sonnet-4-6\nAssisted-by: Codex:gpt-5")
        self.assertEqual(profile.roles(shared), ("agent:claude", "agent:codex"))
        self.assertEqual(profile.role(shared), "agent:claude")
        self.assertEqual(profile.roles(replace(base, message="work\n\nAssisted-by: Codex\nAssisted-by: Codex:gpt-5")),
                         ("agent:codex",))

    def test_name_aliases_roundtrip_and_ambiguous_alias(self):
        agent = Agent("claude", "Claude Code", name_aliases=("Claude", "claude code"))
        self.assertEqual(agent.name_aliases, frozenset({"Claude"}))
        profile = Collaborators(frozenset(), (agent,))
        self.assertEqual(Collaborators.decode(profile.encode()).agents, (agent,))
        ambiguous = Collaborators(
            frozenset(),
            (Agent("a", "Alpha", name_aliases=("Shared",)), Agent("b", "Beta", name_aliases=("Shared",))),
        )
        commit = Commit("b" * 40, (), "Me", "2026-01-01", "", "work", "me@example.test", "work\n\nAssisted-by: Shared")
        self.assertEqual(ambiguous.roles(commit), ("unknown",))

    def test_multi_agent_counts_each_role_once_and_marks_shared_and_unmarked(self):
        day = "2026-12-07"
        profile = Collaborators(
            email_set("me@example.test"),
            (Agent("claude", "Claude", email_set("claude@example.test")),
             Agent("codex", "Codex", email_set("codex@example.test"))),
        )
        shared = Commit("a" * 40, (), "Me", day, "", "pair", "me@example.test",
                        "pair\n\nAssisted-by: Claude:claude-sonnet-4-6\nAssisted-by: Codex:gpt-5")
        mine = Commit("b" * 40, (), "Me", day, "", "own", "me@example.test", "own")
        legacy = Commit("c" * 40, (), "Bot", day, "", "legacy", "claude@example.test", "legacy")
        unresolved = Commit("d" * 40, (), "Bot", day, "", "ghost", "nobody@example.test", "ghost\n\nAssisted-by: Ghost")
        data = tuple(CommitActivity(commit, ("src/a.c",)) for commit in (shared, mine, legacy, unresolved))
        report = activity_report(data, profile, "2026-12-07", "2026-12-13")
        self.assertEqual(report.totals["agent:claude"], 2)
        self.assertEqual(report.totals["agent:codex"], 1)
        self.assertEqual(report.totals["mine"], 1)
        self.assertEqual(report.totals["unknown"], 1)
        self.assertEqual(report.shared_commits, 1)
        entries = {entry.activity.commit.subject: entry for entry in report.ordinary}
        self.assertEqual(entries["pair"].roles, ("agent:claude", "agent:codex"))
        self.assertTrue(entries["pair"].shared)
        self.assertFalse(entries["pair"].unmarked)
        self.assertFalse(entries["own"].unmarked)
        self.assertTrue(entries["legacy"].unmarked)
        self.assertTrue(entries["ghost"].unmarked)
        self.assertEqual(report.unmarked, 2)
        week_groups = dict(report.weeks)["2026-12-07"]
        self.assertEqual(len(week_groups["agent:claude"]), 2)
        self.assertEqual(len(week_groups["agent:codex"]), 1)
        module_groups = dict(report.modules)["src"]
        self.assertEqual(len(module_groups["agent:claude"]), 2)
        self.assertEqual(len(module_groups["agent:codex"]), 1)
        # A local override confirms attribution and clears the unmarked flag.
        confirmed = Collaborators(profile.mine, profile.agents, {legacy.oid: "agent:codex"})
        self.assertFalse(confirmed.is_unmarked(legacy))
        self.assertEqual(confirmed.roles(legacy), ("agent:codex",))
