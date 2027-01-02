from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from .gitrepo import Commit, CommitActivity


from .i18n import tr
DEFAULT_AGENT_NAMES = ("ChatGPT", "DeepSeek", "Trae", "ZCode")
FIXED_ROLES = ("mine", "other", "unknown")
FIXED_ROLE_NAMES = {"mine": tr("我的"), "other": tr("其他"), "unknown": tr("待归类")}
FIXED_ROLE_COLORS = {"mine": "#63adff", "other": "#96b0b0", "unknown": "#a0a0a0"}
AGENT_ROLE_COLORS = ("#c29bf2", "#4dd4ba", "#efbf6d", "#ee8b9e", "#6dcfed", "#b4ce84", "#b695f3")
AGENT_TRAILER_RE = re.compile(r"(?im)^Agent:\s*([^\r\n]+?)\s*$")
ASSISTED_BY_RE = re.compile(r"(?im)^Assisted-by:\s*([^\r\n]+?)\s*$")


class AgentTrailerConflict(ValueError):
    pass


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


def agent_trailers(message: str) -> tuple[str, ...]:
    """Return distinct structured Agent trailer values in source order."""
    values: list[str] = []
    seen: set[str] = set()
    for match in AGENT_TRAILER_RE.finditer(message or ""):
        value = match.group(1).strip()
        key = value.casefold()
        if value and key not in seen:
            seen.add(key)
            values.append(value)
    return tuple(values)


def assisted_by_trailers(message: str) -> tuple[tuple[str, str], ...]:
    """Return distinct (display name, model) pairs from Assisted-by trailers in source order."""
    values: list[tuple[str, str]] = []
    seen: set[str] = set()
    for match in ASSISTED_BY_RE.finditer(message or ""):
        raw = match.group(1).strip()
        if not raw:
            continue
        name, _, model = raw.partition(":")
        name, model = name.strip(), model.strip()
        key = f"{name.casefold()}:{model.casefold()}"
        if name and key not in seen:
            seen.add(key)
            values.append((name, model))
    return tuple(values)


def _assisted_by_value(agent_name: str, model: str) -> str:
    name = (agent_name or "").strip()
    model = (model or "").strip()
    if not name or any(char in name for char in "\r\n:<>") or any(ord(char) < 32 for char in name):
        raise ValueError(tr("Agent 显示名无效：不能为空，也不能包含冒号、尖括号或换行。"))
    if any(char in model for char in "\r\n<>") or any(ord(char) < 32 for char in model):
        raise ValueError(tr("模型版本无效：不能包含换行、尖括号或控制字符。"))
    return f"{name}:{model}" if model else name


def append_assisted_by(message: str, agent_name: str, model: str = "", *, legacy_id: str = "") -> str:
    """Append one Assisted-by trailer, rejecting existing conflicting declarations."""
    value = _assisted_by_value(agent_name, model)
    declared = {name.casefold() for name, _model in assisted_by_trailers(message)}
    if declared:
        if declared != {agent_name.strip().casefold()}:
            raise AgentTrailerConflict(tr("提交说明中已经包含其他或冲突的 Assisted-by 标记。"))
        return message
    legacy = {item.casefold() for item in agent_trailers(message)}
    if legacy:
        if legacy_id and legacy == {legacy_id.strip().casefold()}:
            return message
        raise AgentTrailerConflict(tr("提交说明中已经包含其他或冲突的 Agent 标记。"))
    body = (message or "").rstrip()
    line = f"Assisted-by: {value}"
    return f"{body}\n\n{line}" if body else line


@dataclass(frozen=True)
class Agent:
    id: str
    name: str
    emails: frozenset[str] = frozenset()
    marker: str = ""
    primary_email: str = ""
    name_aliases: frozenset[str] = frozenset()

    def __post_init__(self):
        addresses = self.emails if isinstance(self.emails, str) else " ".join(self.emails)
        addresses = email_set(addresses)
        primary = next(iter(email_set(self.primary_email)), "")
        if primary:
            addresses = addresses | {primary}
        elif len(addresses) == 1:
            primary = next(iter(addresses))
        name = self.name.strip() or "Agent"
        raw_aliases = ((self.name_aliases,) if isinstance(self.name_aliases, str) else self.name_aliases)
        aliases = frozenset(
            value.strip() for value in raw_aliases
            if value and value.strip() and value.strip().casefold() != name.casefold()
        )
        object.__setattr__(self, "id", self.id.strip())
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "emails", addresses)
        object.__setattr__(self, "marker", self.marker.strip())
        object.__setattr__(self, "primary_email", primary)
        object.__setattr__(self, "name_aliases", aliases)

    def matches_name(self, value: str) -> bool:
        wanted = value.strip().casefold()
        return wanted == self.name.casefold() or any(wanted == alias.casefold() for alias in self.name_aliases)

    @property
    def email(self) -> str:
        return self.primary_email

    @property
    def aliases(self) -> frozenset[str]:
        return self.emails - ({self.primary_email} if self.primary_email else set())

    @property
    def needs_email_choice(self) -> bool:
        return bool(self.emails) and not self.primary_email

    def with_primary_email(self, email: str) -> Agent:
        chosen = next(iter(email_set(email)), "")
        addresses = self.emails | ({chosen} if chosen else set())
        return replace(self, emails=addresses, primary_email=chosen)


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

    def override_for(self, commit: Commit) -> str | None:
        role = self.overrides.get(commit.oid)
        # Overrides pointing at a removed agent fall through to normal matching.
        if role in FIXED_ROLES or self.agent_for(role) is not None:
            return role
        return None

    def roles(self, commit: Commit) -> tuple[str, ...]:
        """Return every attributed role, in declaration order. Multi-line Assisted-by yields several."""
        override = self.override_for(commit)
        if override is not None:
            return (override,)
        message = commit.message or commit.subject
        assisted = assisted_by_trailers(message)
        if assisted:
            matched: list[Agent] = []
            for name, _model in assisted:
                candidates = tuple(agent for agent in self.agents if agent.matches_name(name))
                if len(candidates) != 1:
                    return ("unknown",)
                if candidates[0] not in matched:
                    matched.append(candidates[0])
            return tuple(agent_key(agent.id) for agent in matched)
        return (self._legacy_role(commit),)

    def role(self, commit: Commit) -> str:
        return self.roles(commit)[0]

    def is_unmarked(self, commit: Commit) -> bool:
        """True when no Assisted-by or legacy Agent trailer and no local override confirms the owner."""
        if self.override_for(commit) is not None:
            return False
        message = commit.message or commit.subject
        if assisted_by_trailers(message) or agent_trailers(message):
            return self.roles(commit) == ("unknown",)
        return self.role(commit) != "mine"

    def _legacy_role(self, commit: Commit) -> str:
        message = (commit.message or commit.subject).strip().casefold()
        trailers = agent_trailers(commit.message or commit.subject)
        if trailers:
            wanted = {value.casefold() for value in trailers}
            if len(wanted) != 1:
                return "unknown"
            matches = tuple(agent for agent in self.agents if agent.id.casefold() in wanted)
            return agent_key(matches[0].id) if len(matches) == 1 else "unknown"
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
            "agents": [{"id": agent.id, "name": agent.name, "email": agent.primary_email,
                        "aliases": sorted(agent.aliases), "marker": agent.marker,
                        "nameAliases": sorted(agent.name_aliases)}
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
                    if "email" in item or "aliases" in item:
                        addresses = email_set(" ".join(item.get("aliases", ())) + " " + item.get("email", ""))
                        agent = Agent(item["id"], item["name"], addresses, item.get("marker", ""),
                                      primary_email=item.get("email", ""),
                                      name_aliases=item.get("nameAliases", ()))
                    else:
                        agent = Agent(item["id"], item["name"], item["emails"], item["marker"],
                                      name_aliases=item.get("nameAliases", ()))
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
    roles: tuple[str, ...] = ()
    unmarked: bool = False

    def __post_init__(self):
        if not self.roles:
            object.__setattr__(self, "roles", (self.role,))

    @property
    def shared(self) -> bool:
        return len(self.roles) > 1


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
    shared_commits: int = 0
    unmarked: int = 0


def module_name(path: str) -> str:
    return path.split("/", 1)[0] if "/" in path else tr("根目录")


def activity_report(data: tuple[CommitActivity, ...], profile: Collaborators, start: str, end: str) -> ActivityReport:
    ordered = sorted(data, key=lambda item: item.commit.date, reverse=True)
    roles = profile.role_order()
    entries = []
    for item in ordered:
        attributed = profile.roles(item.commit)
        entries.append(ActivityEntry(item, attributed[0], attributed, profile.is_unmarked(item.commit)))
    entries = tuple(entries)
    merges = tuple(entry for entry in entries if len(entry.activity.commit.parents) > 1)
    ordinary = tuple(entry for entry in entries if len(entry.activity.commit.parents) < 2)
    modules = defaultdict(lambda: defaultdict(list))
    weeks = defaultdict(lambda: defaultdict(list))
    totals = dict.fromkeys(roles, 0)
    touched = {role: set() for role in roles}
    for entry in ordinary:
        day = date.fromisoformat(entry.activity.commit.date)
        monday = day - timedelta(days=day.weekday())
        folders = {module_name(path) for path in entry.activity.files}
        for role in entry.roles:
            weeks[monday.isoformat()][role].append(entry)
            totals[role] += 1
            touched[role].update(entry.activity.files)
            for folder in folders:
                modules[folder][role].append(entry)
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

    folders = sorted(modules, key=lambda name: (
        -len({entry.activity.commit.oid for rows in modules[name].values() for entry in rows}), name.casefold(),
    ))
    shared_commits = sum(1 for entry in ordinary if entry.shared)
    unmarked = sum(1 for entry in ordinary if entry.unmarked)
    return ActivityReport(ordinary, merges, groups(weeks, sorted(weeks)), groups(modules, folders),
                          totals, len(touched["mine"] & agent_files), roles, start, end,
                          shared_commits, unmarked)


def week_bounds(week: str, start: str = "", end: str = "") -> tuple[date, date]:
    first = date.fromisoformat(week)
    last = first + timedelta(days=6)
    if start:
        first = max(first, date.fromisoformat(start))
    if end:
        last = min(last, date.fromisoformat(end))
    return first, last
