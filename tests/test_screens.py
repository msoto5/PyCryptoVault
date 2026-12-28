import curses
import io

import pytest

import pycryptovault
from models import SecretNotFoundError
from vault_app import PyCryptoVault

USER = "test_user"
PASSWORD = "Contrasena-1234!"
CTRL_U = "\x15"
ESC = "\x1b"


class FakeScreen:
    """Screen in memory. It fails like curses if the text does not fit."""

    def __init__(self, keys, size=(12, 60)):
        self.keys = list(keys)
        self.size = size
        self.rows = {}
        self.shown = []     # Content of the screen before each key

    def getmaxyx(self): return self.size
    def erase(self): self.rows = {}
    def move(self, y, x): self.y = y
    def clrtoeol(self): self.rows.pop(self.y, None)
    def refresh(self): pass
    def timeout(self, ms): pass

    def addstr(self, y, x, text, attributes=0):
        height, width = self.size
        if y >= height or x + pycryptovault.text_width(text) >= width:
            raise curses.error("does not fit")
        self.rows[y] = text

    def get_wch(self):
        self.shown.append("\n".join(self.rows[y] for y in sorted(self.rows)))
        return self.keys.pop(0)


@pytest.fixture
def vault(vaults_dir):
    vault = PyCryptoVault()
    vault.register(USER, PASSWORD)
    vault.create_container("web")
    for i in (1, 2, 3):
        vault.add_secret_search("web", f"clave{i}", f"valor{i}")
    return vault


def view(vault, keys, **kwargs):
    screen = FakeScreen(keys, **kwargs)
    pycryptovault.curses_view_container(screen, vault.list_containers("web"), vault)
    assert not screen.keys
    return screen.shown


def stored(vault):
    """Reads the secrets from disk with a new session."""
    other = PyCryptoVault()
    other.login(USER, PASSWORD)
    return [(s.name, s.data) for s in other.show_container_search("web")]


def test_only_the_selected_secret_is_revealed(vault):
    first, revealed, moved, second, hidden = view(
        vault, ["\n", curses.KEY_DOWN, " ", " ", "q"])
    assert "clave1" in first and "clave3" in first and "valor" not in first
    assert "valor1" in revealed and "valor2" not in revealed
    assert "valor" not in moved
    assert "valor2" in second and "valor1" not in second
    assert "valor" not in hidden


def test_edit_secret(vault):
    view(vault, [curses.KEY_DOWN, "e", "\n", CTRL_U, *"nuevo-ñ", "\n", "q"])
    assert stored(vault) == [("clave1", "valor1"), ("clave2", "nuevo-ñ"),
                           ("clave3", "valor3")]


def test_cancelled_changes_keep_the_secrets(vault):
    before = stored(vault)
    view(vault, ["e", *"xx", ESC, "e", "\n", *"xx", ESC, "d", "n", ESC])
    assert stored(vault) == before


def test_delete_secrets_until_empty(vault):
    shown = view(vault, [curses.KEY_DOWN, curses.KEY_DOWN, "d", "y",
                       "d", "y", "d", "y", "e", "d", "\n", "q"])
    assert "Delete? (y/n) 'clave3'" in shown[3]
    assert "Delete? (y/n) 'clave2'" in shown[5]
    assert "There are no secrets" in shown[-1]
    assert stored(vault) == []


def test_change_made_in_another_session_is_not_overwritten(vault):
    old = vault.show_container_search("web")[0]
    container = vault.list_containers("web")
    vault.delete_secret(container.id, old)
    before = stored(vault)
    with pytest.raises(SecretNotFoundError):
        vault.delete_secret(container.id, old)
    with pytest.raises(SecretNotFoundError):
        vault.edit_secret(container.id, old, "a", "b")
    assert stored(vault) == before


def test_long_content_and_small_window(vault):
    container = vault.list_containers("web")
    secret = vault.show_container(container.id)[2]
    content = "".join(chr(0x4e00 + i) for i in range(200))  # They use two columns
    vault.edit_secret(container.id, secret, "clave3", content)

    shown = view(vault, [curses.KEY_DOWN] * 2 + ["\n"] + [curses.KEY_NPAGE] * 20
                 + [curses.KEY_PPAGE] * 20 + ["q"], size=(8, 20))
    assert "> clave3:" in shown[3]
    assert all(any(c in screen for screen in shown) for c in content)
    assert "clave1" in shown[-1]

    view(vault, ["\n", "q"], size=(2, 5))     # It does not fail even if nothing fits


def test_add_secret_can_be_cancelled(vault):
    before = stored(vault)
    assert pycryptovault.curses_add_secret(FakeScreen(["a", ESC]), "web", vault) is None
    assert stored(vault) == before
    pycryptovault.curses_add_secret(FakeScreen(["a", "\n", "b", "\n", " "]), "web", vault)
    assert stored(vault) == before + [("a", "b")]


def run_cli(monkeypatch, *args, answer=None):
    def reply(prompt):
        assert answer is not None, "It should not ask"
        return answer

    monkeypatch.setattr("sys.argv", ["pycryptovault.py", "-u", USER, *args])
    monkeypatch.setattr(pycryptovault, "getpass", lambda prompt: PASSWORD)
    monkeypatch.setattr(pycryptovault, "delete_credentials", lambda: None)
    monkeypatch.setattr("builtins.input", reply)
    pycryptovault.main()


def test_secrets_are_printed_only_on_request(vault, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO())
    run_cli(monkeypatch, "show-container", "web")
    output = capsys.readouterr().out
    assert "--print" in output and "valor" not in output
    run_cli(monkeypatch, "show-container", "web", "--print")
    assert "clave1: valor1" in capsys.readouterr().out


def test_cli_deletions_ask_for_confirmation(vault, vaults_dir, monkeypatch):
    run_cli(monkeypatch, "delete-container", "web", answer="n")
    run_cli(monkeypatch, "delete-user", answer="")
    assert len(stored(vault)) == 3
    run_cli(monkeypatch, "delete-container", "web", "--yes")
    run_cli(monkeypatch, "delete-user", answer="y")
    assert not (vaults_dir / USER).exists()


def test_menu_deletions_ask_for_confirmation(vault, monkeypatch, capsys):
    answers = ["5", "web", "n", "9", "n", "5", "web", "y", "9", "Y"]
    monkeypatch.setattr("builtins.input", lambda prompt: answers.pop(0))
    monkeypatch.setattr(pycryptovault, "delete_credentials", lambda: None)
    pycryptovault.menu_user(vault)
    output = capsys.readouterr().out
    assert output.count("Operation canceled") == 2
    assert output.index("canceled") < output.index("'web' deleted")
    assert not answers and vault.user is None


@pytest.mark.parametrize("terminal", [True, False])
def test_printed_secrets_do_not_alter_the_terminal(vault, monkeypatch, capsys, terminal):
    container = vault.list_containers("web")
    secret = vault.show_container(container.id)[0]
    data = "a\x1b]0;title\x07\nb\u202e"
    vault.edit_secret(container.id, secret, "clave1", data)
    monkeypatch.setattr("sys.stdout.isatty", lambda: terminal)
    run_cli(monkeypatch, "show-container", "web", "--print")
    output = capsys.readouterr().out
    if terminal:
        assert "- clave1: a\\x1b]0;title\\x07\\nb\\u202e\n" in output
    else:       # Scripts need the exact content
        assert f"- clave1: {data}\n" in output
