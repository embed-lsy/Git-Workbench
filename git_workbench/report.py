from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .collaboration import ActivityReport, Collaborators, module_name

SCHEMA_VERSION = 1
CALIBER_VERSION = 1
OVERRIDES_SCHEMA_VERSION = 1
CALIBER = (
    "普通提交数（不含合并提交）；按周与一级目录模块统计；跨分支同一提交只计一次；"
    "多行 Assisted-by 的每个参与 Agent 各计 1 次并标注共同提交；不统计行数与文件数。"
)


def audit_payload(report: ActivityReport, profile: Collaborators, scope: dict | None = None, *,
                  generated_at: str | None = None) -> dict:
    role_names = {role: profile.role_name(role) for role in report.roles}
    total = len(report.ordinary)
    commits: list[dict] = []
    unmarked_commits: list[dict] = []
    for entry in report.ordinary:
        commit = entry.activity.commit
        item = {
            "oid": commit.oid,
            "date": commit.date,
            "subject": commit.subject,
            "author": commit.author,
            "roles": [role_names.get(role, role) for role in entry.roles],
            "coauthored": entry.shared,
            "unmarked": entry.unmarked,
            "modules": sorted({module_name(path) for path in entry.activity.files}),
        }
        commits.append(item)
        if entry.unmarked:
            unmarked_commits.append(item)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "caliberVersion": CALIBER_VERSION,
        "generatedAt": generated_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        "scope": {"start": report.start, "end": report.end, **(scope or {})},
        "caliber": CALIBER,
        "roleNames": role_names,
        "totals": {role: report.totals.get(role, 0) for role in report.roles},
        "sharedCommits": report.shared_commits,
        "merges": len(report.merges),
        "unmarked": {
            "count": report.unmarked,
            "total": total,
            "ratio": round(report.unmarked / total, 4) if total else 0.0,
            "commits": unmarked_commits,
        },
        "commits": commits,
    }


def render_markdown(payload: dict) -> str:
    scope = payload["scope"]
    names = payload["roleNames"]
    lines = [
        "# Git 工作台审计报告",
        "",
        f"- 生成时间：{payload['generatedAt']}",
        f"- 统计范围：{scope.get('start', '')} 至 {scope.get('end', '')}；分支：{scope.get('branch', '全部本地分支')}",
        f"- 口径版本：{payload['caliberVersion']}",
        f"- 口径：{payload['caliber']}",
        "",
        "## 各协作者提交数",
        "",
        "| 协作者 | 提交数 |",
        "| --- | ---: |",
    ]
    for role, count in payload["totals"].items():
        lines.append(f"| {names.get(role, role)} | {count} |")

    shared = [item for item in payload["commits"] if item["coauthored"]]
    lines += ["", f"## 共同提交（{len(shared)}）", ""]
    if shared:
        lines += ["| 日期 | 提交 | 参与者 |", "| --- | --- | --- |"]
        for item in shared:
            lines.append(f"| {item['date']} | {item['oid'][:8]} {item['subject']} | {'、'.join(item['roles'])} |")
    else:
        lines.append("无")

    unmarked = payload["unmarked"]
    ratio = round(unmarked["ratio"] * 100)
    lines += ["", f"## 未标记提交（{unmarked['count']} / {unmarked['total']}，{ratio}%）", ""]
    if unmarked["commits"]:
        lines += ["| 日期 | 提交 | 作者 | 当前归属 |", "| --- | --- | --- | --- |"]
        for item in unmarked["commits"]:
            lines.append(
                f"| {item['date']} | {item['oid'][:8]} {item['subject']} | {item['author']} | {'、'.join(item['roles'])} |"
            )
    else:
        lines.append("无")
    lines.append("")
    return "\n".join(lines)


def write_report(payload: dict, directory: str | Path) -> tuple[Path, Path]:
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"git-workbench-report-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    json_path = folder / f"{stem}.json"
    markdown_path = folder / f"{stem}.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    markdown_path.write_text(render_markdown(payload), encoding="utf-8")
    return json_path, markdown_path


def overrides_payload(overrides: dict[str, str]) -> dict:
    return {"schemaVersion": OVERRIDES_SCHEMA_VERSION, "overrides": dict(sorted(overrides.items()))}


def parse_overrides(text: str, allowed_roles) -> dict[str, str]:
    try:
        data = json.loads(text)
    except ValueError as error:
        raise ValueError("归类表不是有效的 JSON。") from error
    if not isinstance(data, dict) or not isinstance(data.get("overrides"), dict):
        raise ValueError("归类表格式无效：缺少 overrides 对象。")
    allowed = set(allowed_roles)
    result: dict[str, str] = {}
    for oid, role in data["overrides"].items():
        if not isinstance(oid, str) or len(oid) != 40 or any(char not in "0123456789abcdef" for char in oid.lower()):
            raise ValueError(f"提交 ID 无效：{oid}")
        if not isinstance(role, str) or role not in allowed:
            raise ValueError(f"未知归类：{role}")
        result[oid.lower()] = role
    return result
