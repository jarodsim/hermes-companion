import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support  # noqa: F401
from hermes_companion import hermes, net
from hermes_companion.config import Config, load_config, write_json
from hermes_companion.engine import BACKOFF_MAX, backoff
from hermes_companion.net import BaseUrl, NetError, UnsafeUrl
from hermes_companion.notify import Notifier


def resolve(*ips):
    return mock.patch.object(net.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", (ip, 1)) for ip in ips])


class Urls(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(str(BaseUrl.parse(" http://100.64.0.1:9119/ ")), "http://100.64.0.1:9119")
        self.assertEqual(str(BaseUrl.parse("https://h.exemplo.ts.net/hermes/")), "https://h.exemplo.ts.net/hermes")
        self.assertEqual(BaseUrl.parse("https://h/x").ws, "wss://h/x")
        self.assertEqual(str(BaseUrl.parse("http://[fd7a:115c:a1e0::1]:9119")), "http://[fd7a:115c:a1e0::1]:9119")

    def test_rejects(self):
        for bad in ("", "100.64.0.1:9119", "ftp://x", "http://u:p@x", "http://x/?token=1", "http://x:99999", "http://", "http://a b"):
            with self.subTest(bad), self.assertRaises(ValueError):
                BaseUrl.parse(bad)

    def test_http_only_on_private_networks(self):
        for ip in ("127.0.0.1", "100.64.0.1", "192.168.1.2", "fd7a:115c:a1e0::1"):
            with self.subTest(ip), resolve(ip):
                self.assertEqual(BaseUrl.parse("http://hermes").address(), ip)
        for ips in (("140.238.1.1",), ("100.128.0.1",), ("8.8.8.8", "10.0.0.1"), ("10.0.0.1", "2001:db8::1")):
            with self.subTest(ips), resolve(*ips), self.assertRaises(UnsafeUrl):
                BaseUrl.parse("http://hermes").address()

    def test_connects_to_the_checked_address(self):
        """A second DNS resolution must not change the destination."""
        with resolve("10.0.0.9"), mock.patch.object(net.http.client, "HTTPConnection") as conn:
            conn.return_value.request.side_effect = OSError
            with self.assertRaises(NetError):
                net.request(BaseUrl.parse("http://hermes:9119"), "GET", "/")
            self.assertEqual(conn.call_args.args, ("10.0.0.9", 9119))


class Configuration(unittest.TestCase):
    def test_validation(self):
        cfg = Config().updated({"url": "http://10.0.0.1:9119/", "poll_visible": 1, "usage_days": 9999})
        self.assertEqual((cfg.url, cfg.poll_visible, cfg.usage_days), ("http://10.0.0.1:9119", 5, 365))
        for bad in ({"url": "x"}, {"nothing": 1}, {"notify_reply": "sim"}, {"poll_visible": True}):
            with self.subTest(bad), self.assertRaises(ValueError):
                cfg.updated(bad)

    def test_file_is_private_and_corruption_is_survivable(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sub" / "config.json"
            write_json(path, {"url": "http://10.0.0.1", "desconhecida": 1})
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(load_config(path).url, "http://10.0.0.1")
            path.write_text("{corrupted")
            self.assertEqual(load_config(path), Config())


class Backoff(unittest.TestCase):
    def test_grows_and_is_capped(self):
        top = [backoff(n, lambda: 1.0) for n in range(1, 10)]
        self.assertEqual(top[:4], [5, 10, 20, 40])
        self.assertEqual(top, sorted(top))
        self.assertEqual(backoff(10_000, lambda: 1.0), BACKOFF_MAX)
        self.assertEqual(backoff(1, lambda: 0.0), 2.5)


class Projections(unittest.TestCase):
    def test_garbage_never_raises(self):
        for junk in ({}, {"gateway_platforms": [1], "components": None, "memory": "x"}, {"active_agents": "3"}):
            hermes.project_status(junk)
            hermes.project_usage(junk)
            hermes.project_memory(junk)
            hermes.project_session(junk)
            hermes.project_job(junk)
            hermes.project_run(junk)

    def test_sensitive_fields_are_dropped(self):
        row = {"id": "a", "system_prompt": "SECRET", "model_config": "SECRET", "cwd": "/SECRET", "origin_json": "SECRET"}
        self.assertNotIn("SECRET", json.dumps([hermes.project_session(row), hermes.project_run(row), hermes.project_job(row)]))

    def test_messages_keep_only_speech(self):
        rows = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": ""}, {"role": "tool", "content": "x"},
                {"role": "user", "content": "y", "display_kind": "hidden"}, {"role": "system", "content": "z"},
                {"role": "assistant", "content": [{"type": "text", "text": "hello"}, {"type": "image_url"}]}]
        self.assertEqual([m["text"] for m in hermes.project_messages(rows)], ["hi", "hello"])

    def test_stale_claim_is_not_running(self):
        self.assertFalse(hermes.project_job({"fire_claim": {"at": "2020-01-01T00:00:00+00:00"}})["running"])


class Notifications(unittest.TestCase):
    JOB = {"id": "j", "name": "Backup", "last_run": 1000.0, "last_status": "ok", "last_error": "", "running": False}

    def setUp(self):
        self.sent = []
        self.n = Notifier(lambda *a: self.sent.append(a))

    def cron(self, job, *, baseline=False, now=1010.0, ok=True, error=True):
        return self.n.cron([job], now=now, baseline=baseline, ok=ok, error=error)

    def test_first_reading_is_silent_then_each_run_once(self):
        self.cron(self.JOB, baseline=True)
        self.cron(self.JOB)
        self.assertEqual(self.sent, [])
        new = {**self.JOB, "last_run": 1005.0}
        self.cron(new), self.cron(new)
        self.assertEqual(len(self.sent), 1)

    def test_survives_restart(self):
        self.cron(self.JOB)
        self.n = Notifier(self.n.send, self.n.seen)
        self.cron(self.JOB)
        self.assertEqual(len(self.sent), 1)

    def test_old_and_disabled_are_recorded_but_silent(self):
        self.assertEqual(len(self.cron(self.JOB, now=1000 + 2 * 86400)), 1)
        self.cron({**self.JOB, "last_run": 1006.0}, ok=False)
        self.assertEqual(self.sent, [])
        self.cron({**self.JOB, "last_run": 1007.0, "last_status": "error", "last_error": "no space"}, ok=False)
        self.assertEqual(self.sent[0][:2], ("Task failed", "Backup: no space"))

    def test_memory_is_bounded(self):
        for i in range(1000):
            self.n.once(str(i), "", "")
        self.assertLessEqual(len(self.n.seen), 300)


if __name__ == "__main__":
    unittest.main()
