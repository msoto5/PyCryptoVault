"""The terminal client in a real terminal, with real processes."""
import os
import pty
import select
import shutil
import signal
import sys
import time
from pathlib import Path

import pytest

import pycryptovault
from vault_app import PyCryptoVault

FIXTURES = Path(__file__).parent / "fixtures"
SRC = Path(pycryptovault.__file__).parent
USER = "test_user"
PASSWORD = "Contrasena-1234!"
SECRET = "valor-ñ"


class Terminal:
    """Runs a command in a new terminal and reads what it shows."""

    def __init__(self, *command, cwd=SRC):
        self.output = ""
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(cwd)
            os.environ.update(TERM="xterm", LC_ALL="C.UTF-8", PS1="$ ")
            os.execvp(command[0], command)

    def read(self, seconds=0.1):
        if select.select([self.fd], [], [], seconds)[0]:
            try:
                self.output += os.read(self.fd, 10000).decode(errors="replace")
            except OSError:     # The program has ended
                time.sleep(seconds)

    def wait_for(self, text, seconds=20):
        """Waits for the text, and returns what was shown before it."""
        end = time.monotonic() + seconds
        while text not in self.output:
            assert time.monotonic() < end, f"{text!r} not in {self.output!r}"
            self.read()
        before, self.output = self.output.split(text, 1)
        return before

    def write(self, text):
        os.write(self.fd, text.encode())

    def close(self):
        for number in (signal.SIGCONT, signal.SIGKILL):
            try:
                os.killpg(os.tcgetpgrp(self.fd), number)
            except OSError:
                pass
        try:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass
        os.close(self.fd)


@pytest.fixture
def project(tmp_path):
    """A copy of the program with its own data: the real one is never used."""
    root = tmp_path / "project"
    shutil.copytree(SRC, root / "src", ignore=shutil.ignore_patterns(
        "__pycache__", "client_secrets.json", "credentials.json"))
    shutil.copytree(FIXTURES / USER, root / ".pycryptovault" / "vaults" / USER)
    (root / "src" / "credentials.json").write_text("access")
    return root


@pytest.fixture
def terminal():
    opened = []

    def run(*command, cwd=SRC):
        opened.append(Terminal(*command, cwd=cwd))
        return opened[-1]

    yield run
    for one in opened:
        one.close()


def program(timeout=300, command="", before=""):
    """Python code that runs the client with another inactivity time."""
    return (f"import sys, pycryptovault as p; p.SESSION_TIMEOUT = {timeout}; "
            "p.watch.start = p.watch.was_locked = lambda: False; "
            f"sys.argv = ['pycryptovault.py', *{command.split()!r}]; {before}\n"
            "p.main()")


def test_ctrl_z_does_not_stop_the_inactivity_time(project, terminal):
    shell = terminal("bash", "--norc", "-i", cwd=project / "src")
    (project / "src" / "run.py").write_text(
        program(3, f"-u {USER} show-container prueba"))
    shell.wait_for("$ ")
    shell.write(f"{sys.executable} run.py\n")
    shell.wait_for("Password:")
    shell.write(PASSWORD + "\n")
    shell.wait_for("show/hide")
    shell.write("\n")
    shell.wait_for(SECRET)
    shell.write("\x1a")
    shown = shell.wait_for("Session closed due to inactivity", seconds=10)
    assert "Stopped" not in shown and SECRET not in shown


def test_ctrl_z_works_again_after_the_session(vaults_dir, monkeypatch):
    shutil.copytree(FIXTURES / USER, vaults_dir / USER)
    vault = PyCryptoVault()
    vault.login(USER, PASSWORD)
    during = []

    def answer(prompt):
        during.append(signal.getsignal(signal.SIGTSTP))
        return "10"

    monkeypatch.setattr("builtins.input", answer)
    monkeypatch.setattr(pycryptovault, "delete_credentials", lambda: None)
    before = signal.getsignal(signal.SIGTSTP)
    pycryptovault.menu_user(vault)
    assert during == [signal.SIG_IGN]
    assert signal.getsignal(signal.SIGTSTP) == before
