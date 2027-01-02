from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from .claims import ClaimStore
from .collaboration import Collaborators, activity_report
from .committing import attributed_message, clear_committed_claims, commit_context
from .gitrepo import GitFailure, Repository
from .report import audit_payload, write_report
from .worktrees import metadata_for


from .i18n import tr
def load_profile():
    from PySide6.QtCore import QSettings

    custom = os.environ.get("GIT_WORKBENCH_SETTINGS", "")
    settings = QSettings(custom, QSettings.Format.IniFormat) if custom else QSettings("GitWorkbench", "GitWorkbench")
    value = settings.value("collaborators/profile", "", type=str)
    return Collaborators.decode(value)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="git workbench", description=tr("Git Workbench 命令行工具"))
    commands = parser.add_subparsers(dest="command", required=True)

    collaborators = commands.add_parser("collaborators", help=tr("读取本机保存的协作者配置"))
    collaborators.add_argument("--json", action="store_true", help=tr("输出 JSON"))
    collaborators.add_argument("--agent", default="", help=tr("只查询指定 Agent ID"))
    collaborators.add_argument("--current", action="store_true", help=tr("读取当前 worktree 所属的 Agent"))

    claim = commands.add_parser("claim", help=tr("登记当前主工作区中由 Agent 完成的文件"))
    claim.add_argument("--agent", required=True, help="Agent ID")
    claim.add_argument("--path", action="append", required=True, help=tr("文件路径，可重复传入"))

    commit = commands.add_parser("commit", help=tr("提交已暂存文件并写入 Assisted-by 标记"))
    commit.add_argument("-m", "--message", required=True, help=tr("提交说明"))
    commit.add_argument("--model", default="", help=tr("当前 Agent 使用的模型版本，可省略"))

    report = commands.add_parser("report", help=tr("导出归属审计报告（JSON 与 Markdown）"))
    report.add_argument("--days", type=int, default=30, help=tr("统计最近多少天，默认 30"))
    report.add_argument("--branch", default="", help=tr("只统计指定本地分支，默认全部本地分支"))
    report.add_argument("--output", default=".", help=tr("报告输出目录，默认当前目录"))

    serve = commands.add_parser("serve", help=tr("启动编辑器扩展使用的 JSON 行侧车服务"))
    serve.add_argument("--repo", default="", help=tr("启动时加载的仓库路径"))
    return parser


def _agent_payload(agent) -> dict:
    return {"id": agent.id, "name": agent.name, "email": agent.primary_email, "marker": agent.marker}


def _collaborators(args, profile: Collaborators) -> int:
    if args.current:
        repo = Repository.open(Path.cwd())
        metadata = metadata_for(repo, repo.root)
        agent = None
        if metadata is not None and metadata.agent_id:
            wanted = metadata.agent_id.casefold()
            agent = next((item for item in profile.agents if item.id.casefold() == wanted), None)
        payload = {"schemaVersion": 1, "agent": _agent_payload(agent) if agent else None}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(agent.id if agent else "")
        return 0
    agents = profile.agents
    if args.agent:
        wanted = args.agent.strip().casefold()
        agents = tuple(agent for agent in agents if agent.id.casefold() == wanted)
        if not agents:
            raise GitFailure(tr("找不到 Agent：{0}", args.agent))
    payload = {"schemaVersion": 1, "agents": [_agent_payload(agent) for agent in agents]}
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
        print(tr("已登记 {0} -> {1}（{2}）", record.path, record.agent_id, record.branch))
    return 0


def _commit(args, profile: Collaborators) -> int:
    repo = Repository.open(Path.cwd())
    changes = repo.staged_changes()
    if not changes:
        raise GitFailure(tr("没有已暂存的文件。请先用 git add 暂存要提交的文件。"))
    context = commit_context(repo, profile, changes)
    if context.error:
        raise GitFailure(context.error)
    message = attributed_message(args.message, context.agent, args.model)
    result = repo.commit_staged(message)
    if context.agent and context.automatic:
        clear_committed_claims(repo, profile, changes)
        print(tr("已提交并标记为 Agent {0}", context.agent.id))
    else:
        print(tr("已按用户本人提交"))
    if result.output:
        print(result.output)
    return 0


def _report(args, profile: Collaborators) -> int:
    if args.days < 1:
        raise GitFailure(tr("统计天数必须大于 0。"))
    repo = Repository.open(Path.cwd())
    branches = repo.snapshot(None, 1).branches
    if args.branch:
        matches = [branch for branch in branches if branch.name == args.branch or branch.ref == args.branch]
        if not matches:
            raise GitFailure(tr("找不到本地分支：{0}", args.branch))
        tips = tuple(sorted({branch.oid for branch in matches}))
        branch_label = matches[0].name
    else:
        tips = tuple(sorted({branch.oid for branch in branches}))
        branch_label = tr("全部本地分支")
    if not tips:
        raise GitFailure(tr("当前仓库还没有提交。"))
    end = date.today()
    start = end - timedelta(days=args.days - 1)
    entries = repo.commit_activity(tips, start.isoformat(), end.isoformat())
    report = activity_report(entries, profile, start.isoformat(), end.isoformat())
    payload = audit_payload(report, profile, {"days": args.days, "branch": branch_label})
    paths = write_report(payload, args.output)
    print(tr("已导出审计报告："))
    for path in paths:
        print(path)
    return 0


def main(argv: list[str] | None = None, profile_loader=None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "serve":
        from .serve import main as serve_main

        return serve_main(["--repo", args.repo] if args.repo else [])
    try:
        profile = (profile_loader or load_profile)()
        if args.command == "collaborators":
            return _collaborators(args, profile)
        if args.command == "claim":
            return _claim(args, profile)
        if args.command == "report":
            return _report(args, profile)
        return _commit(args, profile)
    except (GitFailure, ValueError, OSError) as error:
        print(tr("错误：{0}", error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
