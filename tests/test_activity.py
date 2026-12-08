import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from git_workbench.collaboration import Collaborators, activity_report, email_set
from git_workbench.gitrepo import CommitFile, Repository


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
                                        email_set("shared@example.test"), "[Agent]")
                report = activity_report(rows, profile, "2024-10-27", "2024-10-27")
                self.assertEqual(report.totals["mine"], 3)
                self.assertEqual(report.totals["agent"], 1)
                self.assertEqual(len(report.merges), 1)
                self.assertEqual(len(dict(report.modules)["src"]["mine"]), 2)
                self.assertEqual(repo.commit_activity((history["空提交"].oid,), "2024-10-28", "2024-10-28"), ())

    def test_shared_identity_marker_and_local_override(self):
        from git_workbench.gitrepo import Commit

        email = "shared@example.test"
        value = Commit("a" * 40, (), "Shared", "2024-10-27", "", "整理代码", email, "整理代码")
        base = Collaborators(email_set(email), email_set(email.upper()), "[Agent]")
        self.assertEqual(base.role(value), "unknown")
        override = Collaborators(base.mine, base.agent, base.marker, {value.oid: "mine"})
        self.assertEqual(Collaborators.decode(override.encode()).role(value), "mine")
