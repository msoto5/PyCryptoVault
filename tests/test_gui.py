import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEventLoop, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QExposeEvent, QGuiApplication, QKeySequence, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QAbstractButton, QApplication, QLabel,
                               QMessageBox)

import backup
import gui.window
import pycryptovault_gui
from clipboard import ClipboardError
from gui import inactivity
from gui.dialogs import SecretDialog
from gui.inactivity import InactivityMonitor
from gui.single_instance import SingleInstance
from gui.vault_page import HIDDEN_CONTENT
from gui.window import MainWindow
from locking import VaultBusyError
from migration import MigrationError, Migrated
from vault_app import PyCryptoVault, VaultFileManager

USER = "test_user"
PASSWORD = "Contrasena-1234!"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait(condition, seconds=15):
    """Runs the events until the condition is true."""
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "It has not happened in time"
        loop = QEventLoop()
        QTimer.singleShot(10, loop.quit)
        loop.exec()


class FakeSystem(QObject):
    """The tests do not depend on the screen of whoever runs them."""

    locked = Signal()
    sleeping = Signal()
    delayed = False

    def delay_sleep(self):
        self.delayed = True

    def allow_sleep(self):
        self.delayed = False


class FakeClipboard:
    """The tests never use the real clipboard."""

    copied = []
    error = None

    def __init__(self):
        if self.error:
            raise ClipboardError(self.error)

    def copy(self, text):
        self.copied.append(text)


@pytest.fixture
def window(app, vaults_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "CREDENTIALS_PATH", str(tmp_path / "credentials.json"))
    monkeypatch.setattr(gui.window, "Clipboard", FakeClipboard)
    FakeClipboard.copied = []
    FakeClipboard.error = None
    system = FakeSystem()
    window = MainWindow(PyCryptoVault(), system=system)
    window.show()
    yield window
    for widget in QApplication.topLevelWidgets():
        if widget is not window:
            widget.close()
    window.monitor.stop()
    window.close()
    wait(lambda: not window.isVisible())
    app.removeEventFilter(window.monitor)


@pytest.fixture
def other(vaults_dir):
    """A session in another client, with some data."""
    vault = PyCryptoVault()
    vault.register(USER, PASSWORD)
    vault.create_container("bank")
    vault.create_container("web")
    for i in (1, 2, 3):
        vault.add_secret_search("web", f"clave{i}", f"valor{i}")
    return vault


def choose(button, text):
    """Uses an option of the menu of a button."""
    next(a for a in button.menu().actions()
         if a.text().replace("&", "").startswith(text)).trigger()


def fill(form, username, password):
    form.username.setText(username)
    form.password.setText(password)
    QTest.keyClick(form.password, Qt.Key.Key_Return)


def in_page(window, page):
    return window.pages.currentWidget() is page and not window.runner.busy


def login(window):
    fill(window.login_page, USER, PASSWORD)
    page = window.vault_page
    wait(lambda: in_page(window, page) and page.container_list.count())


def open_web(window):
    login(window)
    page = window.vault_page
    page.container_list.setCurrentRow(1)
    wait(lambda: page.container and page.secrets)
    return page


def message(window):
    boxes = [w for w in window.findChildren(QMessageBox) if w.isVisible()]
    return boxes[0] if boxes else None


def visible_text(page):
    names = [page.secret_list.item(i).text() for i in range(page.secret_list.count())]
    return "\n".join([*names, page.secret_label.text(), page.content.toPlainText()])


### Login and registration
def test_register_and_log_out(window, tmp_path):
    credentials = tmp_path / "credentials.json"
    credentials.write_text("access")
    form = window.register_page
    window.login_page.other_button.click()
    form.username.setText(USER)
    for password, repeated, error in [("weak", "weak", "requirements"),
                                      (PASSWORD, "other", "match")]:
        form.password.setText(password)
        form.confirmation.setText(repeated)
        form.accept_button.click()
        assert error in form.message.text()
        assert not form.password.text() and not form.confirmation.text()

    form.password.setText(PASSWORD)
    form.confirmation.setText(PASSWORD)
    form.accept_button.click()
    assert not window.centralWidget().isEnabled()   # While the keys are created
    wait(lambda: in_page(window, window.vault_page))
    assert USER in window.vault_page.user_button.text()

    choose(window.vault_page.user_button, "Log out")
    wait(lambda: in_page(window, window.login_page))
    assert window.vault.user is None
    assert not credentials.exists()
    assert not window.vault_page.user_button.text()


def test_existing_user_cannot_be_registered(window, other):
    window.show_register()
    form = window.register_page
    form.username.setText(USER)
    form.password.setText(PASSWORD)
    form.confirmation.setText(PASSWORD)
    form.accept_button.click()
    wait(lambda: not window.runner.busy and form.message.text())
    assert "already exists" in form.message.text()


def test_closes_after_three_failed_logins(window, other, monkeypatch):
    form = window.login_page
    for _ in range(2):
        fill(form, USER, "wrong")
        wait(lambda: not window.runner.busy and form.message.text())
        assert "incorrect" in form.message.text() and not form.password.text()
    fill(form, USER, "wrong")
    wait(lambda: message(window))
    assert "Too many" in message(window).windowTitle()
    message(window).close()
    wait(lambda: not window.isVisible())


def test_busy_data_does_not_count_as_a_failed_login(window, other, monkeypatch):
    def busy(*args):
        raise VaultBusyError()

    monkeypatch.setattr(window.vault, "login", busy)
    fill(window.login_page, USER, PASSWORD)
    wait(lambda: not window.runner.busy and window.login_page.message.text())
    assert "Another PyCryptoVault session" in window.login_page.message.text()
    assert window.failed_attempts == 0


### Containers and secrets
def test_only_the_selected_secret_is_revealed(window, other):
    page = open_web(window)
    assert "clave1" in visible_text(page) and "clave3" in visible_text(page)
    assert "valor" not in visible_text(page)
    page.show_button.click()
    assert "valor1" in visible_text(page) and "valor2" not in visible_text(page)
    QTest.keyClick(page.secret_list, Qt.Key.Key_Down)
    assert "valor" not in visible_text(page)
    QTest.keyClick(page.secret_list, Qt.Key.Key_Return)
    assert "valor2" in visible_text(page)
    QTest.keyClick(page.secret_list, Qt.Key.Key_Space)
    assert "valor" not in visible_text(page)


def test_content_is_hidden_when_it_is_not_in_view(window, other, monkeypatch):
    page = open_web(window)
    page.toggle()
    window.showMinimized()
    wait(lambda: page.content.toPlainText() == HIDDEN_CONTENT)
    window.showNormal()
    assert "valor" not in visible_text(page)

    page.toggle()
    monkeypatch.setattr(type(window.windowHandle()), "isExposed", lambda self: False)
    QApplication.sendEvent(window.windowHandle(), QExposeEvent(QRegion()))
    assert "valor" not in visible_text(page)

    page.toggle()
    page.container_list.setCurrentRow(0)
    assert "valor" not in visible_text(page) and not page.secrets
    wait(lambda: page.container)
    assert page.no_secrets.isVisible() and not page.secret_panel.isVisible()


def test_content_cannot_be_selected_or_interpreted(window, other):
    web = other.list_containers("web")
    data = "<b>bold</b>\u202e\x1b[2J"
    other.edit_secret(web.id, other.show_container(web.id)[0], "<i>name</i>", data)
    page = open_web(window)
    page.toggle()
    assert page.content.toPlainText() == "<b>bold</b>\\u202e\\x1b[2J"
    assert page.secret_label.text() == "<i>name</i>"
    assert page.secret_label.textFormat() == Qt.TextFormat.PlainText

    clipboard = QGuiApplication.clipboard()
    clipboard.setText("before")
    QTest.mouseDClick(page.content.viewport(), Qt.MouseButton.LeftButton)
    QTest.keySequence(page.content, "Ctrl+A")
    QTest.keySequence(page.content, "Ctrl+C")
    assert not page.content.textCursor().hasSelection()
    assert clipboard.text() == "before"


def test_filter_by_name_or_id(window, other):
    login(window)
    page = window.vault_page

    def visible():
        items = [page.container_list.item(i) for i in range(page.container_list.count())]
        return [item.text() for item in items if not item.isHidden()]

    assert visible() == ["bank", "web"]
    page.filter.setText("WE")
    assert visible() == ["web"]
    page.filter.setText(other.list_containers("bank").id)
    assert visible() == ["bank"]
    page.filter.setText("nothing")
    assert visible() == [] and page.no_containers.isVisible()


def test_refresh_shows_the_changes_of_other_sessions(window, other):
    page = open_web(window)
    page.secret_list.setCurrentRow(1)
    page.toggle()
    other.create_container("new")
    other.add_secret_search("web", "clave4", "valor4")
    page.reload_button.click()
    wait(lambda: page.container_list.count() == 3 and len(page.secrets) == 4)
    assert page.selected_secret().name == "clave2"
    assert "valor" not in visible_text(page)

    other.delete_container_search("web")
    page.reload_button.click()
    wait(lambda: page.container_list.count() == 2)
    assert page.container is None and not page.secrets


def test_container_deleted_in_another_session(window, other):
    login(window)
    other.delete_container_search("web")
    window.vault_page.container_list.setCurrentRow(1)
    wait(lambda: message(window))
    assert "not found" in message(window).text()
    assert window.vault_page.container is None


def test_deleted_user_ends_the_session(window, other):
    open_web(window)
    other.delete_user()
    window.vault_page.reload_button.click()
    wait(lambda: in_page(window, window.login_page))
    assert "has been deleted" in window.login_page.message.text()
    assert window.vault.user is None and not window.vault_page.secrets


def test_unexpected_error_closes_the_program(window, other, monkeypatch, capsys):
    page = open_web(window)

    def fail():
        raise RuntimeError("broken")

    monkeypatch.setattr(window.vault, "list_containers", fail)
    page.reload_button.click()
    wait(lambda: message(window))
    assert "broken" in message(window).text() and not page.secrets
    message(window).close()
    wait(lambda: not window.isVisible())
    assert window.exit_code == 1
    assert "RuntimeError" in capsys.readouterr().err


def test_closing_waits_for_the_current_operation(window):
    done = []
    window.runner.run(lambda: time.sleep(0.3), done.append, done.append)
    window.close()
    assert window.isVisible() and not done
    wait(lambda: not window.isVisible())
    assert done == [None]


def test_error_while_closing_is_shown(window):
    def fail():
        time.sleep(0.2)
        raise VaultBusyError()

    window.runner.run(fail, lambda _: None, window.show_error)
    window.close()
    wait(lambda: message(window))
    assert "Another PyCryptoVault session" in message(window).text()
    assert window.isVisible()


### Inactivity
@pytest.fixture
def clock(monkeypatch):
    """Clock that only moves when the test says so."""
    now = [1000.0]
    monkeypatch.setattr(inactivity, "_now", lambda: now[0])
    return now


def test_inactivity_warns_and_closes_the_session(window, other, clock):
    page = open_web(window)
    page.toggle()
    window.show_message("Some", "dialog")
    clock[0] += 269
    assert window.monitor._check() and not window.inactivity_warning
    clock[0] += 2
    window.monitor._check()
    assert "29 seconds" in window.inactivity_warning.text()
    clock[0] += 29
    wait(lambda: in_page(window, window.login_page))
    assert "inactivity" in window.login_page.message.text()
    assert window.vault.user is None and window.vault.c_manager is None
    assert not page.secrets and "valor" not in visible_text(page)
    assert not message(window) and not window.inactivity_warning


def test_any_activity_keeps_the_session(window, other, clock):
    page = open_web(window)
    clock[0] += 280
    window.monitor._check()
    assert window.inactivity_warning
    QTest.keyClick(page.secret_list, Qt.Key.Key_Down)
    assert not window.inactivity_warning
    clock[0] += 200
    assert window.monitor._check() and window.vault.user


def test_first_key_after_the_time_is_over_is_ignored(window, other, clock):
    page = open_web(window)
    clock[0] += 1000    # For example, the computer was suspended
    QTest.keyClick(page.secret_list, Qt.Key.Key_Return)
    assert not page.revealed and not page.secrets
    wait(lambda: in_page(window, window.login_page))
    assert window.vault.user is None


def test_time_does_not_run_while_working(app, clock):
    busy = [True]
    monitor = InactivityMonitor(app, 300, lambda: busy[0])
    expired = []
    monitor.expired.connect(lambda: expired.append(1))
    monitor.start()
    clock[0] += 1000
    assert monitor._check()
    busy[0] = False
    assert monitor._check() and not expired
    clock[0] += 301
    assert not monitor._check() and expired
    app.removeEventFilter(monitor)


### Locked or suspended computer
@pytest.mark.parametrize("reason", ["locked", "suspended"])
def test_session_ends_when_the_computer_is_left(window, other, reason):
    page = open_web(window)
    page.toggle()
    window.show_message("Some", "dialog")
    assert window.system.delayed
    (window.system.locked if reason == "locked" else window.system.sleeping).emit()
    assert "valor" not in visible_text(page) and not page.secrets
    assert not message(window)
    wait(lambda: in_page(window, window.login_page))
    assert reason in window.login_page.message.text()
    assert window.vault.user is None
    assert not window.system.delayed    # It can sleep once the keys are forgotten


def test_locking_while_logging_in_does_not_leave_a_session(window, other):
    fill(window.login_page, USER, PASSWORD)
    window.system.locked.emit()
    assert window.runner.busy
    wait(lambda: in_page(window, window.login_page) and window.login_page.message.text())
    assert "locked" in window.login_page.message.text()
    assert window.vault.user is None and not window.monitor.active


def test_locking_without_a_session_forgets_the_typed_password(window):
    window.login_page.username.setText(USER)
    window.login_page.password.setText(PASSWORD)
    window.system.locked.emit()
    assert not window.login_page.password.text()
    assert not window.login_page.message.text()


### Single instance
@pytest.fixture
def runtime_dir(monkeypatch):
    # The path of a socket is limited to about 100 characters
    with tempfile.TemporaryDirectory(dir="/tmp") as path:
        monkeypatch.setenv("XDG_RUNTIME_DIR", path)
        yield Path(path)


def test_second_window_shows_the_first_one(app, vaults_dir, runtime_dir):
    first = SingleInstance(str(vaults_dir))
    assert first.acquire()
    tokens = []
    first.show_requested.connect(tokens.append)

    code = ("import sys, paths, vault_app, pycryptovault_gui\n"
            "paths.PROJECT_ROOT = '/nonexistent'\n"
            "vault_app.VaultFileManager.DATA_PATH = sys.argv[1]\n"
            "sys.exit(pycryptovault_gui.main())")
    second = subprocess.Popen(
        [sys.executable, "-c", code, str(vaults_dir)],
        cwd=os.path.dirname(pycryptovault_gui.__file__), stdout=subprocess.PIPE,
        text=True, env={**os.environ, "XDG_ACTIVATION_TOKEN": "token-1"})
    wait(lambda: second.poll() is not None, seconds=30)
    assert "already open" in second.communicate()[0]
    assert second.returncode == 0 and tokens == ["token-1"]
    assert all(path.stat().st_mode & 0o077 == 0 for path in runtime_dir.iterdir())

    other_data = SingleInstance(str(vaults_dir) + "-other")
    assert other_data.acquire()
    other_data.release()
    first.release()
    again = SingleInstance(str(vaults_dir))
    assert again.acquire()
    again.release()


def test_window_that_does_not_answer_is_reported(app, vaults_dir, runtime_dir):
    first = SingleInstance(str(vaults_dir))
    assert first.acquire()
    first._server.close()
    second = SingleInstance(str(vaults_dir))
    assert not second.acquire()
    assert not second.show_other(seconds=0.3)
    first.release()


def test_main_opens_and_closes_the_window(app, vaults_dir, runtime_dir, monkeypatch, tmp_path):
    monkeypatch.setattr(backup, "CREDENTIALS_PATH", str(tmp_path / "credentials.json"))
    monkeypatch.setattr(pycryptovault_gui, "QApplication", lambda args: app)
    monkeypatch.setattr(pycryptovault_gui.signal, "signal", lambda *args: None)
    monkeypatch.setattr(VaultFileManager, "DATA_PATH", str(vaults_dir))

    def close():
        for widget in app.topLevelWidgets():
            if isinstance(widget, MainWindow) and widget.isVisible():
                widget.close()

    QTimer.singleShot(200, close)
    assert pycryptovault_gui.main() == 0


### Keyboard
def shortcuts(widget):
    """Keys of the visible buttons and labels."""
    found = [(w.shortcut() if kind is QAbstractButton
              else QKeySequence.mnemonic(w.text())).toString()
             for kind in (QAbstractButton, QLabel) for w in widget.findChildren(kind)
             if w.isVisible() and (kind is QAbstractButton or w.buddy())]
    return sorted(filter(None, found))


def test_shortcuts_are_not_repeated(window, other):
    window.show_register()
    pages = [shortcuts(window)]
    window.show_login()
    pages.append(shortcuts(window))
    page = open_web(window)
    pages.append(shortcuts(window))
    page.show_button.click()
    pages.append(shortcuts(window))
    page.edit_secret_button.click()
    dialog, = window.findChildren(SecretDialog)
    pages.append(shortcuts(dialog))
    dialog.generate.setChecked(True)
    pages.append(shortcuts(dialog))
    dialog.reject()
    for found in pages:
        assert found and len(set(found)) == len(found), found


def test_same_shortcut_shows_and_hides_the_secret(window, other):
    page = open_web(window)
    assert (QKeySequence.mnemonic(page.show_button.text()) == QKeySequence("Alt+H"))
    page.show_button.click()
    assert (QKeySequence.mnemonic(page.show_button.text()) == QKeySequence("Alt+H"))


### Data of version 1.0
@pytest.mark.parametrize("result, is_error", [
    (Migrated("moved"), False), (Migrated("there is more", True), True)])
def test_main_tells_that_the_data_has_been_moved(
        app, vaults_dir, runtime_dir, monkeypatch, tmp_path, result, is_error):
    monkeypatch.setattr(backup, "CREDENTIALS_PATH", str(tmp_path / "credentials.json"))
    monkeypatch.setattr(pycryptovault_gui, "QApplication", lambda args: app)
    monkeypatch.setattr(pycryptovault_gui.signal, "signal", lambda *args: None)
    monkeypatch.setattr(pycryptovault_gui, "migrate", lambda: result)
    shown = []

    def close():
        for widget in app.topLevelWidgets():
            if isinstance(widget, MainWindow) and widget.isVisible():
                banner = widget.login_page.message
                shown.append((banner.text(), banner.is_error, banner.isVisible()))
                widget.close()

    QTimer.singleShot(400, close)
    assert pycryptovault_gui.main() == 0
    assert shown == [(result.text, is_error, True)]


def test_main_does_not_open_the_window_if_the_data_cannot_be_moved(
        app, vaults_dir, runtime_dir, monkeypatch):
    def fail():
        raise MigrationError("old", "new", "disk full")

    shown = []
    monkeypatch.setattr(pycryptovault_gui, "QApplication", lambda args: app)
    monkeypatch.setattr(pycryptovault_gui, "migrate", fail)
    monkeypatch.setattr(pycryptovault_gui, "MainWindow", None)
    monkeypatch.setattr(pycryptovault_gui.QMessageBox, "critical",
                        lambda *args: shown.append(args[-1]))
    assert pycryptovault_gui.main() == 1
    assert "disk full" in shown[0]
    again = SingleInstance(str(vaults_dir))
    assert again.acquire()      # It can be opened again
    again.release()
