from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog,
                               QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLineEdit, QRadioButton, QSpinBox, QVBoxLayout,
                               QWidget)

from gui.secret_field import SecretField
from gui.style import Banner, Button, plain_label
from models import InvalidSecretNameError
from passwords import (CHARACTER_SETS, DEFAULT_LENGTH, MAX_LENGTH, MIN_LENGTH,
                       PasswordOptionsError, generate_password)
from session import check_secret_name

class SaveDialog(QDialog):
    """Dialog that stays open until its data has been saved."""

    submitted = Signal(tuple)

    def __init__(self, title, parent=None):
        super().__init__(parent, windowTitle=title)
        self.saving = False
        self._focused = None    # When it started to save
        self.setMinimumWidth(440)
        self.form = QFormLayout()
        self.message = Banner()
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.save_button = Button("&Save", look="primary")
        self.buttons.addButton(self.save_button,
                               QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self._submit)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addStretch()
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)
        self.save_button.setDefault(True)   # Only works inside the dialog

    def data(self):
        """Returns what the user has written, or raises why it is not valid."""
        raise NotImplementedError

    def _submit(self):
        try:
            data = self.data()
        except (InvalidSecretNameError, PasswordOptionsError) as e:
            self.show_error(e)
            return
        self.saving = True
        self._focused = self.focusWidget()
        self.setEnabled(False)
        self.submitted.emit(data)

    def show_error(self, error):
        self.saving = False
        self.setEnabled(True)
        if self._focused:       # Disabling it may have moved the focus to Cancel
            self._focused.setFocus()
        self.message.show_text(str(error), error=True)
        self.adjustSize()

    def finish(self):
        self.saving = False
        self.accept()

    def reject(self):
        if not self.saving:
            super().reject()

class GoogleLoginDialog(QDialog):
    """Shown while the user accepts the access in the browser."""

    def __init__(self, parent=None):
        super().__init__(parent, windowTitle="Google Drive")
        self.message = plain_label(
            "Accept the access to Google Drive in your browser.")
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.buttons.rejected.connect(self.reject)
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)

class ContainerDialog(SaveDialog):
    def __init__(self, parent=None):
        super().__init__("New container", parent)
        self.name = QLineEdit()
        self.form.addRow("&Name:", self.name)

    def data(self):
        return (self.name.text(),)

class SecretDialog(SaveDialog):
    """Adds or edits a secret, whose content is written or generated."""

    copy_requested = Signal(str)

    def __init__(self, secret=None, parent=None):
        super().__init__("Edit secret" if secret else "New secret", parent)
        self.name = QLineEdit()
        self.write = QRadioButton("&Write the content", checked=True)
        self.generate = QRadioButton("&Generate a random password")
        self.content = SecretField()
        self.content.copy_requested.connect(self.copy_requested)
        self.content.resized.connect(self.adjustSize)

        self.length = QSpinBox(minimum=MIN_LENGTH, maximum=MAX_LENGTH,
                               value=DEFAULT_LENGTH)
        self.sets = {name: QCheckBox(name.capitalize(), checked=True)
                     for name in CHARACTER_SETS}
        self.options = QWidget()
        options = QFormLayout(self.options)
        options.setContentsMargins(0, 0, 0, 0)
        options.addRow("&Length:", self.length)
        row = QHBoxLayout()
        for box in self.sets.values():
            row.addWidget(box)
        row.addStretch()
        options.addRow("Characters:", row)
        note = "The password is saved without showing it."
        if secret:
            note += (" It replaces the current content, which cannot be "
                     "recovered.")
        options.addRow(plain_label(note))

        self.form.addRow("&Name:", self.name)
        self.form.addRow(self.write)
        self.form.addRow(self.content)
        self.form.addRow(self.generate)
        self.form.addRow(self.options)
        self.modes = QButtonGroup(self)
        self.modes.addButton(self.write)
        self.modes.addButton(self.generate)
        self.generate.toggled.connect(self._update_mode)
        self._update_mode()
        self.finished.connect(self._forget)
        if secret:
            self.name.setText(secret.name)
            self.content.set_text(secret.data)

    def _update_mode(self):
        self.content.setVisible(self.write.isChecked())
        self.options.setVisible(self.generate.isChecked())
        self.adjustSize()

    def hide_content(self):
        self.content.show_box.setChecked(False)

    def _forget(self):
        self.name.clear()
        self.content.clear()

    def data(self):
        name = self.name.text()
        check_secret_name(name)
        if self.write.isChecked():
            return name, self.content.text()
        return name, generate_password(
            self.length.value(),
            [name for name, box in self.sets.items() if box.isChecked()])
