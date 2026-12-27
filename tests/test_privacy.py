"""Privacy mode: what leaves the service, when it turns on by itself and what happens when the detection fails."""

import asyncio
import json
import os
import signal
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import EngineCase, until
from hermes_companion import capture as capture_mod, engine as engine_mod
from hermes_companion.capture import CaptureWatcher, Graph, unsupported
from hermes_companion.chat import CHOICES, ChatError
from hermes_companion.config import Config
from hermes_companion.privacy import GROUPS, HIDDEN_TEXT, Privacy
from hermes_companion import runner as runner_mod
from hermes_companion.runner import Runner
from hermes_companion.shortcut import ALT, CTRL, DEFAULT, META, key_text


def leaves(value):
    """Every text inside a structure, without the names of the fields."""
    if isinstance(value, dict):
        value = value.values()
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple, type({}.values()))):
        for item in value:
            yield from leaves(item)


def leaks(secrets, output):
    texts = list(leaves(output))
    return sorted({s for s in secrets for t in texts if s in t})


class FakeWatcher:
    """In place of PipeWire: the test says what the detector saw."""

    def __init__(self, changed):
        self.changed, self.running = changed, False

    def start(self):
        if not self.running:
            self.running = True
            self.changed({"state": "starting", "error": "", "captures": {}})

    async def stop(self):
        self.running = False

    def sees(self, captures=None, state="watching"):
        self.changed({"state": state, "error": "", "captures": captures or {}})


class PrivacyCase(EngineCase):
    def make_engine(self, **config):
        return super().make_engine(capture=lambda changed: setattr(self, "watcher", FakeWatcher(changed)) or self.watcher,
                                   withdraw=lambda hidden: setattr(self, "withdrawn", hidden), **config)

    async def loaded(self, visible=True):
        """Connected, with all sections read and a conversation made."""
        await self.online(visible)
        self.watcher.sees()
        self.engine.set_visible(True)
        s = self.engine.state
        await until(lambda: s["sessions"] and s["usage"] and s["memory"] and s["cron"] and s["model"])
        await self.engine.send("confidential content")
        await until(lambda: not self.engine.chat.view["running"])
        self.engine.set_visible(visible)

    @property
    def privacy(self):
        return self.engine.state["privacy"]

    def secrets(self):
        s = self.engine.state
        found = {t for section in ("status", "memory", "model", "sessions", "tasks", "cron", "usage", "chat") for t in leaves(s[section])}
        found |= {row["text"] for row in s["activity"]}  # the type of the row ("session") is a field name, not data
        found |= {s["connection"]["user"], self.mock.url, self.mock.url.partition("//")[2]}
        self.assertIn("confidential content", found)
        return {t for t in found if len(t) >= 3 and t not in CHOICES}


class Hiding(PrivacyCase):
    async def test_nothing_sensitive_leaves_the_service_and_work_goes_on(self):
        await self.loaded()
        self.assertTrue(leaks(self.secrets(), self.engine.view()))  # the test does see leaks
        self.emitted.clear()
        self.notes.clear()
        await self.engine.set_privacy(True)
        await self.engine.send("second secret message")
        await until(lambda: not self.engine.chat.view["running"])
        self.mock.control({"cron_finish": "error"})
        await until(lambda: len(self.notes) >= 2, what="generic notifications")
        await self.engine.send("approve")
        await until(lambda: self.engine.chat.view["prompt"])
        await until(lambda: any(s == "chat" and v["prompt"] for s, v in self.emitted))

        secrets = self.secrets() | {"second secret message", "rm -rf /srv/old"}
        self.assertEqual(leaks(secrets, [value for _, value in self.emitted]), [])
        self.assertEqual(leaks(secrets, self.engine.view()), [])
        self.assertEqual(leaks(secrets, self.notes), [])
        self.assertEqual({n[0] for n in self.notes}, {"News from Hermes", "Hermes needs your attention"})
        self.assertEqual({n[4] for n in self.notes}, {""})
        # The work did not stop, and the cache is still complete.
        self.assertEqual(self.mock.model_calls, 3)
        self.assertTrue(any("second" in m["text"] for m in self.engine.chat.view["messages"]))
        self.engine._write_cache()
        self.assertTrue(json.loads(self.engine._cache_file.read_text())["sections"]["sessions"])

    async def test_each_group_can_stay_visible_without_revealing_the_others(self):
        self.mock.default["model"] = "default-model"
        await self.loaded()
        offered = {m["id"]: p["id"] for p in await self.engine.models() for m in p["models"]}
        await self.engine.set_model(offered["aurora/prose-mini"], "aurora/prose-mini")
        attached = Path(self.dir.name) / "confidential attachment.txt"
        attached.write_text("fake one")
        await self.engine.add_files([attached.as_uri()])
        s = self.engine.state
        title = s["sessions"][0]["title"]
        self.engine._live = [{"id": "x", "title": title, "source": "tui", "since": 1.0}]
        self.engine._update_tasks()
        await self.engine.set_privacy(True)
        own = {"account": {self.mock.url, s["connection"]["user"]}, "services": {"hindsight", "default-model"}, "tasks": {s["cron"][0]["name"]},
               "sessions": {title}, "chat": {"confidential content", "confidential attachment.txt", "aurora/prose-mini"}, "usage": {next(iter(leaves(s["usage"]["models"])))}}
        self.assertEqual(set(own), set(GROUPS))
        for group, texts in own.items():
            with self.subTest(group):
                await self.engine.configure({f"privacy_show_{g}": g == group for g in GROUPS})
                view = self.engine.view()
                self.assertEqual(self.privacy["hidden"], [g for g in GROUPS if g != group])
                self.assertEqual(leaks(texts, view), sorted(texts))
                others = {t for g in GROUPS if g != group for t in own[g]}
                if group == "chat":
                    others -= {title}
                    offers = await self.engine.models()
                    self.assertFalse([m for p in offers for m in p["models"] if m["default"]], "the server default is hidden")
                elif group == "sessions":  # the message named the session, and the title was allowed
                    others -= {"confidential content"}
                self.assertEqual(leaks(others, view), [])

    async def test_model_cannot_be_listed_or_changed_unseen(self):
        await self.loaded()
        offered = {m["id"]: p["id"] for p in await self.engine.models() for m in p["models"]}
        asked = await self.engine.set_model(offered["expensive-model"], "expensive-model")
        await self.engine.set_privacy(True)
        self.assertEqual(leaks({"mock-model", "mock"}, self.engine.view()), [])
        for refused in (self.engine.models(), self.engine.confirm_model(asked["code"]), self.engine.set_model(offered["small-model"], "small-model")):
            with self.assertRaisesRegex(ChatError, "privacy mode"):
                await refused
        self.assertEqual(self.engine.chat.view["model"], "mock-model")
        await self.engine.set_privacy(False)

        # The mode turns on in the middle of the query and of the change: the answer carries no names.
        def interrupted(real):
            async def call(*args):
                result = await real(*args)
                await self.engine.set_privacy(True)
                return result
            return call
        api, chat = self.engine.api, self.engine.chat
        for owner, name, call in ((api, "model_options", self.engine.models),
                                  (chat, "set_model", lambda: self.engine.set_model(offered["expensive-model"], "expensive-model"))):
            with mock.patch.object(owner, name, interrupted(getattr(owner, name))):
                with self.assertRaisesRegex(ChatError, "privacy mode") as caught:
                    await call()
            self.assertNotIn("expensive-model", str(caught.exception))
            await self.engine.set_privacy(False)
        self.assertIsNone(self.engine._confirmation)

    async def test_order_never_shows_old_data(self):
        await self.loaded()
        self.emitted.clear()
        await self.engine.set_privacy(True)
        self.assertEqual(self.emitted[0][0], "privacy")
        self.assertTrue(self.emitted[0][1]["active"])
        self.emitted.clear()
        await self.engine.set_privacy()
        sections = [s for s, _ in self.emitted]
        self.assertGreater(sections.index("privacy"), sections.index("sessions"))
        self.assertTrue(self.engine.view()["sessions"])

    async def test_hidden_stream_does_not_wake_the_interface(self):
        await self.loaded()
        await self.engine.set_privacy(True)
        await asyncio.sleep(0.15)
        self.emitted.clear()
        await self.engine.send("hello")
        await until(lambda: not self.engine.chat.view["running"])
        await asyncio.sleep(0.15)
        self.assertEqual([s for s, _ in self.emitted if s == "chat"], [])

    async def test_unseen_command_cannot_be_approved(self):
        await self.loaded()
        await self.engine.set_privacy(True)
        await self.engine.send("approve")
        prompt = await until(lambda: self.engine.chat.view["prompt"])
        shown = self.engine.view()["chat"]["prompt"]
        self.assertEqual((shown["kind"], shown["id"], shown["choices"]), ("hidden", "", []))
        with self.assertRaisesRegex(ChatError, "Turn privacy mode off"):
            await self.engine.answer(prompt["id"], "once")
        await self.engine.set_privacy(False)
        await self.engine.answer(prompt["id"], "deny")

    async def test_errors_and_address_stay_hidden(self):
        await self.loaded()
        await self.engine.set_privacy(True)
        self.engine._conn(error="Could not resolve server.example")
        self.assertEqual(self.engine.view()["connection"]["error"], HIDDEN_TEXT)
        with self.assertRaisesRegex(ValueError, "Turn privacy mode off"):
            await self.engine.configure({"url": ""})  # what the interface receives in place of the address
        with self.assertRaisesRegex(ChatError, HIDDEN_TEXT):
            await self.engine.job_runs(self.engine.state["cron"][0]["id"])
        self.assertEqual(self.engine.config.url, self.mock.url)

    async def test_manual_mode_survives_restart_and_a_full_disk(self):
        saved = []
        self.engine._save_config = saved.append
        await self.engine.start()
        await self.engine.set_privacy(True)
        self.assertTrue(saved[-1].privacy_manual)
        await self.engine.stop()
        self.engine = self.make_engine(privacy_manual=True)
        self.assertTrue(self.engine.view()["privacy"]["active"])
        await self.engine.set_privacy(False)
        self.engine._save_config = mock.Mock(side_effect=OSError("disk full"))
        with self.assertRaises(OSError):
            await self.engine.set_privacy(True)
        self.assertTrue(self.privacy["active"])


class SearchAndRunner(PrivacyCase):
    """Search and KRunner are also ways out of the service."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        patch = mock.patch.object(runner_mod, "DEBOUNCE", 0)
        patch.start()
        self.addCleanup(patch.stop)

    async def items(self, *queries):
        runner = Runner(self.engine)
        return [i for q in queries for i in await runner.match(q)]

    async def test_items_show_no_question_title_or_snippet(self):
        await self.loaded()
        queries = ("hermes confidential question", "hermes sessions trip")
        secrets = self.secrets() | {"confidential question", "About: Plan the trip"}
        self.assertTrue(leaks(secrets, await self.items(*queries)))  # the test does see leaks
        await self.engine.set_privacy(True)
        self.mock.searches.clear()
        shown = await self.items(*queries)
        self.assertEqual(leaks(secrets, shown), [])
        self.assertEqual([i["text"] for i in shown], ["Ask in a new chat", "Continue the chat open in the widget",
                                                      "Sessions hidden by privacy mode"])
        self.assertEqual(self.mock.searches, [], "hidden, the search is not even made")

    async def test_each_group_rules_its_own_items(self):
        await self.loaded()
        await self.engine.configure({"privacy_manual": True, "privacy_show_chat": True})
        self.assertEqual([i["text"] for i in await self.items("hermes hi", "hermes sessions trip")][::2],
                         ["New chat: hi", "Sessions hidden by privacy mode"])
        await self.engine.configure({"privacy_show_chat": False, "privacy_show_sessions": True})
        self.assertEqual([i["text"] for i in await self.items("hermes hi", "hermes sessions trip")][::2],
                         ["Ask in a new chat", "Plan the trip"])

    async def test_widget_search_is_refused_even_if_the_mode_comes_later(self):
        await self.loaded()
        real = self.mock._private

        def slow(method, path, *rest):
            if path.endswith("/search"):
                self.engine.config = self.engine.privacy.config = self.engine.config.updated({"privacy_manual": True})
            return real(method, path, *rest)
        self.mock._private = slow
        with self.assertRaisesRegex(ChatError, HIDDEN_TEXT):
            await self.engine.search("trip")
        self.assertEqual(len(self.mock.searches), 1)
        with self.assertRaisesRegex(ChatError, HIDDEN_TEXT):
            await self.engine.search("trip")
        self.assertEqual(len(self.mock.searches), 1)

    async def test_first_item_after_activation_waits_for_the_detector(self):
        await self.engine.start()
        asyncio.get_running_loop().call_later(0.1, self.watcher.sees)
        self.assertNotIn("Ask in", (await self.items("hermes hi"))[0]["text"])
        self.watcher.sees(state="starting")
        with mock.patch.object(runner_mod, "DETECTOR_WAIT", 0.05):
            self.engine._conn(state="online")
            self.assertEqual((await self.items("hermes secret"))[0]["text"], "Ask in a new chat")

    async def test_answers_and_failures_are_generic(self):
        await self.loaded(visible=False)
        await self.engine.set_privacy(True)
        self.notes.clear()
        await self.engine.ask("confidential question")
        await until(lambda: self.notes)
        self.assertEqual(self.notes, [("News from Hermes", "Details hidden by privacy mode.", "dialog-messages", False, "", "")])
        self.mock.control({"down": True})
        await until(lambda: not self.engine.state["connection"]["live"])
        await self.engine.ask("another confidential one")
        self.assertEqual(self.notes[-1][0], "Question not sent to Hermes")
        self.assertEqual(leaks({"confidential", self.mock.url.partition("//")[2]}, self.notes), [])


class Detecting(PrivacyCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        patch = mock.patch.object(engine_mod, "CAPTURE_HOLD", 0.1)
        patch.start()
        self.addCleanup(patch.stop)
        await self.engine.start()

    async def test_capture_hides_and_the_end_reveals_after_a_moment(self):
        self.assertTrue(self.privacy["active"], "without the first answer it is not known whether there is a recording")
        self.watcher.sees()
        self.assertFalse(self.privacy["active"])
        self.watcher.sees({50: ""})
        self.assertTrue(self.privacy["active"] and self.privacy["capturing"])
        self.assertEqual(self.withdrawn, GROUPS)
        self.watcher.sees({50: "obs"})
        self.assertEqual(self.privacy["apps"], ["obs"])
        self.watcher.sees()
        self.assertTrue(self.privacy["active"])
        self.watcher.sees({51: "obs"})  # scene change
        await asyncio.sleep(0.15)
        self.assertTrue(self.privacy["active"])
        self.watcher.sees()
        await until(lambda: not self.privacy["active"], what="reveal after the capture")

    async def test_toggle_never_reveals_during_a_capture(self):
        self.watcher.sees({50: "obs"})
        await self.engine.set_privacy()
        self.assertTrue(self.privacy["manual"])
        await self.engine.set_privacy()
        self.assertFalse(self.privacy["manual"])
        self.assertTrue(self.privacy["active"])

    async def test_explicit_reveal_lasts_until_the_next_capture(self):
        self.watcher.sees({50: "obs"})
        self.engine.show_during_capture()
        self.assertFalse(self.privacy["active"])
        self.watcher.sees({50: "obs", 60: "firefox"})
        self.assertTrue(self.privacy["active"])

    async def test_losing_the_detector_is_visible_and_never_reveals(self):
        self.watcher.sees({50: "obs"})
        self.watcher.sees(state="unavailable")
        await asyncio.sleep(0.15)
        self.assertTrue(self.privacy["active"])
        self.assertEqual(self.privacy["detector"], "unavailable")
        self.watcher.sees()
        await until(lambda: not self.privacy["active"])

    async def test_without_detector_manual_mode_works_and_no_protection_is_claimed(self):
        for state in ("unavailable", "unsupported"):
            with self.subTest(state):
                self.watcher.sees(state=state)
                self.assertEqual((self.privacy["active"], self.privacy["detector"]), (False, state))
                await self.engine.set_privacy(True)
                self.assertTrue(self.privacy["active"])
                await self.engine.set_privacy(False)

    async def test_turning_detection_off(self):
        self.watcher.sees({50: "obs"})
        await self.engine.configure({"privacy_auto": False})
        self.assertFalse(self.watcher.running)
        self.assertEqual((self.privacy["active"], self.privacy["detector"]), (False, "off"))
        await self.engine.configure({"privacy_auto": True})
        self.assertTrue(self.watcher.running and self.privacy["active"])


def node(key, name, client, media="Stream/Output/Video", owner="kwin_wayland"):
    return {"id": key, "type": "PipeWire:Interface:Node",
            "info": {"props": {"media.name": name, "media.class": media, "client.id": client, "node.name": owner}}}


def client(key, program):
    return {"id": key, "type": "PipeWire:Interface:Client", "info": {"props": {"application.process.binary": program}}}


def link(key, source, target):
    return {"id": key, "type": "PipeWire:Interface:Link", "info": {"output-node-id": source, "input-node-id": target}}


def gone(key):
    return {"id": key, "info": None}


class PipeWire(unittest.TestCase):
    """Sequences copied from what KWin 6.6.7 did in an isolated session."""

    def setUp(self):
        self.graph = Graph()
        self.graph.update([client(42, "kwin_wayland"), client(43, "plasmashell")])

    def test_screen_counts_before_anyone_receives_it(self):
        for name in ("Virtual-0", "DP-1", "HDMI-A-1", "eDP-1", "0,0 800x600", "-1920,0 640x480"):
            with self.subTest(name):
                self.graph.update([node(50, f"kwin-screencast-{name}", 42)])
                self.assertEqual(self.graph.captures(), {50: ""})
        self.graph.update([client(52, "spectacle"), node(53, "plasma-screencast-50", 52, "Stream/Input/Video", "spectacle"), link(55, 50, 53)])
        self.assertEqual(self.graph.captures(), {50: "spectacle"})
        self.graph.update([gone(55), gone(53), gone(50)])
        self.assertEqual(self.graph.captures(), {})

    def test_taskbar_thumbnail_is_not_a_capture(self):
        self.graph.update([node(45, "kwin-screencast-org.kde.kcalc", 42)])
        self.assertEqual(self.graph.captures(), {})
        self.graph.update([node(47, "plasma-screencast-45", 43, "Stream/Input/Video", "plasmashell"), link(49, 45, 47)])
        self.assertEqual(self.graph.captures(), {})
        self.graph.update([client(60, "obs"), node(61, "obs", 60, "Stream/Input/Video", "obs"), link(62, 45, 61)])
        self.assertEqual(self.graph.captures(), {45: "obs"})

    def test_unrelated_and_malformed_objects(self):
        self.graph.update([node(64, "webcam", 42, "Video/Source"), node(70, "music", 43, "Stream/Output/Audio"), None, {}, {"id": "x"}, {"id": 1, "info": []}])
        self.assertEqual(self.graph.captures(), {})

    def test_x11_is_declared_unsupported(self):
        self.assertTrue(unsupported({"XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": "wayland-0"}))
        self.assertTrue(unsupported({}))
        self.assertFalse(unsupported({"WAYLAND_DISPLAY": "wayland-0"}))


class Watching(unittest.IsolatedAsyncioTestCase):
    """The real reader, with a fake ``pw-dump`` that relays what the test writes to a file."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.feed = d / "feed"
        self.feed.write_text("")
        (d / "pw-dump").write_text(f'#!/bin/sh\necho $$ > "{d}/pid"\nexec /usr/bin/tail -n +1 -f "{self.feed}"\n')
        (d / "pw-dump").chmod(0o755)
        self.seen = []
        self.env = {"XDG_SESSION_TYPE": "wayland", "PATH": str(d)}
        self.watcher = CaptureWatcher(self.seen.append, self.env)

    async def asyncTearDown(self):
        await self.watcher.stop()
        self.tmp.cleanup()

    def write(self, *objects):
        with self.feed.open("a") as fh:
            fh.write(json.dumps(list(objects), indent=2) + "\n")

    def states(self):
        return [s["state"] for s in self.seen]

    async def test_follows_changes_and_survives_a_crash(self):
        self.write(client(42, "kwin_wayland"))
        with mock.patch.object(capture_mod, "RETRY_BASE", 0.05):
            self.watcher.start()
            await until(lambda: self.states() == ["starting", "watching"])
            self.write(node(50, "kwin-screencast-DP-1", 42))
            await until(lambda: self.seen[-1]["captures"] == {50: ""})
            os.kill(int((Path(self.tmp.name) / "pid").read_text()), signal.SIGKILL)
            await until(lambda: "unavailable" in self.states())
            await until(lambda: self.seen[-1]["captures"] == {50: ""}, what="watch again")
        self.assertEqual(self.states().count("starting"), 1, "new attempts must not make the interface blink")

    async def test_silence_garbage_and_missing_program_are_failures(self):
        with mock.patch.object(capture_mod, "FIRST_ANSWER", 0.2):
            self.watcher.start()
            await until(lambda: self.states() == ["starting", "unavailable"])
        await self.watcher.stop()
        self.feed.write_text("[\ngarbage\n]\n")
        self.seen.clear()
        self.watcher.start()
        await until(lambda: self.states() == ["starting", "unavailable"])
        await self.watcher.stop()
        self.seen.clear()
        self.watcher._env = {**self.env, "PATH": "/nonexistent"}
        self.watcher.start()
        await until(lambda: self.states() == ["starting", "unavailable"])
        self.assertIn("pw-dump", self.seen[-1]["error"])


class Details(unittest.TestCase):
    def test_everything_is_hidden_by_default(self):
        self.assertEqual(Privacy(Config(privacy_manual=True)).hidden, GROUPS)
        self.assertEqual(Privacy(Config()).hidden, ())

    def test_shortcut_names(self):
        self.assertEqual(key_text(DEFAULT), "Meta+Shift+H")
        self.assertEqual(key_text(CTRL | ALT | 0x01000030), "Ctrl+Alt+F1")
        self.assertEqual((key_text(0), key_text(META | 0x01000009)), ("", "Meta+Print"))


if __name__ == "__main__":
    unittest.main()
