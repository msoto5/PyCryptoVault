"""What the window does when something unexpected fails."""
import sys
import threading

import pytest
import shiboken6
from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import pycryptovault_gui
import session
import vault_app
from gui.window import MainWindow
from session import USER_ERRORS
from test_gui import (app, clock, in_page, login, message, open_web,  # noqa: F401
                      other, visible_text, wait, window)
from test_gui_editing import click, dialog, save, stored
from vault_app import SaveError


def break_saving(monkeypatch, error):
    def fail(*args):
        raise error

    monkeypatch.setattr(vault_app.os, "replace", fail)


def shown_error(window):
    """The message of an unexpected error, once nothing is running."""
    box = message(window)
    return box.text() if box and not window.runner.busy else ""


### Unexpected errors
def test_unexpected_error_forgets_everything_before_showing_it(
        window, other, monkeypatch, tmp_path, capsys):
    (tmp_path / "credentials.json").write_text("access")
    page = open_web(window)
    page.edit_secret_button.click()
    form = dialog(window)
    form.content.show_box.setChecked(True)
    break_saving(monkeypatch, RuntimeError("broken"))
    save(window)
    wait(lambda: "broken" in shown_error(window))
    assert not shiboken6.isValid(form)
    assert window.vault.user is None and window.vault.c_manager is None
    assert not page.secrets and not (tmp_path / "credentials.json").exists()
    assert not window.system.delayed

    window.system.locked.emit()     # Nothing changes while it is shown
    wait(lambda: "broken" in shown_error(window))
    message(window).close()
    wait(lambda: not window.isVisible())
    assert window.exit_code == 1 and "RuntimeError" in capsys.readouterr().err


def test_unexpected_error_closes_the_open_questions(window, other, capsys):
    page = open_web(window)
    page.delete_secret_button.click()
    window.fail(RuntimeError("broken"))
    wait(lambda: "broken" in shown_error(window))
    boxes = [w for w in QApplication.topLevelWidgets() if w.isVisible() and w is not window]
    assert boxes == [message(window)]
    assert len(stored()) == 3


def test_failed_save_keeps_what_was_written(window, other, monkeypatch):
    page = open_web(window)
    page.edit_secret_button.click()
    form = dialog(window)
    form.content.set_text("mine")
    with monkeypatch.context() as m:
        break_saving(m, OSError(28, "No space left on device"))
        save(window)
        wait(lambda: not window.runner.busy)
        assert "No space left" in form.message.text()
    assert form.isVisible() and form.content.text() == "mine" and not message(window)
    assert window.vault.user and window.exit_code == 0
    assert stored()[0] == ("clave1", "valor1")
    save(window)        # It can be tried again
    wait(lambda: page.secrets[0].data == "mine")
    assert SaveError in USER_ERRORS


### Errors in the code that receives the answers
@pytest.fixture
def hook(window, monkeypatch):
    monkeypatch.setattr(sys, "excepthook", pycryptovault_gui.error_handler(window))


def test_lock_is_done_even_if_the_answer_fails(window, other, hook, capsys):
    page = open_web(window)
    page.toggle()
    end = threading.Event()

    def broken(_):
        raise RuntimeError("broken")

    window.runner.run(lambda: end.wait(10), broken, window.fail)
    window.system.locked.emit()
    end.set()
    wait(lambda: "broken" in shown_error(window))
    assert window.vault.user is None and not page.secrets
    assert "valor" not in visible_text(page) and not window.monitor.active
    message(window).close()
    wait(lambda: not window.isVisible())
    assert window.exit_code == 1


def test_error_while_showing_another_one_ends_the_program(
        window, other, hook, monkeypatch, capsys):
    open_web(window)
    codes = []
    window.closed.connect(codes.append)

    def broken():
        raise RuntimeError("second")

    with monkeypatch.context() as m:
        m.setattr(window.vault_page, "clear", broken)
        window.runner.run(lambda: None, lambda _: 1 / 0, window.fail)
        wait(lambda: codes)
    assert codes[0] == 1 and window.vault.user is None
    errors = capsys.readouterr().err
    assert "ZeroDivisionError" in errors and "second" in errors


### Closing the window
def test_window_ends_even_if_the_access_cannot_be_deleted(
        window, other, monkeypatch, capsys):
    open_web(window)
    codes = []
    window.closed.connect(codes.append)

    def fail():
        raise PermissionError("credentials.json")

    monkeypatch.setattr(session, "delete_credentials", fail)
    window.close()
    assert codes == [1] and not window.isVisible()
    assert window.vault.user is None and not window.system.delayed
    assert "credentials.json" in str(window.close_error)
    assert "PermissionError" in capsys.readouterr().err


def test_window_ends_even_if_it_cannot_be_cleared(
        window, other, monkeypatch, capsys):
    open_web(window)
    codes = []
    window.closed.connect(codes.append)

    def broken():
        raise RuntimeError("broken")

    with monkeypatch.context() as m:
        m.setattr(window.vault_page, "clear", broken)
        window.close()      # Without an exception, which Qt cannot handle
    assert codes == [1] and window.vault.user is None and not window.isVisible()
    assert "broken" in capsys.readouterr().err


def test_error_while_closing_is_shown_at_the_end(
        app, vaults_dir, monkeypatch, tmp_path, capsys):  # noqa: F811
    shown = []

    def fail():
        raise PermissionError("credentials.json")

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(session, "delete_credentials", fail)
    monkeypatch.setattr(pycryptovault_gui, "QApplication", lambda args: app)
    monkeypatch.setattr(pycryptovault_gui.signal, "signal", lambda *args: None)
    monkeypatch.setattr(pycryptovault_gui.QMessageBox, "critical",
                        lambda *args: shown.append(args[-1]))
    QTimer.singleShot(200, lambda: [
        w.close() for w in app.topLevelWidgets() if isinstance(w, MainWindow)])
    assert pycryptovault_gui.main() == 1
    assert len(shown) == 1 and "credentials.json" in shown[0]


def close_while_saving(window, monkeypatch, close):
    """Asks to close during a save that fails. Returns the open dialog."""
    page = open_web(window)
    page.edit_secret_button.click()
    form = dialog(window)
    form.content.set_text("mine")
    started, end = threading.Event(), threading.Event()

    def fail(*args):
        started.set()
        end.wait(10)
        raise SaveError("No space left")

    monkeypatch.setattr(window.vault, "edit_secret", fail)
    save(window)
    wait(started.is_set)
    close()
    assert window.isVisible()       # A save is never interrupted
    end.set()
    wait(lambda: not window.runner.busy)
    return form


def test_failed_save_keeps_the_window_if_the_user_closes_it(
        window, other, monkeypatch):
    form = close_while_saving(window, monkeypatch, window.close)
    assert window.isVisible() and form.isVisible()
    assert form.content.text() == "mine" and window.vault.user


def test_failed_save_does_not_stop_the_system_from_ending_the_program(
        window, other, monkeypatch, capsys):
    close_while_saving(window, monkeypatch, window.terminate)
    wait(lambda: not window.isVisible())
    assert window.vault.user is None and window.exit_code == 1
    assert "No space left" in capsys.readouterr().err


### Minimizing
def test_minimizing_hides_the_secret_that_is_being_written(window, other):
    page = open_web(window)
    page.edit_secret_button.click()
    form = dialog(window)
    form.content.show_box.setChecked(True)
    QTest.keyClicks(form.content.visible, "z")
    window.showMinimized()
    wait(lambda: not form.content.visible.toPlainText())
    assert not form.content.show_box.isChecked()
    assert form.content.text() == "valor1z"


def test_lock_while_saving_hides_the_secret(window, other, monkeypatch):
    page = open_web(window)
    page.edit_secret_button.click()
    form = dialog(window)
    form.content.show_box.setChecked(True)
    end = threading.Event()
    edit = window.vault.edit_secret
    monkeypatch.setattr(window.vault, "edit_secret",
                        lambda *args: (end.wait(10), edit(*args)))
    save(window)
    window.system.locked.emit()
    assert window.runner.busy and not form.content.visible.toPlainText()
    end.set()
    wait(lambda: in_page(window, window.login_page))
    assert stored()[0] == ("clave1", "valor1")
