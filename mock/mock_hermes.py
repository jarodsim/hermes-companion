#!/usr/bin/env python3
"""Simulated Hermes, to develop and test without a server, without an account and without model costs.

Reproduces the contract observed in Hermes 1.1.1 (commit 4f198968) for the routes that the widget uses.

    python3 mock/mock_hermes.py            # http://127.0.0.1:9119, any user, password "demo"

Messages with a special effect: "approve" asks for approval, "ask" asks a question, "fail" ends with an error.
To simulate failures:

    curl -X POST http://127.0.0.1:9119/__mock -d '{"down": true}'
    # down, gateway_down, no_ws, drop_ws, expire, cron_finish ("ok" or "error")
    # slow_upload (slow attachments), cut_upload (the connection drops in the middle of the next attachment),
    # no_files (without the file route, as in "hermes serve")
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from websockets.asyncio.server import ServerConnection, serve

REPLY = ("This is a simulated reply. No model was queried.\n\n"
         "- **Streaming** works\n- Tools appear while running\n")
LOGIN = """<!doctype html><meta charset=utf-8><title>Simulated Hermes</title><h1>Simulated Hermes</h1>
<form method=post action="/__login"><input name=username value=demo> <input name=password type=password
placeholder="password: demo" autofocus> <button>Sign in</button></form>"""


MAX_IMAGE, MAX_FILE, FORM_SLACK = 25 * 1024 * 1024, 16 * 1024 * 1024, 64 * 1024
HOME = "/srv/hermes-mock"


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat()


def catalog() -> list[dict[str, Any]]:
    """Providers as in ``/api/model/options``, including what must not reach the interface."""
    def row(slug: str, name: str, models: list[str], **more: Any) -> dict[str, Any]:
        return {"slug": slug, "name": name, "is_current": False, "is_user_defined": False, "models": models, "total_models": len(models),
                "source": "mock", "authenticated": True, "auth_type": "api_key", "key_env": f"{slug.upper()}_API_KEY",
                "aliases": [slug, name.lower()], "capabilities": {m: {"fast": False, "reasoning": True} for m in models}, **more}
    many = [f"{maker}/{family}-{size}{kind}" for maker in ("aurora", "boreal", "cobalt", "dune", "ebony")
            for family in ("prose", "code", "vision", "reasoning") for size in ("mini", "medium", "large") for kind in ("", "-fast", ":free")]
    return [
        row("mock", "Mock provider", ["mock-model", "small-model", "expensive-model", "trains-model-contributor", "refused-model"],
            pricing={"small-model": {"input": "$0.10", "output": "$0.40", "cache": "", "free": False},
                     "expensive-model": {"input": "$30.00", "output": "$150.00", "cache": "$3.00", "free": False}},
            capabilities={"small-model": {"context_window": 200000}, "expensive-model": {"context_window": 1000000}}),
        row("catalogue", "Large catalogue", [*many, "missing-model", "limited-model", "--global"], unavailable_models=["missing-model"],
            limit={"scope": "models", "resets_at": None, "models": ["limited-model"]},
            pricing={m: {"input": "free", "output": "free", "cache": "", "free": True} for m in many if m.endswith(":free")}),
        row("custom:10.1.2.3:11434", "Local (10.1.2.3:11434)", ["local-model"], is_user_defined=True, api_url="http://10.1.2.3:11434/v1",
            aliases=["custom:10.1.2.3:11434", "10.1.2.3:11434"], warning="http://10.1.2.3:11434/v1 answered 401 for sk-mock-secret-123"),
        row("no-login", "No login", ["unreachable-model"], authenticated=False, warning="paste NO_LOGIN_API_KEY to activate"),
    ]


class MockHermes:
    def __init__(self, password: str = "demo", delay: float = 0.04):
        self.password, self.delay = password, delay
        self.requests: list[str] = []  # everything that was requested, for the tests
        self.searches: list[str] = []
        self.model_calls = 0
        self.flags: dict[str, Any] = {"down": False, "gateway_down": False, "no_ws": False, "slow_upload": False,
                                      "cut_upload": False, "no_files": False, "no_models": False,
                                      # The connection drops before or after the model change takes effect; or the
                                      # server defers it.
                                      "cut_switch": False, "cut_switched": False, "defer_switch": False}
        self.default = {"model": "mock-model", "provider": "mock"}  # the ``config.yaml``: nothing here changes it
        self.switches: dict[str, dict[str, Any]] = {}
        #: What was received: path on the server, name given by the client and content.
        self.uploads: dict[str, tuple[str, bytes]] = {}
        self.frames: list[str] = []  # requests received over the WebSocket, without the content of the files
        self.access: set[str] = set()
        self.refresh: dict[str, str] = {}
        self.logins: set[str] = set()
        self.tickets: set[str] = set()
        self.pending: dict[str, dict[str, str]] = {}
        self.codes: dict[str, str] = {}
        self.sockets: set[ServerConnection] = set()
        self.epoch = uuid.uuid4().hex
        self.admitted: dict[str, tuple[str, dict]] = {}
        self.answers: dict[str, asyncio.Future] = {}
        self.live: dict[str, dict[str, Any]] = {}
        self.port = 0
        self._servers: list[Any] = []
        self._turns: set[asyncio.Task] = set()
        self._seed()

    def _seed(self) -> None:
        now = time.time()
        rows = [("Review the server backup", "telegram", 900, 14, 18200), ("News summary", "local", 5400, 6, 9400),
                ("Plan the trip", "gui", 86000, 32, 61000), ("Morning summary", "cron", 30000, 2, 2100)]
        self.sessions = {}
        self.messages: dict[str, list[dict]] = {}
        for i, (title, source, ago, count, tokens) in enumerate(rows):
            sid = f"local-mock{i}"
            self.sessions[sid] = {
                "id": sid, "title": title, "preview": f"Preview of {title.lower()}", "source": source, "model": "mock-model",
                "started_at": now - ago - 600, "last_active": now - ago, "ended_at": None, "message_count": count,
                "input_tokens": tokens, "output_tokens": tokens // 6, "estimated_cost_usd": tokens * 4e-6,
                "actual_cost_usd": None, "is_active": ago < 300, "system_prompt": "MUST NEVER REACH THE INTERFACE"}
            self.messages[sid] = [{"role": "user", "content": f"About: {title}", "timestamp": now - ago - 60},
                                  {"role": "assistant", "content": f"Result of **{title}**.", "timestamp": now - ago}]
        self.jobs = [self._job("manha", "Morning summary", "0 9 * * *", now - 30000, "ok", None, now + 50000),
                     self._job("backup", "Check backup", "every 6h", now - 9000, "error", "Remote disk unreachable", now + 12000),
                     {**self._job("old", "Paused job", "0 0 * * 0", 0, None, None, 0), "enabled": False, "state": "paused"}]

    @staticmethod
    def _job(jid, name, schedule, last, status, error, nxt) -> dict[str, Any]:
        return {"id": jid, "name": name, "prompt": "prompt", "schedule_display": schedule, "enabled": True, "state": "scheduled",
                "next_run_at": iso(nxt) if nxt else None, "last_run_at": iso(last) if last else None, "last_status": status,
                "last_error": error, "last_delivery_error": None, "fire_claim": None, "profile": "default"}

    # ── server ────────────────────────────────────────────────────────────────────────────

    async def start(self, port: int = 0) -> int:
        self._ws = await serve(self._ws_handler, "127.0.0.1", 0, max_size=None, subprotocols=["hermes-gateway-v1"],  # type: ignore[list-item]
                               process_request=self._ws_gate)
        http = await asyncio.start_server(self._client, "127.0.0.1", port)
        self.port = http.sockets[0].getsockname()[1]
        self._servers = [http, self._ws]
        return self.port

    async def stop(self) -> None:
        for task in self._turns:
            task.cancel()
        for server in self._servers:
            server.close()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
            lines = head.decode("latin-1").split("\r\n")
            method, target, _ = lines[0].split(" ", 2)
            headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:]) if k}
            if self.flags["down"] and target != "/__mock":
                return
            if target.split("?")[0] == "/api/ws":
                await self._tunnel(head, reader, writer)
                return
            size = int(headers.get("content-length") or 0)
            if target == "/api/chat/file-upload" and size > MAX_FILE + FORM_SLACK and not self.flags["no_files"]:
                self.requests.append(f"{method} {target}")
                status, extra, data = 413, [], {"detail": "Upload request is too large"}  # without reading the body
            else:
                body = await (self._slow_body(reader, size) if target.endswith("-upload") else reader.readexactly(size))
                status, extra, data = self._route(method, target, headers, body)
            raw = data.encode() if isinstance(data, str) else json.dumps(data).encode() if data is not None else b""
            kind = "text/html; charset=utf-8" if isinstance(data, str) else "application/json"
            out = [f"HTTP/1.1 {status} X", f"Content-Length: {len(raw)}", f"Content-Type: {kind}", "Connection: close"]
            writer.write(("\r\n".join(out + [f"{k}: {v}" for k, v in extra]) + "\r\n\r\n").encode() + raw)
            await writer.drain()
        except (OSError, asyncio.IncompleteReadError, TimeoutError, ValueError):
            pass
        finally:
            writer.close()

    async def _slow_body(self, reader: asyncio.StreamReader, size: int) -> bytes:
        parts, left = [], size
        while left:
            parts.append(await reader.readexactly(min(left, 65536)))
            left -= len(parts[-1])
            if self.flags["cut_upload"] and left < size / 2:
                self.flags["cut_upload"] = False
                raise OSError("simulated drop")
            if self.flags["slow_upload"]:
                await asyncio.sleep(0.05)
        return b"".join(parts)

    async def _tunnel(self, head: bytes, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Hands the connection to the internal WebSocket server, so that everything stays on a single port."""
        up_r, up_w = await asyncio.open_connection(*self._ws.sockets[0].getsockname()[:2])
        up_w.write(head)

        async def pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
            try:
                while data := await src.read(65536):
                    dst.write(data)
                    await dst.drain()
            except OSError:
                pass
            finally:
                dst.close()
        await asyncio.gather(pump(reader, up_w), pump(up_r, writer))

    # ── REST ──────────────────────────────────────────────────────────────────────────────

    def _route(self, method: str, target: str, headers: dict[str, str], raw: bytes):
        url = urlsplit(target)
        path, query = url.path, {k: v[0] for k, v in parse_qs(url.query).items()}
        self.requests.append(f"{method} {path}")
        body: dict[str, Any] = {}
        if raw and path not in ("/__login", "/api/chat/file-upload", "/api/chat/image-upload"):
            body = json.loads(raw)
        if path == "/__mock":
            return 200, [], self.control(body)
        if path == "/api/status":
            return 200, [], self._status(self._authed(headers))
        if path == "/auth/native/authorize":
            broker = secrets.token_urlsafe(16)
            self.pending[broker] = query
            return 302, [("Location", "/login"), ("Set-Cookie", f"broker={broker}; HttpOnly; Path=/")], None
        if path == "/login":
            return 200, [], LOGIN
        if path == "/__login":
            form = {k: v[0] for k, v in parse_qs(raw.decode()).items()}
            return self._password(form, headers, page=True)
        if path == "/auth/password-login":
            return self._password(body, headers, page=False)
        if path == "/auth/native/token":
            digest = base64.urlsafe_b64encode(hashlib.sha256(str(body.get("code_verifier")).encode()).digest())
            if self.codes.pop(str(body.get("code")), None) != digest.rstrip(b"=").decode():
                return 400, [], {"detail": "Invalid or expired authorization code."}
            return self._tokens(uuid.uuid4().hex)
        if path == "/auth/native/refresh":
            login = self.refresh.pop(str(body.get("refresh_token")), None)  # rotation: each token is valid once
            if not login:
                return 401, [], {"error": "session_expired", "detail": "Refresh token expired or invalid; start a new sign-in."}
            return self._tokens(login)
        if path == "/auth/native/logout":
            known = body.get("login_id") in self.logins
            self.logins.discard(body.get("login_id"))
            if known:
                self.access.clear(), self.refresh.clear()
            return 200, [], {"revoked": known}
        if not self._authed(headers):
            return 401, [], {"error": "unauthenticated", "detail": "Unauthorized", "reason": "no_cookie", "login_url": "/login"}
        if path == "/api/chat/image-upload":
            return self._image_upload(json.loads(raw))
        if path == "/api/chat/file-upload" and not self.flags["no_files"]:
            return self._file_upload(headers, raw)
        return self._private(method, path, query, headers)

    def _image_upload(self, body: dict[str, Any]):
        head, _, data = body["data_url"].partition(",")
        content = base64.b64decode(data, validate=True)
        if len(content) > MAX_IMAGE:
            return 413, [], {"detail": "Image is too large; cap is 25 MiB"}
        path = f"{HOME}/cache/images/dashboard_{datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(4)}_{self._safe(body['filename'])}"
        self.uploads[path] = (body["filename"], content)
        return 200, [], {"ok": True, "path": path, "name": body["filename"], "bytes": len(content),
                         "mime_type": head.removeprefix("data:").removesuffix(";base64")}

    def _file_upload(self, headers: dict[str, str], raw: bytes):
        mark = headers["content-type"].partition("boundary=")[2].encode()
        part = raw.split(b"--" + mark)[1]
        head, _, content = part.removeprefix(b"\r\n").partition(b"\r\n\r\n")
        content = content.removesuffix(b"\r\n")
        name = re.search(r'name="file"; filename="([^"]*)"', head.decode())[1]
        if len(content) > MAX_FILE:
            return 413, [], {"detail": "File is too large; cap is 16 MiB"}
        path = f"{HOME}/uploads/web-{secrets.token_hex(8)}-{self._safe(name)}"
        self.uploads[path] = (name, content)
        return 200, [], {"ok": True, "path": path, "size": len(content),
                         "staged_upload": {"install_id": "mock", "path": path, "profile_home": HOME}}

    @staticmethod
    def _safe(name: str) -> str:
        return re.sub(r"[^A-Za-z0-9._-]+", "-", name)

    def _private(self, method: str, path: str, query: dict[str, str], headers: dict[str, str]):
        parts = path.strip("/").split("/")
        if path == "/api/auth/ws-ticket" and method == "POST":
            ticket = secrets.token_urlsafe(16)
            self.tickets.add(ticket)
            return 200, [], {"ticket": ticket, "ttl_seconds": 30}
        if path == "/api/sessions":
            rows = [{k: v for k, v in r.items() if k[0] != "_"} for r in self.sessions.values()]
            rows = sorted(rows, key=lambda r: -r["last_active"])[:int(query.get("limit", 20))]
            data = {"sessions": rows, "total": len(self.sessions), "limit": 20, "offset": 0, "storage": {}}
            etag = f'"{hashlib.sha256(json.dumps(data).encode()).hexdigest()}"'
            if headers.get("if-none-match") == etag:
                return 304, [("ETag", etag)], None
            return 200, [("ETag", etag)], data
        if path == "/api/sessions/search":
            self.searches.append(query.get("q", ""))
            return 200, [], {"results": self._search(query.get("q", ""), int(query.get("limit", 20)))}
        if len(parts) == 4 and parts[1] == "sessions" and parts[3] == "messages":
            if parts[2] not in self.messages:
                return 404, [], {"detail": "Session not found"}
            return 200, [], {"session_id": parts[2], "messages": self.messages[parts[2]][-int(query.get("limit", 500)):]}
        if path == "/api/cron/jobs":
            return 200, [], self.jobs
        if len(parts) == 5 and parts[1] == "cron" and parts[4] == "runs":
            job = next((j for j in self.jobs if j["id"] == parts[3]), None)
            if not job:
                return 404, [], {"detail": "Job not found"}
            started = time.time() - 30000
            return 200, [], {"limit": 10, "runs": [
                {"id": "local-mock3", "source": "cron", "title": job["name"], "started_at": started, "ended_at": started + 8,
                 "input_tokens": 1800, "output_tokens": 300, "execution_outcome": {"status": "completed"}},
                {"id": "cron_output:x:exec:1", "source": "cron_output", "title": "Failed: timed out", "preview": "timeout after 60 s",
                 "started_at": started - 86400, "ended_at": started - 86400, "input_tokens": 0, "output_tokens": 0}]}
        if path == "/api/analytics/usage":
            return 200, [], self._usage(int(query.get("days", 30)))
        if path == "/api/model/auxiliary" and not self.flags["no_models"]:
            return 200, [], {"tasks": [{"task": "vision", "provider": "auto", "model": "", "base_url": "http://10.1.2.3:11434/v1"}],
                             "main": self.default}
        if path == "/api/model/options" and not self.flags["no_models"]:
            return 200, [], {"providers": catalog(), **self.default}
        if path == "/api/memory":
            return 200, [], {"active": "hindsight", "builtin_files": {"memory": 10, "user": 5}, "providers": [
                {"name": "hindsight", "available": True, "configured": True, "status": "ready", "setup": None, "description": ""}]}
        return 404, [], {"detail": "Not Found"}

    def _search(self, q: str, limit: int) -> list[dict[str, Any]]:
        """In the order of Hermes: id, text of the messages (each word counts as a prefix) and title."""
        if not q.strip():
            return []
        found: dict[str, dict[str, Any]] = {}

        def add(sid: str, snippet: str, role: str | None, last_active: float | None) -> None:
            row = self.sessions[sid]
            if sid not in found and len(found) < max(1, min(limit, 100)):
                found[sid] = {"snippet": snippet, "role": role, "source": row["source"], "model": row["model"],
                              "session_started": row["started_at"], "session_id": sid, "lineage_root": sid, "profile": "default",
                              "is_default_profile": True, "id": sid, "title": row["title"], "started_at": row["started_at"], "ended_at": None,
                              "last_active": row["last_active"], "is_active": False, "message_count": row["message_count"], "tool_call_count": 0,
                              "input_tokens": row["input_tokens"], "output_tokens": row["output_tokens"], "preview": row.get("preview"),
                              "parent_session_id": None, "archived": False}
        for sid, row in self.sessions.items():
            if q.strip() in sid:
                add(sid, row.get("preview") or f"Session ID: {sid}", None, row["last_active"])
        words = [re.compile(r"\b" + re.escape(w.strip('"*')), re.I) for w in q.split() if w.strip('"*')]
        for sid, messages in self.messages.items():
            for m in messages:
                text = m["content"]
                if words and all(w.search(text) for w in words):
                    for w in words:
                        text = re.sub(w.pattern + r"\w*", lambda hit: f">>>{hit[0]}<<<", text, flags=re.I)
                    add(sid, text, m["role"], None)
                    break
        for sid, row in self.sessions.items():
            if q.strip().lower() in (row["title"] or "").lower():
                add(sid, row.get("preview") or f"Session title matched: {q.strip()}", None, row["last_active"])
        return list(found.values())

    def _authed(self, headers: dict[str, str]) -> bool:
        return headers.get("authorization", "").removeprefix("Bearer ") in self.access

    def _password(self, form: dict[str, str], headers: dict[str, str], page: bool):
        broker = headers.get("cookie", "").partition("broker=")[2].split(";")[0]
        want = self.pending.get(broker)
        if form.get("password") != self.password or not want:
            return (200, [], LOGIN) if page else (401, [], {"detail": "Invalid credentials"})
        del self.pending[broker]
        code = secrets.token_urlsafe(16)
        self.codes[code] = want["code_challenge"]
        target = f"{want['redirect_uri']}?{urlencode({'code': code, 'state': want.get('state', '')})}"
        return (302, [("Location", target)], None) if page else (200, [], {"ok": True, "next": target})

    def _tokens(self, login: str):
        access, refresh = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        self.access = {access}
        self.refresh[refresh] = login
        self.logins.add(login)
        return 200, [("X-Hermes-Login-Id", login)], {
            "access_token": access, "refresh_token": refresh, "token_type": "Bearer",
            "expires_at": int(time.time()) + 43200, "provider": "basic", "user_id": "demo"}

    def _status(self, verified: bool) -> dict[str, Any]:
        up = not self.flags["gateway_down"]
        data = {"version": "1.1.1-mock", "release_date": "2026.9.24", "gateway_running": up,
                "gateway_state": "running" if up else "stopped", "auth_required": True, "auth_providers": ["basic"],
                "auth_flows": ["cookie", "native_pkce"], "overall": "ok" if up else "degraded",
                "components": {"gateway": {"status": "ok" if up else "down"}, "dashboard": {"status": "ok"},
                               "storage": {"status": "ok"}, "platforms": {"status": "ok", "configured": 2, "connected": 2}}}
        if verified:
            data |= {"gateway_platforms": {"telegram": {"state": "connected"}, "discord": {"state": "connected"}},
                     "active_agents": len(self.live), "active_sessions": len(self.live),
                     "memory": {"pressure": "ok"}, "disk": {"pressure": "ok", "used_percent": 41.2}}
        return data

    def _usage(self, days: int) -> dict[str, Any]:
        today, daily = datetime.now().date(), []
        for i in range(min(days, 14)):
            tokens = 9000 + (i * 7919) % 42000
            daily.append({"day": str(today - timedelta(days=i)), "input_tokens": tokens, "output_tokens": tokens // 6,
                          "estimated_cost": tokens * 4e-6, "actual_cost": 0, "sessions": 1 + i % 4, "api_calls": 5 + i})
        total_in, total_out = sum(r["input_tokens"] for r in daily), sum(r["output_tokens"] for r in daily)
        cost = sum(r["estimated_cost"] for r in daily)

        def share(name: str, part: float) -> dict[str, Any]:
            return {"model": name, "input_tokens": int(total_in * part), "output_tokens": int(total_out * part),
                    "estimated_cost": cost * part, "sessions": 9, "api_calls": 40}
        return {"daily": daily, "by_model": [share("large-model", .7), share("small-model", .3)], "period_days": days,
                "totals": {"total_input": total_in, "total_output": total_out, "total_cache_read": 5000,
                           "total_estimated_cost": cost, "total_actual_cost": 0, "total_sessions": 18, "total_api_calls": 90}}

    # ── control ───────────────────────────────────────────────────────────────────────────

    def control(self, change: dict[str, Any]) -> dict[str, Any]:
        for key in self.flags:
            if key in change:
                self.flags[key] = bool(change[key])
        if change.get("expire"):
            self.access.clear(), self.refresh.clear()
        if change.get("drop_ws") or self.flags["down"] or self.flags["no_ws"]:
            for ws in list(self.sockets):
                ws.transport.abort()
        if change.get("delete_session") in self.sessions:  # as the Hermes dashboard does
            self.sessions.pop(change["delete_session"])
            self.messages.pop(change["delete_session"], None)
            self.broadcast("sessions.changed")
        if change.get("cron_finish"):
            self.jobs[0] |= {"last_run_at": iso(time.time()), "last_status": change["cron_finish"],
                             "last_error": "Simulated failure" if change["cron_finish"] == "error" else None}
            self.broadcast("cron.changed")
        return dict(self.flags)

    def broadcast(self, kind: str) -> None:
        for ws in list(self.sockets):
            self._spawn(self._push(ws, {"type": kind, "session_id": "", "payload": {}}))

    def _spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._turns.add(task)
        task.add_done_callback(self._turns.discard)

    # ── WebSocket ─────────────────────────────────────────────────────────────────────────

    def _ws_gate(self, ws: ServerConnection, req):
        offered = [p.strip() for p in req.headers.get("Sec-WebSocket-Protocol", "").split(",")]
        ticket = next((p.partition(".")[2] for p in offered if p.startswith("hermes-gateway-ticket.")), "")
        if self.flags["no_ws"] or ticket not in self.tickets:
            return ws.respond(403, "forbidden")
        self.tickets.discard(ticket)
        return None

    async def _push(self, ws: ServerConnection, params: dict[str, Any]) -> None:
        try:
            await ws.send(json.dumps({"jsonrpc": "2.0", "method": "event", "params": params}))
        except Exception:
            pass

    async def _ws_handler(self, ws: ServerConnection) -> None:
        self.sockets.add(ws)
        try:
            await self._push(ws, {"type": "gateway.ready", "payload": {}})
            async for raw in ws:
                msg = json.loads(raw)
                self.requests.append(f"RPC {msg.get('method')}")
                self.frames.append(re.sub(r";base64,[^\"]*", ";base64,…", raw))
                try:
                    if msg["method"] == "session.mutate" and self.flags["cut_switch"]:
                        self.flags["cut_switch"] = False
                        ws.transport.abort()
                        return
                    reply = {"result": self._rpc(msg["method"], msg.get("params") or {})}
                    if msg["method"] == "session.mutate" and self.flags["cut_switched"]:
                        self.flags["cut_switched"] = False
                        ws.transport.abort()
                        return
                except LookupError as exc:
                    reason, detail = str(exc.args[0]), str(exc.args[-1])
                    reply = {"error": {"code": 4001, "message": reason, "data": {"reason": reason, "detail": detail}}}
                await ws.send(json.dumps({"jsonrpc": "2.0", "id": msg["id"], **reply}))
        except Exception:
            pass
        finally:
            self.sockets.discard(ws)

    def _snapshot(self, sid: str) -> dict[str, Any]:
        state, row = self.live.get(sid), self.sessions[sid]
        log = row.setdefault("_log", [])
        return {"session_id": sid, "stored_session_id": sid, "messages": [], "running": bool(state), "replay_epoch": self.epoch,
                "last_sequence": len(log), "subscription_id": uuid.uuid4().hex, "authority_epoch": 1,
                "revision": row.get("_rev", 0), "execution_generation": row.get("_gen", 0), "pending": [],
                "info": {"model": row["model"], "provider": row.get("_provider", "mock"), "lazy": True, "cwd": "/srv/hermes",
                         "credential_hint": "MOCK_API_KEY", "system_prompt": "MUST NEVER REACH THE INTERFACE"},
                "prompts": [state["prompt"]] if state and state.get("prompt") else []}

    def _rpc(self, method: str, p: dict[str, Any]) -> Any:
        sid = p.get("session_id")
        if method == "client.capabilities":
            return {"server_requests": ["approval", "clarify"]}
        if method == "session.list":
            return {"scope": "live", "sessions": [{"session_id": s, "id": s, "title": self.sessions[s]["title"], "source": "tui",
                                                   "started_at": st["since"], "running": True} for s, st in self.live.items()]}
        if method == "session.create":
            if p.get("source") not in ("acp", "cli", "gui", "oneshot", "tool", "tui"):
                raise LookupError("invalid_params")
            sid = f"local-{uuid.uuid4().hex}"
            now = time.time()
            self.sessions[sid] = {"id": sid, "title": None, "source": "local", "started_at": now, "last_active": now,
                                  "message_count": 0, "input_tokens": 0, "output_tokens": 0, "model": self.default["model"]}
            self.messages[sid] = []
            return self._snapshot(sid)
        if sid not in self.sessions:
            raise LookupError("not_found")
        if method == "session.resume":
            return self._snapshot(sid)
        if method == "session.mutate":
            return self._switch(sid, p)
        if method == "session.detach":
            return {"detached": True}
        if method == "session.events.since":
            log = self.sessions[sid].get("_log", [])
            stale = p.get("replay_epoch") != self.epoch
            events = [] if stale else log[int(p.get("last_sequence") or 0):]
            return {"events": events, "last_sequence": len(log), "replay_epoch": self.epoch, "truncated": False,
                    "snapshot_required": stale, "count": len(events)}
        if method == "file.attach":
            if "staged_upload" in p:
                staged = p["staged_upload"]["path"]
                name, content = self.uploads[staged]
                path = f"{HOME}/attachments/{staged.rpartition('/')[2]}"
            else:
                name, content = p["name"], base64.b64decode(p["data_url"].partition(",")[2], validate=True)
                path = f"{HOME}/attachments/{name}"
            self.uploads[path] = (name, content)
            ref = f"`{path}`" if " " in path else path
            return {"attached": True, "path": path, "name": name, "ref_path": path, "ref_text": f"@file:{ref}", "uploaded": True}
        if method == "prompt.submit":
            key, images = p["submission_id"], p.get("attachments")
            if images is not None and (not images or len(images) > 10 or any(
                    set(i) != {"path", "mime"} or not i["path"].startswith(f"{HOME}/cache/images/") for i in images)):
                raise LookupError("invalid_params")
            if key in self.admitted:
                *same, receipt = self.admitted[key]
                if same != [p["text"], images]:
                    raise LookupError("admission_conflict")
                return receipt
            receipt = {"admission_id": uuid.uuid4().hex, "sequence": 1, "status": "queued", "outcome": None}
            self.admitted[key] = (p["text"], images, receipt)
            self._spawn(self._turn(sid, p["text"], key, [i["path"] for i in images or []]))
            return receipt
        state = self.live.get(sid)
        if method in ("session.interrupt", "approval.respond", "clarify.respond"):
            if not state or p.get("execution_generation") != state["generation"]:
                raise LookupError("stale_generation")
            if method == "session.interrupt":
                state["stop"] = True
                return {"execution_generation": state["generation"], "execution_state": "idle"}
            fut = self.answers.pop(p["prompt_id"], None)
            if fut is None:
                return {"status": "already_resolved", "prompt_id": p["prompt_id"]}
            fut.set_result(p.get("choice") or p.get("answer"))
            return {"status": "resolved", "prompt_id": p["prompt_id"]}
        raise LookupError("method_not_found")

    def _switch(self, sid: str, p: dict[str, Any]) -> dict[str, Any]:
        """``session.mutate`` with ``operation: model``: applies to this session only and does not produce a turn."""
        payload, row = p.get("payload"), self.sessions[sid]
        if set(p) != {"session_id", "request_id", "expected_revision", "expected_generation", "operation", "payload"} \
                or p["operation"] != "model" or not {"model", "provider"} <= set(payload) <= {"model", "provider", "confirm"}:
            raise LookupError("invalid_params")
        if p["request_id"] in self.switches:
            return self.switches[p["request_id"]]
        if p["expected_revision"] != row.get("_rev", 0):
            raise LookupError("revision_conflict")
        if p["expected_generation"] != row.get("_gen", 0):
            raise LookupError("stale_generation")
        model, slug = payload["model"], payload["provider"]
        if not any(slug in r["aliases"] and r["authenticated"] for r in catalog()):
            raise LookupError("model_resolution_failed", f"Unknown provider '{slug}'. Check 'hermes model' for available providers")
        if model == "refused-model":
            raise LookupError("model_resolution_failed", "Provider rejected key sk-mock-secret-123 at http://10.1.2.3:11434/v1")
        base = {"session_id": sid, "operation": "model"}
        if sid in self.live or self.flags["defer_switch"]:
            return {**base, "status": "deferred", "model": model, "revision": row.get("_rev", 0), "execution_generation": row.get("_gen", 0)}
        if model in ("expensive-model", "trains-model-contributor"):
            token = hashlib.sha256(json.dumps([sid, model, slug, row["model"], row.get("_rev", 0)]).encode()).hexdigest()
            if payload.get("confirm") != token:
                message = ("!!! EXPENSIVE MODEL WARNING !!!\n\nInput: $30.00 per 1M tokens\nOutput: $150.00 per 1M tokens" if model == "expensive-model"
                           else "!!! CONTRIBUTOR TIER — TRAINS ON YOUR DATA !!!")
                return {**base, "status": "confirmation_required", "confirm_required": True, "confirm": token, "target_model": model,
                        "target_provider": slug, "confirm_message": message, "warnings": [{"kind": "cost", "title": "", "message": message}]}
        row.update(model=model, _provider=slug, _rev=row.get("_rev", 0) + 1, _gen=row.get("_gen", 0) + 1)
        receipt = {**base, "revision": row["_rev"], "execution_generation": row["_gen"], "model": model, "provider": slug}
        self.switches[p["request_id"]] = receipt
        self.emit(sid, "session.info", {**self._snapshot(sid)["info"], "revision": row["_rev"], "execution_generation": row["_gen"]})
        self.emit(sid, "session.updated", receipt)
        return receipt

    def emit(self, sid: str, kind: str, payload: dict[str, Any]) -> None:
        log = self.sessions[sid].setdefault("_log", [])
        event = {"type": kind, "session_id": sid, "payload": payload, "replay_epoch": self.epoch, "seq": len(log) + 1,
                 "execution_generation": self.sessions[sid].get("_gen", 0)}
        log.append(event)
        for ws in list(self.sockets):
            self._spawn(self._push(ws, event))

    async def _turn(self, sid: str, text: str, submission: str, images: list[str]) -> None:
        self.model_calls += 1
        row = self.sessions[sid]
        generation = row["_gen"] = row.get("_gen", 0) + 1
        state = self.live[sid] = {"generation": generation, "stop": False, "since": time.time(), "prompt": None}

        async def emit(kind: str, payload: dict[str, Any]) -> None:
            log = row.setdefault("_log", [])
            event = {"type": kind, "session_id": sid, "payload": payload, "replay_epoch": self.epoch, "seq": len(log) + 1,
                     "execution_generation": generation}
            log.append(event)
            for ws in list(self.sockets):
                await self._push(ws, event)

        async def ask(kind: str, payload: dict[str, Any]) -> str:
            pid = uuid.uuid4().hex
            state["prompt"] = {"kind": kind, "prompt_id": pid, "execution_generation": generation,
                               "deadline_at": time.time() + 300, **payload}
            fut = self.answers[pid] = asyncio.get_running_loop().create_future()
            await emit(f"{kind}.request", state["prompt"])
            answer = await fut
            state["prompt"] = None
            await emit(f"{kind}.settled", {"prompt_id": pid, "execution_generation": generation})
            return answer

        await emit("message.start", {"user_submission_id": submission, "turn_id": uuid.uuid4().hex,
                                     **({"user_text": text} if len(text) <= 65536 else {}),
                                     **({"user_attachment_refs": [f"@image:{i}" for i in images]} if images else {})})
        self.broadcast("sessions.changed")
        await asyncio.sleep(self.delay)
        await emit("tool.start", {"tool_id": "t1", "name": "terminal", "context": "uptime"})
        await asyncio.sleep(self.delay * 4)
        await emit("tool.complete", {"tool_id": "t1", "name": "terminal", "is_error": False})
        reply = REPLY
        if "approve" in text:
            choice = await ask("approval", {"command": "rm -rf /srv/old", "description": "delete in root path",
                                            "choices": ["once", "deny", "session", "always"]})
            reply = f"Decision received: {choice}."
        elif "ask" in text:
            reply = "You chose: " + await ask("clarify", {"question": "Which environment?", "choices": ["production", "test"],
                                                              "multi_select": False})
        done = ""
        status = "error" if "fail" in text else "complete"
        if status == "complete":
            for word in reply.split(" "):
                if state["stop"]:
                    status = "interrupted"
                    break
                done += word + " "
                await emit("message.delta", {"text": word + " ", "segment": 0, "offset": 0})
                await asyncio.sleep(self.delay)
        now = time.time()
        stored = text
        if files := re.findall(r"^@file:`?([^`\n]+)`?$", text, re.M):
            stored += "\n\n--- Attached Context ---\n\n" + "\n\n".join(
                f"📄 @file:{f} (7 tokens)\n```\n{self.uploads[f][1][:200].decode('utf-8', 'replace')}\n```" for f in files if f in self.uploads)
        stored += "".join(f"\n@image:{i}" for i in images)
        self.messages[sid] += [{"role": "user", "content": stored, "timestamp": state["since"]}]
        if done:
            self.messages[sid] += [{"role": "assistant", "content": done.strip(), "timestamp": now}]
        row.update(last_active=now, preview=row.get("preview") or text[:60], title=row["title"] or text[:60], message_count=row["message_count"] + 2,
                   input_tokens=row["input_tokens"] + 800, output_tokens=row["output_tokens"] + 60)
        del self.live[sid]
        self.admitted[submission][-1].update(status="terminal", outcome="completed")
        await emit("message.complete", {"text": done.strip(), "status": status, "usage": {"total": 860},
                                        **({"error": "Simulated model failure"} if status == "error" else {})})
        self.broadcast("sessions.changed")


async def _main(port: int, password: str) -> None:
    mock = MockHermes(password)
    await mock.start(port)
    print(f"Simulated Hermes em {mock.url} (password: {password})", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Simulated Hermes server")
    ap.add_argument("--port", type=int, default=9119)
    ap.add_argument("--password", default="demo")
    args = ap.parse_args()
    try:
        asyncio.run(_main(args.port, args.password))
    except KeyboardInterrupt:
        pass
