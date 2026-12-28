"""The data of version 1.0, inside the project folder, moves to the folder of the user."""
import errno
import multiprocessing
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import backup
import locking
import migration
import paths
import pycryptovault
import vault_app
from locking import VaultBusyError, data_lock
from migration import MigrationError, migrate
from vault_app import PyCryptoVault, VaultFileManager

FIXTURES = Path(__file__).parent / "fixtures"
SRC = Path(paths.__file__).parent
USER = "test_user"
PASSWORD = "Contrasena-1234!"


@pytest.fixture
def new_home(tmp_path, monkeypatch):
    home = tmp_path / "share" / "pycryptovault"
    monkeypatch.setattr(paths, "DATA_HOME", str(home))
    for name, file in (("VAULTS", "vaults"), ("CREDENTIALS", "credentials.json"),
                       ("CLIENT_SECRETS", "client_secrets.json")):
        monkeypatch.setattr(paths, name, str(home / file))
    monkeypatch.setattr(VaultFileManager, "DATA_PATH", paths.VAULTS)
    monkeypatch.setattr(backup, "CREDENTIALS_PATH", paths.CREDENTIALS)
    return home


@pytest.fixture
def old(old_project, new_home):
    """The project folder, with data."""
    shutil.copytree(FIXTURES / USER, old_project / ".pycryptovault" / "vaults" / USER)
    (old_project / "src").mkdir()
    for name in ("credentials.json", "client_secrets.json"):
        (old_project / "src" / name).write_text(name)
        (old_project / "src" / name).chmod(0o644)
    return old_project


@pytest.fixture
def other_disk(monkeypatch, new_home):
    """The new folder is in another disk, where folders cannot be renamed."""
    rename = os.rename

    def fail(source, target):
        if str(source).startswith(str(new_home)) != str(target).startswith(str(new_home)):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        rename(source, target)

    monkeypatch.setattr(migration.os, "rename", fail)


def snapshot(folder):
    return {str(p.relative_to(folder)): p.read_bytes()
            for p in Path(folder).rglob("*") if p.is_file() and p.name != "lock"}


def assert_opens():
    vault = PyCryptoVault()
    vault.login(USER, PASSWORD)
    assert vault.show_container_search("prueba")


### Paths
@pytest.mark.parametrize("value, expected", [
    ("/data", "/data/pycryptovault"), ("", "/home/me/.local/share/pycryptovault"),
    ("relative", "/home/me/.local/share/pycryptovault")])
def test_follows_the_xdg_specification(monkeypatch, value, expected):
    monkeypatch.setenv("HOME", "/home/me")
    monkeypatch.setenv("XDG_DATA_HOME", value)
    assert paths._data_home() == expected


def test_the_tests_do_not_use_the_real_data():
    real = Path(os.path.expanduser("~")) / ".local" / "share"
    code = ("import vault_app, backup as b; print(vault_app.VaultFileManager.DATA_PATH, "
            "b.CREDENTIALS_PATH, b.CLIENT_SECRETS_PATH)")
    used = subprocess.run([sys.executable, "-c", code], cwd=SRC,
                          capture_output=True, text=True).stdout.split()
    assert len(used) == 3
    assert not any(Path(p).is_relative_to(real) or Path(p).is_relative_to(SRC.parent)
                   for p in used)
    assert Path(paths.PROJECT_ROOT) != SRC.parent


### Moving
@pytest.mark.parametrize("disk", ["same", "other"])
def test_everything_is_moved(old, new_home, request, disk):
    if disk == "other":
        request.getfixturevalue("other_disk")
    before = snapshot(old / ".pycryptovault" / "vaults")
    result = migrate()
    assert str(new_home) in result.text and not result.is_warning
    assert snapshot(new_home / "vaults") == before
    assert not snapshot(old)        # Not even a copy
    for name in ("credentials.json", "client_secrets.json"):
        assert (new_home / name).read_text() == name
    assert all(p.stat().st_mode & 0o077 == 0
               for p in (new_home, *new_home.rglob("*")))
    assert sorted(p.name for p in new_home.iterdir()) == [
        "client_secrets.json", "credentials.json", "lock", "vaults"]
    assert_opens()
    assert migrate() == migration.Migrated()    # There is nothing else to do


def test_nothing_is_created_without_old_data(old_project, new_home):
    assert migrate().text == ""
    assert not new_home.exists() and not list(old_project.iterdir())


def test_data_in_both_places_is_not_touched(old, new_home):
    shutil.copytree(FIXTURES / USER, new_home / "vaults" / "another")
    (new_home / "credentials.json").write_text("new")
    before = snapshot(old), snapshot(new_home)
    result = migrate()
    assert result.is_warning and str(old / ".pycryptovault" / "vaults") in result.text
    (old / "src" / "client_secrets.json").write_text("client_secrets.json")
    (new_home / "client_secrets.json").unlink()     # The only one that was missing
    assert (snapshot(old), snapshot(new_home)) == before


def test_linked_folders_are_the_same(old, new_home):
    new_home.parent.mkdir()
    new_home.symlink_to(old / ".pycryptovault")
    before = snapshot(old / ".pycryptovault" / "vaults")
    assert not migrate().is_warning
    assert snapshot(new_home / "vaults") == before
    assert (new_home / "client_secrets.json").exists()
    assert_opens()


def test_linked_vaults_in_another_disk_leave_no_copy(
        old, new_home, other_disk, tmp_path):
    vaults = old / ".pycryptovault" / "vaults"
    real = tmp_path / "elsewhere" / "vaults"
    real.parent.mkdir()
    vaults.rename(real)
    vaults.symlink_to(real)
    assert not migrate().is_warning
    assert not list(real.parent.iterdir())
    assert_opens()
    assert not migrate().text


def test_folder_that_cannot_be_read_is_an_error(old, new_home, monkeypatch):
    """It must not seem that there is no data."""
    listdir = os.listdir

    def fail(path):
        if str(path).startswith(str(old)):
            raise PermissionError(errno.EACCES, "Permission denied")
        return listdir(path)

    monkeypatch.setattr(migration.os, "listdir", fail)
    with pytest.raises(MigrationError, match="Permission denied"):
        migrate()


### Failures
@pytest.mark.parametrize("step", ["copytree", "_sync", "_read_all"])
def test_failed_copy_keeps_the_old_data(old, new_home, other_disk, monkeypatch, step):
    before = snapshot(old)
    calls = []

    def fail(*args, **kwargs):
        calls.append(args)
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(migration.shutil if step == "copytree" else migration, step, fail)
        with pytest.raises(MigrationError, match="No space left"):
            migrate()
    assert calls and snapshot(old) == before and not snapshot(new_home)
    migrate()       # It can be tried again
    assert_opens()


def test_damaged_copy_is_not_used(old, new_home, other_disk, monkeypatch):
    before = snapshot(old)
    copytree = shutil.copytree

    def damage(source, target, *args):
        copytree(source, target, *args)
        if (Path(target) / USER).exists():      # It also calls itself
            (Path(target) / USER / "main").write_bytes(b"")

    monkeypatch.setattr(migration.shutil, "copytree", damage)
    with pytest.raises(MigrationError, match="different"):
        migrate()
    assert snapshot(old) == before and not snapshot(new_home)


def migrate_and_die(old, new, step):
    """In another process, as if the computer had been turned off."""
    paths.PROJECT_ROOT, paths.DATA_HOME = old, new
    paths.VAULTS = os.path.join(new, "vaults")
    paths.CREDENTIALS = os.path.join(new, "credentials.json")
    paths.CLIENT_SECRETS = os.path.join(new, "client_secrets.json")
    rename = os.rename
    done = []

    def dying(source, target):
        if str(source).startswith(new) != str(target).startswith(new):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        if len(done) == step:
            os._exit(9)
        rename(source, target)
        done.append(source)

    os.rename = dying
    if step == 2:
        migration.shutil.rmtree = lambda *a, **k: (
            os._exit(9) if migration.MOVED in str(a[0]) else None)
    migrate()


@pytest.mark.parametrize("step", [0, 1, 2])
def test_interrupted_copy_never_loses_data(old, new_home, step):
    """Before using the copy, before hiding the old data and before deleting it."""
    process = multiprocessing.get_context("spawn").Process(
        target=migrate_and_die, args=(str(old), str(new_home), step))
    process.start()
    process.join(30)
    assert process.exitcode == 9
    result = migrate()
    assert_opens()
    assert result.is_warning == (step == 1)     # The only case with two copies
    if step != 1:
        assert not snapshot(old)
    else:
        assert snapshot(old / ".pycryptovault" / "vaults")


def test_old_data_that_cannot_be_deleted_is_reported(
        old, new_home, other_disk, monkeypatch):
    rmtree = shutil.rmtree
    monkeypatch.setattr(migration.shutil, "rmtree", lambda path, **k: (
        None if migration.MOVED in str(path) else rmtree(path, **k)))
    result = migrate()
    assert result.is_warning and migration.MOVED in result.text
    assert_opens()
    monkeypatch.setattr(migration.shutil, "rmtree", rmtree)
    assert not migrate().text and not snapshot(old)


### Other sessions
def test_waits_for_the_old_sessions(old, new_home, monkeypatch):
    monkeypatch.setattr(locking, "LOCK_TIMEOUT", 0.1)
    before = snapshot(old)
    with data_lock(old / ".pycryptovault" / "vaults"):
        with pytest.raises(VaultBusyError):
            migrate()
    assert snapshot(old) == before and not snapshot(new_home)


def _migrate(old, new, start, results):
    paths.PROJECT_ROOT, paths.DATA_HOME = old, new
    paths.VAULTS = os.path.join(new, "vaults")
    paths.CREDENTIALS = os.path.join(new, "credentials.json")
    paths.CLIENT_SECRETS = os.path.join(new, "client_secrets.json")
    start.wait(30)
    result = migrate()
    results.put((bool(result.text), result.is_warning))


def test_two_clients_at_the_same_time(old, new_home):
    context = multiprocessing.get_context("spawn")
    start, results = context.Barrier(4), context.Queue()
    processes = [context.Process(target=_migrate, args=(
        str(old), str(new_home), start, results)) for _ in range(4)]
    for process in processes:
        process.start()
    answers = [results.get(timeout=40) for _ in processes]
    for process in processes:
        process.join(30)
        assert process.exitcode == 0
    assert any(text for text, _ in answers) and not any(w for _, w in answers)
    assert_opens()


### Clients
def run_client(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["pycryptovault.py", *args])
    monkeypatch.setattr(pycryptovault, "getpass", lambda *a: PASSWORD)
    monkeypatch.setattr(pycryptovault.watch, "start", lambda: None)
    pycryptovault.main()


def test_terminal_moves_the_data_before_the_login(old, new_home, monkeypatch, capsys):
    run_client(monkeypatch, "-u", USER, "search-container")
    shown = capsys.readouterr()
    assert "prueba" in shown.out and str(new_home) not in shown.out
    assert f"moved to {new_home}" in shown.err


def test_terminal_does_not_continue_if_it_fails(old, new_home, monkeypatch, capsys):
    def fail(*args):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(migration, "_move_folder", fail)
    with pytest.raises(SystemExit) as error:
        run_client(monkeypatch, "-u", USER, "register")
    shown = capsys.readouterr()
    assert error.value.code == 1 and "Nothing has been lost" in shown.err
    assert not shown.out and not snapshot(new_home)
