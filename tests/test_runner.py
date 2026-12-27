"""Session search and KRunner: what is sent, when, and how the reply comes back."""

import asyncio
import json
import re
import unittest
from configparser import ConfigParser
from unittest import mock

from support import ROOT, EngineCase, until
from hermes_companion import engine as engine_mod, hermes, runner as runner_mod
from hermes_companion.chat import GONE, ChatError
from hermes_companion.runner import PREFIX, Runner, plain, question


class RunnerCase(EngineCase):
    def make_engine(self, **config):
        self.shown = []
        engine = super().make_engine(show_chat=lambda: self.shown.append(True), **config)
        self.runner = Runner(engine)
        return engine

    @property
    def chat(self):
        return self.engine.chat.view

    async def choose(self, query, n=0):
        items = await self.runner.match(query)
        await self.runner.run(items[n]["id"])
        return items[n]

    async def answered(self, count=1):
        await until(lambda: self.titles().count("Hermes replied") == count, what="reply notification")


class Search(RunnerCase):
    async def test_finds_text_titles_and_ids(self):
        await self.online()
        hits = await self.engine.search("  tri ")
        self.assertEqual([h["title"] for h in hits], ["Plan the trip"])
        self.assertEqual(hits[0]["snippet"], "About: Plan the trip")
        self.assertEqual([h["id"] for h in await self.engine.search("local-mock0")], ["local-mock0"])
        self.assertEqual(await self.engine.search("inexistente"), [])
        self.assertEqual(self.mock.model_calls, 0)
        self.assertNotIn("RPC prompt.submit", self.mock.requests)

    async def test_nothing_goes_to_the_cache(self):
        await self.online()
        self.mock.messages["local-mock2"][0]["content"] = "passage-that-only-the-search-sees"
        self.assertTrue(await self.engine.search("passage-that"))
        self.engine._write_cache()
        self.assertNotIn("passage-that", self.engine._cache_file.read_text())
        self.assertNotIn("passage-that", json.dumps(self.engine.state))

    async def test_short_text_and_old_requests_never_reach_the_server(self):
        await self.online()
        self.assertEqual(await self.engine.search("v"), [])
        replies = await asyncio.gather(*(self.engine.search(q) for q in ("vi", "via", "tri", "trip")))
        self.assertEqual([r is None for r in replies], [True, True, True, False])
        self.assertEqual(self.mock.searches, ["vi", "trip"], "one running at a time, and then only the last one")

    async def test_old_session_opens_with_the_right_permission(self):
        """A session outside the recent ones is only known through the search."""
        await self.online()
        self.engine._set("sessions", [])
        await self.engine.search("trip")
        await self.engine.open_session("local-mock2")
        self.assertTrue(self.chat["can_send"])
        await self.engine.search("backup")
        await self.engine.open_session("local-mock0")
        self.assertFalse(self.chat["can_send"])

    async def test_failures_are_explained(self):
        await self.engine.start()
        await until(lambda: self.conn["state"] == "signed_out")
        with self.assertRaisesRegex(ChatError, "Sign in to Hermes"):
            await self.engine.search("trip")
        self.engine.set_visible(True)
        await self.sign_in()
        real = self.mock._private
        self.mock._private = lambda m, p, q, h: (404, [], {}) if p.endswith("/search") else real(m, p, q, h)
        with self.assertRaisesRegex(ChatError, "cannot search"):
            await self.engine.search("trip")
        self.mock.control({"down": True})
        with self.assertRaises(ChatError):
            await self.engine.search("trip")

    def test_projection(self):
        hit = hermes.project_hit({"session_id": "a", "title": "T", "snippet": "one >>>two<<<\n three", "role": "assistant", "source": "telegram", "session_started": 5.0})
        self.assertEqual((hit["snippet"], hit["can_send"], hit["last_active"]), ("one two three", False, 5.0))
        self.assertEqual(hermes.project_hit({"session_id": "a", "title": "T", "snippet": "Session title matched: x", "preview": None})["snippet"], "")
        self.assertEqual(hermes.project_hit({"session_id": "a", "title": "T", "snippet": "SECRET", "role": "tool"})["snippet"], "")
        hermes.project_hit({})


class Asking(RunnerCase):
    async def test_typing_sends_nothing(self):
        await self.online()
        before = len(self.mock.requests)
        text = "hermes what is the forecast for tomorrow?"
        for n in range(len(text) + 1):
            await self.runner.match(text[:n])
        self.assertEqual(self.mock.requests[before:], [])
        self.assertEqual((self.mock.model_calls, self.notes), (0, []))

    async def test_other_queries_get_an_empty_answer(self):
        for query in ("", "h", "hermes", "hermes  ", "hermesx hi", "open hermes now", "firefox"):
            self.assertEqual(await self.runner.match(query), [])

    async def test_prefix_is_the_same_in_the_desktop_file(self):
        """KRunner is the one that filters: a mistake here would make it activate the service at every key press."""
        entry = ConfigParser(interpolation=None, delimiters="=")
        entry.optionxform = str
        entry.read(ROOT / "packaging/io.github.jarodsim.hermescompanion.krunner.desktop")
        entry = entry["Desktop Entry"]
        self.assertEqual(entry["X-Plasma-Runner-Match-Regex"].replace("\\\\", "\\"), PREFIX.pattern)
        self.assertEqual(entry["X-Plasma-API"], "DBus", "DBus2 would activate the service when KRunner opens")
        self.assertLessEqual(int(entry["X-Plasma-Runner-Min-Letter-Count"]), len("hermes x"))

    async def test_question_opens_a_new_chat_and_the_answer_is_always_notified(self):
        await self.engine.stop()
        self.engine = self.make_engine(notify_reply=False)
        await self.online()  # visible and with the reply notification turned off
        item = await self.choose("hermes  What day is it? ")
        self.assertEqual(item["text"], "New chat: What day is it?")
        self.assertFalse(self.engine.may_exit())
        await self.answered()
        self.assertIn("simulated reply", self.notes[0][1])
        self.assertEqual(self.notes[0][5], self.chat["session_id"])
        self.assertEqual(self.chat["messages"][0]["text"], "What day is it?")
        self.assertTrue(self.engine.may_exit())
        self.assertEqual(self.mock.model_calls, 1)

    async def test_continue_uses_the_current_chat(self):
        await self.online(visible=False)
        await self.choose("hermes first one")
        await self.answered()
        sid = self.chat["session_id"]
        item = await self.choose("hermes second one", 1)
        self.assertEqual(item["text"], "Continue “first one”: second one")
        await self.answered(2)
        self.assertEqual((self.chat["session_id"], len(self.chat["messages"])), (sid, 4))
        items = await self.runner.match("hermes third one")
        await self.engine.new_chat()
        await self.runner.run(items[1]["id"])
        self.assertIn("The chat in the widget changed", self.notes[-1][1])
        self.assertIn("third", self.notes[-1][1])
        self.assertEqual(self.mock.model_calls, 2)

    async def test_never_interrupts_a_reply_nor_a_chat_being_read(self):
        await self.online()
        self.mock.delay = 0.03
        await self.engine.send("widget question")
        sid = self.chat["session_id"]
        await self.choose("hermes krunner question")
        self.assertEqual((self.chat["session_id"], self.chat["running"]), (sid, True))
        self.assertEqual(len(self.engine.background), 1)
        await until(lambda: not self.chat["running"])
        await self.answered()
        self.assertIn("Tools appear", self.chat["messages"][-1]["text"])
        await until(lambda: not self.engine.background)
        await self.choose("hermes another")
        self.assertEqual(self.chat["session_id"], sid)
        await self.answered(2)
        self.assertEqual(self.mock.model_calls, 3)
        self.assertEqual(self.mock.requests.count("RPC session.interrupt"), 0)

    async def test_opening_another_chat_does_not_lose_the_answer(self):
        await self.online(visible=False)
        await self.engine.search("trip")
        await self.choose("hermes slow one")
        asked = self.chat["session_id"]
        await self.engine.open_session("local-mock2")
        self.assertEqual(self.chat["session_id"], "local-mock2")
        self.assertFalse(self.engine.may_exit())
        await self.engine.open_session(asked)  # goes back to it, still in progress
        self.assertEqual((self.chat["session_id"], self.engine.background), (asked, []))
        await self.engine.new_chat()
        self.assertEqual(self.chat["session_id"], "")
        await self.answered()
        self.assertEqual(self.mock.model_calls, 1)
        await until(lambda: self.engine.may_exit() and not self.engine.background)

    async def test_approval_in_the_background_can_be_answered(self):
        await self.online()
        await self.engine.send("primeiro")
        await self.choose("hermes approve")
        note = await until(lambda: next((n for n in self.notes if n[0] == "Hermes asks for approval"), None))
        await until(lambda: not self.chat["running"])
        await self.engine.present(note[5])
        self.assertEqual(self.shown, [True])
        await self.engine.answer(self.chat["prompt"]["id"], "deny")
        await self.answered()

    async def test_dropped_connection_never_sends_twice(self):
        real = self.mock._rpc

        def swallow(method, params):
            result = real(method, params)
            if method == "prompt.submit" and self.mock.requests.count("RPC prompt.submit") == 1:
                self.mock.control({"drop_ws": True})
            return result
        self.mock._rpc = swallow
        with mock.patch.multiple(engine_mod, BACKOFF_BASE=0.02, BACKOFF_MAX=0.05):
            await self.online()
            await self.choose("hermes only once")
            await self.answered()
        self.assertEqual(self.mock.requests.count("RPC prompt.submit"), 2)
        self.assertEqual(self.mock.model_calls, 1)

    async def test_background_answer_survives_a_drop(self):
        with mock.patch.multiple(engine_mod, BACKOFF_BASE=0.02, BACKOFF_MAX=0.05):
            await self.online()
            self.mock.delay = 0.03
            await self.engine.send("from the widget")
            await self.choose("hermes from krunner")
            self.mock.control({"drop_ws": True})
            await self.answered()
            await until(lambda: not self.chat["running"])
        self.assertEqual(self.mock.model_calls, 2)

    async def test_deleted_chat_ends_the_wait_and_says_so(self):
        """Neither the question in the background nor the connection gets stuck on a deleted conversation."""
        with mock.patch.multiple(engine_mod, BACKOFF_BASE=0.02, BACKOFF_MAX=0.05):
            await self.online()
            self.mock.delay = 0.03
            await self.engine.send("from the widget")
            await self.choose("hermes from krunner")
            sid = self.engine.background[0].view["session_id"]
            self.mock.control({"delete_session": sid, "drop_ws": True})
            await until(lambda: self.notes, what="avisar")
            await until(lambda: not self.chat["running"] and self.conn["live"], what="the chat of the widget goes on")
        self.assertEqual((self.titles(), self.notes[0][1]), (["Hermes: error in the reply"], GONE))
        self.assertTrue(self.engine.may_exit() and not self.engine.background)
        self.assertEqual((self.chat["gone"], self.chat["messages"][-1]["role"]), (False, "assistant"))

    async def test_failed_answer(self):
        await self.online()
        await self.choose("hermes fail")
        await until(lambda: self.notes)
        self.assertEqual(self.notes[0][:2], ("Hermes: error in the reply", "Simulated model failure"))

    async def test_without_setup_or_login_the_text_comes_back(self):
        self.engine = self.make_engine(url="")
        await self.engine.start()
        item = await self.choose("hermes do not lose me")
        self.assertEqual((item["text"], item["sub"]), ("Hermes is not configured", "Nothing will be sent"))
        self.assertIn("do not lose me", self.notes[-1][1])
        self.engine = self.make_engine()
        await self.engine.start()
        await until(lambda: self.conn["state"] == "signed_out")
        item = await self.choose("hermes nor me")
        self.assertEqual(item["text"], "Not signed in to Hermes")
        self.assertIn("nor me", self.notes[-1][1])
        self.assertEqual(self.mock.model_calls, 0)

    async def test_offline_tries_once_and_returns_the_text(self):
        await self.online(visible=False)
        self.mock.control({"down": True})
        await until(lambda: self.conn["state"] == "offline")
        items = await self.runner.match("hermes still there?")
        self.assertIn("unreachable", items[0]["sub"])
        await self.runner.run(items[0]["id"])
        self.assertEqual(self.notes[-1][0], "Question not sent to Hermes")
        self.assertIn("still there?", self.notes[-1][1])
        self.mock.control({"down": False})
        await self.runner.run(items[0]["id"])
        await self.answered()
        self.assertEqual(self.mock.model_calls, 1)

    async def test_question_asked_while_the_service_starts(self):
        await self.online()
        await self.engine.stop()
        self.engine = self.make_engine()
        starting = asyncio.create_task(self.engine.start())
        await self.choose("hermes i am early")
        await starting
        await self.answered()
        self.assertEqual(self.mock.model_calls, 1)

    async def test_gives_up_only_after_a_long_outage(self):
        await self.online(visible=False)
        self.mock.delay = 0.2
        await self.choose("hermes slow one")
        self.mock.control({"down": True})
        await until(lambda: not self.conn["live"])
        self.assertFalse(self.engine.may_exit())
        with mock.patch.object(engine_mod, "GIVE_UP_AFTER", -1):
            self.assertTrue(self.engine.may_exit())
        self.assertIn("the reply is in Sessions", self.notes[-1][1])
        self.assertTrue(self.engine.may_exit())

    async def test_stale_item_sends_nothing(self):
        await self.online()
        await self.runner.run("ask-old-1")
        await self.runner.run("note-old-1")
        self.assertEqual(self.titles(), ["Question not sent to Hermes"])
        self.assertEqual(self.mock.model_calls, 0)


class Finding(RunnerCase):
    async def test_search_waits_for_a_pause_and_opens_the_choice(self):
        await self.online()
        text = "hermes sessions trip"
        with mock.patch.object(runner_mod, "DEBOUNCE", 0.05):
            replies = await asyncio.gather(*(self.runner.match(text[:n]) for n in range(len("hermes sessions t"), len(text) + 1)))
        self.assertEqual(self.mock.searches, ["trip"])
        self.assertEqual(replies[-2], [])
        item = replies[-1][0]
        self.assertEqual(item["text"], "Plan the trip")
        self.assertEqual(item["sub"], "Dashboard · About: Plan the trip")
        await self.runner.run(item["id"])
        self.assertEqual((self.chat["session_id"], self.shown), ("local-mock2", [True]))
        self.assertEqual(self.mock.model_calls, 0)

    async def test_search_items_never_send(self):
        """An Enter pressed too early must not become a question."""
        await self.online()
        with mock.patch.object(runner_mod, "DEBOUNCE", 0):
            for query in ("hermes sessions", "hermes sessao t", "hermes SESSÕES nothing like it", "hermes session backup", "hermes sessoes backup"):
                for item in await self.runner.match(query):
                    self.assertFalse(item["id"].startswith("ask"), item)
                    await self.runner.run(item["id"])
            self.assertIn("read-only", (await self.runner.match("hermes sessions backup"))[0]["sub"])
        self.assertNotIn("RPC prompt.submit", self.mock.requests)

    async def test_errors_become_items(self):
        await self.engine.start()
        await until(lambda: self.conn["state"] == "signed_out")
        with mock.patch.object(runner_mod, "DEBOUNCE", 0):
            self.assertIn("Sign in to Hermes", (await self.runner.match("hermes sessions trip"))[0]["text"])

    def test_text(self):
        self.assertEqual(question("HERMES   hi  all "), "hi  all")
        self.assertEqual(plain("a\x00\n<b>\ud800"), "a <\u200cb>")
        self.assertTrue(re.match(PREFIX, "hermes x"))


if __name__ == "__main__":
    unittest.main()
