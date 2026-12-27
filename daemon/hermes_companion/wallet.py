"""Credentials in KWallet. Without a wallet available they stay in memory only, never on disk."""

from __future__ import annotations

import json
import logging
import threading
from typing import Any

from .i18n import _

log = logging.getLogger(__name__)
_APP = "Hermes Companion"
_FOLDER = "Hermes Companion"


class MemoryWallet:
    """Fallback for when KWallet is disabled. Also used in the tests."""

    persistent = False

    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}

    def load(self, key: str) -> dict[str, Any] | None:
        return self._data.get(key)

    def save(self, key: str, value: dict[str, Any]) -> bool:
        self._data[key] = dict(value)
        return True

    def delete(self, key: str) -> None:
        self._data.pop(key, None)


class KWallet:
    """Synchronous access to ``kwalletd6`` over D-Bus. Call it outside the event loop: opening the wallet may wait for
    the user to type its password."""

    #: Time for the user to unlock the wallet.
    OPEN_TIMEOUT = 180

    def __init__(self) -> None:
        self._memory = MemoryWallet()
        self._lock = threading.Lock()
        self.persistent = True

    def _iface(self):
        import dbus
        from dbus.mainloop import NULL_MAIN_LOOP

        # A connection of its own and without a loop: this class runs in worker threads.
        bus = dbus.SessionBus(private=True, mainloop=NULL_MAIN_LOOP)
        obj = bus.get_object("org.kde.kwalletd6", "/modules/kwalletd6", introspect=False)
        return bus, dbus.Interface(obj, "org.kde.KWallet")

    def _with_folder(self, action):
        with self._lock:
            bus, w = self._iface()
            try:
                if not w.isEnabled():
                    raise RuntimeError(_("KWallet is disabled"))
                # kwalletd ends the access when the connection closes, so the wallet is opened at each use. When it is
                # already unlocked this is immediate and asks nothing.
                handle = int(w.open(w.networkWallet(), 0, _APP, signature="sxs", timeout=self.OPEN_TIMEOUT))
                if handle < 0:
                    raise RuntimeError(_("The wallet was not opened"))
                if not w.hasFolder(handle, _FOLDER, _APP):
                    w.createFolder(handle, _FOLDER, _APP)
                return action(w, handle)
            finally:
                bus.close()

    def load(self, key: str) -> dict[str, Any] | None:
        try:
            raw = self._with_folder(lambda w, h: str(w.readPassword(h, _FOLDER, key, _APP)))
            self.persistent = True
        except Exception as exc:  # dbus.DBusException, RuntimeError
            log.warning("KWallet unavailable: %s", exc)
            self.persistent = False
            return self._memory.load(key)
        try:
            value = json.loads(raw) if raw else None
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def save(self, key: str, value: dict[str, Any]) -> bool:
        self._memory.save(key, value)
        try:
            self.persistent = self._with_folder(
                lambda w, h: int(w.writePassword(h, _FOLDER, key, json.dumps(value), _APP)) == 0)
        except Exception as exc:
            log.warning("KWallet unavailable: %s", exc)
            self.persistent = False
        return self.persistent

    def delete(self, key: str) -> None:
        self._memory.delete(key)
        try:
            self._with_folder(lambda w, h: w.removeEntry(h, _FOLDER, key, _APP))
        except Exception as exc:
            log.warning("KWallet unavailable: %s", exc)
