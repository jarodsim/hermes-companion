"""Global shortcut, registered directly in KGlobalAccel: it appears in System Settings > Shortcuts, where the user can
change it, and works on Wayland and X11."""

from __future__ import annotations

import logging
from typing import Callable

import dbus

from . import APP_ID
from .i18n import _

log = logging.getLogger(__name__)

SERVICE, PATH, IFACE = "org.kde.kglobalaccel", "/kglobalaccel", "org.kde.KGlobalAccel"
COMPONENT_IFACE = "org.kde.kglobalaccel.Component"
ACTION = "toggle-privacy"
ACTION_ID = (APP_ID, ACTION, "Hermes Companion", _("Toggle privacy mode"))
#: Bits of ``setShortcut`` (kglobalacceld.h).
SET_PRESENT, IS_DEFAULT = 2, 8

SHIFT, CTRL, ALT, META = 0x02000000, 0x04000000, 0x08000000, 0x10000000
KEYS = {0x01000000: "Esc", 0x01000001: "Tab", 0x01000004: "Return", 0x01000006: "Ins", 0x01000007: "Del",
        0x01000008: "Pause", 0x01000009: "Print", 0x01000010: "Home", 0x01000011: "End", 0x01000012: "←",
        0x01000013: "↑", 0x01000014: "→", 0x01000015: "↓", 0x01000016: "PgUp", 0x01000017: "PgDown", 0x20: "Space"}
DEFAULT = META | SHIFT | ord("H")


def key_text(key: int) -> str:
    """Name of a Qt key combination; "" when there is none."""
    if not key:
        return ""
    code = key & 0x01FFFFFF
    if 0x01000030 <= code <= 0x01000052:
        name = f"F{code - 0x0100002F}"
    else:
        name = KEYS.get(code) or (chr(code) if 0x20 < code < 0x01000000 else f"0x{code:x}")
    return "+".join([text for bit, text in ((META, "Meta"), (CTRL, "Ctrl"), (ALT, "Alt"), (SHIFT, "Shift")) if key & bit] + [name])


class GlobalShortcut:
    """``changed`` receives the combination in use: "" if there is none, also when another program already uses it."""

    def __init__(self, bus: dbus.SessionBus, pressed: Callable[[], None], changed: Callable[[str], None]):
        self._bus, self._pressed, self._changed = bus, pressed, changed
        self._id = dbus.Array(ACTION_ID, signature="s")
        bus.add_signal_receiver(self._on_pressed, "globalShortcutPressed", COMPONENT_IFACE, SERVICE)
        bus.add_signal_receiver(self._on_edited, "yourShortcutsChanged", IFACE, SERVICE, PATH)

    def _call(self, method: str, *args, reply: Callable = lambda *_: None) -> None:
        def failed(exc) -> None:
            log.warning("Global shortcut unavailable: %s", exc)
            self._changed("")
        try:
            obj = self._bus.get_object(SERVICE, PATH, introspect=False)
            obj.get_dbus_method(method, IFACE)(*args, reply_handler=reply, error_handler=failed)
        except dbus.DBusException as exc:
            failed(exc)

    def register(self) -> None:
        keys = dbus.Array([DEFAULT], signature="i")
        self._call("doRegister", self._id)
        self._call("setShortcut", self._id, keys, dbus.UInt32(IS_DEFAULT))
        # Without ``NoAutoloading``: the combination chosen by the user prevails over the default one.
        self._call("setShortcut", self._id, keys, dbus.UInt32(SET_PRESENT), reply=self._report)

    def release(self) -> None:
        """Without the service nobody would handle the key. The user's choice remains stored."""
        try:
            obj = self._bus.get_object(SERVICE, PATH, introspect=False)
            obj.get_dbus_method("setInactive", IFACE)(self._id, timeout=1)
        except dbus.DBusException as exc:
            log.info("Global shortcut: %s", exc)

    def _report(self, keys) -> None:
        self._changed(next((key_text(int(k)) for k in keys if int(k)), ""))

    def _on_pressed(self, component, action, _timestamp) -> None:
        if component == APP_ID and action == ACTION:
            self._pressed()

    def _on_edited(self, action_id, _keys) -> None:
        if list(action_id[:2]) == [APP_ID, ACTION]:
            self._call("shortcut", self._id, reply=self._report)
