# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for runs of the demo seed that need an empty database or a broken step.

``tests/test_seed.py`` checks the seeded data, built once for its module; these tests run the seed
themselves (#564).
"""

from datetime import date

import pytest
from pydantic import SecretStr
from sqlalchemy import ColumnElement, Table, func, select
from sqlalchemy.orm import Session

from tests.accounting_helpers import make_books
from tests.factories import make_group, make_user
from tests.test_seed import count
from tutti import data_crypto
from tutti.clock import now
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.accounts import default_account
from tutti.groups.roles import standard_role
from tutti.models import (
    AccountingCostCenter,
    Base,
    ConsentKind,
    Group,
    ImportJob,
    ImportJobStatus,
    Membership,
    Piece,
    PlanningCashLine,
    PlanningCashRegister,
    RegisterBankAccount,
    RegisterConsent,
    RegisterFeeKind,
    RegisterField,
    RegisterHonour,
    RegisterPerson,
    RegisterSettings,
    RegisterValue,
    Role,
    ScoreSet,
)
from tutti.modules.mitglieder.erasure import retention
from tutti.modules.mitglieder.register import ensure_default_values
from tutti.seed import GROUPS, seed
from tutti.seed.mitglieder import FAMILY, PEOPLE


@pytest.fixture
def empty_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lets the seed create each group without its content: the group row and nothing else.

    For the tests of which groups and which pieces ``seed`` creates. Building the content of all
    three groups took 20 s per test and proves nothing about that choice (#781); the content is
    checked once in ``tests/test_seed.py``.

    :param monkeypatch: Replaces ``seed_group``, ``seed_cash_registers`` and ``try_import`` in
        ``tutti.seed``.
    """

    def empty_group(
        db: Session, settings: Settings, slug: str, name: str, pieces: list[Piece], number: int
    ) -> Group:
        """Creates only the group, like ``seed_group`` returns it.

        :param db: Database session.
        :param settings: Unused.
        :param slug: Slug of the new group.
        :param name: Display name of the new group.
        :param pieces: Unused.
        :param number: Unused.
        :return: The new group.
        """
        return make_group(db, slug, name)

    monkeypatch.setattr("tutti.seed.seed_group", empty_group)
    # Without members nobody could count a cash register (#698)
    monkeypatch.setattr("tutti.seed.seed_cash_registers", lambda *args: None)
    # The import of the full groups has nothing to import into an empty group
    monkeypatch.setattr("tutti.seed.try_import", lambda *args, **kwargs: None)


def only_group(monkeypatch: pytest.MonkeyPatch, slug: str) -> None:
    """Lets the seed know only one of its groups, so a test builds one group's content, not three.

    The failure tests need real content (files, an import job) but not all three groups (#781).

    :param monkeypatch: Replaces ``GROUPS`` in ``tutti.seed``.
    :param slug: Slug of the group that remains.
    """
    monkeypatch.setattr("tutti.seed.GROUPS", [group for group in GROUPS if group[0] == slug])


@pytest.mark.usefixtures("empty_groups")
def test_seed_only_adds_missing_groups(db_session: Session, settings: Settings) -> None:
    """An existing group is skipped, the German and the English pieces are created once."""
    make_group(db_session, "musterhausen", "Brassband Musterhausen")

    assert seed(db_session, settings) == 2
    assert count(db_session, Piece) == 10


@pytest.mark.usefixtures("empty_groups")
def test_seed_creates_pieces_only_in_the_languages_it_needs(
    db_session: Session, settings: Settings
) -> None:
    """With only a German group missing, no English pieces are created (#576)."""
    make_group(db_session, "musterhausen", "Brassband Musterhausen")
    make_group(db_session, "exampleton", "Exampleton Community Band")

    assert seed(db_session, settings) == 1
    titles = set(db_session.scalars(select(Piece.title)))
    assert len(titles) == 5
    assert "March of the Rehearsal Rascals" not in titles


def snapshot(db: Session, table: Table, *conditions: ColumnElement[bool]) -> list[tuple]:
    """Reads rows of a table as plain tuples, to compare them before and after a run.

    :param db: Database session.
    :param table: Table to read.
    :param conditions: Which rows.
    :return: The rows by their first column.
    """
    return [tuple(row) for row in db.execute(select(table).where(*conditions).order_by(table.c[0]))]


@pytest.mark.usefixtures("empty_groups")
def test_seed_leaves_the_people_and_settings_of_a_real_card_index_alone(
    db_session: Session, settings: Settings
) -> None:
    """The demo people come beside the people who are there, nobody else gets demo data (#1026)."""
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    club = make_group(db_session, "kapelle", "Stadtkapelle Beispielstadt")
    club.enabled_modules = [key for key in club.enabled_modules if key != "mitglieder"]
    account = default_account(db_session)
    assert club.account_id == account.id
    # A namesake of a demo person shows that the address decides, not the name
    real = [
        RegisterPerson(
            account_id=account.id,
            # Numbers are free text and may be larger than an integer of the database
            member_number=member_number,
            first_name=first,
            last_name=last,
            street="Echtgasse 1",
            city="Beispielstadt",
            birth_date=date(1980, 5, number),
        )
        for number, (member_number, first, last) in enumerate(
            (("A12", "Erika", "Vorhanden"), ("4000000000", "Clara", "Probe")), 1
        )
    ]
    db_session.add_all(real)
    db_session.flush()
    db_session.add(
        RegisterConsent(
            person_id=real[0].id,
            kind=ConsentKind.BIRTHDAY,
            granted=True,
            changed_at=now(),
        )
    )
    # A login with a membership, a function with a role of the club and a renamed relation
    user = make_user(db_session, "Erika Vorhanden")
    db_session.add(Membership(user_id=user.id, group_id=club.id))
    real[0].user_id = user.id
    ensure_default_values(db_session, account)
    named = {value.name: value for value in db_session.scalars(select(RegisterValue))}
    named["Kassier(in)"].role_id = standard_role(db_session, club.id, Role.MEMBER).id
    named["Elternteil"].name = "Vater oder Mutter"
    db_session.flush()
    ids = [person.id for person in real]
    values = RegisterValue.__table__
    value_ids = [value.id for value in named.values()]
    lists = snapshot(db_session, values, values.c.id.in_(value_ids))
    memberships = Membership.__table__
    member = snapshot(db_session, memberships, memberships.c.user_id == user.id)
    modules = list(club.enabled_modules)
    people = RegisterPerson.__table__
    before = snapshot(db_session, people, people.c.id.in_(ids))
    left_months = retention(db_session, account.id).left_months

    assert seed(db_session, settings) == 3

    db_session.expire_all()
    assert snapshot(db_session, people, people.c.id.in_(ids)) == before
    assert snapshot(db_session, values, values.c.id.in_(value_ids)) == lists
    assert snapshot(db_session, memberships, memberships.c.user_id == user.id) == member
    assert db_session.get(Group, club.id).enabled_modules == modules
    assert retention(db_session, account.id).left_months == left_months
    # Every table that names a person: the real ones have only the consent from above
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            if not any(key.column is people.c.id for key in column.foreign_keys):
                continue
            rows = db_session.scalar(select(func.count()).select_from(table).where(column.in_(ids)))
            assert rows == (1 if table.name == RegisterConsent.__tablename__ else 0), table.name
    # Nothing that counts for the whole club
    for model in (RegisterField, RegisterFeeKind, RegisterHonour, RegisterSettings):
        assert count(db_session, model) == 0, model.__name__
    # The demo people are complete, with their bank data
    demo = {
        (person.first_name, person.last_name, person.street)
        for person in db_session.scalars(
            select(RegisterPerson).where(RegisterPerson.id.not_in(ids))
        )
    }
    assert demo == {(each.first_name, each.last_name, each.street) for each in PEOPLE} | {
        (first, last, street) for first, last, street, _city in FAMILY
    }
    assert count(db_session, RegisterBankAccount) > 0

    # Again beside them, after one of the demo groups is gone
    everyone = count(db_session, RegisterPerson)
    db_session.delete(db_session.scalars(select(Group).where(Group.slug == "exampleton")).one())
    db_session.flush()
    assert seed(db_session, settings) == 1
    assert count(db_session, RegisterPerson) == everyone
    assert snapshot(db_session, people, people.c.id.in_(ids)) == before


@pytest.mark.usefixtures("empty_groups")
def test_second_seed_run_leaves_the_demo_people_alone(
    db_session: Session, settings: Settings
) -> None:
    """A group that is added later brings no second set of demo people (#1026)."""
    assert seed(db_session, settings) == 3
    tables = [table for table in Base.metadata.sorted_tables if table.name.startswith("register_")]
    db_session.delete(db_session.scalars(select(Group).where(Group.slug == "exampleton")).one())
    db_session.flush()
    before = {table.name: count(db_session, table) for table in tables}

    assert seed(db_session, settings) == 1

    after = {table.name: count(db_session, table) for table in tables}
    # The new group is a new area, everything else stays
    before["register_values"] += 1
    assert after == before


@pytest.mark.parametrize("keeps_books", [True, False])
def test_seed_leaves_the_books_of_a_real_club_alone(
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    keeps_books: bool,
) -> None:
    """No demo books, no proposals from demo purchases, no accounts at demo registers (#1142)."""
    only_group(monkeypatch, "beispielstadt")
    monkeypatch.setattr("tutti.seed.try_import", lambda *args: None)
    if keeps_books:
        make_books(db_session, settings, "kapelle")
    else:
        make_group(db_session, "kapelle", "Stadtkapelle Beispielstadt")
    tables = [table for table in Base.metadata.sorted_tables if table.name.startswith("accounting")]
    assert len(tables) > 10
    # Which group leads the books, else the module would be taken for the real club
    tables.append(Base.metadata.tables["account_module_groups"])
    before = {table.name: snapshot(db_session, table) for table in tables}

    assert seed(db_session, settings) == 1

    demo = db_session.scalars(select(Group).where(Group.slug == "beispielstadt")).one()
    # Every group of a club with books gets its cost center (center_events.py), the demo one too
    centers = AccountingCostCenter.__table__
    own = db_session.scalars(select(centers.c.id).where(centers.c.group_id == demo.id)).all()
    assert len(own) == int(keeps_books)
    after = {table.name: snapshot(db_session, table) for table in tables}
    after[centers.name] = [row for row in after[centers.name] if row[0] not in own]
    assert after == before
    assert "buchhaltung" not in demo.enabled_modules
    assert count(db_session, PlanningCashRegister) > 0
    accounts = select(PlanningCashLine.ledger_account_id)
    assert set(db_session.scalars(accounts)) == {None}
    assert set(db_session.scalars(select(PlanningCashRegister.money_account_id))) == {None}


def test_failed_seed_leaves_no_half_demo(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure late in the seed rolls everything back and removes the files it wrote."""
    only_group(monkeypatch, "musterhausen")

    def broken(*args: object, **kwargs: object) -> None:
        """Fails like an unexpected error after the files are written."""
        raise RuntimeError("kaputt")

    monkeypatch.setattr("tutti.seed.seed_history", broken)

    with pytest.raises(RuntimeError):
        seed(db_session, settings)

    assert count(db_session, Group) == 0
    assert count(db_session, ScoreSet) == 0
    assert not any(path.is_file() for path in settings.data_dir.rglob("*.pdf"))


@pytest.mark.usefixtures("empty_groups")
def test_failed_seed_removes_the_files_of_every_new_group(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The files of all groups created so far go, not only those of the failing one."""
    store = file_store(settings)
    group_ids: list[object] = []

    def group_with_file(
        db: Session, settings: Settings, slug: str, name: str, pieces: list[Piece], number: int
    ) -> Group:
        """Creates the group and writes one file below its id, like the real seed does."""
        group = make_group(db, slug, name)
        group_ids.append(group.id)
        staged = settings.data_dir / f"staged-{slug}"
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"%PDF-1.4 demo")
        store.save(f"{group.id}/part.pdf", staged)
        return group

    def broken(*args: object, **kwargs: object) -> None:
        """Fails after both groups wrote their files."""
        raise RuntimeError("kaputt")

    monkeypatch.setattr("tutti.seed.seed_group", group_with_file)
    monkeypatch.setattr("tutti.seed.seed_history", broken)

    with pytest.raises(RuntimeError):
        seed(db_session, settings)

    assert len(group_ids) == 3
    # ``make_group`` commits, so only the files show what the seed cleaned up
    assert not any(path.is_file() for path in settings.data_dir.rglob("part.pdf"))


def test_failed_import_keeps_the_rest_of_the_demo(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sample import is optional: it ends as failed, the group is there."""
    only_group(monkeypatch, "beispielstadt")

    def broken(*args: object, **kwargs: object) -> None:
        """Fails like an unreadable PDF."""
        raise RuntimeError("kaputt")

    monkeypatch.setattr("tutti.seed.importer.process_job", broken)

    assert seed(db_session, settings) == 1
    jobs = db_session.scalars(select(ImportJob)).all()
    # Beispielstadt gets an import job (Exampleton too, in the full demo)
    assert len(jobs) == 1
    assert {job.status for job in jobs} == {ImportJobStatus.FAILED}
    # Five demo sets and the big one of the concert band (#904)
    assert count(db_session, ScoreSet) == 6
