import signal
import sys
import traceback
from pathlib import Path

try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError as e:
    sys.exit(f"The graphical interface is not available: {e}\n"
             "Install it with: python -m pip install -r requirements-gui.txt")

import session
from gui.single_instance import SingleInstance
from gui.window import MainWindow
from locking import VaultBusyError
from migration import MigrationError, migrate
from vault_app import PyCryptoVault, VaultFileManager

def error_handler(window):
    """Returns what to do with the errors that nobody expects. Without it, Qt
    only prints them and the program continues."""
    def handle(kind, error, trace):
        try:
            window.fail(error)
        except Exception as e:      # Not even the error can be shown
            traceback.print_exception(e)
            window.exit_code = 1
            window.end()

    return handle

def main():
    session.protect_memory()
    app = QApplication(sys.argv)
    app.setApplicationName("PyCryptoVault")
    app.setDesktopFileName("pycryptovault")     # On Wayland, it has the icon
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "gui" / "pycryptovault.svg")))
    app.setQuitOnLastWindowClosed(False)    # The window decides when to end

    instance = SingleInstance(VaultFileManager.DATA_PATH)
    if not instance.acquire():
        if instance.show_other():
            print("PyCryptoVault is already open.")
            return 0
        print("Error: PyCryptoVault is already open, but it does not answer.")
        return 1

    try:
        migrated = migrate()
    except (MigrationError, VaultBusyError) as e:
        QMessageBox.critical(None, "PyCryptoVault", str(e))
        instance.release()
        return 1

    window = MainWindow(PyCryptoVault())
    window.login_page.open(migrated.text, error=migrated.is_warning)
    # Queued, because a signal can close it before the application starts
    window.closed.connect(app.exit, Qt.ConnectionType.QueuedConnection)
    instance.show_requested.connect(window.bring_to_front)
    sys.excepthook = error_handler(window)
    # They may be ignored, for example with nohup
    handled = [n for n in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
               if signal.getsignal(n) != signal.SIG_IGN]
    for number in handled:
        signal.signal(number, lambda *_: window.terminate())
    window.show()
    code = app.exec()
    sys.excepthook = sys.__excepthook__
    instance.release()
    if window.close_error:
        for number in handled:      # There is nothing left to clean
            signal.signal(number, signal.SIG_DFL)
        QMessageBox.critical(
            None, "PyCryptoVault", "The session has been closed, but the access to "
            f"Google Drive may still be saved: {window.close_error}")
    return code

if __name__ == "__main__":
    sys.exit(main())
