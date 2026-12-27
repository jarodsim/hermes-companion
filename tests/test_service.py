"""The real service, as a process, on a D-Bus bus isolated from the one of the user's session."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import support
from support import ROOT, browser_login

INNER = "HERMES_COMPANION_TEST_BUS"

if not os.environ.get(INNER):
    @unittest.skipUnless(shutil.which("dbus-run-session"), "dbus-run-session is not installed")
    class Service(unittest.TestCase):
        def test_in_private_bus(self):
            run = subprocess.run(["dbus-run-session", f"--config-file={ROOT / 'tests/private-bus.conf'}", "--",
                                  sys.executable, "-W", "ignore", "-m", "unittest", "test_service"], cwd=ROOT / "tests",
                                 env={**os.environ, INNER: "1"}, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
            self.assertEqual(run.returncode, 0, run.stderr[-6000:])
else:
    import dbus
    import dbus.mainloop.glib
    from gi.repository import GLib

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    NAME, PATH, IFACE = "io.github.jarodsim.hermescompanion.Daemon", "/io/github/jarodsim/hermescompanion/Daemon", "io.github.jarodsim.hermescompanion.Daemon1"

    class Service(unittest.TestCase):
        wallet = True

        def setUp(self):
            self.procs = []
            self.dir = tempfile.TemporaryDirectory()
            d = Path(self.dir.name)
            # The detector reads this file, and not the user's PipeWire.
            self.pipewire = d / "pipewire"
            self.pipewire.write_text("[\n]\n")
            (d / "bin").mkdir()
            (d / "bin/pw-dump").write_text(f'#!/bin/sh\nexec tail -n +1 -f "{self.pipewire}"\n')
            (d / "bin/pw-dump").chmod(0o755)
            self.env = {**os.environ, "PATH": f"{d / 'bin'}:{os.environ['PATH']}", "XDG_SESSION_TYPE": "wayland", "XDG_CONFIG_HOME": str(d / "config"), "XDG_CACHE_HOME": str(d / "cache"),
                        "PYTHONPATH": str(ROOT / "daemon"), "PYTHONDONTWRITEBYTECODE": "1"}
            self.log = open(d / "log", "w+")
            self.spawn([sys.executable, str(ROOT / "tests/fake_desktop.py"), *([] if self.wallet else ["--no-wallet"])]).stdout.readline()
            mock = self.spawn([sys.executable, str(ROOT / "mock/mock_hermes.py"), "--port", "0"])
            self.url = re.search(r"http://[\d.:]+", mock.stdout.readline())[0]
            self.bus = dbus.SessionBus()
            self.changes = []
            self.bus.add_signal_receiver(lambda s, v: self.changes.append((str(s), json.loads(v))), "Changed", IFACE)
            self.daemon = self.start_daemon()

        def tearDown(self):
            for p in reversed(self.procs):
                p.terminate()
                p.wait(10)
                p.stdout.close()
            self.log.close()
            self.dir.cleanup()

        def spawn(self, cmd):
            p = subprocess.Popen(cmd, env=self.env, stdout=subprocess.PIPE, stderr=self.log, stdin=subprocess.DEVNULL, text=True)
            self.procs.append(p)
            return p

        def start_daemon(self, idle=None, attach=True):
            code = f"import sys, hermes_companion.service as s; s.IDLE_EXIT_SECONDS = {idle}; sys.exit(s.main())"
            p = self.spawn([sys.executable, *(["-c", code] if idle else ["-m", "hermes_companion"])])
            self.until(lambda: self.bus.name_has_owner(NAME))
            if attach:
                self.until(lambda: self.state()["privacy"]["detector"] == "watching")
            return p

        def krunner(self, method, *args, **kwargs):
            obj = self.bus.get_object(NAME, "/io/github/jarodsim/hermescompanion/Runner", introspect=False)
            return obj.get_dbus_method(method, "org.kde.krunner1")(*args, **kwargs)

        def until(self, check, timeout=10):
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                while GLib.MainContext.default().iteration(False):
                    pass
                value = check()
                if value:
                    return value
                time.sleep(0.02)
            self.fail("timed out:\n" + Path(self.log.name).read_text()[-3000:])

        def call(self, method, *args):
            reply = dbus.Interface(self.bus.get_object(NAME, PATH, introspect=False), IFACE).get_dbus_method(method)(*args)
            return json.loads(reply) if reply else None

        def state(self, visible=True):
            return self.call("Attach", "test", visible)["value"]

        def dump(self, name, path, iface):
            return [str(x) for x in dbus.Interface(self.bus.get_object(name, path), iface).Dump()]

        def sign_in(self):
            self.assertTrue(self.call("Configure", json.dumps({"url": self.url}))["ok"])
            browser_login(self.call("SignIn")["value"], "demo", "demo")
            self.until(lambda: self.state()["connection"]["live"])

        def test_full_cycle(self):
            self.assertEqual(self.state()["connection"]["state"], "unconfigured")
            self.assertIn("http", self.call("Configure", '{"url": "x"}')["error"])
            self.assertFalse(self.call("Configure", "[]")["ok"])
            self.assertFalse(self.call("SignIn")["ok"])
            self.sign_in()
            self.until(lambda: any(s == "sessions" and v for s, v in self.changes))
            self.assertTrue(self.state()["connection"]["wallet"])

            saved = self.dump("org.kde.kwalletd6", "/modules/kwalletd6", "test.Wallet")
            token = json.loads(saved[0])["refresh_token"]
            files = [p for p in Path(self.dir.name).rglob("*") if p.is_file()]
            self.daemon.terminate()
            self.daemon.wait(10)
            files = [p for p in Path(self.dir.name).rglob("*.json")]
            self.assertEqual(len(files), 2)
            for p in files:
                self.assertNotIn(token, p.read_text())
                self.assertEqual(p.stat().st_mode & 0o077, 0)

            self.until(lambda: not self.bus.name_has_owner(NAME))
            self.start_daemon()  # the login comes from the wallet
            self.until(lambda: self.state(False)["connection"]["live"])
            self.assertTrue(self.call("Send", "fail <b>&")["ok"])
            sent = self.until(lambda: self.dump("org.freedesktop.Notifications", "/org/freedesktop/Notifications", "test.Notifications"))
            self.assertEqual(sent, ["Hermes: error in the reply|Simulated model failure"])
            self.assertTrue(self.call("SignOut")["ok"])
            self.assertEqual(self.dump("org.kde.kwalletd6", "/modules/kwalletd6", "test.Wallet"), [])

        def test_privacy(self):
            """Shortcut, capture and notifications over D-Bus, with the real service."""
            notes = ("org.freedesktop.Notifications", "/org/freedesktop/Notifications")
            accel = dbus.Interface(self.bus.get_object("org.kde.kglobalaccel", "/kglobalaccel"), "test.Accel")
            self.until(lambda: self.state()["privacy"]["shortcut"] == "Meta+Shift+H")
            accel.Edit(0x10000000 | ord("P"))
            self.until(lambda: self.state()["privacy"]["shortcut"] == "Meta+P")
            self.sign_in()
            self.until(lambda: self.state(False)["cron"])
            self.assertTrue(self.call("Send", "hello")["ok"])
            sent = self.until(lambda: self.dump(*notes, "test.Notifications"))
            self.assertIn("Hermes replied|", sent[0])

            accel.Press("outra-acao")
            accel.Press("toggle-privacy")
            self.until(lambda: self.state(False)["privacy"]["active"])
            state = self.state(False)
            self.assertEqual((state["cron"], state["chat"]["messages"], state["config"]["url"]), ([], [], ""))
            closed = lambda: [str(x) for x in dbus.Interface(self.bus.get_object(*notes), "test.Notifications").Closed()]
            self.assertEqual(self.until(closed), sent)
            self.assertTrue(self.call("Send", "hello again")["ok"])
            self.assertEqual(self.until(lambda: self.dump(*notes, "test.Notifications")[1:]),
                             ["News from Hermes|Details hidden by privacy mode."])

            self.daemon.terminate()  # a restart in the middle of a recording reveals nothing
            self.daemon.wait(10)
            self.assertFalse(accel.Present())
            self.changes.clear()
            self.start_daemon()
            self.assertTrue(self.state(False)["privacy"]["active"])
            self.assertNotIn(self.url, json.dumps(self.changes))
            self.assertTrue(self.call("TogglePrivacy")["ok"])
            self.assertFalse(self.state(False)["privacy"]["active"])

            node = {"id": 9, "type": "PipeWire:Interface:Node", "info": {"props": {"media.name": "kwin-screencast-DP-1", "media.class": "Stream/Output/Video"}}}
            with self.pipewire.open("a") as fh:
                fh.write(json.dumps([node], indent=2) + "\n")
            self.until(lambda: self.state(False)["privacy"]["capturing"])
            self.assertEqual(self.state(False)["cron"], [])
            self.assertTrue(self.call("ShowDuringCapture")["ok"])
            self.assertTrue(self.state(False)["cron"])

        def test_attachments(self):
            """File by address, image by bytes and text by value; the result of the sending arrives through the
            signal."""
            self.sign_in()
            image = b"\x89PNG\r\n\x1a\n" + b"ficticia" * 1000
            (Path(self.dir.name) / "notes with spaço.txt").write_text("fake one")
            self.assertTrue(self.call("AddFiles", json.dumps([f"file://{self.dir.name}/notes%20with%20spa%C3%A7o.txt"]))["ok"])
            self.assertTrue(self.call("AddImage", dbus.ByteArray(image))["ok"])
            self.assertTrue(self.call("AddText", "quoted", True)["ok"])
            for method, args in (("AddFiles", ("{}",)), ("AddFiles", ('["file:///dev/null"]',)), ("AddImage", (dbus.ByteArray(b"x"),)), ("AddText", ("", False))):
                self.assertFalse(self.call(method, *args)["ok"])
            items = self.state()["draft"]["items"]
            self.assertEqual([(i["name"], i["size"], i["warning"]) for i in items],
                             [("notes with spaço.txt", 8, False), ("pasted-image.png", len(image), False), ("Copied text", 6, True)])
            self.assertTrue(self.call("RemoveAttachment", items[0]["id"])["ok"])
            self.assertTrue(self.call("CancelSend")["ok"])
            token = self.call("Send", "hello")["value"]
            done = self.until(lambda: [v for s, v in self.changes if s == "draft" and v["outcome"]["id"] == token])
            self.assertEqual((done[-1]["outcome"]["error"], done[-1]["items"]), ("", []))
            self.assertEqual(len(self.state()["chat"]["messages"][0]["attachments"]), 2)

        def test_model(self):
            """Listing, changing and confirming over D-Bus. What is sensitive on the server goes neither through it
            nor to the log."""
            self.sign_in()
            self.until(lambda: self.state()["model"])
            offered = {m["id"]: p["id"] for p in self.call("Models")["value"] for m in p["models"]}
            self.assertEqual(self.call("SetModel", offered["small-model"], "small-model")["value"]["status"], "done")
            self.until(lambda: [v for s, v in self.changes if s == "chat" and v["model"] == "small-model"])
            asked = self.call("SetModel", offered["expensive-model"], "expensive-model")["value"]
            self.assertEqual((asked["status"], self.state()["chat"]["model"]), ("confirm", "small-model"))
            self.assertEqual(self.call("ConfirmModel", asked["code"])["value"]["status"], "done")
            self.assertFalse(self.call("ConfirmModel", asked["code"])["ok"])
            self.assertFalse(self.call("SetModel", "x", "y")["ok"])
            refused = self.call("SetModel", offered["refused-model"], "refused-model")
            state = self.state()
            self.assertEqual((state["chat"]["model"], state["model"]["model"]), ("expensive-model", "mock-model"))
            self.daemon.terminate()
            self.daemon.wait(10)
            disk = "".join(p.read_text() for p in Path(self.dir.name).rglob("*") if p.is_file() and "bin" not in p.parts)
            for secret in ("sk-mock-secret", "10.1.2.3", "API_KEY"):
                self.assertNotIn(secret, json.dumps([refused, state, self.changes]) + disk)

        def test_krunner(self):
            """As KRunner does, without a widget: activates, asks, closes. The service waits for the reply and only
            then exits."""
            notes = ("org.freedesktop.Notifications", "/org/freedesktop/Notifications")
            self.sign_in()
            self.assertEqual([h["title"] for h in self.call("Search", "trip")["value"]], ["Plan the trip"])
            self.assertEqual(self.krunner("Match", "firefox"), [])
            found = self.krunner("Match", "hermes sessions trip")
            self.assertEqual(found.signature, "(sssida{sv})")
            key, text, _icon, _category, _relevance, extra = found[0]
            self.assertEqual((text, extra["category"], list(extra["actions"])), ("Plan the trip", "Hermes", []))
            asked = []
            self.bus.add_signal_receiver(lambda: asked.append(1), "ShowChat", IFACE)
            self.krunner("Run", key, "")
            self.until(lambda: asked)
            self.assertEqual(self.state()["chat"]["session_id"], "local-mock2")

            self.krunner("Run", self.krunner("Match", "hermes hello")[0][0], "")  # with the widget open
            self.until(lambda: self.dump(*notes, "test.Notifications"))
            server = dbus.Interface(self.bus.get_object(*notes), "test.Notifications")
            self.assertIn("default", server.LastActions())
            self.call("NewChat")
            server.Click(1, "default")
            self.until(lambda: len(asked) == 2)
            self.assertIn("hello", [m["text"] for m in self.state()["chat"]["messages"]])

            self.daemon.terminate()
            self.daemon.wait(10)
            daemon = self.start_daemon(idle=1, attach=False)
            self.krunner("Run", self.krunner("Match", "hermes ask")[0][0], "")
            self.krunner("Teardown")
            sent = self.until(lambda: [n for n in self.dump(*notes, "test.Notifications") if "has a question" in n])
            self.assertEqual(server.LastActions(), [], "without a widget there is nowhere to open the conversation")
            time.sleep(2.5)
            self.assertIsNone(daemon.poll(), "exited with an unanswered question")
            state = self.state(False)
            self.assertTrue(self.call("Answer", state["chat"]["prompt"]["id"], "test")["ok"])
            self.call("Detach", "test")
            self.until(lambda: any("You chose: test" in n for n in self.dump(*notes, "test.Notifications")))
            self.assertEqual(daemon.wait(10), 0)
            self.assertEqual(len(sent), 1)

        def test_second_copy_refuses_to_start(self):
            self.assertEqual(self.spawn([sys.executable, "-m", "hermes_companion"]).wait(10), 1)

    class WithoutWallet(Service):
        wallet = False

        def test_full_cycle(self):
            """Without a wallet everything works, but the login does not survive and nothing goes to disk."""
            self.sign_in()
            self.assertFalse(self.state()["connection"]["wallet"])
            self.daemon.terminate()
            self.daemon.wait(10)
            self.assertNotIn("refresh_token", "".join(p.read_text() for p in Path(self.dir.name).rglob("*.json")))
            self.start_daemon()
            self.until(lambda: self.state()["connection"]["state"] == "signed_out")

        test_second_copy_refuses_to_start = test_privacy = test_krunner = test_attachments = test_model = None

if __name__ == "__main__":
    unittest.main()
