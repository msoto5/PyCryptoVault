import os
import shutil
import sys
import threading

import httplib2
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

import pycryptovault_gui
import vault_app
from backup import BackupError
from gui.dialogs import GoogleLoginDialog
from session import USER_ERRORS
from test_backup import (drive, google, google_files, no_network,  # noqa: F401
                         undeletable)
from test_gui import (PASSWORD, USER, app, clock, fill, in_page, login,  # noqa: F401
                      message, open_web, other, wait, window)
from test_gui_editing import click
from vault_app import DeletionError, PyCryptoVault


def choose(button, text):
    """Uses an option of the menu of a button."""
    next(a for a in button.menu().actions() if a.text().startswith(text)).trigger()


def close_message(window, text):
    wait(lambda: message(window) and not window.runner.busy)
    assert text in message(window).text()
    message(window).close()
    wait(lambda: not message(window))


def login_dialog(window):
    found = [d for d in window.findChildren(GoogleLoginDialog) if d.isVisible()]
    return found[0] if found else None


### Google Drive
def test_back_up_and_restore(window, other, drive):  # noqa: F811
    page = open_web(window)
    page.toggle()
    choose(page.drive_button, "Back up")
    assert not page.revealed
    close_message(window, "completed successfully")
    choose(page.drive_button, "Restore")
    close_message(window, "same as the backup")

    other.create_container("new")
    choose(page.drive_button, "Restore")
    wait(lambda: message(window))
    assert "ALL the local users" in message(window).text()
    assert "2026-01-01T" not in message(window).text()
    QTest.keyClick(message(window), Qt.Key.Key_Return)      # Cancel by default
    wait(lambda: not message(window))
    assert len(other.list_containers()) == 3 and window.vault.user

    choose(page.drive_button, "Restore")
    wait(lambda: message(window))
    click(window, "Replace")
    wait(lambda: in_page(window, window.login_page))
    assert "restored successfully" in window.login_page.message.text()
    assert window.vault.user is None and not page.secrets
    assert len(other.list_containers()) == 2


def test_replacing_a_backup_asks_first(window, other, drive):  # noqa: F811
    page = open_web(window)
    choose(page.drive_button, "Back up")
    close_message(window, "completed")
    before = dict(drive.files)
    other.create_container("new")
    choose(page.drive_button, "Back up")
    wait(lambda: message(window) and not window.runner.busy)
    assert "already a backup" in message(window).text()
    assert "2026-01-01T" not in message(window).text()
    QTest.keyClick(message(window), Qt.Key.Key_Return)      # Cancel by default
    wait(lambda: not message(window))
    assert drive.files == before and not window.statusBar().currentMessage()

    choose(page.drive_button, "Back up")
    wait(lambda: message(window) and not window.runner.busy)
    drive.modified = "2026-02-02T00:00:00Z"
    click(window, "Replace")
    close_message(window, "changed meanwhile")
    assert drive.files == before

    choose(page.drive_button, "Back up")
    wait(lambda: message(window) and not window.runner.busy)
    click(window, "Replace")
    close_message(window, "completed successfully")
    assert drive.files != before


def test_lock_while_looking_for_the_backup_does_not_upload(
        window, other, drive, monkeypatch):  # noqa: F811
    page = open_web(window)
    window.vault.link_google_drive()
    find = window.vault.find_backup
    started, end = threading.Event(), threading.Event()

    def slow():
        started.set()
        end.wait(10)
        return find()

    monkeypatch.setattr(window.vault, "find_backup", slow)
    choose(page.drive_button, "Back up")
    wait(started.is_set)
    window.system.locked.emit()
    end.set()
    wait(lambda: in_page(window, window.login_page))
    assert "has not been done" in window.login_page.message.text()
    assert not drive.files and not message(window)


def test_data_changed_while_asking_is_not_replaced(window, other, drive):  # noqa: F811
    page = open_web(window)
    choose(page.drive_button, "Back up")
    close_message(window, "completed")
    other.create_container("new")
    choose(page.drive_button, "Restore")
    wait(lambda: message(window))
    other.create_container("newer")
    click(window, "Replace")
    wait(lambda: message(window) and "changed meanwhile" in message(window).text())
    assert len(other.list_containers()) == 4 and window.vault.user


def test_inactivity_also_counts_while_asking(window, other, drive, clock):  # noqa: F811
    page = open_web(window)
    choose(page.drive_button, "Back up")
    close_message(window, "completed")
    other.create_container("new")
    choose(page.drive_button, "Restore")
    wait(lambda: message(window) and not window.runner.busy)
    clock[0] += 301
    wait(lambda: in_page(window, window.login_page))
    assert not message(window) and len(other.list_containers()) == 3


def test_restore_on_a_new_computer(window, other, drive, vaults_dir):  # noqa: F811
    other.upload_backup()
    window.show_login()
    wait(lambda: in_page(window, window.login_page))
    button = window.login_page.restore_button
    window.runner.run(lambda: None, lambda _: None, window.fail)    # Until it is checked
    wait(lambda: not window.runner.busy)
    assert not button.isVisible()

    shutil.rmtree(vaults_dir)
    window.show_login()
    wait(button.isVisible)
    button.click()
    wait(lambda: "restored" in window.login_page.message.text() and not window.runner.busy)
    wait(lambda: not button.isVisible())
    login(window)
    assert window.vault_page.container_list.count() == 2


def test_drive_errors_never_announce_success(window, other, drive, monkeypatch):  # noqa: F811
    page = open_web(window)
    for error, text in [(403, "motivo"), (httplib2.ServerNotFoundError("sin red"), "sin red")]:
        monkeypatch.setattr("googleapiclient.http.time.sleep", lambda s: None, raising=False)
        drive.fail_with = error
        for option in ("Back up", "Restore"):
            choose(page.drive_button, option)
            wait(lambda: message(window))
            assert "success" not in message(window).text()
            close_message(window, text)
    drive.fail_with = None
    choose(page.drive_button, "Restore")
    close_message(window, "No backup found")
    assert page.secrets and not window.statusBar().currentMessage()


def test_drive_not_configured_is_explained(window, other):
    page = open_web(window)
    choose(page.drive_button, "Link")
    close_message(window, "not configured")


def test_link_with_the_browser(window, other, google, google_files):  # noqa: F811
    page = open_web(window)
    choose(page.drive_button, "Link")
    close_message(window, "linked successfully")
    assert len(google["opened"]) == 1
    credentials = google_files / "credentials.json"
    assert credentials.exists()
    page.logout_button.click()
    wait(lambda: in_page(window, window.login_page))
    assert not credentials.exists() and not window.vault.is_google_drive_linked()


@pytest.mark.parametrize("leave", ["cancel", "lock", "close"])
def test_waiting_for_the_browser_can_be_ended(
        window, other, google, google_files, leave):  # noqa: F811
    google["answer"] = ""       # The user does not answer in the browser
    page = open_web(window)
    choose(page.drive_button, "Back up")
    wait(lambda: login_dialog(window))
    if leave == "cancel":
        login_dialog(window).reject()
        wait(lambda: not window.runner.busy, seconds=5)
        assert not message(window) and window.vault.user and page.secrets
    elif leave == "lock":
        window.system.locked.emit()
        wait(lambda: in_page(window, window.login_page), seconds=5)
        assert window.vault.user is None
        assert "locked" in window.login_page.message.text()
        assert "failed" not in window.login_page.message.text()
    else:
        window.close()
        wait(lambda: not window.isVisible(), seconds=5)
    assert not login_dialog(window)
    assert not (google_files / "credentials.json").exists()


def test_login_canceled_while_it_waits_for_its_turn(
        window, other, google, google_files):  # noqa: F811
    google["answer"] = ""
    page = open_web(window)
    end = threading.Event()
    window.runner.run(lambda: end.wait(10), lambda _: None, window.fail, blocking=False)
    choose(page.drive_button, "Link")
    window.system.locked.emit()
    end.set()
    wait(lambda: in_page(window, window.login_page), seconds=5)
    assert not google["opened"]
    assert "has not been done" in window.login_page.message.text()


def test_leaving_without_a_login_does_not_cancel_the_next_one(
        window, other, google, google_files):  # noqa: F811
    page = open_web(window)
    window.vault.is_google_drive_linked()       # The manager already exists
    window.runner.run(lambda: None, lambda _: None, window.fail)
    window.close()                              # It waits for the operation
    window.close_when_idle = False              # As if it had not been closed
    wait(lambda: not window.runner.busy)
    choose(page.drive_button, "Link")
    close_message(window, "linked successfully")


def test_failure_while_the_screen_is_locked_is_told_later(window, other, drive):  # noqa: F811
    page = open_web(window)
    choose(page.drive_button, "Back up")
    window.system.locked.emit()     # While linking the account
    wait(lambda: in_page(window, window.login_page))
    assert "has not been done" in window.login_page.message.text()
    assert not drive.files

    page = open_web(window)
    choose(page.drive_button, "Link")
    close_message(window, "linked")
    drive.fail_with = 403
    choose(page.drive_button, "Back up")
    window.system.locked.emit()     # While uploading
    wait(lambda: in_page(window, window.login_page))
    text = window.login_page.message.text()
    assert "locked" in text and "failed" in text and "motivo" in text


### Delete the user
def test_delete_user(window, other, vaults_dir):
    login(window)
    page = window.vault_page
    choose(page.user_button, "Delete")
    assert USER in message(window).text()
    click(window, "Cancel")
    assert (vaults_dir / USER).exists()
    choose(page.user_button, "Delete")
    click(window, "Delete")
    wait(lambda: in_page(window, window.login_page))
    assert "has been deleted" in window.login_page.message.text()
    assert not (vaults_dir / USER).exists() and window.vault.user is None
    wait(window.login_page.restore_button.isVisible)
    assert [p.name for p in vaults_dir.parent.iterdir() if "deleted" in p.name] == []


@pytest.mark.parametrize("answer", ["Delete", "Cancel", "inactivity"])
def test_damaged_user_can_be_deleted(window, other, vaults_dir, clock, answer):  # noqa: F811
    (vaults_dir / USER / "main").write_bytes(b"")
    fill(window.login_page, USER, "wrong")
    wait(lambda: not window.runner.busy and window.login_page.message.text())
    assert not message(window)      # Only if the password is right
    fill(window.login_page, USER, PASSWORD)
    wait(lambda: message(window))
    assert "damaged" in message(window).text()
    if answer == "inactivity":
        clock[0] += 301
    else:
        click(window, answer)
    wait(lambda: not window.runner.busy and not message(window)
         and window.vault.user is None)
    assert (vaults_dir / USER).exists() == (answer != "Delete")
    assert not window.monitor.active


@pytest.mark.parametrize("leave", ["close button", "Esc", "lock"])
def test_leaving_the_question_of_a_damaged_user_closes_the_session(
        window, other, vaults_dir, leave):
    (vaults_dir / USER / "main").write_bytes(b"")
    fill(window.login_page, USER, PASSWORD)
    wait(lambda: message(window) and not window.runner.busy)
    if leave == "close button":
        message(window).close()
    elif leave == "Esc":
        QTest.keyClick(message(window), Qt.Key.Key_Escape)
    else:
        window.system.locked.emit()
    wait(lambda: window.vault.user is None and not window.runner.busy)
    assert not message(window) and not window.monitor.active
    assert ("locked" if leave == "lock" else "damaged") in (
        window.login_page.message.text())
    assert (vaults_dir / USER).exists()


def test_failed_deletion_is_reported(other, vaults_dir, monkeypatch):
    rename = os.rename

    def fail(*args):
        raise OSError("read-only")

    monkeypatch.setattr(vault_app.os, "rename", fail)
    with pytest.raises(DeletionError, match="read-only"):
        other.delete_user()
    monkeypatch.setattr(vault_app.os, "rename", rename)
    assert len(other.list_containers()) == 2        # Nothing has been deleted

    monkeypatch.setattr(vault_app.shutil, "rmtree", fail)
    with pytest.raises(DeletionError, match="still in"):
        other.delete_user()
    assert not (vaults_dir / USER).exists()
    assert DeletionError in USER_ERRORS


### The access to Google Drive never outlives the session
@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("by_system", [False, True])
def test_closing_during_a_backup_ends_the_session(
        window, other, drive, google_files, monkeypatch, capsys,  # noqa: F811
        by_system, fails):
    credentials = google_files / "credentials.json"
    page = open_web(window)
    window.vault.link_google_drive()
    credentials.write_text("access")
    upload = window.vault.upload_backup
    started, end = threading.Event(), threading.Event()

    def slow(previous):
        started.set()
        end.wait(10)
        if fails:
            raise BackupError("no connection")
        upload(previous)

    monkeypatch.setattr(window.vault, "upload_backup", slow)
    choose(page.drive_button, "Back up")
    wait(started.is_set)
    (window.terminate if by_system else window.close)()
    end.set()
    if not by_system:       # The user sees the result before
        close_message(window, "no connection" if fails else "completed")
    wait(lambda: not window.isVisible())
    assert window.vault.user is None and not credentials.exists()
    assert bool(drive.files) != fails
    if by_system:
        assert window.exit_code == int(fails)
        assert ("no connection" in capsys.readouterr().err) == fails


def test_lock_with_the_last_result_open_closes_the_window(
        window, other, drive, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(sys, "excepthook", pycryptovault_gui.error_handler(window))
    page = open_web(window)
    window.vault.link_google_drive()
    upload = window.vault.upload_backup
    started, end = threading.Event(), threading.Event()
    monkeypatch.setattr(window.vault, "upload_backup", lambda previous: (
        started.set(), end.wait(10), upload(previous)))
    choose(page.drive_button, "Back up")
    wait(started.is_set)
    window.close()
    end.set()
    wait(lambda: message(window) and not window.runner.busy)
    window.system.locked.emit()
    wait(lambda: not window.isVisible())
    assert window.vault.user is None and window.exit_code == 0
    assert "Error" not in capsys.readouterr().err


@pytest.fixture
def new_computer(window, google_files, monkeypatch):  # noqa: F811
    """The login page of a computer without data, with a saved access."""
    window.show_login()
    wait(window.login_page.restore_button.isVisible)
    (google_files / "credentials.json").write_text("access")
    return google_files / "credentials.json"


def no_access(window, credentials):
    return (not window.runner.busy and not credentials.exists()
            and not window.vault.is_google_drive_linked())


def test_failed_restore_without_a_session_forgets_the_access(
        window, drive, new_computer):  # noqa: F811
    window.login_page.restore_button.click()
    wait(lambda: message(window))
    assert "No backup found" in message(window).text()
    wait(lambda: no_access(window, new_computer))


def test_canceled_restore_without_a_session_forgets_the_access(
        window, drive, new_computer, vaults_dir):  # noqa: F811
    source = PyCryptoVault()
    source.register(USER, PASSWORD)
    source.upload_backup()
    source.create_container("new")      # Created after the window was opened
    window.login_page.restore_button.click()
    wait(lambda: message(window))
    click(window, "Cancel")
    wait(lambda: no_access(window, new_computer))
    assert len(source.list_containers()) == 1


def test_lock_without_a_session_forgets_the_access(
        window, drive, new_computer):  # noqa: F811
    window.vault.link_google_drive()
    window.system.locked.emit()
    wait(lambda: no_access(window, new_computer))
    assert in_page(window, window.login_page) and not message(window)


def test_lock_without_a_session_closes_the_question(
        window, drive, new_computer, vaults_dir):  # noqa: F811
    source = PyCryptoVault()
    source.register(USER, PASSWORD)
    source.upload_backup()
    source.create_container("new")
    window.login_page.restore_button.click()
    wait(lambda: message(window))
    window.system.locked.emit()
    wait(lambda: not message(window) and no_access(window, new_computer))


def test_old_data_left_after_restoring_ends_the_session(
        window, other, drive, vaults_dir, undeletable):  # noqa: F811
    other.upload_backup()
    page = open_web(window)
    other.create_container("new")
    choose(page.drive_button, "Restore")
    wait(lambda: message(window))
    click(window, "Replace")
    wait(lambda: in_page(window, window.login_page))
    folder, = vaults_dir.parent.glob(".restore-*")
    text = window.login_page.message.text()
    assert "restored" in text and str(folder) in text
    assert window.vault.user is None and not message(window)
