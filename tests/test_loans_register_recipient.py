# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of loans to people of the member records (#721).

A person of the records without a login (a child of the youth band) can get an object: chosen
by id, or typed when exactly one person has that name. The loan keeps the name, shows on the
master sheet of the person, is refused for people of another club and while the module is off,
and the suggestions of the recipient field offer the records. All people are invented.
"""

import uuid

import pytest
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_user
from tutti.access import GroupContext, all_permission_keys
from tutti.clock import today
from tutti.groups.accounts import create_account
from tutti.history.anonymous import ANONYMOUS
from tutti.loans.people import Recipient, person_loans, recipients
from tutti.loans.service import LoanError, anonymise_objects, issue_loan, recipient_suggestions
from tutti.models import Group, Loan, RecipientKind, RegisterPerson, Role
from tutti.modules import switch_modules
from tutti.modules.noten.loans import LOAN_KIND


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the member records switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    switch_modules(db_session, created, {"noten", "mitglieder"})
    db_session.commit()
    return created


def person(db: Session, group: Group, first: str, last: str, number: str) -> RegisterPerson:
    """Stores a person of the records without a login.

    :param db: Database session.
    :param group: A group of the club.
    :param first: First name.
    :param last: Last name.
    :param number: Member number.
    :return: The person.
    """
    found = RegisterPerson(
        account_id=group.account_id, member_number=number, first_name=first, last_name=last
    )
    db.add(found)
    db.commit()
    return found


def context(db: Session, group: Group) -> GroupContext:
    """Builds the context of a board member.

    :param db: Database session.
    :param group: The group.
    :return: The context.
    """
    user = make_user(db, "Vera Vorstand")
    member = add_member(db, group, user, Role.MEMBER, extra_roles=("board",))
    return GroupContext(group, user, member, all_permission_keys())


def test_a_child_without_login_gets_an_object_by_id_and_by_name(
    db_session: Session, group: Group
) -> None:
    """By id and by a unique typed name the loan goes to the record and lists on the person."""
    ctx = context(db_session, group)
    child = person(db_session, group, "Lena", "Klein", "1")
    person(db_session, group, "Tom", "Doppelt", "2")
    person(db_session, group, "Tom", "Doppelt", "3")
    first = make_score_set(db_session, group, "Marsch")
    second = make_score_set(db_session, group, "Walzer")
    third = make_score_set(db_session, group, "Polka")

    by_id = issue_loan(
        db_session, ctx, LOAN_KIND, first.id, recipient="", register_person_id=child.id
    )
    by_name = issue_loan(db_session, ctx, LOAN_KIND, second.id, recipient="lena  klein")
    ambiguous = issue_loan(db_session, ctx, LOAN_KIND, third.id, recipient="Tom Doppelt")
    db_session.commit()
    sections, total = person_loans(
        db_session, ctx, Recipient.of_register_person(child.id, "Lena Klein")
    )

    assert by_id.recipient_kind == RecipientKind.REGISTER and by_id.recipient_name == "Lena Klein"
    assert by_name.recipient_register_person_id == child.id
    assert ambiguous.recipient_kind == RecipientKind.TEXT
    assert total == 2 and len(sections) == 1
    assert "Lena Klein" in [
        each.value for each in recipient_suggestions(db_session, group, "lena", 10, True)
    ]


def test_somebody_whose_data_were_erased_is_not_offered(db_session: Session, group: Group) -> None:
    """The name stays as a chronicle, nothing new is written next to it (#1152)."""
    person(db_session, group, "Lena", "Klein", "1").erased_on = today()
    person(db_session, group, "Lena", "Gross", "2")
    db_session.commit()

    offered = recipient_suggestions(db_session, group, "lena", 10, True)

    assert [each.value for each in offered] == ["Lena Gross"]


def test_foreign_people_and_a_switched_off_module_are_refused(
    db_session: Session, group: Group
) -> None:
    """Another club's person and the module off give one neutral error."""
    ctx = context(db_session, group)
    other = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "X")]),
    )
    switch_modules(db_session, other, {"mitglieder"})
    stranger = person(db_session, other, "Fremde", "Person", "1")
    own = person(db_session, group, "Lena", "Klein", "2")
    item = make_score_set(db_session, group, "Marsch")

    with pytest.raises(LoanError):
        issue_loan(
            db_session, ctx, LOAN_KIND, item.id, recipient="", register_person_id=stranger.id
        )
    switch_modules(db_session, group, {"noten"})
    db_session.commit()
    with pytest.raises(LoanError):
        issue_loan(db_session, ctx, LOAN_KIND, item.id, recipient="", register_person_id=own.id)
    offered = recipient_suggestions(db_session, group, "lena", 10, True)
    typed = issue_loan(db_session, ctx, LOAN_KIND, item.id, recipient="Lena Klein")

    assert typed.recipient_kind == RecipientKind.TEXT
    assert all(each.value != "Lena Klein" for each in offered)


def test_without_the_right_to_read_the_records_nothing_is_offered_or_matched(
    db_session: Session, group: Group
) -> None:
    """A lender without ``mitglieder.lesen`` neither gets suggestions nor a typed match."""
    ctx = context(db_session, group)
    person(db_session, group, "Lena", "Klein", "1")
    item = make_score_set(db_session, group, "Marsch")
    plain = GroupContext(group, ctx.user, ctx.membership, {"noten.ausleihen"})

    offered = recipient_suggestions(db_session, group, "lena", 10, False)
    hidden = [each.value for each in recipient_suggestions(db_session, group, "lena", 10)]
    loan = issue_loan(db_session, plain, LOAN_KIND, item.id, recipient="Lena Klein")

    assert loan.recipient_kind == RecipientKind.TEXT and hidden == []
    assert offered == []
    with pytest.raises(LoanError):
        issue_loan(
            db_session, plain, LOAN_KIND, item.id, recipient="", register_person_id=uuid.uuid4()
        )


def test_names_are_removed_with_a_retired_object_and_same_names_stay_apart(
    db_session: Session, group: Group
) -> None:
    """Anonymising an object also covers register recipients; two equal names are two rows."""
    ctx = context(db_session, group)
    first = person(db_session, group, "Lena", "Klein", "1")
    second = person(db_session, group, "Lena", "Klein", "2")
    one = make_score_set(db_session, group, "Marsch")
    two = make_score_set(db_session, group, "Walzer")
    issue_loan(db_session, ctx, LOAN_KIND, one.id, recipient="", register_person_id=first.id)
    issue_loan(db_session, ctx, LOAN_KIND, two.id, recipient="", register_person_id=second.id)
    db_session.commit()

    rows, total = recipients(db_session, ctx)
    anonymise_objects(db_session.connection(), LOAN_KIND.key, [one.id])
    db_session.expire_all()
    names = {loan.recipient_name for loan in db_session.query(Loan).filter_by(object_id=one.id)}

    assert total == 2 and {row.recipient.register_person_id for row in rows} == {
        first.id,
        second.id,
    }
    assert names == {ANONYMOUS}
