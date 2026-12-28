import math
import time

from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtGui import QCursor

WARNING_SECONDS = 30

ACTIVITY = (QEvent.Type.KeyPress, QEvent.Type.InputMethod,
            QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove,
            QEvent.Type.Wheel, QEvent.Type.TouchBegin)

def _now():
    return time.clock_gettime(time.CLOCK_BOOTTIME)  # It counts suspended time

class InactivityMonitor(QObject):
    """Notices when the user does not touch the application."""

    warning = Signal(int)   # Seconds left
    resumed = Signal()      # The user is back after a warning
    expired = Signal()

    def __init__(self, app, timeout, is_busy, parent=None):
        super().__init__(parent)
        self._timeout = timeout
        self._is_busy = is_busy
        self._last = None       # None if there is no session
        self._warned = False
        self._cursor = None
        self._timer = QTimer(self, interval=250)
        self._timer.timeout.connect(self._check)
        self._timer.start()
        app.installEventFilter(self)

    @property
    def active(self):
        """Whether there is a session."""
        return self._last is not None

    def start(self):
        self._last = _now()
        self._warned = False

    def stop(self):
        self._last = None

    def _check(self):
        """Returns False if the time is over."""
        if self._last is None:
            return True
        if self._is_busy():     # Only the time waiting for the user counts
            self._last = _now()
            return True
        left = self._timeout - (_now() - self._last)
        if left <= 0:
            self.stop()
            self.expired.emit()
            return False
        if left <= WARNING_SECONDS:
            self._warned = True
            self.warning.emit(math.ceil(left))
        return True

    def eventFilter(self, watched, event):
        if self._last is None or event.type() not in ACTIVITY:
            return False
        if event.type() == QEvent.Type.MouseMove:
            # A window that opens under the pointer also causes this event
            cursor = QCursor.pos()
            if cursor == self._cursor:
                return False
            self._cursor = cursor
        # When the computer wakes up, a key can arrive before the timer. It
        # must not reopen a session that is over.
        if not self._check():
            return True
        self._last = _now()
        if self._warned:
            self._warned = False
            self.resumed.emit()
        return False
