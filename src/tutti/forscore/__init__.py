# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading and writing the files of forScore, the sheet music app for iPad (#384, #389).

forScore exports a setlist as ``.4ss`` (optionally with the PDFs) and a whole library as backup
``.4sb`` (metadata and annotations, without PDFs). Neither format is documented; what is known
comes from real exports and is written down in ``reader.py``. This package reads both into plain
data classes (``metadata.py``) and writes setlist exports from them (``writer.py``); the import
assistant (#390), the comparison with the stock (#391) and the export of Meine Mappe (#392) build
on it. It touches no database and never stores what
it reads.

``archive.py`` decodes and encodes the Apple ``NSKeyedArchiver`` property lists inside, with the
standard library only, so a file can never make the server run foreign code.
"""

from tutti.forscore.archive import ForscoreFileError
from tutti.forscore.metadata import (
    PART_ABBREVIATIONS,
    Backup,
    ExportedFile,
    ScoreMetadata,
    Setlist,
    SetlistExport,
    SetlistItem,
    decode_key,
    encode_key,
    join_composer,
    name_list,
    split_composer,
    split_part,
)
from tutti.forscore.reader import read_backup, read_setlist_export
from tutti.forscore.writer import MAX_PDF_BYTES, write_setlist_export

__all__ = [
    "MAX_PDF_BYTES",
    "PART_ABBREVIATIONS",
    "Backup",
    "ExportedFile",
    "ForscoreFileError",
    "ScoreMetadata",
    "Setlist",
    "SetlistExport",
    "SetlistItem",
    "decode_key",
    "encode_key",
    "join_composer",
    "name_list",
    "read_backup",
    "read_setlist_export",
    "split_composer",
    "split_part",
    "write_setlist_export",
]
