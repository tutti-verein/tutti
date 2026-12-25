# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the load-test seed for the Inventarwart, seeded once for the module (#781).

The tests on loans, slips, confirmations, reports and the number of items read one seed of the
size ``KEEPER`` instead of each seeding a database of its own, which took 6 to 12 s apiece. Every
test runs in a savepoint inside the transaction of the module, see ``tests/conftest.py``. Other
sizes and an empty database stay in ``tests/test_loadtest.py``.
"""

from pathlib import Path

import pytest
from sqlalchemy import Connection, func, select
from sqlalchemy.orm import Session

from tests.conftest import build_settings, module_data_session, settings_with_copied_files
from tutti.access import load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.loadtest.identities import identity
from tutti.loadtest.seed import OUTSIDE_ITEMS, OUTSIDE_RECIPIENTS, SeedSize, seed
from tutti.loans.people import Recipient, person_loans, recipients
from tutti.loans.service import loan_kinds, own_loan_kinds
from tutti.loans.statement import build_statement
from tutti.loans.terms import terms_for
from tutti.models import (
    Group,
    InventoryItem,
    InventoryMaintenance,
    Loan,
    MaintenanceKind,
    MaintenanceStatus,
    Membership,
    ReportKind,
    User,
)
from tutti.modules.inventar.service import ITEM_LOAN_KIND

# Enough items that some were never lent, as in a real run. The largest size any of the tests
# had before they shared one seed (items=150), so none of them sees less than it did
KEEPER = SeedSize(groups=1, members=3, score_sets=0, parts=1, bookings=0, items=150, repertoire=0)

# Every test starts with the seed of the module, see the docstring of the module
pytestmark = [
    pytest.mark.module_data,
    pytest.mark.xdist_group("test_loadtest_keeper_seed"),
    pytest.mark.usefixtures("module_seed"),
]


@pytest.fixture(scope="module")
def module_seed(
    module_db_connection: Connection, database_url: str, tmp_path_factory: pytest.TempPathFactory
) -> tuple[dict, Path]:
    """Seeds the size ``KEEPER`` once for the module, in its transaction (#781).

    :param module_db_connection: Connection of the module, its transaction holds the seed.
    :param database_url: URL of the test database.
    :param tmp_path_factory: Factory for the data directory of the seeded files.
    :return: What the seed writes to data.json, and the directory of its files.
    """
    data_dir = tmp_path_factory.mktemp("loadtest-keeper")
    with module_data_session(module_db_connection) as session:
        data = seed(session, build_settings(database_url, data_dir), KEEPER)
    return data, data_dir


@pytest.fixture
def settings(module_seed: tuple[dict, Path], database_url: str, tmp_path: Path) -> Settings:
    """Settings of the test, with a copy of the seeded files.

    :param module_seed: The seed of the module.
    :param database_url: URL of the test database.
    :param tmp_path: Temporary directory of the test.
    :return: Settings whose data directory holds the seeded files.
    """
    return settings_with_copied_files(database_url, module_seed[1], tmp_path)


def test_seed_gives_the_keeper_people_with_open_loans(
    db_session: Session, settings: Settings
) -> None:
    """The overview "Nach Person" of the Inventarwart lists members and outside recipients (#433).

    Locust opens the overview and the page of a member or, through the anchor loan, of a
    recipient without an account, web and API alike.
    """
    size = KEEPER
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    keeper = db_session.scalar(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.group_id == group.id, User.email == identity(1, size.members).email)
    )
    ctx = load_group_context(group.slug, keeper, db_session)

    rows, total = recipients(db_session, ctx)
    members = [row for row in rows if row.recipient.membership_id is not None]
    outside = {
        (row.recipient.name, row.recipient.contact): row
        for row in rows
        if row.recipient.membership_id is None
    }

    assert total == len(rows) > len(OUTSIDE_RECIPIENTS)
    assert members
    assert set(outside) == set(OUTSIDE_RECIPIENTS)
    for row in [members[0], *outside.values()]:
        sections, count = person_loans(db_session, ctx, row.recipient)
        assert count == row.open == sum(len(section.rows) for section in sections)
    assert all(row.open == OUTSIDE_ITEMS for row in outside.values())
    assert all("/loans/people/loans/" in row.path for row in outside.values())


def test_seed_gives_combined_slips_to_the_keeper_and_of_the_keeper(
    db_session: Session, settings: Settings
) -> None:
    """Locust prints the combined slip of a person and of the Inventarwart's own loans (#434)."""
    size = KEEPER
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    keeper = db_session.scalar(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.group_id == group.id, User.email == identity(1, size.members).email)
    )
    ctx = load_group_context(group.slug, keeper, db_session)
    store = file_store(settings)
    rows, _total = recipients(db_session, ctx)

    for row in rows:
        statement = build_statement(db_session, ctx, store, row.recipient, loan_kinds(ctx))
        assert statement.count == row.open
    own = build_statement(
        db_session, ctx, store, Recipient.of_membership(ctx.membership), own_loan_kinds(ctx)
    )
    assert own.count > 0


def test_seed_issues_items_to_the_keeper_and_confirms_part_of_the_issues(
    db_session: Session, settings: Settings
) -> None:
    """The Inventarwart has own equipment, part of the issues is confirmed, part is not (#421)."""
    size = KEEPER
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    keeper = db_session.scalar(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id, User.email == identity(1, size.members).email)
    )

    loans = db_session.scalars(
        select(Loan).where(Loan.group_id == group.id, Loan.kind == ITEM_LOAN_KIND)
    ).all()

    assert len([loan for loan in loans if loan.recipient_membership_id == keeper.id]) >= 3
    states = {loan.confirmed_at is not None for loan in loans}
    assert states == {True, False}
    terms = terms_for(db_session, group)
    for loan in loans:
        if loan.confirmed_at is not None and terms:
            assert loan.confirmed_terms in terms.values()
        elif loan.confirmed_at is not None:
            assert loan.confirmed_terms is None


def test_seed_lets_members_report_damage_or_loss_of_part_of_their_items(
    db_session: Session, settings: Settings
) -> None:
    """Part of the items issued to members carry an open report of their member (#425)."""
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))

    reports = db_session.scalars(
        select(InventoryMaintenance).where(
            InventoryMaintenance.group_id == group.id,
            InventoryMaintenance.report_kind.is_not(None),
        )
    ).all()
    holders = {
        loan.object_id: loan.recipient_membership_id
        for loan in db_session.scalars(
            select(Loan).where(Loan.group_id == group.id, Loan.returned_on.is_(None))
        )
    }

    assert reports
    for record in reports:
        assert record.kind == MaintenanceKind.REPAIR
        assert record.status == MaintenanceStatus.OPEN
        assert record.reported_by_membership_id == holders[record.item_id]
        assert record.reported_on <= today()
    assert {record.report_kind for record in reports} <= {ReportKind.DAMAGE, ReportKind.LOSS}


def test_seed_creates_exactly_the_wanted_items(db_session: Session, settings: Settings) -> None:
    """Rounding the shares of the areas loses no item."""
    size = KEEPER

    # The reserved parts (#435) and the stocks (#483) of Locust come on top
    total = db_session.scalar(select(func.count()).select_from(InventoryItem))
    assert total == size.items + size.reserved + size.stocks


def test_seed_writes_the_card_index_of_the_keeper_group(db_session: Session) -> None:
    """The size with few members still writes ``register`` people for the account (#709)."""
    from tutti.models import RegisterPerson

    total = db_session.scalar(select(func.count()).select_from(RegisterPerson))

    assert total == KEEPER.register
