import logging
import os

from PySide6.QtCore import SLOT, QObject, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

SERVICE = "org.freedesktop.login1"
MANAGER_PATH = "/org/freedesktop/login1"
# The session of the user, even if the program was not started from it
SESSION_PATH = MANAGER_PATH + "/session/auto"
MANAGER = "org.freedesktop.login1.Manager"
SESSION = "org.freedesktop.login1.Session"
PROPERTIES = "org.freedesktop.DBus.Properties"
CALL_TIMEOUT = 1000     # Milliseconds

class SystemLock(QObject):
    """Notices when the screen is locked or the computer is suspended.

    It uses systemd-logind. Without it, only the inactivity time is left.
    """

    locked = Signal()
    sleeping = Signal()

    def __init__(self, bus=None, parent=None):
        super().__init__(parent)
        self._bus = bus or QDBusConnection.systemBus()
        self._delay = None
        connected = self._bus.isConnected() and all((
            # The desktop changes a property when it locks the screen
            self._bus.connect(SERVICE, "", PROPERTIES, "PropertiesChanged",
                              self, SLOT("_properties_changed(QString,QVariantMap)")),
            self._bus.connect(SERVICE, MANAGER_PATH, MANAGER, "PrepareForSleep",
                              self, SLOT("_prepare_for_sleep(bool)"))))
        if not connected:
            logging.warning("The session will not be closed when the computer "
                            "is locked or suspended: systemd-logind is not available")

    def _call(self, path, interface, method, *args):
        """Returns the first value of the answer, or None if it fails."""
        proxy = QDBusInterface(SERVICE, path, interface, self._bus)
        proxy.setTimeout(CALL_TIMEOUT)
        reply = proxy.call(method, *args)
        if reply.type() != QDBusMessage.MessageType.ReplyMessage:
            logging.warning("%s failed: %s", method, reply.errorMessage())
            return None
        return reply.arguments()[0]

    @Slot(str, "QVariantMap")
    def _properties_changed(self, interface, changed):
        if interface == SESSION:
            # The change can be in the session of another user, so it asks for
            # ours. Without an answer, it is safer to believe that it is ours
            value = self._call(SESSION_PATH, PROPERTIES, "Get", SESSION, "LockedHint")
            if changed.get("LockedHint") if value is None else value.variant():
                self.locked.emit()

    @Slot(bool)
    def _prepare_for_sleep(self, start):
        if start:
            self.sleeping.emit()

    def delay_sleep(self):
        """Makes the system wait before sleeping until allow_sleep is called.

        The system has its own limit, so this can never prevent it.
        """
        if self._delay is None and self._bus.isConnected():
            answer = self._call(MANAGER_PATH, MANAGER, "Inhibit", "sleep",
                                "PyCryptoVault", "Closing the session", "delay")
            if answer is not None and answer.isValid():
                self._delay = os.dup(answer.fileDescriptor())

    def allow_sleep(self):
        if self._delay is not None:
            os.close(self._delay)
            self._delay = None
