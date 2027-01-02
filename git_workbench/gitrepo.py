from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from uuid import uuid4


from .i18n import tr
class GitFailure(RuntimeError):
    def __init__(self, reason: str, details: str = ""):
        super().__init__(reason)
        self.details = details


class NotRepository(GitFailure):
    pass


class CleanupRefused(GitFailure):
    """A safety check refused to clean a worktree; the UI may offer a forced cleanup."""


class GitTimeout(GitFailure):
    pass


@dataclass(frozen=True)
class GitResult:
    code: int
    stdout: str
    stderr: str

    @property
    def output(self) -> str:
        return "\n\n".join(part.strip() for part in (self.stdout, self.stderr) if part.strip())


_REPO_ENV = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE",
    "GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS", "GIT_QUARANTINE_PATH", "GIT_IMPLICIT_WORK_TREE",
)
_DIFF_OPTIONS = ("--no-color", "--no-ext-diff", "--no-textconv", "--submodule=short")
_PATH_INPUT = ("--pathspec-from-file=-", "--pathspec-file-nul")
_BRANCH_REMOTE_FORMAT = "%(upstream:remotename)%00%(upstream:remoteref)%00%(push:remotename)"
_REF_FORMAT = (
    "%(refname)%00%(if)%(*objectname)%(then)%(*objectname)%(else)%(objectname)%(end)%00"
    + _BRANCH_REMOTE_FORMAT
)
_OPERATION_MARKERS = (
    ("rebase-apply", tr("变基或应用补丁")), ("rebase-merge", tr("变基")),
    ("CHERRY_PICK_HEAD", tr("拣选提交")), ("REVERT_HEAD", tr("撤销提交")),
    ("sequencer", tr("连续处理提交")), ("BISECT_START", tr("二分查找")),
)
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_RESERVED_FOLDER = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?", re.I)
_PREVIEW_LIMIT = 180_000
_WINDOWS_GIT_PLATFORMS = ("ucrt64", "mingw64", "clangarm64", "mingw32")


def _decode(data: bytes | None) -> str:
    return (data or b"").decode("utf-8", errors="replace")


def _windows_git_location(executable: Path) -> tuple[Path, Path | None]:
    kind = executable.parent.name.casefold()
    if kind not in ("cmd", "bin"):
        return executable, None
    installation = executable.parent.parent
    if kind == "bin" and installation.name.casefold() in _WINDOWS_GIT_PLATFORMS:
        return executable, installation.parent
    # Git for Windows entry points in cmd/ and bin/ launch a second process.
    programs = (installation / platform / "bin" / "git.exe" for platform in _WINDOWS_GIT_PLATFORMS)
    native = next((program for program in programs if program.is_file()), None)
    return (native, installation) if native else (executable, None)


def _packaged_windows_git(package_dir: Path) -> tuple[Path, Path | None] | None:
    preference = package_dir.parent / "git-runtime-path.txt"
    try:
        configured = Path(preference.read_text(encoding="utf-8-sig").strip())
    except (OSError, ValueError):
        pass
    else:
        if configured.is_absolute() and configured.name.casefold() == "git.exe" and configured.is_file():
            return _windows_git_location(configured)

    entry = package_dir / "git-runtime" / "cmd" / "git.exe"
    if entry.is_file():
        bundled = _windows_git_location(entry)
        if bundled[1] is not None:
            return bundled
    return None


def _git_executable(env: dict[str, str]) -> str:
    if sys.platform != "win32":
        return "git"
    found = shutil.which("git", path=env.get("PATH"))
    installed = _windows_git_location(Path(found).absolute()) if found else None
    package_dir = getattr(sys, "_MEIPASS", None)
    preferred = _packaged_windows_git(Path(package_dir)) if package_dir else None
    choice = preferred or installed
    if choice is None:
        raise FileNotFoundError("git.exe")
    executable, installation = choice
    if installation is None:
        return str(executable)

    # Supply the same installation's shell, SSH and credential helpers to Git's children.
    search = [str(executable.parent), str(installation / "usr" / "bin")]
    if preferred is not None and installed is not None and installed[1] is not None:
        installed_program, installed_root = installed
        search.extend((str(installed_program.parent), str(installed_root / "usr" / "bin")))
        if "GIT_CONFIG_SYSTEM" not in env:
            configs = (installed_root / "etc" / "gitconfig", installed_program.parent.parent / "etc" / "gitconfig")
            system_config = next((path for path in configs if path.is_file()), None)
            if system_config is not None:
                env["GIT_CONFIG_SYSTEM"] = str(system_config)
    if inherited := env.get("PATH"):
        search.append(inherited)
    env["PATH"] = os.pathsep.join(search)
    return str(executable)


def _run(
    root: Path,
    *args: str,
    purpose: str = tr("Git 操作失败。"),
    allowed: tuple[int, ...] = (0,),
    write: bool = False,
    input_data: bytes | None = None,
    timeout: float | None = None,
    english: bool = False,
) -> GitResult:
    env = os.environ.copy()
    for name in _REPO_ENV:
        env.pop(name, None)
    if not write:
        env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    if english:
        env["LC_ALL"] = "C"
    stdin = {"input": input_data} if input_data is not None else {"stdin": subprocess.DEVNULL}
    limit = timeout if timeout is not None else (120 if write else 30)
    try:
        executable = _git_executable(env)
        completed = subprocess.run(
            [executable, "--no-pager", "--literal-pathspecs", "-c", "i18n.logOutputEncoding=UTF-8",
             "-c", "color.ui=false", "-C", str(root), *args],
            **stdin, capture_output=True, env=env, timeout=limit,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as error:
        raise GitFailure(tr("找不到 Git。请确认 Git for Windows 已加入 PATH。"), str(error)) from error
    except subprocess.TimeoutExpired as error:
        step = f"git {args[0]}"
        output = GitResult(-1, _decode(error.stdout), _decode(error.stderr)).output
        details = tr("{0}\n{1} 等待 {2} 秒后超时。\nGit 程序 {3}", purpose, step, f"{limit:g}", executable)
        if output:
            details += f"\n\n{output}"
        message = (tr("Git 操作超时。请查看工作区的实际状态后再试。") if write
                   else tr("Git 读取超时（{0}，{1} 秒）。", step, f"{limit:g}"))
        raise GitTimeout(message, details) from error
    except OSError as error:
        raise GitFailure(purpose, str(error)) from error

    result = GitResult(completed.returncode, _decode(completed.stdout), _decode(completed.stderr))
    if result.code not in allowed:
        raise GitFailure(purpose, result.output)
    return result


def _path_input(paths: tuple[str, ...]) -> bytes:
    return ("\0".join(paths) + "\0").encode("utf-8")


def _revision_input(oids: tuple[str, ...]) -> bytes:
    return ("\n".join(oids) + "\n").encode("ascii")


def _range_input(include: tuple[str, ...], exclude: tuple[str, ...] = ()) -> bytes:
    lines = (*include, *(f"^{oid}" for oid in exclude))
    return _revision_input(lines)


def _preview(text: str) -> str:
    if len(text) <= _PREVIEW_LIMIT:
        return text
    return tr("\n\n[差异较大，已截断预览]{0}", text[:_PREVIEW_LIMIT])


@dataclass(frozen=True)
class Head:
    branch: str | None
    oid: str | None


@dataclass(frozen=True)
class Remote:
    name: str
    push_urls: tuple[str, ...]
    fetch_urls: tuple[str, ...] = ()

    @property
    def display_urls(self) -> tuple[str, ...]:
        return tuple(_redact_remote_urls(url) for url in self.push_urls)

    @property
    def display_fetch_urls(self) -> tuple[str, ...]:
        return tuple(_redact_remote_urls(url) for url in self.fetch_urls)

    @property
    def title(self) -> str:
        return self._title((*self.push_urls, *self.fetch_urls))

    @property
    def push_title(self) -> str:
        return self._title(self.push_urls)

    def _title(self, urls: tuple[str, ...]) -> str:
        providers = dict.fromkeys(_remote_provider(url) for url in urls)
        known = " / ".join(provider for provider in providers if provider)
        return f"{self.name} · {known}" if known else self.name


@dataclass(frozen=True)
class PushContext:
    head: Head
    remotes: tuple[Remote, ...]
    upstream_remote: str = ""
    upstream_ref: str = ""
    preferred_remote: str = ""

    def default_remote(self, remembered_remote: str = "") -> Remote | None:
        choices = {remote.name: remote for remote in self.remotes}
        for name in (remembered_remote, self.preferred_remote, self.upstream_remote, "origin"):
            if name in choices:
                return choices[name]
        return self.remotes[0] if self.remotes else None


@dataclass(frozen=True)
class PushRequest:
    head: Head
    remote: Remote
    branch: str
    set_upstream: bool
    source: str = ""


@dataclass(frozen=True)
class PullContext:
    head: Head
    remotes: tuple[Remote, ...]
    upstream_remote: str = ""
    upstream_ref: str = ""


@dataclass(frozen=True)
class PullRequest:
    head: Head
    remote: Remote
    branch: str
    allow_merge: bool = False


_REMOTE_URL_PATTERN = re.compile(r"(?:https?|ssh|git)://[^\s\"'<>]+", re.IGNORECASE)


def _redact_remote_urls(text: str) -> str:
    def hide(match):
        scheme, _, rest = match.group().partition("://")
        address = re.split(r"[?#]", rest, maxsplit=1)[0]
        host, slash, path = address.partition("/")
        if scheme.lower() in {"http", "https"} or ("@" in host and ":" in host.rsplit("@", 1)[0]):
            host = host.rsplit("@", 1)[-1]
        return f"{scheme}://{host}{slash}{path}"

    return _REMOTE_URL_PATTERN.sub(hide, text)


def _remote_provider(url: str) -> str:
    if "://" in url:
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            return ""
    else:
        scp = re.match(r"(?:[^@:/\\]+@)?([^:/\\]+):", url)
        host = scp[1] if scp else ""
    return {"github.com": "GitHub", "ssh.github.com": "GitHub", "gitee.com": "Gitee"}.get(host.lower(), "")


@dataclass(frozen=True)
class FileChange:
    path: str
    staged: str = "."
    working: str = "."
    index_oid: str = ""
    original: str | None = None
    conflicted: bool = False

    @property
    def paths(self) -> tuple[str, ...]:
        return (self.original, self.path) if self.original else (self.path,)


ACTION_NAMES = {"A": tr("新增"), "D": tr("删除"), "M": tr("修改"), "T": tr("类型变更"), "R": tr("重命名"), "C": tr("复制")}


def change_text(change: FileChange) -> str:
    if change.conflicted:
        return tr("冲突")
    if change.working == "?":
        return tr("未跟踪") if change.staged == "." else tr("暂存删除 / 未跟踪")
    if change.staged != "." and change.working != ".":
        return tr("部分暂存")
    code = change.staged if change.staged != "." else change.working
    state = tr("已暂存") if change.staged != "." else tr("未暂存")
    return f"{ACTION_NAMES.get(code, code)} · {state}"


@dataclass(frozen=True)
class WorkState:
    head: Head
    changes: tuple[FileChange, ...]
    operation: str = ""
    merge_heads: str = ""


@dataclass(frozen=True)
class Branch:
    name: str
    oid: str

    @property
    def ref(self) -> str:
        return f"refs/heads/{self.name}"


@dataclass(frozen=True)
class Commit:
    oid: str
    parents: tuple[str, ...]
    author: str
    date: str
    refs: str
    subject: str
    email: str = ""
    message: str = ""


@dataclass(frozen=True)
class CommitFile:
    path: str
    status: str
    original: str | None = None

    @property
    def paths(self) -> tuple[str, ...]:
        return (self.original, self.path) if self.original else (self.path,)


@dataclass(frozen=True)
class CommitActivity:
    commit: Commit
    files: tuple[str, ...] = ()


@dataclass(frozen=True)
class Snapshot:
    work: WorkState
    branches: tuple[Branch, ...]
    refs: tuple[tuple[str, str], ...]
    history: tuple[Commit, ...]
    limit: int
    more_history: bool
    upstream_remote: str = ""
    upstream_ref: str = ""
    preferred_remote: str = ""


@dataclass(frozen=True)
class RestorePlan:
    head: Head
    target: Commit
    tree: str
    files: tuple[tuple[str, str], ...]


def _decorations(refs: tuple[tuple[str, str], ...], head: Head) -> dict[str, str]:
    grouped: dict[str, list[tuple[str, str]]] = {}
    head_ref = f"refs/heads/{head.branch}" if head.branch else ""
    for ref, oid in refs:
        if ref.startswith("refs/heads/"):
            label = ref.removeprefix("refs/heads/")
        elif ref.startswith("refs/tags/"):
            label = f"tag: {ref.removeprefix('refs/tags/')}"
        else:
            continue
        if ref == head_ref and oid == head.oid:
            continue
        grouped.setdefault(oid, []).append((ref, label))
    result = {
        oid: ", ".join(label for _ref, label in sorted(items, reverse=True))
        for oid, items in grouped.items()
    }
    if head.oid:
        label = f"HEAD -> {head.branch}" if head.branch else "HEAD"
        existing = result.get(head.oid, "")
        result[head.oid] = f"{label}, {existing}" if existing else label
    return result


class Repository:
    def __init__(self, root: Path, git_dir: Path):
        self.root = root
        self.git_dir = git_dir
        self._refs_cache: tuple[tuple[tuple[str, int, int], ...], str] | None = None

    @classmethod
    def open(cls, folder: str | Path) -> Repository:
        folder = Path(folder)
        result = _run(
            folder, "rev-parse", "--show-toplevel", "--absolute-git-dir",
            allowed=(0, 128), english=True, purpose=tr("无法读取所选文件夹的 Git 仓库。"),
        )
        if result.code:
            if result.stderr.startswith("fatal: not a git repository (or any of the parent directories):"):
                try:
                    (folder / ".git").lstat()
                except FileNotFoundError:
                    raise NotRepository(tr("这个文件夹尚未用 Git 管理。"), result.output) from None
                except OSError as error:
                    raise GitFailure(tr("无法读取所选文件夹的 .git。"), str(error)) from error
                raise GitFailure(tr("这个文件夹已有 .git，但 Git 无法读取该仓库。"), result.output)
            raise GitFailure(tr("请选择可以打开且含有工作区的 Git 仓库。"), result.output)
        root, git_dir = result.stdout.splitlines()
        return cls(Path(root), Path(git_dir))

    @classmethod
    def initialize(cls, folder: str | Path) -> Repository:
        folder = Path(folder).resolve()
        try:
            existing = cls.open(folder)
        except NotRepository:
            _run(folder, "init", "--initial-branch=main", write=True, purpose=tr("无法初始化 Git 仓库。"))
            return cls.open(folder)
        if existing.root.resolve() != folder:
            raise GitFailure(tr("此文件夹已由上级仓库管理。"), str(existing.root))
        return existing

    @classmethod
    def create(cls, parent: str | Path, name: str) -> Repository:
        if (not name or name != name.strip() or name.endswith(".") or name.casefold() == ".git"
                or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or _RESERVED_FOLDER.fullmatch(name)):
            raise GitFailure(tr("请输入一个有效的文件夹名称。"))
        folder = Path(parent).resolve() / name
        try:
            folder.mkdir()
        except FileExistsError as error:
            raise GitFailure(tr("这个文件夹已存在。请用「打开仓库」选择它。"), str(error)) from error
        except OSError as error:
            raise GitFailure(tr("无法新建文件夹。请检查目录权限。"), str(error)) from error
        try:
            return cls.initialize(folder)
        except GitFailure:
            try:
                folder.rmdir()
            except OSError:
                pass
            raise

    def _git(self, *args: str, **options) -> GitResult:
        return _run(self.root, *args, **options)

    def state(self) -> WorkState:
        result = self._git(
            "status", "--porcelain=v2", "-z", "--branch", "--no-ahead-behind",
            "--untracked-files=all", purpose=tr("无法读取工作区状态。"),
        )
        head, changes = _parse_status(result.stdout)
        for marker, name in _OPERATION_MARKERS:
            if (self.git_dir / marker).exists():
                return WorkState(head, changes, name)
        try:
            merge_heads = (self.git_dir / "MERGE_HEAD").read_text(encoding="ascii").strip()
        except FileNotFoundError:
            return WorkState(head, changes)
        return WorkState(head, changes, tr("合并"), merge_heads)

    def _ref_store(self) -> Path:
        try:
            relative = (self.git_dir / "commondir").read_text(encoding="utf-8").strip()
        except OSError:
            return self.git_dir
        return (self.git_dir / relative).resolve() if relative else self.git_dir

    def _refs_stamp(self) -> tuple[tuple[str, int, int], ...] | None:
        store = self._ref_store()
        stamp = []
        try:
            for name in ("packed-refs", "config"):
                try:
                    info = (store / name).stat()
                except OSError:
                    continue
                stamp.append((name, info.st_mtime_ns, info.st_size))
            for directory in ("refs", "reftable"):
                base = store / directory
                if not base.is_dir():
                    continue
                for folder, subfolders, files in os.walk(base):
                    subfolders.sort()
                    for name in sorted(files):
                        path = Path(folder) / name
                        try:
                            info = path.stat()
                        except OSError:
                            continue
                        stamp.append((str(path.relative_to(store)), info.st_mtime_ns, info.st_size))
        except OSError:
            return None
        return tuple(stamp)

    def snapshot(self, previous: Snapshot | None, limit: int) -> Snapshot:
        work = self.state()
        # 分支、标签和上游配置未变化时复用上次引用读取结果，避免每轮轮询都启动一次 Git。
        stamp = self._refs_stamp()
        cached = self._refs_cache
        if stamp is not None and cached is not None and cached[0] == stamp:
            data = cached[1]
        else:
            data = self._git(
                "for-each-ref", f"--format={_REF_FORMAT}", "refs/heads", "refs/tags",
                purpose=tr("无法读取分支和标签。"),
            ).stdout
            if stamp is not None:
                self._refs_cache = (stamp, data)
        rows = [line.split("\0") for line in data.splitlines() if line]
        refs = tuple((ref, oid) for ref, oid, *_ in rows)
        current_ref = f"refs/heads/{work.head.branch}" if work.head.branch else None
        upstream, upstream_ref, preferred = next((row[2:] for row in rows if row[0] == current_ref), ("", "", ""))
        routing = dict(upstream_remote=upstream, upstream_ref=upstream_ref, preferred_remote=preferred)
        if previous and (work.head, refs, limit) == (previous.work.head, previous.refs, previous.limit):
            return replace(previous, work=work, **routing)
        branches = tuple(Branch(ref[11:], oid) for ref, oid in refs if ref.startswith("refs/heads/"))
        history = self._incremental_history(previous, work.head, refs, limit) if previous else None
        if history is None:
            full = self._history(work.head.oid, limit + 1) if work.head.oid or refs else ()
            history = full[:limit], len(full) > limit
        return Snapshot(work, branches, refs, history[0], limit, history[1], **routing)

    def _incremental_history(self, previous: Snapshot, head: Head, refs: tuple[tuple[str, str], ...],
                             limit: int) -> tuple[tuple[Commit, ...], bool] | None:
        if previous.limit != limit or not previous.history:
            return None
        old_refs, new_refs = dict(previous.refs), dict(refs)
        if any(ref not in new_refs for ref in old_refs):
            return None
        if any(new_refs[ref] != oid and not self._is_ancestor(oid, new_refs[ref])
               for ref, oid in old_refs.items()):
            return None
        old_tips = tuple(dict.fromkeys((
            *(oid for _ref, oid in previous.refs),
            *((previous.work.head.oid,) if previous.work.head.oid else ()),
        )))
        new_tips = tuple(dict.fromkeys((
            *(oid for _ref, oid in refs),
            *((head.oid,) if head.oid else ()),
        )))
        if not new_tips:
            return None
        previous_head = previous.work.head.oid
        if previous_head and previous_head not in new_tips and not any(
            self._is_ancestor(previous_head, tip) for tip in new_tips
        ):
            return None
        fresh = self._read_commits(
            f"--max-count={limit + 1}", "--decorate=short",
            "--decorate-refs=HEAD", "--decorate-refs=refs/heads/*", "--decorate-refs=refs/tags/*",
            "--stdin", input_data=_range_input(new_tips, old_tips),
        )
        decorations = _decorations(refs, head)
        retained = tuple(
            replace(commit, refs=decorations.get(commit.oid, ""))
            if commit.refs != decorations.get(commit.oid, "") else commit
            for commit in previous.history
        )
        pool = (*fresh, *retained)
        return pool[:limit], len(pool) > limit or previous.more_history

    def _is_ancestor(self, ancestor: str, descendant: str) -> bool:
        if ancestor == descendant:
            return True
        return self._git(
            "merge-base", "--is-ancestor", ancestor, descendant, allowed=(0, 1),
            purpose=tr("无法比较提交历史。"),
        ).code == 0

    def _history(self, head: str | None, limit: int, *, remotes: bool = False) -> tuple[Commit, ...]:
        decorations = ["--decorate-refs=HEAD", "--decorate-refs=refs/heads/*", "--decorate-refs=refs/tags/*"]
        if remotes:
            decorations.append("--decorate-refs=refs/remotes/*")
        return self._read_commits(
            f"--max-count={limit}", "--branches", "--tags", *(["--remotes"] if remotes else []),
            "--decorate=short", *decorations,
            *([head] if head else []),
        )

    def remote_branches(self) -> tuple[tuple[str, str, str], ...]:
        """Return (short name, oid, remote name) for every remote-tracking branch."""
        result = self._git(
            "for-each-ref", "--format=%(refname)%00%(objectname)%00%(symref)", "refs/remotes",
            purpose=tr("无法读取远程分支。"),
        )
        branches = []
        for line in result.stdout.splitlines():
            fields = line.split("\0")
            if len(fields) < 3 or not fields[0].startswith("refs/remotes/"):
                continue
            ref, oid, symref = fields[0], fields[1], fields[2]
            if symref:  # skip symbolic refs such as origin/HEAD
                continue
            name = ref.removeprefix("refs/remotes/")
            branches.append((name, oid, name.partition("/")[0]))
        return tuple(branches)

    def _read_commits(self, *args: str, input_data: bytes | None = None) -> tuple[Commit, ...]:
        entries = self._git(
            "log", "-z", "--topo-order", "--no-notes", "--no-show-signature",
            "--format=%H%x00%P%x00%an%x00%as%x00%D%x00%s%x00%aE%x00%B",
            *args, "--", input_data=input_data, purpose=tr("无法读取提交历史。"),
        ).stdout.removesuffix("\0").split("\0")
        if entries == [""]:
            return ()
        return tuple(
            Commit(oid, tuple(parents.split()), author, date, refs, subject, email, message)
            for oid, parents, author, date, refs, subject, email, message
            in zip(*(iter(entries),) * 8, strict=True)
        )

    def commit_activity(self, tips: tuple[str, ...], start: str, end: str, *,
                        cached: tuple[CommitActivity, ...] = (), cached_tips: tuple[str, ...] = (),
                        cached_start: str = "", cached_end: str = "") -> tuple[CommitActivity, ...]:
        if not tips:
            return ()
        if (cached and cached_tips and cached_start == start and cached_end == end
                and self._tips_extend(cached_tips, tips)):
            old_tips = tuple(dict.fromkeys(oid for oid in cached_tips if oid))
            input_data = _range_input(tuple(dict.fromkeys(tips)), old_tips)
            fresh = tuple(item for item in self._read_commits("--stdin", input_data=input_data)
                          if start <= item.date <= end)
            return (*self._activity(fresh), *cached)
        reachable = self._read_commits("--stdin", input_data=_revision_input(tips))
        commits = tuple(item for item in reachable if start <= item.date <= end)
        return self._activity(commits)

    def _tips_extend(self, old_tips: tuple[str, ...], new_tips: tuple[str, ...]) -> bool:
        old = tuple(dict.fromkeys(oid for oid in old_tips if oid))
        new = tuple(dict.fromkeys(oid for oid in new_tips if oid))
        if not new:
            return not old
        new_set, old_set = set(new), set(old)
        fresh = tuple(oid for oid in new if oid not in old_set)
        remaining = tuple(oid for oid in new if oid in old_set)
        targets = (*fresh, *remaining)
        return all(oid in new_set or any(self._is_ancestor(oid, tip) for tip in targets) for oid in old)

    def _activity(self, commits: tuple[Commit, ...]) -> tuple[CommitActivity, ...]:
        ordinary = tuple(item.oid for item in commits if len(item.parents) < 2)
        paths = {}
        if ordinary:
            output = self._git(
                "log", "--stdin", "--no-walk=unsorted", "--root", "--no-notes", "--no-show-signature",
                "--name-only", "--no-renames", "--no-ext-diff", "--no-textconv", "-z",
                "--format=tformat:%x00%H", "--", input_data=_revision_input(ordinary),
                purpose=tr("无法读取统计范围内的变更文件。"), timeout=90,
            ).stdout
            for entry in output.strip("\0").split("\0\0"):
                oid, _, names = entry.partition("\0")
                if names:
                    paths[oid] = tuple(names.removeprefix("\n").split("\0"))
        return tuple(CommitActivity(item, paths.get(item.oid, ())) for item in commits)

    def commit_files(self, commit: Commit) -> tuple[CommitFile, ...]:
        output = self._git(
            "show", "--format=", "--no-notes", "--no-show-signature", "--name-status",
            "--find-renames", "--diff-merges=first-parent", "-z", commit.oid, "--",
            purpose=tr("无法读取提交的变更文件。"),
        ).stdout
        fields = iter(output.rstrip("\0").split("\0"))
        files = []
        for code in fields:
            if code:
                path = next(fields)
                files.append(CommitFile(next(fields), code[0], path) if code[0] in "RC" else CommitFile(path, code[0]))
        return tuple(files)

    def file_stamp(self, change: FileChange) -> tuple:
        result = []
        for path in change.paths:
            try:
                info = (self.root / path).lstat()
                result.append((info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_mode))
            except FileNotFoundError:
                result.append(None)
        return tuple(result)

    def file_diff(self, change: FileChange) -> str:
        sections = []
        if change.staged != "." and not change.conflicted:
            cached = self._git("diff", "--cached", *_DIFF_OPTIONS, "--", *change.paths).stdout
            if cached:
                sections.append(tr("{0}已暂存\n\n", cached.strip('\n')))
        if change.working == "?":
            diff = self._git(
                "diff", "--no-index", *_DIFF_OPTIONS, "--", "/dev/null", change.path,
                allowed=(0, 1), purpose=tr("无法读取未跟踪文件的差异。"),
            )
            if diff.code == 1 and not diff.stdout and diff.stderr:
                raise GitFailure(tr("无法读取未跟踪文件的差异。"), diff.output)
            sections.append(tr("未跟踪\n\n{0}", diff.stdout.strip("\n") or tr("空文件")))
        elif change.working != "." or change.conflicted:
            working = self._git("diff", *_DIFF_OPTIONS, "--", *change.paths).stdout
            if working:
                label = tr("合并冲突") if change.conflicted else tr("未暂存")
                sections.append(label + "\n\n" + working.strip("\n"))
        return _preview("\n\n".join(sections)) or tr("此文件暂无可显示的文本差异。")

    def commit_diff(self, commit: Commit, paths: tuple[str, ...] = ()) -> str:
        return _preview(self._git(
            "show", *_DIFF_OPTIONS, "--find-renames", "--diff-merges=first-parent",
            "--format=fuller", commit.oid, "--", *paths,
            purpose=tr("无法读取这次提交的改动。"),
        ).stdout)

    def remotes(self) -> tuple[Remote, ...]:
        output = self._git("remote", "--verbose", purpose=tr("无法读取远程仓库。")).stdout
        fetch: dict[str, list[str]] = {}
        push: dict[str, list[str]] = {}
        for line in output.splitlines():
            name, tab, endpoint = line.partition("\t")
            url, _, direction = endpoint.rpartition(" ")
            if tab and direction in ("(fetch)", "(push)"):
                urls = fetch if direction == "(fetch)" else push
                urls.setdefault(name, []).append(url)
        return tuple(Remote(name, tuple(push.get(name, ())), tuple(fetch.get(name, ())))
                     for name in dict.fromkeys((*push, *fetch)))

    def add_remote(self, name: str, url: str) -> GitResult:
        name, url = name.strip(), url.strip()
        if not name or name.startswith("-") or any(char.isspace() for char in name):
            raise GitFailure(tr("请输入有效的远程名称，例如 github 或 gitee。"))
        if not url or url.startswith("-") or any(ord(char) < 32 for char in url):
            raise GitFailure(tr("请输入远程仓库的 HTTPS 或 SSH 地址。"))
        if _redact_remote_urls(url) != url:
            raise GitFailure(tr("请使用干净的仓库地址。登录凭据由 Git 凭据助手或 SSH 管理。"))
        try:
            return self._git("remote", "add", "--", name, url, write=True, purpose=tr("无法添加远程 {0}。", name))
        except GitFailure as error:
            raise GitFailure(str(error), _redact_remote_urls(error.details)) from error

    def fetch_remote(self, name: str, *, prune: bool = False) -> GitResult:
        name = name.strip()
        remotes = {remote.name: remote for remote in self.remotes()}
        if name not in remotes or not remotes[name].fetch_urls:
            raise GitFailure(tr("远程 {0} 不存在或没有拉取地址。", name))
        options = ["fetch", "--no-tags", "--no-recurse-submodules", "--no-auto-maintenance"]
        if prune:
            options.append("--prune")
        try:
            result = self._git(
                *options, "--", name, write=True, timeout=600,
                purpose=tr("无法从 {0} 抓取。请查看操作详情。", name),
            )
        except GitFailure as error:
            raise GitFailure(str(error), _redact_remote_urls(error.details)) from error
        return replace(result, stdout=_redact_remote_urls(result.stdout), stderr=_redact_remote_urls(result.stderr))

    def set_upstream(self, head: Head, remote: str, branch: str) -> None:
        if not head.branch or not head.oid:
            raise GitFailure(tr("请切换到已有提交的本地分支。"))
        remote = remote.strip()
        branch = branch.strip().removeprefix("refs/heads/")
        if not remote or remote.startswith("-") or any(char.isspace() for char in remote):
            raise GitFailure(tr("请选择有效的远程仓库。"))
        if not branch or branch.startswith("-"):
            raise GitFailure(tr("请输入有效的远程分支名。"))
        if remote not in {entry.name for entry in self.remotes()}:
            raise GitFailure(tr("远程 {0} 不存在，请刷新后重试。", remote))
        self._normal(head, attached=True)
        self._git(
            "branch", f"--set-upstream-to={remote}/{branch}", head.branch,
            write=True, purpose=tr("无法设置 {0} 的上游。", head.branch),
        )

    def push_context(self, head: Head) -> PushContext:
        if not head.branch or not head.oid:
            raise GitFailure(tr("请切换到已有提交的本地分支。"))
        remotes = tuple(remote for remote in self.remotes() if remote.push_urls)
        if not remotes:
            return PushContext(head, ())
        values = self._git(
            "for-each-ref", f"--format={_BRANCH_REMOTE_FORMAT}",
            f"refs/heads/{head.branch}", purpose=tr("无法读取分支的上游配置。"),
        ).stdout.rstrip("\r\n")
        if not values:
            raise GitFailure(tr("当前分支已变化，请刷新后重试。"))
        upstream, upstream_ref, preferred = values.split("\0")
        return PushContext(head, remotes, upstream, upstream_ref, preferred)

    def push_branch(self, request: PushRequest) -> GitResult:
        head, remote = request.head, request.remote
        branch = request.branch.strip().removeprefix("refs/heads/")
        if not head.branch or not head.oid:
            raise GitFailure(tr("请切换到已有提交的本地分支。"))
        if not branch or branch.startswith("-"):
            raise GitFailure(tr("请输入有效的远程分支名。"))
        source_branch = (request.source or "").strip().removeprefix("refs/heads/") or head.branch
        if not source_branch or source_branch.startswith("-"):
            raise GitFailure(tr("请选择有效的本地分支。"))
        destination = f"refs/heads/{branch}"
        if branch != head.branch:
            self._git("check-ref-format", destination, purpose=tr("目标分支名不符合 Git 规则。"))
        if not any(entry.name == remote.name and entry.push_urls == remote.push_urls for entry in self.remotes()):
            raise GitFailure(tr("远程 {0} 的推送地址已变化，请重新确认。", remote.name))
        self._normal(head, attached=True)
        source_oid = self._git(
            "rev-parse", "--verify", f"refs/heads/{source_branch}^{{commit}}", allowed=(0, 128),
            purpose=tr("无法读取本地分支。"),
        ).stdout.strip()
        if not source_oid:
            raise GitFailure(tr("找不到本地分支 {0}。", source_branch))
        # Git needs a named source branch to set its upstream. A standalone push can pin the exact commit.
        source = f"refs/heads/{source_branch}" if request.set_upstream else source_oid
        tracking = ["--set-upstream"] if request.set_upstream else []
        try:
            result = self._git(
                "push", "--porcelain", "--no-force", "--no-mirror", "--no-follow-tags", "--recurse-submodules=no",
                *tracking, "--", remote.name, f"{source}:{destination}", write=True, timeout=600,
                purpose=tr("推送 {0}/{1} 未全部完成。请查看操作详情。", remote.name, branch),
            )
        except GitFailure as error:
            details = _redact_remote_urls(error.details)
            output = details.lower()
            reason = str(error)
            if "non-fast-forward" in output or "fetch first" in output:
                reason = tr("远程 {0}/{1} 有新提交。请先拉取，再重新推送。", remote.name, branch)
            elif any(message in output for message in (
                "authentication failed", "permission denied (publickey)", "could not read username",
                "terminal prompts disabled", "invalid username", "http basic: access denied", "returned error: 403",
            )):
                reason = tr("Git 认证或授权失败。请检查 Git 凭据管理器、SSH 密钥和仓库访问权限。")
            raise GitFailure(reason, details) from error
        return replace(result, stdout=_redact_remote_urls(result.stdout), stderr=_redact_remote_urls(result.stderr))

    def pull_context(self, head: Head) -> PullContext:
        self._pull_ready(head)
        remotes = tuple(remote for remote in self.remotes() if remote.fetch_urls)
        if not remotes:
            return PullContext(head, ())
        upstream, upstream_ref = (
            self._git("config", "--get", f"branch.{head.branch}.{key}", allowed=(0, 1),
                      purpose=tr("无法读取分支的上游配置。")).stdout.rstrip("\r\n")
            for key in ("remote", "merge")
        )
        return PullContext(head, remotes, upstream, upstream_ref)

    def _pull_ready(self, head: Head) -> None:
        if self._normal(head, attached=True).changes:
            raise GitFailure(tr("工作区有未提交的改动。请先处理改动，再拉取。"))

    def _check_fetch_remote(self, remote: Remote) -> None:
        if not remote.fetch_urls or not any(entry.name == remote.name and entry.fetch_urls == remote.fetch_urls
                                            for entry in self.remotes()):
            raise GitFailure(tr("远程 {0} 的拉取地址已变化，请重新确认。", remote.name))

    def pull_branch(self, request: PullRequest) -> GitResult:
        head, remote = request.head, request.remote
        branch = request.branch.strip().removeprefix("refs/heads/")
        if not branch or branch.startswith("-"):
            raise GitFailure(tr("请输入有效的远程分支名。"))
        source = f"refs/heads/{branch}"
        target = f"{remote.name}/{branch}"
        self._git("check-ref-format", source, purpose=tr("来源分支名不符合 Git 规则。"))
        self._check_fetch_remote(remote)
        self._pull_ready(head)

        # This ref pins the fetched commit even if another tool rewrites FETCH_HEAD.
        temporary = f"refs/git-workbench/pull/{uuid4().hex}"
        fetched_output = ""
        try:
            fetched = self._git(
                "fetch", "--no-tags", "--no-prune", "--no-prune-tags", "--no-recurse-submodules",
                "--no-write-fetch-head", "--no-auto-maintenance", "--",
                remote.name, f"{source}:{temporary}", write=True, timeout=600,
                purpose=tr("无法从 {0} 拉取。请查看操作详情。", target),
            )
            fetched_output = _redact_remote_urls(fetched.output)
            oid = self._git("rev-parse", "--verify", f"{temporary}^{{commit}}").stdout.strip()
            self._check_fetch_remote(remote)
            if not head.oid:
                paths = self._git("ls-tree", "-r", "-z", "--name-only", oid).stdout.split("\0")
                self._protect_ignored((path for path in paths if path), tr("拉取会覆盖被 Git 忽略的本地文件。已停止拉取。"))
            self._pull_ready(head)
            options = ("--ff", "-m", tr("合并 {0} 到 {1}", target, head.branch)) if request.allow_merge else ("--ff-only",)
            merged = self._merge_ref(oid, tr("无法将 {0} 拉取到 {1}。", target, head.branch), "--no-squash", "--commit", *options)
        except GitFailure as error:
            message = str(error)
            details = _redact_remote_urls(error.details)
            if "not possible to fast-forward" in details.casefold() and not request.allow_merge:
                message = tr("本地和远程分支已分叉。确认需要合并时，可在拉取窗口勾选允许合并。")
            elif any(phrase in details.casefold() for phrase in (
                "authentication failed", "permission denied (publickey)", "could not read username",
                "terminal prompts disabled", "returned error: 403",
            )):
                message = tr("Git 认证或授权失败。请检查 Git 凭据管理器、SSH 密钥和仓库访问权限。")
            raise GitFailure(message, "\n\n".join(filter(None, (fetched_output, details)))) from error
        finally:
            self._git("update-ref", "-d", temporary, write=True, allowed=(0, 1, 128))

        return GitResult(0, _redact_remote_urls(merged.stdout),
                         "\n\n".join(filter(None, (fetched_output, _redact_remote_urls(merged.stderr)))))


    def identity(self) -> tuple[str, str]:
        return tuple(
            self._git("config", "--get", key, allowed=(0, 1)).stdout.rstrip("\r\n")
            for key in ("user.name", "user.email")
        )

    def save_identity(self, name: str, email: str) -> GitResult:
        if any(not value.strip() or any(ord(char) < 32 for char in value) for value in (name, email)):
            raise GitFailure(tr("请填写有效的提交姓名和邮箱。"))
        for key, value in (("user.name", name.strip()), ("user.email", email.strip())):
            self._git("config", "--local", "--replace-all", "--", key, value,
                      write=True, purpose=tr("无法保存当前仓库的提交身份。"))
        return GitResult(0, "", "")

    def _normal(self, expected: Head, *, attached: bool = False) -> WorkState:
        current = self.state()
        if current.head != expected:
            raise GitFailure(tr("当前分支或提交已变化，请检查界面后重试。"))
        if current.operation or any(change.conflicted for change in current.changes):
            raise GitFailure(tr("当前仓库正在处理{0}，请先完成或取消。", current.operation or '冲突'))
        if attached and not current.head.branch:
            raise GitFailure(tr("当前 HEAD 未指向分支，请先切换或新建并切换分支。"))
        return current

    def _check_branch(self, branch: Branch) -> None:
        result = self._git("rev-parse", "--verify", branch.ref, allowed=(0, 128))
        if result.stdout.strip() != branch.oid:
            raise GitFailure(tr("分支 {0} 已变化，请检查列表后重试。", branch.name), result.output)

    def _verify_identity(self) -> None:
        for variable in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
            self._git("var", variable, purpose=tr("缺少提交身份，请在「设置」中填写姓名和邮箱。"))

    def commit_selected(self, paths: tuple[str, ...], message: str, expected: Head) -> GitResult:
        state = self._normal(expected, attached=True)
        if not paths or not message.strip():
            raise GitFailure(tr("请勾选文件并填写提交说明。"))
        current = {change.path: change for change in state.changes}
        requested = set(paths)
        if not requested <= current.keys():
            raise GitFailure(tr("所选文件的状态已变化，请检查工作区后再提交。"))
        selected = [current[path] for path in paths]
        chosen_paths = tuple(dict.fromkeys(path for change in selected for path in change.paths))
        for change in state.changes:
            if change.path not in requested and any(
                candidate == path or candidate.startswith(path.rstrip("/") + "/")
                for path in chosen_paths for candidate in change.paths
            ):
                raise GitFailure(tr("所选路径涉及同名文件或目录，请一起勾选相关路径后再提交。"))
        self._verify_identity()
        untracked = tuple(change.path for change in selected if change.working == "?")
        if untracked:
            self._git("add", "--intent-to-add", *_PATH_INPUT, input_data=_path_input(untracked),
                      write=True, purpose=tr("无法登记要提交的新文件。"))
        return self._git(
            "commit", "--only", "-m", message.strip(), *_PATH_INPUT, input_data=_path_input(chosen_paths),
            write=True, purpose=tr("无法提交选中的文件。"),
        )

    def staged_changes(self) -> tuple[FileChange, ...]:
        state = self._normal(self.state().head, attached=True)
        return tuple(change for change in state.changes if change.staged != ".")

    def commit_staged(self, message: str) -> GitResult:
        if not message.strip():
            raise GitFailure(tr("请填写提交说明。"))
        staged = self.staged_changes()
        if not staged:
            raise GitFailure(tr("没有已暂存的文件。请先用 git add 暂存要提交的文件。"))
        self._verify_identity()
        return self._git("commit", "-m", message.strip(), write=True,
                         purpose=tr("无法提交已暂存的文件。"))

    def create_branch(self, name: str, switch: bool, expected: Head, start_oid: str = "") -> GitResult:
        self._normal(expected)
        if start_oid and not _OID.fullmatch(start_oid):
            raise GitFailure(tr("请选择历史中的有效提交。"))
        if start_oid:
            self._git("rev-parse", "--verify", f"{start_oid}^{{commit}}", purpose=tr("找不到指定的提交。"))
        start = start_oid or expected.oid
        if not start:
            raise GitFailure(tr("请先创建仓库的第一次提交。"))
        if not name or name.startswith("-"):
            raise GitFailure(tr("请输入有效的分支名。"))
        valid = self._git("check-ref-format", "--branch", name, purpose=tr("这个分支名不符合 Git 的规则。"))
        if valid.stdout.strip() != name:
            raise GitFailure(tr("请输入分支名称。"))
        if switch:
            return self._git(
                "switch", "--no-track", "--no-overwrite-ignore", "--no-recurse-submodules", "-c", name, start,
                write=True, purpose=tr("无法创建并切换到 {0}。", name),
            )
        return self._git("branch", "--no-track", "--", name, start,
                         write=True, purpose=tr("无法创建分支 {0}。", name))

    def switch_branch(self, branch: Branch, expected: Head) -> GitResult:
        self._normal(expected)
        self._check_branch(branch)
        return self._git(
            "switch", "--no-guess", "--no-overwrite-ignore", "--no-recurse-submodules", "--", branch.name,
            write=True, purpose=tr("无法切换到 {0}。", branch.name),
        )

    def merge_branch(self, branch: Branch, expected: Head) -> GitResult:
        state = self._normal(expected, attached=True)
        self._check_branch(branch)
        if state.changes:
            raise GitFailure(tr("请先处理工作区的未提交改动，再合并分支。"))
        if branch.name == expected.branch or not expected.oid:
            raise GitFailure(tr("请选择另一个本地分支作为合并来源。"))
        return self._merge_ref(branch.ref, tr("无法将 {0} 合并到 {1}。", branch.name, expected.branch))

    def _merge_ref(self, source: str, failure: str, *options: str) -> GitResult:
        result = self._git(
            "merge", "--no-edit", "--no-autostash", "--no-overwrite-ignore", *options, "--", source,
            write=True, allowed=(0, 1), english=True, purpose=failure,
        )
        if result.code:
            state = self.state()
            if state.merge_heads and any(change.conflicted for change in state.changes):
                raise GitFailure(tr("合并遇到冲突。请处理冲突文件，或取消合并。"), result.output)
            raise GitFailure(failure, result.output)
        return result

    def _merging(self, expected: WorkState) -> WorkState:
        state = self.state()
        if not expected.merge_heads or (state.head, state.merge_heads) != (expected.head, expected.merge_heads):
            raise GitFailure(tr("当前合并状态已变化，请检查工作区。"))
        return state

    def mark_resolved(self, path: str, expected: WorkState) -> GitResult:
        if not any(change.path == path and change.conflicted for change in self._merging(expected).changes):
            raise GitFailure(tr("这个文件当前没有待标记的冲突。"))
        return self._git("add", "-A", "--", path, write=True, purpose=tr("无法标记 {0} 已解决。", path))

    def finish_merge(self, expected: WorkState) -> GitResult:
        if any(change.conflicted for change in self._merging(expected).changes):
            raise GitFailure(tr("还有未解决的冲突文件。"))
        self._verify_identity()
        return self._git("commit", "--no-edit", write=True, purpose=tr("无法创建合并提交。"))

    def abort_merge(self, expected: WorkState) -> GitResult:
        self._merging(expected)
        return self._git("merge", "--abort", write=True, purpose=tr("无法取消合并。"))

    def delete_branch(self, branch: Branch, expected: Head) -> GitResult:
        self._normal(expected, attached=True)
        self._check_branch(branch)
        if branch.name == expected.branch or not expected.oid:
            raise GitFailure(tr("请选择已经合并到当前分支的另一个本地分支。"))
        merged = self._git("merge-base", "--is-ancestor", branch.oid, expected.oid, allowed=(0, 1))
        if merged.code:
            raise GitFailure(tr("{0} 尚未合并到 {1}，无法删除。", branch.name, expected.branch))
        return self._git("branch", "-d", "--", branch.name, write=True,
                         purpose=tr("Git 无法安全删除 {0}。", branch.name))

    def plan_restore(self, commit: Commit, expected: Head) -> RestorePlan:
        self._restore_ready(expected)
        if not _OID.fullmatch(commit.oid):
            raise GitFailure(tr("请选择历史中的有效提交。"))
        tree = self._git("rev-parse", "--verify", f"{commit.oid}^{{tree}}", purpose=tr("无法读取目标版本。")).stdout.strip()
        diff = self._git("diff", "--name-status", "--no-renames", "-z", expected.oid, commit.oid, "--").stdout
        fields = diff.removesuffix("\0").split("\0") if diff else []
        return RestorePlan(expected, commit, tree, tuple(zip(fields[0::2], fields[1::2], strict=True)))

    def _restore_ready(self, expected: Head) -> None:
        state = self._normal(expected, attached=True)
        if not expected.oid:
            raise GitFailure(tr("当前分支还没有提交。"))
        if state.changes:
            raise GitFailure(tr("工作区有未提交的改动。请先处理改动，再恢复旧版本。"))

    def _protect_ignored(self, paths: Iterable[str], failure: str) -> None:
        def worktree_path(path: str) -> PurePosixPath:
            return PurePosixPath(os.path.normcase(path).replace(os.sep, "/"))

        targets = {worktree_path(path) for path in paths}
        if not targets:
            return
        directories = {parent for path in targets for parent in path.parents}
        ignored = self._git(
            "ls-files", "--others", "--ignored", "--exclude-standard", "-z",
            purpose=tr("无法检查被 Git 忽略的本地文件。"),
        ).stdout
        collisions = []
        for path in ignored.split("\0"):
            if not path:
                continue
            candidate = worktree_path(path)
            if candidate in targets or candidate in directories or any(parent in targets for parent in candidate.parents):
                collisions.append(path)
        if collisions:
            raise GitFailure(failure, "\n".join(collisions))

    def restore(self, plan: RestorePlan) -> GitResult:
        self._restore_ready(plan.head)
        if not plan.files:
            return GitResult(0, tr("当前文件已经与所选版本一致。"), "")
        self._verify_identity()
        self._protect_ignored((path for kind, path in plan.files if kind != "D"),
                              tr("恢复会覆盖被 Git 忽略的本地文件。已停止恢复。"))
        self._git(
            "read-tree", "-m", "-u", "--no-recurse-submodules", plan.head.oid, plan.target.oid,
            write=True, purpose=tr("Git 无法安全切换文件到目标版本。请查看受影响的路径。"),
        )
        try:
            tree = self._git("write-tree", write=True).stdout.strip()
            if tree != plan.tree or self.state().head != plan.head:
                raise GitFailure(tr("恢复期间仓库状态发生变化，请检查暂存区和工作区。"))
            result = self._git("commit", "-m", tr("恢复到 {0}", plan.target.oid), write=True)
        except GitFailure as error:
            raise GitFailure(tr("文件已写入工作区，恢复提交未完成。请检查工作区和暂存区。"),
                             error.details or str(error)) from error
        saved_tree = self._git("rev-parse", "--verify", "HEAD^{tree}").stdout.strip()
        if saved_tree != plan.tree:
            raise GitFailure(tr("恢复提交已创建，但最终提交内容与目标版本存在差异。"), result.output)
        return result


def _parse_status(data: str) -> tuple[Head, tuple[FileChange, ...]]:
    branch = oid = None
    changes: dict[str, FileChange] = {}
    records = iter(data.split("\0"))
    for record in records:
        if record.startswith("# branch.head "):
            value = record.removeprefix("# branch.head ")
            branch = None if value == "(detached)" else value
        elif record.startswith("# branch.oid "):
            value = record.removeprefix("# branch.oid ")
            oid = None if value == "(initial)" else value
        elif record.startswith("1 "):
            _, xy, _, _, _, _, _, index_oid, path = record.split(" ", 8)
            changes[path] = FileChange(path, xy[0], xy[1], index_oid)
        elif record.startswith("2 "):
            _, xy, _, _, _, _, _, index_oid, _, path = record.split(" ", 9)
            changes[path] = FileChange(path, xy[0], xy[1], index_oid, original=next(records))
        elif record.startswith("u "):
            fields = record.split(" ", 10)
            path = fields[10]
            changes[path] = FileChange(path, fields[1][0], fields[1][1], "/".join(fields[7:10]), conflicted=True)
        elif record.startswith("? "):
            path = record[2:]
            changes[path] = replace(changes[path], working="?") if path in changes else FileChange(path, working="?")
    return Head(branch, oid), tuple(changes.values())
