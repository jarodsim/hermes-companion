import asyncio
import json
import time
import unittest
from unittest import mock

from support import EngineCase, browser_login, until
from hermes_companion import auth as auth_mod, engine as engine_mod
from hermes_companion.chat import GONE, ChatError


class Reading(EngineCase):
    async def test_public_status_before_login(self):
        await self.engine.start()
        await until(lambda: self.conn["state"] == "signed_out")
        self.assertTrue(self.engine.state["status"]["gateway_running"])
        self.assertEqual(self.engine.state["sessions"], [])

    async def test_all_sections_without_any_model_call(self):
        await self.online()
        s = self.engine.state
        await until(lambda: s["sessions"] and s["usage"] and s["memory"])
        self.assertEqual(self.conn["user"], "demo")
        self.assertEqual(s["memory"], {"active": "hindsight", "status": "ready"})
        self.assertEqual([p["id"] for p in s["status"]["platforms"]], ["discord", "telegram"])
        self.assertFalse(next(x for x in s["sessions"] if x["source"] == "telegram")["can_send"])
        self.assertNotIn("MUST NEVER", json.dumps(s))
        self.engine.refresh()
        await asyncio.sleep(0.3)
        self.assertEqual(self.mock.model_calls, 0)
        self.assertNotIn("RPC prompt.submit", self.mock.requests)

    async def test_hidden_widget_reads_only_what_notifications_need(self):
        await self.online(visible=False)
        self.mock.broadcast("sessions.changed")
        await asyncio.sleep(0.3)
        for path in ("/api/sessions", "/api/analytics/usage", "/api/memory"):
            self.assertNotIn(f"GET {path}", self.mock.requests)
        self.engine.set_visible(True)
        await until(lambda: self.engine.state["sessions"], what="read on opening")

    async def test_event_burst_is_coalesced(self):
        await self.online()
        await until(lambda: self.engine.state["sessions"])
        before = self.mock.requests.count("GET /api/sessions")
        for _ in range(50):
            self.mock.broadcast("sessions.changed")
        await asyncio.sleep(0.5)
        self.assertLessEqual(self.mock.requests.count("GET /api/sessions") - before, 1)

    async def test_missing_route_does_not_break_the_rest(self):
        real = self.mock._private
        self.mock._private = lambda m, p, q, h: (404, [], {"detail": "Not Found"}) if p == "/api/analytics/usage" else real(m, p, q, h)
        await self.online()
        await until(lambda: self.engine.state["sessions"] and self.engine.state["memory"])
        self.engine.refresh(force=False)
        await asyncio.sleep(0.2)
        self.assertEqual(self.conn["state"], "online")
        self.assertEqual(self.mock.requests.count("GET /api/analytics/usage"), 1)

    async def test_cache_shows_last_data_while_offline(self):
        await self.online()
        await until(lambda: self.engine.state["sessions"])
        await self.engine.stop()
        self.mock.control({"down": True})
        self.engine = self.make_engine()
        self.assertTrue(self.engine.state["sessions"])
        self.assertGreater(self.conn["last_ok"], 0)
        await self.engine.start()
        await until(lambda: self.conn["state"] == "offline")
        self.assertTrue(self.engine.state["sessions"])

    async def test_changing_server_discards_data_and_login(self):
        await self.online()
        await until(lambda: self.engine.state["sessions"])
        await self.engine.configure({"url": "http://127.0.0.1:1"})
        self.assertEqual(self.engine.state["sessions"], [])
        await until(lambda: self.conn["state"] == "offline")
        self.assertFalse(await self.engine.auth.load())


class Login(EngineCase):
    async def test_refresh_token_only_and_restart_without_new_login(self):
        await self.online()
        saved = self.wallet.load(self.mock.url)
        self.assertEqual(set(saved), {"refresh_token", "provider", "user", "login_id"})
        self.assertNotIn(saved["refresh_token"], json.dumps(self.engine.state))
        await self.engine.stop()
        self.assertNotIn(saved["refresh_token"], self.engine._cache_file.read_text())
        self.engine = self.make_engine()
        await self.engine.start()
        await until(lambda: self.conn["live"], what="sign in again with the saved token")

    async def test_wallet_not_ready_at_session_start(self):
        await self.online()
        await self.engine.stop()
        real, calls = self.wallet.load, []

        def load(key):
            calls.append(key)
            return real(key) if len(calls) > 1 else None
        self.wallet.load = load
        with mock.patch.object(auth_mod, "LOAD_RETRY", 0.05):
            self.engine = self.make_engine(poll_visible=5)
            await self.engine.start()
            await until(lambda: self.conn["state"] == "signed_out")
            await asyncio.sleep(0.1)
            self.engine._fetched.clear()
            self.engine.refresh()
            await until(lambda: self.conn["live"], what="read the wallet on the second attempt")

    async def test_wallet_is_not_asked_forever(self):
        with mock.patch.object(auth_mod, "LOAD_RETRY", 0), mock.patch.object(self.wallet, "load", return_value=None) as load:
            for _ in range(10):
                await self.engine.start() if not self.engine.auth else await self.engine.auth.load()
            self.assertEqual(load.call_count, 3)

    async def test_wrong_state_is_refused(self):
        await self.engine.start()
        url = await self.engine.sign_in()
        port = url.split("127.0.0.1%3A")[1].split("%2F")[0]
        reader, writer = await asyncio.open_connection("127.0.0.1", int(port))
        writer.write(b"GET /callback?code=x&state=forjado HTTP/1.1\r\n\r\n")
        self.assertIn(b"400", await reader.readline())
        writer.close()
        await asyncio.to_thread(browser_login, url, "demo", "demo")  # the legitimate request remains valid
        await until(lambda: self.conn["state"] == "online")

    async def test_concurrent_requests_refresh_once(self):
        """The refresh token is valid only once: parallel renewals would end the login."""
        await self.online()
        self.mock.access.clear()
        before = self.mock.requests.count("POST /auth/native/refresh")
        await asyncio.gather(*(self.engine.api.cron_jobs() for _ in range(6)))
        self.assertEqual(self.mock.requests.count("POST /auth/native/refresh") - before, 1)

    async def test_expired_login_is_reported_once(self):
        await self.online()
        self.mock.control({"expire": True})
        for _ in range(3):
            self.engine.refresh()
            await asyncio.sleep(0.1)
        await until(lambda: self.conn["state"] == "signed_out")
        self.assertEqual(self.titles().count("Hermes login expired"), 1)
        self.assertIsNone(self.wallet.load(self.mock.url))

    async def test_sign_out_revokes_and_erases(self):
        await self.online()
        await until(lambda: self.engine.state["sessions"])
        await self.engine.sign_out()
        self.assertEqual(self.mock.logins, set())
        self.assertEqual(self.engine.state["sessions"], [])
        self.assertNotIn("Review", self.engine._cache_file.read_text())
        await self.sign_in()


class Failures(EngineCase):
    async def test_outage_backs_off_then_recovers(self):
        with mock.patch.multiple(engine_mod, BACKOFF_BASE=0.02, BACKOFF_MAX=0.1, DOWN_AFTER_SECONDS=0):
            await self.online()
            self.mock.control({"down": True})
            await until(lambda: "Hermes unreachable" in self.titles())
            await asyncio.sleep(0.4)
            self.assertEqual(self.titles().count("Hermes unreachable"), 1)
            self.assertTrue(self.engine.state["cron"])
            self.mock.control({"down": False})
            await until(lambda: self.conn["live"], what="reconectar")
            self.assertEqual(self.titles().count("Hermes is back"), 1)

    async def test_short_glitch_is_silent(self):
        with mock.patch.multiple(engine_mod, BACKOFF_BASE=0.02, BACKOFF_MAX=0.05):
            await self.online()
            self.mock.control({"down": True})
            await until(lambda: self.conn["state"] == "offline")
            await asyncio.sleep(0.3)
            self.mock.control({"down": False})
            await until(lambda: self.conn["state"] == "online")
        self.assertEqual(self.notes, [])

    async def test_polling_keeps_working_without_websocket(self):
        self.mock.control({"no_ws": True})
        await self.engine.start()
        self.engine.set_visible(True)
        url = await self.engine.sign_in()
        await asyncio.to_thread(browser_login, url, "demo", "demo")
        await until(lambda: self.engine.state["sessions"] and self.engine.state["cron"])
        self.assertFalse(self.conn["live"])
        with self.assertRaisesRegex(ChatError, "Nothing was sent"):
            await self.engine.send("hi")
        self.assertEqual(self.mock.model_calls, 0)

    async def test_gateway_stopped(self):
        await self.online()
        self.mock.control({"gateway_down": True})
        for _ in range(4):
            self.engine._fetched.pop("status", None)
            self.engine.refresh()
            await asyncio.sleep(0.1)
        self.assertEqual(self.titles().count("Hermes Gateway stopped"), 1)

    async def test_cron_notified_once_across_restart(self):
        await self.online()
        self.assertEqual(self.notes, [])
        self.mock.control({"cron_finish": "error"})
        await until(lambda: "Task failed" in self.titles(), what="scheduled job notification")
        await self.engine.stop()
        self.engine = self.make_engine()
        await self.engine.start()
        await until(lambda: self.conn["live"])
        await asyncio.sleep(0.3)
        self.assertEqual(self.titles(), ["Task failed"])


class Conversation(EngineCase):
    @property
    def chat(self):
        return self.engine.chat.view

    async def test_streaming_reply(self):
        await self.online()
        await self.engine.send("  hello ")
        seen = set()
        await until(lambda: seen.add(self.chat["activity"]) or self.chat["partial"])
        await until(lambda: not self.chat["running"])
        self.assertTrue(any("terminal" in a for a in seen), seen)
        self.assertEqual([m["role"] for m in self.chat["messages"]], ["user", "assistant"])
        self.assertIn("simulated", self.chat["messages"][1]["text"])
        self.assertEqual(self.mock.model_calls, 1)
        await self.engine.send("again")
        await until(lambda: not self.chat["running"])
        self.assertEqual(self.mock.requests.count("RPC session.create"), 1)

    async def test_updates_are_throttled(self):
        await self.online()
        self.emitted.clear()
        start = time.monotonic()
        await self.engine.send("hello")
        await until(lambda: not self.chat["running"])
        sent = sum(1 for s, _ in self.emitted if s == "chat")
        self.assertLessEqual(sent, (time.monotonic() - start) / 0.12 + 2)

    async def test_interrupt(self):
        await self.online()
        self.mock.delay = 0.05
        await self.engine.send("hello")
        await until(lambda: self.chat["partial"])
        await self.engine.chat.interrupt()
        await until(lambda: not self.chat["running"])
        self.assertEqual(self.chat["error"], "Reply interrupted")

    async def test_approval_never_offers_permanent_rule(self):
        await self.online()
        await self.engine.send("approve")
        prompt = await until(lambda: self.chat["prompt"])
        self.assertEqual(prompt["choices"], ["once", "session", "deny"])
        self.assertEqual(prompt["command"], "rm -rf /srv/old")
        with self.assertRaises(ChatError):
            await self.engine.chat.answer(prompt["id"], "always")
        with self.assertRaises(ChatError):
            await self.engine.chat.answer("other", "once")
        await self.engine.chat.answer(prompt["id"], "deny")
        await until(lambda: not self.chat["running"])
        self.assertIn("deny", self.chat["messages"][-1]["text"])

    async def test_question_and_hidden_notifications(self):
        await self.online(visible=False)
        await self.engine.send("ask")
        prompt = await until(lambda: self.chat["prompt"])
        await self.engine.chat.answer(prompt["id"], "test")
        await until(lambda: not self.chat["running"])
        self.assertEqual(self.titles(), ["Hermes has a question", "Hermes replied"])

    async def test_visible_widget_does_not_notify(self):
        await self.online()
        await self.engine.send("hello")
        await until(lambda: not self.chat["running"])
        self.assertEqual(self.notes, [])

    async def test_failed_turn(self):
        await self.online()
        await self.engine.send("fail")
        await until(lambda: not self.chat["running"])
        self.assertEqual(self.chat["error"], "Simulated model failure")

    async def test_drop_mid_reply_is_replayed(self):
        with mock.patch.multiple(engine_mod, BACKOFF_BASE=0.02, BACKOFF_MAX=0.05):
            await self.online()
            self.mock.delay = 0.03
            await self.engine.send("hello")
            await until(lambda: self.chat["partial"])
            self.mock.control({"drop_ws": True})
            await until(lambda: not self.chat["running"], what="finish after the drop")
        self.assertIn("Tools appear", self.chat["messages"][-1]["text"])
        self.assertEqual(len(self.chat["messages"]), 2)
        self.assertEqual(self.mock.model_calls, 1)

    async def test_unconfirmed_send_never_runs_twice(self):
        """The server receives the message, but the connection drops before the confirmation."""
        real = self.mock._rpc

        def swallow(method, params):
            result = real(method, params)
            if method == "prompt.submit" and self.mock.requests.count("RPC prompt.submit") == 1:
                self.mock.control({"drop_ws": True})
            return result
        self.mock._rpc = swallow
        with mock.patch.multiple(engine_mod, BACKOFF_BASE=0.02, BACKOFF_MAX=0.05):
            await self.online()
            await self.engine.send("hello")
            await until(lambda: self.mock.requests.count("RPC prompt.submit") == 2, what="reenviar")
            await until(lambda: not self.chat["running"])
        self.assertEqual(self.mock.model_calls, 1)
        self.assertEqual(sum(m["role"] == "user" for m in self.chat["messages"]), 1)
        self.assertEqual(self.chat["messages"][-1]["role"], "assistant")

    async def test_reply_that_ended_during_the_drop_is_shown(self):
        """Nothing was confirmed, the reply ended while the connection was down, and the widget must show it."""
        real = self.mock._rpc

        def swallow(method, params):
            result = real(method, params)
            if method == "prompt.submit" and not self.mock.flags["no_ws"]:
                self.mock.control({"no_ws": True})
            return result
        with mock.patch.multiple(engine_mod, BACKOFF_BASE=0.02, BACKOFF_MAX=0.05):
            await self.online()
            for restarted in (False, True):  # once restarted, the server no longer has the events
                with self.subTest(restarted=restarted):
                    await self.engine.new_chat()
                    calls, self.mock._rpc = self.mock.model_calls, swallow
                    await self.engine.send("hello")
                    self.assertTrue(self.chat["unconfirmed"])
                    await until(lambda: self.mock.model_calls > calls and not self.mock.live, what="finish on the server")
                    if restarted:
                        self.mock.epoch = "outra"
                    self.mock._rpc = real
                    self.mock.control({"no_ws": False})
                    await until(lambda: not self.chat["running"], what="show the reply")
                    self.assertEqual([m["role"] for m in self.chat["messages"]], ["user", "assistant"])
                    self.assertEqual((self.mock.model_calls, self.chat["unconfirmed"], self.chat["error"]), (calls + 1, False, ""))

    async def deleted_chat(self):
        """A conversation that was answered and later deleted on the server, for example from the dashboard."""
        await self.engine.send("hello")
        await until(lambda: not self.chat["running"])
        self.mock.control({"delete_session": self.chat["session_id"]})

    async def test_deleted_chat_does_not_break_the_connection(self):
        with mock.patch.multiple(engine_mod, BACKOFF_BASE=0.02, BACKOFF_MAX=0.05):
            await self.online()
            await self.deleted_chat()
            before = self.mock.requests.count("RPC session.resume")
            self.mock.control({"drop_ws": True})
            await until(lambda: self.chat["gone"], what="notice that the conversation is gone")
            await until(lambda: self.conn["live"])
            await asyncio.sleep(0.4)
            self.assertTrue(self.conn["live"])
            self.assertEqual(self.mock.requests.count("RPC session.resume"), before + 1, "does not insist")
            self.assertEqual((self.chat["can_send"], self.chat["error"]), (False, GONE))
            self.assertEqual([m["role"] for m in self.chat["messages"]], ["user", "assistant"], "what was read stays in view")
            self.assertNotIn("Hermes: error in the reply", self.titles())
            for refused in (self.engine.send("again"), self.engine.models(), self.engine.add_text("x")):
                with self.assertRaisesRegex(ChatError, "can no longer find"):
                    await refused
            await self.engine.new_chat()
            await self.engine.send("outra")
            await until(lambda: not self.chat["running"])
        self.assertEqual((self.chat["gone"], self.chat["error"], len(self.chat["messages"])), (False, "", 2))

    async def test_sending_to_a_deleted_chat_explains(self):
        await self.online()
        await self.deleted_chat()
        with self.assertRaisesRegex(ChatError, "can no longer find"):
            await self.engine.send("still there?")
        self.assertTrue(self.chat["gone"] and self.conn["live"])
        self.assertEqual((len(self.chat["messages"]), self.mock.model_calls), (2, 1))

    async def test_not_found_alone_does_not_condemn_the_chat(self):
        """The server refused the message, but the conversation still exists."""
        await self.online()
        await self.engine.send("hello")
        await until(lambda: not self.chat["running"])
        real = self.mock._rpc

        def refuse(method, params):
            if method == "prompt.submit":
                raise LookupError("not_found")
            return real(method, params)
        self.mock._rpc = refuse
        with self.assertRaisesRegex(ChatError, "not_found"):
            await self.engine.send("again")
        self.mock._rpc = real
        self.assertTrue(self.chat["can_send"] and not self.chat["gone"])
        await self.engine.send("again")

    async def test_chat_deleted_while_a_send_was_unconfirmed(self):
        real = self.mock._rpc

        def lose(method, params):
            if method == "prompt.submit":
                self.mock.control({"delete_session": params["session_id"], "drop_ws": True})
                raise LookupError("not_found")
            return real(method, params)
        self.mock._rpc = lose
        with mock.patch.multiple(engine_mod, BACKOFF_BASE=0.02, BACKOFF_MAX=0.05):
            await self.online()
            await self.engine.send("hello")
            await until(lambda: self.chat["gone"], what="give up sending")
            await until(lambda: self.conn["live"])
        self.assertEqual((self.chat["running"], self.chat["unconfirmed"], self.chat["error"]), (False, False, GONE))
        self.assertEqual((self.chat["messages"][-1]["text"], self.mock.model_calls), ("hello", 0))

    async def test_activity_follows_the_title_given_later(self):
        await self.online()
        await self.engine.send("hello, how are you?")
        await until(lambda: not self.chat["running"])
        rows = self.engine.state["activity"]
        self.engine._set("activity", [{**r, "text": "Untitled"} if r["ref"] == self.chat["session_id"] else r for r in rows])
        self.engine._fetched.pop("sessions", None)
        self.engine.api.forget_etag()
        self.engine.refresh()
        await until(lambda: not any(r["text"] == "Untitled" for r in self.engine.state["activity"]))

    async def test_open_sessions(self):
        await self.online()
        await until(lambda: self.engine.state["sessions"])
        await self.engine.open_session("local-mock0")  # Telegram: read-only
        self.assertEqual(len(self.chat["messages"]), 2)
        with self.assertRaisesRegex(ChatError, "read-only"):
            await self.engine.send("hi")
        await self.engine.open_session("local-mock1")
        await self.engine.send("continuar")
        await until(lambda: not self.chat["running"])
        self.assertEqual(self.chat["session_id"], "local-mock1")
        self.assertEqual(len(self.chat["messages"]), 4)
        with self.assertRaises(ChatError):
            await self.engine.open_session("inexistente")


if __name__ == "__main__":
    unittest.main()
