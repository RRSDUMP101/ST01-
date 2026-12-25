"""Application entry point."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import APP_NAME, ORG_NAME, __version__
from .core import updater


def update_folder() -> updater.Folder:
    """Where updates are kept: on this computer (Local), never with the data that Windows may copy between computers."""
    return updater.Folder(Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)) / "updates")


def self_check(answer: str) -> int:
    """--self-check: a new version proves that it runs on this computer before it is installed. The whole program is
    made, without showing it and on empty data in a temporary folder: the data of the company is not touched."""
    from .core.fileio import atomic_write_text

    said = {"ok": False, "version": __version__, "error": ""}
    try:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        folder = tempfile.mkdtemp(prefix="rrs-check-")
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, folder)
        app = QApplication(sys.argv[:1])
        app.setOrganizationName(ORG_NAME)
        app.setApplicationName(APP_NAME + " self-check")
        from .ui.main_window import MainWindow
        from .ui.state import AppState

        window = MainWindow(AppState(data_dir=Path(folder)))
        app.processEvents()
        said["ok"] = bool(window.pages)
        import shutil

        shutil.rmtree(folder, ignore_errors=True)
    except BaseException as e:  # noqa: BLE001 - whatever it is: this version is not installed
        said["error"] = f"{type(e).__name__}: {e}"[:300]
    import json

    atomic_write_text(answer, json.dumps(said, ensure_ascii=False))
    os._exit(0 if said["ok"] else 3)  # no window was shown and nothing needs saving: do not wait for threads


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    if updater.SELF_CHECK in argv[1:-1]:
        return self_check(argv[argv.index(updater.SELF_CHECK) + 1])
    app = QApplication(argv)
    app.setOrganizationName(ORG_NAME)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("resources") / "app.png")))
    install = updater.this_install()
    try:
        going_back = install is not None and updater.starting(update_folder(), install)
    except Exception:  # noqa: BLE001 - a full disk, a file that is held: never a reason not to open
        going_back = False
    if going_back:
        return 0  # this version did not come up twice: the one before it is being put back

    from .ui import one_program

    data = Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))  # as AppState.base_dir

    def ask(who, folder) -> bool:
        if install is not None:
            try:
                updater.up(update_folder())  # this version works, it only may not open: it must not be taken out again
            except OSError:
                pass
        return one_program.ask_person(who, folder)

    lock = one_program.begin(data, argv[1:], ask=ask)
    if lock is None:
        return 0  # the program is open already
    first = one_program.FirstProgram(data)
    try:
        return run(app, argv, install, first)
    finally:
        first.close()
        lock.unlock()


def run(app: QApplication, argv: list[str], install: updater.Install | None, first) -> int:
    """The program itself; `first` (ui/one_program.py) is told when the window is there."""
    from .ui import theme
    from .ui.main_window import MainWindow

    from .ui.digits import use_arabic_digits

    use_arabic_digits(app)
    app.setStyle("Fusion")  # same look on Windows and macOS
    app.setFont(theme.app_font())
    app.setStyleSheet(theme.STYLE_SHEET)
    window = MainWindow()
    window.updates.use(update_folder(), install)
    window.restore_session()  # the size, place and page it was left with (maximized on a laptop screen)
    window.show()
    app.aboutToQuit.connect(first.close)
    first.use(window)
    QTimer.singleShot(600, window.welcome)  # a person who has never used it is greeted by the assistant
    for arg in argv[1:]:
        if arg.endswith(".rrspl"):
            window.actions.open(arg)
            break
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
