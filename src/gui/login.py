from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout, QWidget)

from vault_app import AuthSystem

FORM_WIDTH = 380

def plain_label(text=""):
    """Label that never interprets its text as HTML."""
    label = QLabel(text, wordWrap=True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label

class _Form(QWidget):
    """Centered column with a title, some fields, a message and two buttons."""

    submitted = Signal(str, str)    # Username and password
    other_requested = Signal()

    def __init__(self, title, accept, other, parent=None):
        super().__init__(parent)
        heading = plain_label(title)
        font = heading.font()
        font.setPointSizeF(font.pointSizeF() * 1.6)
        font.setBold(True)
        heading.setFont(font)

        self.username = QLineEdit()
        self.password = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.fields = QFormLayout()
        self.fields.addRow("&Username:", self.username)
        self.fields.addRow("&Password:", self.password)
        self.message = plain_label()
        font = self.message.font()
        font.setBold(True)
        self.message.setFont(font)

        self.accept_button = QPushButton(accept, default=True)
        self.accept_button.clicked.connect(self.submit)
        self.other_button = QPushButton(other, flat=True)
        self.other_button.clicked.connect(self.other_requested)

        column = QWidget()
        column.setFixedWidth(FORM_WIDTH)
        self.column = QVBoxLayout(column)
        self.column.setSpacing(12)
        self.column.addWidget(heading)
        self.column.addLayout(self.fields)
        self.column.addWidget(self.message)
        self.column.addWidget(self.accept_button)
        self.column.addWidget(self.other_button)
        self.message.hide()

        outer = QHBoxLayout(self)
        outer.addStretch()
        outer.addWidget(column, alignment=Qt.AlignmentFlag.AlignCenter)
        outer.addStretch()

    def passwords(self):
        return [self.password]

    def open(self, message=""):
        self.clear_passwords()
        self.show_message(message)
        (self.password if self.username.text() else self.username).setFocus()

    def clear_passwords(self):
        for field in self.passwords():
            field.clear()

    def show_message(self, text):
        self.message.setText(text)
        self.message.setVisible(bool(text))

    def submit(self):
        username, password = self.username.text(), self.password.text()
        error = self.check(username, password)
        self.clear_passwords()
        self.show_message(error)
        if error:
            self.password.setFocus()
        else:
            self.submitted.emit(username, password)

    def check(self, username, password):
        """Returns what is wrong, or an empty text."""
        return "" if username and password else "Write the username and the password."

class LoginPage(_Form):
    restore_requested = Signal()

    def __init__(self, parent=None):
        super().__init__("PyCryptoVault", "Log in", "Create a new user", parent)
        # Only on a computer without data, where nobody can log in yet
        self.restore_button = QPushButton("Restore a backup from Google Drive",
                                          flat=True)
        self.restore_button.clicked.connect(lambda: self.restore_requested.emit())
        self.restore_button.hide()
        self.column.addWidget(self.restore_button)
        self.username.returnPressed.connect(self.password.setFocus)
        self.password.returnPressed.connect(self.submit)

class RegisterPage(_Form):
    def __init__(self, parent=None):
        self.confirmation = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        super().__init__("Create a new user", "Create user", "Back to log in", parent)
        self.fields.addRow("&Repeat password:", self.confirmation)
        self.username.returnPressed.connect(self.password.setFocus)
        self.password.returnPressed.connect(self.confirmation.setFocus)
        self.confirmation.returnPressed.connect(self.submit)

        def as_list(tips):
            return "\n".join(f"\u2022 {tip}" for tip in tips)

        self.column.insertWidget(2, plain_label(
            "Username:\n" + as_list(AuthSystem.USERNAME_TIP_CONTAINS)
            + "\n\nPassword:\n" + as_list(AuthSystem.PASSWORD_TIP_CONTAINS)
            + "\n\nThe password cannot be recovered. If you forget it, the "
              "secrets are lost."))

    def passwords(self):
        return [self.password, self.confirmation]

    def check(self, username, password):
        if error := super().check(username, password):
            return error
        if not AuthSystem.validate_username(username):
            return "The username is not valid."
        if not AuthSystem.validate_password(password, username):
            return "The password does not meet the requirements."
        if password != self.confirmation.text():
            return "The passwords do not match."
        return ""
