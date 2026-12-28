from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import (QFontDatabase, QIcon, QKeySequence, QShortcut,
                           QTextOption)
from PySide6.QtWidgets import (QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QPlainTextEdit,
                               QSplitter, QStackedWidget, QVBoxLayout, QWidget)

from gui.style import Button, EmptyState, heading, icon, plain_label
from session import printable

HIDDEN_CONTENT = "\u2022" * 8     # Does not reveal the length
ROW_MARGIN = 14     # Added to the height of the text in the lists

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

    def set_lines(self, lines):
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff if lines == 1
            else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        margins = 2 * (self.frameWidth() + int(self.document().documentMargin()) + 1)
        self.setFixedHeight(self.fontMetrics().lineSpacing() * lines + margins)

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

        self.reload_button = Button(icon_name="refresh-cw", shortcut="F5",
                                    toolTip="Refresh (F5)", flat=True)
        self.reload_button.setAccessibleName("Refresh")
        self.reload_button.clicked.connect(self.reload_requested)
        self.drive_button = self._menu_button("&Google Drive", "cloud", {
            "Link account": self.link_requested,
            "Back up now": self.backup_requested,
            "Restore backup\u2026": self.restore_requested})
        self.user_button = self._menu_button("", "user", {
            "&Log out": self.logout_requested,
            "&Delete user\u2026": self.delete_user_requested})
        self.user_button.menu().insertSeparator(self.user_button.menu().actions()[1])
        top = QHBoxLayout()
        top.addWidget(heading("PyCryptoVault", 1.2), 1)
        top.addWidget(self.reload_button)
        top.addWidget(self.drive_button)
        top.addWidget(self.user_button)

        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 6, 0)
        self.filter = QLineEdit(placeholderText="Search by name or ID",
                                clearButtonEnabled=True)
        self.filter.textChanged.connect(self._apply_filter)
        self.search_action = self.filter.addAction(
            QIcon(), QLineEdit.ActionPosition.LeadingPosition)
        self.container_list = QListWidget()
        self.container_list.currentItemChanged.connect(self._select_container)
        self.container_list.setAccessibleName("Containers")
        self.no_containers = plain_label()
        self.new_container_button = self._button(
            "&New container", "plus", self.new_container_requested)
        column.addWidget(self.filter)
        column.addWidget(self.container_list, 1)
        column.addWidget(self.no_containers)
        column.addWidget(self.new_container_button)

        self.container_label = heading(size=1.4)
        self.count_label = plain_label()
        self.new_secret_button = self._button(
            "New &secret", "plus", self.new_secret_requested)
        self.container_button = self._menu_button("", "ellipsis", {
            "Delete container\u2026": self.delete_container_requested})
        self.container_button.setToolTip("More options for the container")
        self.container_button.setAccessibleName("More options for the container")
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(self.container_label)
        titles.addWidget(self.count_label)
        header = QHBoxLayout()
        header.addLayout(titles, 1)
        header.addWidget(self.new_secret_button)
        header.addWidget(self.container_button)

        self.secret_list = SecretList()
        self.secret_list.currentRowChanged.connect(self._select_secret)
        self.secret_list.itemDoubleClicked.connect(self.toggle)
        self.secret_list.toggled.connect(self.toggle)
        self.secret_list.setAccessibleName("Secrets")
        for one in (self.container_list, self.secret_list):
            one.setIconSize(QSize(18, 18))
        self.first_secret_button = self._button(
            "Add the first secret", "plus", self.new_secret_requested, "primary")
        self.no_secrets = EmptyState(
            "key-round", "This container has no secrets.", self.first_secret_button)

        self.secret_label = plain_label()
        font = self.secret_label.font()
        font.setBold(True)
        self.secret_label.setFont(font)
        self.content = ContentView()
        self.copy_button = self._button(
            "&Copy", "copy", self.copy_requested, "primary")
        self.copy_button.setToolTip("Ctrl+C")
        self.show_button = Button(icon_name="eye")
        self.show_button.clicked.connect(self.toggle)
        self.edit_secret_button = self._button(
            "&Edit", "pencil", self.edit_secret_requested)
        self.delete_secret_button = self._button(
            "&Delete", "trash", self.delete_secret_requested, "danger")
        actions = QHBoxLayout()
        actions.addWidget(self.copy_button)
        actions.addWidget(self.show_button)
        actions.addWidget(self.edit_secret_button)
        actions.addStretch()
        actions.addWidget(self.delete_secret_button)
        self.secret_panel = QWidget()
        panel = QVBoxLayout(self.secret_panel)
        panel.setContentsMargins(0, 6, 0, 0)
        panel.addWidget(self.secret_label)
        panel.addWidget(self.content)
        panel.addLayout(actions)

        opened = QWidget()
        column = QVBoxLayout(opened)
        column.setContentsMargins(6, 0, 0, 0)
        column.addLayout(header)
        column.addWidget(self.no_secrets, 1)
        column.addWidget(self.secret_list, 1)
        column.addWidget(self.secret_panel)

        # Text fields use their own Ctrl+C when they have the focus
        copy = QShortcut(QKeySequence(QKeySequence.StandardKey.Copy), self,
                         context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        copy.activated.connect(self.copy_requested)

        self.first_container_button = self._button(
            "Create your first container", "plus", self.new_container_requested,
            "primary")
        self.right = QStackedWidget()
        self.right.addWidget(EmptyState(
            "folder", "Select a container to see its secrets."))
        self.right.addWidget(opened)
        self.right.addWidget(EmptyState(
            "folder", "Containers keep your secrets organized.",
            self.first_container_button))

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(left)
        splitter.addWidget(self.right)
        splitter.setSizes([260, 540])
        page = QVBoxLayout(self)
        page.addLayout(top)
        page.addWidget(splitter, 1)
        self._update_icons()
        self.clear()

    @staticmethod
    def _button(text, icon_name, signal, look=None):
        button = Button(text, icon_name, look)
        button.clicked.connect(lambda: signal.emit())
        return button

    @staticmethod
    def _menu_button(text, icon_name, actions):
        button = Button(text, icon_name)
        menu = QMenu(button)
        for name, signal in actions.items():
            menu.addAction(name).triggered.connect(lambda _, s=signal: s.emit())
        button.setMenu(menu)
        return button

    def clear(self):
        """Forgets everything about the user."""
        self.set_user("")
        self.filter.clear()
        self.show_containers([])
        self.right.setCurrentIndex(0)   # It is not known if there are any

    def set_user(self, username):
        self.user_button.setText(username)
        self.user_button.setAccessibleName(f"User: {username}")
        self.user_button.setShortcut("Alt+U")   # Changing the text removes it

    ### Icons
    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "right"):
            self._update_icons()

    def _update_icons(self):
        self.search_action.setIcon(icon("search"))
        self.container_icon, self.secret_icon = icon("folder"), icon("key-round")
        for one, image in ((self.container_list, self.container_icon),
                           (self.secret_list, self.secret_icon)):
            for i in range(one.count()):
                one.item(i).setIcon(image)

    def _new_item(self, text, image):
        item = QListWidgetItem(image, text)
        item.setSizeHint(QSize(0, self.fontMetrics().height() + ROW_MARGIN))
        return item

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
            item = self._new_item(printable(container.name), self.container_icon)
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
        if not self.container:
            self.right.setCurrentIndex(0 if containers else 2)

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
        self.count_label.clear()
        self.right.setCurrentIndex(0)

    def show_container(self, container, secrets, last=False):
        """
        Args:
            last: Whether to select the last secret, which has just been added.
        """
        row = len(secrets) - 1 if last else self.secret_list.currentRow() if (
            self.container and self.container.id == container.id) else 0
        self.container = container
        self.container_label.setText(printable(container.name))
        self.count_label.setText(
            "1 secret" if len(secrets) == 1 else f"{len(secrets)} secrets")
        self._set_secrets(secrets)
        self.secret_list.setCurrentRow(max(min(row, len(secrets) - 1), 0))
        self.right.setCurrentIndex(1)

    ### Secrets
    def _set_secrets(self, secrets):
        self.hide_content()
        self.secrets = secrets
        self.secret_list.clear()
        for secret in secrets:
            self.secret_list.addItem(self._new_item(
                printable(secret.name) or "(no name)", self.secret_icon))
        self.no_secrets.setVisible(not secrets)
        self.secret_list.setVisible(bool(secrets))
        self.secret_panel.setVisible(bool(secrets))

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
        self.content.set_lines(4 if self.revealed else 1)
        # The same shortcut for both. Alt+S is for a new secret
        self.show_button.setText("&Hide" if self.revealed else "S&how")
        self.show_button.set_icon_name("eye-off" if self.revealed else "eye")

    def hideEvent(self, event):
        self.hide_content()
        super().hideEvent(event)
