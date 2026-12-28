"""Installs, updates and removes in a throwaway home folder, without touching the user's systemd."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from support import ROOT

ID = "io.github.jarodsim.hermescompanion"


@unittest.skipUnless(shutil.which("kpackagetool6"), "kpackagetool6 is not installed")
class Packaging(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home with spaço & 100%"
        fake = Path(self.tmp.name) / "bin"
        self.home.mkdir()
        fake.mkdir()
        self.calls = Path(self.tmp.name) / "calls"
        for name in ("systemctl", "busctl"):
            (fake / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.calls}"\n')
            (fake / name).chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
        self.env.update(HOME=str(self.home), PATH=f"{fake}:{os.environ['PATH']}", QT_QPA_PLATFORM="offscreen")

    def tearDown(self):
        self.tmp.cleanup()

    def script(self, name, *args):
        run = subprocess.run([ROOT / "scripts" / name, *args], env=self.env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        return run.stdout

    def files(self):
        return {str(p.relative_to(self.home)) for p in self.home.rglob("*") if p.is_file() and "/.cache/" not in str(p)}

    def test_cycle(self):
        self.assertIn("Add", self.script("install.sh"))
        installed = self.files()
        self.assertIn(f".local/share/plasma/plasmoids/{ID}/metadata.json", installed)
        self.assertIn(".local/share/hermes-companion/hermes_companion/service.py", installed)
        self.assertIn(f".local/share/dbus-1/services/{ID}.Daemon.service", installed)
        self.assertIn(f".local/share/plasma/plasmoids/{ID}/contents/locale/pt_BR/LC_MESSAGES/plasma_applet_{ID}.mo", installed)
        self.assertIn(".local/share/hermes-companion/locale/pt_BR/LC_MESSAGES/hermes-companion.mo", installed)
        self.assertIn(f".local/share/krunner/dbusplugins/{ID}.desktop", installed)
        self.assertIn(f".local/share/icons/hicolor/scalable/apps/{ID}.svg", installed)
        self.assertIn(f".local/share/plasma/plasmoids/{ID}/contents/icons/{ID}.svg", installed)
        self.assertIn("busctl --user emit /krunnerrc org.kde.kconfig.notify ConfigChanged a{saay} 1 Plugins 0", self.calls.read_text())
        unit = (self.home / ".config/systemd/user/hermes-companion.service").read_text()
        self.assertNotIn("@LIB@", unit)
        self.assertIn("100%%/.local/share/hermes-companion\"", unit)
        self.assertFalse([f for f in installed if "__pycache__" in f])

        config = self.home / ".config/hermes-companion/config.json"
        config.parent.mkdir()
        config.write_text("{}")
        self.assertIn("restart Plasma", self.script("update.sh"))
        self.assertEqual(self.files() - installed, {".config/hermes-companion/config.json"})

        self.assertIn("kept", self.script("uninstall.sh"))
        self.assertFalse([f for f in self.files() if "ermes" in f and "config.json" not in f])
        self.assertTrue(config.exists())
        self.script("install.sh")
        self.script("uninstall.sh", "--purge")
        self.assertFalse([f for f in self.files() if "ermes" in f])
        self.assertIn(f"{ID}.Daemon /io/github/jarodsim/hermescompanion/Daemon {ID}.Daemon1 SignOut", self.calls.read_text())

    def test_package(self):
        with tempfile.TemporaryDirectory() as d:
            copy = Path(d) / "p"
            shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns("dist", ".git"))
            subprocess.run([copy / "scripts/package.sh"], check=True, capture_output=True, timeout=60)
            with zipfile.ZipFile(next((copy / "dist").glob("*.plasmoid"))) as z:
                self.assertIn("metadata.json", z.namelist())
                self.assertIn("contents/ui/main.qml", z.namelist())
                self.assertIn(f"contents/locale/pt_BR/LC_MESSAGES/plasma_applet_{ID}.mo", z.namelist())


class Source(unittest.TestCase):
    def test_only_the_client_talks_to_the_service(self):
        """The interface knows nothing about D-Bus or HTTP outside HermesClient.qml."""
        for p in (ROOT / "plasmoid").rglob("*.qml"):
            if p.name != "HermesClient.qml":
                self.assertIsNone(re.search(r"workspace\.dbus|XMLHttpRequest|WebSocket", p.read_text()), p)

    def test_clipboard_is_read_only_when_asked(self):
        """An object that follows the clipboard may only exist during the user's action."""
        sources = {p.name: p.read_text() for p in (ROOT / "plasmoid").rglob("*.qml")}
        self.assertEqual([n for n, s in sources.items() if "kquickcontrolsaddons" in s or "Clipboard {" in s], ["Copied.qml"])
        self.assertEqual([n for n, s in sources.items() if re.search(r"\bCopied\b(?! text)", s) and n != "Copied.qml"], ["HermesClient.qml"])
        self.assertIn("copied.destroy()", sources["HermesClient.qml"])

    def test_remote_text_is_never_autodetected_as_rich(self):
        """Without textFormat, a Label interprets HTML that comes from the server. Every text that is not a fixed i18n
        or a number must declare its format."""
        for p in (ROOT / "plasmoid").rglob("*.qml"):
            if p.name.startswith("Config"):
                continue
            for block in re.findall(r"(?:Label|Heading) \{(.*?)\n\s*\}", p.read_text(), re.S):
                if re.search(r"text: .*(modelData|chat|error|title|activity)\b", block) and "i18n" not in block:
                    self.assertIn("textFormat", block, p)


if __name__ == "__main__":
    unittest.main()
