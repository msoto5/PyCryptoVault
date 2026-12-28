import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

import gui.window
from passwords import CHARACTER_SETS
from test_gui import (PASSWORD, USER, FakeClipboard, app, choose, clock,  # noqa: F401
                      in_page, login, message, open_web, other, visible_text,
                      wait, window)
from vault_app import PyCryptoVault

SRC = Path(gui.window.__file__).parent.parent


def dialog(window):
    found = [w for w in window.findChildren(QDialog) if w.isVisible()]
    return found[0] if found else None


def save(window):
    QTest.keyClick(dialog(window), Qt.Key.Key_Return)


def click(window, text):
    """Clicks a button of the open question."""
    next(b for b in message(window).buttons() if b.text().replace("&", "") == text).click()


def stored(container="web"):
    vault = PyCryptoVault()
    vault.login(USER, PASSWORD)
    return [(s.name, s.data) for s in vault.show_container_search(container)]


### Containers
def test_create_container_and_open_it(window, other):
    login(window)
    page = window.vault_page
    page.filter.setText("web")
    page.new_container_button.click()
    save(window)
    wait(lambda: not window.runner.busy)
    assert "cannot be empty" in dialog(window).message.text()
    dialog(window).name.setText("new")
    save(window)
    wait(lambda: page.container and page.container.name == "new")
    assert not dialog(window) and page.container_list.count() == 3
    assert not page.filter.text()
    assert "new" in [c.name for c in other.list_containers()]


def test_delete_container_asks_first(window, other):
    login(window)
    page = window.vault_page
    assert not page.container_button.isVisible()
    page.container_list.setCurrentRow(1)
    wait(lambda: page.secrets)
    choose(page.container_button, "Delete container")
    assert "'web'" in message(window).text()
    QTest.keyClick(message(window), Qt.Key.Key_Return)      # Cancel by default
    wait(lambda: not message(window))
    assert len(other.list_containers()) == 2

    choose(page.container_button, "Delete container")
    click(window, "Delete")
    wait(lambda: page.container_list.count() == 1)
    assert page.container is None and not page.secrets
    assert [c.name for c in other.list_containers()] == ["bank"]


### Secrets
def test_add_secret(window, other):
    page = open_web(window)
    page.new_secret_button.click()
    dialog(window).name.setText("clave4")
    dialog(window).content.setFocus()
    QTest.keyClicks(dialog(window).content.hidden, "nuevo valor")
    save(window)
    wait(lambda: len(page.secrets) == 4)
    assert not dialog(window) and page.selected_secret().name == "clave4"
    assert "valor" not in visible_text(page)
    assert stored()[-1] == ("clave4", "nuevo valor")


def test_edit_secret_keeps_every_character(window, other):
    data = "a\u00a0b\nc\td \u2028 \x1b" + "\u4e00" * 40000
    web = other.list_containers("web")
    other.edit_secret(web.id, other.show_container(web.id)[1], "clave2", data)
    page = open_web(window)
    page.secret_list.setCurrentRow(1)
    page.toggle()
    page.edit_secret_button.click()
    assert not page.revealed
    form = dialog(window)
    assert form.content.hidden.isVisible() and not form.content.visible.isVisible()
    form.content.show_box.setChecked(True)
    form.content.show_box.setChecked(False)
    form.name.setText("other")
    save(window)
    wait(lambda: page.secrets[1].name == "other")
    assert page.secret_list.currentRow() == 1
    assert stored()[1] == ("other", data)

    page.edit_secret_button.click()
    form = dialog(window)
    form.content.show_box.setChecked(True)
    QTest.keyClicks(form.content.visible, "z")
    assert form.content.text() == data + "z"
    form.reject()
    wait(lambda: not dialog(window))
    assert stored()[1] == ("other", data)


def test_name_is_checked(window, other):
    page = open_web(window)
    page.edit_secret_button.click()
    dialog(window).name.setText("  ")
    save(window)
    assert "Secret names" in dialog(window).message.text()
    assert stored()[0] == ("clave1", "valor1")


def test_generate_password(window, other):
    page = open_web(window)
    page.edit_secret_button.click()
    form = dialog(window)
    form.generate.setChecked(True)
    assert form.options.isVisible() and not form.content.isVisible()
    form.length.setValue(12)
    for box in form.sets.values():
        box.setChecked(False)
    save(window)
    assert "at least one" in form.message.text()
    form.sets["digits"].setChecked(True)
    save(window)
    wait(lambda: page.secrets[0].data != "valor1")
    (name, password), *_ = stored()
    assert name == "clave1" and len(password) == 12
    assert set(password) <= set(CHARACTER_SETS["digits"])
    assert password not in visible_text(page)


def test_delete_secret(window, other):
    page = open_web(window)
    page.secret_list.setCurrentRow(1)
    page.delete_secret_button.click()
    assert "'clave2'" in message(window).text()
    click(window, "Delete")
    wait(lambda: len(page.secrets) == 2)
    assert [name for name, _ in stored()] == ["clave1", "clave3"]


def test_secret_changed_in_another_session_is_not_overwritten(window, other):
    page = open_web(window)
    page.edit_secret_button.click()
    form = dialog(window)
    form.content.set_text("mine")
    web = other.list_containers("web")
    other.edit_secret(web.id, other.show_container(web.id)[0], "clave1", "theirs")
    save(window)
    wait(lambda: page.secrets and page.secrets[0].data == "theirs")
    assert "changed or deleted" in form.message.text()
    assert form.isVisible() and form.content.text() == "mine"
    assert stored()[0] == ("clave1", "theirs")

    form.reject()
    page.delete_secret_button.click()
    other.edit_secret(web.id, other.show_container(web.id)[0], "clave1", "again")
    click(window, "Delete")
    wait(lambda: message(window) and "changed or deleted" in message(window).text())
    assert len(stored()) == 3


def test_deleted_user_closes_the_dialog(window, other):
    page = open_web(window)
    page.new_secret_button.click()
    dialog(window).name.setText("a")
    other.delete_user()
    save(window)
    wait(lambda: in_page(window, window.login_page))
    assert not dialog(window)
    assert "has been deleted" in window.login_page.message.text()


def test_dialog_cannot_be_closed_while_saving(window, other):
    page = open_web(window)
    page.new_secret_button.click()
    form = dialog(window)
    form.name.setText("a")
    save(window)
    form.close()
    assert form.isVisible() and window.runner.busy
    wait(lambda: len(page.secrets) == 4)
    assert not dialog(window)


def test_inactivity_discards_what_was_being_written(window, other, clock):  # noqa: F811
    page = open_web(window)
    page.edit_secret_button.click()
    form = dialog(window)
    form.content.set_text("half written")
    clock[0] += 280
    window.monitor._check()
    assert window.inactivity_warning.isVisible()
    clock[0] += 30
    wait(lambda: in_page(window, window.login_page))
    assert not dialog(window) and window.vault.user is None
    assert stored()[0] == ("clave1", "valor1")


### Clipboard
def test_copy_the_selected_secret(window, other, clock, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gui.window, "now", lambda: clock[0])
    page = open_web(window)
    page.secret_list.setCurrentRow(1)
    QTest.keySequence(page.secret_list, "Ctrl+C")
    wait(lambda: FakeClipboard.copied)
    wait(window.copy_timer.isActive)
    assert FakeClipboard.copied == ["valor2"] and not page.revealed
    assert "within 10 seconds" in window.statusBar().currentMessage()
    clock[0] += 7
    wait(lambda: "within 3 seconds" in window.statusBar().currentMessage())
    clock[0] += 3
    wait(lambda: not window.statusBar().currentMessage())
    assert not window.copy_timer.isActive()

    page.copy_button.click()
    wait(lambda: len(FakeClipboard.copied) == 2)
    page.container_list.setFocus()
    QTest.keySequence(page.container_list, "Ctrl+C")
    wait(lambda: FakeClipboard.copied == ["valor2"] * 3)


def test_failed_copy_is_explained(window, other, monkeypatch):
    page = open_web(window)
    monkeypatch.setattr(FakeClipboard, "error", "xclip is missing")
    page.copy_button.click()
    wait(lambda: message(window))
    assert "xclip is missing" in message(window).text()
    assert not window.statusBar().currentMessage() and page.secrets


def test_copy_and_cut_in_the_field_use_the_same_clipboard(window, other):
    page = open_web(window)
    page.edit_secret_button.click()
    field = dialog(window).content
    QTest.keySequence(field.hidden, "Ctrl+A")
    QTest.keySequence(field.hidden, "Ctrl+C")
    field.show_box.setChecked(True)
    QTest.keySequence(field.visible, "Ctrl+A")
    QTest.keySequence(field.visible, "Ctrl+C")
    wait(lambda: FakeClipboard.copied == ["valor1"])
    assert field.text() == "valor1"
    QTest.keySequence(field.visible, "Ctrl+X")
    wait(lambda: FakeClipboard.copied == ["valor1", "valor1"])
    assert field.text() == ""
    assert QApplication.clipboard().text() not in ("valor1", "alor")


@pytest.mark.skipif(not (shutil.which("Xvfb") and shutil.which("xclip")),
                    reason="xclip and Xvfb are not installed")
def test_selecting_text_does_not_copy_it():
    """In a virtual screen, because the offscreen one has no primary selection."""
    code = """if True:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QLineEdit
        from gui.secret_field import SecretField
        app = QApplication([])
        clipboard = app.clipboard()
        assert clipboard.supportsSelection()

        def selected_by(field, widget, act):
            clipboard.setText('old', clipboard.Mode.Selection)
            act(widget)
            app.processEvents()
            return clipboard.text(clipboard.Mode.Selection)

        def drag(widget):
            target = getattr(widget, 'viewport', lambda: widget)()
            QTest.mousePress(target, Qt.LeftButton, pos=QPoint(60, 10))
            QTest.mouseMove(target, QPoint(2, 10))
            QTest.mouseRelease(target, Qt.LeftButton, pos=QPoint(2, 10))

        def keys(widget):
            QTest.keySequence(widget, 'Ctrl+A')

        normal = QLineEdit('SECRET')
        normal.show()
        assert selected_by(normal, normal, keys) == 'SECRET'     # The danger exists
        field = SecretField()
        field.set_text('SECRET')
        field.show()
        for show in (False, True):
            field.show_box.setChecked(show)
            for act in (drag, keys):
                widget = field.visible if show else field.hidden
                assert 'SEC' not in selected_by(field, widget, act), (show, act)
        assert field.visible.textCursor().selectedText() == 'SECRET'
        print('ok')
    """
    read, write = os.pipe()
    server = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write), "-nolisten", "tcp", "-noreset"],
        pass_fds=[write], stderr=subprocess.DEVNULL)
    os.close(write)
    try:
        with os.fdopen(read) as pipe:
            display = f":{pipe.readline().strip()}"
        env = {**os.environ, "DISPLAY": display, "QT_QPA_PLATFORM": "xcb"}
        for name in ("WAYLAND_DISPLAY", "XAUTHORITY"):
            env.pop(name, None)
        result = subprocess.run([sys.executable, "-c", code], cwd=SRC, env=env,
                                capture_output=True, text=True, timeout=60)
        if "could not load the Qt platform plugin" in result.stderr.lower():
            pytest.skip("Qt needs more libraries to use X11")
        assert result.stdout.strip() == "ok", result.stderr
    finally:
        server.terminate()
        server.wait()


@pytest.mark.parametrize("focus", ["name", "save_button"])
def test_failed_save_gives_the_focus_back(window, other, focus):
    """If it went to Cancel, Enter would close the dialog instead of saving."""
    login(window)
    window.vault_page.new_container_button.click()
    form = dialog(window)
    getattr(form, focus).setFocus()
    save(window)
    assert window.runner.busy
    wait(lambda: not window.runner.busy)
    assert "cannot be empty" in form.message.text()
    assert form.focusWidget() is getattr(form, focus)
    assert form.save_button.isDefault()
