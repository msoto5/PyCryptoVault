import subprocess
import time

# Whether the desktop says that the screen is locked. busctl is part of systemd
LOCKED_COMMAND = ["busctl", "--system", "get-property", "org.freedesktop.login1",
                  "/org/freedesktop/login1/session/auto",
                  "org.freedesktop.login1.Session", "LockedHint"]

def now():
    """Clock in seconds that also counts the time suspended."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)

def suspended_seconds():
    """Time suspended since the computer was started."""
    return now() - time.clock_gettime(time.CLOCK_MONOTONIC)

def is_screen_locked():
    """Returns False also if it cannot be known, for example without systemd."""
    try:
        result = subprocess.run(LOCKED_COMMAND, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=1)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.stdout.strip() == b"b true"

class SessionWatch:
    """Notices if the user has left the computer since the session started."""

    def __init__(self):
        self._suspended = suspended_seconds()
        self._locked = False

    def start(self):
        self._suspended = suspended_seconds()
        # It may be used from another computer while this one is locked
        self._locked = is_screen_locked()

    def was_suspended(self):
        return suspended_seconds() - self._suspended > 1

    def was_locked(self):
        before, self._locked = self._locked, is_screen_locked()
        return self._locked and not before
