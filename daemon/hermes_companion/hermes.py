"""Client for the administrative API of Hermes.

The only module that knows the routes and formats of the server. Each reading is reduced to the fields that the
interface shows: system prompts, paths and settings never leave this module.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Iterator
from urllib.parse import quote, urlencode

from . import attach
from .attach import AttachError, Item, split, tidy
from .auth import Auth, SignedOut
from .i18n import _
from .net import BaseUrl, Cancel, HttpError, NetError, Response, request, upload

#: Validity of ``fire_claim`` in Hermes (``cron/constants.py``): beyond this the run has died.
CRON_CLAIM_TTL = 300
#: Origins of sessions local to the Gateway, which accept messages from this widget.
LOCAL_SOURCES = frozenset({"local", "tui", "gui", "cli", "acp", "tool", "oneshot"})

#: An id that started with ``--`` or had spaces would be read by Hermes as an option of the ``/model`` command.
MODEL_ID, PROVIDER_ID = re.compile(r"[^\s-]\S{0,199}"), re.compile(r"[^\s-][^\r\n]{0,199}")
ADDRESS = re.compile(r"\w+://[^\s)]+|\[[0-9a-f:]+\][^\s)]*|\b\d{1,3}(?:\.\d{1,3}){3}\b[^\s)]*|\b[\w.-]+:\d{2,5}\b[^\s)]*", re.I)
SECRET = re.compile(r"\b(?:sk|pk|key|token|bearer)\b[-_=: ]+\S{8,}|\b[A-Za-z0-9_-]{32,}\b", re.I)


class HermesApi:
    def __init__(self, base: BaseUrl, auth: Auth):
        self.base, self.auth = base, auth
        self._sessions_etag = ""

    async def _call(self, method: str, path: str, *, body: Any = None,
                    headers: dict[str, str] | None = None) -> Response:
        return await self._authed(lambda auth: request(self.base, method, path, body=body, headers={**(headers or {}), **auth}))

    async def _authed(self, run: Callable[[dict[str, str]], Response]) -> Response:
        """``run`` executes in another thread, and a second time if the token was refused."""
        token = await self.auth.bearer()
        for attempt in (0, 1):
            try:
                return await asyncio.to_thread(run, {"Authorization": f"Bearer {token}"})
            except HttpError as exc:
                if exc.status != 401:
                    raise
                if attempt:
                    raise SignedOut(expired=True) from exc
                token = await self.auth.bearer(rejected=token)
        raise AssertionError("unreachable")

    async def status(self) -> dict[str, Any]:
        """Also answers without a login, with fewer fields."""
        try:
            res = await self._call("GET", "/api/status")
        except SignedOut:
            res = await asyncio.to_thread(request, self.base, "GET", "/api/status")
        return project_status(_dict(res.data))

    async def sessions(self, limit: int = 30) -> list[dict[str, Any]] | None:
        """``None`` when nothing changed since the last reading (ETag)."""
        query = urlencode({"limit": limit, "order": "recent", "min_messages": 1})
        res = await self._call("GET", f"/api/sessions?{query}",
                               headers={"If-None-Match": self._sessions_etag} if self._sessions_etag else {})
        if res.status == 304:
            return None
        rows = [project_session(r) for r in _rows(_dict(res.data).get("sessions"))]
        self._sessions_etag = res.headers.get("etag", "")
        return rows

    def forget_etag(self) -> None:
        self._sessions_etag = ""

    async def messages(self, session_id: str, limit: int = 40) -> list[dict[str, Any]]:
        query = urlencode({"limit": limit, "order": "latest", "inline_images": "false", "tool_preview_chars": 200})
        res = await self._call("GET", f"/api/sessions/{quote(session_id, safe='')}/messages?{query}")
        return project_messages(_rows(_dict(res.data).get("messages")))

    async def search(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Text search in the Hermes database (SQLite FTS). It does not go through the language model."""
        res = await self._call("GET", f"/api/sessions/search?{urlencode({'q': query, 'limit': int(limit)})}")
        hits = [project_hit(r) for r in _rows(_dict(res.data).get("results"))]
        return [h for h in hits if h["id"]]

    async def cron_jobs(self) -> list[dict[str, Any]]:
        res = await self._call("GET", "/api/cron/jobs")
        jobs = [project_job(j) for j in _rows(res.data)]
        return sorted(jobs, key=lambda j: (not j["enabled"], j["next_run"] or 9e12, j["name"]))

    async def cron_runs(self, job_id: str, limit: int = 10) -> list[dict[str, Any]]:
        res = await self._call("GET", f"/api/cron/jobs/{quote(job_id, safe='')}/runs?limit={int(limit)}")
        return [project_run(r) for r in _rows(_dict(res.data).get("runs"))]

    async def usage(self, days: int) -> dict[str, Any]:
        res = await self._call("GET", f"/api/analytics/usage?days={int(days)}")
        return project_usage(_dict(res.data))

    async def memory(self) -> dict[str, Any]:
        res = await self._call("GET", "/api/memory")
        return project_memory(_dict(res.data))

    async def default_model(self) -> dict[str, str]:
        """The model of whoever did not choose another. This route only reads the settings; ``/api/model/info`` would
        query the provider."""
        res = await self._call("GET", "/api/model/auxiliary")
        return project_choice(_dict(_dict(res.data).get("main")))

    async def model_options(self) -> tuple[list[Provider], dict[str, str]]:
        """What can be chosen, and the server default. Without ``refresh``, it uses the catalogues that Hermes already
        has."""
        res = await self._call("GET", "/api/model/options?explicit_only=1")
        data = _dict(res.data)
        return [p for p in map(project_provider, _rows(data.get("providers"))) if p.models], project_choice(data)

    async def ws_ticket(self) -> str:
        res = await self._call("POST", "/api/auth/ws-ticket", body={})
        return str(_dict(res.data).get("ticket") or "")

    # ── attachments ───────────────────────────────────────────────────────────────────────

    async def upload(self, item: Item, moved: Callable[[int], None], cancel: Cancel) -> None:
        """Sends a file or an image and keeps the receipt in the item. The server receives only the name, never the
        path.

        Without a receipt, the server does not have the file route: ``hermes serve`` only takes files over the
        WebSocket."""
        name = attach.wire_name(item.name)
        if item.kind == "image":
            path, content_type = "/api/chat/image-upload", "application/json"
            before, after = f'{{"data_url":"data:{item.mime};base64,'.encode(), f'","filename":{json.dumps(name)}}}'.encode()
        else:
            path, mark = "/api/chat/file-upload", uuid.uuid4().hex
            content_type = f"multipart/form-data; boundary={mark}"
            before = (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                      "Content-Type: application/octet-stream\r\n\r\n").encode()
            after = f"\r\n--{mark}--\r\n".encode()

        def run(auth: dict[str, str]) -> Response:
            handle, size = item.open()
            encoded = (size + 2) // 3 * 4 if item.kind == "image" else size

            def parts() -> Iterator[bytes]:
                yield before
                sent = 0
                for chunk in attach.read_all(handle, size, item.name):
                    yield base64.b64encode(chunk) if item.kind == "image" else chunk
                    sent += len(chunk)
                    moved(sent)
                yield after

            with handle:
                return upload(self.base, path, parts(), len(before) + encoded + len(after), content_type, headers=auth, cancel=cancel)

        try:
            data = _dict((await self._authed(run)).data)
        except HttpError as exc:
            if exc.status == 404 and item.kind == "file":
                return
            if exc.status == 413:
                raise AttachError(_("{name}: the server refused the file because it is too large").format(name=item.name)) from exc
            if exc.status == 404:
                raise AttachError(_("This Hermes does not accept images. Update it")) from exc
            raise
        receipt = {"path": str(data.get("path") or "")} if item.kind == "image" else {"staged": _dict(data.get("staged_upload"))}
        if not all(receipt.values()):
            raise NetError(_("Hermes did not confirm that it received the attachment"))
        item.arrived(receipt)


# ── projections ──────────────────────────────────────────────────────────────────────────────


def project_status(d: dict[str, Any]) -> dict[str, Any]:
    components = {str(k): str(_dict(v).get("status") or "unknown") for k, v in _dict(d.get("components")).items()}
    platforms = [{"id": str(k), "state": str(_dict(v).get("state") or "unknown"),
                  "error": clip(_dict(v).get("error_message") or _dict(v).get("error_code"), 200)}
                 for k, v in sorted(_dict(d.get("gateway_platforms")).items())]
    return {
        "version": str(d.get("version") or ""), "overall": str(d.get("overall") or "unknown"),
        "gateway_running": bool(d.get("gateway_running")), "gateway_state": str(d.get("gateway_state") or ""),
        "components": components, "platforms": platforms,
        "active_agents": _int(d.get("active_agents")), "active_sessions": _int(d.get("active_sessions")),
        "memory_pressure": str(_dict(d.get("memory")).get("pressure") or "unknown"),
        "disk_pressure": str(_dict(d.get("disk")).get("pressure") or "unknown"),
        "disk_used_percent": _dict(d.get("disk")).get("used_percent"),
        "detailed": "gateway_platforms" in d,
    }


def project_session(r: dict[str, Any]) -> dict[str, Any]:
    source = str(r.get("source") or "")
    preview = tidy(str(r.get("preview") or ""))
    return {
        "id": str(r.get("id") or ""), "title": clip(tidy(str(r.get("title") or "")) or preview or _("Untitled"), 120),
        "preview": clip(preview, 200), "source": source, "model": str(r.get("model") or ""),
        "last_active": _num(r.get("last_active") or r.get("started_at")),
        "messages": _int(r.get("message_count")),
        "tokens": _int(r.get("input_tokens")) + _int(r.get("output_tokens")),
        "cost": _num(r.get("actual_cost_usd") or r.get("estimated_cost_usd")),
        "is_active": bool(r.get("is_active")), "can_send": source in LOCAL_SOURCES,
    }


def project_hit(r: dict[str, Any]) -> dict[str, Any]:
    """A search result: the session and the passage found, already without the ``>>>`` and ``<<<`` highlight marks."""
    session = project_session({**r, "id": r.get("session_id") or r.get("id"),
                               "last_active": r.get("last_active") or r.get("session_started")})
    role = str(r.get("role") or "")
    if role in ("user", "assistant"):
        snippet = re.sub(r">>>|<<<", "", str(r.get("snippet") or ""))
    else:
        # Without ``role`` the match was in the title or in the id, and the "passage" is the preview or a notice. Tool
        # output is not read in the conversation, so it does not appear here either.
        snippet = "" if role else str(r.get("preview") or "")
    snippet = clip(tidy(snippet), 300)
    return {**session, "role": role, "snippet": "" if snippet == session["title"] else snippet}


def project_messages(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only what a person would read: what the user and the agent said, without tool calls."""
    out = []
    for r in rows:
        if r.get("role") not in ("user", "assistant") or r.get("display_kind") == "hidden":
            continue
        text, attachments = _text(r.get("content")).strip(), []
        if r["role"] == "user":
            text, attachments = split(text)
        if text or attachments:
            out.append({"role": r["role"], "text": text[:20000], "ts": _num(r.get("timestamp")),
                        **({"attachments": attachments} if attachments else {})})
    return out


def project_job(j: dict[str, Any]) -> dict[str, Any]:
    claim = _epoch(_dict(j.get("fire_claim")).get("at"))
    return {
        "id": str(j.get("id") or ""), "name": clip(j.get("name") or j.get("prompt") or _("Unnamed"), 120),
        "schedule": str(j.get("schedule_display") or ""), "enabled": bool(j.get("enabled")),
        "state": str(j.get("state") or ""), "next_run": _epoch(j.get("next_run_at")),
        "last_run": _epoch(j.get("last_run_at")), "last_status": str(j.get("last_status") or ""),
        "last_error": clip(j.get("last_error") or j.get("last_delivery_error"), 400),
        "running": bool(claim and time.time() - claim < CRON_CLAIM_TTL),
    }


def project_run(r: dict[str, Any]) -> dict[str, Any]:
    script = r.get("source") == "cron_output"
    status = str(_dict(r.get("execution_outcome")).get("status") or "")
    if not status and r.get("is_active"):
        status = "running"
    return {
        "id": str(r.get("id") or ""), "title": clip(r.get("title"), 120), "status": status,
        "started": _num(r.get("started_at")), "ended": _num(r.get("ended_at")),
        "tokens": _int(r.get("input_tokens")) + _int(r.get("output_tokens")),
        "preview": clip(r.get("preview"), 400) if script else "",
        "session_id": "" if script else str(r.get("id") or ""),
    }


def project_usage(d: dict[str, Any]) -> dict[str, Any]:
    def row(r: dict[str, Any]) -> dict[str, Any]:
        cost = _num(r.get("actual_cost")) or _num(r.get("estimated_cost"))
        return {"input": _int(r.get("input_tokens")), "output": _int(r.get("output_tokens")), "cost": cost,
                "sessions": _int(r.get("sessions")), "calls": _int(r.get("api_calls"))}

    t = _dict(d.get("totals"))
    daily = [{"day": str(r.get("day") or ""), **row(r)} for r in _rows(d.get("daily"))]
    models = [{"model": str(r.get("model") or ""), **row(r)} for r in _rows(d.get("by_model"))]
    models.sort(key=lambda m: m["input"] + m["output"], reverse=True)
    return {
        "days": _int(d.get("period_days")), "daily": sorted(daily, key=lambda r: r["day"]), "models": models[:12],
        "totals": {"input": _int(t.get("total_input")), "output": _int(t.get("total_output")),
                   "cache_read": _int(t.get("total_cache_read")), "sessions": _int(t.get("total_sessions")),
                   "calls": _int(t.get("total_api_calls")),
                   "cost": _num(t.get("total_actual_cost")) or _num(t.get("total_estimated_cost")),
                   "cost_is_estimate": not _num(t.get("total_actual_cost"))},
    }


def project_memory(d: dict[str, Any]) -> dict[str, Any]:
    active = str(d.get("active") or "")
    row = next((r for r in _rows(d.get("providers")) if r.get("name") == active), {})
    return {"active": active, "status": str(row.get("status") or ("" if active else "builtin"))}


@dataclass(frozen=True)
class Provider:
    """``slug`` and ``aliases`` stay in the service: those of a self-hosted server may contain its address."""
    slug: str
    aliases: frozenset[str]
    name: str
    note: str
    models: tuple[dict[str, Any], ...]

    @property
    def key(self) -> str:
        """How the interface refers to this provider."""
        return hashlib.sha256(self.slug.encode()).hexdigest()[:16]

    def answers_to(self, provider: str) -> bool:
        return provider.strip().lower() in self.aliases

    def offers(self, choice: dict[str, str]) -> str:
        """The model of a ``project_choice``, if it belongs to this provider."""
        same = not choice["provider"] or choice["provider"].lower() in {provider_name(a).lower() for a in self.aliases}
        return choice["model"] if same else ""


def project_provider(r: dict[str, Any]) -> Provider:
    """The server also reports address, key variable and account consumption: none of that leaves this module."""
    slug = str(r.get("slug") or "").strip()
    limit, prices, details = _dict(r.get("limit")), _dict(r.get("pricing")), _dict(r.get("capabilities"))
    names = r["models"] if isinstance(r.get("models"), list) else []
    gone = {str(m) for m in r.get("unavailable_models") or []} | {str(m) for m in limit.get("models") or []}
    models = []
    for name in dict.fromkeys(m for m in names if isinstance(m, str)):
        if not r.get("authenticated", True) or name in gone or not MODEL_ID.fullmatch(name):
            continue
        price = _dict(prices.get(name))
        models.append({"id": name, "input": clip(price.get("input"), 20), "output": clip(price.get("output"), 20),
                       "free": price.get("free") is True, "context": _int(_dict(details.get(name)).get("context_window"))})
    note = scrub(r.get("warning"), 200)
    if limit.get("scope") == "account":
        note = note or _("The usage limit of this account was reached")
    known = {slug, *(str(a) for a in r.get("aliases") or [])}
    return Provider(slug, frozenset(a.strip().lower() for a in known), scrub(r.get("name"), 80) or provider_name(slug), note,
                    tuple(models) if PROVIDER_ID.fullmatch(slug) else ())


def project_choice(r: dict[str, Any]) -> dict[str, str]:
    """Model and provider in use, as they can be shown."""
    return {"model": clip(r.get("model"), 200), "provider": provider_name(r.get("provider"))}


def provider_name(slug: Any) -> str:
    """For display. The identifier of a server without a name is the address itself."""
    text = str(slug or "").strip()
    name = text[7:] if text.lower().startswith("custom:") else text
    return _("custom") if ADDRESS.search(name) or name.lower() == "custom" else clip(name, 80)


def scrub(text: Any, size: int) -> str:
    """A text from the server without addresses or keys."""
    return clip(SECRET.sub("…", ADDRESS.sub("…", str(text or ""))), size)


def _dict(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _rows(v: Any) -> list[dict[str, Any]]:
    return [r for r in v if isinstance(r, dict)] if isinstance(v, list) else []


def _num(v: Any) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def _int(v: Any) -> int:
    return int(_num(v))


def _epoch(v: Any) -> float:
    if not isinstance(v, str) or not v:
        return _num(v)
    try:
        return datetime.fromisoformat(v).timestamp()
    except ValueError:
        return 0.0


def clip(v: Any, size: int) -> str:
    text = re.sub(r"\s+", " ", str(v or "")).strip()
    return text if len(text) <= size else text[:size - 1] + "…"


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # multimodal content: keeps only the text parts
        return "\n".join(str(p.get("text") or "") for p in _rows(content) if p.get("type") in (None, "text"))
    return ""
