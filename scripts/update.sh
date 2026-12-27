#!/usr/bin/env bash
# Fetches the new version, if this folder is a git clone, and reinstalls. Settings and login are kept.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
if git -C "$ROOT" rev-parse --abbrev-ref '@{upstream}' >/dev/null 2>&1; then
    git -C "$ROOT" pull --ff-only
fi
exec "$ROOT/scripts/install.sh"
