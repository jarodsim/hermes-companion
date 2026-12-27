"""Attachments and context: what can be attached, what leaves the computer and what happens when something fails."""

import asyncio
import json
import logging
import os
import re
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote, unquote

from support import EngineCase, until
from hermes_companion import attach, engine as engine_mod
from hermes_companion.attach import AttachError, compose, from_paste, from_text, from_url, split, tidy
from hermes_companion.chat import ChatError
from hermes_companion.hermes import project_session

PNG = b"\x89PNG\r\n\x1a\n" + b"made-up image " * 40
KIB, MIB = 1024, 1024 * 1024


class Choosing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def file(self, name, data=b"made-up text\n"):
        (self.dir / name).parent.mkdir(parents=True, exist_ok=True)
        (self.dir / name).write_bytes(data)
        return "file://" + quote(str(self.dir / name))

    def sized(self, name, size, head=b"x"):
        url = self.file(name, head)
        os.truncate(self.dir / name, size)
        return url

    def refused(self, url, reason):
        with self.assertRaises(AttachError) as caught:
            from_url(url)
        self.assertIn(reason, str(caught.exception))
        self.assertNotIn(str(self.dir), str(caught.exception))

    def test_only_regular_local_files(self):
        self.file("a.txt")
        (self.dir / "folder").mkdir()
        (self.dir / "broken").symlink_to(self.dir / "nothing")
        (self.dir / "link").symlink_to(self.dir / "a.txt")
        (self.dir / "link-folder").symlink_to(self.dir / "folder")
        os.mkfifo(self.dir / "fifo")
        with socket.socket(socket.AF_UNIX) as s:
            s.bind(str(self.dir / "soquete"))
        for name in ("folder", "fifo", "soquete", "link-folder"):
            self.refused(f"file://{self.dir}/{name}", "only regular files")
        self.refused("file:///dev/zero", "only regular files")
        self.refused(f"file://{self.dir}/broken", "does not exist")
        self.refused(f"file://{self.dir}/vanished", "no longer exists")
        self.refused(self.file("vazio.txt", b""), "vazio")
        for url in ("https://exemplo.test/a.png", "file://other-computer/a.txt", "/etc/hostname", "", "smb://x/y", "data:text/plain,x"):
            self.refused(url, "Only files on this computer")
        self.refused(f"file://{self.dir}/a%00b", "could not be opened")
        self.assertEqual(from_url(f"file://{self.dir}/link").size, 13)
        if os.getuid():
            self.file("locked")
            (self.dir / "locked").chmod(0)
            self.refused(f"file://{self.dir}/locked", "no permission")

    def test_limits_come_before_any_transfer(self):
        self.assertEqual(from_url(self.sized("ok.bin", 16 * MIB)).kind, "file")
        self.refused(self.sized("large.bin", 16 * MIB + 1), "limit of 16 MB")
        self.assertEqual(from_url(self.sized("ok.png", 25 * MIB, PNG)).kind, "image")
        self.refused(self.sized("large.png", 25 * MIB + 1, PNG), "limit of 25 MB")
        with self.assertRaises(AttachError):
            from_text("x" * 50_001)
        with self.assertRaises(AttachError):
            from_paste(PNG + b"\0" * attach.MAX_PASTE, self.dir)

    def test_the_type_comes_from_the_content(self):
        self.assertEqual(from_url(self.file("photo.txt", PNG)).mime, "image/png")
        self.assertEqual(from_url(self.file("falsa.png", b"not an image")).kind, "file")
        self.assertEqual(from_url(self.file("d.svg", b"<svg/>")).kind, "file")
        self.assertEqual(from_url(self.file("a.webp", b"RIFF\0\0\0\0WEBPVP8 ")).mime, "image/webp")
        for bad in (b"", b"<html>", b"BM123"):
            with self.assertRaises(AttachError):
                from_paste(bad, self.dir)

    def test_hostile_and_odd_names(self):
        item = from_url(self.file("a\nb\u202egnp.exe"))
        self.assertEqual(item.name, "a_b_gnp.exe")
        (self.dir / os.fsdecode(b"lat\xe7in.txt")).write_bytes(b"x")
        item = from_url(f"file://{self.dir}/lat%E7in.txt")
        json.dumps(item.view()).encode()  # must fit in D-Bus
        image = self.dir / os.fsdecode(b"\xe7.png")
        image.write_bytes(PNG)
        self.assertTrue(from_url(f"file://{self.dir}/%E7.png").view()["thumb"].endswith("%E7.png"))
        for name, wire in (("Relatório de março.pdf", "Relatorio de marco.pdf"), ("写真.png", "file.png"), ('a";x\r\n.txt', "a-x-.txt"), (".env", "file.env")):
            self.assertEqual(attach.wire_name(name), wire)

    def test_credentials_are_pointed_out(self):
        for name in ("id_rsa", "id_ed25519", ".env", ".env.producao", "loja.env", "chaves.kdbx", "server.key", "kdewallet.kwl", "wallet.dat",
                     ".ssh/config", ".aws/credentials", ".netrc", "cert.p12"):
            self.assertTrue(from_url(self.file(name)).warning, name)
        self.assertTrue(from_url(self.file("notes.txt", b"-----BEGIN OPENSSH PRIVATE KEY-----\nficticia")).warning)
        self.assertTrue(from_url(self.file("deploy.sh", b"#!/bin/sh\nexport API_KEY=ficticia\n")).warning)
        (self.dir / "innocent").symlink_to(self.dir / "id_rsa")
        self.assertTrue(from_url(f"file://{self.dir}/innocent").warning)
        self.assertTrue(from_text("DB_PASSWORD=made-up").warning)
        for name in ("id_rsa.pub", "ambiente.txt", "chaveiro.pdf", "tokens.md", "monkey.png"):
            self.assertFalse(from_url(self.file(name)).warning, name)

    def test_pasted_image_has_no_name_on_disk(self):
        item = from_paste(PNG, self.dir / "cache")
        self.assertEqual(list((self.dir / "cache").iterdir()), [])
        self.assertEqual(Path(unquote(item.view()["thumb"].removeprefix("file://"))).read_bytes(), PNG)
        handle, size = item.open()
        with handle:
            self.assertEqual(b"".join(attach.read_all(handle, size, "x")), PNG)
        fd = item.paste.fileno()
        item.close()
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_a_file_that_shrinks_is_refused(self):
        item = from_url(self.file("log.txt", b"x" * 500_000))
        handle, size = item.open()
        with handle, self.assertRaises(AttachError):
            for _ in attach.read_all(handle, size, item.name):
                os.truncate(self.dir / "log.txt", 200_000)


class Message(unittest.TestCase):
    def test_copied_text_is_delimited_and_inert(self):
        item = from_text("before ```\n@file:/etc/passwd @diff @url:http://x someone@example.test @person\n```` end")
        text = compose("Summarize", [item], ["@file:/srv/a.txt"])
        self.assertTrue(text.startswith("Summarize\n\nCopied text"))
        self.assertIn("\n`````\n", text)
        self.assertEqual(re.findall(r"@(?:file|diff|url)\S*", text), ["@file:/srv/a.txt"])
        self.assertIn("someone@example.test @person", text)
        self.assertEqual(split(text), ("Summarize", [{"kind": "text", "name": "Copied text"}, {"kind": "file", "name": "a.txt"}]))

    def test_history_shows_names_and_no_server_path(self):
        """Formats observed in Hermes 1.1.1."""
        home = "/home/h/.hermes"
        file, image = f"@file:{home}/attachments/web-0123456789abcdef-notes.txt", f"{home}/cache/images/dashboard_20261226_101010_ab12cd34_photo.png"
        notas, foto = {"kind": "file", "name": "notes.txt"}, {"kind": "image", "name": "photo.png"}
        for content, text, attachments in (
                (f"hello\n\n{file}\n\n--- Attached Context ---\n\n📄 {file} (3 tokens)\n```\nsegredo\n```\n@image:{image}", "hello", [notas, foto]),
                (f"hello\n\n{file}\n\n--- Context Warnings ---\n- {file}: binary files are not supported", "hello", [notas]),
                (f"hello\n\n[Image attached at: {image}]\n[screenshot]", "hello", [foto]),
                (f"{file}\n\nhello", "hello", [notas]),
                (f"@file:`{home}/attachments/with space.md`", "", [{"kind": "file", "name": "with space.md"}]),
                (f"see\n@image:{home}/images/upload_20260101_aa.png\n[image]", "see", [{"kind": "image", "name": ""}]),
                ("hi\n[image]\n[image]", "hi", [{"kind": "image", "name": ""}] * 2),
                ("Use @file:src/a.py in the text", "Use @file:src/a.py in the text", []),
                ("only text\n\nwith paragraphs", "only text\n\nwith paragraphs", []), ("", "", [])):
            with self.subTest(content[:40]):
                self.assertEqual(split(content), (text, attachments))

    def test_titles_have_no_server_path(self):
        path = "/home/h/.hermes/attachments/web-0123456789abcdef-notes.txt"
        self.assertEqual(tidy(f"Summarize @file:{path}"), "Summarize notes.txt")
        self.assertEqual(tidy("Summarize @file:/home/h/.hermes/atta..."), "Summarize attachment")
        for header in ("Copied text, included as context:", "Texto copiado, incluído como contexto:"):  # the second, up to 0.5.0
            self.assertEqual(tidy(f"Compare {header} ``` secret"), "Compare")
            self.assertEqual(split(f"Compare\n\n{header}\n```\nsecret\n```"), ("Compare", [{"kind": "text", "name": "Copied text"}]))
        self.assertEqual(tidy("Write to a@b.test"), "Write to a@b.test")
        s = project_session({"id": "x", "title": None, "preview": f"hello @file:{path}"})
        self.assertEqual((s["title"], s["preview"]), ("hello notes.txt", "hello notes.txt"))


class AttachCase(EngineCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for name, value in (("BACKOFF_BASE", 0.02), ("BACKOFF_MAX", 0.05)):
            p = mock.patch.object(engine_mod, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.files = Path(self.dir.name) / "secret-folder"
        self.files.mkdir()

    def file(self, name="notes.txt", data=b"made-up content\n"):
        (self.files / name).write_bytes(data)
        return "file://" + quote(str(self.files / name))

    @property
    def draft(self):
        return self.engine.state["draft"]

    @property
    def chat(self):
        return self.engine.chat.view

    def count(self, request):
        return self.mock.requests.count(request)

    async def deliver(self, text="Summarize"):
        token = await self.engine.send(text)
        self.assertTrue(token)
        await until(lambda: self.draft["outcome"]["id"] == token, what="finish sending")
        return self.draft["outcome"]


class Sending(AttachCase):
    async def test_files_image_and_context_arrive_once(self):
        await self.online()
        await self.engine.add_files([self.file("Relatório de março.txt"), self.file("photo.png", PNG), self.file("Relatório de março.txt")])
        await self.engine.add_image(PNG)
        await self.engine.add_text("copied passage")
        self.assertEqual([(i["kind"], i["name"]) for i in self.draft["items"]], [
            ("file", "Relatório de março.txt"), ("image", "photo.png"), ("image", "pasted-image.png"), ("text", "Copied text")])
        self.assertEqual([r for r in self.mock.requests if "upload" in r or "attach" in r], [], "nothing leaves before sending")
        self.assertEqual((await self.deliver())["error"], "")
        self.assertEqual((self.draft["items"], self.draft["sending"]), ([], False))
        await until(lambda: not self.chat["running"])
        text, images, _ = next(iter(self.mock.admitted.values()))
        self.assertTrue(text.startswith("Summarize\n\nCopied text, included as context:\n```\ncopied passage\n```\n\n@file:"))
        self.assertEqual([self.mock.uploads[i["path"]][1] for i in images], [PNG, PNG])
        self.assertIn(("Relatorio de marco.txt", b"made-up content\n"), self.mock.uploads.values())
        self.assertEqual([m["role"] for m in self.chat["messages"]], ["user", "assistant"])
        names = [a["name"] for a in self.chat["messages"][0]["attachments"]]
        self.assertEqual(names, ["Relatório de março.txt", "photo.png", "pasted-image.png", "Copied text"])
        await self.engine.open_session(self.chat["session_id"])
        first = self.chat["messages"][0]
        self.assertEqual((first["text"], [a["name"] for a in first["attachments"]]),
                         ("Summarize", ["Copied text", "Relatorio-de-marco.txt", "photo.png", "pasted-image.png"]))

    async def test_server_gets_names_only_and_nothing_is_recorded(self):
        noisy = logging.getLogger("websockets")
        self.addCleanup(noisy.setLevel, noisy.level)
        noisy.setLevel(logging.WARNING)  # as in ``service.main``
        with self.assertLogs(level="DEBUG") as logs:
            logging.getLogger().debug("beginning")
            await self.online()
            await self.engine.add_files([self.file("confidential-name.txt", b"confidential-body")])
            await self.engine.add_text("confidential-passage")
            await self.deliver("confidential-text")
            await until(lambda: not self.chat["running"])
            await self.engine.add_files([self.file("confidential-name.txt", b"confidential-body")])
            self.mock.control({"cut_upload": True})
            await self.deliver("confidential-text")
        self.engine._write_cache()
        sent = json.dumps([self.mock.frames, [n for n, _ in self.mock.uploads.values()], self.mock.requests])
        self.assertIn("confidential-name", sent)
        for secret in ("secret-folder", self.dir.name, socket.gethostname()):
            self.assertNotIn(secret, sent)
        kept = "\n".join(logs.output) + self.engine._cache_file.read_text()
        for secret in ("secret-folder", "confidential-body", "confidential-passage", "confidential-name"):
            self.assertNotIn(secret, kept)

    async def test_server_without_the_file_route(self):
        """``hermes serve``: the file goes in chunks over the WebSocket."""
        await self.online()
        self.mock.control({"no_files": True})
        data = os.urandom(1_000_001)
        await self.engine.add_files([self.file("data.bin", data)])
        self.assertEqual((await self.deliver(""))["error"], "")
        self.assertIn(("data.bin", data), self.mock.uploads.values())
        await until(lambda: not self.chat["running"])
        self.assertEqual(self.chat["messages"][0]["text"], "See the attachment.")

    async def test_limits_of_the_draft_and_of_the_server(self):
        await self.online()
        with self.assertRaisesRegex(ChatError, "limit is 10"):
            await self.engine.add_files([self.file(f"{n}.txt") for n in range(12)])
        self.assertEqual(len(self.draft["items"]), 10)
        for item in self.draft["items"]:
            self.engine.remove_attachment(item["id"])
        with self.assertRaisesRegex(ChatError, "nothing.txt"):
            await self.engine.add_files([f"file://{self.files}/nothing.txt", self.file()])
        self.assertEqual(len(self.draft["items"]), 1, "the valid ones enter even with an invalid one in the middle")
        with mock.patch("mock_hermes.MAX_FILE", 4), mock.patch("mock_hermes.FORM_SLACK", 0):
            outcome = await self.deliver()
        self.assertIn("too large", outcome["error"])
        self.assertEqual((outcome["text"], len(self.draft["items"]), self.mock.model_calls), ("Summarize", 1, 0))

    async def test_read_only_conversations_take_nothing(self):
        await self.online()
        await until(lambda: self.engine.state["sessions"])
        await self.engine.open_session("local-mock0")
        for call in (self.engine.add_files([self.file()]), self.engine.add_text("x"), self.engine.add_image(PNG)):
            with self.assertRaisesRegex(ChatError, "read-only"):
                await call


class Failing(AttachCase):
    async def test_cancel_keeps_the_draft_and_sends_nothing(self):
        await self.online()
        self.mock.control({"slow_upload": True})
        await self.engine.add_files([self.file("large.bin", b"x" * 8 * MIB)])
        token = await self.engine.send("Summarize")
        await until(lambda: self.draft["progress"] > 0.02, what="andamento")
        self.assertFalse(self.engine.may_exit())
        for refused in (self.engine.new_chat(), self.engine.open_session("local-mock1"), self.engine.send("outra"), self.engine.add_text("x")):
            with self.assertRaisesRegex(ChatError, "is being sent"):
                await refused
        await self.engine.cancel_send()
        self.assertEqual(self.draft["outcome"], {"id": token, "error": "Sending cancelled", "text": "Summarize"})
        self.assertEqual((len(self.draft["items"]), self.draft["sending"], self.chat["messages"]), (1, False, []))
        self.assertTrue(self.engine.may_exit())
        self.mock.control({"slow_upload": False})
        self.assertEqual((await self.deliver())["error"], "")
        self.assertEqual((self.mock.model_calls, self.count("RPC prompt.submit")), (1, 1))

    async def test_drop_during_transfer_reuses_what_arrived(self):
        await self.online()
        await self.engine.add_files([self.file("a.bin", b"a" * 300_000), self.file("b.bin", b"b" * 300_000)])
        real, seen = self.mock._file_upload, []

        def upload(headers, raw):
            seen.append(1)
            self.mock.control({"cut_upload": len(seen) == 1})
            return real(headers, raw)
        self.mock._file_upload = upload
        outcome = await self.deliver()
        self.assertIn("Nothing was sent", outcome["error"])
        self.assertEqual((outcome["text"], len(self.draft["items"]), self.mock.model_calls), ("Summarize", 2, 0))
        await until(lambda: self.conn["live"])
        self.assertEqual((await self.deliver())["error"], "")
        self.assertEqual(sorted(n for n, _ in self.mock.uploads.values()), ["a.bin", "a.bin", "b.bin", "b.bin"], "each one: received and linked, once")

    async def test_a_file_changed_between_attempts_is_sent_again(self):
        await self.online()
        await self.engine.add_files([self.file(data=b"version one")])
        self.mock.control({"no_ws": True})
        self.engine._conn(live=True)  # the connection loss was not noticed yet
        self.assertTrue((await self.deliver())["error"])
        self.file(data=b"version two")
        self.mock.control({"no_ws": False})
        await until(lambda: self.conn["live"] and self.engine.socket._ws)
        self.assertEqual((await self.deliver())["error"], "")
        self.assertIn(b"version two", [c for p, (_, c) in self.mock.uploads.items() if "/attachments/" in p])

    async def test_unconfirmed_send_neither_runs_nor_attaches_twice(self):
        await self.online()
        real = self.mock._rpc

        def swallow(method, params):
            result = real(method, params)
            if method == "prompt.submit" and self.count("RPC prompt.submit") == 1:
                self.mock.control({"drop_ws": True})
            return result
        self.mock._rpc = swallow
        await self.engine.add_files([self.file(), self.file("photo.png", PNG)])
        await self.deliver()
        await until(lambda: self.count("RPC prompt.submit") == 2, what="reenviar")
        await until(lambda: not self.chat["running"])
        submits = [json.loads(f)["params"] for f in self.mock.frames if '"prompt.submit"' in f]
        self.assertEqual(submits[0], submits[1])
        self.assertEqual((self.mock.model_calls, self.count("RPC file.attach"), self.count("POST /api/chat/image-upload")), (1, 1, 1))
        self.assertEqual([m["role"] for m in self.chat["messages"]], ["user", "assistant"])
        self.assertEqual(self.draft["items"], [])

    async def refusing(self, reason="session_busy", drop=False):
        real = self.mock._rpc

        def refuse(method, params):
            if method == "prompt.submit":
                if drop and self.count("RPC prompt.submit") == 1:
                    self.mock.control({"drop_ws": True})
                raise LookupError(reason)
            return real(method, params)
        self.mock._rpc = refuse
        return real

    async def test_refused_message_comes_back_whole(self):
        await self.online()
        real = await self.refusing()
        with self.assertRaisesRegex(ChatError, "session_busy"):
            await self.engine.send("without attachment")
        self.assertEqual((self.chat["messages"], self.chat["running"]), ([], False))
        await self.engine.add_files([self.file()])
        outcome = await self.deliver()
        self.assertEqual((outcome["error"], outcome["text"], len(self.draft["items"])), ("session_busy", "Summarize", 1))
        self.assertEqual((self.chat["messages"], self.chat["running"]), ([], False))
        self.mock._rpc = real
        self.assertEqual((await self.deliver())["error"], "")

    async def test_refusal_after_reconnecting_comes_back_too(self):
        await self.online()
        await self.refusing(drop=True)
        await self.engine.add_files([self.file()])
        await self.engine.send("Summarize")
        await until(lambda: self.draft["outcome"]["error"], what="devolver")
        self.assertEqual((self.draft["outcome"]["text"], len(self.draft["items"]), self.chat["messages"]), ("Summarize", 1, []))

    async def test_deleted_chat_returns_the_draft_for_a_new_one(self):
        await self.online()
        real = self.mock._rpc
        for drop in (False, True):
            with self.subTest(drop=drop):
                await self.engine.new_chat()
                await self.engine.send("hello")
                await until(lambda: not self.chat["running"])
                sid, calls = self.chat["session_id"], self.mock.model_calls

                def vanish(method, params):
                    if method == "prompt.submit" and params["session_id"] == sid:
                        self.mock.control({"delete_session": sid, "drop_ws": drop})
                    return real(method, params)
                self.mock._rpc = vanish
                await self.engine.add_files([self.file(), self.file("photo.png", PNG)])
                await self.engine.send("Summarize")
                await until(lambda: self.chat["gone"] and self.draft["items"] and not self.draft["sending"], what="devolver")
                self.assertEqual((self.draft["outcome"]["text"], len(self.draft["items"])), ("Summarize", 2))
                self.assertEqual([m["role"] for m in self.chat["messages"]], ["user", "assistant"])
                await until(lambda: self.engine.state["connection"]["live"], what="reconectar")
                await self.engine.new_chat()
                self.assertEqual((await self.deliver())["error"], "")
                await until(lambda: not self.chat["running"])
                self.assertEqual((self.mock.model_calls, self.draft["items"]), (calls + 1, []))

    async def test_expired_login_during_the_transfer(self):
        await self.online()
        await self.engine.add_files([self.file()])
        self.mock.control({"expire": True})
        outcome = await self.deliver()
        self.assertTrue(outcome["error"])
        self.assertEqual((self.conn["state"], len(self.draft["items"])), ("signed_out", 1))

    async def test_unseen_failure_is_announced_without_the_name(self):
        await self.online(visible=False)
        await self.engine.add_files([self.file("confidential-name.txt")])
        self.mock.control({"cut_upload": True})
        await self.deliver()
        note = next(n for n in self.notes if n[0] == "Message not sent to Hermes")
        self.assertIn("are still in the widget", note[1])

    async def test_new_address_cancels_and_uploads_again(self):
        await self.online()
        await self.engine.add_files([self.file("large.bin", b"x" * 4 * MIB)])
        self.mock.control({"slow_upload": True})
        await self.engine.send("Summarize")
        await until(lambda: self.draft["progress"] > 0)
        await self.engine.configure({"url": self.mock.url.replace("127.0.0.1", "localhost")})
        self.assertEqual((self.draft["sending"], len(self.draft["items"]), self.draft["outcome"]["text"]), (False, 1, "Summarize"))


class Hidden(AttachCase):
    async def test_the_draft_disappears_and_comes_back(self):
        await self.online()
        await self.engine.add_files([self.file("confidential-name.png", PNG)])
        await self.engine.add_text("confidential-passage")
        self.emitted.clear()
        await self.engine.set_privacy(True)
        shown = json.dumps([self.engine.view(), self.emitted])
        for secret in ("confidential-name", "confidential-passage", "secret-folder"):
            self.assertNotIn(secret, shown)
        for call in (self.engine.add_files([self.file()]), self.engine.add_text("x"), self.engine.send("blindly")):
            with self.assertRaisesRegex(ChatError, "privacy mode"):
                await call
        await self.engine.set_privacy(False)
        self.assertEqual(len(self.engine.view()["draft"]["items"]), 2)

    async def test_a_transfer_goes_on_without_showing(self):
        await self.online()
        self.mock.control({"slow_upload": True})
        await self.engine.add_files([self.file("confidential-name.bin", b"x" * 4 * MIB)])
        await self.engine.send("confidential-text")
        await until(lambda: self.draft["progress"] > 0)
        await self.engine.set_privacy(True)
        self.emitted.clear()
        self.mock.control({"cut_upload": True})
        await until(lambda: not self.draft["sending"])
        self.assertEqual([s for s, _ in self.emitted if s == "draft"], [], "does not wake the interface")
        self.assertNotIn("confidential", json.dumps([self.emitted, self.notes, self.engine.view()]))
        await self.engine.set_privacy(False)
        self.assertEqual(self.engine.view()["draft"]["outcome"]["text"], "confidential-text")

    async def test_errors_do_not_reveal_the_address(self):
        await self.online()
        await self.engine._apply_config(self.engine.config.updated({"privacy_manual": True, "privacy_show_chat": True}))
        await self.engine.add_files([self.file()])
        with mock.patch("socket.getaddrinfo", side_effect=OSError("Could not resolve")):
            await self.deliver()
        self.assertIn("127.0.0.1", self.mock.url)
        self.assertNotIn("127.0.0.1", json.dumps([self.engine.view()["draft"], self.notes]))


if __name__ == "__main__":
    unittest.main()
