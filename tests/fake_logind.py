"""Imitates systemd-logind in a private bus. Used by test_system_lock.py.

It reads orders from the input: 'lock', 'unlock', 'other' (a change in another
property), 'other-user' (somebody else locks their session), 'silent' (it stops
answering about the lock) and 'sleep'. It writes 'delayed' and 'released'.
"""
import os
import sys
import threading

from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtDBus import (QDBusConnection, QDBusMessage, QDBusUnixFileDescriptor,
                            QDBusVariant, QDBusVirtualObject)

SESSION = "org.freedesktop.login1.Session"
locked = False
silent = False


def say(text):
    print(text, flush=True)


def wait_for_release(fd):
    os.read(fd, 1)      # It ends when nobody has the other side
    say("released")


class Logind(QDBusVirtualObject):
    def introspect(self, path):
        return ""

    def handleMessage(self, message, connection):
        if message.member() == "Inhibit":
            assert message.arguments()[0] == "sleep" and message.arguments()[3] == "delay"
            read, write = os.pipe()
            connection.send(message.createReply(QDBusUnixFileDescriptor(write)))
            os.close(write)
            threading.Thread(target=wait_for_release, args=[read], daemon=True).start()
            say("delayed")
        elif message.member() == "Get":
            assert message.arguments() == [SESSION, "LockedHint"]
            if silent:
                return True
            connection.send(message.createReply(QDBusVariant(locked)))
        else:
            return False
        return True


class Orders(QObject):
    received = Signal(str)


def obey(order):
    global locked, silent
    if order == "silent":
        silent = True
        return
    if order == "sleep":
        signal = QDBusMessage.createSignal(
            "/org/freedesktop/login1", "org.freedesktop.login1.Manager", "PrepareForSleep")
        signal.setArguments([True])
    else:
        locked = order == "lock" or (order == "other" and locked)
        signal = QDBusMessage.createSignal(
            "/org/freedesktop/login1/session/_32",
            "org.freedesktop.DBus.Properties", "PropertiesChanged")
        changed = {"LockedHint": order != "unlock"} if "other" != order else {"Other": 1}
        signal.setArguments([SESSION, changed, []])
    bus.send(signal)


app = QCoreApplication([])
bus = QDBusConnection.connectToBus(sys.argv[1], "logind")
logind = Logind()
assert bus.registerVirtualObject("/org/freedesktop/login1", logind,
                                 QDBusConnection.VirtualObjectRegisterOption.SubPath)
assert bus.registerService("org.freedesktop.login1")
orders = Orders()
orders.received.connect(obey)


def read_orders():
    for line in sys.stdin:
        orders.received.emit(line.strip())
    os._exit(0)


threading.Thread(target=read_orders, daemon=True).start()
say("ready")
app.exec()
