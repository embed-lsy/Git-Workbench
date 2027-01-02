from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


from .i18n import tr
class ExternalEditorError(RuntimeError):
    pass


@dataclass(frozen=True)
class EditorChoice:
    id: str
    label: str
    executable: str
    goto: bool = True


def _resolve_launcher(found: str, windows_exe: str) -> str:
    path = Path(found)
    if path.suffix.casefold() in {".cmd", ".bat"}:
        for candidate in (path.parent.parent / windows_exe, path.parent / windows_exe):
            if candidate.is_file():
                return str(candidate)
        return found
    return str(path) if path.is_file() else found


def _uninstall_entries() -> list[dict[str, str]]:
    if sys.platform != "win32":
        return []
    import winreg

    roots = (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    entries: list[dict[str, str]] = []
    for root, location in roots:
        try:
            parent = winreg.OpenKey(root, location)
        except OSError:
            continue
        with parent:
            index = 0
            while True:
                try:
                    name = winreg.EnumKey(parent, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(parent, name) as key:
                        values = {}
                        for field in ("DisplayName", "DisplayIcon", "InstallLocation"):
                            try:
                                value, _kind = winreg.QueryValueEx(key, field)
                            except OSError:
                                continue
                            if isinstance(value, str):
                                values[field] = value
                        if values.get("DisplayName"):
                            entries.append(values)
                except OSError:
                    continue
    return entries


def _registry_executable(entries: list[dict[str, str]], keyword: str, names: tuple[str, ...]) -> str:
    for entry in entries:
        if keyword.casefold() not in entry.get("DisplayName", "").casefold():
            continue
        icon = entry.get("DisplayIcon", "").strip().strip('"')
        icon_path = Path(icon.split(",")[0].strip('"')) if icon else None
        if icon_path is not None and icon_path.suffix.casefold() == ".exe" and icon_path.is_file():
            return str(icon_path)
        location = entry.get("InstallLocation", "").strip().strip('"')
        if location:
            for name in names:
                candidate = Path(location) / name
                if candidate.is_file():
                    return str(candidate)
    return ""


def _common_executables(environ: dict[str, str], folder: str, names: tuple[str, ...]) -> list[str]:
    bases = [
        Path(environ.get("LOCALAPPDATA", "")) / "Programs" / folder,
        Path(environ.get("PROGRAMFILES", "")) / folder,
        Path(environ.get("PROGRAMFILES(X86)", "")) / folder,
    ]
    found = []
    for base in bases:
        if not str(base) or str(base) == ".":
            continue
        for name in names:
            candidate = base / name
            if candidate.is_file():
                found.append(str(candidate))
    return found


def detect_editors(
    *,
    which=shutil.which,
    environ: dict[str, str] | None = None,
    platform: str | None = None,
    uninstall_entries: list[dict[str, str]] | None = None,
) -> tuple[EditorChoice, ...]:
    env = os.environ if environ is None else environ
    current_platform = sys.platform if platform is None else platform
    entries = _uninstall_entries() if uninstall_entries is None and current_platform == "win32" else (uninstall_entries or [])
    editors: list[EditorChoice] = []
    seen: set[str] = set()

    def add(identity: str, label: str, executable: str, goto: bool = True) -> None:
        if not executable:
            return
        key = str(Path(executable)).casefold()
        if key in seen:
            return
        seen.add(key)
        editors.append(EditorChoice(identity, label, executable, goto))

    code = which("code") or which("code.cmd") or which("Code.exe") or ""
    if not code:
        code = next(iter(_common_executables(env, "Microsoft VS Code", ("Code.exe",))), "")
    if code:
        add("vscode", "VS Code", _resolve_launcher(code, "Code.exe"))

    trae = which("trae") or which("trae-cn") or which("Trae CN.exe") or ""
    if not trae:
        trae = _registry_executable(entries, "trae", ("Trae CN.exe", "Trae.exe"))
    if not trae:
        trae = next(iter(_common_executables(env, "Trae CN", ("Trae CN.exe", "Trae.exe"))), "")
    if trae:
        add("trae", "Trae CN", _resolve_launcher(trae, "Trae CN.exe"))

    return tuple(editors)


def split_command(template: str) -> tuple[str, ...]:
    tokens = shlex.split(template, posix=False)
    result = []
    for token in tokens:
        if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
            token = token[1:-1]
        if token:
            result.append(token)
    return tuple(result)


def custom_command_arguments(template: str, file_path: Path, root: Path) -> list[str]:
    tokens = split_command(template)
    if not tokens:
        raise ExternalEditorError(tr("自定义命令不能为空。"))
    arguments = []
    has_file = False
    for token in tokens:
        if "{file}" in token:
            has_file = True
        arguments.append(token.replace("{file}", str(file_path)).replace("{root}", str(root)))
    if not has_file:
        arguments.append(str(file_path))
    return arguments


def launch(
    editor_id: str,
    file_path: str | Path,
    root: str | Path,
    *,
    custom_template: str = "",
    editors: tuple[EditorChoice, ...] | None = None,
    spawn=subprocess.Popen,
    start_file=None,
) -> None:
    path = Path(file_path)
    project = Path(root)
    if not path.is_file():
        raise ExternalEditorError(tr("文件不存在：{0}", path))
    if editor_id == "system":
        opener = start_file or getattr(os, "startfile", None)
        if opener is None:
            raise ExternalEditorError(tr("当前系统不支持用默认程序打开文件。"))
        try:
            opener(str(path))
        except OSError as error:
            raise ExternalEditorError(tr("无法用默认程序打开文件：{0}", error)) from error
        return
    if editor_id == "custom":
        arguments = custom_command_arguments(custom_template, path, project)
    else:
        choices = detect_editors() if editors is None else editors
        editor = next((choice for choice in choices if choice.id == editor_id), None)
        if editor is None:
            raise ExternalEditorError(tr("找不到所选的外部编辑器。"))
        arguments = [editor.executable, "--goto", f"{path}:1"] if editor.goto else [editor.executable, str(path)]
    try:
        spawn(
            arguments,
            cwd=str(project),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
        )
    except OSError as error:
        raise ExternalEditorError(tr("无法启动外部编辑器：{0}", error)) from error
