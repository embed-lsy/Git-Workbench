from __future__ import annotations

import argparse
import json
import os
import re
import sys
import traceback
from dataclasses import dataclass, replace
from pathlib import Path

from .claims import ClaimStore
from .collaboration import (
    Agent,
    Collaborators,
    agent_key,
    agent_trailers,
    assisted_by_trailers,
)
from .committing import attributed_message, clear_committed_claims, commit_context
from .gitrepo import (
    ACTION_NAMES,
    Branch,
    Commit,
    GitFailure,
    Head,
    Repository,
    change_text,
)
from .local_state import load_state, path_key
from .worktrees import (
    TaskSnapshot,
    TaskState,
    list_raw_worktrees,
    metadata_for,
    task_commit_details,
    task_conflicts,
    task_states,
)


from .i18n import tr
SCHEMA_VERSION = 5
_HISTORY_LIMIT_DEFAULT = 60
_HISTORY_LIMIT_MAX = 200
_MAX_DIFF_BYTES = 1_500_000
_OID_PATTERN = re.compile(r"[0-9a-fA-F]{4,64}\Z")
_LANE_COLORS = ("#77a7ff", "#4dd4ba", "#efbf6d", "#b695f3", "#ee8b9e", "#6dcfed", "#b4ce84")


def _profile_settings():
    from PySide6.QtCore import QSettings

    custom = os.environ.get("GIT_WORKBENCH_SETTINGS", "")
    return QSettings(custom, QSettings.Format.IniFormat) if custom else QSettings("GitWorkbench", "GitWorkbench")


def load_profile(repo_root: Path | str | None = None) -> Collaborators:
    try:
        settings = _profile_settings()
    except ImportError:
        return Collaborators.decode("")
    if repo_root is None:
        return Collaborators.decode(settings.value("collaborators/profile", "", type=str))
    from .recent_projects import RecentProjects

    return RecentProjects(settings).collaborators_for(repo_root)


def save_profile(repo_root: Path | str, profile: Collaborators) -> None:
    try:
        settings = _profile_settings()
    except ImportError as error:
        raise GitFailure(tr("当前环境无法保存本机归类。")) from error
    from .recent_projects import RecentProjects

    if not RecentProjects(settings).remember_collaborators(repo_root, profile):
        raise GitFailure(tr("无法保存本机归类，请检查本地设置是否可写。"))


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


@dataclass(frozen=True)
class _GraphEdge:
    left: int
    right: int
    color: int
    start: float
    end: float


@dataclass(frozen=True)
class _GraphRow:
    lane: int
    color: int
    edges: tuple[_GraphEdge, ...]
    role: str = ""
    hue: str = ""


def _graph_rows(commits: tuple[Commit, ...], roles: tuple[str, ...],
                role_colors: dict[str, str]) -> tuple[list[_GraphRow], int]:
    lanes: list[tuple[str, int]] = []
    colors = 0
    width = 1
    rows = []
    for row_index, commit in enumerate(commits):
        before = dict((oid, (column, color)) for column, (oid, color) in enumerate(lanes))
        if commit.oid in before:
            lane, color = before[commit.oid]
            lanes.pop(lane)
        else:
            lane, color = len(lanes), colors
            colors += 1
        for index, parent in enumerate(commit.parents):
            if parent not in {oid for oid, _ in lanes}:
                parent_color = color if index == 0 else colors
                colors += index != 0
                lanes.insert(min(lane + index, len(lanes)), (parent, parent_color))
        after = dict((oid, (column, color)) for column, (oid, color) in enumerate(lanes))
        edges = []
        for oid, (column, edge_color) in before.items():
            if oid == commit.oid:
                edges.append(_GraphEdge(column, lane, edge_color, 0, 0.5))
            else:
                edges.append(_GraphEdge(column, after[oid][0], edge_color, 0, 1))
        for parent in commit.parents:
            column, edge_color = after[parent]
            edges.append(_GraphEdge(lane, column, edge_color, 0.5, 1))
        role = roles[row_index] if roles else ""
        rows.append(_GraphRow(lane, color, tuple(edges), role, role_colors.get(role, "")))
        width = max(width, lane + 1, len(lanes))
    return rows, width


def _history_limit(params: dict) -> int:
    raw = params.get("limit", _HISTORY_LIMIT_DEFAULT)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError(tr("历史条数无效。"))
    return min(raw, _HISTORY_LIMIT_MAX)


def _local_branches(repo: Repository, current: str | None) -> list[dict]:
    data = repo._git(
        "for-each-ref", "--format=%(refname)%00%(objectname)", "refs/heads",
        purpose=tr("无法读取本地分支。"),
    ).stdout
    branches = []
    for line in data.splitlines():
        if not line:
            continue
        ref, _, oid = line.partition("\0")
        if not ref.startswith("refs/heads/"):
            continue
        name = ref.removeprefix("refs/heads/")
        branches.append({"name": name, "oid": oid, "current": name == (current or "")})
    return branches


def _remote_branches(repo: Repository) -> list[dict]:
    return [
        {"name": name, "oid": oid, "remote": remote}
        for name, oid, remote in repo.remote_branches()
    ]


def _remote_entries(repo: Repository) -> list[dict]:
    return [{
        "name": remote.name,
        "fetchUrls": list(remote.display_fetch_urls),
        "pushUrls": list(remote.display_urls),
        "title": remote.title,
    } for remote in repo.remotes()]


def _upstream_entry(repo: Repository, head: Head) -> dict:
    if not head.branch or not head.oid:
        return {"remote": "", "branch": ""}
    try:
        context = repo.push_context(head)
    except GitFailure:
        return {"remote": "", "branch": ""}
    return {
        "remote": context.upstream_remote,
        "branch": context.upstream_ref.removeprefix("refs/heads/"),
    }


def _collaborators_entry(profile: Collaborators) -> dict:
    return {
        "mine": sorted(profile.mine),
        "agents": [{
            "id": agent.id,
            "name": agent.name,
            "email": agent.primary_email,
            "aliases": sorted(agent.aliases),
            "marker": agent.marker,
            "nameAliases": sorted(agent.name_aliases),
        } for agent in profile.agents],
    }


def history_payload(repo: Repository, profile: Collaborators, limit: int) -> dict:
    work = repo.state()
    head = work.head
    try:
        commits = repo._history(head.oid if head.oid else None, limit + 1, remotes=True)
    except GitFailure:
        if head.oid:
            raise
        commits = ()
    more = len(commits) > limit
    commits = commits[:limit]
    roles = tuple(profile.role(commit) for commit in commits)
    role_colors = {role: profile.role_color(role) for role in roles}
    rows, width = _graph_rows(commits, roles, role_colors)
    items = []
    for commit, role, row in zip(commits, roles, rows):
        items.append({
            "oid": commit.oid,
            "parents": list(commit.parents),
            "author": commit.author,
            "email": commit.email,
            "date": commit.date,
            "refs": commit.refs,
            "subject": commit.subject,
            "role": role,
            "roleName": profile.role_name(role),
            "color": profile.role_color(role),
            "unmarked": profile.is_unmarked(commit),
            "overridden": profile.override_for(commit) is not None,
            "lane": row.lane,
            "laneColor": _LANE_COLORS[row.color % len(_LANE_COLORS)],
            "edges": [{
                "left": edge.left,
                "right": edge.right,
                "color": _LANE_COLORS[edge.color % len(_LANE_COLORS)],
                "start": edge.start,
                "end": edge.end,
            } for edge in row.edges],
        })
    legend = []
    for role in dict.fromkeys(roles):
        legend.append({
            "role": role,
            "name": profile.role_name(role),
            "color": profile.role_color(role),
            "count": sum(1 for item in roles if item == role),
        })
    return {
        "schemaVersion": SCHEMA_VERSION,
        "root": str(repo.root),
        "name": repo.root.name or str(repo.root),
        "branch": head.branch or "",
        "detached": head.branch is None and head.oid is not None,
        "head": head.oid or "",
        "commits": items,
        "localBranches": _local_branches(repo, head.branch),
        "remoteBranches": _remote_branches(repo),
        "remotes": _remote_entries(repo),
        "upstream": _upstream_entry(repo, head),
        "roleOptions": [{
            "role": role,
            "name": profile.role_name(role),
            "color": profile.role_color(role),
        } for role in profile.role_order()],
        "graphWidth": width,
        "more": more,
        "legend": legend,
    }


def _find_commit(repo: Repository, oid: object) -> Commit:
    value = str(oid or "").strip()
    if not _OID_PATTERN.fullmatch(value):
        raise GitFailure(tr("提交编号无效。"))
    try:
        commits = repo._read_commits("--max-count=1", value)
    except GitFailure as error:
        raise GitFailure(tr("找不到指定的提交。")) from error
    if not commits:
        raise GitFailure(tr("找不到指定的提交。"))
    return commits[0]


def _expected_head(params: dict, missing: str) -> Head:
    expected_raw = params.get("expectedHead")
    if not isinstance(expected_raw, dict):
        raise GitFailure(missing)
    branch = expected_raw.get("branch")
    oid = expected_raw.get("oid")
    if (branch is not None and not isinstance(branch, str)) or not isinstance(oid, str) or not oid:
        raise GitFailure(missing)
    return Head(branch, oid)


def _local_branch(repo: Repository, value: object) -> Branch:
    if not isinstance(value, str) or not value.strip() or value.strip().startswith("-"):
        raise GitFailure(tr("请选择有效的本地分支。"))
    name = value.strip()
    result = repo._git(
        "rev-parse", "--verify", f"refs/heads/{name}", allowed=(0, 128),
        purpose=tr("无法读取本地分支。"),
    )
    if result.code != 0:
        raise GitFailure(tr("找不到本地分支 {0}。", name))
    return Branch(name, result.stdout.strip())


def _branch_checked_out_elsewhere(repo: Repository, name: str) -> bool:
    current = path_key(repo.root)
    return any(
        item.branch == name and path_key(item.path) != current
        for item in list_raw_worktrees(repo)
    )


def commit_files_payload(repo: Repository, oid: object) -> dict:
    commit = _find_commit(repo, oid)
    files = repo.commit_files(commit)
    return {
        "oid": commit.oid,
        "parents": list(commit.parents),
        "subject": commit.subject,
        "files": [{
            "path": item.path,
            "status": item.status,
            "statusName": ACTION_NAMES.get(item.status, item.status),
            "original": item.original,
        } for item in files],
    }


def _repo_path(value: object) -> str:
    if (not isinstance(value, str) or not value or "\x00" in value or "\\" in value
            or value.startswith("/") or re.match(r"^[A-Za-z]:", value)):
        raise GitFailure(tr("文件路径无效。"))
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise GitFailure(tr("文件路径无效。"))
    return value


def _missing_text() -> dict:
    return {"exists": False, "text": "", "binary": False, "tooLarge": False}


def _text_at(repo: Repository, revision: str, path: str) -> dict:
    spec = f"{revision}:{path}"
    size = repo._git("cat-file", "-s", spec, allowed=(0, 128), purpose=tr("无法读取提交中的文件内容。"))
    if size.code != 0:
        return _missing_text()
    try:
        byte_size = int(size.stdout.strip())
    except ValueError as error:
        raise GitFailure(tr("无法读取提交中的文件内容。"), size.output) from error
    if byte_size > _MAX_DIFF_BYTES:
        return {"exists": True, "text": "", "binary": False, "tooLarge": True}
    result = repo._git("show", spec, allowed=(0, 128), purpose=tr("无法读取提交中的文件内容。"))
    if result.code != 0:
        return _missing_text()
    text = result.stdout
    if "\x00" in text or "\ufffd" in text:
        return {"exists": True, "text": "", "binary": True, "tooLarge": False}
    return {"exists": True, "text": text, "binary": False, "tooLarge": False}


def commit_file_content_payload(repo: Repository, params: dict) -> dict:
    commit = _find_commit(repo, params.get("oid"))
    path = _repo_path(params.get("path"))
    target = next((item for item in repo.commit_files(commit) if item.path == path), None)
    if target is None:
        raise GitFailure(tr("该文件不在提交的变更列表中。"))
    before = (_missing_text() if not commit.parents or target.status == "A"
              else _text_at(repo, commit.parents[0], target.original or target.path))
    after = _missing_text() if target.status == "D" else _text_at(repo, commit.oid, target.path)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "oid": commit.oid,
        "parent": commit.parents[0] if commit.parents else "",
        "subject": commit.subject,
        "path": target.path,
        "original": target.original,
        "status": target.status,
        "statusName": ACTION_NAMES.get(target.status, target.status),
        "before": before,
        "after": after,
    }


def _change_payload(change, agent_id: str = "") -> dict:
    return {
        "path": change.path,
        "original": change.original,
        "staged": change.staged,
        "working": change.working,
        "conflicted": change.conflicted,
        "status": change_text(change),
        "agentId": agent_id,
    }


def _agent_payload(profile: Collaborators, agent: Agent) -> dict:
    role = agent_key(agent.id)
    return {
        "id": agent.id,
        "name": agent.name,
        "role": role,
        "color": profile.role_color(role),
    }


def commit_context_payload(repo: Repository, profile: Collaborators, params: dict) -> dict:
    raw_paths = params.get("paths") or []
    if not isinstance(raw_paths, list) or any(not isinstance(path, str) for path in raw_paths):
        raise ValueError(tr("路径列表无效。"))
    work = repo.state()
    metadata = metadata_for(repo, repo.root)
    worktree_agent = ""
    if metadata is not None and metadata.agent_id:
        worktree_agent = next(
            (agent.id for agent in profile.agents if agent.id.casefold() == metadata.agent_id.casefold()),
            metadata.agent_id,
        )
    owners: dict[str, str] = {}
    if not worktree_agent:
        active_claims, _invalidated = ClaimStore(repo, profile).validate_current(state=work)
        owners = {claim.path: claim.agent_id for claim in active_claims}

    def change_agent(change) -> str:
        if worktree_agent:
            return worktree_agent
        agents = {owners[path] for path in change.paths if path in owners}
        return next(iter(agents)) if len(agents) == 1 else ""

    by_path = {change.path: change for change in work.changes}
    requested = tuple(dict.fromkeys(raw_paths))
    selected = tuple(by_path[path] for path in requested if path in by_path)
    missing = any(path not in by_path for path in requested)
    if missing:
        context_error = tr("所选文件的状态已变化，请检查工作区后再提交。")
        forced = None
        pending: tuple[tuple[str, int], ...] = ()
    else:
        context = commit_context(repo, profile, selected)
        context_error = context.error
        forced = context.agent if context.automatic and not context.error else None
        pending = context.pending
    return {
        "schemaVersion": SCHEMA_VERSION,
        "root": str(repo.root),
        "name": repo.root.name or str(repo.root),
        "head": {"branch": work.head.branch, "oid": work.head.oid or ""},
        "operation": work.operation or "",
        "changes": [_change_payload(change, change_agent(change)) for change in work.changes],
        "identities": {
            "mine": {"id": "me", "name": tr("我 · 本人提交"), "color": profile.role_color("mine")},
            "agents": [_agent_payload(profile, agent) for agent in profile.agents],
        },
        "attribution": {
            "forcedAgent": _agent_payload(profile, forced) if forced is not None else None,
            "error": context_error,
            "pending": [{"agentId": agent_id, "count": count} for agent_id, count in pending],
        },
    }


def commit_payload(repo: Repository, profile: Collaborators, params: dict) -> dict:
    raw_paths = params.get("paths")
    if (not isinstance(raw_paths, list) or not raw_paths
            or any(not isinstance(path, str) or not path for path in raw_paths)):
        raise GitFailure(tr("请勾选文件并填写提交说明。"))
    raw_message = params.get("message")
    if not isinstance(raw_message, str) or not raw_message.strip():
        raise GitFailure(tr("请填写提交说明。"))
    message = raw_message.strip()
    identity = params.get("identity")
    if not isinstance(identity, dict) or identity.get("kind") not in ("me", "agent"):
        raise GitFailure(tr("提交前请选择身份。"))
    expected_raw = params.get("expectedHead")
    if not isinstance(expected_raw, dict):
        raise GitFailure(tr("提交基线缺失，请刷新后重试。"))
    branch = expected_raw.get("branch")
    oid = expected_raw.get("oid")
    if (branch is not None and not isinstance(branch, str)) or not isinstance(oid, str) or not oid:
        raise GitFailure(tr("提交基线缺失，请刷新后重试。"))
    expected = Head(branch, oid)
    work = repo.state()
    by_path = {change.path: change for change in work.changes}
    requested = tuple(dict.fromkeys(raw_paths))
    if any(path not in by_path for path in requested):
        raise GitFailure(tr("所选文件的状态已变化，请检查工作区后再提交。"))
    selected = tuple(by_path[path] for path in requested)
    context = commit_context(repo, profile, selected)
    if context.error:
        raise GitFailure(context.error)
    if context.automatic:
        agent = context.agent
        assert agent is not None
        if identity.get("kind") != "agent" or str(identity.get("id") or "").casefold() != agent.id.casefold():
            raise GitFailure(tr("所选文件已归属 Agent「{0}」，提交前请选择该身份。", agent.name))
    elif identity.get("kind") == "me":
        if assisted_by_trailers(message) or agent_trailers(message):
            raise GitFailure(tr("提交说明已有 Agent 标记，与本人提交冲突。请清除该标记。"))
        agent = None
    else:
        agent_id = str(identity.get("id") or "").strip()
        if not agent_id:
            raise GitFailure(tr("请选择本次使用的 Agent。"))
        agent = next((item for item in profile.agents if item.id.casefold() == agent_id.casefold()), None)
        if agent is None:
            raise GitFailure(tr("所选 Agent 已不在协作者名单中。"))
    final_message = attributed_message(message, agent) if agent is not None else message
    repo.commit_selected(requested, final_message, expected)
    if context.agent is not None and context.automatic:
        clear_committed_claims(repo, profile, selected)
    current = repo.state().head
    return {
        "schemaVersion": SCHEMA_VERSION,
        "head": {"branch": current.branch, "oid": current.oid or ""},
        "message": final_message,
        "identity": (
            {"kind": "agent", "id": agent.id, "name": agent.name}
            if agent is not None else {"kind": "me"}
        ),
    }


def _head_payload(head: Head) -> dict:
    return {"branch": head.branch, "oid": head.oid or ""}


def branch_create_payload(repo: Repository, params: dict) -> dict:
    raw_name = params.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise GitFailure(tr("请输入有效的分支名。"))
    name = raw_name.strip()
    switch = params.get("switch")
    if not isinstance(switch, bool):
        raise ValueError(tr("分支创建选项无效。"))
    expected = _expected_head(params, tr("操作基线缺失，请刷新后重试。"))
    raw_start = params.get("startOid")
    start_oid = ""
    if raw_start not in (None, ""):
        if not isinstance(raw_start, str):
            raise GitFailure(tr("提交编号无效。"))
        start_oid = _find_commit(repo, raw_start).oid
    repo.create_branch(name, switch, expected, start_oid)
    head = repo.state().head
    return {
        "schemaVersion": SCHEMA_VERSION,
        "name": name,
        "switched": switch,
        "head": _head_payload(head),
    }


def branch_switch_payload(repo: Repository, params: dict) -> dict:
    branch = _local_branch(repo, params.get("name"))
    expected = _expected_head(params, tr("操作基线缺失，请刷新后重试。"))
    current = repo.state().head
    if current.branch == branch.name:
        raise GitFailure(tr("当前已经位于分支 {0}。", branch.name))
    if _branch_checked_out_elsewhere(repo, branch.name):
        raise GitFailure(tr("分支 {0} 正在其他 worktree 中检出，无法在当前工作区重复切换。", branch.name))
    repo.switch_branch(branch, expected)
    head = repo.state().head
    return {"schemaVersion": SCHEMA_VERSION, "name": branch.name, "head": _head_payload(head)}


def branch_merge_payload(repo: Repository, params: dict) -> dict:
    branch = _local_branch(repo, params.get("name"))
    expected = _expected_head(params, tr("操作基线缺失，请刷新后重试。"))
    repo.merge_branch(branch, expected)
    head = repo.state().head
    return {"schemaVersion": SCHEMA_VERSION, "name": branch.name, "head": _head_payload(head)}


def branch_delete_payload(repo: Repository, params: dict) -> dict:
    branch = _local_branch(repo, params.get("name"))
    expected = _expected_head(params, tr("操作基线缺失，请刷新后重试。"))
    if expected.branch == branch.name:
        raise GitFailure(tr("不能删除当前分支。"))
    if _branch_checked_out_elsewhere(repo, branch.name):
        raise GitFailure(tr("分支 {0} 正在 worktree 中检出，无法删除。", branch.name))
    repo.delete_branch(branch, expected)
    head = repo.state().head
    return {"schemaVersion": SCHEMA_VERSION, "name": branch.name, "head": _head_payload(head)}


def restore_plan_payload(repo: Repository, params: dict) -> dict:
    commit = _find_commit(repo, params.get("oid"))
    expected = _expected_head(params, tr("操作基线缺失，请刷新后重试。"))
    plan = repo.plan_restore(commit, expected)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "target": {"oid": commit.oid, "subject": commit.subject},
        "head": _head_payload(plan.head),
        "files": [{
            "path": path,
            "status": kind,
            "statusName": ACTION_NAMES.get(kind, kind),
        } for kind, path in plan.files],
    }


def restore_payload(repo: Repository, params: dict) -> dict:
    commit = _find_commit(repo, params.get("oid"))
    expected = _expected_head(params, tr("操作基线缺失，请刷新后重试。"))
    plan = repo.plan_restore(commit, expected)
    changed = bool(plan.files)
    if changed:
        repo.restore(plan)
    head = repo.state().head
    return {
        "schemaVersion": SCHEMA_VERSION,
        "target": {"oid": commit.oid, "subject": commit.subject},
        "changed": changed,
        "files": len(plan.files),
        "head": _head_payload(head),
    }


def classify_commit_payload(repo: Repository, profile: Collaborators, params: dict, save_profile) -> dict:
    commit = _find_commit(repo, params.get("oid"))
    role = params.get("role")
    if not isinstance(role, str):
        raise ValueError(tr("归类无效。"))
    if role and role not in profile.role_order():
        raise GitFailure(tr("未知归类，请重新选择。"))
    overrides = dict(profile.overrides)
    if role:
        overrides[commit.oid] = role
    else:
        overrides.pop(commit.oid, None)
    updated = replace(profile, overrides=overrides)
    save_profile(updated)
    actual = updated.role(commit)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "oid": commit.oid,
        "role": actual,
        "roleName": updated.role_name(actual),
        "color": updated.role_color(actual),
        "unmarked": updated.is_unmarked(commit),
        "overridden": updated.override_for(commit) is not None,
    }


def settings_payload(repo: Repository, profile: Collaborators) -> dict:
    from .recent_projects import RecentProjects

    head = repo.state().head
    name, email = repo.identity()
    return {
        "schemaVersion": SCHEMA_VERSION,
        "root": str(repo.root),
        "name": repo.root.name or str(repo.root),
        "head": {"branch": head.branch, "oid": head.oid or ""},
        "remotes": _remote_entries(repo),
        "remoteBranches": _remote_branches(repo),
        "defaultRemote": RecentProjects(_profile_settings()).remote_for(repo.root),
        "upstream": _upstream_entry(repo, head),
        "collaborators": _collaborators_entry(profile),
        "identity": {"name": name, "email": email},
    }


def remote_add_payload(repo: Repository, params: dict) -> dict:
    name, url = params.get("name"), params.get("url")
    if not isinstance(name, str) or not isinstance(url, str):
        raise GitFailure(tr("请填写远程名称与地址。"))
    result = repo.add_remote(name, url)
    return {"schemaVersion": SCHEMA_VERSION, "name": name.strip(), "output": result.output}


def default_remote_payload(repo: Repository, params: dict) -> dict:
    from .recent_projects import RecentProjects

    name = params.get("name")
    if not isinstance(name, str) or not name.strip():
        raise GitFailure(tr("请选择有效的远程仓库。"))
    name = name.strip()
    if name not in {entry.name for entry in repo.remotes()}:
        raise GitFailure(tr("远程 {0} 不存在，请刷新后重试。", name))
    if not RecentProjects(_profile_settings()).remember_remote(repo.root, name):
        raise GitFailure(tr("无法保存默认推送目标。"))
    return {"schemaVersion": SCHEMA_VERSION, "name": name}


def push_payload(repo: Repository, params: dict) -> dict:
    from .gitrepo import PushRequest

    expected = _expected_head(params, tr("操作基线缺失，请刷新后重试。"))
    remote_name, branch = params.get("remote"), params.get("branch")
    source = params.get("source", "")
    if not isinstance(remote_name, str) or not isinstance(branch, str) or not isinstance(source, str):
        raise GitFailure(tr("请选择推送目标。"))
    head = repo.state().head
    if head != expected:
        raise GitFailure(tr("当前分支或提交已变化，请刷新后重试。"))
    context = repo.push_context(head)
    remote = next((entry for entry in context.remotes if entry.name == remote_name.strip()), None)
    if remote is None:
        raise GitFailure(tr("远程 {0} 不可用于推送，请刷新后重试。", remote_name))
    result = repo.push_branch(PushRequest(head, remote, branch, params.get("setUpstream") is True, source))
    return {
        "schemaVersion": SCHEMA_VERSION,
        "remote": remote.name,
        "branch": branch,
        "output": result.output,
        "head": _head_payload(repo.state().head),
    }


def fetch_payload(repo: Repository, params: dict) -> dict:
    name = params.get("remote")
    if not isinstance(name, str) or not name.strip():
        raise GitFailure(tr("请选择有效的远程仓库。"))
    result = repo.fetch_remote(name, prune=params.get("prune") is True)
    return {"schemaVersion": SCHEMA_VERSION, "remote": name.strip(), "output": result.output}


def set_upstream_payload(repo: Repository, params: dict) -> dict:
    expected = _expected_head(params, tr("操作基线缺失，请刷新后重试。"))
    remote, branch = params.get("remote"), params.get("branch")
    if not isinstance(remote, str) or not isinstance(branch, str):
        raise GitFailure(tr("请选择有效的远程仓库与分支。"))
    head = repo.state().head
    if head != expected:
        raise GitFailure(tr("当前分支或提交已变化，请刷新后重试。"))
    repo.set_upstream(head, remote, branch)
    return {"schemaVersion": SCHEMA_VERSION, "remote": remote.strip(), "branch": branch.strip()}


def collaborators_save_payload(repo: Repository, profile: Collaborators, params: dict, save_profile) -> dict:
    raw = params.get("collaborators")
    if not isinstance(raw, dict):
        raise ValueError(tr("协作者设置无效。"))
    data = dict(raw)
    data.setdefault("overrides", {})
    updated = replace(Collaborators.decode(json.dumps(data, ensure_ascii=False)), overrides=dict(profile.overrides))
    save_profile(updated)
    return {"schemaVersion": SCHEMA_VERSION, "collaborators": _collaborators_entry(updated)}


def identity_save_payload(repo: Repository, params: dict) -> dict:
    name, email = params.get("name"), params.get("email")
    if not isinstance(name, str) or not isinstance(email, str):
        raise GitFailure(tr("请填写有效的提交姓名和邮箱。"))
    repo.save_identity(name, email)
    return {"schemaVersion": SCHEMA_VERSION, "identity": {"name": name.strip(), "email": email.strip()}}


class SidecarService:
    def __init__(self, repo: Repository | None = None, profile_loader=None, profile_saver=None):
        self.repo = repo
        self._profile_loader = profile_loader
        self._profile_saver = profile_saver

    def _require_repo(self) -> Repository:
        if self.repo is None:
            raise GitFailure(tr("尚未打开仓库。"))
        return self.repo

    def _profile(self) -> Collaborators:
        if self._profile_loader is not None:
            return self._profile_loader()
        repo = self.repo
        return load_profile(repo.root if repo is not None else None)

    def _save_profile(self, profile: Collaborators) -> None:
        if self._profile_saver is not None:
            self._profile_saver(profile)
            return
        repo = self._require_repo()
        save_profile(repo.root, profile)

    def _open(self, path: str) -> dict:
        folder = Path(path).expanduser() if path else Path.cwd()
        self.repo = Repository.open(folder)
        return tasks_payload(self.repo)

    def _tasks(self) -> dict:
        return tasks_payload(self._require_repo())

    def _history(self, params: dict) -> dict:
        return history_payload(self._require_repo(), self._profile(), _history_limit(params))

    def _commit_context(self, params: dict) -> dict:
        return commit_context_payload(self._require_repo(), self._profile(), params)

    def _commit(self, params: dict) -> dict:
        return commit_payload(self._require_repo(), self._profile(), params)

    def _classify_commit(self, params: dict) -> dict:
        repo = self._require_repo()
        return classify_commit_payload(repo, self._profile(), params, self._save_profile)

    def dispatch(self, method: str, params: dict) -> dict:
        if method == "hello":
            return {"schemaVersion": SCHEMA_VERSION}
        if method == "open":
            return self._open(str(params.get("path") or ""))
        if method == "tasks":
            return self._tasks()
        if method == "history":
            return self._history(params)
        if method == "commit_files":
            return commit_files_payload(self._require_repo(), params.get("oid"))
        if method == "commit_file_content":
            return commit_file_content_payload(self._require_repo(), params)
        if method == "commit_context":
            return self._commit_context(params)
        if method == "commit":
            return self._commit(params)
        if method == "classify_commit":
            return self._classify_commit(params)
        if method == "branch_create":
            return branch_create_payload(self._require_repo(), params)
        if method == "branch_switch":
            return branch_switch_payload(self._require_repo(), params)
        if method == "branch_merge":
            return branch_merge_payload(self._require_repo(), params)
        if method == "branch_delete":
            return branch_delete_payload(self._require_repo(), params)
        if method == "settings":
            return settings_payload(self._require_repo(), self._profile())
        if method == "remote_add":
            return remote_add_payload(self._require_repo(), params)
        if method == "default_remote":
            return default_remote_payload(self._require_repo(), params)
        if method == "push":
            return push_payload(self._require_repo(), params)
        if method == "fetch":
            return fetch_payload(self._require_repo(), params)
        if method == "set_upstream":
            return set_upstream_payload(self._require_repo(), params)
        if method == "collaborators_save":
            return collaborators_save_payload(self._require_repo(), self._profile(), params, self._save_profile)
        if method == "identity_save":
            return identity_save_payload(self._require_repo(), params)
        if method == "restore_plan":
            return restore_plan_payload(self._require_repo(), params)
        if method == "restore_commit":
            return restore_payload(self._require_repo(), params)
        raise ValueError(tr("不支持的操作：{0}", method))


def handle_request(service: SidecarService, request: object) -> dict:
    if not isinstance(request, dict):
        return {"id": None, "ok": False, "error": tr("请求格式无效。"), "details": ""}
    request_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}
    if not isinstance(method, str) or not isinstance(params, dict):
        return {"id": request_id, "ok": False, "error": tr("请求格式无效。"), "details": ""}
    try:
        result = service.dispatch(method, params)
        return {"id": request_id, "ok": True, "result": result}
    except GitFailure as error:
        return {"id": request_id, "ok": False, "error": str(error), "details": error.details or ""}
    except (ValueError, OSError) as error:
        return {"id": request_id, "ok": False, "error": str(error), "details": ""}
    except Exception as error:  # pragma: no cover - defensive boundary for malformed external state
        traceback.print_exc(file=sys.stderr)
        return {"id": request_id, "ok": False, "error": tr("侧车服务内部错误：{0}", error), "details": ""}


def _configure_stdio() -> None:
    for stream, errors in ((sys.stdin, "replace"), (sys.stdout, "replace")):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors=errors)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="git workbench serve", description=tr("Git 工作台编辑器扩展侧车服务"))
    parser.add_argument("--repo", default="", help=tr("启动时加载的仓库路径"))
    args = parser.parse_args(argv)
    _configure_stdio()
    service = SidecarService()
    if args.repo:
        try:
            service.dispatch("open", {"path": args.repo})
        except (GitFailure, ValueError, OSError) as error:
            print(tr("错误：{0}", error), file=sys.stderr)
            return 1
    for raw in sys.stdin:
        if not raw.strip():
            continue
        try:
            request = json.loads(raw)
        except json.JSONDecodeError as error:
            response = {"id": None, "ok": False, "error": tr("无法解析请求：{0}", error), "details": ""}
        else:
            response = handle_request(service, request)
        sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
