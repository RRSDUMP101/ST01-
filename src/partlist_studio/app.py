"""Application entry point."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QLocale, QSettings
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import APP_NAME, ORG_NAME, __version__


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    # a Windows set to Thai digits wrote ๔๐๐ มม. in the number boxes, beside 400 everywhere else in the program
    QLocale.setDefault(QLocale(QLocale.English, QLocale.UnitedStates))
    app = QApplication(argv)
    app.setOrganizationName(ORG_NAME)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("resources") / "app.png")))

    from .ui import theme
    from .ui.main_window import MainWindow
    from .ui.trouble import Trouble

    app.setStyle("Fusion")  # same look on Windows and macOS
    app.setFont(theme.app_font())
    theme.apply(QSettings().value(theme.SETTING, "system"))
    theme.follow_system()
    from .core import cad_import, intake

    app.aboutToQuit.connect(cad_import.stop_children)  # a CAD file still being read does not keep the program alive
    window = MainWindow()
    trouble = Trouble(window.state.data_dir() / "logs", app).install()  # an error nobody expected is written down and said
    app.aboutToQuit.connect(trouble.remove)
    window.restore_session()  # the size, place and page it was left with (maximized on a laptop screen)
    window.show()
    for arg in argv[1:]:
        if arg.endswith(".rrspl"):
            window.actions.open(arg)
            break
        if Path(arg).is_file() and intake.wanted(arg):  # a 3D file opened with the program
            window.pages["install"].take_files([arg])
            break
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
