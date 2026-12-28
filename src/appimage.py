"""Start of the AppImage: opens the window, or the terminal client if there are
arguments, and adds the program to the applications menu of the user."""
import ctypes
import os
import re
import shutil
import sys
import tempfile

import paths

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
COMMAND = os.path.join(os.path.expanduser("~"), ".local", "bin", "pycryptovault")
SYSTEM_DATA = os.path.dirname(paths.DATA_HOME)      # Usually ~/.local/share
MENU_ENTRY = os.path.join(SYSTEM_DATA, "applications", "pycryptovault.desktop")
ICON = os.path.join(SYSTEM_DATA, "icons", "hicolor", "scalable", "apps",
                    "pycryptovault.svg")

HELP = """\
Without arguments, it opens the window. Options of the AppImage:
  --terminal   Open the interactive menu in the terminal
  --install    Add PyCryptoVault to the applications menu, or update it
  --uninstall  Remove it from the menu. Your data is kept
  --version    Show the version

With any other argument, it is the terminal client:
"""

class InstallError(Exception):
    """Raised when the program cannot be installed."""

def _is_appimage(path):
    """Whether the path is a normal file that contains an AppImage."""
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    with open(path, "rb") as file:
        return file.read(11)[8:] == b"AI\x02"

def _check_command():
    """Checks that nothing from the user would be replaced or deleted."""
    if os.path.lexists(COMMAND) and not _is_appimage(COMMAND):
        raise InstallError(f"There is another program in {COMMAND}. "
                           "It has not been changed.")

def _copy(source, target, mode):
    """Copies a file. If it fails, the previous one is not damaged."""
    folder = os.path.dirname(target)
    os.makedirs(folder, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=folder, prefix=".pycryptovault-")
    try:
        with os.fdopen(descriptor, "wb") as copy, open(source, "rb") as original:
            shutil.copyfileobj(original, copy, 1024 * 1024)
            os.fchmod(copy.fileno(), mode)
            copy.flush()
            os.fsync(copy.fileno())
        os.replace(temporary, target)
    except BaseException:
        os.unlink(temporary)
        raise

def _quoted(path):
    """Writes a path as the Exec key of a menu entry needs it."""
    path = re.sub(r'(["`$\\])', r"\\\1", path)
    return '"' + path.replace("\\", "\\\\").replace("%", "%%") + '"'

def _write_menu_entry():
    with open(os.path.join(APP_DIR, "pycryptovault.desktop"), encoding="utf-8") as file:
        entry = file.read()
    entry = entry.replace("Exec=pycryptovault\n", f"Exec={_quoted(COMMAND)}\n")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8") as file:
        file.write(entry)
        file.flush()
        _copy(file.name, MENU_ENTRY, 0o644)

def install():
    """Copies the AppImage to the folder for programs of the user, so that the
    menu still works if the downloaded file is moved or deleted."""
    source = os.environ.get("APPIMAGE")
    if not source or not _is_appimage(os.path.realpath(source)):
        raise InstallError("Only the AppImage can be installed.")
    _check_command()
    if not (os.path.exists(COMMAND) and os.path.samefile(source, COMMAND)):
        _copy(source, COMMAND, 0o755)
    _copy(os.path.join(APP_DIR, "pycryptovault.svg"), ICON, 0o644)
    _write_menu_entry()

def uninstall():
    """Returns whether there was something to remove."""
    _check_command()
    installed = [path for path in (MENU_ENTRY, ICON, COMMAND) if os.path.lexists(path)]
    for path in installed:
        os.unlink(path)
    return bool(installed)

def version():
    with open(os.path.join(APP_DIR, "version"), encoding="utf-8") as file:
        return file.read().strip()

def run_installer(option):
    try:
        if option == "--install":
            install()
            print("PyCryptoVault is in the applications menu. You can delete the "
                  f"downloaded file: there is a copy in {COMMAND}")
            if os.path.dirname(COMMAND) in os.environ.get("PATH", "").split(os.pathsep):
                print("To use it in the terminal, run: pycryptovault -h")
        elif uninstall():
            print(f"PyCryptoVault has been removed. Your data is still in {paths.DATA_HOME}")
        else:
            print("PyCryptoVault is not installed.")
    except (InstallError, OSError) as e:
        print("Error:", e, file=sys.stderr)
        return 1
    return 0

def load_keyboard_libraries():
    """On X11, Qt needs a library that some systems do not have. The included
    one only works with its own version of libxkbcommon, so it cannot be next
    to the ones of Qt: it would be mixed with the library of the system."""
    if os.environ.get("WAYLAND_DISPLAY"):
        return
    try:
        ctypes.CDLL("libxkbcommon-x11.so.0")
    except OSError:
        # In this order, each one finds the previous ones already loaded
        for name in ("libxcb-xkb.so.1", "libxkbcommon.so.0", "libxkbcommon-x11.so.0"):
            ctypes.CDLL(os.path.join(APP_DIR, "keyboard", name))

def main():
    arguments = sys.argv[1:]
    # The name that the user has written, for the help of the terminal client
    sys.argv[0] = os.path.basename(os.environ.get("ARGV0") or "pycryptovault")
    if not arguments:
        load_keyboard_libraries()
        import pycryptovault_gui    # The terminal client does not need Qt
        return pycryptovault_gui.main()
    if arguments in (["--install"], ["--uninstall"]):
        return run_installer(arguments[0])
    if arguments == ["--version"]:
        print("PyCryptoVault", version())
        return 0
    if arguments[0] == "--terminal":
        del sys.argv[1]
    elif arguments[0] in ("-h", "--help"):
        print(HELP)
    import pycryptovault
    return pycryptovault.main()

if __name__ == "__main__":
    sys.exit(main())
