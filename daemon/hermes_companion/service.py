"""D-Bus service: GLib runs in the main thread and asyncio, with all the networking, in another."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from typing import Any, Callable, Coroutine

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

from . import APP_ID
from .capture import CaptureWatcher
from .chat import ChatError
from .config import cache_path, config_path, load_config, write_json
from .engine import Engine
from .i18n import _
from .runner import Runner, question
from .shortcut import GlobalShortcut
from .wallet import KWallet

log = logging.getLogger(__name__)

BUS_NAME = f"{APP_ID}.Daemon"
OBJECT_PATH = "/io/github/jarodsim/hermescompanion/Daemon"
IFACE = f"{APP_ID}.Daemon1"
RUNNER_PATH, RUNNER_IFACE = "/io/github/jarodsim/hermescompanion/Runner", "org.kde.krunner1"
#: Order of the categories in KRunner (``QueryMatch::CategoryRelevance``): whoever typed the prefix wants Hermes.
HIGHEST = 100
#: While KRunner is open the service does not exit, so that Enter still finds the text of the item. The limit covers a
#: KRunner that died without telling.
RUNNER_HOLD = 600
#: Without any widget loaded the service exits; D-Bus activates it again when one appears.
IDLE_EXIT_SECONDS = 120
NOTIFICATIONS = "org.freedesktop.Notifications"
#: Detailed notifications whose number is kept, so that they can be withdrawn from the screen and from the history.
KEEP_NOTIFICATIONS = 100


class Daemon(dbus.service.Object):
    def __init__(self, bus: dbus.SessionBus, quit_: Callable[[], None]):
        # ``do_not_queue``: a second copy fails right away instead of competing for the name.
        self._name = dbus.service.BusName(BUS_NAME, bus, do_not_queue=True)
        super().__init__(self._name, OBJECT_PATH)
        self._bus, self._quit = bus, quit_
        self._clients: dict[tuple[str, str], bool] = {}
        self._shown: dict[int, tuple[str, str]] = {}  # notification: privacy group of the content and conversation
        self._runner_open = 0.0
        self._hidden: tuple[str, ...] = ()
        self._idle = GLib.timeout_add_seconds(IDLE_EXIT_SECONDS, self._idle_exit)
        self._loop = asyncio.new_event_loop()
        self._engine: Engine | None = None
        self.runner: Runner | None = None
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run_loop, args=(ready,), name="asyncio", daemon=True)
        self._thread.start()
        ready.wait()
        bus.add_signal_receiver(self._owner_changed, "NameOwnerChanged", "org.freedesktop.DBus",
                                "org.freedesktop.DBus", "/org/freedesktop/DBus")
        bus.add_signal_receiver(self._notification_clicked, "ActionInvoked", NOTIFICATIONS, NOTIFICATIONS)
        self._krunner = KRunner(self, self._name)
        self._shortcut = GlobalShortcut(bus, self._toggle_privacy, self._shortcut_changed)
        self._shortcut.register()

    def _run_loop(self, ready: threading.Event) -> None:
        asyncio.set_event_loop(self._loop)
        self._engine = Engine(
            load_config(), KWallet(), send_notification=self._notify, emit=self._emit, cache_file=cache_path(),
            save_config=lambda c: write_json(config_path(), {k: getattr(c, k) for k in c.__dataclass_fields__}),
            withdraw=self._withdraw, show_chat=self._show_chat, capture=CaptureWatcher)
        self.runner = Runner(self._engine)
        self._loop.create_task(self._engine.start())
        self._loop.call_soon(ready.set)
        self._loop.run_forever()

    def shutdown(self) -> None:
        assert self._engine
        self._shortcut.release()
        try:
            asyncio.run_coroutine_threadsafe(self._engine.stop(), self._loop).result(5)
        except Exception:
            log.warning("Incomplete shutdown", exc_info=True)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(2)

    # ── bridge between the threads ────────────────────────────────────────────────────────

    def _emit(self, section: str, value: Any) -> None:
        text = json.dumps(value, ensure_ascii=False)
        GLib.idle_add(lambda: self.Changed(section, text) and False)

    def _run(self, coro: Coroutine[Any, Any, Any], ok: Callable[[str], None]) -> None:
        """Always answers with JSON: ``{"ok": true, "value": …}`` or ``{"ok": false, "error": …}``."""
        def done(fut) -> None:
            try:
                reply = {"ok": True, "value": fut.result()}
            except (ChatError, ValueError) as exc:
                reply = {"ok": False, "error": str(exc)}
            except Exception as exc:
                log.exception("D-Bus call failed")
                reply = {"ok": False, "error": _("Internal error: {kind}").format(kind=type(exc).__name__)}
            GLib.idle_add(lambda: ok(json.dumps(reply, ensure_ascii=False)) and False)

        asyncio.run_coroutine_threadsafe(coro, self._loop).add_done_callback(done)

    async def _now(self, fn: Callable[[], Any]) -> Any:
        return fn()

    def _toggle_privacy(self) -> None:
        self._run(self._engine.set_privacy(), lambda _reply: None)

    def _shortcut_changed(self, text: str) -> None:
        self._loop.call_soon_threadsafe(self._engine.set_shortcut, text)

    def _withdraw(self, hidden: tuple[str, ...]) -> None:
        """Withdraws the notifications already shown whose content became hidden. Plasma also removes them from the
        history."""
        def run() -> bool:
            self._hidden = hidden
            for number in [n for n, (about, _) in self._shown.items() if about in hidden]:
                self._close_notification(number)
            return False
        GLib.idle_add(run)

    def _close_notification(self, number: int) -> None:
        self._shown.pop(number, None)
        try:
            obj = self._bus.get_object(NOTIFICATIONS, "/org/freedesktop/Notifications", introspect=False)
            dbus.Interface(obj, NOTIFICATIONS).CloseNotification(
                dbus.UInt32(number), signature="u", reply_handler=lambda: None,
                error_handler=lambda exc: log.info("Notification not withdrawn: %s", exc))
        except dbus.DBusException as exc:
            log.info("Notification not withdrawn: %s", exc)

    def _notified(self, number: int, about: str, ref: str) -> None:
        if not about:
            return
        self._shown[number] = (about, ref)
        if about in self._hidden:  # the mode was turned on while the notification was on its way
            self._close_notification(number)
        while len(self._shown) > KEEP_NOTIFICATIONS:
            self._shown.pop(next(iter(self._shown)))

    def _notification_clicked(self, number, _action) -> None:
        _, ref = self._shown.get(int(number), ("", ""))
        if ref:
            self._run(self._engine.present(ref), lambda _reply: None)

    def _show_chat(self) -> None:
        def show() -> bool:
            if self._clients:
                self.ShowChat()
            else:
                self._notify(_("Conversation ready in Hermes Companion"), _("Add the widget to the panel or to the desktop to see it."),
                             "dialog-messages", False, "")
            return False
        GLib.idle_add(show)

    def _notify(self, title: str, text: str, icon: str, urgent: bool, about: str, ref: str = "") -> None:
        def send() -> bool:
            # Without a widget there is nowhere to show the conversation. "default" is the click on the notification
            # itself.
            actions = ["default", _("Open conversation"), "open", _("Open conversation")] if ref and self._clients else []
            try:
                obj = self._bus.get_object(NOTIFICATIONS, "/org/freedesktop/Notifications", introspect=False)
                # The body accepts markup and the text comes from the server: it must be escaped.
                dbus.Interface(obj, NOTIFICATIONS).Notify(
                    "Hermes Companion", dbus.UInt32(0), icon, title, GLib.markup_escape_text(text),
                    dbus.Array(actions, signature="s"),
                    dbus.Dictionary({"urgency": dbus.Byte(2 if urgent else 1)}, signature="sv"), -1,
                    signature="susssasa{sv}i", reply_handler=lambda number: self._notified(int(number), about, ref),
                    error_handler=lambda exc: log.warning("Notification not sent: %s", exc))
            except dbus.DBusException as exc:
                log.warning("Notification not sent: %s", exc)
            return False
        GLib.idle_add(send)

    # ── widget instances ──────────────────────────────────────────────────────────────────

    def _owner_changed(self, name: str, old: str, new: str) -> None:
        if name == NOTIFICATIONS:
            self._shown.clear()  # the numbers start over: an old one may belong to another program
        elif name == "org.kde.kglobalaccel" and new:
            self._shortcut.register()
        if not new:
            gone = [k for k in self._clients if k[0] == old or k[0] == name]
            for key in gone:
                del self._clients[key]
            if gone:
                self._clients_changed()

    def _clients_changed(self) -> None:
        visible = any(self._clients.values())
        assert self._engine
        self._loop.call_soon_threadsafe(self._engine.set_visible, visible)
        self._restart_idle()

    def _restart_idle(self) -> None:
        if self._idle:
            GLib.source_remove(self._idle)
            self._idle = 0
        if not self._clients:
            self._idle = GLib.timeout_add_seconds(IDLE_EXIT_SECONDS, self._idle_exit)

    def _idle_exit(self) -> bool:
        if self._runner_open and time.monotonic() - self._runner_open < RUNNER_HOLD:
            return True
        self._idle = 0

        def decided(reply: str) -> None:
            if self._clients or self._idle:
                return  # a widget or KRunner appeared while this was being decided
            if json.loads(reply).get("value") is False:
                self._restart_idle()  # a KRunner question is still waiting for a reply
                return
            log.info("No active widget; exiting")
            self._quit()
        assert self._engine
        self._run(self._now(self._engine.may_exit), decided)
        return False

    def runner_used(self, is_open: bool) -> None:
        self._runner_open = time.monotonic() if is_open else 0.0
        self._restart_idle()

    # ── public interface ──────────────────────────────────────────────────────────────────

    @dbus.service.signal(IFACE, signature="ss")
    def Changed(self, section, value):
        pass

    @dbus.service.signal(IFACE)
    def ShowChat(self):
        """The current chat must come into view: the user chose it in KRunner or in a notification."""

    @dbus.service.method(IFACE, "s", "s", async_callbacks=("ok", "err"))
    def Search(self, query, ok, err):
        """Sessions that contain the text; ``null`` if another search was requested in the meantime."""
        self._run(self._engine.search(str(query)), ok)

    @dbus.service.method(IFACE, "sb", "s", sender_keyword="sender", async_callbacks=("ok", "err"))
    def Attach(self, instance, visible, sender=None, ok=None, err=None):
        """Registers the instance (or updates its visibility) and returns the full state."""
        self._clients[(str(sender), str(instance))] = bool(visible)
        self._clients_changed()
        self._run(self._now(self._engine.view), ok)

    @dbus.service.method(IFACE, "s", "", sender_keyword="sender")
    def Detach(self, instance, sender=None):
        if self._clients.pop((str(sender), str(instance)), None) is not None:
            self._clients_changed()

    @dbus.service.method(IFACE, "", "s", async_callbacks=("ok", "err"))
    def Refresh(self, ok, err):
        self._run(self._now(self._engine.refresh), ok)

    @dbus.service.method(IFACE, "s", "s", async_callbacks=("ok", "err"))
    def Configure(self, changes, ok, err):
        async def run():
            data = json.loads(str(changes))
            if not isinstance(data, dict):
                raise ValueError(_("Invalid configuration"))
            await self._engine.configure(data)
        self._run(run(), ok)

    @dbus.service.method(IFACE, "", "s", async_callbacks=("ok", "err"))
    def TogglePrivacy(self, ok, err):
        self._run(self._engine.set_privacy(), ok)

    @dbus.service.method(IFACE, "", "s", async_callbacks=("ok", "err"))
    def ShowDuringCapture(self, ok, err):
        """Shows everything again until the next capture. It does not turn the manual mode off."""
        self._run(self._now(self._engine.show_during_capture), ok)

    @dbus.service.method(IFACE, "", "s", async_callbacks=("ok", "err"))
    def SignIn(self, ok, err):
        self._run(self._engine.sign_in(), ok)

    @dbus.service.method(IFACE, "", "s", async_callbacks=("ok", "err"))
    def SignOut(self, ok, err):
        self._run(self._engine.sign_out(), ok)

    @dbus.service.method(IFACE, "s", "s", async_callbacks=("ok", "err"))
    def Send(self, text, ok, err):
        """Sends the message and the attachments of the draft. With attachments, the result arrives later, in
        ``draft``."""
        self._run(self._engine.send(str(text)), ok)

    @dbus.service.method(IFACE, "s", "s", async_callbacks=("ok", "err"))
    def AddFiles(self, urls, ok, err):
        """A JSON list of ``file://`` addresses. The content does not go through D-Bus."""
        async def run():
            data = json.loads(str(urls))
            if not isinstance(data, list):
                raise ValueError(_("Invalid file list"))
            await self._engine.add_files([str(u) for u in data])
        self._run(run(), ok)

    @dbus.service.method(IFACE, "ay", "s", async_callbacks=("ok", "err"), byte_arrays=True)
    def AddImage(self, data, ok, err):
        """A copied image, which does not exist as a file."""
        self._run(self._engine.add_image(data), ok)

    @dbus.service.method(IFACE, "sb", "s", async_callbacks=("ok", "err"))
    def AddText(self, text, secret, ok, err):
        """Copied text, as context. ``secret``: a password manager marked it as confidential."""
        self._run(self._engine.add_text(str(text), bool(secret)), ok)

    @dbus.service.method(IFACE, "s", "s", async_callbacks=("ok", "err"))
    def RemoveAttachment(self, item_id, ok, err):
        self._run(self._now(lambda: self._engine.remove_attachment(str(item_id))), ok)

    @dbus.service.method(IFACE, "", "s", async_callbacks=("ok", "err"))
    def CancelSend(self, ok, err):
        self._run(self._engine.cancel_send(), ok)

    @dbus.service.method(IFACE, "", "s", async_callbacks=("ok", "err"))
    def Interrupt(self, ok, err):
        self._run(self._engine.chat.interrupt(), ok)

    @dbus.service.method(IFACE, "ss", "s", async_callbacks=("ok", "err"))
    def Answer(self, prompt_id, value, ok, err):
        self._run(self._engine.answer(str(prompt_id), str(value)), ok)

    @dbus.service.method(IFACE, "", "s", async_callbacks=("ok", "err"))
    def NewChat(self, ok, err):
        self._run(self._engine.new_chat(), ok)

    @dbus.service.method(IFACE, "s", "s", async_callbacks=("ok", "err"))
    def OpenSession(self, session_id, ok, err):
        self._run(self._engine.open_session(str(session_id)), ok)

    @dbus.service.method(IFACE, "", "s", async_callbacks=("ok", "err"))
    def Models(self, ok, err):
        """The available models, by provider. Queries the server: call it only when the user opens the picker."""
        self._run(self._engine.models(), ok)

    @dbus.service.method(IFACE, "ss", "s", async_callbacks=("ok", "err"))
    def SetModel(self, provider, model, ok, err):
        """Changes the model in the current chat only. Returns ``status``: ``done``, ``deferred`` or ``confirm``."""
        self._run(self._engine.set_model(str(provider), str(model)), ok)

    @dbus.service.method(IFACE, "s", "s", async_callbacks=("ok", "err"))
    def ConfirmModel(self, code, ok, err):
        """Only after the user clicks in the notice that came with the ``code``."""
        self._run(self._engine.confirm_model(str(code)), ok)

    @dbus.service.method(IFACE, "s", "s", async_callbacks=("ok", "err"))
    def JobRuns(self, job_id, ok, err):
        self._run(self._engine.job_runs(str(job_id)), ok)


class KRunner(dbus.service.Object):
    """The interface that KRunner calls, described in ``/usr/share/dbus-1/interfaces/kf6_org.kde.krunner1.xml``."""

    def __init__(self, daemon: Daemon, name: dbus.service.BusName):
        super().__init__(name, RUNNER_PATH)
        self._daemon = daemon

    @dbus.service.method(RUNNER_IFACE, "s", "a(sssida{sv})", async_callbacks=("ok", "err"))
    def Match(self, query, ok, err):
        if not question(str(query)):  # called at every key press: without the prefix, answers right away
            ok(dbus.Array([], signature="(sssida{sv})"))
            return
        self._daemon.runner_used(True)

        def done(fut) -> None:
            try:
                items = fut.result()
            except Exception:
                log.exception("Failed to answer KRunner")
                items = []
            GLib.idle_add(lambda: ok(dbus.Array([self._struct(i) for i in items], signature="(sssida{sv})")) and False)
        asyncio.run_coroutine_threadsafe(self._daemon.runner.match(str(query)), self._daemon._loop).add_done_callback(done)

    @staticmethod
    def _struct(item: dict[str, Any]) -> dbus.Struct:
        return dbus.Struct((item["id"], item["text"], item["icon"], dbus.Int32(HIGHEST), float(item["relevance"]), dbus.Dictionary({
            "subtext": item["sub"], "category": "Hermes", "actions": dbus.Array([], signature="s")}, signature="sv")))

    @dbus.service.method(RUNNER_IFACE, "ss", "")
    def Run(self, match_id, _action_id):
        """Called only when the user chooses an item."""
        self._daemon.runner_used(False)
        self._daemon._run(self._daemon.runner.run(str(match_id)), lambda _reply: None)

    @dbus.service.method(RUNNER_IFACE, "", "")
    def Teardown(self):
        self._daemon.runner_used(False)

    @dbus.service.method(RUNNER_IFACE, "", "a(sss)")
    def Actions(self):
        return dbus.Array([], signature="(sss)")

    @dbus.service.method(RUNNER_IFACE, "", "a{sv}")
    def Config(self):
        return dbus.Dictionary({}, signature="sv")

    @dbus.service.method(RUNNER_IFACE, "s", "")
    def SetActivationToken(self, _token):
        """KRunner sends it before ``Run``. The window is opened by plasmashell, which does not need it."""


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("websockets").setLevel(logging.WARNING)
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    main_loop = GLib.MainLoop()
    try:
        daemon = Daemon(dbus.SessionBus(), main_loop.quit)
    except dbus.exceptions.NameExistsException:
        log.error("The service is already running")
        return 1
    import signal
    for sig in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, main_loop.quit)
    main_loop.run()
    daemon.shutdown()
    return 0
