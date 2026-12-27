"""Contract with a real Hermes. Optional: it only runs with HERMES_CONTRACT_URL defined.

Use a TEST instance only: the test creates conversations and calls the model configured in it.
    HERMES_CONTRACT_URL       http://127.0.0.1:9119
    HERMES_CONTRACT_USER      user of the password login
    HERMES_CONTRACT_PASSWORD  file that contains the password
    HERMES_CONTRACT_CONFIG    optional: the config.yaml of that instance, to check that changing the model does not alter it
    HERMES_CONTRACT_CALLS     optional: URL that returns {"calls": n}, the counter of the fake model
"""

import asyncio
import json
import os
import socket
import struct
import tempfile
import unittest
import urllib.request
import zlib
from pathlib import Path
from unittest import mock

from support import browser_login, until
from hermes_companion import attach, engine as engine_mod
from hermes_companion.chat import ChatError
from hermes_companion.config import Config
from hermes_companion.engine import Engine
from hermes_companion.wallet import MemoryWallet

def png(side):
    """A valid gray image."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + b"\x80" * side) * side)) + chunk(b"IEND", b""))


URL = os.environ.get("HERMES_CONTRACT_URL", "")
_getaddrinfo = socket.getaddrinfo


def resolve_test_names(host, *args, **kwargs):
    """Hermes only signs in through the public address configured in it; ``*.test`` points to this machine."""
    return _getaddrinfo("127.0.0.1" if str(host).endswith(".test") else host, *args, **kwargs)


def model_calls():
    url = os.environ.get("HERMES_CONTRACT_CALLS")
    return json.load(urllib.request.urlopen(url, timeout=5))["calls"] if url else 0


@unittest.skipUnless(URL, "HERMES_CONTRACT_URL not defined")
class Contract(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        names = mock.patch("socket.getaddrinfo", resolve_test_names)
        names.start()
        self.addCleanup(names.stop)
        self.notes = []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        e = self.engine = Engine(Config(url=URL), MemoryWallet(), send_notification=lambda *a: self.notes.append(a),
                                 emit=lambda *a: None, cache_file=self.dir / "state.json")
        self.addAsyncCleanup(e.stop)
        await e.start()
        e.set_visible(True)
        url = await e.sign_in()
        password = Path(os.environ["HERMES_CONTRACT_PASSWORD"]).read_text().strip()
        await asyncio.to_thread(browser_login, url, os.environ["HERMES_CONTRACT_USER"], password)
        await until(lambda: e.state["connection"]["live"], 20, "sign in and connect")

    async def test_contract(self):
        e = self.engine
        await self.monitoring(e)
        await self.conversation(e)
        await self.duplicate_submission(e)
        await self.reconnection(e)
        await self.outside_run(e)
        await self.searching(e)
        await self.runner(e)
        await e.sign_out()
        self.assertEqual(e.state["connection"]["state"], "signed_out")

    async def deliver(self, text, *files):
        """Sends made-up files and returns the user's message as it was stored on the server."""
        e = self.engine
        for name, data in files:
            (self.dir / name).write_bytes(data)
        await e.add_files([f"file://{self.dir}/{name}" for name, _ in files])
        token = await e.send(text)
        if token:
            await until(lambda: e.draft.outcome["id"] == token, 60, "send the attachments")
            self.assertEqual(e.draft.outcome["error"], "")
        try:
            await until(lambda: not e.chat.view["running"], 40, "reply")
        except AssertionError:
            self.fail(f"no reply: {e.chat.view} {e.state['connection']}")
        self.assertEqual(e.chat.view["error"], "")
        self.assertEqual([m["role"] for m in e.chat.view["messages"]][-2:], ["user", "assistant"])
        rows = await e.api.messages(e.chat.view["session_id"])
        self.assertEqual([m["role"] for m in rows][-2:], ["user", "assistant"])
        return rows[-2]

    async def test_attachments(self):
        e = self.engine
        await e.add_text("made-up passage @file:/etc/hostname")
        sent = await self.deliver("Summarize", ("notas de março.txt", "made-up line\n".encode()), ("data.pdf", b"%PDF-1.4\n\0\1"), ("photo.png", png(64)))
        print("on the server:", sent)
        self.assertEqual(sent["text"], "Summarize")
        self.assertEqual([a["kind"] for a in sent["attachments"]], ["text", "file", "file", "image"])
        self.assertRegex(sent["attachments"][2]["name"], r"^data(-\d+)?\.pdf$")
        raw = json.dumps((await e.api._call("GET", f"/api/sessions/{e.chat.view['session_id']}/messages?limit=5&inline_images=false")).data, ensure_ascii=False)
        self.assertIn("made-up line", raw)
        self.assertNotIn(str(self.dir), raw)
        self.assertNotIn("outside the allowed workspace", raw, "copied text must not become a reference")
        # Only the image, and a connection loss right after sending.
        before = model_calls()
        real = e.socket.call

        async def dropping(method, params, **kwargs):
            if method == "prompt.submit":
                asyncio.get_running_loop().call_soon(e.socket._ws.transport.abort)
                e.socket.call = real
            return await real(method, params, **kwargs)
        e.socket.call = dropping
        sent = await self.deliver("", ("outra.png", png(32)))
        self.assertEqual([a["kind"] for a in sent["attachments"]], ["image"])
        rows = await e.api.messages(e.chat.view["session_id"])
        self.assertEqual(sum(m["role"] == "user" for m in rows), 2)
        print("model calls after the drop:", model_calls() - before)
        for s in e.state["sessions"]:
            self.assertNotRegex(s["title"] + s["preview"], r"/(attachments|cache|uploads)/")

    async def test_largest_attachments(self):
        """The limits here must fit in the ones of the server."""
        sent = await self.deliver("Limites", ("large.png", png(16) + b"\0" * (attach.MAX_IMAGE - len(png(16)))),
                                  ("large.bin", b"\0" * attach.MAX_FILE))
        self.assertEqual([a["kind"] for a in sent["attachments"]], ["file", "image"])

    async def test_model(self):
        """Needs two available models. An id ending in ``-contributor`` makes Hermes ask for confirmation."""
        e = self.engine
        config = Path(os.environ.get("HERMES_CONTRACT_CONFIG", os.devnull))
        before, written = model_calls(), config.read_bytes()
        offered = {m["id"]: (p["id"], m) for p in await e.models() for m in p["models"]}
        default = (await e.api.default_model())["model"]
        others = [m for m in offered if m != default and not m.endswith("-contributor")]
        risky = [m for m in offered if m.endswith("-contributor")]
        if len(others) < 2:
            self.skipTest("the instance has no models to change to")
        self.assertTrue(offered[default][1]["default"] and offered[default][1]["current"])

        # Before the first message, and in this conversation only.
        self.assertEqual((await e.set_model(offered[others[0]][0], others[0]))["status"], "done")
        first = e.chat.view["session_id"]
        self.assertEqual(e.chat.view["model"], others[0])
        untouched = await e._rpc("session.create", {"source": "tui", "client": {"name": "hermes-companion", "version": "0"}})
        self.assertEqual(untouched["info"]["model"], default)
        if risky:
            asked = await e.set_model(offered[risky[0]][0], risky[0])
            self.assertEqual((asked["status"], e.chat.view["model"]), ("confirm", others[0]))
            self.assertGreater(len(asked["message"]), 40)
            self.assertEqual((await e.confirm_model(asked["code"]))["status"], "done")
            self.assertEqual(e.chat.view["model"], risky[0])

        # The connection drops with the request on its way: what the server says later is what counts.
        real = e.socket.call

        async def dropping(method, params, **kwargs):
            if method == "session.mutate":
                asyncio.get_running_loop().call_soon(e.socket._ws.transport.abort)
                e.socket.call = real
            return await real(method, params, **kwargs)
        e.socket.call = dropping
        with self.assertRaisesRegex(ChatError, "connection was lost"):
            await e.set_model(offered[others[1]][0], others[1])
        self.assertEqual(e.chat.view["model"], "")
        await until(lambda: e.chat.view["model"], 30, "model read again")
        await asyncio.sleep(1)
        snapshot = await e._rpc("session.resume", {"session_id": first, "omit_messages": True})
        self.assertEqual(e.chat.view["model"], snapshot["info"]["model"])
        print("after the drop:", e.chat.view["model"])
        await e.set_model(offered[others[1]][0], others[1])
        self.assertEqual(model_calls() - before, 0, "changing does not call the model")

        # The conversation uses the chosen model, does not accept a change during the reply and keeps it when
        # reopened.
        await e.send("Answer only: ok")
        with self.assertRaisesRegex(ChatError, "Wait for the current reply"):
            await e.set_model(offered[others[0]][0], others[0])
        await until(lambda: not e.chat.view["running"], 60, "reply")
        self.assertEqual((e.chat.view["error"], e.chat.view["model"]), ("", others[1]))
        await until(lambda: any(s["id"] == first and s["model"] == others[1] for s in e.state["sessions"]), 15, "session listed")
        await e.new_chat()
        await e.open_session(first)
        self.assertEqual(e.chat.view["model"], others[1])
        self.assertEqual((await e.api.default_model())["model"], default)
        self.assertEqual(config.read_bytes(), written)

    async def test_deleted_chat(self):
        """Deleting the open conversation, as the dashboard does, does not bring the real-time connection down."""
        e = self.engine
        for dropped in (True, False):
            await e.new_chat()
            await e.send("Answer only: ok")
            await until(lambda: not e.chat.view["running"], 60, "reply")
            await asyncio.sleep(3)  # the title is generated after the reply
            sid = e.chat.view["session_id"]
            now = await e._rpc("session.resume", {"session_id": sid, "omit_messages": True})
            await e._rpc("session.mutate", {
                "session_id": sid, "request_id": f"delete-{sid}", "operation": "delete", "payload": {},
                "expected_revision": now["revision"], "expected_generation": now["execution_generation"]})
            if dropped:
                e.socket._ws.transport.abort()
                await until(lambda: not e.state["connection"]["live"], 10, "queda")
            else:
                with self.assertRaisesRegex(ChatError, "can no longer find"):
                    await e.send("still there?")
            await until(lambda: e.chat.view["gone"] and e.state["connection"]["live"], 20, "reconnect without the conversation")
            await asyncio.sleep(2)
            self.assertTrue(e.state["connection"]["live"])
            self.assertEqual([m["role"] for m in e.chat.view["messages"]], ["user", "assistant"])
        await e.new_chat()
        await e.send("Answer only: ok")
        await until(lambda: not e.chat.view["running"], 60, "reply in the new chat")
        self.assertEqual((e.chat.view["error"], e.chat.view["gone"]), ("", False))

    async def monitoring(self, e):
        """Reading everything, several times, does not cost a single model call."""
        before = model_calls()
        for _ in range(4):
            e._fetched.clear()
            e.refresh()
            await until(lambda: {"status", "sessions", "cron", "usage", "memory", "model", "tasks"} <= set(e._fetched), 20, f"read everything; blocked: {e._blocked}")
        self.assertEqual(e._blocked, {})
        self.assertTrue(e.state["status"]["gateway_state"] or e.state["status"]["version"])
        await asyncio.sleep(1)
        self.assertEqual(model_calls() - before, 0)

    async def conversation(self, e):
        await e.send("Answer only: ok")
        self.assertTrue(e.chat.view["running"])
        await until(lambda: not e.chat.view["running"], 60, "reply")
        self.assertEqual(e.chat.view["error"], "")
        self.assertEqual([m["role"] for m in e.chat.view["messages"]], ["user", "assistant"])
        stored = await e.api.messages(e.chat.view["session_id"])
        self.assertEqual([m["role"] for m in stored], ["user", "assistant"])

    async def duplicate_submission(self, e):
        """Sending again with the same submission_id must not run the request again."""
        params = {"session_id": e.chat.view["session_id"], "text": "repeated sending", "submission_id": f"contract-{id(e)}"}
        before = model_calls()
        await e._rpc("prompt.submit", params)
        await asyncio.sleep(0.2)
        try:
            await e._rpc("prompt.submit", params)
        except engine_mod.RpcError as exc:
            print("repetition refused:", exc.reason, exc)
        await asyncio.sleep(4)
        rows = await e.api.messages(params["session_id"])
        self.assertEqual(sum(m["text"] == "repeated sending" for m in rows), 1)
        print("model calls for the repeated sending:", model_calls() - before)

    async def reconnection(self, e):
        await until(lambda: not e.chat.view["running"], 30, "ocioso")
        before = len(e.chat.view["messages"])
        await e.send("Count to five")
        e.socket._ws.transport.abort()
        await until(lambda: not e.state["connection"]["live"], 10, "queda")
        await until(lambda: e.state["connection"]["live"], 30, "reconnection")
        await until(lambda: not e.chat.view["running"], 60, "reply after the drop")
        texts = [m["text"] for m in e.chat.view["messages"]]
        self.assertEqual(texts.count("Count to five"), 1, texts)
        self.assertEqual(len(texts), before + 2, texts)
        stored = await e.api.messages(e.chat.view["session_id"])
        self.assertEqual(sum(m["text"] == "Count to five" for m in stored), 1)

    async def outside_run(self, e):
        """The conversation appears in Sessions and can be reopened."""
        sid = e.chat.view["session_id"]
        await until(lambda: any(s["id"] == sid for s in e.state["sessions"]), 15, "session listed")
        await e.chat.new()
        await e.open_session(sid)
        self.assertTrue(e.chat.view["can_send"])
        await e.send("One more")
        await until(lambda: not e.chat.view["running"], 60, "reply in the reopened session")
        self.assertEqual(e.chat.view["error"], "")

    async def searching(self, e):
        """The search finds the text of a conversation, without highlight marks and without calling the model."""
        sid = e.chat.view["session_id"]
        await asyncio.sleep(2)  # the title of new sessions is generated by the model, after the reply
        before = model_calls()
        hits = await e.search("cinc")  # beginning of a word
        self.assertIn(sid, [h["id"] for h in hits])
        hit = next(h for h in hits if h["id"] == sid)
        self.assertIn("Count to five", hit["snippet"])
        self.assertNotIn(">>>", hit["snippet"])
        self.assertTrue(hit["can_send"] and hit["last_active"])
        self.assertIn(sid, [h["id"] for h in await e.search(sid)])
        self.assertEqual(await e.search("palavraquenaoexiste"), [])
        for odd in ('"', "a OR", "(x AND", "c++ *", "NEAR(", "title: \\"):
            await e.search(odd)
        self.assertEqual(model_calls() - before, 0)

    async def runner(self, e):
        """A KRunner question during another reply runs apart, on the same connection."""
        sid = e.chat.view["session_id"]
        await e.send("Widget question")
        await e.ask("KRunner question")
        self.assertEqual((e.chat.view["session_id"], len(e.background)), (sid, 1), self.notes[-1:])
        self.assertFalse(e.may_exit())
        await until(lambda: [n for n in self.notes if n[0] == "Hermes replied"], 60, "reply notification")
        await until(lambda: not e.chat.view["running"] and e.may_exit(), 60, "both replies")
        self.assertEqual([n[0] for n in self.notes], ["Hermes replied"])
        self.assertNotEqual(self.notes[0][5], sid)
        for session, text in ((sid, "Widget question"), (self.notes[0][5], "KRunner question")):
            rows = await e.api.messages(session)
            self.assertEqual(sum(m["text"] == text for m in rows), 1)
            self.assertEqual(rows[-1]["role"], "assistant")
        self.assertEqual(e.chat.view["error"], "")


if __name__ == "__main__":
    unittest.main()
