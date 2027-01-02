import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from git_workbench.boot import (
    BOOT_SETTING, REVEAL_MS, TOTAL_MS, BootAnimation, _FOLD_START, _MARK_AT, _paint_scene, boot_animation_enabled,
)
from git_workbench.ui import Workbench


class BootAnimationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        self.window = Workbench()
        self.window.timer.stop()
        self.addCleanup(self.window.close)

    def wait_for(self, condition, expected):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if condition():
                return
            self.app.processEvents()
            time.sleep(0.02)
        self.fail(f"Timed out: {expected}")

    def test_disabled_animation_shows_the_window_at_once(self):
        opened = []
        BootAnimation(self.window, enabled=False).start(lambda: opened.append(1))
        self.assertTrue(self.window.isVisible())
        self.app.processEvents()
        self.assertEqual(opened, [1])

    def test_platform_without_animations_skips_the_stage(self):
        opened = []
        with patch("git_workbench.boot.animations_allowed", return_value=False):
            boot = BootAnimation(self.window)
            boot.start(lambda: opened.append(1))
        self.assertIsNone(boot.stage)
        self.assertTrue(self.window.isVisible())
        self.app.processEvents()
        self.assertEqual(opened, [1])

    def test_animation_covers_the_window_and_clicking_the_stage_opens_it(self):
        opened = []
        boot = BootAnimation(self.window, enabled=True)
        boot.start(lambda: opened.append(1))
        self.assertTrue(self.window.isVisible())
        stage = boot.stage
        self.assertIsNotNone(stage)
        self.assertTrue(stage.isVisible())
        self.assertEqual(stage.title, self.window.windowTitle())
        self.assertEqual(stage.geometry(), self.window.frameGeometry())
        stage.skipped.emit()  # a click or a key on the stage skips the rest
        self.wait_for(lambda: opened == [1], "the stage uncovers the window")
        self.assertIsNone(boot.stage)
        self.assertTrue(self.window.isVisible())

    def test_the_scene_paints_at_every_stage_and_draws_the_graph(self):
        image = QImage(900, 600, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.black)
        for moment in (0, 100, _FOLD_START + 60, _MARK_AT + 40, REVEAL_MS, REVEAL_MS + 140, TOTAL_MS):
            painter = QPainter(image)
            _paint_scene(painter, image.width(), image.height(), moment, "Git 工作台")
            painter.end()
            self.assertFalse(image.isNull())
        painter = QPainter(image)
        _paint_scene(painter, image.width(), image.height(), 500, "Git 工作台")
        painter.end()
        # The trunk runs along the middle lane; by 500 ms it reaches past the middle of the stage.
        sampled = [image.pixelColor(round(900 * part), 300) for part in (0.3, 0.4, 0.5, 0.55)]
        self.assertTrue(any(color.alpha() > 0 for color in sampled), "the graph draws on the stage")

    def test_boot_animation_setting_is_saved_and_restored(self):
        temporary = tempfile.TemporaryDirectory(prefix="workbench-boot-")
        self.addCleanup(temporary.cleanup)
        path = str(Path(temporary.name) / "preferences.ini")
        self.window = Workbench(QSettings(path, QSettings.Format.IniFormat), auto_update=False)
        self.assertTrue(self.window.boot_animation.isChecked())
        self.window.boot_animation.click()
        self.assertFalse(QSettings(path, QSettings.Format.IniFormat).value(BOOT_SETTING, True, type=bool))
        reopened = Workbench(QSettings(path, QSettings.Format.IniFormat), auto_update=False)
        self.addCleanup(reopened.close)
        reopened.timer.stop()
        self.assertFalse(reopened.boot_animation.isChecked())

    def test_boot_animation_enabled_defaults_to_on(self):
        self.assertTrue(boot_animation_enabled(None))


if __name__ == "__main__":
    unittest.main()
