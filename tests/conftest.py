import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

SAMPLES = ROOT / "samples"


@pytest.fixture(autouse=True)
def _closed_windows_are_gone():
    """A main window that a test has closed is deleted: 2,000 widgets each, and every later test styles all that are left - at
    the end of the run a test took five times as long as by itself (the build ran for 38 minutes, 24 Dec 2026)."""
    yield
    main = sys.modules.get("partlist_studio.ui.main_window")
    if main is None:
        return
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    if QApplication.instance() is None:
        return
    for w in QApplication.topLevelWidgets():
        if isinstance(w, main.MainWindow) and not w.isVisible():
            w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
