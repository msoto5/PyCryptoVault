import fcntl
import os
import time
from contextlib import contextmanager

LOCK_TIMEOUT = 5        # Seconds. Operations with files take milliseconds

class VaultBusyError(Exception):
    """Raised when another session does not release the data in time."""

    def __init__(self):
        super().__init__("Another PyCryptoVault session is using the data. "
                         "Nothing has been changed. Try again.")

@contextmanager
def data_lock(data_dir):
    """Gives access to the local data to only one session at a time.

    It must never be held while waiting for the user or the network, and it
    cannot be nested. The system releases it if the program ends.

    Raises:
        VaultBusyError: If the data is still in use after LOCK_TIMEOUT.
    """
    # Outside of the data folder, which is replaced when restoring a backup
    parent = os.path.dirname(os.path.expanduser(data_dir))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(parent, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        end = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise VaultBusyError() from None
                time.sleep(0.02)
        yield
    finally:
        os.close(fd)    # Also releases the lock
