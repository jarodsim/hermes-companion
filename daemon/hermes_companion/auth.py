"""RFC 8252 login (PKCE + loopback) and renewal of the Hermes tokens."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import secrets
import time
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

from .i18n import _
from .net import BaseUrl, HttpError, Response, request

log = logging.getLogger(__name__)

LOGIN_TIMEOUT = 300
#: Renews before the expiry, so that no request leaves with a token about to expire.
REFRESH_MARGIN = 300
LOAD_ATTEMPTS, LOAD_RETRY = 3, 20

_PAGE = """<!doctype html><html><meta charset="utf-8"><title>Hermes Companion</title>
<meta name="color-scheme" content="light dark"><style>body{{font:16px system-ui;display:grid;
place-content:center;min-height:90vh;text-align:center}}</style><h1>{title}</h1><p>{text}</p></html>"""


class SignedOut(Exception):
    """There is no valid login. ``expired`` tells an expired login from never having signed in."""

    def __init__(self, expired: bool = False):
        super().__init__(_("Login expired") if expired else _("Not signed in"))
        self.expired = expired


class Auth:
    def __init__(self, base: BaseUrl, wallet, on_login: Callable[[str | None], None] = lambda error: None):
        self.base = base
        self._wallet = wallet
        self._on_login = on_login
        self._key = str(base)  # the login belongs to one server: another address never receives these tokens
        self._access = ""
        self._expires_at = 0.0
        self._saved: dict[str, Any] | None = None
        self._loaded = False
        self._loads, self._next_load = 0, 0.0
        self._lock = asyncio.Lock()
        self._login_task: asyncio.Task | None = None

    @property
    def user(self) -> str:
        return str((self._saved or {}).get("user") or "")

    @property
    def signed_in(self) -> bool:
        return bool(self._saved)

    async def load(self) -> bool:
        async with self._lock:
            await self._load()
            return self.signed_in

    async def _load(self) -> None:
        if self._loaded or time.monotonic() < self._next_load:
            return
        self._saved = await asyncio.to_thread(self._wallet.load, self._key)
        # At the start of the session the wallet may not be ready yet: that is not "not signed in". The attempts are
        # few because each one may show the user the password request of the wallet.
        self._loads += 1
        self._loaded = bool(self._saved) or getattr(self._wallet, "persistent", True) or self._loads >= LOAD_ATTEMPTS
        self._next_load = time.monotonic() + LOAD_RETRY

    async def bearer(self, rejected: str | None = None) -> str:
        """A valid access token. ``rejected`` is a token that the server has just refused."""
        async with self._lock:
            await self._load()
            if self._access and self._access != rejected and time.time() < self._expires_at - REFRESH_MARGIN:
                return self._access
            if not self._saved:
                raise SignedOut()
            try:
                res = await asyncio.to_thread(
                    request, self.base, "POST", "/auth/native/refresh",
                    body={"refresh_token": self._saved["refresh_token"],
                          "provider": self._saved.get("provider", "")})
            except HttpError as exc:
                if exc.status in (400, 401):
                    await self._forget()
                    raise SignedOut(expired=True) from exc
                raise
            await self._accept(res)
            return self._access

    async def _accept(self, res: Response) -> None:
        tokens = res.data
        if not isinstance(tokens, dict) or not tokens.get("access_token"):
            raise HttpError(502, {"detail": _("Unexpected login response")})
        previous = self._saved or {}
        self._access = str(tokens["access_token"])
        self._expires_at = float(tokens.get("expires_at") or time.time() + 600)
        self._saved = {"refresh_token": tokens.get("refresh_token") or previous.get("refresh_token", ""),
                       "provider": tokens.get("provider") or previous.get("provider", ""),
                       "user": tokens.get("user_id") or previous.get("user", ""),
                       # Only the web app sends it; without it the server does not accept revoking the login.
                       "login_id": res.headers.get("x-hermes-login-id") or previous.get("login_id", "")}
        self._loaded = True
        # Providers with rotation invalidate the previous token: the new one is stored before it is used.
        await asyncio.to_thread(self._wallet.save, self._key, self._saved)

    async def _forget(self) -> None:
        self._access, self._expires_at, self._saved, self._loaded = "", 0.0, None, True
        await asyncio.to_thread(self._wallet.delete, self._key)

    async def sign_out(self) -> None:
        self.cancel_login()
        async with self._lock:
            await self._load()
            saved, access = self._saved, self._access
            await self._forget()
        if saved:
            try:
                await asyncio.to_thread(request, self.base, "POST", "/auth/native/logout", body={
                    "login_id": saved.get("login_id", ""), "token": saved["refresh_token"], "access_token": access})
            except Exception as exc:  # signing out works even when the server is down
                log.info("Remote revocation not completed: %s", type(exc).__name__)

    # ── login in the browser ──────────────────────────────────────────────────────────────

    def cancel_login(self) -> None:
        if self._login_task and not self._login_task.done():
            self._login_task.cancel()
        self._login_task = None

    async def begin_login(self) -> str:
        """Opens a loopback receiver and returns the URL that the browser must visit."""
        self.cancel_login()
        await asyncio.to_thread(self.base.address)  # refuses public HTTP before opening the browser
        verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
        code: asyncio.Future[str] = asyncio.get_running_loop().create_future()

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                line = (await asyncio.wait_for(reader.readline(), 5)).decode("latin-1").split()
                target = urlsplit(line[1]) if len(line) == 3 and line[0] == "GET" else None
                query = parse_qs(target.query) if target else {}
                got_state = query.get("state", [""])[0]
                got_code = query.get("code", [""])[0]
                valid = (target is not None and target.path == "/callback" and got_code
                         and hmac.compare_digest(got_state.encode(), state.encode()))
                page = (_PAGE.format(title=_("Signed in"), text=_("You can close this tab and go back to the widget."))
                        if valid else _PAGE.format(title=_("Invalid request"), text=_("Start signing in again from the widget.")))
                data = page.encode()
                writer.write((f"HTTP/1.1 {'200 OK' if valid else '400 Bad Request'}\r\n"
                              "Content-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\n"
                              "Referrer-Policy: no-referrer\r\n"
                              f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n").encode() + data)
                await writer.drain()
                if valid and not code.done():
                    code.set_result(got_code)
            except (OSError, asyncio.TimeoutError, ValueError, IndexError):
                pass
            finally:
                writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0, limit=16384)
        port = server.sockets[0].getsockname()[1]
        self._login_task = asyncio.create_task(self._finish_login(server, code, verifier))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return f"{self.base}/auth/native/authorize?" + urlencode({
            "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
            "redirect_uri": f"http://127.0.0.1:{port}/callback"})

    async def _finish_login(self, server: asyncio.Server, code: asyncio.Future[str], verifier: str) -> None:
        error: str | None = None
        try:
            async with asyncio.timeout(LOGIN_TIMEOUT):
                got = await code
            res = await asyncio.to_thread(request, self.base, "POST", "/auth/native/token",
                                          body={"code": got, "code_verifier": verifier})
            async with self._lock:
                await self._accept(res)
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            error = _("Signing in was not finished within 5 minutes")
        except Exception as exc:
            error = str(exc)
        finally:
            server.close()
        self._on_login(error)
