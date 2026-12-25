import curses
import time

import pytest

import pycryptovault
from vault_app import PyCryptoVault

USER = "test_user"
PASSWORD = "Contrasena-1234!"


@pytest.fixture
def answers(monkeypatch):
    """Simulates what the user types. Passwords go in the same list."""
    pending = []

    def reply(prompt=""):
        answer = pending.pop(0)
        if callable(answer):
            return answer()
        return answer

    monkeypatch.setattr("builtins.input", reply)
    monkeypatch.setattr(pycryptovault, "getpass", reply)
    monkeypatch.setattr(pycryptovault, "delete_credentials", lambda: None)
    return pending


def test_menu_closes_after_three_failed_logins(vaults_dir, answers, capsys):
    answers += ["1", USER, "mala"] * 3
    pycryptovault.menu_start(PyCryptoVault())
    assert "Too many failed attempts" in capsys.readouterr().out


def test_successful_login_resets_the_attempts(vaults_dir, answers, capsys):
    answers += ["2", USER, PASSWORD, "10"]
    answers += ["1", USER, "mala"] * 2 + ["1", USER, PASSWORD, "10"]
    answers += ["1", USER, "mala"] * 3
    pycryptovault.menu_start(PyCryptoVault())
    assert capsys.readouterr().out.count("Login failed") == 5
    assert not answers


def test_session_closes_when_inactive(vaults_dir, answers, capsys, monkeypatch):
    monkeypatch.setattr(pycryptovault, "SESSION_TIMEOUT", 0.2)
    vault = PyCryptoVault()
    vault.register(USER, PASSWORD)
    answers.append(lambda: time.sleep(5))
    start = time.monotonic()
    pycryptovault.menu_user(vault)
    assert time.monotonic() - start < 2
    assert vault.user is None
    assert "inactivity" in capsys.readouterr().out


def test_alarm_is_off_while_working(monkeypatch):
    monkeypatch.setattr(pycryptovault, "SESSION_TIMEOUT", 0.1)
    monkeypatch.setattr("builtins.input", lambda prompt: "1")
    assert pycryptovault.session_input("") == "1"
    time.sleep(0.3)  # If the alarm was still active, it would go off here


def test_menu_survives_user_errors(vaults_dir, answers, capsys):
    vault = PyCryptoVault()
    vault.register(USER, PASSWORD)
    answers += ["3", "nada", "4", "nada", "5", "nada", "2", "\x1b[2J",
                "2", "correo", "2", "correo", "10"]
    pycryptovault.menu_user(vault)
    output = capsys.readouterr().out
    assert output.count("Container 'nada' not found.") == 3
    assert "\x1b" not in output
    assert "Container 'correo_2' created" in output


class FakeWindow:
    def __init__(self, keys):
        self.keys = keys

    def getmaxyx(self):
        return 24, 30

    def get_wch(self):
        if not self.keys:
            time.sleep(0.05)
            raise curses.error("no input")
        return self.keys.pop(0)

    def addstr(self, y, x, text):
        assert x + len(text) < 30

    def timeout(self, ms): pass
    def move(self, y, x): pass
    def clrtoeol(self): pass
    def refresh(self): pass


def test_secret_input_edits_and_accepts_long_text():
    keys = ["ñ", "x", curses.KEY_BACKSPACE, curses.KEY_LEFT, *"a" * 100, "\n"]
    assert pycryptovault.curses_get_input(
        FakeWindow(keys), "Secret name: ", 2, 0) == "ñ" + "a" * 100


def test_secret_input_times_out(monkeypatch):
    monkeypatch.setattr(pycryptovault, "SESSION_TIMEOUT", 0.1)
    with pytest.raises(pycryptovault.SessionTimeout):
        pycryptovault.curses_get_input(FakeWindow(["a"]), "Secret name: ", 2, 0)


def test_ctrl_c_in_menu_exits_cleanly(monkeypatch, capsys):
    def interrupt(prompt):
        raise KeyboardInterrupt

    deleted = []
    monkeypatch.setattr("sys.argv", ["pycryptovault.py"])
    monkeypatch.setattr("builtins.input", interrupt)
    monkeypatch.setattr(pycryptovault, "delete_credentials", lambda: deleted.append(1))
    pycryptovault.main()
    assert deleted and "Exiting safely" in capsys.readouterr().out


def test_exit_from_both_menus(vaults_dir, answers, monkeypatch, capsys):
    deleted = []
    monkeypatch.setattr(pycryptovault, "delete_credentials", lambda: deleted.append(1))
    monkeypatch.setattr("sys.argv", ["pycryptovault.py"])
    answers += ["3"]
    pycryptovault.main()
    assert "Goodbye" in capsys.readouterr().out

    answers += ["2", USER, PASSWORD, "11"]
    with pytest.raises(SystemExit) as end:
        pycryptovault.main()
    assert not end.value.code   # Exits without error
    assert deleted and not answers
