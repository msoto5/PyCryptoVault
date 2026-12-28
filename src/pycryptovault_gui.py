import signal
import sys

try:
    from PySide6.QtWidgets import QApplication
except ImportError as e:
    sys.exit(f"The graphical interface is not available: {e}\n"
             "Install it with: python -m pip install -r requirements-gui.txt")

from gui.single_instance import SingleInstance
from gui.window import MainWindow
from vault_app import PyCryptoVault, VaultFileManager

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
    window.closed.connect(app.exit)
    instance.show_requested.connect(window.bring_to_front)
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda *_: window.close())
    window.show()
    code = app.exec()
    instance.release()
    return code

if __name__ == "__main__":
    sys.exit(main())
