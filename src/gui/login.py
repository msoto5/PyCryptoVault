from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFormLayout, QHBoxLayout, QLineEdit,
                               QPushButton, QVBoxLayout, QWidget)

from gui.style import Banner, Button, IconLabel, Rule, heading, plain_label
from vault_app import AuthSystem

FORM_WIDTH = 380

class _Form(QWidget):
    """Centered column with a title, some fields, a message and two buttons."""

    submitted = Signal(str, str)    # Username and password
    other_requested = Signal()

    def __init__(self, title, accept, other, parent=None):
        super().__init__(parent)
        self.username = QLineEdit()
        self.password = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.fields = QFormLayout()
        self.fields.addRow("&Username:", self.username)
        self.fields.addRow("&Password:", self.password)
        self.message = Banner()

        self.accept_button = Button(accept, look="primary", default=True)
        self.accept_button.clicked.connect(self.submit)
        self.other_button = QPushButton(other, flat=True)
        self.other_button.clicked.connect(self.other_requested)

        column = QWidget()
        column.setFixedWidth(FORM_WIDTH)
        self.column = QVBoxLayout(column)
        self.column.setSpacing(12)
        row = QHBoxLayout()
        row.addWidget(IconLabel("lock", 24))
        row.addWidget(heading(title), 1)
        self.column.addLayout(row)
        self.column.addLayout(self.fields)
        self.column.addWidget(self.message)
        self.column.addWidget(self.accept_button)
        self.column.addWidget(self.other_button)

        outer = QHBoxLayout(self)
        outer.addStretch()
        outer.addWidget(column, alignment=Qt.AlignmentFlag.AlignCenter)
        outer.addStretch()

    def passwords(self):
        return [self.password]

    def open(self, message="", error=False):
        self.clear_passwords()
        self.message.show_text(message, error)
        (self.password if self.username.text() else self.username).setFocus()

    def clear_passwords(self):
        for field in self.passwords():
            field.clear()

    def submit(self):
        username, password = self.username.text(), self.password.text()
        error = self.check(username, password)
        self.clear_passwords()
        self.message.show_text(error, error=True)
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

        self.username_rules = {Rule(text): is_met for text, is_met
                               in AuthSystem.USERNAME_RULES.items()}
        self.password_rules = {Rule(text): is_met for text, is_met
                               in AuthSystem.PASSWORD_RULES.items()}
        self.same = Rule("Both passwords are the same")
        self.fields.insertRow(1, self._as_list(self.username_rules))
        self.fields.insertRow(3, self._as_list(self.password_rules))
        self.fields.addRow(self._as_list([self.same]))
        self.column.insertWidget(2, plain_label(
            "The password cannot be recovered. If you forget it, the secrets "
            "are lost."))
        for field in (self.username, self.password, self.confirmation):
            field.textChanged.connect(self._check_rules)

    @staticmethod
    def _as_list(rules):
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(4, 0, 0, 4)
        column.setSpacing(2)
        for rule in rules:
            column.addWidget(rule)
        return box

    def _check_rules(self):
        username, password = self.username.text(), self.password.text()
        for rule, is_met in self.username_rules.items():
            rule.set_met(is_met(username) if username else None)
        for rule, is_met in self.password_rules.items():
            # Without a username, one of them cannot be checked yet
            rule.set_met(is_met(password, username or password + " ")
                         if password else None)
        repeated = self.confirmation.text()
        self.same.set_met(repeated == password if repeated else None)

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
