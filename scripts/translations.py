#!/usr/bin/env python3
"""Texts of the widget and of the service, without depending on the gettext tools.

    scripts/translations.py update [LANG]       collects the texts again into po/*.po (LANG starts a new language)
    scripts/translations.py check               fails if a text is missing, unused, untranslated or inconsistent
    scripts/translations.py build PLASMOID LIB  compiles the catalogues into the two folders to be installed

The texts are written in English in the code: ``i18n``/``i18np`` in QML, ``_`` in Python. Both parts share one
catalogue per language, and each one gets a compiled copy under the name that it looks for.
"""

import ast
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PO = ROOT / "po"
WIDGET_DOMAIN, SERVICE_DOMAIN = "plasma_applet_io.github.jarodsim.hermescompanion", "hermes-companion"
PLURAL = {"pt_BR": "nplurals=2; plural=(n > 1);"}

Key = tuple[str, str]  # text and plural ("" when there is none)
_STRING = r'"((?:[^"\\]|\\.)*)"'
_CALL = re.compile(rf"\b(i18np?)\(\s*(?:{_STRING}(?:\s*,\s*{_STRING})?)?")
_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}
_FIELDS = re.compile(r"%\d|\{\w+\}")


def unescape(text: str) -> str:
    return re.sub(r"\\(.)", lambda m: _ESCAPES[m[1]], text)


def escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")


def collect() -> dict[Key, list[str]]:
    """Every text, with the files that use it."""
    found: dict[Key, list[str]] = {}

    def add(key: Key, path: Path) -> None:
        where = found.setdefault(key, [])
        name = str(path.relative_to(ROOT))
        if name not in where:
            where.append(name)

    for path in sorted((ROOT / "plasmoid").rglob("*.qml")):
        for call in _CALL.finditer(path.read_text()):
            if call[2] is None or call[1] == "i18np" and call[3] is None:
                sys.exit(f"{path}: {call[0]}… is not a literal text")
            add((unescape(call[2]), unescape(call[3]) if call[1] == "i18np" else ""), path)
    for path in sorted((ROOT / "daemon").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_":
                if not isinstance(node.args[0], ast.Constant):
                    sys.exit(f"{path}:{node.lineno}: the argument of _ is not a literal text")
                add((node.args[0].value, ""), path)
    return found


def read(path: Path) -> dict[Key, list[str]]:
    """The translations in a .po file. The header is the entry with an empty text."""
    entries: dict[Key, list[str]] = {}
    for block in re.split(r"\n\s*\n", path.read_text()):
        fields: dict[str, str] = {}
        name = ""
        for line in block.splitlines():
            if m := re.match(rf"(msgid|msgid_plural|msgstr(?:\[\d\])?)\s+{_STRING}$", line):
                name = m[1]
                fields[name] = unescape(m[2])
            elif (m := re.match(rf"{_STRING}$", line)) and name:
                fields[name] += unescape(m[1])
            elif line and not line.startswith("#"):
                sys.exit(f"{path}: cannot read {line!r}")
        if "msgid" in fields:
            entries[fields["msgid"], fields.get("msgid_plural", "")] = [v for k, v in fields.items() if k.startswith("msgstr")]
    return entries


def write(path: Path, texts: dict[Key, list[str]], known: dict[Key, list[str]]) -> None:
    lang = path.stem
    header = known.get(("", ""), [f"Language: {lang}\nMIME-Version: 1.0\nContent-Type: text/plain; charset=UTF-8\n"
                                  "Content-Transfer-Encoding: 8bit\n"
                                  f"Plural-Forms: {PLURAL.get(lang, 'nplurals=2; plural=(n != 1);')}\n"])[0]
    out = ["# Hermes Companion. Update with: scripts/translations.py update", 'msgid ""', 'msgstr ""',
           *(f'"{escape(line)}"' for line in header.splitlines(keepends=True))]
    for key, files in texts.items():
        text, plural = key
        translated = known.get(key) or [""] * (2 if plural else 1)
        out += ["", *(f"#: {name}" for name in files), f'msgid "{escape(text)}"']
        if plural:
            out += [f'msgid_plural "{escape(plural)}"', *(f'msgstr[{n}] "{escape(t)}"' for n, t in enumerate(translated))]
        else:
            out.append(f'msgstr "{escape(translated[0])}"')
    path.write_text("\n".join(out) + "\n")


def problems() -> list[str]:
    texts, found = collect(), []
    for path in sorted(PO.glob("*.po")):
        known = read(path)
        found += [f"{path.name}: missing: {k[0]}" for k in texts if k not in known]
        found += [f"{path.name}: no longer used: {k[0]}" for k in known if k[0] and k not in texts]
        for (text, plural), translated in known.items():
            if not text:
                continue
            if not all(translated):
                found.append(f"{path.name}: not translated: {text}")
            # The singular may leave the number out; every other form must keep the same fields.
            elif any(set(_FIELDS.findall(t)) != set(_FIELDS.findall(plural or text)) for t in translated[1 if plural else 0:]):
                found.append(f"{path.name}: different fields: {text}")
    return found


def compiled(entries: dict[Key, list[str]]) -> bytes:
    """The binary format of ``msgfmt``: two tables of (length, offset), sorted by text, and then the texts."""
    pairs = sorted(("\0".join(filter(None, key)).encode(), "\0".join(translated).encode())
                   for key, translated in entries.items() if all(translated))
    start = 28 + 16 * len(pairs)
    tables, data = [], b""
    for column in (0, 1):
        for pair in pairs:
            tables.append(struct.pack("<II", len(pair[column]), start + len(data)))
            data += pair[column] + b"\0"
    return struct.pack("<7I", 0x950412DE, 0, len(pairs), 28, 28 + 8 * len(pairs), 0, start) + b"".join(tables) + data


def build(plasmoid: Path, lib: Path) -> None:
    for path in sorted(PO.glob("*.po")):
        data = compiled(read(path))
        for folder, domain in ((plasmoid / "contents/locale", WIDGET_DOMAIN), (lib / "locale", SERVICE_DOMAIN)):
            target = folder / path.stem / "LC_MESSAGES" / f"{domain}.mo"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


def main(args: list[str]) -> None:
    match args:
        case ["update", *lang] if len(lang) < 2:
            texts = collect()
            for path in {*PO.glob("*.po"), *(PO / f"{code}.po" for code in lang)}:
                write(path, texts, read(path) if path.exists() else {})
        case ["check"]:
            if found := problems():
                sys.exit("\n".join(found))
        case ["build", plasmoid, lib]:
            build(Path(plasmoid), Path(lib))
        case _:
            sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
