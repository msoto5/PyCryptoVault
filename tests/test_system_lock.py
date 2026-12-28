import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest
from PySide6.QtDBus import QDBusConnection

from gui.system_lock import SystemLock
from test_gui import app, wait  # noqa: F401

needs_dbus = pytest.mark.skipif(not shutil.which("dbus-daemon"),
                                reason="dbus-daemon is not installed")


class FakeLogind:
    def __init__(self, address):
        self.process = subprocess.Popen(
            [sys.executable, Path(__file__).parent / "fake_logind.py", address],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            self.lines.put(line.strip())

    def expect(self, text):
        assert self.lines.get(timeout=20) == text

    def order(self, text):
        self.process.stdin.write(text + "\n")
        self.process.stdin.flush()


@pytest.fixture
def logind(app):  # noqa: F811
    """A private bus: the real one of the computer is never used."""
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        address = f"unix:path={folder}/bus"
        daemon = subprocess.Popen(
            ["dbus-daemon", "--session", "--nofork", "--print-address",
             f"--address={address}"], stdout=subprocess.PIPE, text=True)
        assert daemon.stdout.readline()
        logind = FakeLogind(address)
        logind.expect("ready")
        logind.bus = QDBusConnection.connectToBus(address, "test")
        yield logind
        QDBusConnection.disconnectFromBus("test")
        for process in (logind.process, daemon):
            process.terminate()
            process.wait()


@needs_dbus
def test_lock_and_sleep_are_noticed(logind):
    system = SystemLock(logind.bus)
    events = []
    system.locked.connect(lambda: events.append("locked"))
    system.sleeping.connect(lambda: events.append("sleeping"))
    for order in ("other", "unlock", "other-user", "sleep"):
        logind.order(order)
    wait(lambda: events)
    assert events == ["sleeping"]
    logind.order("lock")
    wait(lambda: len(events) == 2)
    assert events[1] == "locked"


@needs_dbus
def test_lock_is_noticed_even_if_the_system_does_not_answer(logind):
    system = SystemLock(logind.bus)
    events = []
    system.locked.connect(lambda: events.append("locked"))
    system.sleeping.connect(lambda: events.append("sleeping"))
    for order in ("silent", "other", "unlock", "sleep"):
        logind.order(order)
    wait(lambda: events)
    assert events == ["sleeping"]
    logind.order("lock")
    wait(lambda: len(events) == 2)
    assert events[1] == "locked"


@needs_dbus
def test_sleep_waits_until_it_is_allowed(logind):
    system = SystemLock(logind.bus)
    system.delay_sleep()
    logind.expect("delayed")
    system.delay_sleep()    # Only once
    assert logind.lines.empty()
    system.allow_sleep()
    logind.expect("released")


def test_without_logind_it_only_warns(app, caplog):  # noqa: F811
    system = SystemLock(QDBusConnection("not-connected"))
    system.delay_sleep()
    system.allow_sleep()
    assert "will not be closed" in caplog.text
