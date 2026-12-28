import curses
import os
import pty
import select
import shutil
import sys
import time
from pathlib import Path

import pytest

import pycryptovault
import watch
from pycryptovault import SessionTimeout, curses_read_key, session_input
from vault_app import PyCryptoVault
from watch import SessionWatch

FIXTURES = Path(__file__).parent / "fixtures"
SRC = Path(watch.__file__).parent
USER = "test_user"
PASSWORD = "Contrasena-1234!"
REAL_IS_SCREEN_LOCKED = watch.is_screen_locked


@pytest.fixture
def computer(monkeypatch):
    """Computer that is locked and suspended when the test says so."""
    class Computer:
        suspended = 100.0
        locked = False

    state = Computer()
    monkeypatch.setattr(watch, "suspended_seconds", lambda: state.suspended)
    monkeypatch.setattr(watch, "is_screen_locked", lambda: state.locked)
    monkeypatch.setattr(pycryptovault, "watch", SessionWatch())
    monkeypatch.setattr(pycryptovault, "CHECK_SECONDS", 0.05)
    return state


class Window:
    """Window where a key arrives after some time."""

    def __init__(self, seconds, action=lambda: None):
        self.end = time.monotonic() + seconds
        self.action = action

    def timeout(self, ms):
        self.ms = ms

    def get_wch(self):
        time.sleep(min(self.ms / 1000, max(self.end - time.monotonic(), 0)))
        if time.monotonic() < self.end:
            self.action()
            raise curses.error("no input")
        self.action()
        return "k"


def lock(computer):
    computer.locked = True


def suspend(computer):
    computer.suspended += 10


@pytest.mark.parametrize("leave, reason", [(lock, "locked"), (suspend, "suspended")])
def test_waiting_ends_when_the_computer_is_left(computer, monkeypatch, leave, reason):
    with pytest.raises(SessionTimeout, match=reason):
        curses_read_key(Window(5, lambda: leave(computer)))

    computer.locked = False
    pycryptovault.watch.start()

    def answer(prompt):
        leave(computer)
        time.sleep(5)

    monkeypatch.setattr("builtins.input", answer)
    start = time.monotonic()
    with pytest.raises(SessionTimeout, match=reason):
        session_input("")
    assert time.monotonic() - start < 2


def test_first_answer_after_waking_up_is_ignored(computer, monkeypatch):
    with pytest.raises(SessionTimeout):
        curses_read_key(Window(0, lambda: suspend(computer)))

    pycryptovault.watch.start()

    def answer(prompt):
        suspend(computer)
        return "y"

    monkeypatch.setattr("builtins.input", answer)
    with pytest.raises(SessionTimeout):
        session_input("Delete?")


def test_suspended_while_working_is_noticed_later(computer):
    pycryptovault.watch.start()
    suspend(computer)       # For example, during a backup
    with pytest.raises(SessionTimeout):
        curses_read_key(Window(0))


def test_waiting_continues_if_nothing_happens(computer, monkeypatch):
    assert curses_read_key(Window(0.3)) == "k"

    def answer(prompt):
        time.sleep(0.3)
        return "answer"

    monkeypatch.setattr("builtins.input", answer)
    assert session_input("") == "answer"


def test_screen_locked_before_the_session_is_allowed(computer):
    """For example, when connecting to a locked computer with SSH."""
    computer.locked = True
    pycryptovault.watch.start()
    assert curses_read_key(Window(0.2)) == "k"
    computer.locked = False
    assert curses_read_key(Window(0.2)) == "k"
    computer.locked = True
    with pytest.raises(SessionTimeout):
        curses_read_key(Window(0.2))


def test_menu_closes_the_session(computer, vaults_dir, monkeypatch, capsys):
    shutil.copytree(FIXTURES / USER, vaults_dir / USER)
    vault = PyCryptoVault()
    vault.login(USER, PASSWORD)
    deleted = []
    monkeypatch.setattr(pycryptovault, "delete_credentials", lambda: deleted.append(1))

    def answer(prompt):
        lock(computer)
        time.sleep(5)

    monkeypatch.setattr("builtins.input", answer)
    pycryptovault.menu_user(vault)
    assert "screen was locked" in capsys.readouterr().out
    assert vault.user is None and deleted


@pytest.mark.parametrize("output, locked", [
    ("echo b true", True), ("echo b false", False), ("exit 1", False),
    ("sleep 5", False), (None, False)])
def test_answer_of_the_system(tmp_path, monkeypatch, output, locked):
    if output:
        command = tmp_path / "busctl"
        command.write_text(f"#!/bin/sh\n{output}\n")
        command.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + (":/usr/bin" if output else ""))
    assert REAL_IS_SCREEN_LOCKED() is locked


def test_checks_do_not_disturb_what_is_being_written(tmp_path):
    """In a real terminal, with a system that locks the screen on request."""
    command = tmp_path / "busctl"
    command.write_text(f"#!/bin/sh\necho x >> {tmp_path}/checks\n"
                       f"test -e {tmp_path}/locked && echo b true || echo b false\n")
    command.chmod(0o700)
    code = ("import pycryptovault as p\np.CHECK_SECONDS = 0.1\np.watch.start()\n"
            "print('got', p.session_input('> '))\n"
            "try: p.session_input('> ')\nexcept p.SessionTimeout as e: print(e)")
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(SRC)
        os.environ["PATH"] = f"{tmp_path}:{os.environ['PATH']}"
        os.execv(sys.executable, [sys.executable, "-c", code])

    output = ""

    def read_until(text):
        nonlocal output
        end = time.monotonic() + 15
        while text not in output:
            assert time.monotonic() < end, output
            if select.select([fd], [], [], 0.1)[0]:
                output += os.read(fd, 1000).decode()

    read_until("> ")
    os.write(fd, b"hel")
    checks = tmp_path / "checks"
    before = len(checks.read_text())
    while len(checks.read_text()) < before + 8:     # Some checks meanwhile
        time.sleep(0.05)
    os.write(fd, b"lo\n")
    read_until("got hello")
    (tmp_path / "locked").touch()
    read_until("Session closed because the screen was locked.")
    os.waitpid(pid, 0)
    os.close(fd)
