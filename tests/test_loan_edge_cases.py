# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loans of a set and of a retired item: who the loan really belongs to (#1077).

All people are invented.
"""

from sqlalchemy.orm import Session

from tests.factories import add_member, make_inventory_item, make_user
from tests.register_link_helpers import make_club, make_person
from tutti.access import load_group_context
from tutti.clock import today
from tutti.loans.service import companion_loans, issue_companions, issue_loan, return_loan
from tutti.models import Role
from tutti.modules.inventar import sets
from tutti.modules.inventar.loans import LOAN_KIND
from tutti.modules.inventar.service import retire_item


def test_parts_of_a_set_go_to_the_chosen_member(db_session: Session) -> None:
    """Two members share a name; the case follows the trombone to the chosen one."""
    (group,) = make_club(db_session, "beispiel")
    keeper = make_user(db_session, "Iris Wart")
    add_member(db_session, group, keeper, Role.EDITOR)
    add_member(db_session, group, make_user(db_session, "Max Muster"))
    chosen = add_member(db_session, group, make_user(db_session, "Max Muster"))
    main = make_inventory_item(db_session, group, "Posaune")
    sets.add_part(db_session, main, make_inventory_item(db_session, group, "Koffer"))
    db_session.commit()
    ctx = load_group_context("beispiel", keeper, db_session)

    loan = issue_loan(db_session, ctx, LOAN_KIND, main.id, recipient="", membership_id=chosen.id)
    parts, skipped = issue_companions(db_session, ctx, LOAN_KIND, loan)

    assert not skipped
    assert [part.recipient_membership_id for part in parts] == [chosen.id]
    assert len(companion_loans(db_session, ctx, LOAN_KIND, loan)) == 1


def test_a_retired_item_no_longer_points_at_a_person_of_the_card_index(
    db_session: Session,
) -> None:
    """Name and contact go, and so does the id that would still tell who it was."""
    (group,) = make_club(db_session, "beispiel")
    keeper = make_user(db_session, "Iris Wart")
    add_member(db_session, group, keeper, Role.EDITOR)
    person = make_person(db_session, group.account, "5", "Muster")
    item = make_inventory_item(db_session, group, "Posaune")
    db_session.commit()
    ctx = load_group_context("beispiel", keeper, db_session)
    loan = issue_loan(
        db_session, ctx, LOAN_KIND, item.id, recipient="", register_person_id=person.id
    )
    assert loan.recipient_register_person_id == person.id
    return_loan(db_session, ctx, loan)
    retire_item(db_session, item, today(), "defekt")
    db_session.commit()

    db_session.refresh(loan)
    assert loan.recipient_register_person_id is None
