"""Attachments and context: what the user chose to send along with the next message.

Nothing here talks to Hermes. Error messages mention only the file name: the path never leaves the computer, and
neither the path nor the content goes to the service log or to the cache.
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, Iterator
from urllib.parse import quote, unquote, urlsplit

from .i18n import _

#: The limits of Hermes, in ``web_upload_limit.py``, ``uploads.py`` and ``session_ingress_media.py``.
MAX_ITEMS = 10
MAX_IMAGE = 25 * 1024 * 1024
MAX_FILE = 16 * 1024 * 1024
#: A pasted image crosses ``plasmashell`` and D-Bus in one go: anything larger would freeze the interface.
MAX_PASTE = 16 * 1024 * 1024
MAX_TEXT = 50_000
MAX_THUMB = 8 * 1024 * 1024
#: A multiple of 3, so that the base64 chunks have no padding in the middle.
CHUNK = 192 * 1024
#: What already reached the server is reused by a new attempt. Hermes keeps it for longer (24 h).
REUSE_FOR = 3600.0

_MAGIC = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF87a", "image/gif"), (b"GIF89a", "image/gif"))
_EXTENSION = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}

_SECRET_NAME = re.compile(
    r"^(id_(rsa|dsa|ecdsa|ed25519)(_sk)?(?!.*\.pub$).*|\.env(\..+)?|.+\.env|\.netrc|\.pgpass|\.npmrc|\.pypirc|\.git-credentials|\.htpasswd"
    r"|credentials(\.(json|ini|csv|db))?|client_secret.*\.json|secrets?(\.\w+)?|wallet\.dat|shadow|kubeconfig|login data|key[34]\.db|logins\.json"
    r"|.+\.(kdbx?|kwl|key|ppk|p12|pfx|jks|keystore|ovpn|agekey))$", re.I)
_SECRET_DIRS = frozenset({".ssh", ".gnupg", ".aws", ".kube", ".password-store", "kwalletd", "keyrings"})
_SECRET_TEXT = re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY|^PuTTY-User-Key-File|\bAKIA[0-9A-Z]{16}\b"
                          rb"|^\s*(export\s+)?\w*(PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY)\w*\s*=\s*\S", re.M)


class AttachError(Exception):
    """A message ready to be shown to the user."""


@dataclass(eq=False)
class Item:
    kind: str  # image, file or text
    name: str
    size: int
    path: str = ""
    text: str = ""
    mime: str = ""
    warning: bool = False
    #: A pasted image: a file without a name on disk, which is gone once closed or if the service goes down.
    paste: BinaryIO | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    #: The receipt from the server and the version of the file it refers to.
    remote: dict[str, Any] | None = None
    refs: dict[str, str] = field(default_factory=dict)  # conversation: reference already created in it

    def view(self) -> dict[str, Any]:
        thumb = ""
        if self.kind == "image" and self.size <= MAX_THUMB:
            path = f"/proc/{os.getpid()}/fd/{self.paste.fileno()}" if self.paste else self.path
            thumb = "file://" + quote(os.fsencode(path))
        return {"id": self.id, "kind": self.kind, "name": self.name, "size": self.size, "warning": self.warning,
                "preview": self.text[:300], "thumb": thumb}

    def shown(self) -> dict[str, Any]:
        """How it appears in the conversation, once sent."""
        return {"kind": self.kind, "name": self.name}

    def open(self) -> tuple[BinaryIO, int]:
        """The file as it is now, with type and size checked again."""
        if self.paste:
            return open(os.dup(self.paste.fileno()), "rb"), self.size
        handle, info = _open(self.path, self.name)
        try:
            _check_size(self.name, self.kind, info.st_size)
        except AttachError:
            handle.close()
            raise
        stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        if self.remote and self.remote["stamp"] != stamp:
            self.forget()
        self._stamp = stamp
        return handle, info.st_size

    _stamp: tuple[int, ...] = ()

    def arrived(self, receipt: dict[str, Any]) -> None:
        self.remote, self.refs = {"stamp": self._stamp, "at": time.monotonic(), **receipt}, {}

    def forget(self) -> None:
        self.remote, self.refs = None, {}

    def uploaded(self) -> bool:
        """Whether the current version of the file is already on the server."""
        if self.remote and time.monotonic() - self.remote["at"] > REUSE_FOR:
            self.forget()
        if self.remote and not self.paste:
            self.open()[0].close()  # drops the receipt if the file changed
        return self.remote is not None

    def close(self) -> None:
        if self.paste:
            self.paste.close()
            self.paste = None


# ── what can be attached ─────────────────────────────────────────────────────────────────────


def from_url(url: str) -> Item:
    u = urlsplit(url)
    if u.scheme != "file" or u.netloc not in ("", "localhost"):
        raise AttachError(_("Only files on this computer can be attached"))
    path = unquote(u.path, errors="surrogateescape")
    name = _clean_name(os.path.basename(path.rstrip("/")))
    handle, info = _open(path, name)
    with handle:
        try:
            head = os.pread(handle.fileno(), 4096, 0)
        except OSError:
            raise AttachError(_("{name}: the file could not be read").format(name=name)) from None
    mime = sniff(head)
    kind = "image" if mime else "file"
    _check_size(name, kind, info.st_size)
    return Item(kind, name, info.st_size, path=path, mime=mime, warning=looks_secret(path, head))


def from_paste(data: bytes, directory: Path | None) -> Item:
    mime = sniff(data[:16])
    if not mime:
        raise AttachError(_("The clipboard does not hold a PNG, JPEG, GIF or WebP image"))
    if len(data) > MAX_PASTE:
        raise AttachError(_("The copied image is larger than {limit}. Save it to a file and attach the file").format(limit=_mib(MAX_PASTE)))
    try:
        if directory:
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle = tempfile.TemporaryFile(dir=directory)
        handle.write(data)
        handle.flush()
    except OSError as exc:
        raise AttachError(_("The copied image could not be stored: {reason}").format(reason=exc.strerror)) from None
    return Item("image", f"pasted-image.{_EXTENSION[mime]}", len(data), mime=mime, paste=handle)


def from_text(text: str, secret: bool = False) -> Item:
    text = text.replace("\r\n", "\n").replace("\0", "").strip("\n")
    if not text.strip():
        raise AttachError(_("There is no copied text"))
    if len(text) > MAX_TEXT:
        raise AttachError(_("The copied text has {size} characters, and the limit is {limit}. Save it to a file and attach the file").format(size=len(text), limit=MAX_TEXT))
    return Item("text", _("Copied text"), len(text), text=text, warning=secret or bool(_SECRET_TEXT.search(text.encode("utf-8", "replace"))))


def _open(path: str, name: str) -> tuple[BinaryIO, os.stat_result]:
    """Opens regular files only. ``stat`` comes first: just opening a device can already have an effect."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise AttachError(_("{name}: only regular files can be attached, not folders or devices").format(name=name))
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOCTTY)
    except (OSError, ValueError) as exc:
        # ``from None``: the original text of the error carries the full path.
        broken = isinstance(exc, FileNotFoundError) and os.path.lexists(path)
        reason = _("the link points to a file that does not exist") if broken else {
            FileNotFoundError: _("the file no longer exists"), PermissionError: _("no permission to read it")}.get(type(exc), _("it could not be opened"))
        raise AttachError(f"{name}: {reason}") from None
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):  # swapped between the two calls
        os.close(fd)
        raise AttachError(_("{name}: only regular files can be attached, not folders or devices").format(name=name))
    return open(fd, "rb"), info


def _check_size(name: str, kind: str, size: int) -> None:
    limit = MAX_IMAGE if kind == "image" else MAX_FILE
    if size > limit:
        text = _("{name}: over the limit of {limit} for images") if kind == "image" else _("{name}: over the limit of {limit} for files")
        raise AttachError(text.format(name=name, limit=_mib(limit)))
    if not size:
        raise AttachError(_("{name}: the file is empty").format(name=name))


def sniff(head: bytes) -> str:
    """The image type that Hermes accepts as an image, by content; everything else goes as a file."""
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return next((mime for magic, mime in _MAGIC if head.startswith(magic)), "")


def looks_secret(path: str, head: bytes) -> bool:
    """A help, not a guarantee: it looks at the name, the folder and only the beginning of the file."""
    parts = Path(os.path.realpath(path)).parts
    names = {os.path.basename(path), parts[-1] if parts else ""}
    return (any(_SECRET_NAME.match(n) and not n.endswith(".pub") for n in names) or bool(_SECRET_DIRS & set(parts[:-1]))
            or bool(_SECRET_TEXT.search(head)))


def _clean_name(name: str) -> str:
    """The name comes from whoever created the file: no line breaks and no characters that reverse the reading."""
    name = name.encode("utf-8", "replace").decode()
    return "".join("_" if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c for c in name)[:200] or "file"


def _mib(size: int) -> str:
    return f"{size // (1024 * 1024)} MB"


def wire_name(name: str) -> str:
    """The name that is sent: only the name, never the path. Hermes would replace each accented letter with a dash."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    stem, dot, ext = re.sub(r"[^A-Za-z0-9._ -]+", "-", plain).rpartition(".")
    return (f"{stem or 'file'}{dot}{ext}" if dot else ext) or "file"


def read_all(handle: BinaryIO, size: int, name: str) -> Iterator[bytes]:
    """Exactly ``size`` bytes, in chunks: the size was already announced to the server."""
    offset = 0
    while offset < size:
        want = min(CHUNK, size - offset)
        try:
            chunk = os.pread(handle.fileno(), want, offset)
        except OSError:
            raise AttachError(_("{name}: the file could not be read").format(name=name)) from None
        if len(chunk) < want:
            raise AttachError(_("{name}: the file changed while it was being sent. Try again").format(name=name))
        yield chunk
        offset += want


# ── the message ──────────────────────────────────────────────────────────────────────────────

CONTEXT_HEADER = "Copied text, included as context:"
#: Messages sent by versions up to 0.5.0 carry the header in Portuguese.
_ANY_HEADER = "|".join(map(re.escape, (CONTEXT_HEADER, "Texto copiado, incluído como contexto:")))
#: What Hermes treats as a reference to expand (``agent/context_references.py``).
_REFERENCE = re.compile(r"(?<![\w/])@(?=(?:diff|staged)\b|[A-Za-z][\w-]*:)")


def inert(text: str) -> str:
    """Copied text can come from any page: an "@file:" in it would make Hermes open a file. This replaces the "@" with
    "＠", as Hermes itself does with text that the user did not write."""
    return _REFERENCE.sub("\uff20", text)


def compose(text: str, items: list[Item], refs: list[str]) -> str:
    """The text that the model receives. The user's words come first: the session title is made from them."""
    parts = [text] if text else []
    for item in items:
        if item.kind == "text":
            fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", item.text)), default=0))
            parts.append(f"{CONTEXT_HEADER}\n{fence}\n{inert(item.text)}\n{fence}")
    if refs:
        parts.append("\n".join(refs))
    return "\n\n".join(parts)


_VALUE = r"(?:`[^`\n]+`|\"[^\"\n]+\"|'[^'\n]+'|\S+)"
_FILE_LINE = re.compile(rf"@file:({_VALUE})")
_IMAGE_LINE = re.compile(rf"@image:({_VALUE})|\[Image attached at: ([^\n\]]+)\]")
_PLACEHOLDER = frozenset({"[image]", "[screenshot]"})
#: Added by Hermes to the stored message: the content of the files, which the model has read.
_SERVER_BLOCK = re.compile(r"(?:^|\n)\s*--- (?:Context Warnings|Attached Context) ---(?:\n|$)")
_CONTEXT_BLOCK = re.compile(rf"(?:^|\n\n)(?:{_ANY_HEADER})\n(`{{3,}})\n(?:.*?)\n\1(?=\n\n|$)", re.S)
_STAGED_PREFIX = re.compile(r"^(?:web-[0-9a-f]{16}-|dashboard_\d{8}_\d{6}_[0-9a-f]{8}_)")


def split(content: str) -> tuple[str, list[dict[str, Any]]]:
    """Separates, in a stored message, what the person wrote from the attachments. Server paths are left out."""
    lines, images, blanks = content.rstrip().split("\n"), [], 0
    while lines and (lines[-1] in _PLACEHOLDER or _IMAGE_LINE.fullmatch(lines[-1]) or not lines[-1].strip()):
        line = lines.pop()
        found = _IMAGE_LINE.fullmatch(line)
        if found:
            images.insert(0, {"kind": "image", "name": _shown_name(found[1] or found[2])})
        blanks += line in _PLACEHOLDER
    images += [{"kind": "image", "name": ""}] * (blanks - len(images))
    text = "\n".join(lines)
    server = _SERVER_BLOCK.search(text)
    lines, files = (text[:server.start()] if server else text).strip().split("\n"), []
    for at in (-1, 0):  # this widget puts the references at the end; the web app, at the beginning
        while lines and ((found := _FILE_LINE.fullmatch(lines[at])) or (files and not lines[at].strip())):
            lines.pop(at)
            if found:
                files.insert(0 if at else len(files), {"kind": "file", "name": _shown_name(found[1])})
    text, copies = _CONTEXT_BLOCK.subn("", "\n".join(lines))
    return text.strip(), [{"kind": "text", "name": _("Copied text")}] * copies + files + images


def tidy(text: str) -> str:
    """A title or preview that Hermes made from the beginning of the message, without the server paths."""
    text = re.split(rf"\s*--- (?:Context Warnings|Attached Context) ---|\s*(?:{_ANY_HEADER})", text)[0]
    text = re.sub(r"\s*\[Image attached at:[^\]]*\]?", "", text)
    text = re.sub(r"@(?:file|image):(`[^`]*`?|\"[^\"]*\"?|\S+)",
                  lambda m: _("attachment") if m[1].endswith(("...", "…")) else _shown_name(m[1]) or _("image"), text)
    return re.sub(r"\s*\[(?:image|screenshot)\]", "", text).strip()


def _shown_name(value: str) -> str:
    if len(value) > 1 and value[0] == value[-1] and value[0] in "`\"'":
        value = value[1:-1]
    name = _clean_name(re.split(r"[/\\]", value)[-1])
    return "" if re.match(r"^(upload|clip)_\w+\.\w+$", name) else _STAGED_PREFIX.sub("", name)


# ── the draft ────────────────────────────────────────────────────────────────────────────────


class Draft:
    """The attachments not sent yet and the progress of the sending. There is one, shared by all instances of the
    widget."""

    def __init__(self) -> None:
        self.items: list[Item] = []
        self.token = ""  # sending in progress
        self.progress = 0.0
        #: The end of the last sending. If it failed, ``text`` returns the message to the field and the attachments
        #: stay here.
        self.outcome: dict[str, Any] = {"id": "", "error": "", "text": ""}

    @property
    def sending(self) -> bool:
        return bool(self.token)

    def view(self) -> dict[str, Any]:
        return {"items": [i.view() for i in self.items], "sending": self.sending, "progress": round(self.progress, 2),
                "outcome": dict(self.outcome), "limits": {"items": MAX_ITEMS, "paste": MAX_PASTE, "text": MAX_TEXT}}

    def add(self, item: Item) -> None:
        if len(self.items) >= MAX_ITEMS:
            item.close()
            raise AttachError(_("The limit is {limit} attachments per message").format(limit=MAX_ITEMS))
        self.items.append(item)

    def remove(self, item_id: str) -> None:
        for item in [i for i in self.items if i.id == item_id]:
            item.close()
            self.items.remove(item)

    def begin(self) -> str:
        self.token, self.progress = uuid.uuid4().hex, 0.0
        return self.token

    def finish(self, text: str = "", error: str = "") -> None:
        self.outcome = {"id": self.token or uuid.uuid4().hex, "error": error, "text": text if error else ""}
        self.token, self.progress = "", 0.0

    def take(self, items: list[Item]) -> None:
        self.items = [i for i in self.items if i not in items]

    def give_back(self, items: list[Item]) -> None:
        self.items = [*items, *self.items]
        self.forget_uploads()

    def forget_uploads(self) -> None:
        for item in self.items:
            item.forget()
