from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import QKeySequence, QTextCursor, QTextOption
from PySide6.QtWidgets import (QCheckBox, QLineEdit, QPlainTextEdit,
                               QVBoxLayout, QWidget)

class _VisibleField(QPlainTextEdit):
    """Text field whose content only leaves it through copy_requested.

    On Linux, selecting text in a normal field already copies it to a second
    clipboard (the primary selection), which would never be cleared.
    """

    copy_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.setTabChangesFocus(True)
        # The input method must not learn what is written
        self.setInputMethodHints(Qt.InputMethodHint.ImhSensitiveData
                                 | Qt.InputMethodHint.ImhNoPredictiveText
                                 | Qt.InputMethodHint.ImhNoAutoUppercase)

    def createMimeDataFromSelection(self):
        # Qt uses it to copy, to drag and for the primary selection
        return QMimeData()

    def raw_text(self):
        # Unlike toPlainText, it keeps the non-breaking spaces
        return self.document().toRawText().replace("\u2029", "\n")

    def keyPressEvent(self, event):
        cut = event.matches(QKeySequence.StandardKey.Cut)
        if cut or event.matches(QKeySequence.StandardKey.Copy):
            selected = self.textCursor().selectedText().replace("\u2029", "\n")
            if selected:
                self.copy_requested.emit(selected)
                if cut:
                    self.textCursor().removeSelectedText()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.ignore()      # The dialog accepts with it
        else:
            super().keyPressEvent(event)

class SecretField(QWidget):
    """Field for the content of a secret, hidden until the user shows it."""

    copy_requested = Signal(str)
    resized = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        # With hidden text, Qt does not allow copying it in any way
        self.hidden = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.hidden.setMaxLength(2 ** 31 - 1)   # By default it cuts long texts
        self.hidden.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.visible = _VisibleField()
        self.visible.setFixedHeight(self.fontMetrics().height() * 5)
        self.visible.copy_requested.connect(self.copy_requested)
        self.visible.textChanged.connect(self._save_visible)
        self.visible.hide()
        self.show_box = QCheckBox("S&how content")
        self.show_box.toggled.connect(self._toggle)
        self.setFocusProxy(self.hidden)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.hidden)
        layout.addWidget(self.visible)
        layout.addWidget(self.show_box)

    def text(self):
        return self.hidden.text()

    def set_text(self, text):
        self.show_box.setChecked(False)
        self.hidden.setText(text)

    def clear(self):
        self.set_text("")
        self.hidden.clear()

    def _toggle(self, show):
        # The hidden field always has the text, which only changes if the user
        # writes: the visible one could alter some characters
        self.visible.blockSignals(True)
        self.visible.setPlainText(self.hidden.text() if show else "")
        self.visible.blockSignals(False)
        self.visible.moveCursor(QTextCursor.MoveOperation.End)
        self.hidden.setVisible(not show)
        self.visible.setVisible(show)
        field = self.visible if show else self.hidden
        self.setFocusProxy(field)
        field.setFocus()
        self.resized.emit()

    def _save_visible(self):
        self.hidden.setText(self.visible.raw_text())
