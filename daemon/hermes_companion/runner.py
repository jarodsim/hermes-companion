"""What KRunner shows and what happens when an item is chosen. No D-Bus here: ``service`` publishes it.

``match`` only builds items: nothing is sent while typing. Sending and opening happen in ``run``, which KRunner calls
when the user chooses the item.
"""

from __future__ import annotations

import asyncio
import re
import secrets
import time
from typing import Any

from .chat import ChatError
from .engine import SEARCH_MIN, Engine
from .hermes import clip
from .i18n import _
from .privacy import HIDDEN_TEXT

#: The same expression is in ``packaging/*.krunner.desktop``: without the prefix, KRunner does not even call the
#: service.
PREFIX = re.compile(r"(?i)^hermes\s+(?=\S)")
#: In English and in the languages of ``po/``: the word is typed, so it does not depend on the language in use.
SEARCH = re.compile(r"(?i)^(?:sessions?|sess(?:ão|ao|ões|oes))(?:\s+|$)")
#: Wait after the last key before querying the server.
DEBOUNCE = 0.35
SEARCH_WAIT = 10.0
RESULTS = 8
#: Just activated, the service does not know yet whether there is a screen recording, and everything would come out
#: hidden.
DETECTOR_WAIT = 1.0
KEEP = 200
SOURCES = {"local": "Local", "tui": "Terminal", "cli": "Terminal", "gui": "Dashboard", "cron": _("Scheduled job")}

Item = dict[str, Any]


def question(query: str) -> str:
    """The text after the prefix; "" when the query is not for Hermes."""
    query = query.strip()
    found = PREFIX.match(query)
    return query[found.end():] if found else ""


def plain(text: str) -> str:
    """One line, without characters that D-Bus refuses or anything that an interface would take for HTML."""
    text = re.sub(r"[\x00-\x08\x0e-\x1f\x7f\ud800-\udfff]", "", text)
    return " ".join(text.split()).replace("<", "<\u200c")


class Runner:
    def __init__(self, engine: Engine):
        self._engine = engine
        self._turn = 0
        #: Item shown: what to do with it. The number always changes, so that Enter sends the text that was in the
        #: item, and the random prefix prevents an item from before a restart from being mistaken for another.
        self._targets: dict[str, tuple[str, str, str]] = {}
        self._nonce, self._count = secrets.token_hex(4), 0

    async def match(self, query: str) -> list[Item]:
        turn = self._turn = self._turn + 1
        text = question(query)
        if not text:
            return []
        privacy, limit = self._engine.privacy, time.monotonic() + DETECTOR_WAIT
        while privacy.detector["state"] == "starting" and not privacy.config.privacy_manual and time.monotonic() < limit:
            await asyncio.sleep(0.05)
        if turn != self._turn:
            return []
        found = SEARCH.match(text)
        items = await self._sessions(text[found.end():].strip(), turn) if found else self._questions(text)
        # Last: the mode may have been turned on during the search.
        return [self._engine.privacy.runner_item(i) for i in items]

    def _item(self, kind: str, value: str, text: str, sub: str, icon: str, relevance: float, *,
              extra: str = "", about: str = "", safe: str = "") -> Item:
        self._count += 1
        key = f"{kind}-{self._nonce}-{self._count}"
        self._targets[key] = (kind, value, extra)
        while len(self._targets) > KEEP:
            self._targets.pop(next(iter(self._targets)))
        return {"id": key, "text": plain(text), "sub": plain(sub), "icon": icon, "relevance": relevance,
                "about": about, "safe": safe, "safe_sub": plain(sub) if about == "chat" else ""}

    def _note(self, text: str, sub: str = "", *, icon: str = "dialog-information") -> Item:
        return self._item("note", "", text, sub, icon, 0.5)

    def _questions(self, text: str) -> list[Item]:
        engine = self._engine
        why = engine.why_not()
        if why:
            short = {"unconfigured": _("Hermes is not configured"), "signed_out": _("Not signed in to Hermes")}
            return [self._item("blocked", text, short.get(engine.state["connection"]["state"], _("Hermes configuration error")),
                               _("Nothing will be sent"), "dialog-warning", 1.0, extra=why)]
        # KRunner is narrow and cuts the end: what the user needs to know before pressing Enter comes first.
        sub = _("Hermes unreachable: try to send") if engine.state["connection"]["state"] in ("offline", "starting") else _("Announces the reply")
        items = [self._item("ask", text, _("New chat: {question}").format(question=text), sub, "dialog-messages", 1.0, about="chat",
                            safe=_("Ask in a new chat"))]
        chat = engine.chat.view
        if chat["session_id"] and chat["can_send"] and not chat["running"]:
            items.append(self._item("ask", text, _("Continue “{title}”: {question}").format(title=clip(chat["title"] or _("current chat"), 30), question=text), sub,
                                    "mail-replied-symbolic", 0.8, extra=chat["session_id"], about="chat",
                                    safe=_("Continue the chat open in the widget")))
        return items

    async def _sessions(self, term: str, turn: int) -> list[Item]:
        engine = self._engine
        if len(term) < SEARCH_MIN:
            return [self._note(_("Search Hermes sessions"), _("Type at least {count} letters of what you are looking for").format(count=SEARCH_MIN), icon="search")]
        await asyncio.sleep(DEBOUNCE)
        if turn != self._turn:
            return []
        try:
            await engine.until_connected(live=False, timeout=SEARCH_WAIT)
            hits = await engine.search(term, "krunner", RESULTS)
        except ChatError as exc:
            hidden = str(exc) == HIDDEN_TEXT
            return [self._note(_("Sessions hidden by privacy mode") if hidden else str(exc),
                               _("Turn the mode off to search") if hidden else _("The sessions were not searched"),
                               icon="view-private" if hidden else "dialog-warning")]
        if hits is None or turn != self._turn:
            return []
        if not hits:
            return [self._note(_("No conversation found"), _("Search in Hermes sessions"), icon="search")]
        return [self._hit(h, n) for n, h in enumerate(hits)]

    def _hit(self, hit: dict[str, Any], n: int) -> Item:
        source = SOURCES.get(hit["source"], hit["source"].capitalize())
        sub = " · ".join(t for t in (source, "" if hit["can_send"] else _("read-only"), hit["snippet"]) if t)
        return self._item("open", hit["id"], hit["title"], sub, "dialog-messages" if hit["can_send"] else "view-visible",
                          1.0 - n / 100, about="sessions", safe=HIDDEN_TEXT)

    async def run(self, key: str) -> None:
        kind, value, extra = self._targets.get(key, ("lost", "", ""))
        if kind == "ask":
            await self._engine.ask(value, extra)
        elif kind == "open":
            await self._engine.present(value)
        elif kind == "blocked":
            self._engine.not_sent(value, extra)
        elif kind == "lost" and key.startswith(("ask-", "blocked-")):
            self._engine.notifier.send(_("Question not sent to Hermes"), _("The service restarted while KRunner was open. Open KRunner again: the question is in its history."), "dialog-warning", False, "")
