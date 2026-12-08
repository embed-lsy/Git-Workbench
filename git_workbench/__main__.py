import sys

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from git_workbench.icons import application_icon
from git_workbench.ui import Workbench


def main():
    app = QApplication(sys.argv)
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setApplicationName("Git 工作台")
    app.setWindowIcon(application_icon())
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(["Inter", "Segoe UI", "Microsoft YaHei UI"])
    font.setPointSize(10)
    app.setFont(font)
    settings = QSettings("GitWorkbench", "GitWorkbench")
    window = Workbench(settings)
    window.show()
    if len(sys.argv) == 2:
        QTimer.singleShot(0, lambda: window.open_repo(sys.argv[1]))
    else:
        QTimer.singleShot(0, window.open_last_project)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
