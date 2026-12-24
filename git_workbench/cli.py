from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .claims import ClaimStore
from .collaboration import Collaborators
from .committing import attributed_message, clear_committed_claims, commit_context
from .gitrepo import CommitAuthor, GitFailure, Repository


def load_profile():
    from PySide6.QtCore import QSettings

    custom = os.environ.get("GIT_WORKBENCH_SETTINGS", "")
    settings = QSettings(custom, QSettings.Format.IniFormat) if custom else QSettings("GitWorkbench", "GitWorkbench")
    value = settings.value("collaborators/profile", "", type=str)
    return Collaborators.decode(value)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="git workbench", description="Git Workbench 命令行工具")
    commands = parser.add_subparsers(dest="command", required=True)

    collaborators = commands.add_parser("collaborators", help="读取本机保存的协作者配置")
    collaborators.add_argument("--json", action="store_true", help="输出 JSON")
    collaborators.add_argument("--agent", default="", help="只查询指定 Agent ID")

    claim = commands.add_parser("claim", help="登记当前主工作区中由 Agent 完成的文件")
    claim.add_argument("--agent", required=True, help="Agent ID")
    claim.add_argument("--path", action="append", required=True, help="文件路径，可重复传入")

    commit = commands.add_parser("commit", help="提交已暂存文件并自动写入 Agent 标记")
    commit.add_argument("-m", "--message", required=True, help="提交说明")
    return parser


def _collaborators(args, profile: Collaborators) -> int:
    agents = profile.agents
    if args.agent:
        wanted = args.agent.strip().casefold()
        agents = tuple(agent for agent in agents if agent.id.casefold() == wanted)
        if not agents:
            raise GitFailure(f"找不到 Agent：{args.agent}")
    payload = {
        "schemaVersion": 1,
        "agents": [
            {"id": agent.id, "name": agent.name, "email": agent.primary_email, "marker": agent.marker}
            for agent in agents
        ],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for item in payload["agents"]:
            print(f"{item['id']}\t{item['name']}\t{item['email'] or '-'}")
    return 0


def _claim(args, profile: Collaborators) -> int:
    repo = Repository.open(Path.cwd())
    paths = [str(Path(path).absolute()) for path in args.path]
    records = ClaimStore(repo, profile).claim(args.agent, paths)
    for record in records:
        print(f"已登记 {record.path} -> {record.agent_id}（{record.branch}）")
    return 0


def _commit(args, profile: Collaborators) -> int:
    repo = Repository.open(Path.cwd())
    changes = repo.staged_changes()
    if not changes:
        raise GitFailure("没有已暂存的文件。请先用 git add 暂存要提交的文件。")
    context = commit_context(repo, profile, changes)
    if context.error:
        raise GitFailure(context.error)
    message = attributed_message(args.message, context.agent)
    author = CommitAuthor(context.agent.name, context.agent.primary_email) if context.agent else None
    result = repo.commit_staged(message, author=author)
    if context.agent and context.automatic:
        clear_committed_claims(repo, profile, changes)
        print(f"已提交并登记为 Agent {context.agent.id}")
    else:
        print("已按用户本人提交")
    if result.output:
        print(result.output)
    return 0


def main(argv: list[str] | None = None, profile_loader=None) -> int:
    args = _parser().parse_args(argv)
    try:
        profile = (profile_loader or load_profile)()
        if args.command == "collaborators":
            return _collaborators(args, profile)
        if args.command == "claim":
            return _claim(args, profile)
        return _commit(args, profile)
    except (GitFailure, ValueError, OSError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
