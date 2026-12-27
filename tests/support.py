"""Test support: paths, a simulated browser and an engine connected to the mock."""

import asyncio
import http.client
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "daemon"), str(ROOT / "mock")]
sys.dont_write_bytecode = True

from hermes_companion.config import Config  # noqa: E402
from hermes_companion.engine import Engine  # noqa: E402
from hermes_companion.wallet import MemoryWallet  # noqa: E402
from mock_hermes import MockHermes  # noqa: E402


def browser_login(url: str, username: str, password: str) -> None:
    """Does what the browser would do: opens the page, sends the password and follows to the loopback."""
    u = urlsplit(url)

    def call(host, port, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection(host, port, timeout=20)
        conn.request(method, path, json.dumps(body) if body else None,
                     {"Content-Type": "application/json", **(headers or {})})
        res = conn.getresponse()
        data = res.read()
        cookies = "; ".join(v.split(";")[0] for k, v in res.getheaders() if k.lower() == "set-cookie")
        conn.close()
        return res.status, cookies, data

    status, cookies, _ = call(u.hostname, u.port, "GET", f"{u.path}?{u.query}")
    assert status == 302, status
    status, _, data = call(u.hostname, u.port, "POST", "/auth/password-login",
                           {"provider": "basic", "username": username, "password": password}, {"Cookie": cookies})
    assert status == 200, (status, data)
    target = urlsplit(json.loads(data)["next"])
    assert "code" in parse_qs(target.query)
    status, _, _ = call(target.hostname, target.port, "GET", f"{target.path}?{target.query}")
    assert status == 200, status


async def until(check, timeout=8.0, what="condition"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        await asyncio.sleep(0.01)
    raise AssertionError(f"timed out: {what}")


class EngineCase(unittest.IsolatedAsyncioTestCase):
    """Each test gets its own simulated server, wallet and cache."""

    config: dict = {}

    async def asyncSetUp(self):
        self.mock = MockHermes(delay=0.01)
        await self.mock.start()
        self.dir = tempfile.TemporaryDirectory()
        self.wallet = MemoryWallet()
        self.notes, self.emitted = [], []
        self.engine = self.make_engine()

    async def asyncTearDown(self):
        await self.engine.stop()
        await self.mock.stop()
        self.dir.cleanup()

    def make_engine(self, *, withdraw=lambda hidden: None, capture=None, show_chat=lambda: None, **config):
        return Engine(Config(**{"url": self.mock.url, **self.config, **config}), self.wallet, withdraw=withdraw, capture=capture, show_chat=show_chat,
                      send_notification=lambda *a: self.notes.append(a), emit=lambda s, v: self.emitted.append((s, v)),
                      cache_file=Path(self.dir.name) / "state.json")

    @property
    def conn(self):
        return self.engine.state["connection"]

    async def sign_in(self):
        url = await self.engine.sign_in()
        await asyncio.to_thread(browser_login, url, "demo", "demo")
        await until(lambda: self.conn["state"] == "online" and self.conn["live"], what="sign in and connect")

    async def online(self, visible=True):
        await self.engine.start()
        self.engine.set_visible(visible)
        await self.sign_in()
        await until(lambda: self.engine.state["cron"], what="agendamentos")

    def titles(self):
        return [n[0] for n in self.notes]
