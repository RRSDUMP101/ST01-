"""0-9 in every box of the PC: a Thai keyboard types Thai digits with Shift, a computer can be set to other digits."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QLocale, QObject, Qt
from PySide6.QtGui import QInputMethodEvent, QKeyEvent, QTextCursor
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit

from ..core.digits import THAI, arabic


def use_arabic_digits(app: QApplication) -> ArabicDigits:
    here = QLocale()
    plain = QLocale(here.language(), here.territory())  # without what the user set for the digits of the computer
    if plain.zeroDigit() != "0":
        plain = QLocale(QLocale.Language.Thai, QLocale.Country.Thailand)
    QLocale.setDefault(plain)
    return ArabicDigits(app)


class ArabicDigits(QObject):
    """Watches only the widget that has the keyboard."""

    def __init__(self, app: QApplication):
        super().__init__(app)
        app.focusChanged.connect(self._moved)

    def _moved(self, old, new) -> None:
        if old is not None:
            old.removeEventFilter(self)
        if new is None:
            return
        new.installEventFilter(self)
        box = new.lineEdit() if isinstance(new, QComboBox) else new
        if isinstance(box, (QLineEdit, QPlainTextEdit, QTextEdit)) and not box.property("arabicDigits"):
            box.setProperty("arabicDigits", True)
            box.textChanged.connect(self._changed)  # pasted or dropped text comes without keys

    def eventFilter(self, widget, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.KeyPress:
            text = event.text()
            if text and arabic(text) != text:
                key = event.key()
                if len(text) == 1:
                    key = Qt.Key.Key_0.value + THAI.index(text)
                keys = event.modifiers() & ~Qt.KeyboardModifier.ShiftModifier
                new = QKeyEvent(QEvent.Type.KeyPress, key, keys, arabic(text), event.isAutoRepeat())
                QApplication.sendEvent(widget, new)
                return True
        elif event.type() == QEvent.Type.InputMethod:
            text = event.commitString()
            if text and arabic(text) != text:
                new = QInputMethodEvent(event.preeditString(), event.attributes())
                new.setCommitString(arabic(text), event.replacementStart(), event.replacementLength())
                QApplication.sendEvent(widget, new)
                return True
        return False

    def _changed(self, *_args) -> None:
        box = self.sender()
        if isinstance(box, QLineEdit):
            text = box.text()
            if arabic(text) != text and not box.isReadOnly():
                at = box.cursorPosition()
                box.setText(arabic(text))
                box.setCursorPosition(at)
        elif isinstance(box, (QPlainTextEdit, QTextEdit)) and not box.isReadOnly():
            text = box.toPlainText()
            if arabic(text) == text:
                return
            cursor = QTextCursor(box.document())
            cursor.beginEditBlock()
            for at, ch in enumerate(text):
                if ch in THAI:
                    cursor.setPosition(at)
                    cursor.setPosition(at + 1, QTextCursor.MoveMode.KeepAnchor)
                    cursor.insertText(arabic(ch))
            cursor.endEditBlock()
