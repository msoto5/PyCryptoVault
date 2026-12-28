"""The terminal client in a real terminal, with real processes."""
import os
import pty
import select
import shutil
import signal
import sys
import tempfile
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

    def wait_for_end(self, seconds=10):
        """Returns the exit code."""
        end = time.monotonic() + seconds
        while (result := os.waitpid(self.pid, os.WNOHANG)) == (0, 0):
            assert time.monotonic() < end, f"It has not ended: {self.output!r}"
            if self.fd is None:
                time.sleep(0.05)
            else:
                self.read(0.05)
        self.pid = None
        return os.waitstatus_to_exitcode(result[1])

    def hang_up(self):
        """Closes the terminal. The system tells the programs inside."""
        os.close(self.fd)
        self.fd = None

    def close(self):
        if self.fd is not None:
            self.hang_up()
        if self.pid is not None:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A copy of the program with its own data: the real one is never used."""
    root = tmp_path / "project"
    shutil.copytree(SRC, root / "src", ignore=shutil.ignore_patterns(
        "__pycache__", "client_secrets.json", "credentials.json"))
    data = root / "data" / "pycryptovault"
    shutil.copytree(FIXTURES / USER, data / "vaults" / USER)
    (data / "credentials.json").write_text("access")
    monkeypatch.setenv("XDG_DATA_HOME", str(root / "data"))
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


@pytest.mark.parametrize("option, action", [("1", "login"), ("2", "register")])
def test_ctrl_z_is_ignored_while_checking_the_password(
        project, terminal, option, action):
    """Otherwise 'fg' would open the session much later, without a password."""
    shell = terminal("bash", "--norc", "-i", cwd=project / "src")
    slow = (f"import time; real = p.PyCryptoVault.{action}; "
            f"p.PyCryptoVault.{action} = lambda *a: "
            "(print('checking', flush=True), time.sleep(1), real(*a))")
    (project / "src" / "run.py").write_text(program(before=slow))
    shell.wait_for("$ ")
    shell.write(f"{sys.executable} run.py\n")
    shell.wait_for("Select an option:")
    shell.write(option + "\n")
    shell.wait_for("Username:")
    shell.write((USER if option == "1" else "new_user") + "\n")
    shell.wait_for("Password:")
    shell.write(PASSWORD + "\n")
    shell.wait_for("checking")
    shell.write("\x1a")
    assert "Stopped" not in shell.wait_for("User Menu")


def test_ctrl_z_works_again_after_the_session(vaults_dir, monkeypatch):
    shutil.copytree(FIXTURES / USER, vaults_dir / USER)
    answers = iter(["1", USER, "10", "3"])      # Log in, log out and exit
    handlers = []

    def answer(prompt):
        handlers.append(signal.getsignal(signal.SIGTSTP))
        return next(answers)

    monkeypatch.setattr("builtins.input", answer)
    monkeypatch.setattr(pycryptovault, "getpass", lambda prompt: PASSWORD)
    monkeypatch.setattr(pycryptovault, "delete_credentials", lambda: None)
    before = signal.getsignal(signal.SIGTSTP)
    pycryptovault.menu_start(PyCryptoVault())
    assert handlers == [before, before, signal.SIG_IGN, before]


### Asked to end by the system
SIGNALS = [signal.SIGTERM, signal.SIGHUP]


def run_program(terminal, project, before="", timeout=300, command=""):
    (project / "src" / "run.py").write_text(program(timeout, command, before))
    return terminal(sys.executable, "run.py", cwd=project / "src")


def log_in(client):
    client.wait_for("Select an option:")
    client.write("1\n")
    client.wait_for("Username:")
    client.write(USER + "\n")
    client.wait_for("Password:")
    client.write(PASSWORD + "\n")
    client.wait_for("Logout and exit")
    client.wait_for("Select an option:")



@pytest.mark.parametrize("number", SIGNALS)
@pytest.mark.parametrize("place", ["menu", "screen", "password"])
def test_signal_while_waiting_ends_at_once(project, terminal, number, place):
    client = run_program(terminal, project)
    if place == "password":
        client.wait_for("Select an option:")
        client.write("1\n")
        client.wait_for("Username:")
        client.write(USER + "\n")
        client.wait_for("Password:")
    else:
        log_in(client)
    if place == "screen":
        client.write("3\n")
        client.wait_for("name:")
        client.write("prueba\n")
        client.wait_for("show/hide")
    os.kill(client.pid, number)
    assert client.wait_for_end(seconds=5) == 128 + number
    assert not (project / "data" / "pycryptovault" / "credentials.json").exists()


@pytest.mark.parametrize("number", SIGNALS)
def test_signal_while_saving_waits_until_it_ends(project, terminal, number):
    slow = ("import time, vault_app; replace = vault_app.os.replace; "
            "vault_app.os.replace = lambda *a: (print('saving', flush=True), "
            "time.sleep(1), replace(*a), print('saved', flush=True))")
    client = run_program(terminal, project, before=slow)
    log_in(client)
    client.write("2\n")
    client.wait_for("container name:")
    client.write("new\n")
    client.wait_for("saving")
    os.kill(client.pid, number)
    client.wait_for("saved")
    client.wait_for("saved")    # The container and the index
    assert client.wait_for_end() == 128 + number
    assert not (project / "data" / "pycryptovault" / "credentials.json").exists()
    folder = project / "data" / "pycryptovault" / "vaults"
    assert not list(folder.rglob(".tmp-*"))
    assert len([p for p in (folder / USER).iterdir() if len(p.name) == 36]) == 2


def test_closing_the_terminal_ends_the_session(project, terminal):
    client = run_program(terminal, project)
    log_in(client)
    client.hang_up()
    client.wait_for_end()
    assert not (project / "data" / "pycryptovault" / "credentials.json").exists()


def test_signal_while_waiting_for_the_browser(project, terminal):
    """The login can take minutes, and nothing is being saved."""
    (project / "data" / "pycryptovault" / "credentials.json").unlink()
    (project / "data" / "pycryptovault" / "client_secrets.json").write_text(
        '{"installed": {"client_id": "test", "client_secret": "test", '
        '"auth_uri": "https://localhost", "token_uri": "https://localhost"}}')
    browser = ("import webbrowser; webbrowser.get = lambda *a: type('B', (), {"
               "'open': lambda *a, **k: print('opened', flush=True)})()")
    client = run_program(terminal, project, before=browser)
    log_in(client)
    client.write("6\n")
    client.wait_for("opened")
    os.kill(client.pid, signal.SIGTERM)
    assert client.wait_for_end() == 128 + signal.SIGTERM


def test_ignored_hangup_is_still_ignored(monkeypatch):
    """For example, with nohup."""
    before = signal.getsignal(signal.SIGTERM)
    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        with pycryptovault.ending.handled():
            assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
            assert signal.getsignal(signal.SIGTERM) == pycryptovault.ending.receive
        assert signal.getsignal(signal.SIGTERM) == before
    finally:
        signal.signal(signal.SIGHUP, previous)


@pytest.mark.parametrize("number", SIGNALS)
def test_signal_closes_the_window(project, terminal, number, monkeypatch):
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:     # For the socket
        monkeypatch.setenv("XDG_RUNTIME_DIR", folder)
        client = terminal(
            sys.executable, "-c",
            "import sys, pycryptovault_gui as p, gui.window as w; "
            "w.MainWindow.showEvent = lambda *a: print('window shown', flush=True); "
            "sys.exit(p.main())", cwd=project / "src")
        client.wait_for("window shown")
        os.kill(client.pid, number)
        assert client.wait_for_end() == 0
    assert not (project / "data" / "pycryptovault" / "credentials.json").exists()
