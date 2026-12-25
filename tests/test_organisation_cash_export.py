# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the cash registers in the exports (#698).

The account export carries a register with its figures, receipt and sheet into a new account, where
broken or invented figures leave it out or open. The export of the module holds registers and their
files only for readers with ``organisation.kasse``.
"""

import copy
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.cash_helpers import FEST, make_festival
from tests.factories import make_group, make_user
from tests.test_account_inventory import import_groups, new_groups
from tests.test_accounts import exported_archive, second_account
from tests.test_inventar_attachments_routes import jpeg_bytes
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_import import import_archive
from tutti.groups.table_export import restrict
from tutti.models import (
    CashCountKind,
    CashRegisterStatus,
    Group,
    PlanningAttachment,
    PlanningCashRegister,
)
from tutti.modules.organisation import cash
from tutti.modules.organisation.access import CASH
from tutti.modules.organisation.documents import file_key
from tutti.modules.organisation.export_restrict import restrict_organisation
from tutti.modules.organisation.table_export import organisation_tables


def registers_of(db: Session, group: Group) -> list[PlanningCashRegister]:
    """Reads the registers of a group.

    :param db: Database session.
    :param group: The group.
    :return: Registers by name.
    """
    return list(
        db.scalars(
            select(PlanningCashRegister)
            .where(PlanningCashRegister.group_id == group.id)
            .order_by(PlanningCashRegister.name)
        )
    )


def test_closed_register_arrives_with_figures_receipt_and_sheet(
    db_session: Session, settings: Settings
) -> None:
    owner = make_user(db_session, "Besitzerin")
    account = second_account(db_session, owner, "Verein")
    festival = make_festival(
        db_session, settings, make_group(db_session, "alt", "Stadtkapelle", account)
    )
    register = festival.register("Theke", cash.LineValues("Speisen"), cash.LineValues("Getränke"))
    festival.count(register, CashCountKind.FLOAT, {1000: 5})
    festival.count(register)
    cash.save_expense(
        db_session,
        festival.context(festival.counter),
        settings,
        register,
        "Eis",
        Decimal("10.00"),
        cash.Upload(jpeg_bytes(), "bon.jpg"),
    )
    food, drinks = register.lines
    cash.split_income(
        db_session, register, {food.id: Decimal(300), drinks.id: Decimal(160)}, "nach Verbrauch"
    )
    assert festival.confirm(register)

    archive = exported_archive(db_session, settings, account)
    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])
    db_session.commit()

    assert notes == []
    [copied] = registers_of(db_session, new_groups(db_session, new_account)["Stadtkapelle"])
    assert copied.id != register.id and copied.status == CashRegisterStatus.CLOSED
    assert copied.closed_at == register.closed_at and copied.split_basis == "nach Verbrauch"
    assert [(line.text, line.amount) for line in copied.lines] == [
        ("Speisen", Decimal("300.00")),
        ("Getränke", Decimal("160.00")),
    ]
    assert cash.result_of(copied).income == Decimal("460.00")
    # Accounts do not travel, the names of who counted and confirmed do
    assert [(each.user_id, each.name) for each in copied.confirmations] == [
        (None, "Zacharias Zähler"),
        (None, "Klara Kasse"),
    ]
    assert [each.name for each in copied.counts[0].people] == ["Zacharias Zähler"]
    files = {
        each.id: each
        for each in db_session.scalars(
            select(PlanningAttachment).where(PlanningAttachment.cash_register_id == copied.id)
        )
    }
    assert set(files) == {copied.protocol_id, copied.expenses[0].receipt_id}
    assert all(file_store(settings).size(file_key(each)) for each in files.values())


# A register as the export writes it: 100 € counted, nothing else
GOOD: dict[str, Any] = {
    "id": "k1",
    "name": "Kasse",
    "status": "closed",
    "closed_at": "2026-05-03T10:00:00+00:00",
    "people": [{"member": None, "name": "Zora"}],
    "lines": [{"text": "Essen", "sphere": None, "tax_key": None, "amount": "100.00"}],
    "counts": [
        {
            "kind": "final",
            "pieces": {"5000": 2},
            "amount": "100.00",
            "counted_at": "2026-05-02T22:00:00+00:00",
            "people": [{"member": None, "name": "Zora"}],
        }
    ],
    "expenses": [],
    "confirmations": [],
}


def import_register(
    db: Session, settings: Settings, folder: Path, register: Any, documents: list[Any] | None = None
) -> tuple[list[PlanningCashRegister], list[str], Group]:
    """Imports a group with one project and one register.

    :param db: Database session.
    :param settings: Settings of the test.
    :param folder: Folder for the archive.
    :param register: The register of the archive.
    :param documents: Its list of documents.
    :return: Registers that arrived, notes and the group.
    """
    project = {
        "id": "p1",
        "name": "Sommerfest",
        "kind": "event",
        "status": "planning",
        "event_starts_on": FEST.isoformat(),
        "cash_registers": [register],
    }
    part = {"projects": [project], "documents": documents or []}
    account, notes = import_groups(
        db,
        settings,
        folder,
        [{"slug": "neu", "name": "Neu", "modules": {"organisation": part}}],
    )
    group = db.scalars(select(Group).where(Group.account_id == account.id)).one()
    return registers_of(db, group), notes, group


def test_plain_register_of_an_archive_arrives_closed(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    [register], notes, _group = import_register(db_session, settings, tmp_path, GOOD)

    assert register.status == CashRegisterStatus.CLOSED and notes == []
    assert register.lines[0].amount == Decimal("100.00")


def test_emptied_register_keeps_every_confirmation(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """All money was taken out before the end; two who counted and a third confirmed."""
    skim = GOOD["counts"][0] | {"kind": "skim"}
    end = GOOD["counts"][0] | {"pieces": {}, "amount": "0.00"}
    names = [("Zora", True), ("Zeno", True), ("Klara", False)]
    register = GOOD | {
        "counts": [skim, end],
        "confirmations": [{"name": name, "counted": counted} for name, counted in names],
    }

    [found], notes, _group = import_register(db_session, settings, tmp_path, register)

    assert found.status == CashRegisterStatus.CLOSED and notes == []
    assert [(each.name, each.counted) for each in found.confirmations] == names


@pytest.mark.parametrize(
    ("part", "values"),
    [
        ("counts", {"amount": "250.00"}),
        ("counts", {"pieces": {"5000": -2}}),
        ("counts", {"pieces": {"7": 1}}),
        ("counts", {"pieces": {"5000": "2"}}),
        ("counts", {"kind": "gestohlen"}),
        ("lines", {"text": ""}),
        ("lines", {"amount": "NaN"}),
        ("lines", {"tax_key": "erfunden"}),
    ],
)
def test_register_with_a_broken_figure_is_left_out(
    db_session: Session, settings: Settings, tmp_path: Path, part: str, values: dict[str, Any]
) -> None:
    broken = copy.deepcopy(GOOD)
    broken[part][0].update(values)

    registers, notes, _group = import_register(db_session, settings, tmp_path, broken)

    assert registers == []
    assert [note for note in notes if "Kasse" in note]


@pytest.mark.parametrize("change", [{"counts": []}, {"lines": [{"text": "E", "amount": "7.00"}]}])
def test_register_whose_figures_do_not_add_up_arrives_open(
    db_session: Session, settings: Settings, tmp_path: Path, change: dict[str, Any]
) -> None:
    [register], _notes, _group = import_register(db_session, settings, tmp_path, {**GOOD, **change})

    assert register.status == CashRegisterStatus.OPEN and register.closed_at is None
    assert register.lines[0].amount is None and register.confirmations == []


def test_two_members_close_an_open_register_after_the_import(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Who entered a count stays behind like every account, that keeps nobody from confirming."""
    count = {**GOOD["counts"][0], "people": [{"member": None, "name": "Zacharias Zähler"}]}
    [register], notes, group = import_register(
        db_session,
        settings,
        tmp_path,
        {**GOOD, "status": "open", "closed_at": None, "counts": [count]},
    )
    assert register.status == CashRegisterStatus.OPEN and notes == []
    assert [each.created_by_id for each in register.counts] == [None]
    festival = make_festival(db_session, settings, group)
    assert cash.may_see(festival.context(festival.manager), register)

    assert festival.confirm(register)

    # Whoever counted is known by the name and cannot be the one without a part in it
    assert [(each.name, each.counted) for each in register.confirmations] == [
        ("Zacharias Zähler", True),
        ("Klara Kasse", False),
    ]
    assert register.status == CashRegisterStatus.CLOSED


def test_file_of_a_missing_register_does_not_become_a_document(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """A receipt nobody may see must not turn up among the documents everybody sees."""
    document = {"project": "p1", "kind": "document", "path": "x.pdf", "cash_register": "fremd"}

    _registers, notes, group = import_register(db_session, settings, tmp_path, GOOD, [document])

    assert not db_session.scalars(
        select(PlanningAttachment).where(PlanningAttachment.group_id == group.id)
    ).all()
    assert any("Dokument" in note for note in notes)


def test_module_export_holds_registers_only_for_readers_with_the_right(
    db_session: Session, settings: Settings
) -> None:
    festival = make_festival(db_session, settings)
    register = festival.register()
    festival.count(register)
    festival.confirm(register)
    tables = organisation_tables(db_session, festival.group)

    def seen(*rights: str) -> tuple[dict[str, list[dict[str, Any]]], int]:
        """Exports the module for a reader.

        :param rights: Their rights.
        :return: Rows by table and the number of files.
        """

        def may(right: str | None) -> bool:
            return right is None or right in rights

        cut = restrict_organisation(restrict(tables, may), may)
        return {table.name: table.rows for table in cut.tables}, len(cut.files)

    full, files = seen(CASH)
    assert full["org_cash_registers"][0]["income_amount"] == Decimal("500.00")
    assert full["org_cash_people"][0]["register_name"] == "Kasse Essen"
    assert len(full["org_cash_confirmations"]) == 2
    assert full["org_attachments"][0]["cash_register_id"] == register.id and files == 1
    cut, files = seen()
    assert not [name for name in cut if name.startswith("org_cash")]
    assert cut["org_attachments"] == [] and files == 0
