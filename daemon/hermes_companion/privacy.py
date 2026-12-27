"""Privacy mode: decides whether it is active and what may leave the service while it is.

The filter lives here, and not in the interface, so that it holds at once for all instances of the widget and for the
notifications. The full state remains in the engine: readings, chat and cache do not stop.
"""

from __future__ import annotations

from typing import Any

from .attach import Draft
from .chat import empty_view
from .config import Config
from .i18n import _

#: Each group has the option ``privacy_show_<group>``. Everything starts hidden.
GROUPS = ("account", "services", "tasks", "sessions", "chat", "usage")
ACTIVITY_GROUP = {"cron": "tasks", "session": "sessions", "reply": "sessions"}
HIDDEN_TEXT = _("Hidden by privacy mode")


class Privacy:
    def __init__(self, config: Config):
        self.config = config
        self.detector: dict[str, Any] = {"state": "off", "error": ""}
        self.shortcut = ""
        self._captures: dict[int, str] = {}
        self._revealed: set[int] = set()
        #: Stays true for a moment after the capture, and while it is not known whether it ended.
        self.capturing = False

    # ── state ─────────────────────────────────────────────────────────────────────────────

    @property
    def active(self) -> bool:
        return self.config.privacy_manual or self._automatic

    @property
    def _automatic(self) -> bool:
        # ``starting``: until the first answer it is not known whether a recording is already in progress.
        return self.config.privacy_auto and (self.capturing or self.detector["state"] == "starting")

    @property
    def hidden(self) -> tuple[str, ...]:
        return tuple(g for g in GROUPS if not getattr(self.config, f"privacy_show_{g}")) if self.active else ()

    def view(self) -> dict[str, Any]:
        return {"active": self.active, "manual": self.config.privacy_manual, "auto": self.config.privacy_auto,
                "capturing": self.config.privacy_auto and self.capturing, "detector": self.detector["state"],
                "detector_error": self.detector["error"], "hidden": list(self.hidden), "shortcut": self.shortcut,
                "apps": sorted({a[:60] for a in self._captures.values() if a})}

    def observe(self, status: dict[str, Any]) -> bool:
        """Records what the detector saw. Returns whether the capture ended and the mode can be turned off."""
        self.detector = {"state": status["state"], "error": status["error"]}
        if status["state"] in ("starting", "unavailable"):
            return False  # losing the detector in the middle of a recording does not prove that it ended
        self._captures = status["captures"]
        self._revealed &= set(self._captures)
        if set(self._captures) - self._revealed:
            self.capturing = True
            return False
        return self.capturing

    def reveal(self) -> None:
        """An explicit decision of the user: ignores the current captures. A new one hides again."""
        self._revealed = set(self._captures)
        self.capturing = False

    # ── filter ────────────────────────────────────────────────────────────────────────────

    def redact(self, section: str, value: Any) -> Any:
        hidden = self.hidden
        if not hidden:
            return value
        if section == "connection" and "account" in hidden:
            return {**value, "user": "", "error": HIDDEN_TEXT if value["error"] else ""}
        if section == "config" and "account" in hidden:
            return {**value, "url": ""}
        if section in ("status", "memory", "model") and "services" in hidden:
            return {}
        if section == "usage" and "usage" in hidden:
            return {}
        if section == "sessions" and "sessions" in hidden:
            return []
        if section == "cron" and "tasks" in hidden:
            return []
        if section == "tasks":
            if "tasks" in hidden:
                return []
            if "sessions" in hidden:  # the title of a running conversation is the same as in the session list
                return [t if t["source"] == "cron" else {**t, "id": "", "title": HIDDEN_TEXT} for t in value]
        if section == "activity":
            return [row for row in value if ACTIVITY_GROUP.get(row["kind"], "services") not in hidden]
        if section == "chat" and "chat" in hidden:
            # Only the fact that there is a question stays visible: without that the work would be stuck.
            waiting = {"kind": "hidden", "id": "", "generation": 0, "text": "", "command": "", "choices": [], "deadline": 0.0}
            return {**empty_view(), "can_send": False, "prompt": waiting if value.get("prompt") else None}
        if section == "draft":
            if "chat" in hidden:  # neither the name, nor the thumbnail, nor the copied text
                return Draft().view()
            if "account" in hidden and value["outcome"]["error"]:  # a network error mentions the server
                return {**value, "outcome": {**value["outcome"], "error": HIDDEN_TEXT}}
        return value

    def runner_item(self, item: dict[str, Any]) -> dict[str, Any]:
        """A KRunner item: ``safe`` is what to show in place of the text when ``about`` is hidden."""
        return {**item, "text": item["safe"], "sub": item["safe_sub"]} if item["about"] in self.hidden else item

    def notification(self, about: str, title: str, text: str, icon: str, urgent: bool,
                     ref: str = "") -> tuple[str, str, str, bool, str, str]:
        """``about`` is the group of the content. Empty in the result: the notice is generic and may stay on the
        screen."""
        if about not in self.hidden:
            return title, text, icon, urgent, about, ref
        return (_("Hermes needs your attention") if urgent else _("News from Hermes"),
                _("Details hidden by privacy mode."), "dialog-messages", urgent, "", "")
