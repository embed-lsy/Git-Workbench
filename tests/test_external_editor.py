import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from git_workbench.external_editor import (
    EditorChoice, ExternalEditorError, custom_command_arguments, detect_editors, launch, split_command,
)


class ExternalEditorTests(unittest.TestCase):
    def test_detects_vscode_launcher_and_trae_from_registry(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            codecmd = root / "bin" / "code.cmd"
            codecmd.parent.mkdir(parents=True)
            codecmd.touch()
            codeexe = root / "Code.exe"
            codeexe.touch()
            trae = root / "Trae CN" / "Trae CN.exe"
            trae.parent.mkdir()
            trae.touch()
            which = lambda name: str(codecmd) if name == "code" else None
            entries = [{
                "DisplayName": "TRAE CN (User)",
                "DisplayIcon": str(trae),
                "InstallLocation": str(trae.parent) + "\\",
            }]
            editors = detect_editors(which=which, environ={}, platform="win32", uninstall_entries=entries)
            self.assertEqual([editor.id for editor in editors], ["vscode", "trae"])
            self.assertEqual(editors[0].executable, str(codeexe))
            self.assertEqual(editors[0].label, "VS Code")
            self.assertEqual(editors[1].executable, str(trae))
            self.assertTrue(all(editor.goto for editor in editors))

    def test_detects_common_windows_paths_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            local = root / "Local"
            code = local / "Programs" / "Microsoft VS Code" / "Code.exe"
            code.parent.mkdir(parents=True)
            code.touch()
            trae = local / "Programs" / "Trae CN" / "Trae CN.exe"
            trae.parent.mkdir(parents=True)
            trae.touch()
            editors = detect_editors(
                which=lambda name: str(code) if name == "code" else None,
                environ={"LOCALAPPDATA": str(local)},
                platform="win32",
                uninstall_entries=[],
            )
            self.assertEqual([editor.id for editor in editors], ["vscode", "trae"])
            self.assertEqual(detect_editors(which=lambda name: "", environ={}, platform="linux", uninstall_entries=[]), ())

    def test_custom_command_tokens_and_placeholders(self):
        self.assertEqual(
            split_command('"C:\\Program Files\\Editor\\editor.exe" --goto "{file}:1"'),
            ("C:\\Program Files\\Editor\\editor.exe", "--goto", "{file}:1"),
        )
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            file_path = root / "driver.c"
            self.assertEqual(
                custom_command_arguments('"my editor" --root {root} --file "{file}"', file_path, root),
                ["my editor", "--root", str(root), "--file", str(file_path)],
            )
            self.assertEqual(
                custom_command_arguments('"my editor"', file_path, root),
                ["my editor", str(file_path)],
            )
            with self.assertRaises(ExternalEditorError):
                custom_command_arguments("   ", file_path, root)

    def test_launch_builds_arguments_and_handles_failures(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "driver.c"
            target.write_text("conflict", encoding="utf-8")
            spawn = Mock(return_value=object())
            editors = (EditorChoice("vscode", "VS Code", "C:/Editor/Code.exe"),)
            launch("vscode", target, root, editors=editors, spawn=spawn)
            args = spawn.call_args.args[0]
            self.assertEqual(args, ["C:/Editor/Code.exe", "--goto", f"{target}:1"])
            self.assertEqual(spawn.call_args.kwargs["cwd"], str(root))

            spawn.reset_mock()
            launch("custom", target, root, custom_template="editor --root {root} {file}", spawn=spawn)
            self.assertEqual(spawn.call_args.args[0], ["editor", "--root", str(root), str(target)])

            starter = Mock()
            launch("system", target, root, spawn=spawn, start_file=starter)
            starter.assert_called_once_with(str(target))

            with self.assertRaises(ExternalEditorError):
                launch("vscode", root / "missing.c", root, editors=editors, spawn=spawn)
            with self.assertRaises(ExternalEditorError):
                launch("missing", target, root, editors=editors, spawn=spawn)

            def fail(*_args, **_kwargs):
                raise OSError("cannot start")

            with self.assertRaises(ExternalEditorError):
                launch("vscode", target, root, editors=editors, spawn=fail)
