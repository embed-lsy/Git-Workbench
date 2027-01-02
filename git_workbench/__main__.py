import sys

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from git_workbench.boot import BootAnimation
from git_workbench.icons import application_icon
from git_workbench.ui import Workbench


from git_workbench.i18n import tr
def main():
    app = QApplication(sys.argv)
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setApplicationName(tr("Git 工作台"))
    app.setWindowIcon(application_icon())
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(["Inter", "Segoe UI", "Microsoft YaHei UI"])
    font.setPointSize(10)
    app.setFont(font)
    settings = QSettings("GitWorkbench", "GitWorkbench")
    window = Workbench(settings)

    def open_project():
        if len(sys.argv) == 2:
            window.open_repo(sys.argv[1])
        else:
            window.open_last_project()

    BootAnimation(window, settings).start(open_project)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
