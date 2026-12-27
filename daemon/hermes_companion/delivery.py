"""The sending of a message with attachments: transfers the files and links them to the conversation.

Nothing is transferred before the user sends the message. If something fails, what already reached the server is
reused by the next attempt. What is left there follows the periods described in docs/LIMITATIONS.md.
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any, AsyncIterator, Callable

from . import attach
from .attach import AttachError, Item
from .hermes import HermesApi
from .i18n import _
from .net import Cancel
from .ws import BLOB, Socket


class Delivery:
    def __init__(self, api: HermesApi, socket: Socket, text: str, items: list[Item],
                 progress: Callable[[float], None], committed: Callable[[], None]):
        self._api, self._socket, self._progress, self._committed = api, socket, progress, committed
        self.items, self.typed = items, text
        #: Hermes would replace an empty text with a question of its own.
        self.text = text or (_("See the attachment.") if len(items) == 1 else _("See the attachments."))
        self._sent = {i.id: 0 for i in items}
        self._total = sum(i.size for i in items if i.kind != "text") or 1
        #: From here on Hermes may have accepted the message: it can no longer be cancelled.
        self.committed = False

    @property
    def shown(self) -> list[dict[str, Any]]:
        return [i.shown() for i in self.items]

    async def upload(self) -> None:
        for item in self.items:
            if item.kind == "text":
                continue
            if await asyncio.to_thread(item.uploaded):
                self._moved(item, item.size)
            else:
                await self._upload(item)

    async def _upload(self, item: Item) -> None:
        loop, cancel = asyncio.get_running_loop(), Cancel()
        try:
            await self._api.upload(item, lambda sent: loop.call_soon_threadsafe(self._moved, item, sent), cancel)
        finally:
            cancel()  # if this task was cancelled, the thread is still sending

    def _moved(self, item: Item, sent: int) -> None:
        self._sent[item.id] = sent
        self._progress(min(1.0, sum(self._sent.values()) / self._total))

    async def attach(self, session_id: str) -> dict[str, Any]:
        """Links the files to the conversation and returns the fields of the message."""
        refs = [await self._reference(item, session_id) for item in self.items if item.kind == "file"]
        images = [{"path": i.remote["path"], "mime": i.mime} for i in self.items if i.kind == "image" and i.remote]
        # Hermes refuses an empty list.
        return {"text": attach.compose(self.text, self.items, refs), **({"attachments": images} if images else {})}

    async def _reference(self, item: Item, session_id: str) -> str:
        if session_id in item.refs:
            return item.refs[session_id]
        params: dict[str, Any] = {"session_id": session_id, "name": attach.wire_name(item.name)}
        staged = (item.remote or {}).get("staged")
        if not staged:  # ``hermes serve`` does not have the file route
            handle, size = await asyncio.to_thread(item.open)
            with handle:
                res = await self._socket.call("file.attach", {**params, "data_url": f"data:application/octet-stream;base64,{BLOB}"},
                                              timeout=120, blob=self._encoded(item, handle, size))
            item.arrived({})
        else:
            res = await self._socket.call("file.attach", {**params, "staged_upload": staged})
        ref = str((res or {}).get("ref_text") or "")
        if not ref.startswith("@file:") or "\n" in ref:
            raise AttachError(_("{name}: Hermes did not confirm the attachment").format(name=item.name))
        item.refs[session_id] = ref
        return ref

    async def _encoded(self, item: Item, handle: Any, size: int) -> AsyncIterator[str]:
        sent = 0
        for chunk in attach.read_all(handle, size, item.name):
            yield base64.b64encode(chunk).decode()
            sent += len(chunk)
            self._moved(item, sent)

    def commit(self) -> None:
        self.committed = True
        self._committed()
