"""Checks for published Git Workbench releases.

Only the latest release metadata is requested when the user explicitly starts a check;
no repository data is sent. The release feed must return GitHub/Gitee style JSON with
at least `tag_name` and optionally `html_url`, `name` and `body`.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .i18n import tr
from .version import __version__

UPDATE_FEED_ENV = "GIT_WORKBENCH_UPDATE_FEED"
RELEASE_FEEDS = (
    "https://api.github.com/repos/embed-lsy/Git-Workbench/releases/latest",
    "https://gitee.com/api/v5/repos/asd-ada/git-workbench/releases/latest",
)
MAX_FEED_BYTES = 512 * 1024
UPDATE_FREQUENCIES = ("daily", "weekly", "monthly", "never")
_FREQUENCY_SECONDS = {
    "daily": 24 * 60 * 60,
    "weekly": 7 * 24 * 60 * 60,
    "monthly": 30 * 24 * 60 * 60,
    "never": 0,
}


class UpdateCheckError(Exception):
    """Raised when no release feed can be read."""


@dataclass(frozen=True)
class UpdateInfo:
    current: str
    latest: str
    available: bool
    url: str = ""
    notes: str = ""


def _version_key(value: str) -> tuple[int, ...]:
    match = re.match(r"^[vV]?(\d+(?:\.\d+)*)", value.strip())
    if not match:
        raise ValueError(f"invalid version: {value!r}")
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer(latest: str, current: str) -> bool:
    """Whether `latest` is a higher numeric version than `current`."""
    left = _version_key(latest)
    right = _version_key(current)
    width = max(len(left), len(right))
    return left + (0,) * (width - len(left)) > right + (0,) * (width - len(right))


def check_interval(frequency: str) -> int:
    """Seconds between automatic checks; `never` disables automatic checks."""
    return _FREQUENCY_SECONDS.get(frequency, _FREQUENCY_SECONDS["daily"])


def is_check_due(last_checked: float, frequency: str, now: float) -> bool:
    interval = check_interval(frequency)
    if interval <= 0:
        return False
    return last_checked <= 0 or now < last_checked or now - last_checked >= interval


def _read_json(url: str, timeout: float) -> dict:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "GitWorkbench"})
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_FEED_BYTES + 1)
    except HTTPError as error:
        if error.code == 404:
            raise LookupError("release not found") from error
        raise UpdateCheckError(tr("更新服务器返回 HTTP {0}。", error.code)) from error
    except (URLError, OSError) as error:
        raise UpdateCheckError(tr("无法连接更新服务器。")) from error
    if len(raw) > MAX_FEED_BYTES:
        raise UpdateCheckError(tr("更新信息无效。"))
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise UpdateCheckError(tr("更新信息无效。")) from error
    if not isinstance(payload, dict):
        raise UpdateCheckError(tr("更新信息无效。"))
    return payload


def _parse_release(payload: dict, current: str) -> UpdateInfo:
    tag = payload.get("tag_name")
    if not isinstance(tag, str) or not tag.strip():
        raise UpdateCheckError(tr("更新信息无效。"))
    tag = tag.strip()
    try:
        available = is_newer(tag, current)
    except ValueError as error:
        raise UpdateCheckError(tr("更新信息无效。")) from error
    latest = tag[1:] if tag[:1] in ("v", "V") else tag
    url = payload.get("html_url")
    notes = payload.get("body") or payload.get("name") or ""
    return UpdateInfo(
        current=current,
        latest=latest,
        available=available,
        url=url.strip() if isinstance(url, str) else "",
        notes=notes.strip() if isinstance(notes, str) else "",
    )


def check_for_updates(
    current: str = __version__,
    *,
    feed: str | None = None,
    timeout: float = 5.0,
    reader: Callable[[str, float], dict] | None = None,
) -> UpdateInfo:
    """Reads the latest release and compares it with `current`.

    `feed` or `GIT_WORKBENCH_UPDATE_FEED` replaces the built-in feeds, which is useful
    for mirrors and isolated tests. `reader` allows tests to bypass HTTP entirely.
    """
    override = feed if feed is not None else os.environ.get(UPDATE_FEED_ENV, "").strip()
    feeds = (override,) if override else RELEASE_FEEDS
    read = reader or _read_json
    errors: list[UpdateCheckError | None] = []
    for url in feeds:
        try:
            payload = read(url, timeout)
        except LookupError:
            errors.append(None)
            continue
        except UpdateCheckError as error:
            errors.append(error)
            continue
        return _parse_release(payload, current)
    first_error = next((error for error in errors if error is not None), None)
    if first_error is not None:
        raise first_error
    raise UpdateCheckError(tr("尚未发布可用版本。"))
