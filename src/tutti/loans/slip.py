# SPDX-License-Identifier: AGPL-3.0-or-later
"""Puts together the printed slip of a loan (#340): who got what on which day, for the recipient.

A slip covers one handover: the open loans of the same kind that went to the same recipient on
the same day in the same group, issued by the same person. That puts the parts of a set
(``LoanKind.companions``) and everything issued in one go by scan (#219) on one sheet, without
storing a batch. The slip is drawn anew on every request (``slip_render.render_slip``) and
never stored.

The recipient keeps the slip and no scan of it is ever stored. A group may switch on lines to
sign (#420, ``Group.slip_signatures``, decision of 01.12.2026): a sentence confirming receipt
(``confirmation``) with lines for place and date, recipient and issuer, and optionally one for a
parent or guardian (``Group.slip_guardian_line``); the signed paper stays with the club. Its QR
code opens the page that takes the whole handover back (``RETURN_PATH``), so whoever takes the
objects back lands on the right page; that page checks the rights like every other, the code
itself grants nothing.

The recipient's name is on the slip, so only those who may lend the kind get it, the same rule
as for the names in the list "Ausgeliehen".

Below the list the slip prints the loan terms of the lending group (#419, ``loans.terms``): the
text of each scope its objects belong to, each once; a slip without terms looks as before.

The receipt of a return (#423, ``loans.receipt``) builds on the same handover (``same_handover``)
and lists its objects with the same helpers (``listed_loans``, ``object_lines``, ``notes_of``). The
combined slip of a person (#434, ``loans.statement``) uses them too, with the logo (``logo_png``)
and the sentence to sign (``confirmation_sentence``).
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.conditions import condition_label
from tutti.filestore import FileStore
from tutti.history.anonymous import shown_recipient
from tutti.i18n import N_, _
from tutti.loans.kinds import LoanKind, counted_label
from tutti.loans.service import (
    LoanError,
    loan_in_group,
    loan_kind_for,
    lock_returning,
    return_loan,
)
from tutti.loans.slip_settings import slip_settings
from tutti.loans.terms import slip_terms
from tutti.models import Loan, User
from tutti.print_design import BLACK, heading_font_ttf, hex_to_rgb

# The logo moved to the print design of the core (#606); the loan sheets keep importing it here
from tutti.print_design import LOGO_MAX_PIXELS as LOGO_MAX_PIXELS
from tutti.print_design import logo_png as logo_png

# Most lines on one slip; a handover is a few items, this only bounds a misuse
MAX_LINES = 500
# Page that takes a handover back, below the group; the QR code of the slip leads there
RETURN_PATH = "/loans/{loan_id}/handover"
# Plural of the objects for the sentence above the signature lines when a kind has no
# ``LoanKind.plural``
DEFAULT_PLURAL = N_("Sachen")


class SlipError(ValueError):
    """The slip cannot be made, with a German message (a loan taken back already)."""


@dataclass(frozen=True)
class SlipLine:
    """One object on the slip.

    :param label: How the kind shows it (``A-12 Böhmischer Traum``), a placeholder once deleted.
    :param condition: German label of the state at issue, empty without one.
    :param due_on: Planned return of this object.
    :param details: Short line below the label from ``LoanKind.slip_details`` (maker, model and
        serial number, size), empty for none.
    """

    label: str
    condition: str
    due_on: date | None
    details: str = ""


@dataclass(frozen=True)
class SlipTerms:
    """The loan terms of one scope on the slip.

    :param label: Label of the scope (``Instrumente``), part of the heading when the slip has
        terms of several scopes.
    :param text: The plain text as the group stored it.
    """

    label: str
    text: str


@dataclass(frozen=True)
class Slip:
    """Everything printed on a slip.

    :param title: Heading, from ``LoanKind.slip_title``.
    :param group_name: Name of the lending group.
    :param logo: Logo of the group as PNG, ``None`` without one or when it cannot be printed.
    :param recipient: Name of the recipient.
    :param contact: How to reach a recipient without account, empty when none was entered.
    :param issued_on: Day of the handover.
    :param issued_by: Name of who issued it, empty when unknown (an import, a deleted user).
    :param lines: The objects, the loan asked for first.
    :param notes: Notes of the loans, each once.
    :param created_on: Day the slip is drawn.
    :param return_url: Address of the page that takes the handover back, for the QR code.
    :param more: Loans of the handover beyond ``MAX_LINES``, named in one line at the end.
    :param terms: Loan terms of the scopes of all objects of the handover (those beyond
        ``MAX_LINES`` too), each once, in the order of the scopes; empty when the group has none
        for them.
    :param signatures: Whether the slip ends with the confirmation of receipt and lines to sign
        (#420, ``Group.slip_signatures``).
    :param guardian_line: Whether a line for a parent or guardian follows; only drawn together
        with ``signatures``.
    :param objects: Plural of the objects of the kind (``Gegenstände``, ``Notensätze``), for the
        confirmation.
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
    issued_by: str
    lines: tuple[SlipLine, ...]
    notes: tuple[str, ...]
    created_on: date
    return_url: str
    more: int = 0
    terms: tuple[SlipTerms, ...] = ()
    signatures: bool = False
    guardian_line: bool = False
    objects: str = DEFAULT_PLURAL
    color: tuple[float, float, float] = BLACK
    heading_font: bytes | None = None

    @property
    def confirmation(self) -> str:
        """Words the sentence the recipient signs.

        :return: Receipt of the listed objects, and that the loan terms were taken note of only
            when the slip prints any.
        """
        return confirmation_sentence(self.objects, with_terms=bool(self.terms))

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


def confirmation_sentence(objects: str, *, with_terms: bool) -> str:
    """Words the sentence a recipient signs on a slip or on the combined slip (#434).

    :param objects: Plural of the listed objects (``Gegenstände``, ``Gegenstände und Notensätze``).
    :param with_terms: Whether the sheet prints loan terms the recipient takes note of.
    :return: The sentence.
    """
    if with_terms:
        return _(
            "Mit meiner Unterschrift bestätige ich, die oben aufgeführten {objects} "
            "erhalten und die Leihbedingungen zur Kenntnis genommen zu haben."
        ).format(objects=objects)
    return _(
        "Mit meiner Unterschrift bestätige ich, die oben aufgeführten {objects} erhalten zu haben."
    ).format(objects=objects)


def same_handover(ctx: GroupContext, loan: Loan) -> Select[tuple[Loan]]:
    """Selects every loan of the handover a loan belongs to, open or taken back, itself included.

    One handover is one kind, one recipient (same name and contact, for a member the same
    membership), one day and one person who issued it.

    :param ctx: Group context of the lending group; loans of other groups are never found.
    :param loan: A loan of the group, open or taken back.
    :return: The query, without order.
    """
    return select(Loan).where(
        Loan.group_id == ctx.group.id,
        Loan.kind == loan.kind,
        Loan.issued_on == loan.issued_on,
        Loan.recipient_kind == loan.recipient_kind,
        Loan.recipient_name == loan.recipient_name,
        Loan.recipient_contact.is_not_distinct_from(loan.recipient_contact),
        Loan.recipient_membership_id.is_not_distinct_from(loan.recipient_membership_id),
        Loan.recipient_register_person_id.is_not_distinct_from(loan.recipient_register_person_id),
        Loan.issued_by_id.is_not_distinct_from(loan.issued_by_id),
    )


def open_in_handover(ctx: GroupContext, loan: Loan) -> Select[tuple[Loan]]:
    """Selects the open loans of the handover a loan belongs to, the loan itself included.

    :param ctx: Group context of the lending group; loans of other groups are never found.
    :param loan: A loan of the group, open or taken back.
    :return: The query, without order.
    """
    return same_handover(ctx, loan).where(Loan.returned_on.is_(None))


def listed_loans(
    db: Session, query: Select[tuple[Loan]], first: Loan | None = None
) -> tuple[list[Loan], int]:
    """Lists the loans of a query for a printed sheet, at most ``MAX_LINES``.

    :param db: Database session.
    :param query: Loans to list; an order of its own comes before the order they were made.
    :param first: A loan the query finds that comes first (the one the sheet was asked for),
        ``None`` to keep the order of the query.
    :return: The loans, ``first`` first, then the others in the order of the query and the
        order they were made; and how many more there are beyond ``MAX_LINES``.
    """
    room = MAX_LINES
    if first is not None:
        query = query.where(Loan.id != first.id)
        room -= 1
    found = list(db.scalars(query.order_by(Loan.created_at, Loan.id).limit(room)))
    more = 0
    if len(found) == room:
        total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
        more = total - len(found)
    return ([first] if first is not None else []) + found, more


def handover_loans(db: Session, ctx: GroupContext, loan: Loan) -> tuple[list[Loan], int]:
    """Lists the open loans that went out together with a loan.

    :param db: Database session.
    :param ctx: Group context of the lending group; loans of other groups are never found.
    :param loan: An open loan of the group.
    :return: The loan first, then the others in the order they were made, at most
        ``MAX_LINES``; and how many more there are beyond that.
    """
    return listed_loans(db, open_in_handover(ctx, loan), loan)


def object_lines(
    db: Session, ctx: GroupContext, kind: LoanKind, loans: list[Loan]
) -> list[tuple[str, str]]:
    """Says how each lent object is printed: its label and the small line below it.

    :param db: Database session.
    :param ctx: Group context of the lending group.
    :param kind: Kind of the loans.
    :param loans: The loans, all of that kind.
    :return: Label (a placeholder once the object is deleted, ``2 × …`` for several units of a
        stock, #483) and details (``LoanKind.
        slip_details``, empty for none) per loan, in the order of ``loans``.
    """
    object_ids = [entry.object_id for entry in loans]
    shown = kind.describe(db, ctx.group.id, object_ids)
    details = kind.slip_details(db, ctx.group.id, object_ids) if kind.slip_details else {}
    return [
        (
            counted_label(
                entry.quantity,
                shown[entry.object_id].label
                if entry.object_id in shown
                else _("{kind} (gelöscht)").format(kind=kind.label),
            ),
            details.get(entry.object_id, "").strip(),
        )
        for entry in loans
    ]


def notes_of(loans: list[Loan]) -> tuple[str, ...]:
    """Collects the notes of loans for a printed sheet.

    :param loans: The loans.
    :return: Each non-empty note once, in the order of the loans.
    """
    notes = dict.fromkeys(entry.note.strip() for entry in loans if entry.note)
    return tuple(note for note in notes if note)


def user_name(db: Session, user_id: uuid.UUID | None) -> str:
    """Names who issued or took back a loan.

    :param db: Database session.
    :param user_id: Id of the user, ``None`` when unknown.
    :return: The display name, empty when unknown (an import, a deleted user).
    """
    user = db.get(User, user_id) if user_id is not None else None
    return user.display_name if user is not None else ""


def open_handover(db: Session, ctx: GroupContext, loan: Loan) -> list[Loan]:
    """Lists what of a handover is still out, for the page the QR code of the slip opens.

    :param db: Database session.
    :param ctx: Group context of the lending group.
    :param loan: The loan the slip was printed for; it may be taken back already.
    :return: The open loans in the order they were made, at most ``MAX_LINES``.
    """
    query = open_in_handover(ctx, loan).order_by(Loan.created_at, Loan.id).limit(MAX_LINES)
    return list(db.scalars(query))


@dataclass(frozen=True)
class HandoverLine:
    """One object of a handover to take back, with its own state (#925)."""

    loan_id: uuid.UUID
    condition: str | None = None
    quantity: int | None = None


def return_handover(
    db: Session,
    ctx: GroupContext,
    loan: Loan,
    lines: Sequence[HandoverLine],
    *,
    returned_on: date | None,
    note: str | None,
) -> list[Loan]:
    """Takes back the chosen objects of a handover, each with its own state.

    Web page and API call this. Only loans still open in the handover count, any other id is
    ignored. The loans are locked first and then the groups of their objects, both in one go, so a
    parallel return cannot pass twice (#1259). The caller commits, or rolls back on an error.

    :param db: Database session that has locked none of the loans.
    :param ctx: Group context of the lending group.
    :param loan: The loan the slip was printed for; it may be taken back already.
    :param lines: Objects to take back with state at return and units (all when empty).
    :param returned_on: Day of return, today when ``None``.
    :param note: Free text, added to every loan taken back.
    :return: The loans taken back, in the order they were made; after a partial return the new
        closed loan with the units that came back.
    :raises LoanError: when no line names an open loan of the handover, or a return is refused;
        what is wrong with one line has its place in ``field``, as in ``lines.2.quantity``.
    """
    wanted = {line.loan_id: (place, line) for place, line in enumerate(lines)}
    chosen = [entry for entry in open_handover(db, ctx, loan) if entry.id in wanted]
    if not chosen:
        raise LoanError(_("Wähle mindestens eine Zeile."), "lines")
    kind = loan_kind_for(ctx, loan.kind)
    lock_returning(db, ctx, kind, chosen)
    if kind.stocks is not None:
        kind.stocks(db, [entry.object_id for entry in chosen], True)
    taken = []
    for entry in chosen:
        locked, _kind = loan_in_group(db, ctx, entry.id)
        place, line = wanted[entry.id]
        try:
            back = return_loan(
                db,
                ctx,
                locked,
                returned_on=returned_on,
                condition=line.condition,
                note=note,
                quantity=line.quantity,
            )
        except LoanError as error:
            if error.field in ("condition", "quantity"):
                error.field = f"lines.{place}.{error.field}"
            raise
        taken.append(back)
    return taken


def return_url(base_url: str, ctx: GroupContext, loan: Loan) -> str:
    """Builds the address the QR code of a slip carries.

    :param base_url: ``BASE_URL`` of the instance.
    :param ctx: Group context of the lending group.
    :param loan: The loan the slip is printed for.
    :return: Absolute address of the page that takes the handover back.
    """
    path = RETURN_PATH.format(loan_id=loan.id)
    return f"{base_url.rstrip('/')}/g/{ctx.group.slug}{path}"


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
        raise SlipError(_("Die Ausleihe ist schon abgeschlossen."))
    loans, more = handover_loans(db, ctx, loan)
    # The terms cover the whole handover, also the loans beyond MAX_LINES the slip only counts
    scope_ids = [entry.object_id for entry in loans]
    if more:
        query = open_in_handover(ctx, loan).with_only_columns(Loan.object_id).distinct()
        scope_ids = list(db.scalars(query))
    signing = slip_settings(ctx.group)
    return Slip(
        title=str(kind.slip_title),
        group_name=ctx.group.name,
        logo=logo_png(store, ctx.group),
        color=hex_to_rgb(ctx.group.print_primary_color),
        heading_font=heading_font_ttf(store, ctx.group),
        recipient=shown_recipient(loan.recipient_name) or loan.recipient_name,
        contact=loan.recipient_contact or "",
        issued_on=loan.issued_on,
        issued_by=user_name(db, loan.issued_by_id),
        lines=tuple(
            SlipLine(
                label=label,
                condition=condition_label(entry.condition_out),
                due_on=entry.due_on,
                details=extra,
            )
            for entry, (label, extra) in zip(loans, object_lines(db, ctx, kind, loans), strict=True)
        ),
        notes=notes_of(loans),
        created_on=today(),
        return_url=return_url(base_url, ctx, loan),
        more=more,
        terms=tuple(
            SlipTerms(label, text) for label, text in slip_terms(db, ctx.group, kind, scope_ids)
        ),
        signatures=signing.signatures,
        # The guardian line only adds to the lines to sign, never stands alone
        guardian_line=signing.effective_guardian_line,
        objects=_(str(kind.plural or DEFAULT_PLURAL)),
    )


def slip_filename(slip: Slip) -> str:
    """Names the PDF for the download.

    :param slip: The slip.
    :return: A name like ``Ausgabeschein-2027-04-17.pdf``, without the recipient's name.
    """
    return f"{slip.title}-{slip.issued_on.isoformat()}.pdf"
