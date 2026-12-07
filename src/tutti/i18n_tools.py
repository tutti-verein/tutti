# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools for translators: find marked texts and the English ones still missing (#559).

Not used while the app runs. ``tests/test_i18n.py`` calls ``missing`` and ``unused`` to keep
``locale/en/*.po`` complete, and ``python -m tutti.i18n_tools`` prints what is missing as ready
``.po`` entries to paste into the file of the area (see "Übersetzen" in docs/entwicklung.md).

Extraction reads Python files (``_``, ``_l``, ``N_``, ``gettext``, ``ngettext``, ``pgettext``,
``lazy_gettext``, ``lazy_pgettext``) and Jinja templates (``_``, ``gettext``, ``ngettext``,
``pgettext``, ``{% trans %}``).
"""

import argparse
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from babel.messages.extract import DEFAULT_KEYWORDS, extract_from_dir

from tutti.i18n import read_catalogs

PACKAGE_DIR = Path(__file__).parent
KEYWORDS = {
    **DEFAULT_KEYWORDS,
    "_l": None,
    "lazy_gettext": None,
    "lazy_pgettext": ((1, "c"), 2),
}
METHOD_MAP = [
    ("**/templates/**.html", "jinja2"),
    ("**/templates/**.txt", "jinja2"),
    ("**.py", "python"),
]
OPTIONS_MAP = {
    "**/templates/**.html": {"extensions": "jinja2.ext.i18n"},
    "**/templates/**.txt": {"extensions": "jinja2.ext.i18n"},
}


@dataclass(frozen=True)
class Marked:
    """A text marked for translation and where it was found.

    :ivar msgid: German text (singular).
    :ivar plural: German plural, empty for texts without one.
    :ivar context: pgettext context, empty without one.
    :ivar location: ``path:line`` of the first place.
    """

    msgid: str
    plural: str
    context: str
    location: str

    @property
    def key(self) -> str | tuple[str, str]:
        """Key under which Babel's catalog stores the text.

        :return: The id, or (id, context) with a context.
        """
        return (self.msgid, self.context) if self.context else self.msgid


def extract(directory: Path = PACKAGE_DIR) -> dict[object, Marked]:
    """Collects every marked text below the package.

    :param directory: Folder to search, the ``tutti`` package by default.
    :return: Texts by catalog key, each with its first place.
    """
    found: dict[object, Marked] = {}
    for filename, lineno, message, _comments, context in extract_from_dir(
        directory, METHOD_MAP, OPTIONS_MAP, keywords=KEYWORDS, strip_comment_tags=True
    ):
        if isinstance(message, tuple):
            msgid, plural = message[0], message[1] if len(message) > 1 else ""
        else:
            msgid, plural = message, ""
        if not msgid:
            continue
        marked = Marked(msgid, plural or "", context or "", f"{filename}:{lineno}")
        found.setdefault(marked.key, marked)
    return found


def missing(directory: Path = PACKAGE_DIR, language: str = "en") -> list[Marked]:
    """Lists the marked texts that the language has no translation for.

    :param directory: Folder to search.
    :param language: Language of the catalogs.
    :return: Missing texts in the order of their places.
    """
    catalog = read_catalogs(language)
    return sorted(
        (
            marked
            for key, marked in extract(directory).items()
            if catalog.get(*as_args(key)) is None
        ),
        key=lambda marked: marked.location,
    )


def unused(directory: Path = PACKAGE_DIR, language: str = "en") -> list[str]:
    """Lists translations whose German text no longer appears in code or templates.

    :param directory: Folder to search.
    :param language: Language of the catalogs.
    :return: The orphaned German texts.
    """
    marked = extract(directory)
    return sorted(
        message.id if isinstance(message.id, str) else message.id[0]
        for message in read_catalogs(language)
        if message.id and key_of(message.id, message.context) not in marked
    )


def as_args(key: object) -> tuple[object, ...]:
    """Turns a catalog key into the arguments of ``Catalog.get``.

    :param key: Id or (id, context).
    :return: Arguments for ``Catalog.get``.
    """
    return key if isinstance(key, tuple) else (key,)


def key_of(msgid: object, context: str | None) -> object:
    """Builds the key ``extract`` uses for a catalog entry.

    :param msgid: Id of the entry; a tuple for plurals.
    :param context: Its context, if any.
    :return: Key comparable with those of ``extract``.
    """
    singular = msgid[0] if isinstance(msgid, tuple) else msgid
    return (singular, context) if context else singular


def po_quote(text: str) -> str:
    """Quotes a text for a ``.po`` file.

    :param text: Raw text.
    :return: Quoted text with escaped backslashes, quotes and line breaks.
    """
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def as_po(entries: Iterable[Marked]) -> str:
    """Writes missing texts as empty ``.po`` entries.

    :param entries: Texts to write.
    :return: ``.po`` text with an empty ``msgstr`` for each.
    """
    blocks = []
    for entry in entries:
        lines = [f"#: {entry.location}"]
        if entry.context:
            lines.append(f"msgctxt {po_quote(entry.context)}")
        lines.append(f"msgid {po_quote(entry.msgid)}")
        if entry.plural:
            lines += [f"msgid_plural {po_quote(entry.plural)}", 'msgstr[0] ""', 'msgstr[1] ""']
        else:
            lines.append('msgstr ""')
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def main(argv: list[str] | None = None) -> int:
    """Prints the missing English texts as ``.po`` entries, or the unused ones.

    :param argv: Arguments without the program name; ``None`` reads ``sys.argv``.
    :return: 0 when nothing is missing or unused, 1 otherwise.
    """
    parser = argparse.ArgumentParser(prog="python -m tutti.i18n_tools")
    parser.add_argument(
        "--path",
        type=Path,
        default=PACKAGE_DIR,
        help="nur Texte unter diesem Pfad (im Paket tutti)",
    )
    parser.add_argument("--unused", action="store_true", help="verwaiste Übersetzungen zeigen")
    arguments = parser.parse_args(argv)
    if arguments.unused:
        orphans = unused()
        print("\n".join(orphans))
        return 1 if orphans else 0
    # Extraction always runs on the whole package: its patterns need the ``templates/`` folder in
    # the relative path, so a run below a templates folder would find no template at all
    below = arguments.path.resolve().relative_to(PACKAGE_DIR.resolve()).as_posix()
    entries = [
        entry
        for entry in missing()
        if below == "."
        or entry.location.split(":")[0].startswith(below + "/")
        or entry.location.split(":")[0] == below
    ]
    sys.stdout.write(as_po(entries))
    return 1 if entries else 0


if __name__ == "__main__":
    sys.exit(main())
