import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

import appimage
import clipboard

SRC = Path(__file__).parent.parent / "src"
PACKAGING = SRC.parent / "packaging"
CONTENT = b"\x7fELF\x02\x01\x01\x00AI\x02 the program"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A folder for the user, and an AppImage that has been downloaded."""
    app = tmp_path / "app"
    app.mkdir()
    for file in (PACKAGING / "pycryptovault.desktop", SRC / "gui/pycryptovault.svg"):
        (app / file.name).write_bytes(file.read_bytes())
    (app / "version").write_text("1.2.3\n")
    home = tmp_path / "home"
    monkeypatch.setattr(appimage, "APP_DIR", str(app))
    monkeypatch.setattr(appimage, "COMMAND", str(home / "bin/pycryptovault"))
    monkeypatch.setattr(appimage, "MENU_ENTRY", str(home / "applications/pycryptovault.desktop"))
    monkeypatch.setattr(appimage, "ICON", str(home / "icons/pycryptovault.svg"))
    downloaded = tmp_path / "PyCryptoVault.AppImage"
    downloaded.write_bytes(CONTENT)
    monkeypatch.setenv("APPIMAGE", str(downloaded))
    return home


def run(monkeypatch, *arguments):
    monkeypatch.setattr(sys, "argv", ["appimage.py", *arguments])
    return appimage.main()


def files(folder):
    return sorted(str(f.relative_to(folder)) for f in folder.rglob("*") if f.is_file())


def test_install_and_uninstall(home, monkeypatch, capsys):
    assert run(monkeypatch, "--install") == 0
    assert files(home) == ["applications/pycryptovault.desktop", "bin/pycryptovault",
                           "icons/pycryptovault.svg"]
    command = home / "bin/pycryptovault"
    assert command.read_bytes() == CONTENT
    assert stat.S_IMODE(command.stat().st_mode) == 0o755
    assert f'Exec="{command}"\n' in Path(appimage.MENU_ENTRY).read_text()

    assert run(monkeypatch, "--uninstall") == 0
    assert files(home) == []
    assert "Your data is still in" in capsys.readouterr().out
    assert run(monkeypatch, "--uninstall") == 0
    assert "not installed" in capsys.readouterr().out


def test_install_replaces_the_previous_version(home, monkeypatch):
    run(monkeypatch, "--install")
    new = CONTENT + b", newer"
    Path(os.environ["APPIMAGE"]).write_bytes(new)
    assert run(monkeypatch, "--install") == 0
    assert (home / "bin/pycryptovault").read_bytes() == new


def test_the_installed_program_can_install_itself_again(home, monkeypatch):
    run(monkeypatch, "--install")
    os.unlink(appimage.MENU_ENTRY)
    monkeypatch.setenv("APPIMAGE", appimage.COMMAND)
    assert run(monkeypatch, "--install") == 0
    assert os.path.exists(appimage.MENU_ENTRY)
    assert (home / "bin/pycryptovault").read_bytes() == CONTENT


@pytest.mark.parametrize("option", ["--install", "--uninstall"])
@pytest.mark.parametrize("is_link", [False, True])
def test_another_program_with_the_same_name_is_kept(home, monkeypatch, capsys, option, is_link):
    command = home / "bin/pycryptovault"
    command.parent.mkdir(parents=True)
    if is_link:
        command.symlink_to(os.environ["APPIMAGE"])
    else:
        command.write_text("#!/bin/sh\n")
    assert run(monkeypatch, option) == 1
    assert "another program" in capsys.readouterr().err
    assert files(home) == ["bin/pycryptovault"]
    assert command.is_symlink() == is_link


def test_failed_copy_keeps_the_previous_version(home, monkeypatch, capsys):
    run(monkeypatch, "--install")
    Path(os.environ["APPIMAGE"]).write_bytes(CONTENT + b", newer")

    def full_disk(*args):
        raise OSError("No space left on device")

    monkeypatch.setattr(appimage.shutil, "copyfileobj", full_disk)
    assert run(monkeypatch, "--install") == 1
    assert "No space left" in capsys.readouterr().err
    assert (home / "bin/pycryptovault").read_bytes() == CONTENT
    assert len(list((home / "bin").iterdir())) == 1


def test_only_an_appimage_can_be_installed(home, monkeypatch, capsys):
    monkeypatch.delenv("APPIMAGE")
    assert run(monkeypatch, "--install") == 1
    assert "Only the AppImage" in capsys.readouterr().err
    assert not home.exists()


def test_special_characters_in_the_menu_entry():
    assert appimage._quoted("/home/a b/x") == '"/home/a b/x"'
    assert appimage._quoted("/a%b$c") == '"/a%%b\\\\$c"'


def test_version(home, monkeypatch, capsys):
    assert run(monkeypatch, "--version") == 0
    assert capsys.readouterr().out == "PyCryptoVault 1.2.3\n"


def test_which_client_is_opened(monkeypatch, capsys):
    import pycryptovault
    import pycryptovault_gui
    opened = []
    monkeypatch.setattr(appimage, "load_keyboard_libraries", lambda: None)
    monkeypatch.setattr(pycryptovault, "main", lambda: opened.append(sys.argv[1:]))
    monkeypatch.setattr(pycryptovault_gui, "main", lambda: opened.append("window"))
    monkeypatch.setenv("ARGV0", "/home/alice/PyCryptoVault.AppImage")

    run(monkeypatch)
    run(monkeypatch, "--terminal", "--clipboard")
    run(monkeypatch, "-u", "alice", "register")
    assert not capsys.readouterr().out
    run(monkeypatch, "-h")
    assert "--install" in capsys.readouterr().out
    assert opened == ["window", ["--clipboard"], ["-u", "alice", "register"], ["-h"]]
    assert sys.argv[0] == "PyCryptoVault.AppImage"


def test_included_keyboard_libraries_are_only_used_if_needed(monkeypatch):
    loaded = []

    def load(name):
        loaded.append(os.path.basename(name))
        if missing and name == "libxkbcommon-x11.so.0":
            raise OSError(name)

    monkeypatch.setattr(appimage.ctypes, "CDLL", load)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    missing = False
    appimage.load_keyboard_libraries()
    assert loaded == ["libxkbcommon-x11.so.0"]
    missing = True
    appimage.load_keyboard_libraries()
    assert loaded[2:] == ["libxcb-xkb.so.1", "libxkbcommon.so.0", "libxkbcommon-x11.so.0"]
    loaded.clear()
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    appimage.load_keyboard_libraries()
    assert not loaded


@pytest.mark.parametrize("in_appimage", [True, False])
def test_clipboard_process_keeps_the_appimage_mounted(monkeypatch, in_appimage):
    """The AppImage is unmounted when nobody has its descriptor open."""
    if in_appimage:
        monkeypatch.setenv("APPIMAGE", "/PyCryptoVault.AppImage")
    else:
        monkeypatch.delenv("APPIMAGE", raising=False)
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
    monkeypatch.setattr(clipboard.shutil, "which", lambda name: name)
    read, write = os.pipe()
    os.set_inheritable(write, True)
    # Instead of the clipboard, a process that waits for its input to end
    popen = subprocess.Popen
    started = []

    def start(command, **options):
        started.append(popen(
            [sys.executable, "-c", "import os, sys, time; sys.stdin.read();"
             "os.write(1, b'ready'); os.close(1); time.sleep(1)"], **options))
        return started[0]

    monkeypatch.setattr(clipboard.subprocess, "Popen", start)
    clipboard.Clipboard().copy("secret")
    os.close(write)
    os.set_blocking(read, False)
    try:
        if in_appimage:
            with pytest.raises(BlockingIOError):    # Still open
                os.read(read, 1)
        else:
            assert os.read(read, 1) == b""
    finally:
        os.close(read)
        started[0].wait()
