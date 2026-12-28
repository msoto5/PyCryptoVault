"""Copies secrets to the clipboard for a few seconds.

This file is also run as a separate process, which owns the clipboard and
clears it on time even if PyCryptoVault is closed.
"""
import os
import resource
import select
import shutil
import signal
import subprocess
import sys
import time
from contextlib import suppress

MAX_SECONDS = 10        # A secret is never in the clipboard for longer
CLEAR_MARGIN = 1        # Clearing starts before, so that it ends on time
READY = b"ready"

# The text goes through a pipe: arguments are visible to other users. wl-copy
# is not used because it writes the text to a temporary file.
XCLIP = ["xclip", "-quiet", "-selection", "clipboard"]

class ClipboardError(Exception):
    """Raised when the clipboard cannot be used."""

class Clipboard:
    """Copies text to the clipboard, only for MAX_SECONDS."""

    def __init__(self):
        if "WSL_DISTRO_NAME" in os.environ:
            # The clipboard of Windows keeps its own copy and a history
            raise ClipboardError("The clipboard is not supported on WSL.")
        if not os.environ.get("DISPLAY"):
            raise ClipboardError("The clipboard needs a graphical session.")
        if not shutil.which("xclip"):
            raise ClipboardError("The clipboard needs 'xclip' to be installed.")

    def copy(self, text):
        """Copies the text and returns when it is in the clipboard.

        Raises:
            ClipboardError: If the text could not be copied.
        """
        # In its own session, it is not stopped by Ctrl+C or a closed terminal.
        # An AppImage is mounted while some process has a descriptor open that
        # it gives to the program. Without it, closing PyCryptoVault would leave
        # this process without files, not even xclip. Python does not share any
        # other descriptor, because it opens them as not inheritable.
        process = subprocess.Popen(
            [sys.executable, "-I", os.path.abspath(__file__), str(MAX_SECONDS)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, start_new_session=True,
            close_fds="APPIMAGE" not in os.environ)
        with process.stdout:
            with suppress(BrokenPipeError), process.stdin:
                process.stdin.write(text.encode())
            answered = select.select([process.stdout], [], [], MAX_SECONDS)[0]
            if not answered or os.read(process.stdout.fileno(), 100) != READY:
                process.terminate()
                raise ClipboardError("The secret could not be copied.")

### CLIPBOARD PROCESS
def _own(data, seconds):
    """Offers the data in the clipboard until something else is copied."""
    # If this process is killed, timeout still stops xclip
    process = subprocess.Popen(["timeout", str(seconds), *XCLIP, "-in"],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    with suppress(BrokenPipeError), process.stdin:
        process.stdin.write(data)
    return process

def _read():
    """Returns the text in the clipboard, or None if it cannot be read."""
    with suppress(subprocess.TimeoutExpired):
        result = subprocess.run([*XCLIP, "-out"], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=0.3)
        if result.returncode == 0:
            return result.stdout
    return None

def _now():
    return time.clock_gettime(time.CLOCK_BOOTTIME)  # It counts suspended time

def _hold(data, seconds):
    """Keeps the data in the clipboard and clears it before the time is over,
    or at once if this process is asked to end."""
    end = _now() + seconds - CLEAR_MARGIN
    stopped = []
    signal.signal(signal.SIGTERM, lambda *_: stopped.append(True))

    def is_over():
        return stopped or _now() >= end

    owner = _own(data, seconds)
    copied = False
    while not copied and not is_over():
        if _read() == data:
            copied = True
        elif owner.poll() is not None:
            return 1
        else:
            time.sleep(0.05)
    if copied:
        with suppress(BrokenPipeError):     # PyCryptoVault may have ended
            os.write(sys.stdout.fileno(), READY)

    while not is_over():
        time.sleep(0.1)

    # A clipboard manager may have taken the text, so it is not enough to stop
    # offering it. Anything else copied meanwhile is not touched.
    if owner.poll() is None or _read() == data:
        empty = _own(b"", CLEAR_MARGIN)
        with suppress(subprocess.TimeoutExpired):
            owner.wait(CLEAR_MARGIN / 2)
        empty.wait()
    if owner.poll() is None:
        owner.terminate()
        owner.wait()
    return 0 if copied else 1

if __name__ == "__main__":
    # See protect_memory in session.py, which this process cannot import
    maximum = resource.getrlimit(resource.RLIMIT_CORE)[1]
    limit = 0 if maximum == 0 else 1
    resource.setrlimit(resource.RLIMIT_CORE, (limit, limit))
    sys.exit(_hold(sys.stdin.buffer.read(), float(sys.argv[1])))
