# SPDX-License-Identifier: AGPL-3.0-or-later
"""Puts together the printed receipt of a return (#423): what came back, in which state, and
what of the same handover is still out.

A receipt covers one return of one handover (``slip.same_handover``): the loans of the handover
that were taken back on the same day by the same person, the loan asked for first. What of the
handover is still open is listed apart ("nicht vollständig zurück"), as it stands when the receipt
is drawn; loans of the handover taken back on another day are on their own receipt. Like the slip
(#340), the receipt is drawn anew on every request (``receipt_render.render_receipt``) and never
stored, and no signed copy is uploaded either.

The recipient's name is on it, so only those who may lend the kind get it, as for the slip. With
the lines to sign switched on for the slip (#420, ``Group.slip_signatures``), the receipt ends with
a confirmation and lines for whoever brings the objects back and whoever takes them; the guardian
line of the slip is not repeated, it belongs to the commitment at issue.
"""

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.conditions import condition_label
from tutti.filestore import FileStore
from tutti.history.anonymous import shown_recipient
from tutti.i18n import N_, _
from tutti.loans.service import loan_in_group
from tutti.loans.slip import (
    DEFAULT_PLURAL,
    listed_loans,
    logo_png,
    notes_of,
    object_lines,
    open_in_handover,
    same_handover,
    user_name,
)
from tutti.loans.slip_settings import slip_settings
from tutti.models import Loan
from tutti.print_design import BLACK, heading_font_ttf, hex_to_rgb

# Heading of the receipt, the same for every kind
RECEIPT_TITLE = N_("Rücknahmebeleg")


class ReceiptError(ValueError):
    """The receipt cannot be made, with a German message (a loan that is still open)."""


@dataclass(frozen=True)
class ReceiptLine:
    """One object that came back.

    :param label: How the kind shows it (``A-12 Böhmischer Traum``), a placeholder once deleted.
    :param condition_out: German label of the state at issue, empty without one.
    :param condition_in: German label of the state at return, empty without one.
    :param details: Short line below the label from ``LoanKind.slip_details``, empty for none.
    """

    label: str
    condition_out: str
    condition_in: str
    details: str = ""


@dataclass(frozen=True)
class OpenLine:
    """One object of the handover that is still out.

    :param label: How the kind shows it, a placeholder once deleted.
    :param due_on: Planned return, ``None`` when none was agreed.
    :param details: Short line below the label, empty for none.
    """

    label: str
    due_on: date | None
    details: str = ""


@dataclass(frozen=True)
class Receipt:
    """Everything printed on a receipt.

    :param title: Heading, ``RECEIPT_TITLE``.
    :param group_name: Name of the lending group.
    :param logo: Logo of the group as PNG, ``None`` without one or for an SVG logo.
    :param recipient: Name of the recipient of the handover, who brings the objects back.
    :param contact: How to reach a recipient without account, empty when none was entered.
    :param issued_on: Day of the handover.
    :param returned_on: Day of the return.
    :param returned_by: Name of who took the objects back, empty when unknown.
    :param lines: The objects that came back, the loan asked for first.
    :param open_lines: Objects of the handover that are still out, in the order they were made.
    :param notes: Notes of the loans that came back, each once.
    :param created_on: Day the receipt is drawn, the state of ``open_lines``.
    :param more: Objects that came back beyond ``MAX_LINES``, named in one line.
    :param more_open: Open objects beyond ``MAX_LINES``, named in one line.
    :param signatures: Whether the receipt ends with lines to sign (``Group.slip_signatures``).
    :param objects: Plural of the objects of the kind, for the confirmation.
    :param color: Primary colour of the print design (``Group.print_primary_color``) for the
        title and the block headings, black without one.
    :param heading_font: Heading font of the print design as TrueType for the title, ``None``
        without one; then Inter is used.
    """

    title: str
    group_name: str
    logo: bytes | None
    recipient: str
    contact: str
    issued_on: date
    returned_on: date
    returned_by: str
    lines: tuple[ReceiptLine, ...]
    open_lines: tuple[OpenLine, ...]
    notes: tuple[str, ...]
    created_on: date
    more: int = 0
    more_open: int = 0
    signatures: bool = False
    objects: str = DEFAULT_PLURAL
    color: tuple[float, float, float] = BLACK
    heading_font: bytes | None = None

    @property
    def open_count(self) -> int:
        """Counts the objects of the handover that are still out.

        :return: Listed and left-out open objects together.
        """
        return len(self.open_lines) + self.more_open

    @property
    def complete(self) -> bool:
        """Tells whether everything of the handover is back.

        :return: ``True`` when no object of the handover is still out.
        """
        return self.open_count == 0

    @property
    def confirmation(self) -> str:
        """Words the sentence both sides sign.

        :return: That the listed objects came back in the state written down.
        """
        return _(
            "Mit den Unterschriften bestätigen beide Seiten die Rückgabe der oben aufgeführten "
            "{objects} im angegebenen Zustand."
        ).format(objects=self.objects)


def returned_together(db: Session, ctx: GroupContext, loan: Loan) -> tuple[list[Loan], int]:
    """Lists the loans of a handover that came back together with a returned loan.

    :param db: Database session.
    :param ctx: Group context of the lending group; loans of other groups are never found.
    :param loan: A returned loan of the group.
    :return: The loan first, then the others taken back on the same day by the same person, at
        most ``MAX_LINES``; and how many more there are beyond that.
    """
    query = same_handover(ctx, loan).where(
        Loan.returned_on == loan.returned_on,
        Loan.returned_by_id.is_not_distinct_from(loan.returned_by_id),
        # Units written off as lost did not come back (#483)
        Loan.written_off.is_(False),
    )
    return listed_loans(db, query, loan)


def build_receipt(db: Session, ctx: GroupContext, store: FileStore, loan_id: uuid.UUID) -> Receipt:
    """Puts together the receipt of the return a loan belongs to.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param store: Storage of the instance, for the logo.
    :param loan_id: Id of a loan of the group.
    :return: The receipt.
    :raises HTTPException: As ``loan_in_group``: 404 for loans of other groups, 403 without the
        permission of the kind.
    :raises ReceiptError: When the loan is still open.
    """
    # Not locked: nothing is written, and a return meanwhile must not wait for the drawing
    loan, kind = loan_in_group(db, ctx, loan_id, lock=False)
    if loan.returned_on is None:
        raise ReceiptError(_("Die Ausleihe ist noch nicht zurückgenommen."))
    if loan.written_off:
        raise ReceiptError(_("Die Einheiten wurden als verloren ausgebucht, nicht zurückgegeben."))
    back, more = returned_together(db, ctx, loan)
    still_out, more_open = listed_loans(db, open_in_handover(ctx, loan))
    return Receipt(
        title=_(RECEIPT_TITLE),
        group_name=ctx.group.name,
        logo=logo_png(store, ctx.group),
        color=hex_to_rgb(ctx.group.print_primary_color),
        heading_font=heading_font_ttf(store, ctx.group),
        recipient=shown_recipient(loan.recipient_name) or loan.recipient_name,
        contact=loan.recipient_contact or "",
        issued_on=loan.issued_on,
        returned_on=loan.returned_on,
        returned_by=user_name(db, loan.returned_by_id),
        lines=tuple(
            ReceiptLine(
                label=label,
                condition_out=condition_label(entry.condition_out),
                condition_in=condition_label(entry.condition_in),
                details=extra,
            )
            for entry, (label, extra) in zip(back, object_lines(db, ctx, kind, back), strict=True)
        ),
        open_lines=tuple(
            OpenLine(label=label, due_on=entry.due_on, details=extra)
            for entry, (label, extra) in zip(
                still_out, object_lines(db, ctx, kind, still_out), strict=True
            )
        ),
        notes=notes_of(back),
        created_on=today(),
        more=more,
        more_open=more_open,
        signatures=slip_settings(ctx.group).signatures,
        objects=_(str(kind.plural or DEFAULT_PLURAL)),
    )


def receipt_filename(receipt: Receipt) -> str:
    """Names the PDF for the download.

    :param receipt: The receipt.
    :return: A name like ``Rücknahmebeleg-2027-04-17.pdf``, without the recipient's name.
    """
    return f"{receipt.title}-{receipt.returned_on.isoformat()}.pdf"
