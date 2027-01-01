# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the card index in the account export and import (#1042).

A small club moves with everything the card index knows, and what is missing or wrong in an archive
never reaches the new one. How the card index of the demo club travels is tested in
``tests/test_seed.py``.
"""

import io
import json
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from pydantic import SecretStr
from pypdf import PdfWriter
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from tests.factories import make_group, make_user
from tests.fee_run_helpers import CLUB_IBAN, TODAY, stop_clock
from tests.fee_run_helpers import make_club as make_fee_club
from tests.register_link_helpers import give_area, make_club, make_person
from tests.test_accounts import exported_archive
from tests.test_register_fee_entities import NAME, OTHER_IBAN, add_friends
from tests.transfer_helpers import differences, forget_books, set_value
from tutti import data_crypto
from tutti.avatars import prepare_upload
from tutti.config import Settings
from tutti.db import SETTINGS
from tutti.filestore import file_store
from tutti.groups.account_import import import_archive
from tutti.groups.accounts import create_account
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    Account,
    AccountingBooks,
    AccountingDonor,
    ConsentKind,
    ContactKind,
    FeeChargeStatus,
    FieldKind,
    Group,
    GroupRole,
    HonourBasis,
    HonourState,
    Instrument,
    ListColumnKind,
    ObjectEvent,
    PaymentMethod,
    PlanningPerson,
    RegisterAreaPeriod,
    RegisterBankAccount,
    RegisterConsent,
    RegisterContact,
    RegisterCreditor,
    RegisterFeeCharge,
    RegisterFeeDebit,
    RegisterFeeDebitCharge,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterField,
    RegisterFieldValue,
    RegisterFunctionPeriod,
    RegisterHonour,
    RegisterInstrument,
    RegisterMandate,
    RegisterOwnList,
    RegisterOwnListColumn,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterPersonQualification,
    RegisterRelation,
    RegisterSettings,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.models.base import Base
from tutti.modules import switch_modules
from tutti.modules.mitglieder import fee_preview, fee_runs, transfer_import
from tutti.modules.mitglieder.erasure import due_people
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.honours import certificate_key, chosen_functions, create_honour
from tutti.modules.mitglieder.own_list_table import build_table
from tutti.modules.mitglieder.own_lists import ListViewer
from tutti.modules.mitglieder.photos import photo_key
from tutti.modules.mitglieder.qualifications import proof_key
from tutti.modules.mitglieder.register import DEFAULT_STATUSES
from tutti.modules.mitglieder.transfer_export import register_data
from tutti.modules.mitglieder.transfer_tables import MODELS
from tutti.quotas.reconcile import storage_total

IBAN = "DE89370400440532013000"
UNKNOWN = "11111111-2222-3333-4444-555555555555"
BROKEN = "Die Mitgliederkartei im Export ist beschädigt und wurde nicht übernommen."
NEWER = "Die Mitgliederkartei stammt aus einer neueren Version"
# Tables of the card index that stay with the old installation, each with its reason
LEFT_OUT = {
    # The links only work where they were made
    "register_access_links",
    # An app of the old installation has to forget these people
    "register_sync_deletions",
    # Suggestions for the next import, the new installation asks once more
    "register_import_matches",
}


@dataclass
class Club:
    """The club that moves.

    :param db: Database session of the test.
    :param settings: Settings with a key for the bank data.
    :param groups: Two groups, the card index travels with the first.
    :param mother: A member with everything the card index knows.
    :param child: Her child, with her as the holder of the bank account.
    """

    db: Session
    settings: Settings
    groups: list[Group]
    mother: RegisterPerson
    child: RegisterPerson


def png() -> bytes:
    """Draws a picture.

    :return: The bytes.
    """
    out = io.BytesIO()
    Image.new("RGB", (400, 300), (200, 80, 80)).save(out, "PNG")
    return out.getvalue()


def pdf() -> bytes:
    """Makes a document of one empty page.

    :return: The bytes.
    """
    out = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    writer.write(out)
    return out.getvalue()


def value_of(db: Session, account_id: object, kind: ValueKind) -> RegisterValue:
    """Loads the first value of a list.

    :param db: Database session.
    :param account_id: The account.
    :param kind: The list.
    :return: The value.
    """
    query = select(RegisterValue).where(
        RegisterValue.account_id == account_id, RegisterValue.kind == kind
    )
    return db.scalars(query.order_by(RegisterValue.position, RegisterValue.name)).first()


@pytest.fixture
def club(db_session: Session, settings: Settings) -> Club:
    """A club with a mother and her child, both with all kinds of rows between them.

    :param db_session: Database session of the test.
    :param settings: Settings of the test, they get a key for the bank data.
    :return: The club.
    """
    db = db_session
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    db.info[SETTINGS] = settings
    groups = make_club(db, "eins", "zwei")
    account = groups[0].account
    account.owners.append(make_user(db, "Besitzerin"))
    mother = make_person(db, account, "7", user=make_user(db, "Erika Muster"))
    mother.birth_date, mother.memo = date(1880, 2, 3), "Notiz"
    child = make_person(db, account, "8", "Kind")

    function = value_of(db, account.id, ValueKind.FUNCTION)
    function.role_id = standard_role(db, groups[1].id, COMMITTEE_KEY).id
    field = RegisterField(
        account_id=account.id, name="Shirt", kind=FieldKind.CHOICE, choices=["S", "M"]
    )
    honour = RegisterHonour(
        account_id=account.id,
        name="Nadel",
        years=25,
        function_value_id=function.id,
        basis=HonourBasis.FUNCTION_YEARS,
    )
    instrument = Instrument(name="Alphorn in Fis", sort_order=900)
    db.add_all([field, honour, instrument])
    db.flush()
    db.add(
        RegisterOwnList(
            account_id=account.id,
            name="Alphörner",
            function_id=function.id,
            function_name=function.name,
            instrument_id=instrument.id,
            instrument_name=instrument.name,
            field_id=field.id,
            field_name=field.name,
            field_value="M",
            age_from=10,
            sort="-age",
            columns=[
                RegisterOwnListColumn(
                    account_id=account.id, kind=ListColumnKind.FIELD, field_id=field.id
                )
            ],
        )
    )
    db.flush()
    give_area(db, mother, groups[1], date(2001, 1, 1))
    certificate = RegisterPersonHonour(
        account_id=account.id,
        person_id=mother.id,
        honour_id=honour.id,
        state=HonourState.AWARDED,
        awarded_on=date(2020, 5, 1),
        certificate_name="Urkunde.pdf",
        certificate_type="application/pdf",
    )
    proof = RegisterPersonQualification(
        account_id=account.id,
        person_id=mother.id,
        kind_value_id=value_of(db, account.id, ValueKind.QUALIFICATION).id,
        obtained_on=date(2019, 5, 1),
        proof_name="Nachweis.pdf",
        proof_type="application/pdf",
    )
    status = value_of(db, account.id, ValueKind.STATUS)
    db.add_all(
        [
            RegisterSettings(
                account_id=account.id, retention_deceased_months=120, honorary_exempt=True
            ),
            certificate,
            proof,
            RegisterContact(person_id=mother.id, kind=ContactKind.EMAIL, value="erika@example.org"),
            RegisterStatusPeriod(
                person_id=mother.id, value_id=status.id, valid_from=date(1899, 1, 1)
            ),
            RegisterFunctionPeriod(
                person_id=mother.id, value_id=function.id, valid_from=date(2020, 1, 1)
            ),
            RegisterInstrument(person_id=mother.id, instrument_id=instrument.id),
            RegisterConsent(person_id=mother.id, kind=ConsentKind.PHOTO_TUTTI, granted=True),
            RegisterFieldValue(person_id=mother.id, field_id=field.id, value="M"),
            RegisterRelation(
                account_id=account.id,
                person_a_id=mother.id,
                kind_value_id=value_of(db, account.id, ValueKind.RELATION).id,
                person_b_id=child.id,
            ),
            RegisterBankAccount(
                person_id=child.id,
                account_id=account.id,
                payment_method=PaymentMethod.DIRECT_DEBIT,
                iban_token=data_crypto.encrypt(settings, IBAN),
                iban_hint="DE89 … 3000",
                holder_person_id=mother.id,
            ),
            PlanningPerson(group_id=groups[1].id, last_name="Muster", register_person_id=mother.id),
            ObjectEvent(
                group_id=groups[1].id,
                kind=PERSON_KIND,
                object_id=mother.id,
                event="updated",
                note="Adresse geändert",
            ),
        ]
    )
    db.flush()
    store = file_store(settings)
    portrait, picture_type = prepare_upload(png())
    mother.photo_key, mother.photo_size_bytes = photo_key(mother, picture_type), len(portrait)
    certificate.certificate_key = certificate_key(certificate, ".pdf")
    proof.proof_key = proof_key(proof, ".pdf")
    store.write_bytes(mother.photo_key, portrait)
    for entry, name in ((certificate, "certificate"), (proof, "proof")):
        store.write_bytes(getattr(entry, f"{name}_key"), pdf())
        setattr(entry, f"{name}_size_bytes", len(pdf()))
    db.commit()
    return Club(db, settings, groups, mother, child)


def exported(club: Club) -> Path:
    """Exports the club.

    :param club: The club.
    :return: Path of the ZIP.
    """
    return exported_archive(club.db, club.settings, club.groups[0].account)


def moved(club: Club, path: Path | None = None) -> tuple[Account, list[str]]:
    """Imports an export of the club beside it.

    :param club: The club.
    :param path: Path of the ZIP, ``None`` for a fresh export.
    :return: The new account and the notes.
    """
    path = path or exported(club)
    result = import_archive(club.db, club.settings, path, [make_user(club.db)])
    club.db.commit()
    club.db.expire_all()
    return result


def edited(
    path: Path, edit: Callable[[dict[str, Any]], Any], replace: dict[str, bytes | None]
) -> Path:
    """Copies an export with another card index in it.

    :param path: Path of the ZIP.
    :param edit: Changes the content of ``mitglieder.json``.
    :param replace: New content by end of the entry, ``None`` leaves it out.
    :return: Path of the copy.
    """
    target = path.with_name("edited.zip")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as copy:
        for name in source.namelist():
            content: bytes | None = source.read(name)
            if name.endswith("/mitglieder.json"):
                data = json.loads(content or b"")
                edit(data)
                content = json.dumps(data).encode()
            for end, other in replace.items():
                if name.endswith(end):
                    content = other
            if content is not None:
                copy.writestr(name, content)
    return target


def only(db: Session, model: Any, account: Account, **values: object) -> Any:
    """Loads the one row of an account with these values.

    :param db: Database session.
    :param model: The model, with an ``account_id``.
    :param account: The account.
    :param values: Values by column.
    :return: The row.
    """
    query = select(model).where(model.account_id == account.id).filter_by(**values)
    return db.scalars(query).one()


def people(db: Session, account: Account) -> int:
    """Counts the people of an account.

    :param db: Database session.
    :param account: The account.
    :return: Their number.
    """
    query = select(func.count(RegisterPerson.id)).where(RegisterPerson.account_id == account.id)
    return db.scalar(query) or 0


def test_every_table_of_the_card_index_travels() -> None:
    """A new table has to be named in ``MODELS`` or left out here with a reason."""
    tables = {name for name in Base.metadata.tables if name.startswith("register_")}

    assert tables - {model.__tablename__ for model in MODELS} == LEFT_OUT


def test_the_card_index_comes_along_with_new_ids(club: Club) -> None:
    before = register_data(club.db, club.groups[0].account_id)
    account, notes = moved(club)
    after = register_data(club.db, account.id)

    assert len(notes) == 1 and "Mitglieder mit einer Anmeldung in der Kartei: 1." in notes[0]
    old, new = (
        # The first column is the id, only the settings have none
        {
            row[0]
            for name, table in data["tables"].items()
            for row in table["rows"]
            if name != "register_settings"
        }
        for data in (before, after)
    )
    assert old and not old & new
    # Same number of rows everywhere; only ids and the slugs of the groups are others
    changed = differences(before, after)
    assert not {name for name in changed if "." not in name}
    mother = only(club.db, RegisterPerson, account, member_number="7")
    child = only(club.db, RegisterPerson, account, member_number="8")
    assert (mother.birth_date, mother.memo, mother.user_id) == (date(1880, 2, 3), "Notiz", None)
    assert {mother.change_seq, child.change_seq} == {1, 2}
    assert club.db.get_one(Account, account.id).register_change_seq == 2
    own = only(club.db, RegisterOwnList, account)
    field = only(club.db, RegisterField, account)
    assert own.function_id == only(club.db, RegisterHonour, account).function_value_id
    assert own.field_id == own.columns[0].field_id == field.id and own.columns[0].list_id == own.id
    assert build_table(club.db, own, ListViewer(True, True)).rows == (("M",),)
    relation = only(club.db, RegisterRelation, account)
    assert (relation.person_a_id, relation.person_b_id) == (mother.id, child.id)
    bank = only(club.db, RegisterBankAccount, account)
    assert (bank.person_id, bank.holder_person_id) == (child.id, mother.id)
    assert data_crypto.decrypt(club.settings, bank.iban_token) == IBAN
    assert bank.iban_hint.endswith("3000")
    # The original stays as it was
    assert register_data(club.db, club.groups[0].account_id)["tables"] == (before["tables"])


def test_an_honour_for_several_functions_keeps_them(club: Club) -> None:
    """The chosen functions lead to the values of the new club (#1454)."""
    account = club.groups[0].account
    functions = club.db.scalars(
        select(RegisterValue)
        .where(RegisterValue.account_id == account.id, RegisterValue.kind == ValueKind.FUNCTION)
        .order_by(RegisterValue.name)
        .limit(2)
    ).all()
    create_honour(
        club.db,
        account.id,
        "Verdienstnadel",
        basis=HonourBasis.FUNCTION_YEARS,
        years=10,
        office_value_ids=[value.id for value in functions],
    )
    club.db.commit()

    new, _notes = moved(club)

    stored = only(club.db, RegisterHonour, new, name="Verdienstnadel")
    values = [club.db.get(RegisterValue, each) for each in chosen_functions(stored)]
    assert {value.account_id for value in values} == {new.id}
    assert sorted(value.name for value in values) == [value.name for value in functions]


def test_the_mandates_and_creditor_data_of_an_association_travel(club: Club) -> None:
    """A further legal entity keeps its fee kind, account and mandates, in its new books (#1391)."""
    db, old = club.db, club.groups[0].account
    books_id = add_friends(db, club.settings, old.id)
    db.get_one(RegisterCreditor, books_id).honorary_exempt = True
    db.get_one(RegisterCreditor, books_id).joining_form = {"note": "Eigener Text"}
    db.add_all(
        [
            RegisterFeeKind(
                account_id=old.id,
                accounting_books_id=books_id,
                name="Förderbeitrag",
                amount=Decimal("24.00"),
            ),
            RegisterMandate(
                person_id=club.child.id,
                books_id=books_id,
                account_id=old.id,
                mandate_reference="FV-8",
                mandate_date=date(2025, 2, 1),
            ),
        ]
    )
    db.commit()

    account, _notes = moved(club)

    books = only(db, AccountingBooks, account, name=NAME)
    creditor = only(db, RegisterCreditor, account)
    mandate = only(db, RegisterMandate, account)
    assert books.id not in (books_id, account.id)
    assert creditor.books_id == mandate.books_id == books.id
    # Honorary members stay free of its fees (#1409)
    assert creditor.honorary_exempt
    # So do the texts of its declaration of joining (#1429)
    assert creditor.joining_form == {"note": "Eigener Text"}
    assert only(db, RegisterFeeKind, account).accounting_books_id == books.id
    assert data_crypto.decrypt(club.settings, creditor.iban_token) == OTHER_IBAN
    assert (mandate.mandate_reference, mandate.mandate_date) == ("FV-8", date(2025, 2, 1))
    assert mandate.person_id == only(db, RegisterPerson, account, member_number="8").id


def test_days_nobody_knows_stay_unknown(club: Club) -> None:
    """A period and a qualification without a day come along without one (#722)."""
    club.db.scalars(
        select(RegisterStatusPeriod).where(RegisterStatusPeriod.person_id == club.mother.id)
    ).one().valid_from = None
    club.db.scalars(
        select(RegisterPersonQualification).where(
            RegisterPersonQualification.person_id == club.mother.id
        )
    ).one().obtained_on = None
    club.db.commit()
    account, _notes = moved(club)
    mother = only(club.db, RegisterPerson, account, member_number="7")
    period = club.db.scalars(
        select(RegisterStatusPeriod).where(RegisterStatusPeriod.person_id == mother.id)
    ).one()
    assert period.valid_from is None
    assert only(club.db, RegisterPersonQualification, account).obtained_on is None


def test_areas_and_roles_lead_to_the_new_groups(club: Club) -> None:
    account, _ = moved(club)

    ids = {
        group.name: group.id
        for group in club.db.scalars(select(Group).where(Group.account_id == account.id))
    }
    group_id = ids[club.groups[1].name]
    mother = only(club.db, RegisterPerson, account, member_number="7")
    areas = club.db.scalars(
        select(RegisterValue.group_id)
        .join(RegisterAreaPeriod, RegisterAreaPeriod.value_id == RegisterValue.id)
        .where(RegisterAreaPeriod.person_id == mother.id)
    )
    assert list(areas) == [group_id]
    roles = club.db.scalars(
        select(GroupRole)
        .join(RegisterValue, RegisterValue.role_id == GroupRole.id)
        .where(RegisterValue.account_id == account.id)
    )
    assert [(role.group_id, role.key) for role in roles] == [(group_id, COMMITTEE_KEY)]
    # The lists that switching the module on prepares are not there twice
    values = select(func.count(RegisterValue.id))
    assert club.db.scalar(values.where(RegisterValue.account_id == account.id)) == (
        club.db.scalar(values.where(RegisterValue.account_id == club.groups[0].account_id))
    )


def test_files_history_and_helpers_follow(club: Club) -> None:
    account, _ = moved(club)

    store = file_store(club.settings)
    mother = only(club.db, RegisterPerson, account, member_number="7")
    certificate = only(club.db, RegisterPersonHonour, account)
    proof = only(club.db, RegisterPersonQualification, account)
    keys = [mother.photo_key, certificate.certificate_key, proof.proof_key]
    assert all(str(account.id) in key and store.size(key) for key in keys)
    assert mother.photo_key != club.mother.photo_key
    assert (certificate.certificate_name, certificate.certificate_type) == (
        "Urkunde.pdf",
        "application/pdf",
    )
    assert storage_total(club.db, store, account.id) == sum(
        (mother.photo_size_bytes, certificate.certificate_size_bytes, proof.proof_size_bytes)
    )
    event = club.db.scalars(
        select(ObjectEvent).where(
            ObjectEvent.kind == PERSON_KIND, ObjectEvent.object_id == mother.id
        )
    ).one()
    assert event.note == "Adresse geändert"
    helper = club.db.scalars(
        select(PlanningPerson)
        .join(Group, Group.id == PlanningPerson.group_id)
        .where(Group.account_id == account.id)
    ).one()
    assert helper.register_person_id == mother.id


@pytest.mark.parametrize("whole", [True, False])
def test_donors_stay_linked_to_their_record(club: Club, whole: bool) -> None:
    """Without the card index a donor keeps name and address in the own row."""
    switch_modules(club.db, club.groups[0], {"mitglieder", "buchhaltung"})
    account_id = club.groups[0].account_id
    club.db.add(AccountingDonor(books_id=account_id, person_id=club.mother.id, name="Erika"))
    club.db.commit()
    path = exported(club)
    forget_books(club.db, account_id)
    if not whole:
        path = edited(path, lambda data: data.pop("tables"), {})

    account, _ = moved(club, path)

    donor = only(club.db, AccountingDonor, account)
    assert donor.name == "Erika"
    if whole:
        mother = only(club.db, RegisterPerson, account, member_number="7")
        assert donor.person_id == mother.id
    else:
        assert donor.person_id is None


def test_what_was_charged_and_collected_comes_along(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody is charged a second time after a move, and nobody else gets the file (#720)."""
    stop_clock(monkeypatch)
    monkeypatch.setattr(transfer_import, "today", lambda: TODAY)
    fees = make_fee_club(db_session, settings)
    db_session.info[SETTINGS] = settings
    fees.group.account.owners.append(make_user(db_session, "Besitzerin"))
    kind = fees.kind()
    payer = fees.payer("Erika", kind)
    owing = fees.person("Max")
    fees.assign(owing, kind)
    run = fees.closed(kind)
    fees.draft(kind, title="Entwurf")
    db_session.commit()

    path = exported_archive(db_session, settings, fees.group.account)
    account, notes = import_archive(db_session, settings, path, [make_user(db_session)])
    db_session.commit()
    db_session.expire_all()

    copy = only(db_session, RegisterFeeRun, account, title="Beiträge 2027")
    assert (copy.status, copy.reference, copy.debit_total) == (
        run.status,
        run.reference,
        run.debit_total,
    )
    assert copy.group_id and copy.group_id != fees.group.id
    assert fee_runs.runs_with_file(db_session, [run.id, copy.id]) == {run.id}
    assert copy.file_token == "" and any("Beiträge 2027. Reiche" in note for note in notes)
    with zipfile.ZipFile(path) as archive:
        assert "file_token" not in str([archive.read(name) for name in archive.namelist()])
    new_payer = only(db_session, RegisterPerson, account, member_number=payer.member_number)
    debit = only(db_session, RegisterFeeDebit, account)
    assert (debit.run_id, debit.payer_person_id) == (copy.id, new_payer.id)
    paid = only(db_session, RegisterFeeCharge, account, status=FeeChargeStatus.PAID)
    link = only(db_session, RegisterFeeDebitCharge, account)
    assert (link.debit_id, link.charge_id, link.active) == (debit.id, paid.id, True)
    club = db_session.get_one(RegisterSettings, account.id)
    assert data_crypto.decrypt(settings, club.iban_token) == CLUB_IBAN
    assert club.iban_hint and club.account_holder == "Stadtkapelle Beispielstadt e.V."
    # What is covered stays covered: the draft has only the open charge, of nobody new
    draft = only(db_session, RegisterFeeRun, account, title="Entwurf")
    assert fee_preview.build(db_session, settings, draft).positions == ()


def test_a_switched_off_module_keeps_its_card_index(club: Club) -> None:
    for group in club.groups:
        switch_modules(club.db, group, set())
    club.db.commit()

    account, _ = moved(club)

    assert people(club.db, account) == 2


def test_without_a_key_only_the_bank_data_stay_behind(club: Club) -> None:
    path = exported(club)
    club.settings.data_encryption_key = SecretStr("")

    account, notes = moved(club, path)

    bank = only(club.db, RegisterBankAccount, account)
    assert (bank.iban_token, bank.iban_hint) == ("", "")
    assert bank.payment_method is PaymentMethod.DIRECT_DEBIT
    assert any("DATA_ENCRYPTION_KEY" in note for note in notes)


@pytest.mark.parametrize("content", [None, b"<script>alert(1)</script>"])
def test_a_file_that_is_missing_or_none_leaves_the_entry_without(
    club: Club, content: bytes | None
) -> None:
    path = edited(exported(club), lambda data: None, {"Urkunde.pdf": content})

    account, notes = moved(club, path)

    entry = only(club.db, RegisterPersonHonour, account)
    assert (entry.certificate_key, entry.certificate_size_bytes) == (None, 0)
    assert only(club.db, RegisterPersonQualification, account).proof_key
    assert any(note.endswith("nicht lesbar sind: 1.") for note in notes)


def test_what_the_old_installation_lost_gets_a_note(club: Club) -> None:
    """Nobody shall find out at the next direct debit or meeting that something is missing."""
    path = edited(
        exported(club), lambda data: set_value(data, "register_bank_accounts", "iban", None), {}
    )

    account, notes = moved(club, path)

    assert only(club.db, RegisterBankAccount, account).iban_token == ""
    assert any(note.startswith("Bankverbindungen, die schon") and ": 1." in note for note in notes)


def test_a_function_with_a_custom_role_gets_a_note(club: Club) -> None:
    role = GroupRole(group_id=club.groups[1].id, name="Notenteam", permissions=[])
    club.db.add(role)
    club.db.flush()
    function = value_of(club.db, club.groups[0].account_id, ValueKind.FUNCTION)
    function.role_id = role.id
    club.db.commit()

    account, notes = moved(club)

    copy = only(club.db, RegisterValue, account, kind=ValueKind.FUNCTION, name=function.name)
    assert copy.role_id is None
    assert any(function.name in note and "eigene Rolle" in note for note in notes)


def test_a_club_that_never_filled_its_lists_gets_the_prepared_ones(club: Club) -> None:
    empty = create_account(club.db, "Neu", [make_user(club.db)])
    make_group(club.db, "neu", account=empty).enabled_modules = ["mitglieder"]
    club.db.commit()

    account, notes = moved(club, exported_archive(club.db, club.settings, empty))

    assert notes == []
    assert value_of(club.db, account.id, ValueKind.STATUS) is not None


def test_an_unknown_instrument_is_left_out_with_a_note(club: Club) -> None:
    path = exported(club)
    instrument = club.db.scalars(select(Instrument).filter_by(name="Alphorn in Fis")).one()
    instrument.name = "Büchel"
    club.db.commit()

    account, notes = moved(club, path)

    mother = only(club.db, RegisterPerson, account, member_number="7")
    played = select(RegisterInstrument).where(RegisterInstrument.person_id == mother.id)
    assert club.db.scalars(played).all() == []
    assert any("Alphorn in Fis" in note for note in notes)
    # A list that filters by it tells so instead of showing everybody
    table = build_table(club.db, only(club.db, RegisterOwnList, account), ListViewer(True, True))
    assert table.rows == () and "Alphorn in Fis" in table.missing[0]


def test_nothing_leads_into_another_club(club: Club) -> None:
    """Ids of the old club are no rows of the file any more, so the card index is refused."""
    foreign = str(club.child.id)

    def rename(data: dict[str, Any]) -> None:
        set_value(data, "register_relations", "person_b_id", foreign)
        table = data["tables"]["register_people"]
        place = table["columns"].index("id")
        table["rows"] = [row for row in table["rows"] if row[place] != foreign]

    account, notes = moved(club, edited(exported(club), rename, {}))

    assert notes == [BROKEN]
    assert people(club.db, account) == 0


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("register_people", "member_number", None),
        ("register_people", "member_number", "x" * 33),
        ("register_people", "first_name", "a\0b"),
        ("register_people", "birth_date", "gestern"),
        ("register_people", "gema_free", "ja"),
        ("register_people", "no_honours", "ja"),
        ("register_contacts", "person_id", UNKNOWN),
        ("register_contacts", "kind", "erfunden"),
        ("register_fields", "choices", ["S", None]),
        ("register_fields", "choices", "S"),
        ("register_relations", "kind_value_id", UNKNOWN),
        ("register_values", "position", True),
        ("register_field_values", "value", "XXL"),
        ("register_field_values", "value", " "),
        ("register_values", "meaning", "nonsense"),
        ("register_settings", "retention_left_months", 0),
        ("register_settings", "retention_left_months", 200_000),
        ("register_settings", "retention_deceased_months", 601),
        ("register_settings", "joining_form", {"link": "javascript:alert(1)"}),
        ("register_settings", "joining_form", "Text"),
        ("register_own_lists", "sort", "iban"),
        ("register_own_lists", "age_from", -5),
        ("register_own_lists", "incomplete", "alles"),
        ("register_own_list_columns", "kind", "iban"),
    ],
)
def test_a_broken_value_leaves_the_whole_card_index_out(
    club: Club, table: str, column: str, value: object
) -> None:
    path = edited(exported(club), lambda data: set_value(data, table, column, value), {})

    account, notes = moved(club, path)

    assert notes == [BROKEN]
    assert people(club.db, account) == 0
    # The lists of a fresh club are there, so the module can be used
    assert value_of(club.db, account.id, ValueKind.STATUS) is not None


def test_a_value_of_another_list_is_refused(club: Club) -> None:
    def swap(data: dict[str, Any]) -> None:
        table = data["tables"]["register_values"]
        kind, key = table["columns"].index("kind"), table["columns"].index("id")
        area = next(row[key] for row in table["rows"] if row[kind] == ValueKind.AREA)
        set_value(data, "register_status_periods", "value_id", area)

    _, notes = moved(club, edited(exported(club), swap, {}))

    assert notes == [BROKEN]


@pytest.mark.parametrize(
    "edit",
    [
        lambda data: data.pop("tables"),
        lambda data: data.pop("files"),
        lambda data: data.pop("helpers"),
        lambda data: data.update(version="1"),
        lambda data: data.update(logins="viele"),
        lambda data: data["tables"]["register_people"]["rows"].append([]),
        lambda data: data["tables"]["register_people"]["rows"].append(
            data["tables"]["register_people"]["rows"][0]
        ),
        lambda data: data["tables"]["register_people"].update(columns=["id", "id"]),
    ],
)
def test_a_file_that_is_no_card_index_is_left_out(club: Club, edit: Any) -> None:
    account, notes = moved(club, edited(exported(club), edit, {}))

    assert notes == [BROKEN]
    assert people(club.db, account) == 0


@pytest.mark.parametrize(
    "edit",
    [
        lambda data: data.update(version=2),
        lambda data: data["tables"].update(register_new={"columns": [], "rows": []}),
        lambda data: data["tables"]["register_people"]["columns"].append("new"),
    ],
)
def test_a_card_index_of_a_newer_tutti_is_left_out(club: Club, edit: Any) -> None:
    account, notes = moved(club, edited(exported(club), edit, {}))

    assert len(notes) == 1 and notes[0].startswith(NEWER)
    assert people(club.db, account) == 0


def drop_meaning(data: dict[str, Any]) -> None:
    """Makes a card index look like one exported before a status had a meaning of its own (#1066).

    :param data: Content of ``mitglieder.json``.
    """
    table = data["tables"]["register_values"]
    at = table["columns"].index("meaning")
    for row in (table["columns"], *table["rows"]):
        del row[at]


def test_an_older_export_brings_the_meaning_by_the_name(club: Club) -> None:
    """Before #1066 a status had no meaning of its own."""
    account, _notes = moved(club, edited(exported(club), drop_meaning, {}))

    found = club.db.execute(
        select(RegisterValue.name, RegisterValue.meaning).where(
            RegisterValue.account_id == account.id, RegisterValue.meaning.is_not(None)
        )
    )
    assert set(found.tuples()) == set(DEFAULT_STATUSES.items())


def erased_long_ago(club: Club) -> dict[str, date]:
    """Adds people who left and were erased, some of whom got new data without losing the mark.

    Written as Tutti left them before #1067, with their former values in the history.

    :param club: The club.
    :return: By member number the day of the erasure, for those who are still erased.
    """
    db, account, day = club.db, club.groups[0].account, date(2026, 1, 2)
    statuses = {
        value.name: value.id
        for value in db.scalars(
            select(RegisterValue).filter_by(account_id=account.id, kind=ValueKind.STATUS)
        )
    }
    found = {}
    for number, status in {
        "20": "Ausgetreten",
        "21": "Verstorben",
        "22": "Ausgetreten",
        "23": "Ausgetreten",
        "24": "Aktiv",
    }.items():
        person = found[number] = make_person(db, account, number, f"Alt{number}")
        db.add(RegisterStatusPeriod(person_id=person.id, value_id=statuses[status]))
        record = {"city": ["Alt", "Beispielstadt"], "statuses": ["Aktiv", status]}
        db.add(
            ObjectEvent(
                group_id=club.groups[0].id,
                kind=PERSON_KIND,
                object_id=person.id,
                event="updated",
                data=record,
                note="Weggezogen",
            )
        )
    found["22"].street = "Neuweg 2"
    db.add(RegisterContact(person_id=found["23"].id, kind=ContactKind.EMAIL, value="x@example.org"))
    # Somebody who was deleted and whose history still names them
    db.add(
        ObjectEvent(
            group_id=club.groups[0].id,
            kind=PERSON_KIND,
            object_id=uuid.uuid4(),
            event="updated",
            data={"last_name": ["Fort", "Weg"], "member_number": ["1", "19"]},
            note="Weggezogen",
        )
    )
    db.flush()
    # Past the session, which would take the mark off again
    ids = [person.id for person in found.values()]
    db.execute(
        update(RegisterPerson)
        .where(RegisterPerson.id.in_(ids))
        .values(erased_on=day)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    db.expire_all()
    return {"20": day, "21": day}


def test_an_older_export_keeps_the_erased_erased(club: Club) -> None:
    """Whoever holds new data counts again, nobody else, and no former value comes back (#1071)."""
    still_erased = erased_long_ago(club)

    account, _notes = moved(club, edited(exported(club), drop_meaning, {}))

    people_here = club.db.scalars(
        select(RegisterPerson).where(
            RegisterPerson.account_id == account.id, RegisterPerson.last_name.like("Alt%")
        )
    ).all()
    assert len(people_here) == 5
    marked = {person.member_number: person.erased_on for person in people_here if person.erased_on}
    assert marked == still_erased
    assert not {
        entry.person.member_number for entry in due_people(club.db, account.id, date(2050, 1, 1))
    } & set(still_erased)

    numbers = {person.id: person.member_number for person in people_here}
    events = club.db.scalars(
        select(ObjectEvent)
        .join(Group)
        .where(
            Group.account_id == account.id,
            ObjectEvent.kind == PERSON_KIND,
            ObjectEvent.note.is_distinct_from("Adresse geändert"),
        )
    ).all()
    assert len(events) == 6
    for event in events:
        number = numbers.get(event.object_id)
        if number is None:
            assert event.data == {"last_name": [None, None], "member_number": ["1", "19"]}
        elif number in still_erased:
            assert event.data["city"] == [None, None]
            assert event.data["statuses"][0] == "Aktiv"
        else:
            assert event.data["city"] == ["Alt", "Beispielstadt"]
        assert event.note == (None if number is None or number in still_erased else "Weggezogen")


def test_an_older_export_gets_a_note(club: Club) -> None:
    path = exported(club)
    target = path.with_name("older.zip")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as copy:
        for name in source.namelist():
            content = source.read(name)
            if name == "export.json":
                data = json.loads(content)
                for group in data["groups"]:
                    del group["modules"]["mitglieder"]
                content = json.dumps(data).encode()
            copy.writestr(name, content)

    account, notes = moved(club, target)

    assert len(notes) == 1 and "enthält keine Mitgliederkartei" in notes[0]
    assert people(club.db, account) == 0


def test_a_club_without_a_card_index_has_no_file(club: Club) -> None:
    empty = create_account(club.db, "Leer", [make_user(club.db)])
    make_group(club.db, "leer", account=empty)

    path = exported_archive(club.db, club.settings, empty)

    with zipfile.ZipFile(path) as archive:
        assert not [name for name in archive.namelist() if name.endswith("/mitglieder.json")]
    assert moved(club, path)[1] == []
