"""Seeing and changing the model: the list, the change in one chat only, the confirmation, the refusals and the
connection losses."""

import asyncio
import json
import unittest

from support import EngineCase, until
from hermes_companion import engine as engine_mod
from hermes_companion.chat import ChatError
from hermes_companion.hermes import project_choice, project_provider, provider_name, scrub

SECRETS = ("10.1.2.3", "11434", "sk-mock-secret", "API_KEY", "key_env", "api_url", "/srv/hermes", "MUST NEVER")


class ModelCase(EngineCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self._before = engine_mod.BACKOFF_BASE
        engine_mod.BACKOFF_BASE = 0.05

    async def asyncTearDown(self):
        engine_mod.BACKOFF_BASE = self._before
        await super().asyncTearDown()

    @property
    def view(self):
        return self.engine.chat.view

    async def offered(self):
        """Opens the picker and returns the provider of each model."""
        return {m["id"]: p["id"] for p in await self.engine.models() for m in p["models"]}

    async def choose(self, model):
        return await self.engine.set_model((await self.offered())[model], model)

    async def refused(self, coro, pattern):
        with self.assertRaisesRegex(ChatError, pattern) as caught:
            await coro
        return str(caught.exception)

    async def idle(self):
        await until(lambda: not self.view["running"], what="end of the reply")

    def mutations(self):
        return [json.loads(f)["params"] for f in self.mock.frames if json.loads(f)["method"] == "session.mutate"]


class Listing(ModelCase):
    async def test_only_what_the_server_offers_and_no_credentials(self):
        await self.online()
        await until(lambda: self.engine.state["model"], what="default model")
        self.assertEqual(self.engine.state["model"], {"model": "mock-model", "provider": "mock"})
        self.assertNotIn("GET /api/model/options", self.mock.requests, "the list is only read when the user opens it")
        providers = await self.engine.models()
        self.assertEqual([p["name"] for p in providers], ["Mock provider", "Large catalogue", "Local (…)"])
        rows = {m["id"]: m for p in providers for m in p["models"]}
        self.assertEqual(len(rows), 180 + 5 + 1)
        self.assertFalse({"missing-model", "limited-model", "unreachable-model", "--global"} & set(rows))
        self.assertEqual(rows["small-model"], {"id": "small-model", "input": "$0.10", "output": "$0.40", "free": False,
                                                  "context": 200000, "current": False, "default": False})
        self.assertEqual((rows["local-model"]["input"], rows["local-model"]["context"]), ("", 0), "no information, no number")
        self.assertTrue(rows["aurora/prose-mini:free"]["free"])
        self.assertEqual([m for m, r in rows.items() if r["current"]], ["mock-model"])
        await self.engine.send("hello")
        await self.idle()
        self.engine._write_cache()
        out = json.dumps([providers, self.engine.view(), self.emitted]) + self.engine._cache_file.read_text()
        for secret in SECRETS:
            self.assertNotIn(secret, out)
        self.assertEqual(self.mock.model_calls, 1)

    async def test_when_it_cannot_be_opened(self):
        await self.engine.start()
        await self.refused(self.engine.models(), "Sign in to Hermes|No .*connection")
        await self.sign_in()
        await until(lambda: self.engine.state["sessions"] or self.engine.set_visible(True))
        for sid, model in (("local-mock0", "mock-model"), ("local-mock3", "mock-model")):  # Telegram and scheduled job
            await self.engine.open_session(sid)
            self.assertEqual(self.view["model"], model, "the model appears even when reading")
            await self.refused(self.engine.models(), "read-only")
        await self.engine.new_chat()
        self.mock.control({"no_models": True})
        await self.refused(self.engine.models(), "does not report the available models")
        self.mock.control({"no_models": False, "down": True})
        await self.refused(self.engine.models(), ".")
        self.mock.control({"down": False})

    async def test_a_server_without_the_route_keeps_everything_else(self):
        self.mock.control({"no_models": True})
        await self.online()
        await until(lambda: "model" in self.engine._blocked and self.engine.state["usage"])
        self.assertEqual((self.engine.state["model"], self.conn["state"]), ({}, "online"))


class Switching(ModelCase):
    async def test_only_this_conversation_changes(self):
        await self.online()
        await self.engine.send("hello")
        await self.idle()
        first = self.view["session_id"]
        self.assertEqual((self.view["model"], self.view["provider"]), ("mock-model", "mock"))
        self.assertEqual(await self.choose("small-model"), {"status": "done", "notice": ""})
        self.assertEqual((self.view["model"], self.view["provider"]), ("small-model", "mock"))
        self.assertEqual(set(self.mutations()[0]["payload"]), {"model", "provider"})
        self.assertEqual(self.mock.model_calls, 1, "changing does not call the model")
        self.assertEqual(self.mock.default["model"], "mock-model")
        self.assertFalse([r for r in self.mock.requests if "model/set" in r or "config" in r])
        self.assertEqual([(m["id"], m["default"]) for p in await self.engine.models() for m in p["models"] if m["current"] or m["default"]],
                         [("mock-model", True), ("small-model", False)])
        await self.engine.send("again")
        await self.idle()
        self.assertEqual((self.view["error"], self.view["model"]), ("", "small-model"))
        await self.engine.new_chat()
        self.assertEqual(self.view["model"], "", "a new chat follows the default")
        await self.engine.send("outra")
        await self.idle()
        self.assertEqual(self.view["model"], "mock-model")
        await until(lambda: first in [r["id"] for r in self.engine.state["sessions"]])
        await self.engine.open_session(first)
        self.assertEqual(self.view["model"], "small-model", "the choice is stored on the server")

    async def test_before_the_first_message(self):
        await self.online()
        await self.choose("small-model")
        self.assertEqual((self.view["model"], self.view["messages"], self.mock.model_calls), ("small-model", [], 0))
        await self.engine.send("first message")
        await self.idle()
        self.assertEqual((self.view["title"], self.view["model"]), ("first message", "small-model"))
        self.assertEqual(self.mock.requests.count("RPC session.create"), 1)

    async def test_expensive_model_needs_an_explicit_yes(self):
        await self.online()
        asked = await self.choose("expensive-model")
        self.assertEqual((asked["status"], asked["model"], self.view["model"]), ("confirm", "expensive-model", "mock-model"))
        self.assertIn("$150.00 per 1M", asked["message"])
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.mutations()), 1, "nothing is confirmed by itself")
        token = self.engine._confirmation[4]
        self.assertNotIn(token, json.dumps([asked, self.emitted]))
        await self.refused(self.engine.confirm_model("other"), "no longer valid")
        await self.refused(self.engine.confirm_model(asked["code"]), "no longer valid")
        asked = await self.choose("expensive-model")
        self.assertEqual((await self.engine.confirm_model(asked["code"]))["status"], "done")
        self.assertEqual((self.view["model"], self.mutations()[-1]["payload"]["confirm"]), ("expensive-model", token))
        await self.refused(self.engine.confirm_model(asked["code"]), "no longer valid")
        self.assertEqual(self.mock.model_calls, 0)

    async def test_confirmation_dies_with_the_conversation_or_another_choice(self):
        await self.online()
        asked = await self.choose("expensive-model")
        await self.engine.new_chat()
        await self.refused(self.engine.confirm_model(asked["code"]), "no longer valid")
        asked = await self.choose("trains-model-contributor")
        await self.choose("small-model")
        await self.refused(self.engine.confirm_model(asked["code"]), "no longer valid")
        self.assertEqual(self.view["model"], "small-model")

    async def test_confirmation_asked_for_an_older_state_is_asked_again(self):
        await self.online()
        asked = await self.choose("expensive-model")
        self.mock.sessions[self.view["session_id"]]["_rev"] = 7  # changed by another interface
        again = await self.engine.confirm_model(asked["code"])
        self.assertEqual((again["status"], self.view["model"]), ("confirm", "mock-model"))
        self.assertNotEqual(again["code"], asked["code"])

    async def test_refusals(self):
        await self.online()
        text = await self.refused(self.choose("refused-model"), "was not changed. Response from Hermes: Provider rejected")
        self.assertFalse([s for s in SECRETS if s in text], text)
        self.assertEqual(self.view["model"], "mock-model")
        offered = await self.offered()
        for provider, model in ((offered["local-model"], "small-model"), ("custom:10.1.2.3:11434", "local-model"),
                                (offered["small-model"], "inventado"), (offered["small-model"], "small-model --global")):
            await self.refused(self.engine.set_model(provider, model), "is no longer in the list")
        self.assertEqual(len(self.mutations()), 1, "what is not in the list does not even reach the server")

    async def test_the_receipt_wins_over_the_request(self):
        await self.online()
        offered = await self.offered()
        real = self.mock._switch
        self.mock._switch = lambda sid, p: {**real(sid, p), "provider": "custom:other"}
        done = await self.engine.set_model(offered["small-model"], "small-model")
        self.assertIn("through the provider other, not through Mock provider", done["notice"])

    async def test_during_a_reply(self):
        await self.online()
        offered = await self.offered()
        await self.engine.send("approve")
        await until(lambda: self.view["prompt"])
        await self.refused(self.engine.models(), "Wait for the current reply")
        await self.refused(self.engine.set_model(offered["small-model"], "small-model"), "Wait for the current reply")
        self.assertEqual((self.mutations(), self.view["running"]), ([], True))
        await self.engine.answer(self.view["prompt"]["id"], "once")
        await self.idle()
        self.assertEqual((self.view["error"], self.view["messages"][-1]["text"]), ("", "Decision received: once."))

    async def test_a_reply_started_elsewhere(self):
        """The service did not know about the reply in progress yet: it reads the conversation again and does not
        interfere."""
        await self.online()
        await self.engine.send("hello")
        await self.idle()
        offered = await self.offered()
        real, sid = self.engine._on_event, self.view["session_id"]
        self.engine.socket._on_event = lambda event: None
        self.mock._spawn(self.mock._turn(sid, "approve", "de-fora", []))
        await until(lambda: sid in self.mock.live)
        await self.refused(self.engine.set_model(offered["small-model"], "small-model"), "Wait for the current reply")
        self.assertEqual((self.mutations(), self.view["running"]), ([], True))
        self.engine.socket._on_event = real

    async def test_deferred_by_the_server(self):
        await self.online()
        self.mock.control({"defer_switch": True})
        done = await self.choose("small-model")
        self.assertEqual((done["status"], self.view["model"]), ("deferred", "mock-model"))
        self.assertIn("when the current reply ends", done["notice"])

    async def test_changes_made_elsewhere(self):
        await self.online()
        await self.engine.send("hello")
        await self.idle()
        sid = self.view["session_id"]
        self.mock.emit(sid, "session.info", {"model": "small-model", "provider": "custom:10.1.2.3:11434"})
        await until(lambda: self.view["model"] == "small-model")
        self.assertEqual(self.view["provider"], "custom")
        self.mock.emit(sid, "session.updated", {"operation": "model", "status": "refused", "target_model": "expensive-model", "model": "x"})
        await until(lambda: "did not change the model to expensive-model" in self.view["error"])
        self.assertEqual(self.view["model"], "small-model")
        self.mock.emit(sid, "session.updated", {"operation": "title", "title": "other"})
        self.mock.emit(sid, "session.info", {"running": False})
        await asyncio.sleep(0.05)
        self.assertEqual(self.view["model"], "small-model")


class Losing(ModelCase):
    async def lose(self, flag, expected):
        await self.online()
        await self.engine.send("hello")
        await self.idle()
        offered = await self.offered()
        self.mock.control({flag: True})
        await self.refused(self.engine.set_model(offered["small-model"], "small-model"), "connection was lost before Hermes confirmed")
        self.assertEqual(self.view["model"], "", "without an answer, no model is stated")
        await until(lambda: self.view["model"], what="model read again")
        self.assertEqual(self.view["model"], expected)
        self.assertEqual((len(self.mutations()), self.mock.model_calls), (1, 1))

    async def test_drop_before_the_switch(self):
        await self.lose("cut_switch", "mock-model")

    async def test_drop_after_the_switch(self):
        await self.lose("cut_switched", "small-model")

    async def test_silence_without_a_drop(self):
        await self.online()
        offered = await self.offered()
        real = self.engine.chat._call

        async def silent(method, params):
            result = await real(method, params)
            if method == "session.mutate":
                raise engine_mod.ConnectionLost("Hermes did not respond in time")
            return result
        self.engine.chat._call = silent
        await self.refused(self.engine.set_model(offered["small-model"], "small-model"), "just read again")
        self.assertEqual(self.view["model"], "small-model")

    async def test_without_real_time(self):
        await self.online()
        offered = await self.offered()
        self.mock.control({"no_ws": True})
        await until(lambda: not self.conn["live"])
        await self.refused(self.engine.set_model(offered["small-model"], "small-model"), "No real-time connection")
        self.assertEqual((self.view["session_id"], self.mutations()), ("", []))

    async def test_deleted_conversation(self):
        await self.online()
        await self.engine.send("hello")
        await self.idle()
        offered = await self.offered()
        del self.mock.sessions[self.view["session_id"]]
        await self.refused(self.engine.set_model(offered["small-model"], "small-model"), "no longer exists on the server")
        self.assertTrue(self.conn["live"])

    async def test_leaving_forgets_the_list(self):
        await self.online()
        offered = await self.offered()
        await self.engine.sign_out()
        self.assertEqual((self.engine.state["model"], self.view["model"]), ({}, ""))
        await self.refused(self.engine.set_model(offered["small-model"], "small-model"), "is no longer in the list")


class Projection(unittest.TestCase):
    def test_provider_names_never_show_an_address(self):
        for slug, name in {"custom:lab-b": "lab-b", "openrouter": "openrouter", "custom": "custom", "custom:10.0.0.2:8080": "custom",
                           "custom:local-(vps.ts.net:8080)": "custom", "http://vps/v1": "custom", "": "", None: ""}.items():
            self.assertEqual(provider_name(slug), name, slug)
        self.assertEqual(scrub("credential sk-abcdefgh1234 at https://vps.ts.net/v1 and [fd7a::1]:80", 200), "credential … at … and …")
        self.assertEqual(scrub("anthropic/claude-opus-4.1:beta does not exist", 200), "anthropic/claude-opus-4.1:beta does not exist")

    def test_malformed_answers(self):
        self.assertEqual(project_choice({"model": None, "provider": 3}), {"model": "", "provider": "3"})
        for row in ({}, {"slug": "x", "models": None}, {"slug": "x", "models": [1, None, "", "a b", "-x"]}, {"slug": "--global", "models": ["a"]},
                    {"slug": "x", "models": ["a"], "authenticated": False}):
            self.assertEqual(project_provider(row).models, ())
        good = project_provider({"slug": "x", "models": ["a", "a"], "pricing": [], "capabilities": {"a": None}, "limit": {"scope": "account"}})
        self.assertEqual((len(good.models), good.name, good.note), (1, "x", "The usage limit of this account was reached"))


if __name__ == "__main__":
    unittest.main()
