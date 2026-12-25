import curses

import pytest

import passwords
import pycryptovault
from passwords import CHARACTER_SETS, PasswordOptionsError, generate_password
from test_screens import ESC, FakeScreen, run_cli, stored, vault, view  # noqa: F401

CTRL_G = "\x07"


def sets_used(password):
    assert all(any(c in group for group in CHARACTER_SETS.values()) for c in password)
    return {name for name, group in CHARACTER_SETS.items()
            if any(c in group for c in password)}


def test_default_password():
    generated = {generate_password() for _ in range(100)}
    assert len(generated) == 100
    for password in generated:
        assert len(password) == 20
        assert sets_used(password) == set(CHARACTER_SETS)


@pytest.mark.parametrize("sets", [["digits"], ["lowercase", "symbols"],
                                  list(CHARACTER_SETS)])
@pytest.mark.parametrize("length", [8, 128])
def test_only_and_all_the_selected_sets_are_used(length, sets):
    for _ in range(50):
        password = generate_password(length, sets)
        assert len(password) == length
        assert sets_used(password) == set(sets)


def test_passwords_come_from_the_secrets_module(monkeypatch):
    monkeypatch.setattr(passwords.secrets, "choice", lambda alphabet: alphabet[0])
    assert generate_password(8, ["digits"]) == "0" * 8


@pytest.mark.parametrize("length, sets", [(7, ["digits"]), (129, ["digits"]),
                                          (-1, ["digits"]), (20, [])])
def test_invalid_options(length, sets):
    with pytest.raises(PasswordOptionsError):
        generate_password(length, sets)


def test_generate_when_adding(vault):
    before = stored(vault)
    screen = FakeScreen(["a", "\n", *"draft", CTRL_G, "\n", " "])
    pycryptovault.curses_add_secret(screen, "web", vault)
    *others, (name, password) = stored(vault)
    assert others == before and name == "a"
    assert len(password) == 20 and sets_used(password) == set(CHARACTER_SETS)
    assert not any(password in shown for shown in screen.shown)


def test_generate_when_editing_with_options(vault):
    shown = view(vault, ["e", "\n", CTRL_G, curses.KEY_UP, curses.KEY_LEFT,
                         "2", "4", "4", "2", "4", "\n", "q"])
    (name, password), *others = stored(vault)
    assert name == "clave1" and others == [("clave2", "valor2"), ("clave3", "valor3")]
    assert len(password) == 29
    assert sets_used(password) == {"lowercase", "uppercase", "digits"}
    assert not any(password in screen for screen in shown)


def test_going_back_keeps_what_was_written(vault):
    screen = FakeScreen(["a", "\n", "b", CTRL_G, ESC, "c", "\n", " "])
    pycryptovault.curses_add_secret(screen, "web", vault)
    assert stored(vault)[-1] == ("a", "bc")
    assert "Secret name: a" in screen.shown[5] and "Ctrl+G" in screen.shown[5]


def test_ctrl_g_does_nothing_in_the_name(vault):
    screen = FakeScreen(["a", CTRL_G, "\n", "b", "\n", " "])
    pycryptovault.curses_add_secret(screen, "web", vault)
    assert stored(vault)[-1] == ("a", "b")


def test_options_stay_in_their_limits():
    def generate(*keys):
        return pycryptovault.curses_generate_password(FakeScreen([*keys, "\n"]))

    assert len(generate(*[curses.KEY_DOWN] * 5)) == 8
    assert len(generate(*[curses.KEY_UP] * 20)) == 128
    assert sets_used(generate("1", "2", "3", "4")) == {"symbols"}


def test_options_time_out(monkeypatch):
    class IdleScreen(FakeScreen):
        def get_wch(self):
            raise curses.error("no input")

    monkeypatch.setattr(pycryptovault, "SESSION_TIMEOUT", 0.1)
    with pytest.raises(pycryptovault.SessionTimeout):
        pycryptovault.curses_generate_password(IdleScreen([]))


def test_generate_command(vault, monkeypatch, capsys):
    run_cli(monkeypatch, "generate-secret", "web", "github")
    run_cli(monkeypatch, "generate-secret", "web", "bank", "--length", "12",
            "--no-symbols", "--no-uppercase")
    output = capsys.readouterr()
    (_, first), (name, second) = stored(vault)[-2:]
    assert len(first) == 20 and sets_used(first) == set(CHARACTER_SETS)
    assert name == "bank" and len(second) == 12
    assert sets_used(second) == {"lowercase", "digits"}
    assert output.out.count("successfully") == 2
    for password in (first, second):
        assert password not in output.out + output.err


def test_generate_command_errors(vault, monkeypatch, capsys):
    before = stored(vault)
    for args, error in [
        (["web", "a", "--length", "3"], "length"),
        (["web", "a", *(f"--no-{name}" for name in CHARACTER_SETS)], "at least one"),
        (["web", "\x1b[2J"], "Secret names"),
        (["web", " "], "Secret names"),
        (["nada", "a"], "not found"),
    ]:
        run_cli(monkeypatch, "generate-secret", *args)
        output = capsys.readouterr().out
        assert error in output and "successfully" not in output
        assert "\x1b" not in output
    assert stored(vault) == before
