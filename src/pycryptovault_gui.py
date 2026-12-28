import signal
import sys
import traceback

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
except ImportError as e:
    sys.exit(f"The graphical interface is not available: {e}\n"
             "Install it with: python -m pip install -r requirements-gui.txt")

from gui.single_instance import SingleInstance
from gui.window import MainWindow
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
    app = QApplication(sys.argv)
    app.setApplicationName("PyCryptoVault")
    app.setDesktopFileName("pycryptovault")
    app.setQuitOnLastWindowClosed(False)    # The window decides when to end

    instance = SingleInstance(VaultFileManager.DATA_PATH)
    if not instance.acquire():
        if instance.show_other():
            print("PyCryptoVault is already open.")
            return 0
        print("Error: PyCryptoVault is already open, but it does not answer.")
        return 1

    window = MainWindow(PyCryptoVault())
    # Queued, because a signal can close it before the application starts
    window.closed.connect(app.exit, Qt.ConnectionType.QueuedConnection)
    instance.show_requested.connect(window.bring_to_front)
    sys.excepthook = error_handler(window)
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(number) != signal.SIG_IGN:      # For example, with nohup
            signal.signal(number, lambda *_: window.close())
    window.show()
    code = app.exec()
    sys.excepthook = sys.__excepthook__
    instance.release()
    return code

if __name__ == "__main__":
    sys.exit(main())
