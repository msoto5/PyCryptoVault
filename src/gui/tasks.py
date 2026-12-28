from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Qt, Signal

class TaskRunner(QObject):
    """Runs operations one by one in another thread, so the window never
    freezes. The answers are received in the thread of the window."""

    busy_changed = Signal(bool)
    idle = Signal()     # After the answer of the last blocking operation
    _finished = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._blocking = 0
        self._generation = 0
        self._finished.connect(self._finish, Qt.ConnectionType.QueuedConnection)

    @property
    def busy(self):
        return self._blocking > 0

    def run(self, function, on_success, on_error, blocking=True):
        """
        Args:
            on_success: Function that receives the result.
            on_error: Function that receives the exception.
            blocking: Whether the window is disabled until it ends. All the
                operations that change something must be blocking.
        """
        if blocking:
            self._blocking += 1
            if self._blocking == 1:
                self.busy_changed.emit(True)
        generation = self._generation

        def work():
            try:
                answer = on_success, function()
            except Exception as e:
                answer = on_error, e
            self._finished.emit((generation, blocking, *answer))

        self._executor.submit(work)

    def _finish(self, task):
        generation, blocking, callback, result = task
        if blocking:
            self._blocking -= 1
            if self._blocking == 0:
                self.busy_changed.emit(False)
        try:
            if generation == self._generation:
                callback(result)
        finally:    # What was waiting, such as a lock, is always done
            if blocking and self._blocking == 0:
                self.idle.emit()

    def forget_answers(self):
        """Ignores the answers of what is still running, for another session."""
        self._generation += 1

    def stop(self):
        """Waits for the current operation."""
        self.forget_answers()
        self._executor.shutdown(wait=True)
