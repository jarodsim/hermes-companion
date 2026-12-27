"""Keeps the state of Hermes: decides when to read each section, reacts to events and handles failures."""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from typing import Any, Awaitable, Callable

from . import __version__, attach
from .attach import AttachError, Draft, Item
from .auth import Auth, SignedOut
from .chat import GONE, Chat, ChatError
from .config import Config, read_json, write_json
from .delivery import Delivery
from .hermes import HermesApi, Provider, provider_name, scrub
from .i18n import _
from .net import BaseUrl, HttpError, NetError, UnsafeUrl
from .notify import Notifier
from .privacy import HIDDEN_TEXT, Privacy
from .ws import ConnectionLost, RpcError, Socket

log = logging.getLogger(__name__)

SECTIONS = ("connection", "status", "memory", "sessions", "tasks", "cron", "usage", "model", "activity", "chat", "draft", "config", "privacy")
CACHED = ("status", "memory", "sessions", "cron", "usage", "activity")

#: section: (interval with the widget open, interval with it closed, minimum gap between readings). ``None``: when
#: closed, it is only marked as pending and read on opening. ``status`` uses the user's setting.
SCHEDULE: dict[str, tuple[float, float | None, float]] = {
    "cron": (120, 600, 2),
    "sessions": (120, None, 5),
    "tasks": (30, None, 3),
    "usage": (600, None, 60),
    "memory": (1800, None, 60),
    "model": (1800, None, 60),
}
BACKOFF_BASE, BACKOFF_MAX = 5.0, 300.0
#: The notice that Hermes is down waits for both limits: a network hiccup or a resume from suspension do not count.
DOWN_AFTER_FAILURES, DOWN_AFTER_SECONDS = 3, 90
BAD_PLATFORM = frozenset({"fatal", "disconnected", "retrying"})
SEARCH_MIN, SEARCH_MAX = 2, 200
#: How long a KRunner question waits for the connection before giving up, without having sent anything.
ASK_WAIT = 30.0
#: KRunner questions answered at the same time, besides the chat of the widget.
MAX_BACKGROUND = 3
#: After this long without a connection, the service stops waiting for the reply and may exit.
GIVE_UP_AFTER = 900.0
#: Switching scenes in OBS closes and reopens the capture; the last frames also come out with some delay.
CAPTURE_HOLD = 3.0


def backoff(failures: int, rng: Callable[[], float] = random.random) -> float:
    """Exponential with jitter: between half and the whole of the computed value."""
    full = min(BACKOFF_MAX, BACKOFF_BASE * 2 ** max(0, min(failures, 12) - 1))
    return full * (0.5 + rng() / 2)


class Engine:
    def __init__(self, config: Config, wallet, *, send_notification: Callable[..., None],
                 emit: Callable[[str, Any], None], cache_file=None, save_config: Callable[[Config], None] | None = None,
                 withdraw: Callable[[tuple[str, ...]], None] = lambda hidden: None,
                 show_chat: Callable[[], None] = lambda: None,
                 capture: Callable[[Callable[[dict[str, Any]], None]], Any] | None = None):
        self.config, self._wallet, self._emit = config, wallet, emit
        self._send_notification, self._withdraw, self._show_chat = send_notification, withdraw, show_chat
        self.privacy = Privacy(config)
        self._capture = capture(self._capture_changed) if capture else None
        self._capture_hold: asyncio.TimerHandle | None = None
        self._last_hidden: dict[str, Any] = {}
        self._cache_file, self._save_config = cache_file, save_config
        cache = read_json(cache_file) if cache_file else {}
        self._same_server = cache.get("url") == config.url and bool(config.url)
        self.notifier = Notifier(self._notify, cache.get("seen") if self._same_server else None)
        self._cron_known = self._same_server and bool(cache.get("cron_known"))
        self.draft = Draft()
        self._sending: asyncio.Task | None = None
        self._delivery: Delivery | None = None
        self._draft_flush: asyncio.TimerHandle | None = None
        self.state: dict[str, Any] = self._blank()
        if self._same_server:
            self.state.update({k: v for k, v in (cache.get("sections") or {}).items() if k in CACHED})
            self.state["connection"]["last_ok"] = float(cache.get("last_ok") or 0)
        self.visible = False
        self._wake = asyncio.Event()
        self._wake_socket = asyncio.Event()
        self._retry_socket = asyncio.Event()
        self._moved = asyncio.Event()  # replaced at every connection change: wakes up whoever waits for it
        self._lost_at = time.monotonic()
        self._live: list[dict[str, Any]] = []
        self._fetched: dict[str, float] = {}
        self._dirty: set[str] = set()
        self._blocked: dict[str, float] = {}
        self._failures, self._down_since = 0, 0.0
        self._gateway_down = 0
        self._ws_failures = 0
        self._tasks: list[asyncio.Task] = []
        self._chat_flush: asyncio.TimerHandle | None = None
        self._cache_flush: asyncio.TimerHandle | None = None
        self.auth: Auth | None = None
        self.api: HermesApi | None = None
        self.socket: Socket | None = None
        self._chat_lock = asyncio.Lock()
        self.background: list[Chat] = []
        self._asking = 0
        self._loose: set[asyncio.Future[Any]] = set()
        self._search_lock = asyncio.Lock()
        self._search_turn: dict[str, int] = {}
        #: Sessions found by the search, in memory only: they tell whether the open conversation accepts messages.
        self._found: dict[str, dict[str, Any]] = {}
        #: What the model picker showed last. Only that can be chosen.
        self._offered: dict[str, Provider] = {}
        self._switching = False
        #: The change that Hermes only makes with a confirmation from the user: code, conversation, provider, model
        #: and server token.
        self._confirmation: tuple[str, str, Provider, str, str] | None = None
        self.chat = self._make_chat()
        self.state["chat"] = self.chat.view

    def _make_chat(self) -> Chat:
        chat = Chat(self._rpc, self._messages, lambda: self._chat_changed(chat),
                    lambda text, ok: self._chat_finished(chat, text, ok), lambda prompt: self._chat_asked(chat, prompt),
                    self._chat_returned)
        return chat

    def _blank(self) -> dict[str, Any]:
        return {
            "connection": {"state": "unconfigured" if not self.config.url else "connecting", "error": "", "live": False,
                           "user": "", "last_ok": 0.0, "retry_at": 0.0, "wallet": True, "login": "", "version": __version__},
            "status": {}, "memory": {}, "sessions": [], "tasks": [], "cron": [], "usage": {}, "model": {}, "activity": [],
            "chat": {}, "draft": self.draft.view(), "config": self._public_config(), "privacy": self.privacy.view(),
        }

    def _public_config(self) -> dict[str, Any]:
        return {k: getattr(self.config, k) for k in self.config.__dataclass_fields__}

    # ── privacy ───────────────────────────────────────────────────────────────────────────

    def view(self) -> dict[str, Any]:
        """The state as the interface may see it. ``state`` must not leave the service."""
        return {section: self.privacy.redact(section, value) for section, value in self.state.items()}

    def _publish(self, section: str) -> None:
        value = self.privacy.redact(section, self.state[section])
        if section in ("chat", "draft"):
            # When hidden, the chat does not change with each piece received: there is no reason to wake the
            # interface.
            hidden = value if "chat" in self.privacy.hidden else None
            if hidden is not None and hidden == self._last_hidden.get(section):
                return
            self._last_hidden[section] = hidden
        self._emit(section, value)

    def _notify(self, title: str, text: str, icon: str, urgent: bool, about: str, ref: str = "") -> None:
        self._send_notification(*self.privacy.notification(about, title, text, icon, urgent, ref))

    def _privacy_changed(self, before: tuple[str, ...]) -> None:
        """First tells what becomes hidden; when revealing, first returns the data."""
        after = self.privacy.hidden
        self._withdraw(after)
        if set(after) - set(before):
            self._set("privacy", self.privacy.view())
        if after != before:
            for section in SECTIONS:
                if section != "privacy":
                    self._publish(section)
        self._set("privacy", self.privacy.view())

    async def _apply_config(self, new: Config) -> None:
        before = self.privacy.hidden
        self.config = self.privacy.config = new
        self._privacy_changed(before)  # before writing: a full disk must not prevent hiding
        self._set("config", self._public_config())
        await self._watch_capture()
        if self._save_config:
            self._save_config(new)

    async def set_privacy(self, on: bool | None = None) -> None:
        """``None`` toggles. It applies only to the manual mode: it reveals nothing during a capture."""
        manual = not self.config.privacy_manual if on is None else on
        await self._apply_config(self.config.updated({"privacy_manual": manual}))

    def _describe(self, exc: Exception) -> str:
        """Network errors mention the server name."""
        return HIDDEN_TEXT if isinstance(exc, NetError) and "account" in self.privacy.hidden else str(exc)

    def show_during_capture(self) -> None:
        before = self.privacy.hidden
        self.privacy.reveal()
        self._privacy_changed(before)

    def set_shortcut(self, text: str) -> None:
        self.privacy.shortcut = text
        self._set("privacy", self.privacy.view())

    async def _watch_capture(self) -> None:
        if not self.config.privacy_auto:
            if self._capture:
                await self._capture.stop()
            self._capture_changed({"state": "off", "error": "", "captures": {}})
        elif self._capture:
            self._capture.start()
        else:
            self._capture_changed({"state": "unavailable", "error": "", "captures": {}})

    def _capture_changed(self, status: dict[str, Any]) -> None:
        before = self.privacy.hidden
        ended = self.privacy.observe(status)
        if self._capture_hold and not ended:
            self._capture_hold.cancel()
            self._capture_hold = None
        elif ended and not self._capture_hold:
            self._capture_hold = asyncio.get_running_loop().call_later(CAPTURE_HOLD, self._capture_ended)
        self._privacy_changed(before)

    def _capture_ended(self) -> None:
        self._capture_hold = None
        self.show_during_capture()

    # ── life ──────────────────────────────────────────────────────────────────────────────

    async def start(self) -> None:
        await self._watch_capture()
        self._connect_api()
        if self.config.url:
            self._tasks = [asyncio.create_task(self._poll_loop()), asyncio.create_task(self._ws_loop())]

    async def stop(self) -> None:
        if self._capture:
            await self._capture.stop()
        await self._disconnect()

    async def _disconnect(self) -> None:
        await self._stop_sending()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        if self.auth:
            self.auth.cancel_login()
        self._write_cache()

    def _connect_api(self) -> None:
        self.auth = self.api = self.socket = None
        if self.config.url:
            base = BaseUrl.parse(self.config.url)
            self.auth = Auth(base, self._wallet, self._login_done)
            self.api = HermesApi(base, self.auth)
            self.socket = Socket(base, self._on_event)

    async def configure(self, changes: dict[str, Any]) -> None:
        if "url" in changes and "account" in self.privacy.hidden:
            raise ValueError(_("Turn privacy mode off to change the address"))
        new = self.config.updated(changes)
        moved = new.url != self.config.url
        if moved:
            await self._disconnect()
        usage_changed = new.usage_days != self.config.usage_days
        await self._apply_config(new)
        if moved:  # nothing from the previous server may appear as if it belonged to the new one
            self.draft.forget_uploads()
            self.state = self._blank()
            self.notifier = Notifier(self.notifier.send)
            self._cron_known = False
            for memo in (self._fetched, self._dirty, self._blocked):
                memo.clear()
            self._failures = self._ws_failures = self._gateway_down = 0
            self._down_since = 0.0
            self.background, self._found = [], {}
            self._offered, self._confirmation = {}, None
            self.chat = self._make_chat()
            self.state["chat"] = self.chat.view
            for section in SECTIONS:
                self._publish(section)
            await self.start()
        if usage_changed:
            self._dirty.add("usage")
        self._wake.set()

    # ── state ─────────────────────────────────────────────────────────────────────────────

    def _set(self, section: str, value: Any) -> None:
        if self.state.get(section) != value:
            self.state[section] = value
            self._publish(section)
            if section in CACHED:
                self._schedule_cache()

    def _conn(self, **changes: Any) -> None:
        if changes.get("live") is False and self.state["connection"]["live"]:
            self._lost_at = time.monotonic()
        self._set("connection", {**self.state["connection"], **changes})
        self._moved.set()
        self._moved = asyncio.Event()

    def _activity(self, kind: str, text: str, *, ok: bool = True, ts: float | None = None, ref: str = "") -> None:
        entry = {"ts": ts or time.time(), "kind": kind, "text": text[:300], "ok": ok, "ref": ref}
        rows = sorted([entry, *self.state["activity"]], key=lambda r: r["ts"], reverse=True)[:150]
        self._set("activity", rows)

    def _schedule_cache(self) -> None:
        if self._cache_file and not self._cache_flush:
            self._cache_flush = asyncio.get_running_loop().call_later(20, self._write_cache)

    def _write_cache(self) -> None:
        if self._cache_flush:
            self._cache_flush.cancel()
            self._cache_flush = None
        if not self._cache_file:
            return
        try:
            write_json(self._cache_file, {
                "url": self.config.url, "seen": self.notifier.seen, "cron_known": self._cron_known,
                "last_ok": self.state["connection"]["last_ok"], "sections": {k: self.state[k] for k in CACHED}})
        except OSError as exc:
            log.warning("Cache not written: %s", exc)

    def set_visible(self, visible: bool) -> None:
        if visible and not self.visible:
            self.refresh(force=False)
        self.visible = visible

    def refresh(self, *, force: bool = True) -> None:
        """Opening the widget or asking for a refresh ends the backoff wait."""
        self._conn(retry_at=0.0)
        if force:
            self._blocked.clear()
            self._dirty.update(SCHEDULE, ("status",))
        self._wake.set()

    # ── periodic reading ──────────────────────────────────────────────────────────────────

    def _interval(self, section: str) -> float | None:
        if section == "status":
            return self.config.poll_visible if self.visible else self.config.poll_hidden
        shown, hidden, _gap = SCHEDULE[section]
        if section == "cron" and not self.state["connection"]["live"]:
            hidden = 180  # without events, the periodic reading is the only source of notices
        return shown if self.visible else hidden

    def _due_in(self, section: str, now: float) -> float:
        """Seconds until the next reading of the section; infinity when nothing requires it."""
        last = self._fetched.get(section, float("-inf"))
        gap = 3 if section == "status" else SCHEDULE[section][2]
        wait = float("inf")
        interval = self._interval(section)
        if interval is not None:
            wait = last + interval - now
        if section in self._dirty and (self.visible or interval is not None):
            wait = min(wait, last + gap - now)
        return max(0.0, wait, self._blocked.get(section, 0.0) - now)

    async def _poll_loop(self) -> None:
        while True:
            self._wake.clear()
            try:
                delay = await self._poll_once()
            except Exception:
                log.exception("Unexpected error while reading")
                delay = 60.0
            try:
                await asyncio.wait_for(self._wake.wait(), min(delay, 3600))
            except TimeoutError:
                pass

    async def _poll_once(self) -> float:
        now = time.monotonic()
        retry_in = self.state["connection"]["retry_at"] - time.time()
        if retry_in > 0:
            return retry_in
        if self._due_in("status", now) <= 0 or self._failures:
            try:
                await self._read_status()
            except UnsafeUrl as exc:
                self._conn(state="error", error=str(exc), retry_at=time.time() + BACKOFF_MAX)
                return BACKOFF_MAX
            except (NetError, HttpError) as exc:
                return self._failed(exc)
        if self.state["connection"]["state"] != "online":
            return max(0.2, self._due_in("status", time.monotonic()))
        for section in SCHEDULE:
            if section == "tasks" and not self.state["connection"]["live"]:
                continue
            if self._due_in(section, time.monotonic()) <= 0:
                try:
                    await self._read(section)
                except SignedOut as exc:
                    self._signed_out(exc)
                    return self._interval("status") or 60
                except NetError as exc:
                    return self._failed(exc)
                except HttpError as exc:
                    # A missing or faulty route does not bring the other sections down.
                    log.warning("%s: %s", section, exc)
                    self._blocked[section] = time.monotonic() + (3600 if exc.status in (403, 404) else 60)
                except (ConnectionLost, RpcError) as exc:
                    log.info("%s: %s", section, exc)
                    self._blocked[section] = time.monotonic() + 15
        now = time.monotonic()
        sections = [s for s in SCHEDULE if s != "tasks" or self.state["connection"]["live"]]
        return max(0.2, min(self._due_in(s, now) for s in ("status", *sections)))

    async def _read_status(self) -> None:
        assert self.api and self.auth
        self._dirty.discard("status")
        status = await self.api.status()
        signed_in = await self.auth.load()
        self._fetched["status"] = time.monotonic()
        self._failures, self._down_since = 0, 0.0
        if "down" in self.notifier.seen:
            self.notifier.forget("down")
            self._activity("connection", _("Connection to Hermes restored"))
            if self.config.notify_connection:
                self.notifier.send(_("Hermes is back"), _("The connection was restored."), "network-connect", False, "services")
        before = self.state["connection"]["state"]
        self._conn(state="online" if signed_in else "signed_out", last_ok=time.time(), retry_at=0.0,
                   user=self.auth.user, wallet=getattr(self._wallet, "persistent", True),
                   error="" if signed_in or before != "signed_out" else self.state["connection"]["error"])
        if signed_in and before != "online":
            self._wake_socket.set()
        self._watch_services(self.state["status"], status)
        if status["active_agents"] != self.state["status"].get("active_agents"):
            self._dirty.add("tasks")
        self._set("status", status)

    def _watch_services(self, old: dict[str, Any], new: dict[str, Any]) -> None:
        running = new["gateway_running"] and new["gateway_state"] not in ("startup_failed", "stopped")
        self._gateway_down = 0 if running else self._gateway_down + 1
        if self._gateway_down == 2 and self.notifier.once(
                "gateway-down", _("Hermes Gateway stopped"), _("Status: {state}").format(state=new["gateway_state"] or "?"),
                icon="dialog-error", urgent=True, silent=not self.config.notify_connection):
            self._activity("gateway", _("Gateway stopped"), ok=False)
        elif running and "gateway-down" in self.notifier.seen:
            self.notifier.forget("gateway-down")
            self._activity("gateway", _("Gateway running"))
        for p in new["platforms"]:
            key = f"platform:{p['id']}"
            if p["state"] in BAD_PLATFORM:
                known = next((o for o in old.get("platforms") or [] if o["id"] == p["id"]), None)
                # Two faulty readings in a row: quick reconnections are routine.
                if known and known["state"] in BAD_PLATFORM and key not in self.notifier.seen:
                    self.notifier.once(key, _("{channel}: channel with a problem").format(channel=p['id']), p["error"] or p["state"],
                                       icon="dialog-warning", silent=not self.config.notify_connection)
                    self._activity("platform", f"{p['id']}: {p['error'] or p['state']}", ok=False)
            elif key in self.notifier.seen:
                self.notifier.forget(key)
                self._activity("platform", _("{channel} is back to normal").format(channel=p['id']))

    async def _read(self, section: str) -> None:
        assert self.api
        self._dirty.discard(section)
        if section == "sessions":
            rows = await self.api.sessions()
            if rows is not None:
                self._note_new_sessions(rows)
                self._set("sessions", rows)
        elif section == "cron":
            jobs = await self.api.cron_jobs()
            self._note_cron(jobs)
            self._set("cron", jobs)
            self._update_tasks()
        elif section == "usage":
            self._set("usage", await self.api.usage(self.config.usage_days))
        elif section == "memory":
            self._set("memory", await self.api.memory())
        elif section == "model":
            self._set("model", await self.api.default_model())
        elif section == "tasks":
            live = await self._rpc("session.list", {"scope": "live"})
            self._live = [{"id": str(r.get("session_id") or ""), "title": str(r.get("title") or _("Untitled"))[:120],
                           "source": str(r.get("source") or ""), "since": float(r.get("started_at") or 0)}
                          for r in (live or {}).get("sessions") or [] if r.get("running")]
            self._update_tasks()
        self._fetched[section] = time.monotonic()

    def _update_tasks(self) -> None:
        jobs = [{"id": j["id"], "title": j["name"], "source": "cron", "since": j["last_run"]}
                for j in self.state["cron"] if j["running"]]
        self._set("tasks", self._live + jobs)

    def _note_new_sessions(self, rows: list[dict[str, Any]]) -> None:
        first = "sessions" not in self._fetched and not self.state["sessions"]
        known = {r["id"] for r in self.state["sessions"]}
        noted = {r["ref"] for r in self.state["activity"]}
        # Hermes only gives the session a title after the first reply.
        titles = {r["id"]: r["title"] for r in rows}
        self._set("activity", [{**a, "text": titles.get(a["ref"], a["text"])} if a["kind"] in ("session", "reply") else a
                               for a in self.state["activity"]])
        for r in rows[:15 if first else None]:
            if r["id"] not in known and r["source"] != "cron" and r["id"] not in noted:
                self._activity("session", r["title"], ts=r["last_active"], ref=r["id"])

    def _note_cron(self, jobs: list[dict[str, Any]]) -> None:
        baseline = not self._cron_known
        fresh = self.notifier.cron(jobs, now=time.time(), baseline=baseline,
                                   ok=self.config.notify_cron_ok, error=self.config.notify_cron_error)
        for job in [j for j in jobs if j["last_run"]] if baseline else fresh:
            self._activity("cron", job["name"], ok=job["last_status"] in ("ok", "success", ""), ts=job["last_run"], ref=job["id"])
        self._cron_known = True
        self._schedule_cache()

    def _failed(self, exc: Exception) -> float:
        now = time.monotonic()
        self._failures += 1
        self._down_since = self._down_since or now
        delay = backoff(self._failures)
        starting = isinstance(exc, HttpError) and exc.code == "gateway_not_ready"
        self._conn(state="starting" if starting else "offline", live=False, retry_at=time.time() + delay,
                   error=_("The Gateway is starting") if starting else str(exc))
        if ("down" not in self.notifier.seen and self._failures >= DOWN_AFTER_FAILURES
                and now - self._down_since >= DOWN_AFTER_SECONDS):
            self._activity("connection", _("Hermes unreachable: {reason}").format(reason=exc), ok=False)
            self.notifier.once("down", _("Hermes unreachable"), str(exc), icon="network-disconnect",
                               silent=not self.config.notify_connection)
        return delay

    def _signed_out(self, exc: SignedOut) -> None:
        if self.state["connection"]["state"] != "signed_out":
            self._conn(state="signed_out", live=False, user="", error=str(exc) if exc.expired else "")
            if exc.expired:
                self._activity("connection", _("Login expired"), ok=False)
                self.notifier.send(_("Hermes login expired"), _("Open the widget to sign in again."), "dialog-password", False, "services")

    # ── real time ─────────────────────────────────────────────────────────────────────────

    async def _ws_loop(self) -> None:
        while True:
            if self.state["connection"]["state"] != "online":
                self._wake_socket.clear()
                await self._wake_socket.wait()
            opened = time.monotonic()
            try:
                assert self.api and self.socket
                await self.socket.run(await self.api.ws_ticket(), self._socket_open)
            except SignedOut as exc:
                self._signed_out(exc)
            except (NetError, HttpError) as exc:
                log.info("Real time: %s", exc)
            except Exception:
                log.exception("Unexpected error in the WebSocket")
            self._ws_failures = 1 if time.monotonic() - opened > 60 else self._ws_failures + 1
            for chat in (self.chat, *self.background):
                chat.disconnected()
            self._live = []
            self._conn(live=False)
            self._dirty.add("status")
            self._wake.set()  # losing the WebSocket is usually the first sign of a problem
            self._retry_socket.clear()
            try:
                await asyncio.wait_for(self._retry_socket.wait(), backoff(self._ws_failures))
            except TimeoutError:
                pass

    async def _socket_open(self) -> None:
        # Declares that it answers requests from the server; unsupported ones are refused in ``Socket``.
        await self._rpc("client.capabilities", {"server_requests": True})
        self._conn(live=True)
        self._dirty.update(("tasks", "sessions", "cron"))  # something may have changed while the connection was down
        self._wake.set()
        for chat in (*self.background, self.chat):
            try:
                await chat.reconnected()
            except RpcError as exc:
                if not chat.holding:
                    raise
                chat.abandon(str(exc))

    async def _rpc(self, method: str, params: dict[str, Any]) -> Any:
        if not self.socket:
            raise ConnectionLost(_("No real-time connection"))
        # The interface waits 25 s for D-Bus. A model change without an answer by then is read again, not assumed.
        return await self.socket.call(method, params, timeout=18 if method == "session.mutate" else 30)

    def _on_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "sessions.changed":
            self._dirty.update(("sessions", "tasks", "usage"))
        elif kind == "cron.changed":
            self._dirty.add("cron")
        elif kind == "platforms.changed":
            self._dirty.add("status")
        else:
            for chat in (self.chat, *self.background):
                chat.handle(event)
            return
        self._wake.set()

    # ── chat ──────────────────────────────────────────────────────────────────────────────

    async def _messages(self, session_id: str) -> list[dict[str, Any]]:
        assert self.api
        return await self.api.messages(session_id)

    def _chat_changed(self, chat: Chat) -> None:
        """Groups the streaming updates: at most one every 120 ms."""
        if chat in self.background and chat.ended:
            self.background.remove(chat)
            self._later(chat.new())  # stops following the session, which remains in Sessions
        if chat is not self.chat:
            return
        self.state["chat"] = chat.view
        if not self._chat_flush:
            self._chat_flush = asyncio.get_running_loop().call_later(0.12, self._flush_chat)

    def _flush_chat(self) -> None:
        self._chat_flush = None
        self._publish("chat")

    def _later(self, coro: Awaitable[Any]) -> None:
        task = asyncio.ensure_future(coro)
        self._loose.add(task)
        task.add_done_callback(self._loose.discard)

    def _chat_finished(self, chat: Chat, text: str, ok: bool) -> None:
        sid = chat.view["session_id"]
        self._activity("reply", chat.view["title"] or _("Reply received"), ok=ok, ref=sid)
        if chat.awaited or self.config.notify_reply and not self._reading(chat):
            self.notifier.send(_("Hermes replied") if ok else _("Hermes: error in the reply"), text[:1000 if chat.awaited else 240],
                               "dialog-messages" if ok else "dialog-error", False, "chat", sid)

    def _chat_asked(self, chat: Chat, prompt: dict[str, Any]) -> None:
        if chat.awaited or not self._reading(chat):
            title = _("Hermes asks for approval") if prompt["kind"] == "approval" else _("Hermes has a question")
            self.notifier.once(f"prompt:{prompt['id']}", title, prompt["text"] or prompt["command"],
                               icon="dialog-question", urgent=True, about="chat", ref=chat.view["session_id"])

    def _reading(self, chat: Chat) -> bool:
        """With the widget open the chat is in view, and a notification would be a repetition. Hidden, it is not."""
        return chat is self.chat and self.visible and "chat" not in self.privacy.hidden

    async def answer(self, prompt_id: str, value: str) -> None:
        if "chat" in self.privacy.hidden:  # nobody should approve a command that they cannot see
            raise ChatError(_("Turn privacy mode off to see it and reply"))
        await self.chat.answer(prompt_id, value)

    async def send(self, text: str) -> str:
        """With attachments, returns the code of the sending right away: progress and result arrive through ``draft``."""
        if self.state["connection"]["state"] != "online":
            raise ChatError(_("Sign in to Hermes before sending messages"))
        self._not_sending()
        if not self.draft.items:
            async with self._chat_lock:
                await self.chat.send(text)
            return ""
        self._may_attach()
        if not self.state["connection"]["live"]:
            raise ChatError(_("No real-time connection to Hermes. Nothing was sent"))
        if self.chat.view["running"]:
            raise ChatError(_("Wait for the current reply or stop it"))
        if len(self.draft.items) > attach.MAX_ITEMS:  # a refusal may have given items back to a draft that was already full
            raise ChatError(_("The limit is {limit} attachments per message").format(limit=attach.MAX_ITEMS))
        assert self.api and self.socket
        token = self.draft.begin()
        items = list(self.draft.items)

        def progress(value: float) -> None:
            if self.draft.token == token:
                self.draft.progress = value
                self._draft_changed()

        self._delivery = Delivery(self.api, self.socket, text.strip(), items, progress, lambda: self._sent(items))
        self._draft_changed(now=True)
        self._sending = asyncio.create_task(self._deliver(text, self._delivery))
        return token

    # ── attachments ───────────────────────────────────────────────────────────────────────

    def _not_sending(self) -> None:
        if self.draft.sending:
            raise ChatError(_("A message is being sent. Wait or cancel it"))

    def _may_attach(self) -> None:
        if "chat" in self.privacy.hidden:  # nobody should attach or send what they cannot see
            raise ChatError(_("Turn privacy mode off to use attachments"))
        self._not_sending()
        if not self.chat.view["can_send"]:
            raise ChatError(GONE if self.chat.view["gone"] else _("This conversation is read-only here"))

    def _draft_changed(self, *, now: bool = False) -> None:
        """At most one update every 120 ms during the transfer."""
        if now:
            if self._draft_flush:
                self._draft_flush.cancel()
            self._draft_flush = None
            self._set("draft", self.draft.view())
        elif not self._draft_flush:
            self._draft_flush = asyncio.get_running_loop().call_later(0.12, lambda: self._draft_changed(now=True))

    async def _add(self, make: Callable[[], Item]) -> None:
        self._may_attach()
        item = await asyncio.to_thread(make)  # a file may be in a slow network folder
        try:
            self._may_attach()
            if item.path and item.path in [i.path for i in self.draft.items]:
                return
            self.draft.add(item)
        except ChatError:
            item.close()
            raise
        self._draft_changed(now=True)

    async def add_files(self, urls: list[str]) -> None:
        """Attaches what is possible and explains what was not. Nothing is sent to Hermes."""
        problems: list[str] = []
        for url in urls:
            try:
                await self._add(lambda: attach.from_url(url))
            except AttachError as exc:
                problems.append(str(exc))
                if len(self.draft.items) >= attach.MAX_ITEMS:
                    break
        if problems:
            more = "\n" + _("(and {count} more)").format(count=len(problems) - 3) if len(problems) > 3 else ""
            raise ChatError("\n".join(problems[:3]) + more)

    async def add_image(self, data: bytes) -> None:
        directory = self._cache_file.parent if self._cache_file else None
        try:
            await self._add(lambda: attach.from_paste(data, directory))
        except AttachError as exc:
            raise ChatError(str(exc)) from exc

    async def add_text(self, text: str, secret: bool = False) -> None:
        try:
            await self._add(lambda: attach.from_text(text, secret))
        except AttachError as exc:
            raise ChatError(str(exc)) from exc

    def remove_attachment(self, item_id: str) -> None:
        self._not_sending()
        self.draft.remove(item_id)
        self._draft_changed(now=True)

    async def cancel_send(self) -> None:
        if self._delivery and self._delivery.committed:
            raise ChatError(_("The message was already sent. Stop the reply if you want"))
        await self._stop_sending()

    async def _stop_sending(self) -> None:
        if self._sending and self._delivery and not self._delivery.committed:
            self._sending.cancel()
            await asyncio.gather(self._sending, return_exceptions=True)

    def _sent(self, items: list[Item]) -> None:
        """The message is about to leave, and may arrive even if the connection is lost: the attachments leave the
        draft."""
        self.draft.take(items)

    async def _deliver(self, text: str, delivery: Delivery) -> None:
        error = ""
        try:
            await delivery.upload()
            async with self._chat_lock:
                await self.chat.send(text, delivery=delivery)
        except asyncio.CancelledError:
            error = _("Sending cancelled")
        except SignedOut as exc:
            self._signed_out(exc)
            error = str(exc) or _("Sign in to Hermes from the widget")
        except (ChatError, AttachError) as exc:
            error = str(exc)
        except (NetError, HttpError, UnsafeUrl) as exc:
            error = _("Nothing was sent. {reason}").format(reason=self._describe(exc))
        except Exception as exc:
            # Without the message or the stack: they could mention the path or the content of the attachment.
            log.error("Unexpected failure sending attachments: %s", type(exc).__name__)
            error = _("Internal error: {kind}").format(kind=type(exc).__name__)
        self._sending = self._delivery = None
        if error:
            if delivery.committed:  # refused: everything goes back to the draft
                self.draft.give_back(delivery.items)
            if not self._reading(self.chat):
                self.notifier.send(_("Message not sent to Hermes"), _("{reason}. The text and the attachments are still in the widget.").format(reason=error),
                                   "dialog-warning", False, "chat")
        self.draft.finish(text, error)
        self._draft_changed(now=True)

    def _chat_returned(self, delivery: Delivery) -> None:
        """Hermes refused, after reconnecting, a message whose sending was without confirmation."""
        self.draft.give_back(delivery.items)
        if not self.draft.sending:
            self.draft.finish(delivery.typed, _("Hermes refused the message"))
        self._draft_changed(now=True)

    async def _replace_chat(self, chat: Chat) -> None:
        """Switches the chat of the widget. A KRunner question without a reply goes on in the background."""
        old, self.chat = self.chat, chat
        if old.holding:
            self.background.append(old)
        self._chat_changed(chat)
        if old not in self.background:
            await old.new()

    async def new_chat(self) -> None:
        self._not_sending()
        async with self._chat_lock:
            await self._replace_chat(self._make_chat())

    async def open_session(self, session_id: str) -> None:
        if not self.api:
            raise ChatError(_("Hermes is not configured"))
        self._not_sending()
        async with self._chat_lock:
            waiting = next((c for c in self.background if c.view["session_id"] == session_id), None)
            if waiting:
                self.background.remove(waiting)
                await self._replace_chat(waiting)
                return
            holding = self.chat.holding
            if holding and self.chat.view["session_id"] == session_id:
                return
            known = next((s for s in self.state["sessions"] if s["id"] == session_id), None) or self._found.get(session_id)
            chat = self._make_chat() if holding else self.chat
            try:
                await chat.open(known or {"id": session_id, "title": "", "can_send": False})
            except SignedOut as exc:
                self._signed_out(exc)
                raise ChatError(str(exc)) from exc
            except (NetError, HttpError) as exc:
                raise ChatError(self._describe(exc)) from exc
            if chat is not self.chat:
                await self._replace_chat(chat)

    # ── search ────────────────────────────────────────────────────────────────────────────

    async def search(self, query: str, origin: str = "widget", limit: int = 20) -> list[dict[str, Any]] | None:
        """``None`` when the same origin already asked for something else. One query at a time, and nothing goes to
        the cache."""
        query = " ".join(query.split())[:SEARCH_MAX]
        turn = self._search_turn[origin] = self._search_turn.get(origin, 0) + 1
        if len(query) < SEARCH_MIN:
            return []
        async with self._search_lock:
            if turn != self._search_turn[origin]:
                return None
            if "sessions" in self.privacy.hidden:
                raise ChatError(HIDDEN_TEXT)
            if not self.api or self.state["connection"]["state"] != "online":
                raise ChatError(self.why_not() or _("No connection to Hermes"))
            api = self.api
            try:
                hits = await api.search(query, limit)
            except SignedOut as exc:
                self._signed_out(exc)
                raise ChatError(str(exc) or _("Sign in to Hermes from the widget")) from exc
            except HttpError as exc:
                raise ChatError(_("This Hermes cannot search sessions") if exc.status == 404 else self._describe(exc)) from exc
            except NetError as exc:
                raise ChatError(self._describe(exc)) from exc
        if "sessions" in self.privacy.hidden:  # the mode was turned on during the query
            raise ChatError(HIDDEN_TEXT)
        if turn != self._search_turn[origin] or api is not self.api:
            return None
        for hit in hits:
            self._found.pop(hit["id"], None)
            self._found[hit["id"]] = {k: hit[k] for k in ("id", "title", "can_send", "model")}
        while len(self._found) > 200:
            self._found.pop(next(iter(self._found)))
        return hits

    # ── model ─────────────────────────────────────────────────────────────────────────────

    def _may_choose(self) -> None:
        if "chat" in self.privacy.hidden:  # nobody should change what they cannot see
            raise ChatError(_("Turn privacy mode off to see and change the model"))
        if self.state["connection"]["state"] != "online":
            raise ChatError(self.why_not() or _("No connection to Hermes"))
        if self.chat.view["gone"]:
            raise ChatError(GONE)
        if not self.chat.view["can_send"]:
            raise ChatError(_("This conversation is read-only here. Change the model in its original channel"))
        self._not_sending()
        if self.chat.view["running"]:
            raise ChatError(_("Wait for the current reply before changing the model"))
        if not self.state["connection"]["live"]:
            raise ChatError(_("No real-time connection to Hermes. The model cannot be changed now"))

    async def models(self) -> list[dict[str, Any]]:
        """The models that the server offers, by provider. Read only when the user opens the picker."""
        self._may_choose()
        assert self.api
        api = self.api
        try:
            providers, default = await api.model_options()
        except SignedOut as exc:
            self._signed_out(exc)
            raise ChatError(str(exc) or _("Sign in to Hermes from the widget")) from exc
        except HttpError as exc:
            raise ChatError(_("This Hermes does not report the available models. Update it") if exc.status == 404 else scrub(exc, 300)) from exc
        except NetError as exc:
            raise ChatError(self._describe(exc)) from exc
        self._may_choose()  # something may have changed during the query
        if api is not self.api:
            raise ChatError(_("The Hermes address changed"))
        self._offered = {p.key: p for p in providers}
        if default["model"]:
            self._set("model", default)
            self._fetched["model"] = time.monotonic()
        shown = default if "services" not in self.privacy.hidden else {"model": "", "provider": ""}
        using = self.chat.view if self.chat.view["session_id"] else shown
        return [{"id": p.key, "name": p.name, "note": p.note, "models": [
            {**m, "current": m["id"] == p.offers(using), "default": m["id"] == p.offers(shown)} for m in p.models]} for p in providers]

    async def set_model(self, provider_id: str, model: str) -> dict[str, Any]:
        """Changes the model in the current chat only. The server default does not change."""
        provider = self._offered.get(provider_id)
        if not provider or not any(m["id"] == model for m in provider.models):
            raise ChatError(_("This model is no longer in the list. Open the list again"))
        return await self._switch(provider, model)

    async def confirm_model(self, code: str) -> dict[str, Any]:
        """The user read the notice from the server and clicked to go on."""
        asked, self._confirmation = self._confirmation, None
        if not asked or asked[0] != code or asked[1] != self.chat.view["session_id"]:
            raise ChatError(_("This confirmation is no longer valid. Choose the model again"))
        _code, _session, provider, model, token = asked
        return await self._switch(provider, model, token)

    async def _switch(self, provider: Provider, model: str, token: str = "") -> dict[str, Any]:
        if self._switching:
            raise ChatError(_("A model change is already in progress"))
        self._switching, self._confirmation = True, None
        try:
            async with self._chat_lock:
                self._may_choose()
                chat = self.chat
                receipt = await chat.set_model(provider.slug, model, token)
        finally:
            self._switching = False
        status = str(receipt.get("status") or "")
        hidden = "chat" in self.privacy.hidden
        if receipt.get("confirm_required"):
            if hidden:
                raise ChatError(_("Turn privacy mode off to see the notice from Hermes and choose again"))
            if not receipt.get("confirm") or not receipt.get("confirm_message"):
                raise ChatError(_("Hermes asked for a confirmation that this widget cannot show"))
            code = uuid.uuid4().hex
            self._confirmation = (code, chat.view["session_id"], provider, model, str(receipt["confirm"]))
            return {"status": "confirm", "code": code, "model": model, "provider": provider.name,
                    "message": str(receipt["confirm_message"]).strip()[:4000]}
        if status == "deferred":
            return {"status": "deferred", "notice": _("Hermes will apply the change when the current reply ends")}
        if status not in ("", "noop"):
            raise ChatError(_("Hermes did not change the model"))
        notice, used = "", str(receipt.get("provider") or "")
        if used and not provider.answers_to(used) and not hidden:
            notice = _("Hermes applied {model} through the provider {used}, not through {asked}").format(model=chat.view['model'], used=provider_name(used), asked=provider.name)
        return {"status": "done", "notice": notice}

    # ── KRunner ───────────────────────────────────────────────────────────────────────────

    def why_not(self) -> str:
        """Why nothing can be sent until the user acts; "" when connecting is enough."""
        return {"unconfigured": _("Enter the Hermes address in the widget settings"),
                "signed_out": _("Sign in to Hermes from the widget"),
                "error": _("Check the Hermes address in the widget settings")}.get(self.state["connection"]["state"], "")

    async def until_connected(self, *, live: bool = True, timeout: float = ASK_WAIT) -> None:
        """Waits for the connection. Ends the pause between attempts, but gives up on the first one that fails."""
        failures, deadline = self._failures, time.monotonic() + timeout
        if self.state["connection"]["state"] not in ("online", "connecting"):
            self.refresh(force=False)
        self._retry_socket.set()
        while True:
            c = self.state["connection"]
            if c["state"] == "online" and (c["live"] or not live):
                return
            if self.why_not():
                raise ChatError(self.why_not())
            if self._failures > failures:
                raise ChatError(_("Hermes unreachable"))
            try:
                await asyncio.wait_for(self._moved.wait(), max(0.0, deadline - time.monotonic()))
            except TimeoutError:
                raise ChatError(_("No real-time connection to Hermes") if self.state["connection"]["state"] == "online"
                                else _("Hermes did not respond in time")) from None

    async def ask(self, text: str, session_id: str = "") -> None:
        """Sends a KRunner question: in a new chat or, with ``session_id``, in the one that is in the widget. It never
        raises an error, because whoever asked already closed KRunner: everything comes back as a notification."""
        self._asking += 1
        try:
            await self.until_connected()
            async with self._chat_lock:
                await self._ask(text, session_id)
        except ChatError as exc:
            self.not_sent(text, str(exc))
        finally:
            self._asking -= 1

    async def _ask(self, text: str, session_id: str) -> None:
        chat = self.chat
        if session_id:
            if chat.view["session_id"] != session_id:
                raise ChatError(_("The chat in the widget changed"))
            self._not_sending()
        elif self.draft.sending or chat.view["running"] or chat.view["session_id"] and self._reading(chat):
            # The chat of the widget is in use: the question runs apart and appears in Sessions.
            if len(self.background) >= MAX_BACKGROUND:
                raise ChatError(_("Too many questions are waiting for an answer. Wait for one to finish"))
            chat = self._make_chat()
            self.background.append(chat)
        else:
            await chat.new()
        try:
            await chat.send(text, awaited=True)
        except ChatError:
            if chat in self.background:
                self.background.remove(chat)
            raise

    def not_sent(self, text: str, reason: str) -> None:
        """Gives the question back to the user. With the chat hidden, only the reason."""
        hidden = "chat" in self.privacy.hidden
        self.notifier.send(_("Question not sent to Hermes"), reason if hidden else _("{reason}.\n\nYour question: {question}").format(reason=reason, question=text[:1000]),
                           "dialog-warning", False, "" if hidden else "chat")

    async def present(self, session_id: str) -> None:
        """Opens the conversation and asks the widget to show it."""
        try:
            await self.open_session(session_id)
        except ChatError as exc:
            self.notifier.send(_("Conversation not opened"), str(exc), "dialog-warning", False, "account")
        else:
            self._show_chat()

    def may_exit(self) -> bool:
        """False while a KRunner question waits for a reply. Gives up after a long time without a connection."""
        waiting = [c for c in (self.chat, *self.background) if c.holding]
        if waiting and not self.state["connection"]["live"] and time.monotonic() - self._lost_at > GIVE_UP_AFTER:
            for chat in waiting:
                chat.abandon(_("The connection was lost and did not return. If Hermes finished, the reply is in Sessions"))
            waiting = []
        return not (waiting or self._asking or self.draft.sending)

    async def job_runs(self, job_id: str) -> list[dict[str, Any]]:
        if not self.api:
            raise ChatError(_("Hermes is not configured"))
        if "tasks" in self.privacy.hidden:
            raise ChatError(HIDDEN_TEXT)
        try:
            return await self.api.cron_runs(job_id)
        except (SignedOut, NetError, HttpError) as exc:
            raise ChatError(self._describe(exc)) from exc

    # ── login ─────────────────────────────────────────────────────────────────────────────

    async def sign_in(self) -> str:
        if not self.auth:
            raise ChatError(_("Set the Hermes address first"))
        try:
            url = await self.auth.begin_login()
        except (NetError, UnsafeUrl, OSError) as exc:
            raise ChatError(self._describe(exc)) from exc
        self._conn(login="waiting", error="")
        return url

    def _login_done(self, error: str | None) -> None:
        self._conn(login="", error=error or "")
        self._ws_failures = 0
        self._fetched.pop("status", None)  # confirms the login now, without waiting for the next interval
        self.refresh()

    async def sign_out(self) -> None:
        if not self.auth:
            return
        await self._stop_sending()
        self.draft.forget_uploads()  # whoever signs in next may be another person
        await self.auth.sign_out()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self.api:
            self.api.forget_etag()
        self._live = []
        for section, value in (("sessions", []), ("tasks", []), ("cron", []), ("usage", {}), ("memory", {}), ("model", {}), ("activity", [])):
            self._set(section, value)  # signing out also erases from disk what was read with the login
        self.background, self._found = [], {}
        self._offered, self._confirmation = {}, None
        await self.chat.new()
        self._fetched.clear()
        self._conn(state="signed_out", live=False, user="", error="", login="")
        self._write_cache()
        self._tasks = [asyncio.create_task(self._poll_loop()), asyncio.create_task(self._ws_loop())]
