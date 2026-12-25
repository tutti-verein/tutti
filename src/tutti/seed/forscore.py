# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the comparison with forScore (#391): a backup taken over once.

The concert bands of Beispielstadt and, in English (#576), Exampleton compare an invented
forScore backup of one musician with their stock: the march and the polka get difficulty and
keywords, the polka keeps its tempo in Tutti
(forScore says otherwise, the default is to keep), a piece that is not in the stock stays out,
and the setlist "Sommerfest aus forScore" becomes a draft with a hint line for it. The library of
another ensemble in the same backup is left out. The comparison pages themselves keep nothing, so
the demo shows what they leave behind.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from tutti.forscore import encode_key
from tutti.models import Group
from tutti.modules.noten.forscore_sync.service import Selection, analyze, apply_sync
from tutti.modules.noten.forscore_sync.source import read_source
from tutti.musical_keys import MusicalKey
from tutti.seed.language import english
from tutti.seed.samples import forscore_backup

LIBRARY = "Stadtkapelle Beispielstadt"
OTHER_LIBRARY = "Jugendorchester Beispieldorf"
SETLIST = "Sommerfest aus forScore"
# A piece of the setlist that is not in the stock of the group
NOT_IN_STOCK = "Ländler vom Probenwochenende"
# Upload limit of the demo, far above the size of the backup
MAX_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class BackupTexts:
    """The texts of the demo backup, which are data of the musician and so in the group's language.

    :param library: Library of the group's ensemble.
    :param other_library: Library of another ensemble in the same backup.
    :param setlist: Name of the setlist that becomes a draft.
    :param not_in_stock: Title of the piece that is not in the stock.
    :param march: Title of the march, as in the stock.
    :param polka: Title of the polka, as in the stock.
    :param composers: Composer fields of the march, the polka and the piece outside the stock.
    :param trumpet: Label and part name of the trumpet.
    :param horn: Label and part name of the horn.
    :param keywords: Keywords of the march and the polka.
    :param opening: Separator line of the setlist.
    :param youth: Title of the piece in the other library.
    :param youth_setlist: Name of the setlist of the other library.
    :param file_name: Name of the backup file.
    """

    library: str
    other_library: str
    setlist: str
    not_in_stock: str
    march: str
    polka: str
    composers: tuple[str, str]
    trumpet: str
    horn: str
    keywords: tuple[str, str]
    opening: str
    youth: str
    youth_setlist: str
    file_name: str


TEXTS = BackupTexts(
    LIBRARY,
    OTHER_LIBRARY,
    SETLIST,
    NOT_IN_STOCK,
    "Marsch der Probenmuffel",
    "Polka vom Notenständer",
    ("Anna Beispiel", "Bert Muster arr. Clara Probe"),
    "Trompete",
    "Horn",
    ("Marsch, Sommerfest", "Polka"),
    "Eröffnung",
    "Jugendmarsch",
    "Jugendkonzert",
    "Notenwart.4sb",
)
TEXTS_EN = BackupTexts(
    "Exampleton Community Band",
    "Exampledale Youth Orchestra",
    "Summer Festival from forScore",
    "Country Dance from the Rehearsal Weekend",
    "March of the Rehearsal Rascals",
    "Polka from the Music Stand",
    ("Anna Example", "Bert Sample arr. Clara Rehearsal"),
    "Trumpet",
    "Horn",
    ("March, summer festival", "Polka"),
    "Opening",
    "Youth March",
    "Youth Concert",
    "Librarian.4sb",
)


def demo_backup(texts: BackupTexts = TEXTS) -> bytes:
    """Builds the forScore backup of the demo.

    :param texts: The texts of the group's language.
    :return: The ``.4sb`` file.
    """
    t = texts
    files = {
        f"{t.march} {t.trumpet} 1.pdf": {
            "title": f"{t.march} {t.trumpet} 1",
            "composer": t.composers[0],
            "labels": t.trumpet,
            "libraries": t.library,
            "difficulty": 2,
            "keywords": t.keywords[0],
            "bpm": 116,
        },
        f"{t.march} {t.horn} 2.pdf": {
            "title": f"{t.march} {t.horn} 2",
            "composer": t.composers[0],
            "labels": t.horn,
            "libraries": t.library,
            "difficulty": 2,
        },
        f"{t.polka} {t.trumpet} 1.pdf": {
            "title": f"{t.polka} {t.trumpet} 1",
            "composer": t.composers[1],
            "labels": t.trumpet,
            "libraries": t.library,
            "difficulty": 1,
            "keywords": t.keywords[1],
            "bpm": 120,
            "key": encode_key(MusicalKey.from_code("Bb")),
        },
        f"{t.not_in_stock}.pdf": {
            "title": f"{t.not_in_stock} {t.trumpet} 1",
            "labels": t.trumpet,
            "libraries": t.library,
            "bpm": 100,
        },
        "Jugend.pdf": {"title": t.youth, "libraries": t.other_library, "bpm": 120},
    }
    lines = [
        {"Title": t.opening, "FilePath": "", "Identifier": "demo-0", "Placeholder": 1},
        {
            "Title": f"{t.march} {t.trumpet} 1",
            "FilePath": f"{t.march} {t.trumpet} 1.pdf",
            "Identifier": "demo-1",
        },
        {
            "Title": f"{t.polka} {t.trumpet} 1",
            "FilePath": f"{t.polka} {t.trumpet} 1.pdf",
            "Identifier": "demo-2",
        },
        {
            "Title": f"{t.not_in_stock} {t.trumpet} 1",
            "FilePath": f"{t.not_in_stock}.pdf",
            "Identifier": "demo-3",
        },
    ]
    other = [{"Title": t.youth, "FilePath": "Jugend.pdf", "Identifier": "demo-4"}]
    return forscore_backup(
        files, {t.setlist: (t.library, lines), t.youth_setlist: (t.other_library, other)}
    )


def seed_forscore_sync(db: Session, group: Group) -> None:
    """Compares the demo backup with the stock of the group and takes it over.

    :param db: Database session, the caller commits.
    :param group: The demo group with the score sets of ``PIECES`` (``ENGLISH_PIECES``).
    """
    texts = TEXTS_EN if english(group) else TEXTS
    source = read_source(texts.file_name, demo_backup(texts), MAX_BYTES)
    report = analyze(db, group, source, Selection(texts.library, (0,)), for_writing=True)
    apply_sync(db, group, report)
