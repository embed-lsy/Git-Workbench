from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QSettings

from .collaboration import Collaborators


def project_path_key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _settings_key(path: str | Path) -> str:
    return hashlib.sha256(os.fsencode(project_path_key(path))).hexdigest()


_SHARED_COLLABORATORS = "collaborators/profile"


@dataclass(frozen=True)
class RecentProject:
    path: Path
    opened_at: int
    remote: str = ""


class RecentProjects:
    def __init__(self, settings: QSettings | None = None):
        self.settings = settings
        self._projects: dict[str, RecentProject] = {}
        self._collaborators: dict[str, Collaborators] = {}
        self._shared_collaborators: Collaborators | None = None
        self._load()

    @property
    def entries(self) -> tuple[RecentProject, ...]:
        return tuple(sorted(self._projects.values(), key=lambda entry: entry.opened_at, reverse=True))

    def _load(self) -> None:
        if self.settings is None:
            return
        self.settings.sync()
        self.settings.beginGroup("projects")
        try:
            for group in self.settings.childGroups():
                path = Path(self.settings.value(f"{group}/path", "", type=str))
                if not path.is_absolute():
                    continue
                try:
                    opened = int(self.settings.value(f"{group}/opened", "0", type=str))
                except ValueError:
                    continue
                remote = self.settings.value(f"{group}/remote", "", type=str)
                self._projects[_settings_key(path)] = RecentProject(path, opened, remote)
        finally:
            self.settings.endGroup()
        value = self.settings.value(_SHARED_COLLABORATORS, "", type=str)
        if value:
            self._shared_collaborators = replace(Collaborators.decode(value), overrides={})
            return
        # Profiles saved by older versions lived under each project. Promote the most
        # recently opened saved profile so it is immediately reusable in other projects.
        for project in self.entries:
            value = self.settings.value(f"projects/{_settings_key(project.path)}/collaborators", "", type=str)
            if value:
                self._shared_collaborators = replace(Collaborators.decode(value), overrides={})
                self.settings.setValue(_SHARED_COLLABORATORS, self._shared_collaborators.encode())
                self.settings.sync()
                break

    def _sync(self) -> bool:
        if self.settings is None:
            return True
        self.settings.sync()
        return self.settings.status() == QSettings.Status.NoError

    def remember(self, folder: str | Path) -> bool:
        path = Path(os.path.abspath(folder))
        key = _settings_key(path)
        opened = time.time_ns()
        self._projects[key] = RecentProject(path, opened, self.remote_for(path))
        if self.settings is not None:
            prefix = f"projects/{key}"
            self.settings.setValue(f"{prefix}/path", str(path))
            self.settings.setValue(f"{prefix}/opened", str(opened))
        return self._sync()

    def remote_for(self, folder: str | Path) -> str:
        key = _settings_key(folder)
        entry = self._projects.get(key)
        initial = entry.remote if entry else ""
        if self.settings is not None:
            return self.settings.value(f"projects/{key}/remote", initial, type=str)
        return initial

    def remember_remote(self, folder: str | Path, remote: str) -> bool:
        key = _settings_key(folder)
        entry = self._projects.get(key) or RecentProject(Path(os.path.abspath(folder)), 0)
        self._projects[key] = replace(entry, remote=remote)
        if self.settings is not None:
            self.settings.setValue(f"projects/{key}/remote", remote)
        return self._sync()

    def collaborators_for(self, folder: str | Path) -> Collaborators:
        key = _settings_key(folder)
        if key not in self._collaborators:
            value = self.settings.value(f"projects/{key}/collaborators", "", type=str) if self.settings is not None else ""
            self._collaborators[key] = Collaborators.decode(value)
        project = self._collaborators[key]
        shared = self._shared_collaborators
        if shared is None:
            return project
        roles = set(shared.role_order())
        overrides = {oid: role for oid, role in project.overrides.items() if role in roles}
        return replace(shared, overrides=overrides)

    def author_email_choices(self) -> tuple[list[str], list[str]]:
        mine, agent = set(), set()
        profiles = ([self._shared_collaborators] if self._shared_collaborators is not None
                    else [self.collaborators_for(project.path) for project in self._projects.values()])
        for profile in profiles:
            mine.update(profile.mine)
            for configured in profile.agents:
                agent.update(configured.emails)
        return sorted(mine), sorted(agent)

    def remember_collaborators(self, folder: str | Path, profile: Collaborators) -> bool:
        key = _settings_key(folder)
        self._collaborators[key] = profile
        self._shared_collaborators = replace(profile, overrides={})
        if self.settings is not None:
            self.settings.setValue(_SHARED_COLLABORATORS, self._shared_collaborators.encode())
            self.settings.setValue(f"projects/{key}/collaborators", profile.encode())
        return self._sync()
