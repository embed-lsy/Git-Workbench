from __future__ import annotations

from dataclasses import dataclass

from .claims import ClaimStore
from .collaboration import Agent, Collaborators, append_agent_trailer
from .gitrepo import FileChange, GitFailure, Repository
from .worktrees import metadata_for


@dataclass(frozen=True)
class CommitContext:
    agent: Agent | None = None
    automatic: bool = False
    error: str = ""
    pending: tuple[tuple[str, int], ...] = ()


def commit_context(repo: Repository, profile: Collaborators,
                   changes: tuple[FileChange, ...]) -> CommitContext:
    metadata = metadata_for(repo, repo.root)
    if metadata is not None and metadata.agent_id:
        agent = next((item for item in profile.agents
                      if item.id.casefold() == metadata.agent_id.casefold()), None)
        if agent is None:
            return CommitContext(error=f"worktree 所属 Agent「{metadata.agent_id}」已不在协作者名单中。")
        if not agent.primary_email:
            return CommitContext(error=f"Agent「{agent.name}」缺少正式邮箱。")
        return CommitContext(agent=agent, automatic=True)
    store = ClaimStore(repo, profile)
    resolution = store.resolution(changes)
    if resolution.error:
        return CommitContext(error=resolution.error, pending=store.pending_summary())
    if resolution.agent_id:
        agent = next((item for item in profile.agents
                      if item.id.casefold() == resolution.agent_id.casefold()), None)
        if agent is None:
            return CommitContext(error=f"登记指向的 Agent「{resolution.agent_id}」已不存在。")
        return CommitContext(agent=agent, automatic=True, pending=store.pending_summary())
    return CommitContext(pending=store.pending_summary())


def attributed_message(message: str, agent: Agent | None) -> str:
    if agent is None:
        return message
    try:
        return append_agent_trailer(message, agent.id)
    except ValueError as error:
        raise GitFailure(str(error)) from error


def clear_committed_claims(repo: Repository, profile: Collaborators,
                           changes: tuple[FileChange, ...]) -> None:
    metadata = metadata_for(repo, repo.root)
    if metadata is not None and metadata.agent_id:
        return
    paths = tuple(dict.fromkeys(path for change in changes for path in change.paths))
    ClaimStore(repo, profile).clear_committed(paths)
