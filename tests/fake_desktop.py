"""Fake KWallet, notification server and KGlobalAccel for an isolated D-Bus bus."""

import sys

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

W = "org.kde.KWallet"


class Wallet(dbus.service.Object):
    """Like kwalletd6: each connection must open the wallet before using it."""

    def __init__(self, bus):
        super().__init__(dbus.service.BusName("org.kde.kwalletd6", bus), "/modules/kwalletd6")
        self.data, self.folders, self.open_by = {}, set(), set()

    @dbus.service.method(W, "", "b")
    def isEnabled(self): return True

    @dbus.service.method(W, "", "s")
    def networkWallet(self): return "test"

    @dbus.service.method(W, "sxs", "i", sender_keyword="s")
    def open(self, wallet, wid, app, s=None):
        self.open_by.add(s)
        return 7

    def check(self, s, h):
        if s not in self.open_by or h != 7:
            raise dbus.DBusException("wallet closed for this connection")

    @dbus.service.method(W, "iss", "b", sender_keyword="s")
    def hasFolder(self, h, f, app, s=None):
        self.check(s, h)
        return f in self.folders

    @dbus.service.method(W, "iss", "b", sender_keyword="s")
    def createFolder(self, h, f, app, s=None):
        self.check(s, h)
        self.folders.add(f)
        return True

    @dbus.service.method(W, "isss", "s", sender_keyword="s")
    def readPassword(self, h, f, k, app, s=None):
        self.check(s, h)
        return self.data.get((f, k), "")

    @dbus.service.method(W, "issss", "i", sender_keyword="s")
    def writePassword(self, h, f, k, v, app, s=None):
        self.check(s, h)
        self.data[f, k] = v
        return 0

    @dbus.service.method(W, "isss", "i", sender_keyword="s")
    def removeEntry(self, h, f, k, app, s=None):
        self.check(s, h)
        return 0 if self.data.pop((f, k), None) else -3

    @dbus.service.method("test.Wallet", "", "as")
    def Dump(self): return dbus.Array(self.data.values(), signature="s")


class Notifications(dbus.service.Object):
    def __init__(self, bus):
        super().__init__(dbus.service.BusName("org.freedesktop.Notifications", bus), "/org/freedesktop/Notifications")
        self.sent, self.closed, self.actions = [], [], []

    @dbus.service.method("org.freedesktop.Notifications", "u", "")
    def CloseNotification(self, number): self.closed.append(self.sent[number - 1])

    @dbus.service.method("test.Notifications", "", "as")
    def Closed(self): return dbus.Array(self.closed, signature="s")

    @dbus.service.method("org.freedesktop.Notifications", "susssasa{sv}i", "u")
    def Notify(self, app, rid, icon, title, body, actions, hints, timeout):
        self.sent.append(f"{title}|{body}")
        self.actions = list(actions)
        return len(self.sent)

    @dbus.service.signal("org.freedesktop.Notifications", "us")
    def ActionInvoked(self, number, action): pass

    @dbus.service.method("test.Notifications", "", "as")
    def LastActions(self): return dbus.Array(self.actions, signature="s")

    @dbus.service.method("test.Notifications", "us", "")
    def Click(self, number, action): self.ActionInvoked(number, action)

    @dbus.service.method("test.Notifications", "", "as")
    def Dump(self): return dbus.Array(self.sent, signature="s")


class GlobalAccel(dbus.service.Object):
    """Like kglobalacceld: the user's stored choice is worth more than the requested combination."""
    I, C = "org.kde.KGlobalAccel", "org.kde.kglobalaccel.Component"

    def __init__(self, bus):
        super().__init__(dbus.service.BusName("org.kde.kglobalaccel", bus), "/kglobalaccel")
        self.keys, self.present, self.known = [], False, []

    @dbus.service.method(I, "as", "")
    def doRegister(self, action): self.known = list(action)

    @dbus.service.method(I, "asaiu", "ai")
    def setShortcut(self, action, keys, flags):
        if flags & 8:
            return keys
        self.present = True
        self.keys = self.keys or list(keys)
        return dbus.Array(self.keys, signature="i")

    @dbus.service.method(I, "as", "ai")
    def shortcut(self, action): return dbus.Array(self.keys, signature="i")

    @dbus.service.method(I, "as", "")
    def setInactive(self, action): self.present = False

    @dbus.service.signal(I, "asa(ai)")
    def yourShortcutsChanged(self, action, keys): pass

    @dbus.service.signal(C, "ssx")
    def globalShortcutPressed(self, component, action, when): pass

    @dbus.service.method("test.Accel", "", "b")
    def Present(self): return self.present

    @dbus.service.method("test.Accel", "s", "")
    def Press(self, action): self.globalShortcutPressed(self.known[0], action, 0)

    @dbus.service.method("test.Accel", "i", "")
    def Edit(self, key):
        self.keys = [key]
        self.yourShortcutsChanged(self.known, [([key],)])


if __name__ == "__main__":
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()
    keep = [Wallet(bus)] if "--no-wallet" not in sys.argv else []
    keep += [Notifications(bus), GlobalAccel(bus)]
    print("pronto", flush=True)
    GLib.MainLoop().run()
