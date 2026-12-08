from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from .gitrepo import Commit, CommitActivity


ROLES = ("mine", "agent", "other", "unknown")
ROLE_NAMES = {"mine": "我的", "agent": "Agent", "other": "其他", "unknown": "待归类"}
ROLE_COLORS = {"mine": "#63adff", "agent": "#c29bf2", "other": "#96b0b0", "unknown": "#a0a0a0"}


def email_set(addresses: str) -> frozenset[str]:
    return frozenset(value.casefold() for value in re.split(r"[\s,，;；]+", addresses.strip()) if value)


@dataclass(frozen=True)
class Collaborators:
    mine: frozenset[str] = frozenset()
    agent: frozenset[str] = frozenset()
    marker: str = ""
    overrides: dict[str, str] = field(default_factory=dict)

    def role(self, commit: Commit) -> str:
        if commit.oid in self.overrides:
            return self.overrides[commit.oid]
        if self.marker and self.marker.casefold() in (commit.message or commit.subject).casefold():
            return "agent"
        email = commit.email.casefold()
        if not email or (email in self.mine and email in self.agent):
            return "unknown"
        if email in self.mine:
            return "mine"
        if email in self.agent:
            return "agent"
        return "other" if self.mine or self.agent else "unknown"

    def encode(self) -> str:
        return json.dumps({"mine": sorted(self.mine), "agent": sorted(self.agent),
                           "marker": self.marker, "overrides": self.overrides}, ensure_ascii=False)

    @classmethod
    def decode(cls, value: str) -> Collaborators:
        try:
            data = json.loads(value)
            return cls(
                email_set(" ".join(data["mine"])), email_set(" ".join(data["agent"])),
                data["marker"].strip(),
                {oid: role for oid, role in data["overrides"].items() if role in ROLES},
            )
        except (ValueError, KeyError, AttributeError, TypeError):
            return cls()


@dataclass(frozen=True)
class ActivityEntry:
    activity: CommitActivity
    role: str


@dataclass(frozen=True)
class ActivityReport:
    ordinary: tuple[ActivityEntry, ...]
    merges: tuple[ActivityEntry, ...]
    weeks: tuple[tuple[str, dict[str, tuple[ActivityEntry, ...]]], ...]
    modules: tuple[tuple[str, dict[str, tuple[ActivityEntry, ...]]], ...]
    totals: dict[str, int]
    shared_files: int


def module_name(path: str) -> str:
    return path.split("/", 1)[0] if "/" in path else "根目录"


def activity_report(data: tuple[CommitActivity, ...], profile: Collaborators, start: str, end: str) -> ActivityReport:
    ordered = sorted(data, key=lambda item: item.commit.date, reverse=True)
    entries = tuple(ActivityEntry(item, profile.role(item.commit)) for item in ordered)
    merges = tuple(entry for entry in entries if len(entry.activity.commit.parents) > 1)
    ordinary = tuple(entry for entry in entries if len(entry.activity.commit.parents) < 2)
    modules = defaultdict(lambda: defaultdict(list))
    weeks = defaultdict(lambda: defaultdict(list))
    totals = dict.fromkeys(ROLES, 0)
    touched = {role: set() for role in ROLES}
    for entry in ordinary:
        day = date.fromisoformat(entry.activity.commit.date)
        monday = day - timedelta(days=day.weekday())
        weeks[monday.isoformat()][entry.role].append(entry)
        totals[entry.role] += 1
        touched[entry.role].update(entry.activity.files)
        for folder in {module_name(path) for path in entry.activity.files}:
            modules[folder][entry.role].append(entry)
    if start:
        first = date.fromisoformat(start)
        monday = first - timedelta(days=first.weekday())
        while monday.isoformat() <= end:
            weeks[monday.isoformat()]
            monday += timedelta(days=7)

    def groups(values, keys):
        return tuple((key, {role: tuple(rows) for role, rows in values[key].items()}) for key in keys)

    folders = sorted(modules, key=lambda name: (-sum(map(len, modules[name].values())), name.casefold()))
    return ActivityReport(ordinary, merges, groups(weeks, sorted(weeks)), groups(modules, folders),
                          totals, len(touched["mine"] & touched["agent"]))
