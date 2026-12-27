"""Quick chat: one Hermes session at a time, with streaming and recovery after a connection loss."""

from __future__ import annotations

import time
import uuid
from typing import Any, Awaitable, Callable

from . import __version__
from .attach import AttachError, split
from .delivery import Delivery
from .hermes import clip, project_choice, scrub
from .i18n import _
from .ws import ConnectionLost, RpcError

MAX_MESSAGES = 60
#: ``always`` would create a permanent rule on the server: a decision for the dashboard, not for a popup.
CHOICES = ("once", "session", "deny")
RECONNECTING = _("Connection lost; the message will be confirmed after reconnecting…")
GONE = _("Hermes can no longer find this conversation. It may have been deleted. Start a new one to continue")

Call = Callable[[str, dict[str, Any]], Awaitable[Any]]


class ChatError(Exception):
    """A message ready to be shown to the user."""


def empty_view() -> dict[str, Any]:
    return {"session_id": "", "title": "", "messages": [], "running": False, "partial": "", "activity": "",
            "prompt": None, "error": "", "can_send": True, "unconfirmed": False, "gone": False, "model": "", "provider": ""}


class Chat:
    def __init__(self, call: Call, load_messages: Callable[[str], Awaitable[list[dict[str, Any]]]],
                 changed: Callable[[], None], finished: Callable[[str, bool], None],
                 asked: Callable[[dict[str, Any]], None], returned: Callable[[Delivery], None] = lambda delivery: None):
        self._call, self._load, self._changed = call, load_messages, changed
        self._finished, self._asked, self._returned = finished, asked, returned
        self.view = empty_view()
        self._generation = self._revision = 0
        self._subscription = ""
        self._epoch = ""
        self._seq = 0
        #: A sending without confirmation. The same ``submission_id`` is repeated after reconnecting, and Hermes
        #: admits each id only once: there is no risk of running (and charging) twice.
        self._submission: dict[str, Any] | None = None
        #: The message and the attachments of that sending, to give them back if Hermes ends up refusing it.
        self._delivery: Delivery | None = None
        #: The last sending from here: the event that announces it does not repeat the message in the conversation.
        self._mine = ""
        #: The question came from KRunner: the reply is always announced, and the service waits for it.
        self.awaited = False
        #: The requested turn ended, with or without a reply.
        self.ended = False

    @property
    def holding(self) -> bool:
        """There is a KRunner question in progress, which cannot be dropped."""
        return self.awaited and bool(self.view["running"])

    # ── user commands ─────────────────────────────────────────────────────────────────────

    async def new(self) -> None:
        await self._detach()
        self._reset(empty_view())

    async def open(self, session: dict[str, Any]) -> None:
        messages = await self._load(session["id"])
        await self._detach()
        self._reset({**empty_view(), "session_id": session["id"], "title": session.get("title", ""),
                     "messages": messages, "can_send": bool(session.get("can_send")), "model": session.get("model", "")})
        if self.view["can_send"]:
            try:
                await self._resume()
            except (ConnectionLost, RpcError):
                pass  # the reading is still valid; the sending tries again

    async def send(self, text: str, *, awaited: bool = False, delivery: Delivery | None = None) -> None:
        """Raises ``ChatError`` if nothing was sent. A connection loss midway is not an error: the sending is repeated
        after reconnecting."""
        text = text.strip()
        if not text and not delivery:
            return
        if not self.view["can_send"]:
            raise ChatError(GONE if self.view["gone"] else _("This conversation is read-only here"))
        if self.view["running"]:
            raise ChatError(_("Wait for the current reply or stop it"))
        try:
            if not self.view["session_id"]:
                await self._create()
            elif not self._subscription:
                await self._resume()
            content = await delivery.attach(self.view["session_id"]) if delivery else {"text": text}
        except ConnectionLost as exc:
            raise ChatError(_("No real-time connection to Hermes. Nothing was sent")) from exc
        except (RpcError, AttachError) as exc:
            raise ChatError(GONE if self.view["gone"] else str(exc)) from exc
        self.view["title"] = self.view["title"] or text[:80] or _("Attachments")
        self._mine = uuid.uuid4().hex
        self._submission = {"session_id": self.view["session_id"], "submission_id": self._mine, **content}
        self._delivery = delivery
        self.awaited, self.ended = awaited, False
        before = self.view["messages"]
        self._push("user", delivery.text if delivery else text, delivery.shown if delivery else [])
        self.view.update(running=True, partial="", activity=_("Sending…"), error="")
        if delivery:
            delivery.commit()
        self._changed()
        try:
            await self._submit()
        except RpcError as exc:
            self.awaited, self.ended = False, True
            self.view["messages"], self._delivery = before, None  # the caller gives the draft back
            self._changed()
            if exc.reason == "not_found":  # resuming is what tells whether the conversation still exists
                try:
                    await self._resume()
                except (ConnectionLost, RpcError):
                    pass
            raise ChatError(GONE if self.view["gone"] else str(exc)) from exc

    async def _submit(self) -> bool:
        """Returns whether Hermes had already finished this request, when it is a repetition."""
        try:
            receipt = await self._call("prompt.submit", dict(self._submission or {}))
            self._submission = self._delivery = None
            self.view["unconfirmed"] = False
            if self.view["running"] and self.view["activity"] in (_("Sending…"), RECONNECTING):
                self.view["activity"] = _("Queued…")
            self._changed()
            return bool((receipt or {}).get("outcome"))
        except ConnectionLost:
            self.view.update(unconfirmed=True, activity=RECONNECTING)
            self._changed()
            return False
        except RpcError:
            self._submission = None
            self.view.update(running=False, unconfirmed=False, activity="")
            raise

    def abandon(self, reason: str) -> None:
        """Gives up waiting. The turn may continue on the server."""
        self._submission = self._delivery = None
        self.view.update(running=False, unconfirmed=False, partial="", activity="", prompt=None, error=reason)
        self._end(reason, False)
        self._changed()

    def _end(self, text: str, ok: bool, *, announce: bool = True) -> None:
        self.ended = True
        if announce:
            self._finished(text, ok)
        self.awaited = False

    async def set_model(self, provider: str, model: str, confirm: str = "") -> dict[str, Any]:
        """Asks for the change in this conversation only and returns the server's answer, which may be a request for
        confirmation.

        It does not produce a turn. The view only changes with what the server states; without an answer, the model is
        read again."""
        try:
            if not self.view["session_id"]:
                await self._create()
            else:
                await self._resume()  # another interface may have changed the conversation
        except (ConnectionLost, RpcError) as exc:
            raise ChatError(_("The model was not changed. {reason}").format(reason=self._why(exc))) from exc
        view = self.view
        if view["running"]:
            raise ChatError(_("Wait for the current reply before changing the model"))
        try:
            receipt = await self._call("session.mutate", {
                "session_id": self.view["session_id"], "request_id": uuid.uuid4().hex, "operation": "model",
                "expected_revision": self._revision, "expected_generation": self._generation,
                "payload": {"model": model, "provider": provider, **({"confirm": confirm} if confirm else {})}})
        except RpcError as exc:
            raise ChatError(_("The model was not changed. {reason}").format(reason=self._why(exc))) from exc
        except ConnectionLost as exc:
            if self.view is not view:
                raise ChatError(_("The chat was closed before Hermes confirmed the change")) from exc
            view.update(model="", provider="")
            self._changed()
            try:
                await self._resume()
            except (ConnectionLost, RpcError):
                raise ChatError(_("The connection was lost before Hermes confirmed the change. The model in use will be read again after reconnecting")) from exc
            raise ChatError(_("Hermes did not confirm the change in time. The model shown was just read again")) from exc
        receipt = receipt if isinstance(receipt, dict) else {}
        if not receipt.get("status") and self.view is view:
            self._revision, self._generation = int(receipt.get("revision") or 0), int(receipt.get("execution_generation") or 0)
            self._using(receipt)
            self._changed()
        return receipt

    @staticmethod
    def _why(exc: Exception) -> str:
        if isinstance(exc, ConnectionLost):
            return _("No real-time connection to Hermes")
        reason = getattr(exc, "reason", "")
        if reason in ("revision_conflict", "stale_generation", "admission_conflict"):
            return _("The conversation changed while the request was being made. Try again")
        if reason == "session_busy":
            return _("The conversation is busy. Try again in a moment")
        if reason == "permission_denied":
            return _("This login does not have permission")
        if reason == "not_found":
            return _("This conversation no longer exists on the server")
        if getattr(exc, "code", 0) == -32601 or reason == "method_not_found":
            return _("This Hermes cannot change the model from the widget. Update it")
        return _("Response from Hermes: {detail}").format(detail=scrub(exc, 300))

    def _using(self, info: Any) -> None:
        """Keeps the model reported by the server. ``info`` brings much more, which is of no interest here."""
        if isinstance(info, dict) and info.get("model"):
            choice = project_choice(info)
            if not choice["provider"] and choice["model"] == self.view["model"]:
                return
            self.view.update(choice)

    async def _create(self) -> None:
        self._attach(await self._call("session.create", {
            "source": "tui", "client": {"name": "hermes-companion", "version": __version__}}))

    async def interrupt(self) -> None:
        if self.view["running"] and self._generation:
            await self._guard("session.interrupt", {"execution_generation": self._generation})

    async def answer(self, prompt_id: str, value: str) -> None:
        prompt = self.view["prompt"]
        if not prompt or prompt["id"] != prompt_id:
            raise ChatError(_("This question was already closed"))
        base = {"execution_generation": prompt["generation"], "prompt_id": prompt_id}
        if prompt["kind"] == "approval":
            if value not in prompt["choices"]:
                raise ChatError(_("Invalid answer"))
            await self._guard("approval.respond", {**base, "choice": value})
        else:
            await self._guard("clarify.respond", {**base, "answer": value})
        if self.view["prompt"] is prompt:
            self.view["prompt"] = None
            self._changed()

    async def _guard(self, method: str, params: dict[str, Any]) -> None:
        try:
            await self._call(method, {"session_id": self.view["session_id"], **params})
        except (ConnectionLost, RpcError) as exc:
            raise ChatError(str(exc)) from exc

    # ── connection cycle ──────────────────────────────────────────────────────────────────

    def disconnected(self) -> None:
        self._subscription = ""

    async def reconnected(self) -> None:
        """Reattaches the session and recovers what happened while the connection was down."""
        if not self.view["session_id"] or not self.view["can_send"]:
            return
        was_running, epoch, seq = self.view["running"], self._epoch, self._seq
        try:
            snapshot = await self._resume()
        except RpcError:
            if self.view["gone"]:  # the conversation is over; the connection is still good
                return
            raise
        if not was_running:
            return
        replayed = False
        if epoch and epoch == self._epoch:
            window = await self._call("session.events.since", {
                "session_id": self.view["session_id"], "last_sequence": seq, "replay_epoch": epoch})
            if not window.get("snapshot_required") and not window.get("truncated"):
                self._seq, replayed = seq, True
                for event in window.get("events") or []:
                    self.handle(event)
        finished = not snapshot.get("running")
        if self._submission:  # not even the events showed the end: it may not have arrived
            try:
                finished = await self._submit()
            except RpcError as exc:
                self._refused(str(exc))
                return
        if finished and not replayed:
            self.view.update(messages=await self._load(self.view["session_id"]), running=False, partial="",
                             activity="", prompt=None)
            self._end(self._last_reply(), True)
            self._changed()

    def _refused(self, reason: str) -> None:
        """Hermes refused, after reconnecting, a sending that was without confirmation."""
        self.view["error"] = reason
        self._end(reason, False, announce=self.awaited)  # in the widget, the error already appears in the conversation
        if self._delivery:
            if self.view["messages"] and self.view["messages"][-1]["role"] == "user":
                self.view["messages"] = self.view["messages"][:-1]
            self._returned(self._delivery)
        self._delivery = None
        self._changed()

    async def _resume(self) -> dict[str, Any]:
        view = self.view
        try:
            snapshot = await self._call("session.resume", {"session_id": view["session_id"], "omit_messages": True})
        except RpcError as exc:
            if exc.reason == "not_found" and self.view is view:
                self._vanished()
            raise
        self._attach(snapshot)
        return snapshot

    def _vanished(self) -> None:
        """The conversation no longer exists on the server. What was already read stays in view; insisting is no use."""
        self._subscription, self._submission = "", None
        self.view.update(gone=True, can_send=False, running=False, unconfirmed=False, partial="", activity="", prompt=None)
        self._refused(GONE)

    def _attach(self, snap: dict[str, Any]) -> None:
        self.view["session_id"] = str(snap["session_id"])
        self._subscription = str(snap.get("subscription_id") or "")
        self._epoch = str(snap.get("replay_epoch") or "")
        self._seq = int(snap.get("last_sequence") or 0)
        self._generation = int(snap.get("execution_generation") or 0)
        self._revision = int(snap.get("revision") or 0)
        self._using(snap.get("info"))
        if snap.get("running"):
            self.view.update(running=True, activity=self.view["activity"] or _("Working…"))
        prompts = [p for p in snap.get("prompts") or [] if isinstance(p, dict)]
        self.view["prompt"] = self._prompt(prompts[0]) if prompts else None
        self._changed()

    async def _detach(self) -> None:
        if self._subscription and self.view["session_id"]:
            params = {"session_id": self.view["session_id"], "subscription_id": self._subscription}
            self._subscription = ""
            try:
                await self._call("session.detach", params)
            except (ConnectionLost, RpcError):
                pass

    def _reset(self, view: dict[str, Any]) -> None:
        self.view, self._submission, self._delivery = view, None, None
        self._generation = self._revision = self._seq = 0
        self._subscription = self._epoch = ""
        self.awaited = False
        self._changed()

    # ── events ────────────────────────────────────────────────────────────────────────────

    def handle(self, event: dict[str, Any]) -> None:
        if not self.view["session_id"] or event.get("session_id") != self.view["session_id"]:
            return
        seq = event.get("seq")
        if isinstance(seq, int):
            if event.get("replay_epoch") == self._epoch and seq <= self._seq:
                return  # already seen
            self._seq, self._epoch = seq, str(event.get("replay_epoch") or self._epoch)
        kind, p = str(event.get("type") or ""), event.get("payload")
        p = p if isinstance(p, dict) else {}
        if isinstance(event.get("execution_generation"), int):
            self._generation = event["execution_generation"]
        v = self.view
        if kind == "message.start":
            v.update(running=True, partial="", activity=_("Thinking…"), error="")
            text, attachments = split(str(p.get("user_text") or "").strip())
            last = v["messages"][-1] if v["messages"] else None
            if p.get("user_submission_id") != self._mine or not self._mine:
                attachments += [a for ref in p.get("user_attachment_refs") or [] for a in split(str(ref))[1]]
                if (text or attachments) and not (last and last["role"] == "user" and last["text"] == text):
                    self._push("user", text, attachments)  # a turn started by another client in the same session
        elif kind == "message.delta":
            chunk = p.get("text")
            v["partial"] = (v["partial"] + (chunk if isinstance(chunk, str) else "\n\n")).lstrip("\n")[-20000:]
            v["activity"] = _("Replying…")
        elif kind == "tool.start":
            detail = str(p.get("context") or p.get("preview") or "")[:120]
            v["activity"] = f"{p.get('name') or _('tool')}: {detail}" if detail else str(p.get("name") or "")
        elif kind == "tool.complete":
            v["activity"] = _("Thinking…")
        elif kind in ("approval.request", "clarify.request"):
            v["prompt"] = self._prompt(p)
            self._asked(v["prompt"])
        elif kind in ("approval.settled", "clarify.settled", "approval.cancelled"):
            if not v["prompt"] or p.get("prompt_id") in (None, v["prompt"]["id"]):
                v["prompt"] = None
        elif kind == "message.complete":
            self._complete(p)
        elif kind == "session.info":
            before = v["model"], v["provider"]
            self._using(p)
            if before == (v["model"], v["provider"]):
                return
        elif kind == "session.updated" and p.get("operation") == "model":
            if p.get("status"):  # a change requested in another interface during the reply, and that the server did not apply
                v["error"] = _("Hermes did not change the model to {model}").format(model=clip(p.get("target_model"), 80) or "?")
            else:
                self._using(p)
        elif kind == "error":
            v["error"] = str(p.get("message") or p.get("text") or _("Session error"))[:500]
        else:
            return
        self._changed()

    def _complete(self, p: dict[str, Any]) -> None:
        v = self.view
        status = str(p.get("status") or "complete")
        text = (p.get("text") if isinstance(p.get("text"), str) else "") or v["partial"]
        if text.strip():
            self._push("assistant", text.strip())
        v.update(running=False, partial="", activity="", prompt=None, unconfirmed=False)
        self._submission = self._delivery = None
        ok = status == "complete"
        if status == "interrupted":
            v["error"] = _("Reply interrupted")
        elif not ok:
            v["error"] = str(p.get("error") or p.get("warning") or _("The turn ended with an error"))[:500]
        self._end(text.strip() if ok else v["error"], ok, announce=status != "interrupted")

    @staticmethod
    def _prompt(p: dict[str, Any]) -> dict[str, Any]:
        approval = p.get("kind") == "approval"
        offered = [str(c) for c in p.get("choices") or []]
        return {
            "kind": "approval" if approval else "clarify", "id": str(p.get("prompt_id") or ""),
            "generation": int(p.get("execution_generation") or 0),
            "text": str(p.get("description") if approval else p.get("question") or "")[:1000],
            "command": str(p.get("command") or "")[:4000] if approval else "",
            "choices": [c for c in CHOICES if c in offered] if approval else offered,
            "deadline": float(p.get("deadline_at") or 0),
        }

    def _push(self, role: str, text: str, attachments: list[dict[str, Any]] | None = None) -> None:
        row = {"role": role, "text": text, "ts": time.time(), **({"attachments": attachments} if attachments else {})}
        self.view["messages"] = [*self.view["messages"], row][-MAX_MESSAGES:]

    def _last_reply(self) -> str:
        return next((m["text"] for m in reversed(self.view["messages"]) if m["role"] == "assistant"), "")
