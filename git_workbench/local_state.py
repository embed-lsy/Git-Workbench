from __future__ import annotations

import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, TypeVar

from .gitrepo import GitFailure, Repository


from .i18n import tr
T = TypeVar("T")
STATE_VERSION = 1


def path_key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def common_git_dir(repo: Repository) -> Path:
    git_dir = Path(repo.git_dir)
    pointer = git_dir / "commondir"
    try:
        value = pointer.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return git_dir.resolve()
    except (OSError, UnicodeError) as error:
        raise GitFailure(tr("无法读取仓库的本地 Git 信息目录。"), str(error)) from error
    if not value:
        raise GitFailure(tr("仓库的 commondir 文件为空。"))
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = git_dir / candidate
    return candidate.resolve()


def _state_path(repo: Repository) -> Path:
    return common_git_dir(repo) / "git-workbench" / "state.json"


@contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    handle = open(lock_path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        yield
    finally:
        if os.name == "nt":
            try:
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        handle.close()


def _empty() -> dict:
    return {"version": STATE_VERSION, "worktrees": {}, "claims": []}


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    data.setdefault("version", STATE_VERSION)
    data.setdefault("worktrees", {})
    data.setdefault("claims", [])
    if not isinstance(data["worktrees"], dict) or not isinstance(data["claims"], list):
        return _empty()
    return data


def load_state(repo: Repository) -> dict:
    try:
        return _read(_state_path(repo))
    except GitFailure:
        return _empty()


def update_state(repo: Repository, change: Callable[[dict], T]) -> T:
    path = _state_path(repo)
    with _locked(path):
        data = _read(path)
        result = change(data)
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix="state-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        return result
