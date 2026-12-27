"""JSON-RPC over the ``/api/ws`` WebSocket of Hermes."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncIterator, Callable

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

from .i18n import _
from .net import BaseUrl, NetError

log = logging.getLogger(__name__)

PROTOCOL = "hermes-gateway-v1"


#: Marks, inside a text of the parameters, where the content sent in chunks goes.
BLOB = "{{blob}}"


async def _spliced(text: str, blob: AsyncIterator[str]) -> AsyncIterator[str]:
    head, tail = text.split(BLOB)
    yield head
    async for part in blob:
        yield part
    yield tail


class RpcError(Exception):
    def __init__(self, error: dict[str, Any]):
        data = error.get("data") if isinstance(error.get("data"), dict) else {}
        self.code = error.get("code")
        self.reason = str(data.get("reason") or error.get("message") or "error")
        super().__init__(str(data.get("detail") or error.get("message") or _("Error in Hermes"))[:300])


class ConnectionLost(Exception):
    """The connection was lost before the answer: it is not known whether the request was executed."""


class Socket:
    """One connection. ``run`` keeps it until it drops; ``call`` makes requests while it lives."""

    def __init__(self, base: BaseUrl, on_event: Callable[[dict[str, Any]], None]):
        self._base, self._on_event = base, on_event
        self._ws: Any = None
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next = 0

    async def run(self, ticket: str, on_open: Callable[[], Any]) -> None:
        address = await asyncio.to_thread(self._base.address)
        opener: asyncio.Task | None = None
        try:
            async with connect(
                f"{self._base.ws}/api/ws", host=address, port=self._base.port, proxy=None,
                subprotocols=[PROTOCOL, f"hermes-gateway-ticket.{ticket}"],  # type: ignore[list-item]
                max_size=16 * 1024 * 1024, open_timeout=15, ping_interval=30, ping_timeout=20, close_timeout=3,
            ) as ws:
                self._ws = ws
                opener = asyncio.create_task(self._negotiate(ws, on_open))
                async for raw in ws:
                    self._receive(raw)
            reason = ws.close_reason or f"code {ws.close_code}"
            raise NetError(f"WebSocket closed ({reason})")
        except (OSError, InvalidHandshake, InvalidURI, ConnectionClosed, TimeoutError) as exc:
            raise NetError(f"WebSocket unavailable: {str(exc)[:200] or type(exc).__name__}") from exc
        finally:
            self._ws = None
            if opener:
                opener.cancel()
                await asyncio.gather(opener, return_exceptions=True)
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionLost(_("Connection lost")))
            self._pending.clear()

    @staticmethod
    async def _negotiate(ws: Any, on_open: Callable[[], Any]) -> None:
        try:
            await on_open()
        except (RpcError, ConnectionLost) as exc:
            log.warning("WebSocket negotiation failed: %s", exc)
            await ws.close(reason="negotiation failed")

    def _receive(self, raw: str | bytes) -> None:
        try:
            msg = json.loads(raw)
        except ValueError:
            return
        if not isinstance(msg, dict):
            return
        if "method" not in msg:
            fut = self._pending.pop(msg.get("id"), None)
            if fut and not fut.done():
                if isinstance(msg.get("error"), dict):
                    fut.set_exception(RpcError(msg["error"]))
                else:
                    fut.set_result(msg.get("result"))
        elif msg["method"] == "event" and isinstance(msg.get("params"), dict):
            try:
                self._on_event(msg["params"])
            except Exception:
                log.exception("Failed to handle event %s", msg["params"].get("type"))
        elif "id" in msg:
            # Requests from the server that this client does not handle (sudo, secrets, browser): refused right away,
            # so that the agent does not wait for the whole period.
            reply = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "not supported"}}
            asyncio.ensure_future(self._send(reply))

    async def _send(self, msg: dict[str, Any], blob: AsyncIterator[str] | None = None) -> None:
        if self._ws is None:
            raise ConnectionLost(_("No real-time connection"))
        text = json.dumps(msg)
        try:
            await self._ws.send(_spliced(text, blob) if blob else text)
        except ConnectionClosed as exc:
            raise ConnectionLost(_("Connection lost")) from exc

    async def call(self, method: str, params: dict[str, Any], timeout: float = 30, blob: AsyncIterator[str] | None = None) -> Any:
        """``blob`` takes the place of ``BLOB`` in ``params``, in chunks: a file does not need to fit in memory.
        Cancelling in the middle of it closes the connection, which is re-established by itself."""
        if self._ws is None:
            raise ConnectionLost(_("No real-time connection"))
        self._next += 1
        call_id = self._next
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[call_id] = fut
        try:
            await self._send({"jsonrpc": "2.0", "id": call_id, "method": method, "params": params}, blob)
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError as exc:
            raise ConnectionLost(_("Hermes did not respond in time")) from exc
        finally:
            self._pending.pop(call_id, None)
