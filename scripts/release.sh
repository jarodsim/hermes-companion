#!/usr/bin/env bash
# Prepares a version, or prints the changelog notes of the current one.
#
#     scripts/release.sh 0.6.0      sets the version in the service, in the widget and in the changelog
#     scripts/release.sh --notes    prints the notes; fails if the latest entry is "(unreleased)"
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
/usr/bin/python3 - "$ROOT" "$VERSION" "${1:-}" <<'PY'
import re, sys
from datetime import date
from pathlib import Path

root, current, wanted = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
changelog = root / "CHANGELOG.md"
text = changelog.read_text()


def heading(version: str) -> re.Match[str]:
    found = re.search(rf"^## {re.escape(version)} \((.+)\)$", text, re.M)
    return found or sys.exit(f"CHANGELOG.md has no heading for {version}")


if wanted == "--notes":
    found = heading(current)
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", found[1]):
        sys.exit(f"{current} is not released: {found[1]}")
    # With newer entries above, the code already has changes that this version does not describe.
    if re.search(r"^## .*$", text, re.M)[0] != found[0]:
        sys.exit(f"CHANGELOG.md has entries newer than {current}")
    print(re.split(r"^## ", text[found.end():], maxsplit=1, flags=re.M)[0].strip())
elif re.fullmatch(r"\d+\.\d+\.\d+", wanted):
    found = heading(wanted)
    if found[1] != "unreleased":
        sys.exit(f"{wanted} is already dated {found[1]} in CHANGELOG.md")
    changelog.write_text(f"{text[:found.start()]}## {wanted} ({date.today()}){text[found.end():]}")
    for name, before, after in (("daemon/hermes_companion/__init__.py", f'__version__ = "{current}"', f'__version__ = "{wanted}"'),
                                ("plasmoid/metadata.json", f'"Version": "{current}"', f'"Version": "{wanted}"')):
        path = root / name
        content = path.read_text()
        if content.count(before) != 1:
            sys.exit(f"{name} does not have {before}")
        path.write_text(content.replace(before, after))
    print(f"Version {wanted} prepared. Check with git diff, commit and push to main.")
else:
    sys.exit("Usage: scripts/release.sh VERSION | --notes")
PY
