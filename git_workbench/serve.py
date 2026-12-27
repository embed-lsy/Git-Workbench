from __future__ import annotations

import argparse
import json
import sys
import traceback
from dataclasses import replace
from pathlib import Path

from .claims import ClaimStore
from .collaboration import Collaborators
from .gitrepo import GitFailure, Repository
from .local_state import load_state
from .worktrees import TaskSnapshot, TaskState, task_commit_details, task_conflicts, task_states


SCHEMA_VERSION = 2


def task_payload(snapshot: TaskSnapshot) -> dict:
    return {
        "key": snapshot.key,
        "path": str(snapshot.path),
        "isMain": snapshot.is_main,
        "agentId": snapshot.agent_id,
        "module": snapshot.module,
        "branch": snapshot.branch,
        "head": snapshot.head,
        "changed": snapshot.changed,
        "clean": snapshot.clean,
        "conflict": snapshot.conflict,
        "unresolved": snapshot.unresolved,
        "ahead": snapshot.ahead,
        "behind": snapshot.behind,
        "latest": snapshot.latest,
        "pending": [{"agentId": agent_id, "count": count} for agent_id, count in snapshot.pending],
        "conflictPaths": list(snapshot.conflict_paths),
        "conflictWith": list(snapshot.conflict_with),
        "missing": snapshot.missing,
        "error": snapshot.error,
    }


def _pending_counts(primary: TaskState | None) -> tuple[tuple[str, int], ...]:
    if primary is None or primary.repo is None or primary.work is None:
        return ()
    branch = primary.work.head.branch
    if not branch:
        return ()
    claims = load_state(primary.repo)["claims"]
    if not any(isinstance(claim, dict) and claim.get("workspace") == primary.snapshot.key
               and claim.get("branch") == branch for claim in claims):
        return ()
    counts, _invalidated = ClaimStore(primary.repo, Collaborators()).pending_state(state=primary.work)
    return counts


def tasks_payload(repo: Repository) -> dict:
    states = task_states(repo)
    snapshots = task_commit_details(repo, states)
    primary = next((state for state in states
                    if state.snapshot.is_main and state.repo is not None and state.work is not None), None)
    pending = _pending_counts(primary)
    if pending and primary is not None:
        key = primary.snapshot.key
        snapshots = tuple(replace(row, pending=pending if row.key == key else ()) for row in snapshots)
    snapshots = task_conflicts(snapshots, states)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "root": str(repo.root),
        "name": repo.root.name or str(repo.root),
        "tasks": [task_payload(snapshot) for snapshot in snapshots],
    }


class SidecarService:
    def __init__(self, repo: Repository | None = None):
        self.repo = repo

    def _require_repo(self) -> Repository:
        if self.repo is None:
            raise GitFailure("尚未打开仓库。")
        return self.repo

    def _open(self, path: str) -> dict:
        folder = Path(path).expanduser() if path else Path.cwd()
        self.repo = Repository.open(folder)
        return tasks_payload(self.repo)

    def _tasks(self) -> dict:
        return tasks_payload(self._require_repo())

    def dispatch(self, method: str, params: dict) -> dict:
        if method == "hello":
            return {"schemaVersion": SCHEMA_VERSION}
        if method == "open":
            return self._open(str(params.get("path") or ""))
        if method == "tasks":
            return self._tasks()
        raise ValueError(f"不支持的操作：{method}")


def handle_request(service: SidecarService, request: object) -> dict:
    if not isinstance(request, dict):
        return {"id": None, "ok": False, "error": "请求格式无效。", "details": ""}
    request_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}
    if not isinstance(method, str) or not isinstance(params, dict):
        return {"id": request_id, "ok": False, "error": "请求格式无效。", "details": ""}
    try:
        result = service.dispatch(method, params)
        return {"id": request_id, "ok": True, "result": result}
    except GitFailure as error:
        return {"id": request_id, "ok": False, "error": str(error), "details": error.details or ""}
    except (ValueError, OSError) as error:
        return {"id": request_id, "ok": False, "error": str(error), "details": ""}
    except Exception as error:  # pragma: no cover - defensive boundary for malformed external state
        traceback.print_exc(file=sys.stderr)
        return {"id": request_id, "ok": False, "error": f"侧车服务内部错误：{error}", "details": ""}


def _configure_stdio() -> None:
    for stream, errors in ((sys.stdin, "replace"), (sys.stdout, "replace")):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors=errors)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="git workbench serve", description="Git 工作台编辑器扩展侧车服务")
    parser.add_argument("--repo", default="", help="启动时加载的仓库路径")
    args = parser.parse_args(argv)
    _configure_stdio()
    service = SidecarService()
    if args.repo:
        try:
            service.dispatch("open", {"path": args.repo})
        except (GitFailure, ValueError, OSError) as error:
            print(f"错误：{error}", file=sys.stderr)
            return 1
    for raw in sys.stdin:
        if not raw.strip():
            continue
        try:
            request = json.loads(raw)
        except json.JSONDecodeError as error:
            response = {"id": None, "ok": False, "error": f"无法解析请求：{error}", "details": ""}
        else:
            response = handle_request(service, request)
        sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
