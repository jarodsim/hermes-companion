"""Notices screen recording and sharing through the video nodes that KWin creates in PipeWire.

This is a heuristic, not a guarantee: it depends on the name that KWin gives to the nodes and only sees what goes
through PipeWire. Still screenshots (Spectacle), direct reading from the graphics card, X11 and cameras do not appear
here. What was verified is in docs/LIMITATIONS.md.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
from typing import Any, Callable, Mapping

from .i18n import _

log = logging.getLogger(__name__)

#: ``media.name`` of the nodes created by KWin (src/plugins/screencast/screencaststream.cpp).
PREFIX = "kwin-screencast-"
#: After the prefix comes the name of the screen (``DP-1``), the region (``0,0 800x600``) or the application of the
#: window.
SCREEN = re.compile(r"[A-Za-z][\w-]*-\d+|-?\d+,-?\d+ \d+x\d+")
#: The task bar thumbnails use the same mechanism, with Plasma itself as the destination.
SHELL = "plasmashell"
FIRST_ANSWER = 3.0
RETRY_BASE, RETRY_MAX = 5.0, 300.0

#: ``starting``, ``watching``, ``unavailable`` (failed) or ``unsupported`` (X11). ``off`` is decided by the engine.
Status = dict[str, Any]


class Graph:
    """The minimum of the PipeWire graph needed to know who receives images from KWin."""

    def __init__(self) -> None:
        self._nodes: dict[int, dict[str, Any]] = {}
        self._clients: dict[int, str] = {}
        self._links: dict[int, tuple[int, int]] = {}

    def update(self, objects: list[Any]) -> None:
        for obj in objects:
            if not isinstance(obj, dict) or not isinstance(obj.get("id"), int):
                continue
            key, info = obj["id"], obj.get("info")
            if not isinstance(info, dict):  # removed
                for table in (self._nodes, self._clients, self._links):
                    table.pop(key, None)
                continue
            kind, props = str(obj.get("type")).rpartition(":")[2], info.get("props") or {}
            if kind == "Node" and "Video" in str(props.get("media.class")):
                self._nodes[key] = props
            elif kind == "Client":
                self._clients[key] = str(props.get("application.process.binary") or props.get("application.name") or "")
            elif kind == "Link":
                self._links[key] = (info.get("output-node-id"), info.get("input-node-id"))

    def _owner(self, node: int) -> str:
        props = self._nodes.get(node) or {}
        return self._clients.get(props.get("client.id")) or str(props.get("node.name") or "")

    def captures(self) -> dict[int, str]:
        """The capture node and the program that receives it ("" while nobody is connected to it)."""
        found = {}
        for key, props in self._nodes.items():
            name = str(props.get("media.name") or "")
            if not name.startswith(PREFIX):
                continue
            users = [self._owner(target) for source, target in self._links.values() if source == key]
            others = [u for u in users if u != SHELL]
            # The node of a whole screen counts as soon as it appears, before the first frame. The one of a window
            # waits for the destination, which is what tells a recording from a thumbnail.
            if others or SCREEN.fullmatch(name.removeprefix(PREFIX)):
                found[key] = next((u for u in others if u), "")
        return found


def unsupported(env: Mapping[str, str]) -> bool:
    """On X11 any program reads the screen without telling anyone: there is nothing to watch."""
    return env.get("XDG_SESSION_TYPE", "wayland" if env.get("WAYLAND_DISPLAY") else "x11") != "wayland"


class CaptureWatcher:
    """Keeps a ``pw-dump --monitor`` open. Without changes in PipeWire, nobody wakes up."""

    def __init__(self, changed: Callable[[Status], None], env: Mapping[str, str] = os.environ):
        self._changed, self._env = changed, env
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def _report(self, state: str, error: str = "", captures: dict[int, str] | None = None) -> None:
        self._changed({"state": state, "error": error, "captures": captures or {}})

    async def _run(self) -> None:
        if unsupported(self._env):
            self._report("unsupported")
            return
        failures = 0
        self._report("starting")  # only the first time: new attempts must not make the interface blink
        while True:
            answered = asyncio.Event()
            try:
                error = await self._watch(answered)
            except Exception as exc:
                log.exception("Capture detection")
                error = type(exc).__name__
            failures = 0 if answered.is_set() else failures + 1
            log.warning("Capture detection unavailable: %s", error)
            self._report("unavailable", error)
            await asyncio.sleep(min(RETRY_MAX, RETRY_BASE * 2 ** min(failures, 10)))

    async def _watch(self, answered: asyncio.Event) -> str:
        """Returns only when the watching ends, with the reason."""
        program = shutil.which("pw-dump", path=self._env.get("PATH"))
        if not program:
            return _("the pw-dump program is not installed")
        process = await asyncio.create_subprocess_exec(
            program, "--monitor", "--no-colors", stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=1 << 20)
        assert process.stdout
        try:
            graph, block = Graph(), []
            last: dict[int, str] | None = None
            while True:
                line = await asyncio.wait_for(process.stdout.readline(), None if answered.is_set() else FIRST_ANSWER)
                if not line:
                    return _("PipeWire did not respond") if not answered.is_set() else _("the connection to PipeWire was lost")
                block.append(line)
                if line.rstrip() != b"]":  # each change is a JSON list that closes in the first column
                    continue
                graph.update(json.loads(b"".join(block)))
                block.clear()
                answered.set()
                if (now := graph.captures()) != last:
                    last = now
                    self._report("watching", captures=now)
        except TimeoutError:
            return _("PipeWire did not respond")
        except ValueError:
            return _("unexpected response from pw-dump")
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()
