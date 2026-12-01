# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the comparison with forScore (#391): a backup taken over once.

The concert band of Beispielstadt compares an invented forScore backup of one musician with its
stock: the march and the polka get difficulty and keywords, the polka keeps its tempo in Tutti
(forScore says otherwise, the default is to keep), a piece that is not in the stock stays out,
and the setlist "Sommerfest aus forScore" becomes a draft with a hint line for it. The library of
another ensemble in the same backup is left out. The comparison pages themselves keep nothing, so
the demo shows what they leave behind.
"""

from sqlalchemy.orm import Session

from tutti.forscore import encode_key
from tutti.models import Group
from tutti.modules.noten.forscore_sync.service import Selection, analyze, apply_sync
from tutti.modules.noten.forscore_sync.source import read_source
from tutti.musical_keys import MusicalKey
from tutti.seed.samples import forscore_backup

LIBRARY = "Stadtkapelle Beispielstadt"
OTHER_LIBRARY = "Jugendorchester Beispieldorf"
SETLIST = "Sommerfest aus forScore"
# A piece of the setlist that is not in the stock of the group
NOT_IN_STOCK = "Ländler vom Probenwochenende"
# Upload limit of the demo, far above the size of the backup
MAX_BYTES = 10 * 1024 * 1024


def demo_backup() -> bytes:
    """Builds the forScore backup of the demo.

    :return: The ``.4sb`` file.
    """
    files = {
        "Probenmuffel Trompete 1.pdf": {
            "title": "Marsch der Probenmuffel Trompete 1",
            "composer": "Anna Beispiel",
            "labels": "Trompete",
            "libraries": LIBRARY,
            "difficulty": 2,
            "keywords": "Marsch, Sommerfest",
            "bpm": 116,
        },
        "Probenmuffel Horn 2.pdf": {
            "title": "Marsch der Probenmuffel Horn 2",
            "composer": "Anna Beispiel",
            "labels": "Horn",
            "libraries": LIBRARY,
            "difficulty": 2,
        },
        "Polka Trompete 1.pdf": {
            "title": "Polka vom Notenständer Trompete 1",
            "composer": "Bert Muster arr. Clara Probe",
            "labels": "Trompete",
            "libraries": LIBRARY,
            "difficulty": 1,
            "keywords": "Polka",
            "bpm": 120,
            "key": encode_key(MusicalKey.from_code("Bb")),
        },
        "Ländler.pdf": {
            "title": f"{NOT_IN_STOCK} Trompete 1",
            "labels": "Trompete",
            "libraries": LIBRARY,
            "bpm": 100,
        },
        "Jugend.pdf": {"title": "Jugendmarsch", "libraries": OTHER_LIBRARY, "bpm": 120},
    }
    lines = [
        {"Title": "Eröffnung", "FilePath": "", "Identifier": "demo-0", "Placeholder": 1},
        {
            "Title": "Marsch der Probenmuffel Trompete 1",
            "FilePath": "Probenmuffel Trompete 1.pdf",
            "Identifier": "demo-1",
        },
        {
            "Title": "Polka vom Notenständer Trompete 1",
            "FilePath": "Polka Trompete 1.pdf",
            "Identifier": "demo-2",
        },
        {"Title": f"{NOT_IN_STOCK} Trompete 1", "FilePath": "Ländler.pdf", "Identifier": "demo-3"},
    ]
    other = [{"Title": "Jugendmarsch", "FilePath": "Jugend.pdf", "Identifier": "demo-4"}]
    return forscore_backup(
        files, {SETLIST: (LIBRARY, lines), "Jugendkonzert": (OTHER_LIBRARY, other)}
    )


def seed_forscore_sync(db: Session, group: Group) -> None:
    """Compares the demo backup with the stock of the group and takes it over.

    :param db: Database session, the caller commits.
    :param group: The demo group with the score sets of ``PIECES``.
    """
    source = read_source("Notenwart.4sb", demo_backup(), MAX_BYTES)
    report = analyze(db, group, source, Selection(LIBRARY, (0,)))
    apply_sync(db, group, report)
