# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the module switch hook and the table export of the member records (#709, #728).

Switching the module on creates the default value lists of the club once, in every way of
switching (``switch_modules``); the export of a group holds the card index of its whole account.
"""

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_user
from tutti.groups.accounts import create_account
from tutti.groups.module_export import export_rights
from tutti.groups.table_export import restrict
from tutti.models import (
    RegisterAreaPeriod,
    RegisterContact,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder.access import FEES, WRITE
from tutti.modules.mitglieder.table_export import TABLE_SCHEMAS, register_tables


def count_values(db: Session, account_id: object, kind: ValueKind) -> int:
    """Counts the values of one list of an account.

    :param db: Database session.
    :param account_id: Id of the account.
    :param kind: The list.
    :return: Number of values.
    """
    return db.scalar(
        select(func.count())
        .select_from(RegisterValue)
        .where(RegisterValue.account_id == account_id, RegisterValue.kind == kind)
    )


def test_switching_on_creates_the_defaults_once(db_session: Session) -> None:
    group = make_group(db_session, "eins")
    other = make_group(db_session, "zwei", account=group.account)
    assert count_values(db_session, group.account_id, ValueKind.STATUS) == 0

    assert switch_modules(db_session, group, {"mitglieder"}) == ["mitglieder"]
    statuses = count_values(db_session, group.account_id, ValueKind.STATUS)
    areas = count_values(db_session, group.account_id, ValueKind.AREA)
    assert statuses > 0
    assert count_values(db_session, group.account_id, ValueKind.FUNCTION) > 0
    # One area per group of the account, linked to the group
    linked = set(
        db_session.scalars(
            select(RegisterValue.group_id).where(
                RegisterValue.account_id == group.account_id, RegisterValue.group_id.is_not(None)
            )
        )
    )
    assert linked == {group.id, other.id}

    # No change: no second run; real second switch-on in another group adds nothing either
    assert switch_modules(db_session, group, {"mitglieder"}) == []
    assert switch_modules(db_session, other, {"mitglieder"}) == ["mitglieder"]
    assert count_values(db_session, group.account_id, ValueKind.STATUS) == statuses
    assert count_values(db_session, group.account_id, ValueKind.AREA) == areas

    # Off and on again leaves the lists alone
    switch_modules(db_session, group, set())
    assert group.enabled_modules == []
    assert switch_modules(db_session, group, {"mitglieder"}) == ["mitglieder"]
    assert count_values(db_session, group.account_id, ValueKind.STATUS) == statuses


def test_the_export_holds_the_whole_card_index_of_the_account(db_session: Session) -> None:
    group = make_group(db_session, "eins")
    other = make_group(db_session, "zwei", account=group.account)
    stranger = make_group(
        db_session,
        "fremd",
        account=create_account(db_session, "Fremd", [make_user(db_session, "Chef")]),
    )
    switch_modules(db_session, group, {"mitglieder"})
    status = db_session.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == group.account_id, RegisterValue.kind == ValueKind.STATUS
        )
    ).first()
    area = db_session.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == group.account_id, RegisterValue.group_id == other.id
        )
    ).one()
    person = RegisterPerson(
        account_id=group.account_id,
        member_number="7",
        first_name="Erika",
        last_name="Muster",
        birth_date=date(1980, 2, 3),
        memo="Notiz",
    )
    db_session.add(person)
    db_session.flush()
    db_session.add_all(
        [
            RegisterContact(person_id=person.id, kind="email", value="erika@example.org"),
            RegisterStatusPeriod(
                person_id=person.id, value_id=status.id, valid_from=date(2020, 1, 1)
            ),
            RegisterAreaPeriod(person_id=person.id, value_id=area.id, valid_from=date(2020, 1, 1)),
        ]
    )
    db_session.commit()

    tables = {t.name: t for t in register_tables(db_session, other).tables}
    assert set(tables) == {schema.name for schema in TABLE_SCHEMAS}
    people = tables["register_people"].rows
    assert [(p["member_number"], p["last_name"], p["memo"]) for p in people] == [
        ("7", "Muster", "Notiz")
    ]
    assert people[0]["birth_date"] == date(1980, 2, 3)
    assert tables["register_contacts"].rows[0]["person_name"] == "Erika Muster"
    assert tables["register_status_periods"].rows[0]["value_name"] == status.name
    assert tables["register_area_periods"].rows[0]["value_name"] == area.name
    assert {row["group_name"] for row in tables["register_values"].rows} >= {other.name}

    # Another account sees none of it
    assert register_tables(db_session, stranger).tables[1].rows == []


def test_module_export_hides_the_memo_without_the_right_to_edit(db_session: Session) -> None:
    group = make_group(db_session, "eins")
    switch_modules(db_session, group, {"mitglieder"})
    db_session.add(RegisterPerson(account_id=group.account_id, member_number="1", memo="geheim"))
    db_session.flush()
    tables = register_tables(db_session, group)

    without = restrict(tables, lambda right: right != WRITE)
    with_right = restrict(tables, lambda right: True)

    assert "memo" not in {c.key for c in without.tables[1].columns}
    assert "memo" not in without.tables[1].rows[0]
    assert "memo" in {c.key for c in with_right.tables[1].columns}
    assert with_right.tables[1].rows[0]["memo"] == "geheim"


def test_taken_area_names_do_not_break_the_switch_on(db_session: Session) -> None:
    group = make_group(db_session, "eins")
    same = make_group(db_session, "zwei", account=group.account)
    third = make_group(db_session, "drei", account=group.account)
    group.name, same.name, third.name = "Chor", "Chor", "Förderverein"
    db_session.flush()

    switch_modules(db_session, group, {"mitglieder"})

    names = list(
        db_session.scalars(
            select(RegisterValue.name).where(
                RegisterValue.account_id == group.account_id, RegisterValue.kind == ValueKind.AREA
            )
        )
    )
    assert sorted(names) == sorted(["Chor", "Chor (2)", "Förderverein", "Pausiert"])


def test_a_later_group_gets_its_area_on_switch_on(db_session: Session) -> None:
    group = make_group(db_session, "eins")
    switch_modules(db_session, group, {"mitglieder"})
    areas = count_values(db_session, group.account_id, ValueKind.AREA)

    # A group that joins the account later gets an area when the module goes on there
    later = make_group(db_session, "drei", account=group.account)
    assert switch_modules(db_session, later, {"mitglieder"}) == ["mitglieder"]
    assert count_values(db_session, group.account_id, ValueKind.AREA) == areas + 1
    area = db_session.scalar(select(RegisterValue).where(RegisterValue.group_id == later.id))
    assert area is not None and area.kind == ValueKind.AREA


def test_export_rights_name_every_right_the_tables_ask_for() -> None:
    """Every right a table asks for is named in the export rights, or it is never stored (#945)."""
    asked = {schema.requires for schema in TABLE_SCHEMAS if schema.requires}
    asked |= {
        column.requires for schema in TABLE_SCHEMAS for column in schema.columns if column.requires
    }

    assert asked
    assert asked <= set(export_rights("mitglieder"))
    assert FEES in export_rights("mitglieder")


def test_module_export_holds_fee_and_bank_tables_only_with_the_fees_right(
    db_session: Session,
) -> None:
    group = make_group(db_session, "eins")
    switch_modules(db_session, group, {"mitglieder"})
    tables = register_tables(db_session, group)
    fee_tables = {schema.name for schema in TABLE_SCHEMAS if schema.requires == FEES}

    without = {table.name for table in restrict(tables, lambda right: right != FEES).tables}
    with_right = {table.name for table in restrict(tables, lambda right: True).tables}

    assert fee_tables
    assert not fee_tables & without
    assert fee_tables <= with_right


def test_the_export_carries_the_files_and_restricts_them(db_session: Session) -> None:
    """Portrait, certificate and proof are files of the export, their path is in the cell (#726)."""
    from tutti.models import RegisterPersonQualification

    group = make_group(db_session, "dateien")
    switch_modules(db_session, group, {"mitglieder"})
    person = RegisterPerson(
        account_id=group.account_id, member_number="1", photo_key="register/a/foto.jpg"
    )
    db_session.add(person)
    db_session.flush()
    values = {
        (v.kind): v
        for v in db_session.scalars(
            select(RegisterValue).where(RegisterValue.account_id == group.account_id)
        )
    }
    kind = values[ValueKind.QUALIFICATION]
    db_session.add(
        RegisterPersonQualification(
            account_id=group.account_id,
            person_id=person.id,
            kind_value_id=kind.id,
            obtained_on=date(2024, 1, 1),
            proof_key="register/a/proof.pdf",
            proof_name="Kurs",
        )
    )
    db_session.flush()

    tables = register_tables(db_session, group)

    by_name = {t.name: t for t in tables.tables}
    photo = by_name["register_people"].rows[0]["photo_file"]
    proof = by_name["register_qualifications"].rows[0]["proof_file"]
    assert photo.startswith("mitglieder/photos/") and photo.endswith(".jpg")
    assert proof.startswith("mitglieder/proofs/") and proof.endswith("Kurs.pdf")
    assert {f.key for f in tables.files} == {"register/a/foto.jpg", "register/a/proof.pdf"}

    plain = restrict(tables, lambda right: right != WRITE)
    assert plain.files == []
    assert "photo_file" not in {c.key for c in plain.tables[1].columns}
