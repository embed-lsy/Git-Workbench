import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from git_workbench.claims import ClaimStore
from git_workbench.collaboration import Agent, Collaborators
from git_workbench.gitrepo import Repository
from git_workbench.serve import SidecarService, handle_request


class SidecarFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-sidecar-")
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.root = self.workspace / "project"
        self.root.mkdir()
        config = self.workspace / "empty-gitconfig"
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
        self.git("config", "user.name", "Workbench Test")
        self.git("config", "user.email", "workbench@example.test")
        self.git("config", "core.autocrlf", "false")
        (self.root / "driver.c").write_text("base\n", encoding="utf-8", newline="\n")
        self.commit("base")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root), *args], check=True,
            capture_output=True, encoding="utf-8", errors="replace",
        ).stdout.strip()

    def git_at(self, cwd, *args):
        return subprocess.run(
            ["git", "-C", str(cwd), *args], check=True,
            capture_output=True, encoding="utf-8", errors="replace",
        ).stdout.strip()

    def write(self, path, content):
        (self.root / path).write_text(content + "\n", encoding="utf-8", newline="\n")

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD")

    def request(self, service, method, **params):
        return handle_request(service, {"id": 1, "method": method, "params": params})


class SidecarServiceTests(SidecarFixture):
    def test_open_lists_worktrees_and_reports_cross_task_conflicts(self):
        task = self.workspace / "task-driver"
        self.git("worktree", "add", "-b", "feature/driver", str(task))
        (task / "driver.c").write_text("their change\n", encoding="utf-8", newline="\n")
        self.git_at(task, "add", "-A")
        self.git_at(task, "commit", "-m", "their change")
        self.write("driver.c", "our wip")

        service = SidecarService()
        opened = self.request(service, "open", path=str(self.root))
        self.assertTrue(opened["ok"], opened)
        result = opened["result"]
        self.assertEqual(result["schemaVersion"], 3)
        self.assertEqual(result["name"], "project")
        self.assertEqual(len(result["tasks"]), 2)
        main_task = next(item for item in result["tasks"] if item["isMain"])
        linked = next(item for item in result["tasks"] if not item["isMain"])
        self.assertEqual(main_task["branch"], "main")
        self.assertEqual(linked["branch"], "feature/driver")
        self.assertEqual(main_task["changed"], 1)
        self.assertEqual(main_task["conflictPaths"], ["driver.c"])
        self.assertEqual(linked["conflictPaths"], ["driver.c"])
        self.assertEqual(main_task["conflictWith"], ["task-driver"])
        self.assertEqual(linked["conflictWith"], ["主工作区"])
        self.assertTrue(main_task["conflict"])
        self.assertTrue(linked["conflict"])

        refreshed = self.request(service, "tasks")
        self.assertTrue(refreshed["ok"], refreshed)
        self.assertEqual(len(refreshed["result"]["tasks"]), 2)

    def test_tasks_reports_claim_pending_counts(self):
        self.write("driver.c", "wip")
        repo = Repository.open(self.root)
        profile = Collaborators(agents=(Agent("codex", "Codex"),))
        ClaimStore(repo, profile).claim("codex", ["driver.c"])

        service = SidecarService()
        opened = self.request(service, "open", path=str(self.root))
        self.assertTrue(opened["ok"], opened)
        main_task = next(item for item in opened["result"]["tasks"] if item["isMain"])
        self.assertEqual(main_task["pending"], [{"agentId": "codex", "count": 1}])

    def test_requires_open_repository_and_rejects_unknown_methods(self):
        service = SidecarService()
        missing = self.request(service, "tasks")
        self.assertFalse(missing["ok"])
        self.assertIn("尚未打开仓库", missing["error"])
        bad_open = self.request(service, "open", path=str(self.root / "missing"))
        self.assertFalse(bad_open["ok"])
        self.assertTrue(self.request(service, "open", path=str(self.root))["ok"])
        for removed in ("mark_resolved", "finish_merge", "abort_merge", "snapshot"):
            response = self.request(service, removed)
            self.assertFalse(response["ok"])
            self.assertIn("不支持", response["error"])
        bad_request = handle_request(service, {"id": 4, "method": 123})
        self.assertFalse(bad_request["ok"])

    def test_cli_serve_reads_and_writes_json_lines(self):
        project_root = Path(__file__).resolve().parents[1]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(project_root) + os.pathsep + env.get("PYTHONPATH", "")
        payload = "\n".join((
            json.dumps({"id": 1, "method": "hello", "params": {}}),
            json.dumps({"id": 2, "method": "tasks", "params": {}}, ensure_ascii=False),
        )) + "\n"
        completed = subprocess.run(
            [sys.executable, "-m", "git_workbench.cli", "serve", "--repo", str(self.root)],
            input=payload, capture_output=True, encoding="utf-8", env=env,
            cwd=str(project_root), check=True,
        )
        lines = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual(lines[0], {"id": 1, "ok": True, "result": {"schemaVersion": 3}})
        self.assertEqual(lines[1]["result"]["name"], "project")
        self.assertEqual(lines[1]["result"]["tasks"][0]["branch"], "main")

    def profile(self):
        return Collaborators(
            mine=frozenset({"workbench@example.test"}),
            agents=(Agent("codex", "Codex"), Agent("trae", "Trae")),
        )

    def service(self, profile=None):
        return SidecarService(profile_loader=lambda: profile or self.profile())

    def test_history_roles_colors_and_limits(self):
        self.write("driver.c", "codex change")
        self.commit("codex change\n\nAssisted-by: Codex")
        self.write("driver.c", "trae change")
        self.commit("trae change\n\nAssisted-by: Trae")

        service = self.service()
        opened = self.request(service, "open", path=str(self.root))
        self.assertTrue(opened["ok"], opened)
        response = self.request(service, "history", limit=10)
        self.assertTrue(response["ok"], response)
        history = response["result"]
        self.assertEqual(history["schemaVersion"], 3)
        self.assertEqual(history["branch"], "main")
        self.assertFalse(history["detached"])
        commits = history["commits"]
        self.assertEqual([item["subject"] for item in commits], ["trae change", "codex change", "base"])
        self.assertEqual([item["role"] for item in commits], ["agent:trae", "agent:codex", "mine"])
        self.assertEqual([item["roleName"] for item in commits], ["Trae", "Codex", "我的"])
        self.assertEqual([item["color"] for item in commits], ["#4dd4ba", "#c29bf2", "#63adff"])
        self.assertTrue(all(not item["unmarked"] for item in commits))
        self.assertTrue(all(item["lane"] >= 0 for item in commits))
        self.assertTrue(all(isinstance(item["edges"], list) for item in commits))
        self.assertGreaterEqual(history["graphWidth"], 1)
        self.assertEqual(history["legend"], [
            {"role": "agent:trae", "name": "Trae", "color": "#4dd4ba", "count": 1},
            {"role": "agent:codex", "name": "Codex", "color": "#c29bf2", "count": 1},
            {"role": "mine", "name": "我的", "color": "#63adff", "count": 1},
        ])

        limited = self.request(service, "history", limit=2)
        self.assertTrue(limited["ok"], limited)
        self.assertEqual(len(limited["result"]["commits"]), 2)
        self.assertTrue(limited["result"]["more"])
        for bad_limit in (0, -1, True, "10"):
            bad = self.request(service, "history", limit=bad_limit)
            self.assertFalse(bad["ok"], bad)
            self.assertIn("历史条数无效", bad["error"])

    def test_commit_files_and_content_for_root_and_modified(self):
        base = self.git("rev-parse", "HEAD")
        service = self.service()
        self.assertTrue(self.request(service, "open", path=str(self.root))["ok"])

        root_files = self.request(service, "commit_files", oid=base)
        self.assertTrue(root_files["ok"], root_files)
        self.assertEqual(root_files["result"]["parents"], [])
        self.assertEqual(root_files["result"]["files"], [
            {"path": "driver.c", "status": "A", "statusName": "新增", "original": None},
        ])
        root_content = self.request(service, "commit_file_content", oid=base, path="driver.c")
        self.assertTrue(root_content["ok"], root_content)
        content = root_content["result"]
        self.assertEqual(content["parent"], "")
        self.assertEqual(content["status"], "A")
        self.assertFalse(content["before"]["exists"])
        self.assertTrue(content["after"]["exists"])
        self.assertEqual(content["after"]["text"], "base\n")

        self.write("driver.c", "changed")
        changed = self.commit("modify driver")
        files = self.request(service, "commit_files", oid=changed)
        self.assertTrue(files["ok"], files)
        self.assertEqual(files["result"]["parents"], [base])
        self.assertEqual(files["result"]["subject"], "modify driver")
        self.assertEqual(files["result"]["files"], [
            {"path": "driver.c", "status": "M", "statusName": "修改", "original": None},
        ])
        response = self.request(service, "commit_file_content", oid=changed, path="driver.c")
        self.assertTrue(response["ok"], response)
        content = response["result"]
        self.assertEqual(content["parent"], base)
        self.assertEqual(content["status"], "M")
        self.assertEqual(content["statusName"], "修改")
        self.assertEqual(content["original"], None)
        self.assertEqual(content["before"], {"exists": True, "text": "base\n", "binary": False, "tooLarge": False})
        self.assertEqual(content["after"], {"exists": True, "text": "changed\n", "binary": False, "tooLarge": False})

    def test_commit_file_content_for_added_deleted_and_renamed(self):
        service = self.service()
        self.assertTrue(self.request(service, "open", path=str(self.root))["ok"])

        self.write("added.txt", "new file")
        added = self.commit("add file")
        added_content = self.request(service, "commit_file_content", oid=added, path="added.txt")
        self.assertTrue(added_content["ok"], added_content)
        self.assertEqual(added_content["result"]["status"], "A")
        self.assertFalse(added_content["result"]["before"]["exists"])
        self.assertEqual(added_content["result"]["after"]["text"], "new file\n")

        self.git("rm", "driver.c")
        deleted = self.commit("delete file")
        deleted_content = self.request(service, "commit_file_content", oid=deleted, path="driver.c")
        self.assertTrue(deleted_content["ok"], deleted_content)
        self.assertEqual(deleted_content["result"]["status"], "D")
        self.assertEqual(deleted_content["result"]["before"]["text"], "base\n")
        self.assertFalse(deleted_content["result"]["after"]["exists"])

        self.git("mv", "added.txt", "renamed.txt")
        renamed = self.commit("rename file")
        renamed_files = self.request(service, "commit_files", oid=renamed)
        self.assertTrue(renamed_files["ok"], renamed_files)
        self.assertEqual(renamed_files["result"]["files"], [
            {"path": "renamed.txt", "status": "R", "statusName": "重命名", "original": "added.txt"},
        ])
        renamed_content = self.request(service, "commit_file_content", oid=renamed, path="renamed.txt")
        self.assertTrue(renamed_content["ok"], renamed_content)
        content = renamed_content["result"]
        self.assertEqual(content["status"], "R")
        self.assertEqual(content["original"], "added.txt")
        self.assertEqual(content["before"]["text"], "new file\n")
        self.assertEqual(content["after"]["text"], "new file\n")

    def test_commit_file_content_marks_binary_and_large_files(self):
        (self.root / "binary.dat").write_bytes(b"\x00\x01\x02\x03")
        binary = self.commit("binary file")
        (self.root / "large.txt").write_text("x" * 1_500_010, encoding="utf-8", newline="\n")
        large = self.commit("large file")

        service = self.service()
        self.assertTrue(self.request(service, "open", path=str(self.root))["ok"])
        binary_response = self.request(service, "commit_file_content", oid=binary, path="binary.dat")
        self.assertTrue(binary_response["ok"], binary_response)
        self.assertTrue(binary_response["result"]["after"]["binary"])
        self.assertEqual(binary_response["result"]["after"]["text"], "")
        large_response = self.request(service, "commit_file_content", oid=large, path="large.txt")
        self.assertTrue(large_response["ok"], large_response)
        self.assertTrue(large_response["result"]["after"]["tooLarge"])
        self.assertFalse(large_response["result"]["after"]["binary"])
        self.assertEqual(large_response["result"]["after"]["text"], "")

    def test_history_and_file_content_validate_inputs(self):
        service = self.service()
        self.assertTrue(self.request(service, "open", path=str(self.root))["ok"])
        base = self.git("rev-parse", "HEAD")
        invalid_oid = self.request(service, "commit_files", oid="not-a-hash")
        self.assertFalse(invalid_oid["ok"])
        self.assertIn("提交编号无效", invalid_oid["error"])
        missing_oid = self.request(service, "commit_files", oid="deadbeef")
        self.assertFalse(missing_oid["ok"])
        self.assertIn("找不到指定的提交", missing_oid["error"])
        for bad_path in ("", "../driver.c", "/driver.c", "a\\b", "C:/driver.c", "./driver.c"):
            response = self.request(service, "commit_file_content", oid=base, path=bad_path)
            self.assertFalse(response["ok"], bad_path)
            self.assertIn("文件路径无效", response["error"])
        absent = self.request(service, "commit_file_content", oid=base, path="missing.c")
        self.assertFalse(absent["ok"])
        self.assertIn("不在提交的变更列表", absent["error"])

    def test_commit_context_identities_and_mine_commit(self):
        self.write("driver.c", "my edit")
        service = self.service()
        self.assertTrue(self.request(service, "open", path=str(self.root))["ok"])
        context_response = self.request(service, "commit_context", paths=[])
        self.assertTrue(context_response["ok"], context_response)
        context = context_response["result"]
        self.assertEqual(context["schemaVersion"], 3)
        self.assertEqual(context["head"]["branch"], "main")
        base = context["head"]["oid"]
        self.assertEqual(context["operation"], "")
        self.assertEqual(context["identities"]["mine"], {
            "id": "me", "name": "我 · 本人提交", "color": "#63adff",
        })
        self.assertEqual(context["identities"]["agents"], [
            {"id": "codex", "name": "Codex", "role": "agent:codex", "color": "#c29bf2"},
            {"id": "trae", "name": "Trae", "role": "agent:trae", "color": "#4dd4ba"},
        ])
        self.assertIsNone(context["attribution"]["forcedAgent"])
        self.assertEqual(context["attribution"]["error"], "")
        self.assertEqual(context["changes"], [{
            "path": "driver.c", "original": None, "staged": ".", "working": "M",
            "conflicted": False, "status": "修改 · 未暂存",
        }])

        missing_identity = self.request(
            service, "commit", paths=["driver.c"], message="update driver", expectedHead=context["head"],
        )
        self.assertFalse(missing_identity["ok"])
        self.assertIn("提交前请选择身份", missing_identity["error"])
        conflict = self.request(
            service, "commit", paths=["driver.c"], message="update driver\n\nAssisted-by: Codex",
            identity={"kind": "me"}, expectedHead=context["head"],
        )
        self.assertFalse(conflict["ok"])
        self.assertIn("已有 Agent 标记", conflict["error"])
        self.assertEqual(self.git("rev-parse", "HEAD"), base)

        committed = self.request(
            service, "commit", paths=["driver.c"], message="update driver",
            identity={"kind": "me"}, expectedHead=context["head"],
        )
        self.assertTrue(committed["ok"], committed)
        result = committed["result"]
        self.assertEqual(result["identity"], {"kind": "me"})
        self.assertNotEqual(result["head"]["oid"], base)
        self.assertEqual(result["message"], "update driver")
        self.assertEqual(self.git("log", "-1", "--format=%B"), "update driver")
        self.assertEqual(self.git("log", "-1", "--format=%ae"), "workbench@example.test")
        self.assertEqual(self.git("log", "-1", "--format=%an"), "Workbench Test")

        after = self.request(service, "commit_context", paths=[])
        self.assertTrue(after["ok"], after)
        self.assertEqual(after["result"]["changes"], [])
        self.assertEqual(after["result"]["head"]["oid"], result["head"]["oid"])

    def test_agent_commit_appends_assisted_by_and_keeps_author(self):
        self.write("driver.c", "agent edit")
        service = self.service()
        self.assertTrue(self.request(service, "open", path=str(self.root))["ok"])
        context = self.request(service, "commit_context", paths=["driver.c"])["result"]
        committed = self.request(
            service, "commit", paths=["driver.c"], message="agent edit",
            identity={"kind": "agent", "id": "trae"}, expectedHead=context["head"],
        )
        self.assertTrue(committed["ok"], committed)
        result = committed["result"]
        self.assertEqual(result["identity"], {"kind": "agent", "id": "trae", "name": "Trae"})
        self.assertIn("Assisted-by: Trae", result["message"])
        log_body = self.git("log", "-1", "--format=%B")
        self.assertEqual(log_body, "agent edit\n\nAssisted-by: Trae")
        self.assertEqual(self.git("log", "-1", "--format=%ae"), "workbench@example.test")
        self.assertEqual(self.git("log", "-1", "--format=%ce"), "workbench@example.test")

        self.write("driver.c", "second edit")
        context = self.request(service, "commit_context", paths=["driver.c"])["result"]
        conflict = self.request(
            service, "commit", paths=["driver.c"], message="second\n\nAssisted-by: Trae",
            identity={"kind": "agent", "id": "codex"}, expectedHead=context["head"],
        )
        self.assertFalse(conflict["ok"])
        unknown = self.request(
            service, "commit", paths=["driver.c"], message="second",
            identity={"kind": "agent", "id": "ghost"}, expectedHead=context["head"],
        )
        self.assertFalse(unknown["ok"])
        self.assertIn("不在协作者名单", unknown["error"])

    def test_claim_forces_agent_attribution_and_clears_after_commit(self):
        self.write("driver.c", "claimed edit")
        self.write("notes.txt", "unclaimed")
        profile = self.profile()
        repo = Repository.open(self.root)
        ClaimStore(repo, profile).claim("codex", ["driver.c"])
        service = self.service(profile)
        self.assertTrue(self.request(service, "open", path=str(self.root))["ok"])

        mixed = self.request(service, "commit_context", paths=["driver.c", "notes.txt"])
        self.assertTrue(mixed["ok"], mixed)
        self.assertIn("混有未登记内容", mixed["result"]["attribution"]["error"])
        self.assertIsNone(mixed["result"]["attribution"]["forcedAgent"])

        context_response = self.request(service, "commit_context", paths=["driver.c"])
        self.assertTrue(context_response["ok"], context_response)
        context = context_response["result"]
        self.assertEqual(context["attribution"]["forcedAgent"], {
            "id": "codex", "name": "Codex", "role": "agent:codex", "color": "#c29bf2",
        })
        self.assertEqual(context["attribution"]["error"], "")
        self.assertEqual(context["attribution"]["pending"], [{"agentId": "codex", "count": 1}])

        wrong_me = self.request(
            service, "commit", paths=["driver.c"], message="claimed",
            identity={"kind": "me"}, expectedHead=context["head"],
        )
        self.assertFalse(wrong_me["ok"])
        self.assertIn("已归属 Agent「Codex」", wrong_me["error"])
        wrong_agent = self.request(
            service, "commit", paths=["driver.c"], message="claimed",
            identity={"kind": "agent", "id": "trae"}, expectedHead=context["head"],
        )
        self.assertFalse(wrong_agent["ok"])
        self.assertIn("已归属 Agent「Codex」", wrong_agent["error"])

        committed = self.request(
            service, "commit", paths=["driver.c"], message="claimed",
            identity={"kind": "agent", "id": "codex"}, expectedHead=context["head"],
        )
        self.assertTrue(committed["ok"], committed)
        self.assertIn("Assisted-by: Codex", committed["result"]["message"])
        self.assertEqual(ClaimStore(Repository.open(self.root), profile).pending_summary(), ())
        status = self.git("status", "--porcelain")
        self.assertIn("notes.txt", status)
        self.assertNotIn("driver.c", status)

    def test_commit_only_selected_paths_keeps_other_staged_file(self):
        self.write("driver.c", "selected change")
        self.write("notes.txt", "other staged")
        self.git("add", "driver.c", "notes.txt")
        service = self.service()
        self.assertTrue(self.request(service, "open", path=str(self.root))["ok"])
        context = self.request(service, "commit_context", paths=["driver.c"])["result"]
        committed = self.request(
            service, "commit", paths=["driver.c"], message="only driver",
            identity={"kind": "me"}, expectedHead=context["head"],
        )
        self.assertTrue(committed["ok"], committed)
        shown = self.git("show", "--pretty=format:", "--name-only", "HEAD")
        self.assertEqual(shown.splitlines(), ["driver.c"])
        status = self.git("status", "--porcelain")
        self.assertIn("notes.txt", status)
        self.assertNotIn("driver.c", status)

    def test_commit_rejects_stale_head_and_changed_selection(self):
        self.write("driver.c", "first")
        service = self.service()
        self.assertTrue(self.request(service, "open", path=str(self.root))["ok"])
        context = self.request(service, "commit_context", paths=["driver.c"])["result"]
        stale_selection = self.request(service, "commit_context", paths=["missing.txt"])
        self.assertTrue(stale_selection["ok"], stale_selection)
        self.assertIn("所选文件的状态已变化", stale_selection["result"]["attribution"]["error"])

        self.commit("external commit")
        self.write("driver.c", "second")
        stale_head = self.request(
            service, "commit", paths=["driver.c"], message="late",
            identity={"kind": "me"}, expectedHead=context["head"],
        )
        self.assertFalse(stale_head["ok"])
        self.assertIn("当前分支或提交已变化", stale_head["error"])
        self.assertEqual(self.git("log", "-1", "--format=%s"), "external commit")
