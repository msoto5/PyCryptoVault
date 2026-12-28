import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

import clipboard
import pycryptovault
from clipboard import Clipboard, ClipboardError
from test_screens import FakeScreen, vault, view  # noqa: F401

needs_x11 = pytest.mark.skipif(
    not (shutil.which("xclip") and shutil.which("Xvfb")),
    reason="xclip and Xvfb are not installed")


@pytest.fixture
def display(monkeypatch):
    """Virtual screen with its own clipboard: the real one is never used.

    By default Xvfb restarts when its last client leaves, which never happens
    in a real session because there are always other programs.
    """
    read, write = os.pipe()
    server = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write), "-nolisten", "tcp", "-noreset"],
        pass_fds=[write], stderr=subprocess.DEVNULL)
    os.close(write)
    with os.fdopen(read) as pipe:
        number = pipe.readline().strip()
    assert number
    monkeypatch.setenv("DISPLAY", f":{number}")
    monkeypatch.delenv("XAUTHORITY", raising=False)
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
    monkeypatch.setattr(clipboard, "MAX_SECONDS", 3)
    yield
    server.terminate()
    server.wait()


def wait_until_cleared(text):
    start = time.monotonic()
    while clipboard._read() == text.encode():
        assert time.monotonic() - start < 10
        time.sleep(0.05)
    return time.monotonic() - start


def test_limit_is_ten_seconds():
    assert clipboard.MAX_SECONDS == 10


@needs_x11
def test_copied_text_is_cleared_on_time(display):
    text = "contraseña-€ $(x)\n"
    Clipboard().copy(text)
    assert clipboard._read() == text.encode()
    assert 1 < wait_until_cleared(text) < 3
    assert not clipboard._read()


@needs_x11
def test_something_else_copied_later_is_kept(display):
    Clipboard().copy("secret")
    other = clipboard._own(b"other", 10)
    time.sleep(3.5)
    assert clipboard._read() == b"other"
    other.terminate()
    other.wait()


@needs_x11
def test_text_taken_by_a_clipboard_manager_is_cleared(display):
    Clipboard().copy("secret")
    manager = clipboard._own(b"secret", 10)
    assert wait_until_cleared("secret") < 3
    manager.wait()


@needs_x11
def test_cleared_even_if_the_program_is_killed(display):
    code = ("import os, clipboard; clipboard.MAX_SECONDS = 3;"
            "clipboard.Clipboard().copy('secret'); os.kill(os.getpid(), 9)")
    result = subprocess.run([sys.executable, "-c", code],
                            cwd=os.path.dirname(clipboard.__file__))
    assert result.returncode == -9
    assert clipboard._read() == b"secret"
    assert wait_until_cleared("secret") < 3


@pytest.fixture
def process(display):
    """The process that owns the clipboard, and somebody that takes the text."""
    process = subprocess.Popen(
        [sys.executable, "-I", clipboard.__file__, "3"], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    yield process
    for pipe in (process.stdout, process.stderr):
        pipe.close()
    process.kill()
    process.wait()


def take_text():
    start = time.monotonic()
    while clipboard._read() != b"secret":
        assert time.monotonic() - start < 5
    return clipboard._own(b"secret", 10)


@needs_x11
def test_cleared_if_the_program_ends_before_the_answer(process):
    process.stdout.close()
    with process.stdin:
        process.stdin.write(b"secret")
    manager = take_text()
    assert wait_until_cleared("secret") < 3
    assert process.wait(5) == 0
    manager.wait()


@needs_x11
def test_cleared_at_once_if_the_process_is_asked_to_end(process):
    with process.stdin:
        process.stdin.write(b"secret")
    assert process.stdout.read(5) == clipboard.READY
    manager = take_text()
    process.terminate()
    assert wait_until_cleared("secret") < 1
    assert process.wait(5) == 0
    manager.wait()


@needs_x11
def test_memory_of_the_process_is_never_saved(process):
    process.stdin.write(b"secret")
    process.stdin.flush()
    start = time.monotonic()
    while not re.search(r"core file size +[01] +[01] ",
                        Path(f"/proc/{process.pid}/limits").read_text()):
        assert time.monotonic() - start < 5
        time.sleep(0.05)
    process.stdin.close()


@needs_x11
def test_secret_is_not_in_the_arguments(display):
    Clipboard().copy("very-secret-text")
    processes = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True)
    assert "xclip" in processes.stdout
    assert "very-secret-text" not in processes.stdout
    wait_until_cleared("very-secret-text")


@needs_x11
def test_failed_copy_is_reported(monkeypatch):
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
    monkeypatch.setenv("DISPLAY", ":54321")
    with pytest.raises(ClipboardError):
        Clipboard().copy("secret")


@pytest.mark.parametrize("variables, tool, error", [
    ({"DISPLAY": ":0", "WSL_DISTRO_NAME": "Ubuntu"}, "xclip", "WSL"),
    ({}, "xclip", "graphical"),
    ({"DISPLAY": ":0"}, None, "installed"),
])
def test_not_available(monkeypatch, capsys, variables, tool, error):
    for name in ("DISPLAY", "WSL_DISTRO_NAME"):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(clipboard.shutil, "which", lambda name: tool)
    monkeypatch.setattr("sys.argv", ["pycryptovault.py", "--clipboard"])
    pycryptovault.main()    # It ends before showing the menu
    assert error in capsys.readouterr().out


class FakeClipboard:
    def __init__(self, error=None):
        self.copied = []
        self.error = error

    def copy(self, text):
        if self.error:
            raise ClipboardError(self.error)
        self.copied.append(text)


def test_copy_in_the_viewer(vault):  # noqa: F811
    def view_with(fake, keys):
        screen = FakeScreen(keys, size=(12, 80))
        pycryptovault.curses_view_container(
            screen, vault.list_containers("web"), vault, fake)
        return screen.shown

    fake = FakeClipboard()
    first, copied, moved, _ = view_with(fake, ["c", " ", " ", "q"])
    assert fake.copied == ["valor1"]
    assert "c: copy" in first and "q: exit" in first
    assert "within 10 seconds" in copied and "valor" not in copied
    assert "within" not in moved

    _, failed = view_with(FakeClipboard("no screen"), ["c", "q"])
    assert "Error: no screen" in failed and "Copied" not in failed

    # It is optional: without a clipboard, the key does nothing
    assert all("opy" not in shown and "opied" not in shown
               for shown in view(vault, ["c", "q"]))


def test_clipboard_is_only_used_if_requested(monkeypatch):
    used = []
    monkeypatch.setattr(pycryptovault, "Clipboard", lambda: "clipboard")
    monkeypatch.setattr(pycryptovault, "start_terminal_ui", used.append)
    monkeypatch.setattr(pycryptovault, "run_pycryptovault",
                        lambda args, clipboard: used.append(clipboard))
    for args in ([], ["--clipboard"], ["show-container", "a"],
                 ["--clipboard", "show-container", "a"]):
        monkeypatch.setattr("sys.argv", ["pycryptovault.py", *args])
        pycryptovault.main()
    assert used == [None, "clipboard"] * 2
