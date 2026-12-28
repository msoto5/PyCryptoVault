import os
import traceback

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (QApplication, QMainWindow, QMessageBox,
                               QProgressBar, QStackedWidget)

import session
from gui.inactivity import InactivityMonitor
from gui.login import LoginPage, RegisterPage
from gui.system_lock import SystemLock
from gui.tasks import TaskRunner
from gui.vault_page import VaultPage
from vault_app import AuthException, UserDeletedError

class MainWindow(QMainWindow):
    """The only window. It has one session at most.

    The vault is only used through the runner, never from this thread.
    """

    closed = Signal(int)    # Exit code of the program

    def __init__(self, vault, timeout=session.SESSION_TIMEOUT, system=None):
        super().__init__()
        self.vault = vault
        self.failed_attempts = 0
        self.close_when_idle = False
        self.lock_when_idle = ""
        self.focused = None
        self.exit_code = 0

        self.login_page = LoginPage()
        self.register_page = RegisterPage()
        self.vault_page = VaultPage()
        self.pages = QStackedWidget()
        for page in (self.login_page, self.register_page, self.vault_page):
            self.pages.addWidget(page)
        self.setCentralWidget(self.pages)
        self.setWindowTitle("PyCryptoVault")
        self.resize(860, 560)

        self.progress = QProgressBar(textVisible=False)
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(140)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().addPermanentWidget(self.progress)
        self.progress.hide()

        self.runner = TaskRunner(self)
        self.runner.busy_changed.connect(self._set_busy)
        self.runner.idle.connect(self._finish_pending)
        self.monitor = InactivityMonitor(
            QApplication.instance(), timeout, lambda: self.runner.busy, self)
        self.monitor.warning.connect(self._warn_inactivity)
        self.monitor.resumed.connect(self._hide_warning)
        self.monitor.expired.connect(
            lambda: self.end_session("The session has been closed due to inactivity."))
        self.inactivity_warning = None

        self.system = system or SystemLock(parent=self)
        self.system.locked.connect(lambda: self.lock(
            "The session has been closed because the screen was locked."))
        self.system.sleeping.connect(lambda: self.lock(
            "The session has been closed because the computer was suspended."))

        self.login_page.other_requested.connect(self.show_register)
        self.login_page.submitted.connect(self.login)
        self.register_page.other_requested.connect(self.show_login)
        self.register_page.submitted.connect(self.register)
        self.vault_page.logout_requested.connect(self.end_session)
        self.vault_page.reload_requested.connect(self.load_containers)
        self.vault_page.container_selected.connect(self.load_container)
        self.show_login()

    ### Pages
    def show_login(self, message=""):
        self.register_page.clear_passwords()
        self.pages.setCurrentWidget(self.login_page)
        self.login_page.open(message)

    def show_register(self):
        self.login_page.clear_passwords()
        self.pages.setCurrentWidget(self.register_page)
        self.register_page.open()

    ### Session
    def login(self, username, password):
        self.runner.run(lambda: self.vault.login(username, password),
                        lambda _: self.start_session(), self._login_failed)

    def _login_failed(self, error):
        if isinstance(error, AuthException):
            self.failed_attempts += 1
            if self.failed_attempts >= session.MAX_LOGIN_ATTEMPTS:
                self.show_message("Too many failed attempts",
                                  "PyCryptoVault will be closed.",
                                  then=self.close)
                return
        elif not isinstance(error, session.USER_ERRORS):
            self.fail(error)
            return
        self.login_page.open(f"Login failed: {error}")

    def register(self, username, password):
        def failed(error):
            if isinstance(error, (AuthException, *session.USER_ERRORS)):
                self.register_page.open(f"Registration failed: {error}")
            else:
                self.fail(error)

        self.runner.run(lambda: self.vault.register(username, password),
                        lambda _: self.start_session(), failed)

    def start_session(self):
        self.failed_attempts = 0
        self.vault_page.clear()
        self.vault_page.user_label.setText(f"User: {self.vault.user.username}")
        self.pages.setCurrentWidget(self.vault_page)
        self.vault_page.container_list.setFocus()
        self.monitor.start()
        self.system.delay_sleep()
        self.load_containers()

    def end_session(self, message=""):
        """Closes everything that belongs to the user and forgets the keys.

        What has been written and not saved is lost.
        """
        self.monitor.stop()
        self.inactivity_warning = None
        for widget in QApplication.topLevelWidgets():
            if widget is not self:
                widget.close()
        self.vault_page.clear()
        self.show_login(message)
        self.runner.forget_answers()
        self.runner.run(self._logout, lambda _: self.system.allow_sleep(), self.fail)

    def lock(self, message):
        """Closes the session, if any, when nobody is at the computer."""
        if self.runner.busy:    # A save is never interrupted
            self.lock_when_idle = message
        elif self.monitor.active:
            self.end_session(message)
        else:
            self.login_page.clear_passwords()
            self.register_page.clear_passwords()

    def _logout(self):
        self.vault.logout()
        session.delete_credentials()

    ### Operations
    def load_containers(self):
        self.runner.run(self.vault.list_containers, self._show_containers,
                        self.show_error, blocking=False)

    def _show_containers(self, containers):
        self.vault_page.show_containers(containers)
        if self.vault_page.container:
            self.load_container(self.vault_page.container)

    def load_container(self, container):
        def show(secrets):
            # Another one may have been selected meanwhile
            item = self.vault_page.container_list.currentItem()
            if item and item.data(Qt.ItemDataRole.UserRole).id == container.id:
                self.vault_page.show_container(container, secrets)

        def failed(error):
            self.vault_page.close_container()
            self.show_error(error)

        self.runner.run(lambda: self.vault.show_container(container.id),
                        show, failed, blocking=False)

    ### Messages
    def show_message(self, title, text, icon=QMessageBox.Icon.Warning, then=None):
        box = QMessageBox(icon, title, text, QMessageBox.StandardButton.Ok, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if then:
            box.finished.connect(lambda _: then())
        box.open()

    def show_error(self, error):
        if isinstance(error, UserDeletedError):
            self.end_session(f"{error} The session has been closed.")
        elif isinstance(error, session.USER_ERRORS):
            self.show_message("Error", str(error))
        else:
            self.fail(error)

    def fail(self, error):
        """An unexpected error is never hidden: the program ends."""
        traceback.print_exception(error)
        self.exit_code = 1
        self.monitor.stop()
        self.vault_page.clear()
        self.show_message("Unexpected error",
                          f"PyCryptoVault will be closed.\n\n"
                          f"{type(error).__name__}: {error}",
                          QMessageBox.Icon.Critical, then=self.close)

    ### Inactivity
    def _warn_inactivity(self, seconds):
        if not self.inactivity_warning:
            box = QMessageBox(QMessageBox.Icon.Warning, "Are you still there?", "",
                              parent=QApplication.activeModalWidget() or self)
            box.addButton("Stay logged in", QMessageBox.ButtonRole.AcceptRole)
            self.inactivity_warning = box
            box.open()
            QApplication.alert(self)
        self.inactivity_warning.setText(
            f"The session will be closed in {seconds} seconds due to inactivity. "
            "What has not been saved will be lost.")

    def _hide_warning(self):
        if self.inactivity_warning:
            box, self.inactivity_warning = self.inactivity_warning, None
            box.close()
            box.deleteLater()

    ### Window
    def _set_busy(self, busy):
        self.progress.setVisible(busy)
        if busy:
            self.focused = self.focusWidget()
        self.centralWidget().setEnabled(not busy)
        if not busy:
            if self.focused:    # A disabled widget loses the focus
                self.focused.setFocus()

    def _finish_pending(self):
        """Does what had to wait for the operation that has just ended."""
        if self.lock_when_idle:
            message, self.lock_when_idle = self.lock_when_idle, ""
            self.lock(message)
            if self.runner.busy:
                return
        if self.close_when_idle:
            self.close_when_idle = False
            if not QApplication.activeModalWidget():    # It may be an error
                self.close()

    def bring_to_front(self, token=""):
        """
        Args:
            token: Permission of the desktop to take the focus, on Wayland.
        """
        if token:
            os.environ["XDG_ACTIVATION_TOKEN"] = token
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event):
        super().showEvent(event)
        self.windowHandle().installEventFilter(self)

    def eventFilter(self, watched, event):
        # On Wayland, a program is not told that it has been minimized, only
        # that its window cannot be seen
        if (event.type() == QEvent.Type.Expose and watched is self.windowHandle()
                and not watched.isExposed()):
            self.vault_page.hide_content()
        return super().eventFilter(watched, event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            self.vault_page.hide_content()
        super().changeEvent(event)

    def closeEvent(self, event):
        if self.runner.busy:    # A save is never interrupted
            self.close_when_idle = True
            event.ignore()
            return
        self.monitor.stop()
        self.vault_page.clear()
        self.runner.stop()
        self._logout()
        self.system.allow_sleep()
        event.accept()
        self.closed.emit(self.exit_code)
