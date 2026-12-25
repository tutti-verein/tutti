# SPDX-License-Identifier: AGPL-3.0-or-later
"""Open loans per person (#433): who has what right now, over every kind the user may lend.

A person is a recipient of loans. A member is known by the membership alone, because the name
stored on a loan is the one typed back then and may differ from the current display name; the
pages show the current one. A recipient without account (free text) and a member who left the
group (the membership was set to NULL) are known by kind, name and contact together, like the
recipient of one handover on the slip (``slip.same_handover``), but over every day, kind and
person who issued.

Only loans of the lending group count and only of the kinds the user may lend (``loan_kinds``):
scores show up only for those who may lend scores, the same rule as for the names in the list
"Ausgeliehen". A partner group that lends a shared item sees its own loans only, never those of
the owner, because a loan always belongs to the group that lent it.

The URLs carry no names: a member is addressed by the membership id, any other person by one of
their loans (the anchor), see ``people_routes``.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, and_, case, func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by, array_agg
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.groups.membership import membership_of_group
from tutti.history.anonymous import DELETED_PERSON
from tutti.i18n import _
from tutti.loans.kinds import LoanKind
from tutti.loans.service import PAGE_SIZE, LoanRow, group_loans, loan_kinds
from tutti.loans.slip import DEFAULT_PLURAL
from tutti.models import Loan, Membership, RecipientKind, User

# Most open loans the page of one person lists; more than that means a data problem, not a
# person, and the list "Ausgeliehen" still shows the rest
MAX_PERSON_LOANS = 500


@dataclass(frozen=True)
class Recipient:
    """A person loans went to, as the loans of the group know them.

    :param kind: Member or free text; a member who left keeps ``MEMBER`` without membership.
    :param membership_id: The membership of a current member, ``None`` otherwise.
    :param name: Name to show: the current display name of a member, else the stored name.
    :param contact: Stored contact of a free-text recipient, ``None`` for members.
    :param register_person_id: Person of the member records (#721) the loans went to, if known.
    """

    kind: RecipientKind
    membership_id: uuid.UUID | None
    name: str
    contact: str | None = None
    register_person_id: uuid.UUID | None = None

    @property
    def member_left(self) -> bool:
        """Tells whether the loans went to a member who is no longer in the group.

        :return: ``True`` for a member recipient without membership whose data were not erased.
        """
        return (
            self.kind == RecipientKind.MEMBER
            and self.membership_id is None
            and self.name != DELETED_PERSON
        )

    def where(self) -> ColumnElement[bool]:
        """Builds the condition that selects the loans of this person.

        :return: For a member the membership alone (the stored name may be an old one); for
            anyone else kind, name and contact together, without a membership.
        """
        if self.membership_id is not None:
            return Loan.recipient_membership_id == self.membership_id
        if self.register_person_id is not None:
            return Loan.recipient_register_person_id == self.register_person_id
        return and_(
            Loan.recipient_membership_id.is_(None),
            Loan.recipient_kind == self.kind,
            Loan.recipient_name == self.name,
            Loan.recipient_contact.is_not_distinct_from(self.contact),
        )

    @classmethod
    def of_loan(cls, loan: Loan) -> "Recipient":
        """Names the person a loan went to.

        :param loan: A loan; for a member the caller shows the current name, see ``of_membership``.
        :return: The person, with the name as stored on the loan.
        """
        if loan.recipient_membership_id is not None:
            return cls(RecipientKind.MEMBER, loan.recipient_membership_id, loan.recipient_name)
        return cls(
            loan.recipient_kind,
            None,
            loan.recipient_name,
            loan.recipient_contact,
            loan.recipient_register_person_id,
        )

    @classmethod
    def of_register_person(cls, person_id: uuid.UUID, name: str) -> "Recipient":
        """Names a person of the member records as a recipient (#721).

        :param person_id: The person, already checked against the account.
        :param name: Name to show.
        :return: The person.
        """
        return cls(RecipientKind.REGISTER, None, name, None, person_id)

    @classmethod
    def of_membership(cls, membership: Membership) -> "Recipient":
        """Names a member of the group as a recipient.

        :param membership: The membership, already checked against the group.
        :return: The person, with the current display name.
        """
        return cls(RecipientKind.MEMBER, membership.id, membership.user.display_name)


@dataclass(frozen=True)
class PersonRow:
    """One person of the overview with the number of their open loans.

    :param recipient: The person.
    :param open: Open loans in the kinds the user may lend.
    :param overdue: Of those, the ones whose return date has passed.
    :param unconfirmed: Of those, the ones a member has not confirmed in the app yet (#421), only
        for kinds members confirm (``LoanKind.confirmable``).
    :param anchor_id: The newest open loan, the address of a person without membership.
    :param due_on: Earliest return date among the open loans, ``None`` without any.
    """

    recipient: Recipient
    open: int
    overdue: int
    unconfirmed: int
    anchor_id: uuid.UUID
    due_on: date | None

    @property
    def path(self) -> str:
        """Path of the page of the person below ``/g/{slug}``.

        :return: By membership for a member, by the anchor loan for anyone else.
        """
        return person_path(self.recipient, self.anchor_id)


def membership_in_group(db: Session, ctx: GroupContext, membership_id: uuid.UUID) -> Membership:
    """Loads a membership of the group of the request, for the page of a member.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param membership_id: Id from the path.
    :return: The membership.
    :raises HTTPException: 404 when it belongs to another group or does not exist.
    """
    found = membership_of_group(db, ctx.group.id, membership_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return found


def person_path(recipient: Recipient, anchor_id: uuid.UUID | None) -> str:
    """Builds the path of the page of a person below ``/g/{slug}``.

    :param recipient: The person.
    :param anchor_id: One of their loans, needed for a person without membership.
    :return: ``/loans/people/members/<id>`` or ``/loans/people/loans/<id>``.
    """
    if recipient.membership_id is not None:
        return f"/loans/people/members/{recipient.membership_id}"
    return f"/loans/people/loans/{anchor_id}"


def _kind_keys(kinds: Iterable[LoanKind]) -> tuple[list[str], list[str]]:
    """Splits the kinds into all keys and the keys members confirm.

    :param kinds: Kinds the user may lend.
    :return: All keys and the keys of confirmable kinds.
    """
    listed = list(kinds)
    return [kind.key for kind in listed], [kind.key for kind in listed if kind.confirmable]


def recipients(
    db: Session,
    ctx: GroupContext,
    *,
    q: str | None = None,
    overdue: bool = False,
    limit: int = PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[PersonRow], int]:
    """Lists the people who have open loans of the group, with counts.

    :param db: Database session.
    :param ctx: Group context of the request; only kinds the user may lend count.
    :param q: Only people whose shown name contains this text (case ignored).
    :param overdue: Only people with at least one overdue loan.
    :param limit: Rows per page.
    :param offset: Rows to skip.
    :return: People of the page by name, and the number of all matching people.
    """
    keys, confirmable = _kind_keys(loan_kinds(ctx))
    if not keys:
        return [], 0
    is_text = Loan.recipient_membership_id.is_(None)
    # Members group by membership alone, everyone else by kind, name and contact; NULLs fall
    # into one group in Postgres, so a missing contact matches a missing contact
    text_kind = case((is_text, Loan.recipient_kind))
    text_name = case((is_text, Loan.recipient_name))
    text_contact = case((is_text, Loan.recipient_contact))
    register_id = case((is_text, Loan.recipient_register_person_id))
    shown = func.coalesce(User.display_name, Loan.recipient_name)
    late = Loan.due_on < today()
    waiting = and_(
        Loan.kind.in_(confirmable),
        Loan.recipient_membership_id.is_not(None),
        Loan.confirmed_at.is_(None),
    )
    overdue_count = func.count().filter(late)
    # The newest loan, so the address of a free-text person lasts as long as possible
    newest = array_agg(
        aggregate_order_by(Loan.id, Loan.issued_on.desc(), Loan.created_at.desc(), Loan.id.desc())
    )
    query = (
        select(
            Loan.recipient_membership_id,
            text_kind.label("text_kind"),
            text_name.label("text_name"),
            text_contact.label("text_contact"),
            register_id.label("register_id"),
            User.display_name,
            func.count().label("open"),
            overdue_count.label("overdue"),
            func.count().filter(waiting).label("unconfirmed"),
            newest[1].label("anchor_id"),
            func.min(Loan.due_on).label("due_on"),
        )
        .outerjoin(Membership, Membership.id == Loan.recipient_membership_id)
        .outerjoin(User, User.id == Membership.user_id)
        .where(
            Loan.group_id == ctx.group.id,
            Loan.kind.in_(keys),
            Loan.returned_on.is_(None),
        )
        .group_by(
            Loan.recipient_membership_id,
            text_kind,
            text_name,
            text_contact,
            register_id,
            User.display_name,
        )
    )
    if q:
        query = query.where(shown.icontains(q, autoescape=True))
    if overdue:
        query = query.having(overdue_count > 0)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    page = db.execute(
        query.order_by(
            func.lower(func.coalesce(User.display_name, text_name)),
            Loan.recipient_membership_id,
            text_contact.nulls_first(),
            register_id.nulls_first(),
            text_kind,
            # Names that differ only in case keep a fixed order across pages
            func.coalesce(User.display_name, text_name),
        )
        .limit(limit)
        .offset(offset)
    ).all()
    rows = [
        PersonRow(
            recipient=Recipient(
                RecipientKind.MEMBER,
                found.recipient_membership_id,
                found.display_name,
            )
            if found.recipient_membership_id is not None
            else Recipient(
                found.text_kind,
                None,
                found.text_name,
                found.text_contact,
                found.register_id,
            ),
            open=found.open,
            overdue=found.overdue,
            unconfirmed=found.unconfirmed,
            anchor_id=found.anchor_id,
            due_on=found.due_on,
        )
        for found in page
    ]
    return rows, total


@dataclass(frozen=True)
class Handover:
    """Open loans of one person that went out together, to take back in one step.

    :param anchor_id: One of the loans, the address of the handover page (``/loans/<id>/handover``).
    :param issued_on: Day of issue.
    :param count: Number of open loans of the handover.
    """

    anchor_id: uuid.UUID
    issued_on: date
    count: int


@dataclass(frozen=True)
class KindLoans:
    """The open loans of a person in one kind, a section of their page.

    :param kind: The kind.
    :param rows: The loans, by return date like the list "Ausgeliehen".
    :param handovers: Handovers with more than one open loan, oldest first.
    """

    kind: LoanKind
    rows: list[LoanRow]
    handovers: list[Handover]

    @property
    def heading(self) -> str:
        """German plural of the kind for the heading of the section.

        :return: ``LoanKind.plural`` (``Notensätze``); the slip's word for kinds without one.
        """
        return str(self.kind.plural or _(DEFAULT_PLURAL))


def _handovers(rows: list[LoanRow]) -> list[Handover]:
    """Finds the handovers among the loans of one kind that hold more than one open loan.

    A handover is what ``slip.same_handover`` calls one: one day, one person who issued and the
    same recipient; the rows already share the recipient, but a member's stored name may differ
    between loans, so it is part of the key, as there.

    :param rows: Open loans of one person in one kind.
    :return: Handovers worth a button of their own.
    """
    found: dict[tuple[object, ...], list[Loan]] = {}
    for row in rows:
        loan = row.loan
        key = (loan.issued_on, loan.issued_by_id, loan.recipient_name, loan.recipient_contact)
        found.setdefault(key, []).append(loan)
    return sorted(
        (
            Handover(anchor_id=loans[0].id, issued_on=loans[0].issued_on, count=len(loans))
            for loans in found.values()
            if len(loans) > 1
        ),
        key=lambda handover: handover.issued_on,
    )


def person_loans(db: Session, ctx: GroupContext, person: Recipient) -> tuple[list[KindLoans], int]:
    """Lists the open loans of one person, per kind the user may lend.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The person.
    :return: Sections in registry order (kinds without a loan left out) and the number of all
        open loans of the person; at most ``MAX_PERSON_LOANS`` are listed.
    """
    rows, total = group_loans(db, ctx, person=person.where(), limit=MAX_PERSON_LOANS)
    sections = []
    for kind in loan_kinds(ctx):
        mine = [row for row in rows if row.kind.key == kind.key]
        if mine:
            sections.append(KindLoans(kind, mine, _handovers(mine)))
    return sections, total
