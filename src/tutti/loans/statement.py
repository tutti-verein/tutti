# SPDX-License-Identifier: AGPL-3.0-or-later
"""Puts together the combined slip of a person (#434): every open loan on one sheet.

A loan slip (``loans.slip``) covers one handover, so scores and inventory, and objects issued on
different days, end up on separate slips. The combined slip ("Gesamtschein") lists everything a
person still has, whatever the day, the kind and who issued it, one section per kind, so the
person signs once, for example at the yearly check. Like the slip it prints the facts that
identify each piece (#422, ``LoanKind.slip_details``), the loan terms of every scope involved,
each once (#419), and, when the group wants them, the lines to sign (#420). It is drawn anew on
every request (``statement_render.render_statement``) and never stored, and it replaces no slip.

Two ways to ask for it, each with its own kinds:

- whoever lends asks from the page of a person (#433, ``people_routes``): the kinds the user may
  lend (``service.loan_kinds``), so scores only for those who may lend them;
- the member asks for their own from "Meine Ausrüstung": the kinds whose objects they may see by
  name (``service.own_loan_kinds``, the rule of #424), so scores only with ``noten.lesen``.

The person is a ``people.Recipient``: a member by membership, anyone else by kind, name and
contact. The file name carries the day, never the name.
"""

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
from tutti.loans.kinds import LoanKind
from tutti.loans.people import Recipient
from tutti.loans.slip import (
    DEFAULT_PLURAL,
    SlipTerms,
    confirmation_sentence,
    listed_loans,
    logo_png,
    object_lines,
)
from tutti.loans.slip_settings import slip_settings
from tutti.loans.terms import slip_terms
from tutti.models import Loan
from tutti.print_design import BLACK, heading_font_ttf, hex_to_rgb

# Heading of the sheet and start of its file name
STATEMENT_TITLE = N_("Gesamtschein")
# Answer (409) when the person has nothing open in the kinds asked for
NOTHING_OPEN = N_("Gerade ist nichts ausgeliehen, es gibt keinen Gesamtschein.")


class StatementError(ValueError):
    """The combined slip cannot be made, with a German message (nothing is open)."""

    api_code = "nothing_open"


@dataclass(frozen=True)
class StatementLine:
    """One object on the combined slip.

    :param label: How the kind shows it (``A-12 Böhmischer Traum``), a placeholder once deleted.
    :param details: Short line below the label from ``LoanKind.slip_details``, empty for none.
    :param issued_on: Day it was issued.
    :param condition: German label of the state at issue, empty without one.
    :param due_on: Planned return, ``None`` when none was agreed.
    """

    label: str
    details: str
    issued_on: date
    condition: str
    due_on: date | None


@dataclass(frozen=True)
class StatementSection:
    """The open loans of one kind, a section of the combined slip.

    :param label: German name of one object (``Gegenstand``), the head of the first column.
    :param objects: German plural (``Gegenstände``), the heading of the section.
    :param lines: The objects in the order they were issued, at most ``slip.MAX_LINES``.
    :param more: Open loans of the kind beyond ``slip.MAX_LINES``, named in one line.
    """

    label: str
    objects: str
    lines: tuple[StatementLine, ...]
    more: int = 0

    @property
    def count(self) -> int:
        """Counts every open loan of the section, also those beyond ``MAX_LINES``.

        :return: The number.
        """
        return len(self.lines) + self.more

    @property
    def counted(self) -> str:
        """Writes the number of objects of the section in German.

        :return: ``1 Gegenstand``, ``3 Gegenstände``.
        """
        return f"{self.count} {self.label if self.count == 1 else self.objects}"


@dataclass(frozen=True)
class Statement:
    """Everything printed on a combined slip.

    It offers what ``slip_render.Sheet`` reads for the head and the footers.

    :param group_name: Name of the lending group.
    :param logo: Logo of the group as PNG, ``None`` without one or for an SVG logo.
    :param recipient: Name of the person; for a member the current display name.
    :param contact: How to reach a person without account, empty for members and when none was
        entered.
    :param created_on: Day the sheet is drawn, the "Stand" of the list.
    :param sections: One section per kind with open loans, in registry order.
    :param terms: Loan terms of the scopes of all listed objects, each once.
    :param signatures: Whether the sheet ends with the confirmation and lines to sign (#420).
    :param guardian_line: Whether a line for a parent or guardian follows; only together with
        ``signatures``.
    :param title: Heading of the sheet.
    :param color: Primary colour of the print design (``Group.print_primary_color``) for the
        title and the block headings, black without one.
    :param heading_font: Heading font of the print design as TrueType for the title, ``None``
        without one; then Inter is used.
    """

    group_name: str
    logo: bytes | None
    recipient: str
    contact: str
    created_on: date
    sections: tuple[StatementSection, ...]
    terms: tuple[SlipTerms, ...] = ()
    signatures: bool = False
    guardian_line: bool = False
    title: str = STATEMENT_TITLE
    color: tuple[float, float, float] = BLACK
    heading_font: bytes | None = None

    @property
    def notes(self) -> tuple[str, ...]:
        """Notes of the loans; the combined slip prints none, they belong to single handovers.

        :return: Always empty.
        """
        return ()

    @property
    def count(self) -> int:
        """Counts every open loan on the sheet.

        :return: The number over all sections.
        """
        return sum(section.count for section in self.sections)

    @property
    def objects(self) -> str:
        """Names what the sheet lists, for the sentence to sign.

        :return: The plurals of the sections joined in German (``Gegenstände und Notensätze``).
        """
        return join_words([section.objects for section in self.sections]) or DEFAULT_PLURAL

    @property
    def confirmation(self) -> str:
        """Words the sentence the person signs.

        :return: Receipt of the listed objects, with the loan terms when the sheet prints any.
        """
        return confirmation_sentence(self.objects, with_terms=bool(self.terms))


def join_words(words: Sequence[str]) -> str:
    """Joins words as German lists them.

    :param words: The words in order.
    :return: ``A``, ``A und B``, ``A, B und C``; empty for none.
    """
    if len(words) < 2:
        return "".join(words)
    return _("{rest} und {last}").format(rest=", ".join(words[:-1]), last=words[-1])


def open_of(ctx: GroupContext, person: Recipient, kind: LoanKind) -> Select[tuple[Loan]]:
    """Selects the open loans of a person in one kind.

    :param ctx: Group context of the lending group; loans of other groups are never found.
    :param person: The person.
    :param kind: The kind.
    :return: The query, ordered by the day of issue; ``slip.listed_loans`` breaks ties by
        the order the loans were made.
    """
    return (
        select(Loan)
        .where(
            Loan.group_id == ctx.group.id,
            Loan.kind == kind.key,
            Loan.returned_on.is_(None),
            person.where(),
        )
        .order_by(Loan.issued_on, Loan.created_at, Loan.id)
    )


def count_open(db: Session, ctx: GroupContext, person: Recipient, kinds: Sequence[LoanKind]) -> int:
    """Counts the open loans of a person in some kinds, to offer the combined slip only then.

    :param db: Database session.
    :param ctx: Group context of the lending group.
    :param person: The person.
    :param kinds: Kinds that count.
    :return: The number, 0 without any kind.
    """
    if not kinds:
        return 0
    query = select(func.count()).where(
        Loan.group_id == ctx.group.id,
        Loan.kind.in_([kind.key for kind in kinds]),
        Loan.returned_on.is_(None),
        person.where(),
    )
    return db.scalar(query) or 0


def build_statement(
    db: Session,
    ctx: GroupContext,
    store: FileStore,
    person: Recipient,
    kinds: Sequence[LoanKind],
) -> Statement:
    """Puts together the combined slip of a person.

    :param db: Database session.
    :param ctx: Group context of the request; the caller has checked the rights.
    :param store: Storage of the instance, for the logo.
    :param person: The person, already checked against the group.
    :param kinds: Kinds the sheet covers, in registry order (``loan_kinds`` for whoever lends,
        ``own_loan_kinds`` for the member themself).
    :return: The sheet.
    :raises StatementError: When the person has no open loan in these kinds.
    """
    sections: list[StatementSection] = []
    terms: list[SlipTerms] = []
    for kind in kinds:
        query = open_of(ctx, person, kind)
        loans, more = listed_loans(db, query)
        if not loans:
            continue
        # The terms cover every open loan, also those beyond MAX_LINES the sheet only counts
        object_ids = [entry.object_id for entry in loans]
        if more:
            # DISTINCT needs no order, and the order by day would have to be selected
            ids = query.with_only_columns(Loan.object_id).order_by(None).distinct()
            object_ids = list(db.scalars(ids))
        lines = tuple(
            StatementLine(
                label=label,
                details=details,
                issued_on=entry.issued_on,
                condition=condition_label(entry.condition_out),
                due_on=entry.due_on,
            )
            for entry, (label, details) in zip(
                loans, object_lines(db, ctx, kind, loans), strict=True
            )
        )
        sections.append(
            StatementSection(
                label=str(kind.label),
                objects=str(kind.plural or kind.label),
                lines=lines,
                more=more,
            )
        )
        # Scopes belong to one kind each (``noten``, ``inventar.<area>``), so none comes twice
        terms.extend(
            SlipTerms(label, text) for label, text in slip_terms(db, ctx.group, kind, object_ids)
        )
    if not sections:
        raise StatementError(_(NOTHING_OPEN))
    signing = slip_settings(ctx.group)
    return Statement(
        group_name=ctx.group.name,
        logo=logo_png(store, ctx.group),
        color=hex_to_rgb(ctx.group.print_primary_color),
        heading_font=heading_font_ttf(store, ctx.group),
        recipient=shown_recipient(person.name) or person.name,
        contact=person.contact or "",
        created_on=today(),
        sections=tuple(sections),
        terms=tuple(terms),
        signatures=signing.signatures,
        guardian_line=signing.effective_guardian_line,
        title=_(STATEMENT_TITLE),
    )


def statement_filename(statement: Statement) -> str:
    """Names the PDF for the download.

    :param statement: The sheet.
    :return: A name like ``Gesamtschein-2027-04-17.pdf``, without the person's name.
    """
    return f"{statement.title}-{statement.created_on.isoformat()}.pdf"
