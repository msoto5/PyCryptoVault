import multiprocessing
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import locking
import pycryptovault
from backup import BackupError, BackupManager
from locking import VaultBusyError, data_lock
from models import SecretNotFoundError
from vault_app import (AuthException, PyCryptoVault, UserDeletedError,
                       VaultFileManager)

FIXTURES = Path(__file__).parent / "fixtures"
SRC = Path(locking.__file__).parent
USER = "test_user"
PASSWORD = "Contrasena-1234!"


def login():
    vault = PyCryptoVault()
    vault.login(USER, PASSWORD)
    return vault


@pytest.fixture
def sessions(vaults_dir):
    """Two open sessions of the same user, whose vault is empty."""
    vault = PyCryptoVault()
    vault.register(USER, PASSWORD)
    return vault, login()


def names(vault):
    return sorted(c.name for c in vault.list_containers())


def contents(vault, container):
    return sorted(s.data for s in vault.show_container_search(container))


def test_containers_created_in_two_sessions_are_kept(sessions):
    first, second = sessions
    first.create_container("a")
    second.create_container("b")
    assert names(first) == names(second) == names(login()) == ["a", "b"]
    assert first.create_container("b").name == "b_2"


def test_old_session_adding_a_secret_keeps_new_containers(sessions):
    first, second = sessions
    first.create_container("a")
    second.list_containers()
    first.create_container("b")
    first.add_secret_search("b", "name", "kept")
    second.add_secret_search("a", "name", "value")
    assert names(login()) == ["a", "b"]
    assert contents(login(), "b") == ["kept"]


def test_deleted_container_does_not_come_back(sessions):
    first, second = sessions
    first.create_container("a")
    assert names(second) == ["a"]
    first.delete_container_search("a")
    second.create_container("b")
    assert names(login()) == ["b"]


def test_same_secret_edited_twice_is_not_overwritten(sessions):
    first, second = sessions
    container = first.create_container("a")
    first.add_secret(container.id, "name", "old")
    secret = second.show_container(container.id)[0]
    first.edit_secret(container.id, secret, "name", "new")
    with pytest.raises(SecretNotFoundError):
        second.edit_secret(container.id, secret, "name", "other")
    assert contents(login(), "a") == ["new"]


def test_user_deleted_in_another_session(sessions, vaults_dir):
    first, second = sessions
    second.create_container("a")
    first.delete_user()
    for action in (second.list_containers, second.delete_user,
                   lambda: second.create_container("b")):
        with pytest.raises(UserDeletedError):
            action()
    assert not (vaults_dir / USER).exists()


def test_menu_closes_the_session_of_a_deleted_user(sessions, monkeypatch, capsys):
    first, second = sessions
    first.delete_user()
    answers = ["1"]
    monkeypatch.setattr("builtins.input", lambda prompt: answers.pop(0))
    monkeypatch.setattr(pycryptovault, "delete_credentials", lambda: None)
    pycryptovault.menu_user(second)
    assert second.user is None
    assert "has been deleted" in capsys.readouterr().out


def test_user_registered_twice_at_the_same_time(vaults_dir, monkeypatch):
    first, second = PyCryptoVault(), PyCryptoVault()
    encrypt_key = VaultFileManager.encrypt_key

    def register_meanwhile(*args):
        monkeypatch.setattr(VaultFileManager, "encrypt_key", encrypt_key)
        second.register(USER, PASSWORD)
        second.create_container("a")
        return encrypt_key(*args)

    monkeypatch.setattr(VaultFileManager, "encrypt_key", register_meanwhile)
    with pytest.raises(AuthException, match="already exists"):
        first.register(USER, PASSWORD)
    assert names(login()) == ["a"]


def test_interrupted_deletion_keeps_a_valid_index(sessions, monkeypatch):
    first, second = sessions
    first.create_container("a")

    def fail(*args, **kwargs):
        raise OSError("interrupted")

    monkeypatch.setattr(VaultFileManager, "delete_container", fail)
    with pytest.raises(OSError):
        first.delete_container_search("a")
    assert names(second) == []


def write_many(data_path, number, start):
    VaultFileManager.DATA_PATH = data_path
    vault = login()
    start.wait()
    for i in range(10):
        vault.create_container(f"c-{number}-{i}")
        vault.add_secret_search("shared", "name", f"s-{number}-{i}")


def test_nothing_is_lost_with_several_processes(sessions):
    sessions[0].create_container("shared")
    context = multiprocessing.get_context("spawn")
    start = context.Barrier(4)
    processes = [context.Process(target=write_many,
                                 args=(VaultFileManager.DATA_PATH, n, start))
                 for n in range(4)]
    for process in processes:
        process.start()
    for process in processes:
        process.join(60)
        assert process.exitcode == 0

    expected = [(n, i) for n in range(4) for i in range(10)]
    vault = login()
    assert names(vault) == sorted([f"c-{n}-{i}" for n, i in expected] + ["shared"])
    assert contents(vault, "shared") == sorted(f"s-{n}-{i}" for n, i in expected)


def test_busy_data_is_reported_and_not_changed(sessions, monkeypatch):
    first, _ = sessions
    monkeypatch.setattr(locking, "LOCK_TIMEOUT", 0.2)
    with data_lock(VaultFileManager.DATA_PATH):
        with pytest.raises(VaultBusyError):
            first.create_container("a")
    assert names(first) == []


def test_busy_data_never_counts_as_a_wrong_password(sessions, monkeypatch, capsys):
    monkeypatch.setattr(locking, "LOCK_TIMEOUT", 0.1)
    monkeypatch.setattr(pycryptovault, "getpass", lambda prompt: PASSWORD)
    answers = ["1", USER] * 4 + ["2", "other", "3"]
    monkeypatch.setattr("builtins.input", lambda prompt: answers.pop(0))
    with data_lock(VaultFileManager.DATA_PATH):
        pycryptovault.menu_start(PyCryptoVault())
        for args in (["-u", USER, "search-container"],
                     ["load-backup-from-google-drive"]):
            monkeypatch.setattr("sys.argv", ["pycryptovault.py", *args])
            pycryptovault.main()
    output = capsys.readouterr().out
    assert output.count("Another PyCryptoVault session") == 7
    assert "incorrect" not in output and "Too many" not in output
    assert not answers


def test_lock_is_released_if_the_program_is_killed(vaults_dir):
    code = ("import sys, time, locking\n"
            "with locking.data_lock(sys.argv[1]):\n"
            "    print('locked', flush=True); time.sleep(60)")
    process = subprocess.Popen([sys.executable, "-c", code, str(vaults_dir)],
                               cwd=SRC, stdout=subprocess.PIPE)
    with process.stdout:
        assert process.stdout.readline() == b"locked\n"
        process.send_signal(signal.SIGKILL)
        process.wait()
    start = time.monotonic()
    with data_lock(str(vaults_dir)):
        assert time.monotonic() - start < 1


def test_lock_file_is_private_and_not_in_the_backup(sessions, vaults_dir):
    assert os.stat(vaults_dir.parent / "lock").st_mode & 0o777 == 0o600
    files = BackupManager(str(vaults_dir))._read_local_files()
    assert files and all(name.startswith(USER + "/") for name in files)


def test_data_changed_while_confirming_a_restore_is_kept(vaults_dir, monkeypatch):
    shutil.copytree(FIXTURES / USER, vaults_dir / USER)
    manager = BackupManager(str(vaults_dir))
    backup = manager._pack({
        f"other/{name}": b"data"
        for name in ("key", "main", ".keys/other_salt", ".keys/other_private_key")})

    class Request:
        def execute(self, **kwargs):
            return backup

    class Drive:
        def files(self): return self
        def get_media(self, fileId): return Request()

    manager.drive = Drive()
    monkeypatch.setattr(manager, "_find_backup",
                        lambda: {"id": "1", "modifiedTime": "today", "size": "1"})
    vault = login()

    def confirm(date):
        vault.create_container("new")   # The data is not locked while asking
        return True

    with pytest.raises(BackupError, match="changed"):
        manager.load_backup(confirm)
    assert "new" in names(vault)
    assert manager.load_backup(lambda date: True) == "restored"
    assert not (vaults_dir / USER).exists()
