#!/usr/bin/env bash
# Creates in dist/ the .plasmoid (interface only) and the full package with the helper service.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
mkdir -p "$ROOT/dist"
staged="$(mktemp -d)"
trap 'rm -rf "$staged"' EXIT
stage "$staged/plasmoid" "$staged/service"
/usr/bin/python3 - "$ROOT" "$VERSION" "$staged/plasmoid" <<'PY'
import json, sys, tarfile, zipfile
from pathlib import Path

root, version, plasmoid = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
declared = json.loads((root / "plasmoid/metadata.json").read_text())["KPlugin"]["Version"]
if declared != version:
    sys.exit(f"Different versions: widget {declared}, service {version}")
dist = root / "dist"
with zipfile.ZipFile(dist / f"hermes-companion-{version}.plasmoid", "w", zipfile.ZIP_DEFLATED) as z:
    for p in sorted(plasmoid.rglob("*")):
        if p.is_file():
            z.write(p, p.relative_to(plasmoid))
skip = {"dist", "__pycache__", ".git", ".claude"}
with tarfile.open(dist / f"hermes-companion-{version}.tar.gz", "w:gz") as t:
    t.add(root, f"hermes-companion-{version}", filter=lambda i: None if Path(i.name).name in skip else i)
print(*sorted(str(p) for p in dist.glob(f"*{version}*")), sep="\n")
PY
