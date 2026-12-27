"""Translations: complete, readable by gettext in both places, and used by the real service modules."""

import gettext
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import translations
from hermes_companion import i18n


class Translations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_every_text_is_translated(self):
        self.assertEqual(translations.problems(), [])

    def test_the_file_is_what_the_script_writes(self):
        for path in translations.PO.glob("*.po"):
            again = self.dir / path.name
            translations.write(again, translations.collect(), translations.read(path))
            self.assertEqual(again.read_text(), path.read_text(), "run scripts/translations.py update")

    def test_problems_are_noticed(self):
        with mock.patch.object(translations, "PO", self.dir):
            known = {k: ["x"] * (2 if k[1] else 1) for k in translations.collect()}
            known["removed", ""] = ["x"]
            known.pop(("Updates and notifications", ""))
            translations.write(self.dir / "xx.po", known, known)
            found = "\n".join(translations.problems())
        self.assertIn("missing: Updates and notifications", found)
        self.assertIn("no longer used: removed", found)
        self.assertIn("different fields: %1 min ago", found)

    def test_gettext_reads_both_copies(self):
        translations.build(self.dir / "plasmoid", self.dir / "lib")
        for folder, domain in (("plasmoid/contents/locale", "plasma_applet_io.github.jarodsim.hermescompanion"), ("lib/locale", i18n.DOMAIN)):
            pt = gettext.translation(domain, self.dir / folder, ["pt_BR"])
            self.assertEqual(pt.gettext("Hidden by privacy mode"), "Oculto pelo modo de privacidade")
            self.assertEqual(pt.gettext("{reason}.\n\nYour question: {question}"), "{reason}.\n\nSua pergunta: {question}")
            self.assertEqual([pt.ngettext("%1 day ago", "%1 days ago", n) for n in (1, 2)], ["há %1 dia", "há %1 dias"])

    def test_the_service_follows_the_session(self):
        translations.build(self.dir / "plasmoid", self.dir)
        code = "from hermes_companion import i18n, privacy; import importlib; print(privacy.HIDDEN_TEXT)"
        (self.dir / "hermes_companion").symlink_to(ROOT / "daemon/hermes_companion")
        # The catalogue is looked for next to the package, wherever it is installed.
        setup = f"import pathlib; r = pathlib.Path.resolve; pathlib.Path.resolve = lambda p: p if {str(self.dir)!r} in str(p) else r(p); "

        def text(**env: str) -> str:
            clean = {"PATH": os.environ["PATH"], "PYTHONPATH": str(self.dir), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
            return subprocess.run([sys.executable, "-c", setup + code], env=clean | env, capture_output=True, text=True, check=True).stdout.strip()

        portuguese, english = "Oculto pelo modo de privacidade", "Hidden by privacy mode"
        self.assertEqual(text(LANG="pt_BR.UTF-8"), portuguese)
        self.assertEqual(text(LANG="en_US.UTF-8", LANGUAGE="pt_BR:en"), portuguese)
        self.assertEqual(text(LANG="pt_BR.UTF-8", LANGUAGE="en_US:pt_BR"), english)
        self.assertEqual(text(LANG="de_DE.UTF-8"), english)
        self.assertEqual(text(), english)

    def test_nothing_is_translated_outside_the_catalogue(self):
        """A text in another language in the code would reach every user. Two are on purpose, to read what users type and sent."""
        allowed = {"attach.py": 1, "runner.py": 1}
        for path in [*(ROOT / "daemon").rglob("*.py"), *(ROOT / "plasmoid").rglob("*.qml")]:
            lines = [n for n in path.read_text().splitlines() if re.search("[à-öø-ÿ]", n, re.I)]
            self.assertEqual(len(lines), allowed.get(path.name, 0), (path.name, lines))


class Release(unittest.TestCase):
    def run_in_copy(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.root / "scripts/release.sh"), *args], capture_output=True, text=True)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("scripts/common.sh", "scripts/release.sh", "daemon/hermes_companion/__init__.py", "plasmoid/metadata.json"):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes((ROOT / name).read_bytes())
        (self.root / "scripts/release.sh").chmod(0o755)
        self.log = self.root / "CHANGELOG.md"
        self.log.write_text("# Changelog\n\n## 99.1.0 (unreleased)\n\n- New\n\n## 0.1.0 (2026-01-01)\n\nOld\n")

    def test_prepare_and_notes(self):
        self.assertNotEqual(self.run_in_copy("99.2.0").returncode, 0, "without a heading")
        self.assertNotEqual(self.run_in_copy("--notes").returncode, 0, "the current version has no heading")
        self.assertEqual(self.run_in_copy("99.1.0").returncode, 0)
        self.assertRegex(self.log.read_text(), r"## 99\.1\.0 \(\d{4}-\d\d-\d\d\)\n\n- New\n\n## 0\.1\.0 \(2026-01-01\)")
        self.assertIn('"99.1.0"', (self.root / "daemon/hermes_companion/__init__.py").read_text())
        self.assertIn('"Version": "99.1.0"', (self.root / "plasmoid/metadata.json").read_text())
        self.assertEqual(self.run_in_copy("--notes").stdout, "- New\n")
        self.assertNotEqual(self.run_in_copy("99.1.0").returncode, 0, "already dated")
        self.log.write_text(self.log.read_text().replace("## 99.1.0", "## 99.2.0 (unreleased)\n\n- Newer\n\n## 99.1.0"))
        self.assertNotEqual(self.run_in_copy("--notes").returncode, 0)


if __name__ == "__main__":
    unittest.main()
