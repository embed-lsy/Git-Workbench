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
        self.assertEqual(result["schemaVersion"], 2)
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
        self.assertEqual(lines[0], {"id": 1, "ok": True, "result": {"schemaVersion": 2}})
        self.assertEqual(lines[1]["result"]["name"], "project")
        self.assertEqual(lines[1]["result"]["tasks"][0]["branch"], "main")
