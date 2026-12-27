"""Decides what becomes a notification. No D-Bus here: the sending is injected, which makes testing easier."""

from __future__ import annotations

from typing import Any, Callable

from .i18n import _

#: Runs older than this are not announced when the computer comes back.
MAX_AGE = 24 * 3600
_KEEP = 300

#: title, text, icon, urgent, the privacy group of the content (see ``privacy.GROUPS``) and, optionally, the
#: conversation that a click opens.
Send = Callable[..., None]


class Notifier:
    """Each fact has a stable key, stored on disk: restarting the service does not repeat notifications."""

    def __init__(self, send: Send, seen: list[str] | None = None):
        self.send = send
        self._seen = dict.fromkeys(seen or [])

    @property
    def seen(self) -> list[str]:
        return list(self._seen)

    def once(self, key: str, title: str, text: str, *, icon: str = "dialog-information",
             urgent: bool = False, silent: bool = False, about: str = "services", ref: str = "") -> bool:
        """``silent`` records the fact without notifying: an option turned off or data that already existed before."""
        if key in self._seen:
            return False
        self._seen[key] = None
        while len(self._seen) > _KEEP:
            self._seen.pop(next(iter(self._seen)))
        if not silent:
            self.send(title, text, icon, urgent, about, ref)
        return not silent

    def forget(self, key: str) -> None:
        self._seen.pop(key, None)

    def cron(self, jobs: list[dict[str, Any]], *, now: float, baseline: bool, ok: bool, error: bool) -> list[dict]:
        """Announces finished runs and returns the ones that are new, for the history."""
        fresh = []
        for job in jobs:
            if not job["last_run"] or job["running"]:
                continue
            key = f"cron:{job['id']}:{job['last_run']:.0f}"
            if key in self._seen:
                continue
            failed = job["last_status"] not in ("ok", "success", "")
            silent = baseline or now - job["last_run"] > MAX_AGE or not (error if failed else ok)
            self.once(key, _("Task failed") if failed else _("Task completed"),
                      f"{job['name']}: {job['last_error']}" if failed and job["last_error"] else job["name"],
                      icon="dialog-error" if failed else "dialog-ok", silent=silent, about="tasks")
            if not baseline:
                fresh.append(job)
        return fresh
