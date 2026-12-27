"""Configuration shared by all instances of the widget. It never contains secrets."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from .i18n import _
from .net import BaseUrl


def _xdg(var: str, default: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / default) / "hermes-companion"


def config_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "config.json"


def cache_path() -> Path:
    return _xdg("XDG_CACHE_HOME", ".cache") / "state.json"


@dataclass
class Config:
    url: str = ""
    poll_visible: int = 15
    poll_hidden: int = 60
    usage_days: int = 30
    notify_connection: bool = True
    notify_cron_ok: bool = True
    notify_cron_error: bool = True
    notify_reply: bool = True
    #: Stored so that a restart of the service in the middle of a recording does not turn the mode off.
    privacy_manual: bool = False
    privacy_auto: bool = True
    privacy_show_account: bool = False
    privacy_show_services: bool = False
    privacy_show_tasks: bool = False
    privacy_show_sessions: bool = False
    privacy_show_chat: bool = False
    privacy_show_usage: bool = False

    LIMITS = {"poll_visible": (5, 300), "poll_hidden": (15, 1800), "usage_days": (1, 365)}

    def updated(self, changes: dict[str, Any]) -> "Config":
        """A validated copy with ``changes`` applied; ``ValueError`` explains what is wrong."""
        values = asdict(self)
        kinds = {f.name: type(getattr(self, f.name)) for f in fields(self)}
        for key, value in changes.items():
            if key not in kinds:
                raise ValueError(_("Unknown option: {key}").format(key=key))
            if kinds[key] is bool:
                if not isinstance(value, bool):
                    raise ValueError(_("{key} must be true or false").format(key=key))
            elif kinds[key] is int:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(_("{key} must be a number").format(key=key))
                low, high = self.LIMITS[key]
                value = max(low, min(high, int(value)))
            elif key == "url":
                value = str(value or "").strip()
                if value:
                    value = str(BaseUrl.parse(value))
            values[key] = value
        return Config(**values)


def load_config(path: Path | None = None) -> Config:
    data = read_json(path or config_path())
    known = {f.name for f in fields(Config)}
    try:
        return Config().updated({k: v for k, v in data.items() if k in known})
    except ValueError:
        return Config()


def read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(path: Path, data: Any) -> None:
    """Atomic writing, readable by the user only."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")  # created with 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
