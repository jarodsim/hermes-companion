"""HTTP to Hermes: validates the destination, never follows redirects, limits the size."""

from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
import threading
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import urlsplit

from . import __version__
from .i18n import _

USER_AGENT = f"hermes-companion/{__version__}"
MAX_BODY = 16 * 1024 * 1024

#: Networks where HTTP without TLS is accepted. Tailscale traffic is already encrypted by WireGuard.
_PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    "100.64.0.0/10",  # Tailscale (CGNAT)
    "::1/128", "fc00::/7",  # includes fd7a:115c:a1e0::/48, from Tailscale
))


class NetError(Exception):
    """There was no HTTP response: DNS, connection, TLS or timeout."""


class UnsafeUrl(ValueError):
    """The configured address would send unencrypted credentials outside the private network."""


class HttpError(Exception):
    def __init__(self, status: int, payload: Any):
        self.status = status
        self.payload = payload if isinstance(payload, dict) else {}
        self.code = str(self.payload.get("error") or "")
        detail = self.payload.get("detail") or self.code or http.client.responses.get(status, "")
        super().__init__(f"HTTP {status}: {str(detail)[:300]}")


@dataclass(frozen=True)
class BaseUrl:
    scheme: str
    host: str
    port: int
    prefix: str = ""

    @classmethod
    def parse(cls, raw: str) -> "BaseUrl":
        raw = (raw or "").strip()
        if "://" not in raw:
            raise ValueError(_("Enter the full address, starting with http:// or https://"))
        try:
            u = urlsplit(raw)
            port = u.port
        except ValueError as exc:
            raise ValueError(_("Invalid address")) from exc
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError(_("Use an http:// or https:// address"))
        if u.username or u.password:
            raise ValueError(_("Do not put a user name or password in the address"))
        if u.query or u.fragment:
            raise ValueError(_("The address cannot have parameters"))
        if any(c.isspace() or ord(c) < 32 for c in raw):
            raise ValueError(_("Invalid address"))
        return cls(u.scheme, u.hostname, port or (443 if u.scheme == "https" else 80), u.path.rstrip("/"))

    @property
    def netloc(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        default = 443 if self.scheme == "https" else 80
        return host if self.port == default else f"{host}:{self.port}"

    def __str__(self) -> str:
        return f"{self.scheme}://{self.netloc}{self.prefix}"

    @property
    def ws(self) -> str:
        return f"{'wss' if self.scheme == 'https' else 'ws'}://{self.netloc}{self.prefix}"

    def address(self) -> str:
        """Destination of the connection. For HTTP it returns the verified IP itself, so that a second DNS query
        cannot change the destination between the check and the use."""
        if self.scheme == "https":
            return self.host
        try:
            infos = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise NetError(_("Could not resolve {host}").format(host=self.host)) from exc
        ips = [str(i[4][0]).split("%")[0] for i in infos]
        if not ips:
            raise NetError(_("Could not resolve {host}").format(host=self.host))
        if not all(is_private(ip) for ip in ips):
            raise UnsafeUrl(_("HTTP without TLS is only accepted on a private network or Tailscale. Use https://"))
        return ips[0]


def is_private(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return any(addr.version == n.version and addr in n for n in _PRIVATE_NETS)


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    data: Any


def request(base: BaseUrl, method: str, path: str, *, body: Any = None,
            headers: dict[str, str] | None = None, timeout: float = 15.0) -> Response:
    """One blocking request. HTTP errors become ``HttpError``; 304 is returned normally."""
    conn = _connection(base, timeout)
    hdrs = _headers(base, headers)
    payload = None
    if body is not None:
        payload = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    try:
        conn.request(method, base.prefix + path, payload, hdrs)
        status, got, raw = _read(conn)
    except (OSError, http.client.HTTPException) as exc:
        raise NetError(_describe(exc)) from exc
    finally:
        conn.close()
    return _result(status, got, raw)


class Cancelled(Exception):
    """The sending was cancelled by the user."""


class Cancel:
    """Interrupts, from another thread, an ``upload`` in progress."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self.requested = False

    def __call__(self) -> None:
        with self._lock:
            self.requested = True
            if self._sock:
                try:
                    # The method of the base class: the one of ``SSLSocket`` would drop the cipher while the other
                    # thread is still writing, and the rest of the file could go out unencrypted.
                    socket.socket.shutdown(self._sock, socket.SHUT_RDWR)
                except OSError:
                    pass

    def watch(self, sock: socket.socket | None) -> None:
        with self._lock:
            self._sock = sock
            if sock and self.requested:
                raise Cancelled


def upload(base: BaseUrl, path: str, parts: Iterable[bytes], length: int, content_type: str, *, headers: dict[str, str],
           cancel: Cancel, timeout: float = 30.0, answer_timeout: float = 120.0) -> Response:
    """``POST`` with the body read little by little, without keeping it in memory. ``timeout`` applies to each chunk."""
    conn = _connection(base, timeout)
    try:
        conn.connect()
        cancel.watch(conn.sock)
        conn.putrequest("POST", base.prefix + path, skip_host=True, skip_accept_encoding=True)
        for name, value in {**_headers(base, headers), "Content-Type": content_type, "Content-Length": str(length)}.items():
            conn.putheader(name, value)
        try:
            conn.endheaders()
            for part in parts:
                conn.send(part)
        except (BrokenPipeError, ConnectionResetError):
            if cancel.requested:
                raise
            # The server may refuse (size, login) without reading everything: its answer explains better than the
            # broken connection.
        conn.sock.settimeout(answer_timeout)
        status, got, raw = _read(conn)
    except (OSError, http.client.HTTPException) as exc:
        if cancel.requested:
            raise Cancelled from None
        raise NetError(_describe(exc)) from exc
    finally:
        cancel.watch(None)
        conn.close()
    return _result(status, got, raw)


def _connection(base: BaseUrl, timeout: float) -> http.client.HTTPConnection:
    address = base.address()
    if base.scheme == "https":
        return http.client.HTTPSConnection(address, base.port, timeout=timeout, context=ssl.create_default_context())
    return http.client.HTTPConnection(address, base.port, timeout=timeout)


def _headers(base: BaseUrl, extra: dict[str, str] | None) -> dict[str, str]:
    return {"Host": base.netloc, "User-Agent": USER_AGENT, "Accept": "application/json", **(extra or {})}


def _read(conn: http.client.HTTPConnection) -> tuple[int, dict[str, str], bytes]:
    res = conn.getresponse()
    raw = res.read(MAX_BODY + 1)
    return res.status, {k.lower(): v for k, v in res.getheaders()}, raw


def _result(status: int, headers: dict[str, str], raw: bytes) -> Response:
    if len(raw) > MAX_BODY:
        raise NetError(_("Response too large"))
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        data = None
        if 200 <= status < 300:
            raise NetError(_("The response is not JSON. Is this really the Hermes address?")) from None
    if status == 304 or 200 <= status < 300:
        return Response(status, headers, data)
    if 300 <= status < 400:
        raise NetError(_("The server redirected the request. Check the configured address"))
    raise HttpError(status, data)


def _describe(exc: BaseException) -> str:
    if isinstance(exc, ssl.SSLCertVerificationError):
        return _("Invalid TLS certificate")
    if isinstance(exc, TimeoutError):
        return _("The response timed out")
    if isinstance(exc, ConnectionRefusedError):
        return _("Connection refused: is Hermes running?")
    return getattr(exc, "strerror", None) or type(exc).__name__
