# SPDX-License-Identifier: AGPL-3.0-or-later
"""Puts together the printed slip of a loan (#340): who got what on which day, for the recipient.

A slip covers one handover: the open loans of the same kind that went to the same recipient on
the same day in the same group, issued by the same person. That puts the parts of a set
(``LoanKind.companions``) and everything issued in one go by scan (#219) on one sheet, without
storing a batch. The slip is drawn anew on every request (``slip_render.render_slip``) and
never stored.

The recipient keeps the slip, nobody signs it and no scan is stored. Its QR code opens the page
that takes the whole handover back (``RETURN_PATH``), so whoever takes the objects back lands on
the right page; that page checks the rights like every other, the code itself grants nothing.

The recipient's name is on the slip, so only those who may lend the kind get it, the same rule
as for the names in the list "Ausgeliehen".
"""

import io
import logging
import uuid
from dataclasses import dataclass
from datetime import date

from PIL import Image, UnidentifiedImageError
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.filestore import FileStore
from tutti.loans.service import loan_in_group
from tutti.models import Group, Loan, User

logger = logging.getLogger(__name__)

# Most lines on one slip; a handover is a few items, this only bounds a misuse
MAX_LINES = 500
# Page that takes a handover back, below the group; the QR code of the slip leads there
RETURN_PATH = "/loans/{loan_id}/handover"
# Logos are drawn at most this many pixels on the long edge, enough for 25 mm at 300 dpi
LOGO_EDGE = 600
# Formats of a logo that end up on the slip; SVG is uploaded unchecked and is not rendered here
LOGO_FORMATS = ("png", "jpg", "webp")
# Pillow parsers allowed to read a logo, matching the formats above
LOGO_PARSERS = ("PNG", "JPEG", "WEBP")
# Most pixels of a logo before it is left out, an upload of 2 MB can still unpack to far more
LOGO_MAX_PIXELS = 25_000_000


class SlipError(ValueError):
    """The slip cannot be made, with a German message (a loan taken back already)."""


@dataclass(frozen=True)
class SlipLine:
    """One object on the slip.

    :param label: How the kind shows it (``A-12 Böhmischer Traum``), a placeholder once deleted.
    :param condition: State at issue as entered, empty without one.
    :param due_on: Planned return of this object.
    """

    label: str
    condition: str
    due_on: date | None


@dataclass(frozen=True)
class Slip:
    """Everything printed on a slip.

    :param title: Heading, from ``LoanKind.slip_title``.
    :param group_name: Name of the lending group.
    :param logo: Logo of the group as PNG, ``None`` without one or for an SVG logo.
    :param recipient: Name of the recipient.
    :param contact: How to reach a recipient without account, empty when none was entered.
    :param issued_on: Day of the handover.
    :param issued_by: Name of who issued it, empty when unknown (an import, a deleted user).
    :param lines: The objects, the loan asked for first.
    :param notes: Notes of the loans, each once.
    :param created_on: Day the slip is drawn.
    :param return_url: Address of the page that takes the handover back, for the QR code.
    :param more: Loans of the handover beyond ``MAX_LINES``, named in one line at the end.
    """

    title: str
    group_name: str
    logo: bytes | None
    recipient: str
    contact: str
    issued_on: date
    issued_by: str
    lines: tuple[SlipLine, ...]
    notes: tuple[str, ...]
    created_on: date
    return_url: str
    more: int = 0

    @property
    def due_on(self) -> date | None:
        """Returns the planned return when it is the same for every object.

        :return: The common day, ``None`` when none was agreed or the days differ.
        """
        days = {line.due_on for line in self.lines}
        return days.pop() if len(days) == 1 else None

    @property
    def mixed_due(self) -> bool:
        """Tells whether the objects come back on different days.

        :return: ``True`` when the list has to show the day per object.
        """
        return len({line.due_on for line in self.lines}) > 1


def _handover_query(ctx: GroupContext, loan: Loan) -> Select[tuple[Loan]]:
    """Selects the open loans of the handover a loan belongs to, the loan itself included.

    One handover is one kind, one recipient (same name and contact, for a member the same
    membership), one day and one person who issued it.

    :param ctx: Group context of the lending group; loans of other groups are never found.
    :param loan: A loan of the group, open or taken back.
    :return: The query, without order.
    """
    return select(Loan).where(
        Loan.group_id == ctx.group.id,
        Loan.kind == loan.kind,
        Loan.returned_on.is_(None),
        Loan.issued_on == loan.issued_on,
        Loan.recipient_kind == loan.recipient_kind,
        Loan.recipient_name == loan.recipient_name,
        Loan.recipient_contact.is_not_distinct_from(loan.recipient_contact),
        Loan.recipient_membership_id.is_not_distinct_from(loan.recipient_membership_id),
        Loan.issued_by_id.is_not_distinct_from(loan.issued_by_id),
    )


def handover_loans(db: Session, ctx: GroupContext, loan: Loan) -> tuple[list[Loan], int]:
    """Lists the open loans that went out together with a loan.

    :param db: Database session.
    :param ctx: Group context of the lending group; loans of other groups are never found.
    :param loan: An open loan of the group.
    :return: The loan first, then the others in the order they were made, at most
        ``MAX_LINES``; and how many more there are beyond that.
    """
    query = _handover_query(ctx, loan).where(Loan.id != loan.id)
    others = list(db.scalars(query.order_by(Loan.created_at, Loan.id).limit(MAX_LINES - 1)))
    more = 0
    if len(others) == MAX_LINES - 1:
        total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
        more = total - len(others)
    return [loan, *others], more


def open_handover(db: Session, ctx: GroupContext, loan: Loan) -> list[Loan]:
    """Lists what of a handover is still out, for the page the QR code of the slip opens.

    :param db: Database session.
    :param ctx: Group context of the lending group.
    :param loan: The loan the slip was printed for; it may be taken back already.
    :return: The open loans in the order they were made, at most ``MAX_LINES``.
    """
    query = _handover_query(ctx, loan).order_by(Loan.created_at, Loan.id).limit(MAX_LINES)
    return list(db.scalars(query))


def return_url(base_url: str, ctx: GroupContext, loan: Loan) -> str:
    """Builds the address the QR code of a slip carries.

    :param base_url: ``BASE_URL`` of the instance.
    :param ctx: Group context of the lending group.
    :param loan: The loan the slip is printed for.
    :return: Absolute address of the page that takes the handover back.
    """
    path = RETURN_PATH.format(loan_id=loan.id)
    return f"{base_url.rstrip('/')}/g/{ctx.group.slug}{path}"


def logo_png(store: FileStore, group: Group) -> bytes | None:
    """Reads the logo of a group and converts it to a small PNG for the slip.

    :param store: Storage of the instance.
    :param group: The group.
    :return: The PNG, ``None`` without logo, for an SVG logo or when the file cannot be read or
        has too many pixels; a slip without logo is still a valid slip.
    """
    if group.logo_path is None or group.logo_path.rsplit(".", 1)[-1] not in LOGO_FORMATS:
        return None
    # Imported here, groups.routes pulls in the web layer
    from tutti.groups.routes import group_asset_key

    try:
        # Only the parsers of the allowed formats read the file, the size is checked before the
        # pixels are decoded: the upload only checks the first bytes
        with (
            store.local_path(group_asset_key(group, group.logo_path)) as path,
            Image.open(path, formats=LOGO_PARSERS) as opened,
        ):
            if opened.width * opened.height > LOGO_MAX_PIXELS:
                logger.warning("Logo of group %s too large for a loan slip", group.id)
                return None
            opened.thumbnail((LOGO_EDGE, LOGO_EDGE))
            image = opened.convert("RGBA")
    except (OSError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError):
        logger.warning("Logo of group %s not readable for a loan slip", group.id)
        return None
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def build_slip(
    db: Session, ctx: GroupContext, store: FileStore, loan_id: uuid.UUID, base_url: str
) -> Slip:
    """Puts together the slip of the handover a loan belongs to.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param store: Storage of the instance, for the logo.
    :param loan_id: Id of a loan of the group.
    :param base_url: ``BASE_URL`` of the instance, for the address in the QR code.
    :return: The slip.
    :raises HTTPException: As ``loan_in_group``: 404 for loans of other groups, 403 without the
        permission of the kind.
    :raises SlipError: When the loan was taken back already.
    """
    # Not locked: nothing is written, and a return meanwhile must not wait for the drawing
    loan, kind = loan_in_group(db, ctx, loan_id, lock=False)
    if loan.returned_on is not None:
        raise SlipError("Die Ausleihe ist schon abgeschlossen.")
    loans, more = handover_loans(db, ctx, loan)
    shown = kind.describe(db, ctx.group.id, [entry.object_id for entry in loans])
    issuer = db.get(User, loan.issued_by_id) if loan.issued_by_id is not None else None
    notes = dict.fromkeys(entry.note.strip() for entry in loans if entry.note)
    return Slip(
        title=kind.slip_title,
        group_name=ctx.group.name,
        logo=logo_png(store, ctx.group),
        recipient=loan.recipient_name,
        contact=loan.recipient_contact or "",
        issued_on=loan.issued_on,
        issued_by=issuer.display_name if issuer is not None else "",
        lines=tuple(
            SlipLine(
                label=shown[entry.object_id].label
                if entry.object_id in shown
                else f"{kind.label} (gelöscht)",
                condition=entry.condition_out or "",
                due_on=entry.due_on,
            )
            for entry in loans
        ),
        notes=tuple(note for note in notes if note),
        created_on=today(),
        return_url=return_url(base_url, ctx, loan),
        more=more,
    )


def slip_filename(slip: Slip) -> str:
    """Names the PDF for the download.

    :param slip: The slip.
    :return: A name like ``Ausgabeschein-2027-04-17.pdf``, without the recipient's name.
    """
    return f"{slip.title}-{slip.issued_on.isoformat()}.pdf"
