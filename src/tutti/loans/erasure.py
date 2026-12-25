# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loans of a person whose data the card index erases (#1152).

An open loan holds the erasure up: the club has to know who has its things. Once everything came
back or was written off, the name on the closed loans and in the history of the objects becomes a
neutral one and the contact goes; when and in which condition an object was out stays. Every module
that lends hands its kinds to ``loan_erasure`` and puts the result into ``ModuleSpec.erasure``.

A person got things as a person of the card index or as a member with their login. When the
membership ends or the login is cut, ``_keep_person`` notes the person on the loan. A loan to a
typed name may have gone to a namesake: such loans are only pointed out, never changed.
"""

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy import ColumnElement, Connection, and_, false, func, or_, select, update
from sqlalchemy.orm import Session

from tutti.disclosure import Subject
from tutti.erasure import ErasureSource, Found, on_lost_tie, shown_details
from tutti.history.anonymous import DELETED_PERSON
from tutti.history.service import forget_former_recipient, forget_recipient
from tutti.i18n import _, format_day, ngettext
from tutti.loans.kinds import LoanKind
from tutti.models import Group, Loan, Membership

OPEN = "loans_open"
RETURNED = "loans_returned"
UNLINKED = "loans_unlinked"


def loans_of(
    account_id: uuid.UUID, person_id: uuid.UUID, user_id: uuid.UUID | None
) -> ColumnElement[bool]:
    """Selects what a person of the card index borrowed from the groups of the club.

    :param account_id: The club.
    :param person_id: The person.
    :param user_id: Their login, ``None`` without one.
    :return: Condition on ``Loan``: lent to the person, or to a membership of the login.
    """
    groups = select(Group.id).where(Group.account_id == account_id)
    memberships = select(Membership.id).where(Membership.user_id == user_id)
    return and_(
        Loan.group_id.in_(groups),
        or_(
            Loan.recipient_register_person_id == person_id,
            Loan.recipient_membership_id.in_(memberships) if user_id is not None else false(),
        ),
    )


def loans_by_name(account_id: uuid.UUID, name: str) -> ColumnElement[bool]:
    """Selects loans nothing links to anybody that went to the name of a person.

    The name has to match as for a birthday of the committee, in any case. It proves nothing.

    :param account_id: The club.
    :param name: First and last name.
    :return: Condition on ``Loan``.
    """
    return and_(
        Loan.group_id.in_(select(Group.id).where(Group.account_id == account_id)),
        Loan.recipient_membership_id.is_(None),
        Loan.recipient_register_person_id.is_(None),
        func.lower(Loan.recipient_name) == name.lower(),
    )


def lock_noted_loans(db: Session, group: Group) -> None:
    """Locks the loans of the members of a group that note a person, before the group is locked.

    A group that switches the card index on takes its members in. The note of somebody a member was
    linked to before goes then, in all groups of the club (``tutti.erasure.on_lost_tie``).

    :param db: Database session, the locks hold until the commit.
    :param group: The group.
    """
    members = select(Membership.user_id).where(Membership.group_id == group.id)
    theirs = (
        select(Membership.id)
        .join(Group, Group.id == Membership.group_id)
        .where(Group.account_id == group.account_id, Membership.user_id.in_(members))
    )
    db.execute(
        select(Loan.id)
        .where(
            Loan.recipient_membership_id.in_(theirs),
            Loan.recipient_register_person_id.is_not(None),
        )
        .order_by(Loan.id)
        .with_for_update(key_share=True)
    ).all()


def counted(key: str, count: int) -> str:
    """Names a number of loans.

    :param key: ``OPEN``, ``RETURNED`` or ``UNLINKED``.
    :param count: The number.
    :return: Text in the language of the request.
    """
    if key == OPEN:
        text = ngettext("%(count)s offene Ausleihe", "%(count)s offene Ausleihen", count)
    elif key == UNLINKED:
        text = ngettext(
            "%(count)s Ausleihe mit gleichem Namen", "%(count)s Ausleihen mit gleichem Namen", count
        )
    else:
        text = ngettext(
            "%(count)s zurückgegebene Ausleihe", "%(count)s zurückgegebene Ausleihen", count
        )
    return text % {"count": count}


def loan_erasure(kinds: Sequence[LoanKind]) -> ErasureSource:
    """Builds the hook of a module that lends.

    :param kinds: Its kinds of objects.
    :return: The hook for ``ModuleSpec.erasure``.
    """
    by_key = {kind.key: kind for kind in kinds}

    def loans(db: Session, condition: ColumnElement[bool]) -> list[Loan]:
        """Reads loans as they are now.

        :param db: Database session.
        :param condition: Which ones, ``loans_of`` or ``loans_by_name``.
        :return: The loans of the module, the latest first.
        """
        return list(
            db.scalars(
                select(Loan)
                .where(Loan.kind.in_(by_key), condition)
                .order_by(Loan.issued_on.desc(), Loan.id)
                .execution_options(populate_existing=True)
            )
        )

    def find(db: Session, subject: Subject) -> list[Found]:
        """Looks for the loans of a person.

        :param db: Database session.
        :param subject: The person.
        :return: The open and the closed ones, and those with nothing but the name.
        """
        found = loans(db, loans_of(subject.account_id, subject.person_id, subject.user_id))
        named = loans(db, loans_by_name(subject.account_id, subject.name)) if subject.name else []
        still_out = [loan for loan in found if loan.returned_on is None]
        back = [loan for loan in found if loan.returned_on is not None]
        settle = _("Löschen geht erst, wenn alles zurück oder als verloren ausgebucht ist.")
        if _lent_with_module_off(db, still_out, by_key):
            settle += " " + _(
                "Eine der Gruppen hat das Modul ausgeschaltet und muss es dafür wieder einschalten."
            )
        return [
            Found(OPEN, len(still_out), settle, True, details=_named(db, subject, still_out)),
            Found(
                RETURNED,
                len(back),
                _("Statt des Namens steht dort „Gelöschte Person“, der Kontakt wird geleert."),
                details=_named(db, subject, back),
            ),
            Found(
                UNLINKED,
                len(named),
                _(
                    "Der Name ist gleich, eine Verbindung zur Mitgliederkartei gibt es nicht. "
                    "Diese Ausleihen werden nicht automatisch geändert, bitte selbst prüfen."
                ),
                stays=True,
                details=_named(db, subject, named),
            ),
        ]

    def _named(db: Session, subject: Subject, of: Sequence[Loan]) -> tuple[str, ...]:
        """Names the objects the member who asks sees in the lists of their group.

        :param db: Database session.
        :param subject: The person, with the group and the rights of the member.
        :param of: The loans.
        :return: Object and day of issue; empty without the right to lend.
        """
        names = []
        for key, kind in by_key.items():
            if not subject.can(kind.permission):
                continue
            mine = [each for each in of if each.kind == key and each.group_id == subject.group.id]
            objects = kind.describe(db, subject.group.id, {each.object_id for each in mine})
            names.extend(
                _("%(object)s, ausgegeben am %(day)s")
                % {"object": objects[each.object_id].label, "day": format_day(each.issued_on)}
                for each in mine
                if each.object_id in objects
            )
        return shown_details(names, len(of))

    def clear(db: Session, subject: Subject, remove: Collection[str]) -> None:
        """Takes the name and the contact out of the closed loans and out of the history.

        :param db: Database session, the loans and the groups are locked.
        :param subject: The person.
        :param remove: Unused, a loan is never deleted.
        """
        found = loans(db, loans_of(subject.account_id, subject.person_id, subject.user_id))
        for loan in found:
            loan.recipient_name = DELETED_PERSON
            loan.recipient_contact = None
            loan.recipient_membership_id = None
            loan.recipient_register_person_id = None
        forget_recipient(db, {loan.id: loan.object_id for loan in found})
        forget_former_recipient(db, subject.account_id, by_key, subject.person_id)
        db.flush()

    return ErasureSource(find, clear, counted)


def _lent_with_module_off(db: Session, loans: Sequence[Loan], kinds: dict[str, LoanKind]) -> bool:
    """Tells whether a group cannot take something back because it switched the module off.

    :param db: Database session.
    :param loans: Open loans.
    :param kinds: The kinds of the module by key.
    :return: ``True`` when at least one lending group has the module off.
    """
    return any(
        kinds[loan.kind].module not in (db.get_one(Group, loan.group_id).enabled_modules or [])
        for loan in loans
    )


def _keep_person(
    connection: Connection, person_id: uuid.UUID | None, membership_ids: Collection[uuid.UUID]
) -> None:
    """Notes on the loans of a member which person of the card index they went to.

    The database empties the membership of these loans when the member leaves, and a login that was
    cut leads to nobody. Without the note nobody could tell any more whose they were when the data
    of the person are to go.

    :param connection: Connection of the flush.
    :param person_id: The person, ``None`` empties the note.
    :param membership_ids: Memberships of the login.
    """
    connection.execute(
        update(Loan)
        .where(
            Loan.recipient_membership_id.in_(membership_ids),
            Loan.recipient_register_person_id.is_distinct_from(person_id),
        )
        .values(recipient_register_person_id=person_id)
    )


on_lost_tie(_keep_person)
