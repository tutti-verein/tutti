# SPDX-License-Identifier: AGPL-3.0-or-later
"""Takes the photos of many members from one ZIP file (#722).

Every picture is named after the member number, e.g. ``0012.jpg``; folders do not matter. The
archive is only read, never unpacked: each entry is limited before it is read, so a crafted file
cannot fill the memory.
"""

import io
import lzma
import zipfile
import zlib
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.config import Settings
from tutti.groups.account_lock import stay_in_account
from tutti.i18n import _
from tutti.models import RegisterPerson
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.photos import set_photo
from tutti.modules.mitglieder.register_import.reading import RefusedImportError
from tutti.quotas.usage import QuotaExceededError
from tutti.storage import RejectedUploadError

MAX_PHOTOS = 1000
# Straight from a camera or phone; stored is only the small picture made from it
MAX_PHOTO_BYTES = 15 * 1024 * 1024
_ENDINGS = ("jpg", "jpeg", "png", "webp")
# Start of every entry in the list of contents of a ZIP file
_ENTRY_MARK = b"PK\x01\x02"
# Damaged entries, unknown compression or a password
_BROKEN = (
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    RuntimeError,
    NotImplementedError,
    OSError,
    EOFError,
)


@dataclass
class PhotoOutcome:
    """What became of the pictures.

    :ivar stored: Number of photos stored.
    :ivar kept: Number of people who had a photo already and keep it.
    :ivar problems: File and reason of what was left out.
    """

    stored: int = 0
    kept: int = 0
    problems: list[tuple[str, str]] = field(default_factory=list)


def import_photos(
    db: Session, settings: Settings, ctx: GroupContext, content: bytes, *, replace: bool
) -> PhotoOutcome:
    """Stores the pictures of a ZIP file with the people whose number they are named after.

    The people who get one are locked before the first is changed, all in one go and by id. The
    first change takes the change number of the account, and whoever changes another one of them
    meanwhile waits for that (#1213).

    :param db: Database session; flushed, not committed.
    :param settings: Settings naming the file store and the quotas.
    :param ctx: Group context of the request.
    :param content: The ZIP file.
    :param replace: Whether people who have a photo get the new one.
    :return: What was stored and what not.
    :raises RefusedImportError: For a file that is no ZIP or holds too many entries.
    """
    if content.count(_ENTRY_MARK) > 4 * MAX_PHOTOS:
        # Counted before reading: the list of millions of empty entries would fill the memory
        raise RefusedImportError(
            _("Höchstens {max} Fotos auf einmal.").format(max=MAX_PHOTOS), "file"
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except (zipfile.BadZipFile, ValueError, OSError) as error:
        raise RefusedImportError(_("Das ist keine lesbare ZIP-Datei."), "file") from error
    # macOS adds hidden twins of every file
    entries = [
        entry
        for entry in archive.infolist()
        if not entry.is_dir() and "__MACOSX" not in entry.filename
    ]
    if len(entries) > MAX_PHOTOS:
        raise RefusedImportError(
            _("Höchstens {max} Fotos auf einmal.").format(max=MAX_PHOTOS), "file"
        )
    names = [entry.filename.replace("\\", "/").rsplit("/", 1)[-1] for entry in entries]
    account_id = account_scope(ctx)
    stay_in_account(db, account_id)
    people = {
        person.member_number: person
        for person in db.scalars(
            select(RegisterPerson)
            .where(
                RegisterPerson.account_id == account_id,
                RegisterPerson.member_number.in_({n.rpartition(".")[0].strip() for n in names}),
                RegisterPerson.erased_on.is_(None),
            )
            .order_by(RegisterPerson.id)
            .with_for_update(key_share=True)
        )
    }
    outcome = PhotoOutcome()
    for entry, name in zip(entries, names, strict=True):
        number, _dot, ending = name.rpartition(".")
        if name.startswith("."):
            continue
        shown = name[:100]
        person = people.get(number.strip())
        if ending.lower() not in _ENDINGS:
            outcome.problems.append((shown, _("Kein Bild (JPEG, PNG oder WebP).")))
        elif person is None:
            outcome.problems.append((shown, _("Es gibt keine Person mit dieser Mitgliedsnummer.")))
        elif person.photo_key and not replace:
            outcome.kept += 1
        else:
            try:
                with archive.open(entry) as stream:
                    picture = stream.read(MAX_PHOTO_BYTES + 1)
                set_photo(
                    db, settings, ctx, person, picture, by_member=False, max_bytes=MAX_PHOTO_BYTES
                )
                outcome.stored += 1
            except QuotaExceededError as error:
                outcome.problems.append((shown, str(error)))
                break
            except RejectedUploadError as error:
                outcome.problems.append((shown, str(error)))
            except _BROKEN:
                outcome.problems.append((shown, _("Die Datei lässt sich nicht lesen.")))
    db.flush()
    return outcome
