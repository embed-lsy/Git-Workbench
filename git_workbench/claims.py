from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .collaboration import Collaborators
from .gitrepo import FileChange, GitFailure, Repository, WorkState
from .local_state import load_state, path_key, update_state
from .worktrees import primary_root


from .i18n import tr
@dataclass(frozen=True)
class Claim:
    path: str
    agent_id: str
    branch: str
    kind: str
    sha256: str = ""
    workspace: str = ""

    def encode(self) -> dict:
        return {
            "path": self.path,
            "agent_id": self.agent_id,
            "branch": self.branch,
            "kind": self.kind,
            "sha256": self.sha256,
            "workspace": self.workspace,
        }

    @classmethod
    def decode(cls, data: dict) -> Claim:
        return cls(
            str(data.get("path", "")),
            str(data.get("agent_id", "")),
            str(data.get("branch", "")),
            str(data.get("kind", "")),
            str(data.get("sha256", "")),
            str(data.get("workspace", "")),
        )


@dataclass(frozen=True)
class ClaimResolution:
    agent_id: str | None = None
    error: str = ""


def normalize_repo_path(repo: Repository, value: str | Path, base: str | Path | None = None) -> str:
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = Path(base or repo.root) / candidate
    root = repo.root.resolve()
    resolved = candidate.resolve(strict=False)
    try:
        relative = resolved.relative_to(root)
    except ValueError as error:
        raise GitFailure(tr("路径不在当前仓库内：{0}", value)) from error
    if not relative.parts:
        raise GitFailure(tr("请填写具体文件路径，不能登记仓库根目录。"))
    return PurePosixPath(*relative.parts).as_posix()


def _file_state(path: Path) -> tuple[str, str]:
    if not path.exists():
        return "missing", ""
    if not path.is_file():
        raise GitFailure(tr("只能登记文件，不能登记目录：{0}", path.name))
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 128), b""):
            digest.update(chunk)
    return "present", digest.hexdigest()


class ClaimStore:
    def __init__(self, repo: Repository, profile: Collaborators):
        self.repo = repo
        self.profile = profile

    def _agent(self, agent_id: str):
        wanted = agent_id.strip().casefold()
        agent = next((item for item in self.profile.agents if item.id.casefold() == wanted), None)
        if agent is None:
            raise GitFailure(tr("找不到 Agent：{0}。", agent_id or '未填写'))
        return agent

    def _current(self, state: WorkState | None = None) -> tuple[str, str, tuple[FileChange, ...]]:
        if state is None:
            state = self.repo.state()
        if not state.head.branch:
            raise GitFailure(tr("请先切换到本地任务分支，再登记文件。"))
        return state.head.branch, path_key(self.repo.root), state.changes

    def _require_primary(self) -> None:
        if path_key(self.repo.root) != path_key(primary_root(self.repo)):
            raise GitFailure(tr("独立 worktree 会自动使用所属 Agent，不需要逐文件登记。"))

    def claim(self, agent_id: str, paths: list[str] | tuple[str, ...]) -> tuple[Claim, ...]:
        self._require_primary()
        agent = self._agent(agent_id)
        if not paths:
            raise GitFailure(tr("请至少填写一个要登记的文件路径。"))
        branch, workspace, changes = self._current()
        changed_paths = {path for change in changes for path in change.paths}
        records: list[Claim] = []
        for raw in paths:
            relative = normalize_repo_path(self.repo, raw)
            kind, digest = _file_state(self.repo.root / relative)
            if kind == "missing" and relative not in changed_paths:
                raise GitFailure(tr("文件不存在，也不在当前改动中：{0}", relative))
            records.append(Claim(relative, agent.id, branch, kind, digest, workspace))

        def save(data: dict) -> None:
            claims = [Claim.decode(item) for item in data["claims"] if isinstance(item, dict)]
            for record in records:
                owner = next((item for item in claims
                              if item.branch == branch and item.path == record.path
                              and item.workspace == workspace), None)
                if owner is not None and owner.agent_id.casefold() != agent.id.casefold():
                    raise GitFailure(tr("{0} 已登记给 Agent {1}，请先清除原登记。", record.path, owner.agent_id))
                claims = [item for item in claims
                          if not (item.branch == branch and item.path == record.path
                                  and item.workspace == workspace)]
                claims.append(record)
            data["claims"] = [item.encode() for item in claims]

        update_state(self.repo, save)
        return tuple(records)

    def validate_current(self, *, state: WorkState | None = None) -> tuple[tuple[Claim, ...], tuple[str, ...]]:
        stored = [Claim.decode(item) for item in load_state(self.repo)["claims"] if isinstance(item, dict)]
        if not stored:
            return (), ()
        branch, workspace, changes = self._current(state)
        if not any(claim.workspace == workspace and claim.branch == branch for claim in stored):
            return (), ()
        changed_paths = {path for change in changes for path in change.paths}
        active: list[Claim] = []
        invalidated: list[str] = []

        def save(data: dict) -> None:
            kept = []
            for item in data["claims"]:
                if not isinstance(item, dict):
                    continue
                claim = Claim.decode(item)
                if claim.workspace != workspace or claim.branch != branch:
                    kept.append(item)
                    continue
                if claim.path not in changed_paths:
                    invalidated.append(tr("{0} 已没有待提交改动", claim.path))
                    continue
                try:
                    kind, digest = _file_state(self.repo.root / claim.path)
                except GitFailure as error:
                    invalidated.append(f"{claim.path}：{error}")
                    continue
                if kind != claim.kind or digest != claim.sha256:
                    invalidated.append(tr("{0} 的内容或状态已变化", claim.path))
                    continue
                active.append(claim)
                kept.append(item)
            data["claims"] = kept

        update_state(self.repo, save)
        return tuple(active), tuple(invalidated)

    def pending_state(self, *, state: WorkState | None = None) -> tuple[tuple[tuple[str, int], ...], tuple[str, ...]]:
        active, invalidated = self.validate_current(state=state)
        counts: dict[str, int] = {}
        for claim in active:
            counts[claim.agent_id] = counts.get(claim.agent_id, 0) + 1
        order = {agent.id: index for index, agent in enumerate(self.profile.agents)}
        summary = tuple(sorted(counts.items(), key=lambda item: (order.get(item[0], 999), item[0].casefold())))
        return summary, invalidated

    def pending_summary(self) -> tuple[tuple[str, int], ...]:
        return self.pending_state()[0]

    def resolution(self, changes: tuple[FileChange, ...]) -> ClaimResolution:
        active, _ = self.validate_current()
        owners = {claim.path: claim.agent_id for claim in active}
        if not owners:
            return ClaimResolution()
        chosen: set[str] = set()
        unclaimed = False
        for change in changes:
            required = set(change.paths)
            claimed = required & owners.keys()
            if claimed and len(claimed) != len(required):
                return ClaimResolution(error=tr("{0} 只有部分路径有登记，不能自动归属。", change.path))
            if not claimed:
                unclaimed = True
                continue
            chosen.update(owners[path] for path in required)
        if not chosen:
            return ClaimResolution()
        if unclaimed:
            return ClaimResolution(error=tr("选中的文件混有未登记内容，请拆分提交或先清除相关登记。"))
        if len(chosen) != 1:
            return ClaimResolution(error=tr("选中的文件属于多个 Agent，请拆分提交。"))
        return ClaimResolution(agent_id=next(iter(chosen)))

    def clear(self, paths: list[str] | tuple[str, ...] | None = None) -> int:
        branch, workspace, _ = self._current()
        wanted = {normalize_repo_path(self.repo, path) for path in paths} if paths else None
        removed = 0

        def save(data: dict) -> None:
            nonlocal removed
            kept = []
            for item in data["claims"]:
                claim = Claim.decode(item)
                matches = claim.workspace == workspace and claim.branch == branch
                if matches and (wanted is None or claim.path in wanted):
                    removed += 1
                else:
                    kept.append(item)
            data["claims"] = kept

        update_state(self.repo, save)
        return removed

    def clear_committed(self, paths: tuple[str, ...]) -> None:
        stored = [Claim.decode(item) for item in load_state(self.repo)["claims"] if isinstance(item, dict)]
        if not stored:
            return
        branch, workspace, _ = self._current()
        committed = set(paths)
        if not any(claim.workspace == workspace and claim.branch == branch and claim.path in committed
                   for claim in stored):
            return

        def save(data: dict) -> None:
            kept = []
            for item in data["claims"]:
                claim = Claim.decode(item)
                if claim.workspace == workspace and claim.branch == branch and claim.path in committed:
                    continue
                kept.append(item)
            data["claims"] = kept

        update_state(self.repo, save)

    def has_for_agent(self, agent_id: str) -> bool:
        wanted = agent_id.casefold()
        return any(str(item.get("agent_id", "")).casefold() == wanted
                   for item in load_state(self.repo)["claims"] if isinstance(item, dict))

    def remove_agent(self, agent_id: str) -> int:
        wanted = agent_id.casefold()
        removed = 0

        def save(data: dict) -> None:
            nonlocal removed
            kept = []
            for item in data["claims"]:
                if isinstance(item, dict) and str(item.get("agent_id", "")).casefold() == wanted:
                    removed += 1
                else:
                    kept.append(item)
            data["claims"] = kept

        update_state(self.repo, save)
        return removed

    def has_current(self) -> bool:
        claims = load_state(self.repo)["claims"]
        if not claims:
            return False
        branch, workspace, _ = self._current()
        return any(isinstance(item, dict) and str(item.get("branch", "")) == branch
                   and str(item.get("workspace", workspace)) == workspace
                   for item in claims)
