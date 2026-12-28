import math
import os
import sys
import traceback

from PySide6.QtCore import QDateTime, QEvent, QLocale, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QMainWindow, QMessageBox,
                               QProgressBar, QStackedWidget)

import session
from backup import BackupError, LoginCanceledError, OldDataLeftError
from clipboard import MAX_SECONDS, Clipboard, ClipboardError
from gui.dialogs import (ContainerDialog, GoogleLoginDialog, SaveDialog,
                         SecretDialog)
from gui.inactivity import InactivityMonitor
from gui.login import LoginPage, RegisterPage
from gui.style import Button
from gui.system_lock import SystemLock
from gui.tasks import TaskRunner
from gui.vault_page import VaultPage
from models import ContainerNotFoundError, SecretNotFoundError
from vault_app import (AuthException, DeletionError, FileCorruptedException,
                       UserDeletedError)
from watch import now

DRIVE_NOT_DONE = "\nThe Google Drive operation has not been done."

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
        self.terminating = False    # The system has asked the program to end
        self.lock_when_idle = ""
        self.lock_error = False     # Whether that message tells of a failure
        self.focused = None
        self.question = None        # The open one, if any
        self.exit_code = 0
        self.linking = False        # Whether a Google login has been requested
        self.failing = False        # After an unexpected error
        self.close_error = None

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

        self.copied_until = 0
        self.copy_timer = QTimer(self, interval=200)
        self.copy_timer.timeout.connect(self._show_countdown)

        self.system = system or SystemLock(parent=self)
        self.system.locked.connect(lambda: self.lock(
            "The session has been closed because the screen was locked."))
        self.system.sleeping.connect(lambda: self.lock(
            "The session has been closed because the computer was suspended."))

        self.login_page.other_requested.connect(self.show_register)
        self.login_page.submitted.connect(self.login)
        self.register_page.other_requested.connect(lambda: self.show_login())
        self.register_page.submitted.connect(self.register)
        self.vault_page.logout_requested.connect(lambda: self.end_session())
        self.vault_page.reload_requested.connect(lambda: self.load_containers())
        self.vault_page.container_selected.connect(self.load_container)
        self.vault_page.new_container_requested.connect(self.new_container)
        self.vault_page.delete_container_requested.connect(self.delete_container)
        self.vault_page.new_secret_requested.connect(self.new_secret)
        self.vault_page.edit_secret_requested.connect(self.edit_secret)
        self.vault_page.delete_secret_requested.connect(self.delete_secret)
        self.vault_page.copy_requested.connect(self.copy_secret)
        self.vault_page.link_requested.connect(self.link_drive)
        self.vault_page.backup_requested.connect(self.back_up)
        self.vault_page.restore_requested.connect(self.restore)
        self.vault_page.delete_user_requested.connect(self.delete_user)
        self.login_page.restore_requested.connect(self.restore)
        self.show_login()

    ### Pages
    def show_login(self, message="", error=False):
        self.register_page.clear_passwords()
        self.pages.setCurrentWidget(self.login_page)
        self.login_page.open(message, error)
        self.login_page.restore_button.hide()
        self.runner.run(
            self.vault.has_local_data,
            lambda found: self.login_page.restore_button.setVisible(not found),
            lambda e: self.login_page.message.show_text(str(e), error=True)
            if isinstance(e, session.USER_ERRORS) else self.fail(e), blocking=False)

    def show_register(self):
        self.login_page.clear_passwords()
        self.pages.setCurrentWidget(self.register_page)
        self.register_page.open()

    ### Session
    def login(self, username, password):
        def attempt():
            try:
                self.vault.login(username, password)
            except FileCorruptedException:
                raise       # The user can be deleted if the password is right
            except Exception:
                self.vault.logout()
                raise

        self.runner.run(attempt, lambda _: self.start_session(), self._login_failed)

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
        elif isinstance(error, FileCorruptedException) and self.vault.user:
            self._offer_deletion(error)
            return
        self.login_page.open(f"Login failed: {error}", error=True)

    def _offer_deletion(self, error):
        """The password is right, but the data cannot be read."""
        self.failed_attempts = 0
        self.monitor.start()    # The keys are in memory, as in a session
        self.system.delay_sleep()
        self._confirm_user_deletion(
            f"Login failed: {error}\n\nWithout a backup, this user can only be "
            f"deleted. Delete '{self.vault.user.username}' and all their containers?",
            otherwise=lambda: self.end_session(f"Login failed: {error}", error=True))

    def register(self, username, password):
        def failed(error):
            if isinstance(error, (AuthException, *session.USER_ERRORS)):
                self.register_page.open(f"Registration failed: {error}", error=True)
            else:
                self.fail(error)

        self.runner.run(lambda: self.vault.register(username, password),
                        lambda _: self.start_session(), failed)

    def start_session(self):
        self.failed_attempts = 0
        self.vault_page.clear()
        self.vault_page.set_user(self.vault.user.username)
        self.pages.setCurrentWidget(self.vault_page)
        self.vault_page.container_list.setFocus()
        self.monitor.start()
        self.system.delay_sleep()
        self.load_containers()

    def end_session(self, message="", error=False):
        """Closes everything that belongs to the user and forgets the keys.

        What has been written and not saved is lost.

        Args:
            message: Why, for the login page.
            error: Whether it tells of a failure.
        """
        self.monitor.stop()
        self._close_dialogs()
        self.vault_page.clear()
        self.runner.forget_answers()
        self.show_login(message, error)
        self.runner.run(self._logout, lambda _: self.system.allow_sleep(), self.fail)

    def _close_dialogs(self):
        """Closes everything but the window, without saving."""
        self.inactivity_warning = None
        self.question = None
        for dialog in self.findChildren(SaveDialog):
            dialog.saving = False       # Otherwise it would stay open
        for dialog in self.findChildren(GoogleLoginDialog):
            dialog.deleteLater()        # It may be about to open
        for widget in QApplication.topLevelWidgets():
            if widget is not self:
                widget.close()

    def lock(self, message, error=False):
        """Closes the session, if any, when nobody is at the computer."""
        if self.runner.busy:    # A save is never interrupted
            self.lock_when_idle, self.lock_error = message, False
            self._hide_secrets()
            self._cancel_link()
        elif self.monitor.active:
            self.end_session(message, error)
        elif not self.failing:      # Otherwise it is already closed
            self.login_page.clear_passwords()
            self.register_page.clear_passwords()
            if self.question:
                self.question.close()
            self._forget_drive()

    def _add_to_lock(self, failure):
        """The session is about to be closed, and its messages with it."""
        self.lock_when_idle += failure
        self.lock_error = True

    def _forget_drive(self):
        """Without a session nobody will log out, for example after trying to
        restore a backup from the login page."""
        if not self.monitor.active:
            self.runner.run(self._logout, lambda _: None, self.fail)

    def _logout(self):
        self.vault.logout()
        session.delete_credentials()

    ### Operations
    def load_containers(self, select=None):
        self.runner.run(self.vault.list_containers,
                        lambda found: self._show_containers(found, select),
                        self.show_error, blocking=False)

    def _show_containers(self, containers, select):
        self.vault_page.show_containers(containers, select)
        if self.vault_page.container:
            self.load_container(self.vault_page.container)

    def load_container(self, container, last=False):
        def show(secrets):
            # Another one may have been selected meanwhile
            item = self.vault_page.container_list.currentItem()
            if item and item.data(Qt.ItemDataRole.UserRole).id == container.id:
                self.vault_page.show_container(container, secrets, last)

        def failed(error):
            self.vault_page.close_container()
            self.show_error(error)

        self.runner.run(lambda: self.vault.show_container(container.id),
                        show, failed, blocking=False)

    ### Changes
    def _open_dialog(self, dialog, save, then):
        """Opens a dialog that closes when its data has been saved.

        Args:
            save: Function that receives the data, in the other thread.
            then: Function that receives the result, after closing.
        """
        def saved(result):
            dialog.finish()
            then(result)

        def failed(error):
            dialog.show_error(error)    # What has been written is kept
            self._report_if_terminating(error)
            if isinstance(error, (ContainerNotFoundError, SecretNotFoundError)):
                self.load_containers()
            if (isinstance(error, UserDeletedError) or self.lock_when_idle
                    or not isinstance(error, session.USER_ERRORS)):
                self.show_error(error)

        dialog.submitted.connect(
            lambda data: self.runner.run(lambda: save(*data), saved, failed))
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()

    def new_container(self):
        self._open_dialog(ContainerDialog(self), self.vault.create_container,
                          lambda container: self.load_containers(container.id))

    def delete_container(self):
        container = self.vault_page.container
        if container:
            self._confirm(
                f"Delete the container '{container.name}' and all its secrets?",
                lambda: self.vault.delete_container(container.id),
                self.load_containers)

    def new_secret(self):
        container = self.vault_page.container
        if container:
            dialog = SecretDialog(parent=self)
            dialog.copy_requested.connect(self.copy)
            self._open_dialog(
                dialog, lambda *data: self.vault.add_secret(container.id, *data),
                lambda _: self.load_container(container, last=True))

    def edit_secret(self):
        container = self.vault_page.container
        secret = self.vault_page.selected_secret()
        if secret:
            self.vault_page.hide_content()
            dialog = SecretDialog(secret, self)
            dialog.copy_requested.connect(self.copy)
            self._open_dialog(
                dialog,
                lambda *data: self.vault.edit_secret(container.id, secret, *data),
                lambda _: self.load_container(container))

    def delete_secret(self):
        container = self.vault_page.container
        secret = self.vault_page.selected_secret()
        if secret:
            self._confirm(
                f"Delete the secret '{secret.name}'?",
                lambda: self.vault.delete_secret(container.id, secret),
                lambda: self.load_container(container))

    def _confirm(self, question, action, then):
        def failed(error):
            self.show_error(error)
            if self.monitor.active:
                self.load_containers()

        self._ask("Delete", session.printable(question), "It cannot be recovered.",
                  lambda: self.runner.run(action, lambda _: then(), failed))

    def _ask(self, accept, question, details, then, otherwise=None):
        """Asks before something that cannot be undone. By default it cancels.

        Args:
            then: What to do if the user accepts.
            otherwise: What to do if not. It is not called if the question is
                closed because the session ends.
        """
        box = QMessageBox(QMessageBox.Icon.Warning, accept, question, parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setInformativeText(details)
        accepted = Button(accept, look="danger")
        box.addButton(accepted, QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)

        def answered(_):    # Also with Esc or the button to close the window
            if self.question is not box:
                return
            self.question = None
            if box.clickedButton() is accepted:
                then()
            elif otherwise:
                otherwise()

        self.question = box
        box.finished.connect(answered)
        box.finished.connect(box.deleteLater)
        box.open()

    def delete_user(self):
        self._confirm_user_deletion(
            f"Delete the user '{self.vault.user.username}' and all their containers?")

    def _confirm_user_deletion(self, question, otherwise=None):
        def failed(error):
            if (isinstance(error, DeletionError)
                    or self.pages.currentWidget() is not self.vault_page):
                self.end_session(str(error), error=True)
            else:
                self.show_error(error)

        self._ask("Delete", question,
                  "It cannot be recovered. The backup in Google Drive, if any, "
                  "is not deleted.",
                  lambda: self.runner.run(
                      self.vault.delete_user,
                      lambda _: self.end_session("The user has been deleted."),
                      failed),
                  otherwise)

    ### Google Drive
    def _use_drive(self, action, then, text):
        """Runs an operation, after linking the account if it is not."""
        self.vault_page.hide_content()  # It can take long

        def failed(error):
            self.statusBar().clearMessage()
            if not isinstance(error, LoginCanceledError):
                self.show_error(error)
            elif self.lock_when_idle:
                self._add_to_lock(DRIVE_NOT_DONE)
            self._forget_drive()

        def done(result):
            self.statusBar().clearMessage()
            then(result)

        def run():
            self.statusBar().showMessage(text)
            self.runner.run(action, done, failed)

        if self.vault.is_google_drive_linked():
            run()
            return

        dialog = GoogleLoginDialog(self)
        dialog.rejected.connect(self._cancel_link)
        # With a saved access there is nothing to accept
        delay = QTimer(dialog, singleShot=True, interval=700)
        delay.timeout.connect(dialog.open)
        delay.start()

        def close_dialog():
            self.linking = False
            delay.stop()
            dialog.accept()
            dialog.deleteLater()

        def linked(_):
            close_dialog()
            self.statusBar().clearMessage()
            self._continue_drive(run)

        def not_linked(error):
            close_dialog()
            failed(error)

        self.statusBar().showMessage("Linking the Google Drive account\u2026")
        self.linking = True
        self.runner.run(self.vault.link_google_drive, linked, not_linked)

    def _cancel_link(self):
        """Stops waiting for the browser. Without a login, it would cancel the
        next one."""
        if self.linking:
            self.vault.cancel_google_login()

    def _continue_drive(self, step):
        """Does the next step, unless the session is about to be closed."""
        if self.lock_when_idle:
            self._add_to_lock(DRIVE_NOT_DONE)
        elif not self.close_when_idle:
            step()

    def link_drive(self):
        self._use_drive(lambda: None, lambda _: self.show_message(
            "Google Drive", "Google Drive account linked successfully.",
            QMessageBox.Icon.Information), "")

    def back_up(self):
        def ask(previous):
            def upload():
                self._use_drive(
                    lambda: self.vault.upload_backup(previous),
                    lambda _: self.show_message(
                        "Google Drive", "Backup to Google Drive completed successfully.",
                        QMessageBox.Icon.Information), "Uploading the backup\u2026")

            if previous:
                self._ask("Replace", "There is already a backup of "
                          f"{self._local_date(previous.date)}. Replace it with the "
                          "data of this computer?",
                          "The previous backup will be lost.", upload)
            else:
                upload()

        self._use_drive(
            self.vault.find_backup,
            lambda previous: self._continue_drive(lambda: ask(previous)),
            "Looking for the previous backup\u2026")

    @staticmethod
    def _local_date(date):
        """
        Args:
            date: In ISO format.
        """
        local = QDateTime.fromString(date, Qt.DateFormat.ISODate).toLocalTime()
        return QLocale().toString(local, QLocale.FormatType.ShortFormat) or date

    def restore(self):
        self._use_drive(
            self.vault.download_backup,
            lambda backup: self._continue_drive(lambda: self._confirm_restore(backup)),
            "Downloading the backup\u2026")

    def _confirm_restore(self, backup):
        def restore():
            self.runner.run(
                lambda: self.vault.restore_backup(backup),
                lambda _: self.end_session(
                    "Backup restored successfully. Log in again."),
                failed)

        def failed(error):
            if isinstance(error, OldDataLeftError):
                self.end_session(f"{error} Log in again.", error=True)
                return
            self.show_error(error)
            self._forget_drive()

        if backup is None:
            self._forget_drive()
            self.show_message(
                "Google Drive", "The local data is the same as the backup. "
                "Nothing to restore.", QMessageBox.Icon.Information)
        elif not backup.local_files:
            restore()
        else:
            self._ask("Replace", "The local data is different from the backup of "
                      f"{self._local_date(backup.date)}. Replace the data of ALL "
                      "the local users with the backup?",
                      "What is not in the backup will be lost. The session will "
                      "be closed.", restore, otherwise=self._forget_drive)

    ### Clipboard
    def copy_secret(self):
        if secret := self.vault_page.selected_secret():
            self.copy(secret.data)

    def copy(self, text):
        """Copies a text, which a separate process clears on time."""
        until = now() + MAX_SECONDS

        def copied(_):
            self.copied_until = until
            self._show_countdown()
            self.copy_timer.start()

        def failed(error):
            if isinstance(error, ClipboardError):
                self.show_message("The secret has not been copied", str(error))
            else:
                self.fail(error)

        self.runner.run(lambda: Clipboard().copy(text), copied, failed,
                        blocking=False)

    def _show_countdown(self):
        left = math.ceil(self.copied_until - now())
        if left > 0:
            self.statusBar().showMessage(
                f"Copied. The clipboard will be cleared within {left} seconds.")
        else:
            self.copy_timer.stop()
            self.statusBar().clearMessage()

    ### Messages
    def show_message(self, title, text, icon=QMessageBox.Icon.Warning, then=None):
        box = QMessageBox(icon, title, text, QMessageBox.StandardButton.Ok, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if then:
            box.finished.connect(lambda _: then())
        box.open()

    def _report_if_terminating(self, error):
        """The window is about to close, so nobody would see the error."""
        if self.terminating:
            self.exit_code = 1
            print(f"The last operation failed: {error}", file=sys.stderr)

    def show_error(self, error):
        self._report_if_terminating(error)
        if isinstance(error, UserDeletedError):
            self.end_session(f"{error} The session has been closed.", error=True)
        elif (isinstance(error, (*session.USER_ERRORS, BackupError))
                and self.lock_when_idle):
            self._add_to_lock(f"\nThe last operation failed: {error}")
        elif isinstance(error, (*session.USER_ERRORS, BackupError)):
            self.show_message("Error", str(error))
        else:
            self.fail(error)

    def fail(self, error):
        """An unexpected error is never hidden: the program ends.

        The session is closed before showing it, because the user may not be
        at the computer.
        """
        traceback.print_exception(error)
        self.exit_code = 1
        if self.failing:    # The first one is already being shown
            return
        self.failing = True
        self.monitor.stop()
        self._cancel_link()
        self.runner.forget_answers()
        self._close_dialogs()
        self.vault_page.clear()

        def show(result):
            if isinstance(result, Exception):   # Closing will try it again
                traceback.print_exception(result)
            self.system.allow_sleep()
            self.show_message("Unexpected error",
                              f"PyCryptoVault will be closed.\n\n"
                              f"{type(error).__name__}: {error}",
                              QMessageBox.Icon.Critical, then=self.close)

        self.runner.run(self._logout, show, show)

    def end(self):
        """Forgets the session and ends the program, whatever happens.

        Without a window, only close_error can tell what has failed.
        """
        self.monitor.stop()
        for step in (self.vault_page.clear, self.runner.stop, self._logout):
            try:
                step()
            except Exception as e:      # The others are still done
                traceback.print_exception(e)
                self.exit_code = 1
                self.close_error = e
        self.system.allow_sleep()
        self.closed.emit(self.exit_code)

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
            self.lock(message, self.lock_error)
            if self.runner.busy:
                return
        if self.close_when_idle:
            self.close_when_idle = False
            box = QApplication.activeModalWidget()
            if self.terminating or not box:
                self.close()
            elif isinstance(box, QMessageBox) and not self.failing:
                # The user sees the result before. After an unexpected error,
                # the window already closes. It is queued because the end of
                # the session also closes the message, and has to finish
                box.finished.connect(self.close, Qt.ConnectionType.QueuedConnection)
            # Otherwise it is a dialog that could not be saved, which is kept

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
            self._hide_secrets()
        return super().eventFilter(watched, event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            self._hide_secrets()
        super().changeEvent(event)

    def _hide_secrets(self):
        """What is being written is kept."""
        self.vault_page.hide_content()
        for dialog in self.findChildren(SecretDialog):
            dialog.hide_content()

    def terminate(self):
        """Closes the window when the system asks for it, after the current
        operation. Unlike close(), it does not wait for the user."""
        self.terminating = True
        self.close()

    def closeEvent(self, event):
        if self.runner.busy:    # A save is never interrupted
            self.close_when_idle = True
            self._cancel_link()
            event.ignore()
            return
        event.accept()
        self.end()
