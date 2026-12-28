import fcntl
import hashlib
import logging
import os
import time

from PySide6.QtCore import QObject, QStandardPaths, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

ANSWER = b"ok"

class SingleInstance(QObject):
    """Allows only one window for each user of the computer and data folder."""

    show_requested = Signal(str)    # Token to bring the window to the front

    def __init__(self, data_dir, parent=None):
        super().__init__(parent)
        folder = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.RuntimeLocation)    # Private folder
        data_id = hashlib.sha256(os.path.realpath(data_dir).encode()).hexdigest()
        self._path = os.path.join(folder, f"pycryptovault-{data_id[:12]}")
        self._lock = None
        self._server = None

    def acquire(self):
        """Returns False if there is already a window."""
        fd = os.open(self._path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return False
        self._lock = fd     # The system releases it when the program ends

        QLocalServer.removeServer(self._path + ".socket")
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._receive)
        if not self._server.listen(self._path + ".socket"):
            logging.warning("Another window will not be able to show this one: %s",
                            self._server.errorString())
        return True

    def _receive(self):
        while socket := self._server.nextPendingConnection():
            socket.disconnected.connect(socket.deleteLater)
            socket.readyRead.connect(lambda s=socket: self._read(s))
            if socket.canReadLine():
                self._read(socket)

    def _read(self, socket):
        if socket.canReadLine():
            token = bytes(socket.readLine(1000).data()).decode(errors="replace").strip()
            socket.write(ANSWER)
            socket.disconnectFromServer()
            self.show_requested.emit(token)

    def show_other(self, seconds=3):
        """Asks the open window to show itself.

        Returns:
            bool: Whether it has answered. It may be starting or closing.
        """
        token = os.environ.get("XDG_ACTIVATION_TOKEN", "")
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            socket = QLocalSocket()
            socket.connectToServer(self._path + ".socket")
            if socket.waitForConnected(500):
                socket.write(token.encode() + b"\n")
                if (socket.waitForReadyRead(1000)
                        and bytes(socket.readAll().data()) == ANSWER):
                    return True
            time.sleep(0.1)
        return False

    def release(self):
        if self._server:
            self._server.close()
        if self._lock is not None:
            os.close(self._lock)
            self._lock = None
