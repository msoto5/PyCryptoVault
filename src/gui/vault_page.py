from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (QFontDatabase, QKeySequence, QShortcut,
                           QTextOption)
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QPlainTextEdit,
                               QPushButton, QSplitter, QStackedWidget,
                               QVBoxLayout, QWidget)

from gui.login import plain_label
from session import printable

HIDDEN_CONTENT = "********"     # Does not reveal the length

class ContentView(QPlainTextEdit):
    """Shows the content of a secret, or hides it.

    The text cannot be selected: on Linux, that copies it to a clipboard which
    is never cleared.
    """

    def __init__(self, parent=None):
        super().__init__(parent, readOnly=True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.setUndoRedoEnabled(False)
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))

class SecretList(QListWidget):
    toggled = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.toggled.emit()
        else:
            super().keyPressEvent(event)

class VaultPage(QWidget):
    """Containers on the left, and the secrets of the selected one on the right."""

    container_selected = Signal(object)
    reload_requested = Signal()
    logout_requested = Signal()
    new_container_requested = Signal()
    delete_container_requested = Signal()
    new_secret_requested = Signal()
    edit_secret_requested = Signal()
    delete_secret_requested = Signal()
    copy_requested = Signal()
    link_requested = Signal()
    backup_requested = Signal()
    restore_requested = Signal()
    delete_user_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.container = None       # The one shown on the right
        self.secrets = []
        self.revealed = False

        self.user_label = plain_label()
        self.reload_button = QPushButton("&Refresh", shortcut="F5")
        self.reload_button.clicked.connect(self.reload_requested)
        self.drive_button = self._menu_button("&Google Drive", {
            "Link account": self.link_requested,
            "Back up now": self.backup_requested,
            "Restore backup\u2026": self.restore_requested})
        self.user_button = self._menu_button("&User", {
            "Delete user\u2026": self.delete_user_requested})
        self.logout_button = QPushButton("&Log out")
        self.logout_button.clicked.connect(self.logout_requested)
        top = QHBoxLayout()
        top.addWidget(self.user_label, 1)
        top.addWidget(self.reload_button)
        top.addWidget(self.drive_button)
        top.addWidget(self.user_button)
        top.addWidget(self.logout_button)

        self.filter = QLineEdit(placeholderText="Search by name or ID",
                                clearButtonEnabled=True)
        self.filter.textChanged.connect(self._apply_filter)
        self.container_list = QListWidget()
        self.container_list.currentItemChanged.connect(self._select_container)
        self.no_containers = plain_label()
        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 6, 0)
        column.addWidget(QLabel("Containers"))
        column.addWidget(self.filter)
        column.addWidget(self.container_list, 1)
        column.addWidget(self.no_containers)
        self.new_container_button = self._button(
            "&New container", self.new_container_requested)
        self.delete_container_button = self._button(
            "Delete", self.delete_container_requested)
        row = QHBoxLayout()
        row.addWidget(self.new_container_button, 1)
        row.addWidget(self.delete_container_button)
        column.addLayout(row)

        self.container_label = plain_label()
        font = self.container_label.font()
        font.setBold(True)
        self.container_label.setFont(font)
        self.secret_list = SecretList()
        self.secret_list.currentRowChanged.connect(self._select_secret)
        self.secret_list.itemDoubleClicked.connect(self.toggle)
        self.secret_list.toggled.connect(self.toggle)
        self.no_secrets = plain_label("There are no secrets.")
        self.secret_label = plain_label()
        self.show_button = QPushButton()
        self.show_button.clicked.connect(self.toggle)
        self.content = ContentView()
        self.content.setFixedHeight(self.fontMetrics().height() * 6)
        self.secret_panel = QWidget()
        panel = QVBoxLayout(self.secret_panel)
        panel.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(self.secret_label, 1)
        row.addWidget(self.show_button)
        self.copy_button = self._button("&Copy", self.copy_requested)
        self.copy_button.setToolTip("Ctrl+C")
        row.addWidget(self.copy_button)
        panel.addLayout(row)
        panel.addWidget(self.content)
        opened = QWidget()
        column = QVBoxLayout(opened)
        column.setContentsMargins(6, 0, 0, 0)
        column.addWidget(self.container_label)
        column.addWidget(self.no_secrets, 1, Qt.AlignmentFlag.AlignTop)
        column.addWidget(self.secret_list, 1)
        column.addWidget(self.secret_panel)
        self.new_secret_button = self._button(
            "New &secret", self.new_secret_requested)
        self.edit_secret_button = self._button("&Edit", self.edit_secret_requested)
        self.delete_secret_button = self._button(
            "&Delete", self.delete_secret_requested)
        row = QHBoxLayout()
        row.addWidget(self.new_secret_button)
        row.addStretch()
        row.addWidget(self.edit_secret_button)
        row.addWidget(self.delete_secret_button)
        column.addLayout(row)

        # Text fields use their own Ctrl+C when they have the focus
        copy = QShortcut(QKeySequence(QKeySequence.StandardKey.Copy), self,
                         context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        copy.activated.connect(self.copy_requested)

        nothing = plain_label("Select a container to see its secrets.")
        nothing.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.right = QStackedWidget()
        self.right.addWidget(nothing)
        self.right.addWidget(opened)

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(left)
        splitter.addWidget(self.right)
        splitter.setSizes([260, 540])
        page = QVBoxLayout(self)
        page.addLayout(top)
        page.addWidget(splitter, 1)
        self.clear()

    @staticmethod
    def _button(text, signal):
        button = QPushButton(text)
        button.clicked.connect(lambda: signal.emit())
        return button

    @staticmethod
    def _menu_button(text, actions):
        button = QPushButton(text)
        menu = QMenu(button)
        for name, signal in actions.items():
            menu.addAction(name).triggered.connect(lambda _, s=signal: s.emit())
        button.setMenu(menu)
        return button

    def clear(self):
        """Forgets everything about the user."""
        self.user_label.clear()
        self.filter.clear()
        self.show_containers([])
        self.close_container()

    ### Containers
    def show_containers(self, containers, select=None):
        """Shows the list, keeping the selection if it is still there.

        Args:
            select: ID of a container to open.
        """
        selected = self.container.id if self.container else None
        self.container_list.blockSignals(True)
        self.container_list.clear()
        for container in sorted(containers, key=lambda c: c.name.casefold()):
            item = QListWidgetItem(printable(container.name))
            item.setData(Qt.ItemDataRole.UserRole, container)
            item.setToolTip(container.id)
            self.container_list.addItem(item)
            if container.id == selected:
                self.container_list.setCurrentItem(item)
        self.container_list.blockSignals(False)
        if not self.container_list.currentItem():
            self.close_container()
        if select:
            self.filter.clear()
        self._apply_filter()
        for i in range(self.container_list.count()):
            item = self.container_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole).id == select:
                self.container_list.setCurrentItem(item)

    def _apply_filter(self):
        text = self.filter.text().strip().casefold()
        visible = 0
        for i in range(self.container_list.count()):
            item = self.container_list.item(i)
            container = item.data(Qt.ItemDataRole.UserRole)
            matches = text in container.name.casefold() or container.id.startswith(text)
            item.setHidden(not matches)
            visible += matches
        self.no_containers.setText("No matches." if self.container_list.count()
                                   else "There are no containers.")
        self.no_containers.setVisible(not visible)

    def _select_container(self, item):
        self.close_container()
        if item:
            self.container_selected.emit(item.data(Qt.ItemDataRole.UserRole))

    def close_container(self):
        self.container = None
        self._set_secrets([])
        self.container_label.clear()
        self.right.setCurrentIndex(0)
        self.delete_container_button.setEnabled(False)

    def show_container(self, container, secrets, last=False):
        """
        Args:
            last: Whether to select the last secret, which has just been added.
        """
        row = len(secrets) - 1 if last else self.secret_list.currentRow() if (
            self.container and self.container.id == container.id) else 0
        self.container = container
        self.delete_container_button.setEnabled(True)
        self.container_label.setText(printable(container.name))
        self._set_secrets(secrets)
        self.secret_list.setCurrentRow(max(min(row, len(secrets) - 1), 0))
        self.right.setCurrentIndex(1)

    ### Secrets
    def _set_secrets(self, secrets):
        self.hide_content()
        self.secrets = secrets
        self.secret_list.clear()
        for secret in secrets:
            self.secret_list.addItem(printable(secret.name) or "(no name)")
        self.no_secrets.setVisible(not secrets)
        self.secret_list.setVisible(bool(secrets))
        self.secret_panel.setVisible(bool(secrets))
        self.edit_secret_button.setEnabled(bool(secrets))
        self.delete_secret_button.setEnabled(bool(secrets))

    def selected_secret(self):
        row = self.secret_list.currentRow()
        return self.secrets[row] if 0 <= row < len(self.secrets) else None

    def _select_secret(self):
        self.hide_content()

    def hide_content(self):
        self.revealed = False
        self._update_content()

    def toggle(self):
        self.revealed = not self.revealed and self.selected_secret() is not None
        self._update_content()

    def _update_content(self):
        secret = self.selected_secret()
        self.secret_label.setText(printable(secret.name) if secret else "")
        self.content.setPlainText(printable(secret.data) if self.revealed
                                  else HIDDEN_CONTENT)
        # The same shortcut for both. Alt+S is for a new secret
        self.show_button.setText("&Hide" if self.revealed else "S&how")

    def hideEvent(self, event):
        self.hide_content()
        super().hideEvent(event)
