"""Translations of the texts that the service produces: errors, notifications and KRunner items.

The texts are written in English. ``po/`` holds the translations, and the install script compiles them next to this
package. Without a catalogue for the user's language, or running from the source tree, they stay in English. Log
messages are not translated.
"""

import gettext
import os
from pathlib import Path

DOMAIN = "hermes-companion"
LOCALE_DIR = Path(__file__).resolve().parent.parent / "locale"


def languages() -> list[str]:
    """The user's languages up to English, which needs no catalogue: what comes after it is not wanted."""
    value = next(filter(None, map(os.environ.get, ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"))), "")
    wanted = []
    for code in value.split(":"):
        if code.startswith("en") or code.split(".")[0] in ("C", "POSIX"):
            break
        wanted.append(code)
    return wanted


_ = gettext.translation(DOMAIN, LOCALE_DIR, languages() or [""], fallback=True).gettext
