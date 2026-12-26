from __future__ import annotations

import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

from .collaboration import Agent, Collaborators
from .gitrepo import GitFailure, Repository, WorkState, _revision_input, _run
from .local_state import common_git_dir, load_state, path_key, update_state


@dataclass(frozen=True)
class RawWorktree:
    path: Path
    head: str = ""
    branch: str = ""
    detached: bool = False
    bare: bool = False
    locked: str = ""
    prunable: str = ""
    is_main: bool = False
    git_dir: Path | None = None


@dataclass(frozen=True)
class WorktreeMetadata:
    agent_id: str
    module: str
    branch: str
    baseline_ref: str = ""
    baseline_oid: str = ""
    created_at: int = 0

    def encode(self) -> dict:
        return {
            "agent_id": self.agent_id,
            "module": self.module,
            "branch": self.branch,
            "baseline_ref": self.baseline_ref,
            "baseline_oid": self.baseline_oid,
            "created_at": self.created_at,
        }

    @classmethod
    def decode(cls, data: dict) -> WorktreeMetadata:
        return cls(
            str(data.get("agent_id", "")),
            str(data.get("module", "")),
            str(data.get("branch", "")),
            str(data.get("baseline_ref", "")),
            str(data.get("baseline_oid", "")),
            int(data.get("created_at", 0) or 0),
        )


@dataclass(frozen=True)
class TaskSnapshot:
    path: Path
    is_main: bool
    agent_id: str = ""
    module: str = ""
    branch: str = ""
    head: str = ""
    changed: int = 0
    clean: bool = True
    conflict: bool = False
    unresolved: bool = False
    ahead: int = 0
    behind: int = 0
    latest: str = ""
    pending: tuple[tuple[str, int], ...] = ()
    conflict_paths: tuple[str, ...] = ()
    conflict_with: tuple[str, ...] = ()
    missing: bool = False
    error: str = ""
    loading: bool = False

    @property
    def key(self) -> str:
        return path_key(self.path)


def list_raw_worktrees(repo: Repository) -> tuple[RawWorktree, ...]:
    result = _run(repo.root, "worktree", "list", "--porcelain", "-z", purpose="无法读取仓库的 worktree 列表。")
    rows: list[RawWorktree] = []
    values: dict[str, str] = {}
    flags: set[str] = set()

    def flush() -> None:
        nonlocal values, flags
        raw_path = values.get("worktree")
        if raw_path:
            branch_ref = values.get("branch", "")
            rows.append(RawWorktree(
                path=Path(raw_path),
                head=values.get("HEAD", ""),
                branch=branch_ref.removeprefix("refs/heads/") if branch_ref else "",
                detached="detached" in flags,
                bare="bare" in flags,
                locked=values.get("locked", "1" if "locked" in flags else ""),
                prunable=values.get("prunable", "1" if "prunable" in flags else ""),
                is_main=not rows,
            ))
        values, flags = {}, set()

    for line in result.stdout.split("\0"):
        if not line:
            flush()
            continue
        key, _, value = line.partition(" ")
        if value:
            values[key] = value
        else:
            flags.add(key)
    flush()
    return tuple(rows)


def read_worktree_views(repo: Repository) -> tuple[RawWorktree, ...]:
    """Read the local registry and HEAD names for the first paint."""
    git_dir = Path(repo.git_dir)
    common = common_git_dir(repo)
    is_primary = git_dir.resolve() == common
    rows: dict[str, RawWorktree] = {}

    def add(path: Path, directory: Path, *, main: bool = False) -> None:
        try:
            head = (directory / "HEAD").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            head = ""
        branch = head.removeprefix("ref: refs/heads/") if head.startswith("ref: refs/heads/") else ""
        rows.setdefault(path_key(path), RawWorktree(path, branch=branch, is_main=main, git_dir=directory))

    if is_primary:
        add(repo.root, common, main=True)
    elif common.name.casefold() == ".git":
        add(common.parent, common, main=True)
    try:
        entries = sorted((common / "worktrees").iterdir(), key=lambda item: item.name.casefold())
    except OSError:
        entries = ()
    for entry in entries:
        try:
            pointer = (entry / "gitdir").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            continue
        if pointer:
            gitfile = Path(pointer)
            if not gitfile.is_absolute():
                gitfile = (entry / gitfile).resolve()
            add(gitfile.parent, entry)
    if path_key(repo.root) not in rows:
        add(repo.root, git_dir, main=is_primary)
    return tuple(rows.values())


def primary_root(repo: Repository) -> Path:
    rows = list_raw_worktrees(repo)
    if not rows:
        raise GitFailure("仓库没有可用的工作区。")
    return rows[0].path


def immediate_task_snapshots(repo: Repository) -> tuple[TaskSnapshot, ...]:
    """Return task rows immediately without blocking on Git subprocesses."""
    try:
        rows = read_worktree_views(repo)
    except (AttributeError, GitFailure, OSError):
        rows = (RawWorktree(repo.root, is_main=True),)
    stored = metadata_map(repo) if isinstance(getattr(repo, "git_dir", None), Path) else {}
    snapshots: list[TaskSnapshot] = []
    for raw in rows:
        if raw.bare:
            continue
        meta = stored.get(path_key(raw.path))
        missing = not raw.path.is_dir()
        snapshots.append(TaskSnapshot(
            path=raw.path, is_main=raw.is_main,
            agent_id=meta.agent_id if meta else "",
            module=meta.module if meta else "",
            branch=raw.branch, loading=not missing, missing=missing,
        ))
    return tuple(snapshots)


def metadata_map(repo: Repository) -> dict[str, WorktreeMetadata]:
    return {key: WorktreeMetadata.decode(value) for key, value in load_state(repo)["worktrees"].items()
            if isinstance(value, dict)}


def metadata_for(repo: Repository, path: str | Path) -> WorktreeMetadata | None:
    return metadata_map(repo).get(path_key(path))


def _find_agent(profile: Collaborators, agent_id: str) -> Agent:
    wanted = agent_id.strip().casefold()
    agent = next((item for item in profile.agents if item.id.casefold() == wanted), None)
    if agent is None:
        raise GitFailure(f"找不到 Agent：{agent_id or '未填写'}。")
    return agent


def _slug(value: str, fallback: str = "module") -> str:
    cleaned = re.sub(r"[^\w.-]+", "-", value.strip(), flags=re.UNICODE)
    cleaned = re.sub(r"-+", "-", cleaned).strip(".-")
    return (cleaned or fallback)[:48].rstrip(".-") or fallback


def _git_value(path: Path, *args: str) -> str:
    return _run(path, *args, purpose="无法读取 worktree 状态。").stdout.strip()


def _configure_identity(path: Path, agent: Agent) -> None:
    if not agent.primary_email:
        raise GitFailure(f"Agent「{agent.name}」还没有正式邮箱，无法写入 worktree 身份。")
    _run(path, "config", "--local", "user.name", agent.name, write=True, purpose="无法保存 worktree 作者姓名。")
    _run(path, "config", "--local", "user.email", agent.primary_email, write=True,
         purpose="无法保存 worktree 作者邮箱。")


def _clear_identity(path: Path) -> None:
    for key in ("user.name", "user.email"):
        _run(path, "config", "--local", "--unset-all", key, allowed=(0, 5), write=True,
             purpose="无法恢复 worktree 的默认 Git 身份。")


def create_worktree(repo: Repository, profile: Collaborators, agent_id: str, module: str,
                    baseline: str = "") -> Path:
    agent = _find_agent(profile, agent_id)
    module = module.strip()
    if not module:
        raise GitFailure("请填写模块名称。")
    if not agent.primary_email:
        raise GitFailure(f"Agent「{agent.name}」还没有正式邮箱，请先在协作者设置中填写。")
    rows = list_raw_worktrees(repo)
    if not rows or not rows[0].head:
        raise GitFailure("请先在主工作区创建第一次提交。")
    main = rows[0]
    active = {path_key(row.path) for row in rows}
    metadata = {key: value for key, value in metadata_map(repo).items() if key in active}
    for item in metadata.values():
        if item.agent_id.casefold() == agent.id.casefold() and item.module.casefold() == module.casefold():
            raise GitFailure(f"「{agent.name}」已经有负责模块「{module}」的 worktree。")
    if baseline:
        base_oid = _git_value(main.path, "rev-parse", "--verify", f"{baseline}^{{commit}}")
        baseline_ref = baseline if baseline.startswith("refs/heads/") else ""
    else:
        base_oid = main.head
        baseline_ref = f"refs/heads/{main.branch}" if main.branch else ""
    slug = _slug(module)
    stem = f"{main.path.name}-{agent.id}-{slug}"
    branch_stem = f"task/{agent.id}/{slug}"
    path, branch, suffix = main.path.parent / stem, branch_stem, 2
    while path.exists() or _run(main.path, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}",
                                allowed=(0, 1)).code == 0:
        path = main.path.parent / f"{stem}-{suffix}"
        branch = f"{branch_stem}-{suffix}"
        suffix += 1
    _run(main.path, "worktree", "add", "-b", branch, str(path), base_oid, write=True,
         purpose=f"无法创建 worktree {path.name}。")
    try:
        _configure_identity(path, agent)
        record = WorktreeMetadata(agent.id, module, branch, baseline_ref, base_oid, time.time_ns())

        def save(data: dict) -> None:
            data["worktrees"][path_key(path)] = record.encode()

        update_state(repo, save)
    except Exception:
        _run(main.path, "worktree", "remove", "--force", str(path), allowed=(0, 1, 128), write=True)
        _run(main.path, "branch", "-D", "--", branch, allowed=(0, 1, 128), write=True)
        raise
    return path


def _ahead_behind(path: Path, baseline_ref: str, baseline_oid: str, head: str) -> tuple[int, int]:
    if not head:
        return 0, 0
    base = baseline_ref or baseline_oid
    if not base:
        return 0, 0
    if base == head:
        return 0, 0
    counts = _run(path, "rev-list", "--left-right", "--count", f"{base}^{{commit}}...{head}",
                  "--", allowed=(0, 128)).stdout.split()
    if len(counts) != 2:
        return 0, 0
    return int(counts[1]), int(counts[0])


def _changed_between(path: Path, first: str, second: str) -> set[str]:
    if not first or not second or first == second:
        return set()
    output = _run(path, "diff", "--name-only", "-z", first, second, "--", allowed=(0, 128)).stdout
    return {item for item in output.split("\0") if item}


@dataclass(frozen=True)
class TaskState:
    snapshot: TaskSnapshot
    metadata: WorktreeMetadata | None = None
    repo: Repository | None = None
    work: WorkState | None = None


def _parallel_read(read, items):
    if len(items) < 2:
        return tuple(map(read, items))
    with ThreadPoolExecutor(max_workers=min(4, len(items))) as pool:
        return tuple(pool.map(read, items))


def task_states(repo: Repository, current_work: WorkState | None = None, *,
                cancelled: Callable[[], bool] = lambda: False) -> tuple[TaskState, ...]:
    if cancelled():
        return ()
    rows = list_raw_worktrees(repo)
    stored = metadata_map(repo)
    current_key = path_key(repo.root)
    common = common_git_dir(repo)
    directories = {path_key(row.path): row for row in read_worktree_views(repo)}

    def read(raw: RawWorktree) -> TaskState:
        key = path_key(raw.path)
        meta = stored.get(key)
        row = TaskSnapshot(raw.path, raw.is_main, meta.agent_id if meta else "",
                           meta.module if meta else "", raw.branch)
        if cancelled():
            return TaskState(row, meta)
        if not raw.path.is_dir():
            return TaskState(replace(row, missing=True), meta)
        try:
            if key == current_key:
                tree = repo
            elif raw.is_main:
                tree = Repository(raw.path, common)
            else:
                # Only use known Git directories from the linked-worktree registry.
                registered = directories.get(key)
                tree = (Repository(raw.path, registered.git_dir) if registered and registered.git_dir
                        else Repository.open(raw.path))
            reuse = (key == current_key and current_work is not None
                     and (current_work.head.branch or "") == raw.branch
                     and (current_work.head.oid or "") == (raw.head if raw.head.strip("0") else ""))
            work = current_work if reuse else tree.state()
        except (GitFailure, OSError) as error:
            return TaskState(replace(row, error=str(error)), meta)
        unresolved = bool(work.operation) or any(change.conflicted for change in work.changes)
        return TaskState(replace(row, branch=work.head.branch or "", head=work.head.oid or "",
                                 changed=len(work.changes), clean=not work.changes,
                                 conflict=unresolved, unresolved=unresolved), meta, tree, work)

    return _parallel_read(read, [raw for raw in rows if not raw.bare])


def task_commit_details(repo: Repository, states: tuple[TaskState, ...],
                        known_subjects: dict[str, str] | None = None, *,
                        cancelled: Callable[[], bool] = lambda: False) -> tuple[TaskSnapshot, ...]:
    if cancelled():
        return ()
    subjects = dict(known_subjects or {})
    heads = tuple(dict.fromkeys(state.snapshot.head for state in states
                                if state.snapshot.head and state.snapshot.head not in subjects))
    title_error = ""
    if heads:
        try:
            output = _run(repo.root, "log", "--no-walk=unsorted", "--no-notes", "--no-show-signature",
                          "--format=%H%x00%s", "--stdin", "--", input_data=_revision_input(heads),
                          purpose="无法读取任务最近提交。").stdout
            for line in output.split("\n"):
                oid, sep, subject = line.partition("\0")
                if sep:
                    subjects[oid] = subject.rstrip("\r")
        except GitFailure as error:
            title_error = str(error)

    def read(state: TaskState) -> TaskSnapshot:
        row, meta = state.snapshot, state.metadata
        if not row.head:
            return row
        row = replace(row, latest=subjects.get(row.head, ""), error="" if row.head in subjects else title_error)
        if cancelled() or row.is_main or meta is None:
            return row
        try:
            ahead, behind = _ahead_behind(repo.root, meta.baseline_ref, meta.baseline_oid, row.head)
        except GitFailure as error:
            return replace(row, error=str(error))
        return replace(row, ahead=ahead, behind=behind)

    return _parallel_read(read, states)


def task_conflicts(snapshots: tuple[TaskSnapshot, ...], states: tuple[TaskState, ...], *,
                   cancelled: Callable[[], bool] = lambda: False) -> tuple[TaskSnapshot, ...]:
    path_sets = [{path for change in state.work.changes for path in change.paths} if state.work else set()
                 for state in states]
    conflict_paths: dict[int, set[str]] = {index: set() for index in range(len(snapshots))}
    conflict_with: dict[int, set[str]] = {index: set() for index in range(len(snapshots))}
    for left in range(len(snapshots)):
        for right in range(left + 1, len(snapshots)):
            if cancelled():
                return snapshots
            first, second = snapshots[left], snapshots[right]
            if first.missing or second.missing or not first.head or not second.head:
                continue
            base = first.head if first.head == second.head else _run(
                first.path, "merge-base", first.head, second.head, allowed=(0, 1, 128)).stdout.strip()
            if not base:
                continue
            left_files = _changed_between(first.path, base, first.head) | path_sets[left]
            right_files = _changed_between(second.path, base, second.head) | path_sets[right]
            overlap = left_files & right_files
            if not overlap:
                continue
            label = lambda item: "主工作区" if item.is_main else (item.module or item.path.name)
            conflict_paths[left] |= overlap
            conflict_paths[right] |= overlap
            conflict_with[left].add(label(second))
            conflict_with[right].add(label(first))
    result: list[TaskSnapshot] = []
    for index, snapshot in enumerate(snapshots):
        overlap = tuple(sorted(conflict_paths[index]))
        result.append(replace(snapshot, conflict=snapshot.unresolved or bool(overlap),
                              conflict_paths=overlap, conflict_with=tuple(sorted(conflict_with[index]))))
    return tuple(result)


def task_snapshots(repo: Repository, profile: Collaborators,
                   pending: dict[str, tuple[tuple[str, int], ...]] | None = None) -> tuple[TaskSnapshot, ...]:
    states = task_states(repo)
    snapshots = task_commit_details(repo, states)
    if pending:
        snapshots = tuple(replace(row, pending=pending.get(row.key, ())) for row in snapshots)
    return task_conflicts(snapshots, states)


def assign_worktree(repo: Repository, profile: Collaborators, path: str | Path, agent_id: str,
                    module: str) -> None:
    target = Path(path)
    rows = list_raw_worktrees(repo)
    raw = next((item for item in rows if path_key(item.path) == path_key(target)), None)
    if raw is None:
        raise GitFailure("这个 worktree 已经不存在。")
    if raw.is_main:
        raise GitFailure("主工作区不能固定分配给一个 Agent。")
    agent = _find_agent(profile, agent_id)
    module = module.strip()
    if not module:
        raise GitFailure("请填写模块名称。")
    old = metadata_map(repo).get(path_key(target))
    if old and old.agent_id and old.agent_id.casefold() != agent.id.casefold():
        state = Repository.open(target).state()
        if state.changes:
            raise GitFailure("这个 worktree 还有未提交改动，不能改派给其他 Agent。")
        ahead, _ = _ahead_behind(target, old.baseline_ref, old.baseline_oid, raw.head)
        if ahead:
            raise GitFailure("这个 worktree 已经有新增提交，不能改派给其他 Agent。")
    _configure_identity(target, agent)
    record = WorktreeMetadata(
        agent.id, module, raw.branch or (old.branch if old else ""),
        old.baseline_ref if old else "", old.baseline_oid if old else raw.head,
        old.created_at if old else time.time_ns(),
    )

    def save(data: dict) -> None:
        data["worktrees"][path_key(target)] = record.encode()

    update_state(repo, save)


def cleanup_worktree(repo: Repository, path: str | Path, *, force: bool = False) -> None:
    target = Path(path)
    rows = list_raw_worktrees(repo)
    raw = next((item for item in rows if path_key(item.path) == path_key(target)), None)
    if raw is None:
        raise GitFailure("这个 worktree 已经不存在。")
    if raw.is_main:
        raise GitFailure("主工作区不能清理。")
    state = Repository.open(target).state()
    if state.changes and not force:
        raise GitFailure("worktree 还有未提交改动，拒绝清理。")
    main = rows[0]
    merged = _run(main.path, "merge-base", "--is-ancestor", raw.head or "HEAD", main.head or "HEAD",
                  allowed=(0, 1, 128))
    if merged.code and not force:
        raise GitFailure("分支尚未合并到主工作区，拒绝清理。")
    _run(main.path, "worktree", "remove", *(["--force"] if force else []), str(target), write=True,
         purpose="无法清理 worktree。")
    if raw.branch:
        _run(main.path, "branch", "-D" if force else "-d", "--", raw.branch, allowed=(0, 1, 128), write=True)

    def save(data: dict) -> None:
        data["worktrees"].pop(path_key(target), None)

    update_state(repo, save)


def sync_identities(repo: Repository, profile: Collaborators) -> None:
    agents = {agent.id.casefold(): agent for agent in profile.agents}
    for key, meta in metadata_map(repo).items():
        if not meta.agent_id:
            continue
        agent = agents.get(meta.agent_id.casefold())
        if agent is None:
            continue
        path = Path(key)
        if path.exists():
            _configure_identity(path, agent)


def remove_agent_assignments(repo: Repository, agent_id: str) -> int:
    changed = 0
    agents = metadata_map(repo)
    for key, meta in agents.items():
        if meta.agent_id.casefold() != agent_id.casefold():
            continue
        path = Path(key)
        if path.exists():
            _clear_identity(path)
        changed += 1

    def save(data: dict) -> None:
        for key, value in data["worktrees"].items():
            if isinstance(value, dict) and str(value.get("agent_id", "")).casefold() == agent_id.casefold():
                value["agent_id"] = ""

    if changed:
        update_state(repo, save)
    return changed
