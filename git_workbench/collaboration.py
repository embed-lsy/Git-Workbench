from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from .gitrepo import Commit, CommitActivity


DEFAULT_AGENT_NAMES = ("ChatGPT", "DeepSeek", "Trae", "ZCode")
FIXED_ROLES = ("mine", "other", "unknown")
FIXED_ROLE_NAMES = {"mine": "我的", "other": "其他", "unknown": "待归类"}
FIXED_ROLE_COLORS = {"mine": "#63adff", "other": "#96b0b0", "unknown": "#a0a0a0"}
AGENT_ROLE_COLORS = ("#c29bf2", "#4dd4ba", "#efbf6d", "#ee8b9e", "#6dcfed", "#b4ce84", "#b695f3")


def email_set(addresses: str) -> frozenset[str]:
    return frozenset(value.casefold() for value in re.split(r"[\s,，;；]+", addresses.strip()) if value)


def agent_key(agent_id: str) -> str:
    return f"agent:{agent_id}"


def is_agent_key(role: str) -> bool:
    return isinstance(role, str) and role.startswith("agent:")


def unique_id(name: str, taken) -> str:
    base = re.sub(r"\W+", "-", name).strip("-").casefold() or "agent"
    candidate, step = base, 2
    while candidate in taken:
        candidate = f"{base}-{step}"
        step += 1
    return candidate


def default_agents() -> tuple[Agent, ...]:
    taken: set[str] = set()
    agents = []
    for name in DEFAULT_AGENT_NAMES:
        identity = unique_id(name, taken)
        taken.add(identity)
        agents.append(Agent(identity, name))
    return tuple(agents)


@dataclass(frozen=True)
class Agent:
    id: str
    name: str
    emails: frozenset[str] = frozenset()
    marker: str = ""

    def __post_init__(self):
        addresses = self.emails if isinstance(self.emails, str) else " ".join(self.emails)
        object.__setattr__(self, "id", self.id.strip())
        object.__setattr__(self, "name", self.name.strip() or "Agent")
        object.__setattr__(self, "emails", email_set(addresses))
        object.__setattr__(self, "marker", self.marker.strip())


@dataclass(frozen=True)
class Collaborators:
    mine: frozenset[str] = frozenset()
    agents: tuple[Agent, ...] = ()
    overrides: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "agents", tuple(self.agents))

    def role_order(self) -> tuple[str, ...]:
        return ("mine", *(agent_key(agent.id) for agent in self.agents), "other", "unknown")

    def agent_for(self, role: str) -> Agent | None:
        if not is_agent_key(role):
            return None
        wanted = role.removeprefix("agent:")
        return next((agent for agent in self.agents if agent.id == wanted), None)

    def role_name(self, role: str) -> str:
        agent = self.agent_for(role)
        return agent.name if agent else FIXED_ROLE_NAMES.get(role, role)

    def role_color(self, role: str) -> str:
        agent = self.agent_for(role)
        if agent is None:
            return FIXED_ROLE_COLORS.get(role, "#a0a0a0")
        return AGENT_ROLE_COLORS[self.agents.index(agent) % len(AGENT_ROLE_COLORS)]

    def role(self, commit: Commit) -> str:
        if commit.oid in self.overrides:
            role = self.overrides[commit.oid]
            # Overrides pointing at a removed agent fall through to normal matching.
            if role in FIXED_ROLES or self.agent_for(role) is not None:
                return role
        message = (commit.message or commit.subject).strip().casefold()
        marked = tuple(agent for agent in self.agents if agent.marker and agent.marker.casefold() in message)
        if len(marked) == 1:
            return agent_key(marked[0].id)
        if marked:
            trailing = tuple(agent for agent in marked if message.endswith("\n\n" + agent.marker.casefold()))
            return agent_key(trailing[0].id) if len(trailing) == 1 else "unknown"
        email = commit.email.casefold()
        if not email:
            return "unknown"
        roles = self.email_roles(email)
        if roles:
            return roles[0] if len(roles) == 1 else "unknown"
        configured = bool(self.mine) or any(agent.emails or agent.marker for agent in self.agents)
        return "other" if configured else "unknown"

    def email_roles(self, email: str) -> tuple[str, ...]:
        email = email.casefold()
        matching = tuple(agent_key(agent.id) for agent in self.agents if email in agent.emails)
        return ("mine", *matching) if email in self.mine else matching

    def encode(self) -> str:
        return json.dumps({
            "mine": sorted(self.mine),
            "agents": [{"id": agent.id, "name": agent.name, "emails": sorted(agent.emails), "marker": agent.marker}
                       for agent in self.agents],
            "overrides": self.overrides,
        }, ensure_ascii=False)

    @classmethod
    def decode(cls, value: str) -> Collaborators:
        try:
            data = json.loads(value)
            if not isinstance(data, dict) or ("agents" not in data and "agent" not in data):
                return cls(agents=default_agents())
            mine = email_set(" ".join(data["mine"]))
            saved_overrides = dict(data["overrides"])
        except (ValueError, KeyError, AttributeError, TypeError):
            return cls(agents=default_agents())
        if "agents" in data:
            agents, taken = [], set()
            try:
                for item in data["agents"]:
                    agent = Agent(item["id"], item["name"], item["emails"], item["marker"])
                    agent = replace(agent, id=unique_id(agent.id or agent.name, taken))
                    taken.add(agent.id)
                    agents.append(agent)
            except (KeyError, AttributeError, TypeError):
                return cls(agents=default_agents())
            known = {agent_key(agent.id) for agent in agents}
            overrides = {oid: role for oid, role in saved_overrides.items()
                         if role in FIXED_ROLES or role in known}
            return cls(mine, tuple(agents), overrides)
        # Profiles saved before agents got names: one unnamed agent shared all emails and markers.
        try:
            agent = Agent("agent", "Agent", data["agent"], data["marker"])
        except (KeyError, AttributeError, TypeError):
            return cls(agents=default_agents())
        if agent.emails or agent.marker or "agent" in saved_overrides.values():
            agents = (agent, *default_agents())
            overrides = {oid: (agent_key(agent.id) if role == "agent" else role)
                         for oid, role in saved_overrides.items() if role in FIXED_ROLES or role == "agent"}
        else:
            agents = default_agents()
            overrides = {oid: role for oid, role in saved_overrides.items() if role in FIXED_ROLES}
        return cls(mine, agents, overrides)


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
    roles: tuple[str, ...] = ()
    start: str = ""
    end: str = ""


def module_name(path: str) -> str:
    return path.split("/", 1)[0] if "/" in path else "根目录"


def activity_report(data: tuple[CommitActivity, ...], profile: Collaborators, start: str, end: str) -> ActivityReport:
    ordered = sorted(data, key=lambda item: item.commit.date, reverse=True)
    roles = profile.role_order()
    entries = tuple(ActivityEntry(item, profile.role(item.commit)) for item in ordered)
    merges = tuple(entry for entry in entries if len(entry.activity.commit.parents) > 1)
    ordinary = tuple(entry for entry in entries if len(entry.activity.commit.parents) < 2)
    modules = defaultdict(lambda: defaultdict(list))
    weeks = defaultdict(lambda: defaultdict(list))
    totals = dict.fromkeys(roles, 0)
    touched = {role: set() for role in roles}
    for entry in ordinary:
        day = date.fromisoformat(entry.activity.commit.date)
        monday = day - timedelta(days=day.weekday())
        weeks[monday.isoformat()][entry.role].append(entry)
        totals[entry.role] += 1
        touched[entry.role].update(entry.activity.files)
        for folder in {module_name(path) for path in entry.activity.files}:
            modules[folder][entry.role].append(entry)
    agent_files: set[str] = set()
    for role in roles:
        if is_agent_key(role):
            agent_files |= touched[role]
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
                          totals, len(touched["mine"] & agent_files), roles, start, end)


def week_bounds(week: str, start: str = "", end: str = "") -> tuple[date, date]:
    first = date.fromisoformat(week)
    last = first + timedelta(days=6)
    if start:
        first = max(first, date.fromisoformat(start))
    if end:
        last = min(last, date.fromisoformat(end))
    return first, last
