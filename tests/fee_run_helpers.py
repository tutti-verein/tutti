# SPDX-License-Identifier: AGPL-3.0-or-later
"""An invented club that collects its fees, for the tests of the fee runs (#720).

Today is ``TODAY`` for everything that charges and collects. Names and amounts are invented, the
IBANs are the examples of the standard.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any
from xml.etree import ElementTree

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tutti import data_crypto
from tutti.access import GroupContext
from tutti.config import Settings
from tutti.models import (
    Account,
    Group,
    PaymentMethod,
    RegisterBankAccount,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterPerson,
    RegisterPersonFee,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    StatusMeaning,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder import (
    fee_charge_routes,
    fee_charges,
    fee_preview,
    fee_run_routes,
    fee_runs,
    fees,
)
from tutti.modules.mitglieder.access import FEES, READ, SETUP

# A Monday
TODAY = date(2027, 3, 1)
QUARTER_END = date(2027, 3, 31)
CLUB_IBAN = "DE02120300000000202051"
IBAN = "DE89370400440532013000"
CREDITOR = "DE98ZZZ09999999999"
NS = {"d": "urn:iso:std:iso:20022:tech:xsd:pain.008.001.08"}


def stop_clock(monkeypatch: pytest.MonkeyPatch, day: date = TODAY) -> None:
    """Sets the day for everything that charges and collects.

    :param monkeypatch: Patches the clock.
    :param day: The new today.
    """
    for module in (fee_preview, fee_runs, fee_charges, fee_run_routes, fee_charge_routes):
        monkeypatch.setattr(module, "today", lambda: day)
    moment = datetime.combine(day, time(9), UTC)
    monkeypatch.setattr(fee_runs, "now", lambda: moment)


@dataclass
class Club:
    """A club with fees, and shortcuts for what the tests need again and again."""

    db: Session
    settings: Settings
    group: Group
    ctx: GroupContext
    numbers: int = field(default=100)

    @property
    def account_id(self) -> uuid.UUID:
        """The club."""
        return self.group.account_id

    def kind(self, name: str = "Jahresbeitrag", amount: str = "30.00", **more: Any) -> Any:
        """Stores a fee kind that is due on the first of February unless told otherwise.

        :param name: Its name.
        :param amount: What it costs.
        :param more: Further columns.
        :return: The kind.
        """
        values = {"due_month": 2, "due_day": 1, "position": 0} | more
        row = RegisterFeeKind(
            account_id=self.account_id, name=name, amount=Decimal(amount), **values
        )
        self.db.add(row)
        self.db.flush()
        return row

    def person(self, first: str, last: str = "Beispiel", **more: Any) -> RegisterPerson:
        """Stores a person with the next member number.

        :param first: First name.
        :param last: Last name.
        :param more: Further columns.
        :return: The person.
        """
        self.numbers += 1
        row = RegisterPerson(
            account_id=self.account_id,
            member_number=str(self.numbers),
            first_name=first,
            last_name=last,
            **more,
        )
        self.db.add(row)
        self.db.flush()
        return row

    def assign(self, person: RegisterPerson, kind: RegisterFeeKind, **more: Any) -> Any:
        """Assigns a fee.

        :param person: The person.
        :param kind: The kind.
        :param more: Further columns.
        :return: The assignment, from 2020 on unless told otherwise.
        """
        values = {"valid_from": date(2020, 1, 1)} | more
        row = RegisterPersonFee(
            account_id=self.account_id, person_id=person.id, fee_kind_id=kind.id, **values
        )
        self.db.add(row)
        self.db.flush()
        return row

    def bank(self, person: RegisterPerson, iban: str = IBAN, **more: Any) -> RegisterBankAccount:
        """Gives a person an account and a mandate.

        :param person: The person.
        :param iban: Their IBAN, empty for none.
        :param more: Further columns.
        :return: The bank data, of somebody who pays by direct debit unless told otherwise.
        """
        values = {
            "payment_method": PaymentMethod.DIRECT_DEBIT,
            "mandate_reference": f"M-{person.member_number}",
            "mandate_date": date(2025, 11, 3),
        } | more
        row = RegisterBankAccount(
            person_id=person.id,
            account_id=self.account_id,
            iban_token=data_crypto.encrypt(self.settings, iban) if iban else "",
            iban_hint=fees.iban_hint(iban) if iban else "",
            **values,
        )
        self.db.add(row)
        self.db.flush()
        return row

    def payer(self, first: str, kind: RegisterFeeKind, **bank: Any) -> RegisterPerson:
        """Stores a person who pays a kind by direct debit.

        :param first: First name.
        :param kind: The kind.
        :param bank: Columns of the bank data.
        :return: The person.
        """
        person = self.person(first)
        self.assign(person, kind)
        self.bank(person, **bank)
        return person

    def status(self, person: RegisterPerson, meaning: StatusMeaning, since: date) -> None:
        """Gives a person a status.

        :param person: The person.
        :param meaning: What it means.
        :param since: First day.
        """
        value = self.db.scalars(
            select(RegisterValue).where(
                RegisterValue.account_id == self.account_id, RegisterValue.meaning == meaning
            )
        ).first()
        assert value is not None
        self.db.add(RegisterStatusPeriod(person_id=person.id, value_id=value.id, valid_from=since))
        self.db.flush()

    def draft(self, *kinds: RegisterFeeKind, **more: Any) -> RegisterFeeRun:
        """Prepares a run for what is due from January to March.

        :param kinds: The kinds.
        :param more: Further ``RunFields``.
        :return: The draft.
        """
        values = {"title": "Beiträge 2027", "due_to": QUARTER_END, "collect_on": date(2027, 4, 1)}
        return fee_runs.create_run(
            self.db,
            self.ctx,
            fee_runs.RunFields(kind_ids=[kind.id for kind in kinds], **(values | more)),
        )

    def preview(self, run: RegisterFeeRun) -> fee_preview.Preview:
        """Works out what a run would do.

        :param run: A draft.
        :return: The preview.
        """
        return fee_preview.build(self.db, self.settings, run)

    def close(self, run: RegisterFeeRun, fingerprint: str | None = None) -> RegisterFeeRun:
        """Closes a run the way somebody does who just looked at it.

        :param run: The draft.
        :param fingerprint: What they saw, the preview of now when left out.
        :return: The run.
        """
        seen = fingerprint or self.preview(run).fingerprint
        return fee_runs.close_run(self.db, self.settings, self.ctx, run.id, seen)

    def give_iban(self, person: RegisterPerson, iban: str, **more: Any) -> RegisterBankAccount:
        """Saves the form of the bank data with another account, as a member who moved banks.

        :param person: The person.
        :param iban: Their new IBAN.
        :param more: Further fields, else the form sends what is stored.
        :return: The bank data.
        """
        row = self.db.get_one(RegisterBankAccount, person.id)
        names = ("mandate_reference", "mandate_date", "mandate_first_used", "mandate_last_used")
        kept = {name: getattr(row, name) for name in names}
        return fees.set_bank(self.db, self.settings, self.ctx, person, kept | {"iban": iban} | more)

    def closed(self, *kinds: RegisterFeeKind, **more: Any) -> RegisterFeeRun:
        """Prepares and closes a run.

        :param kinds: The kinds.
        :param more: Further ``RunFields``.
        :return: The run.
        """
        return self.close(self.draft(*kinds, **more))

    def file(self, run: RegisterFeeRun) -> bytes:
        """Reads the file of a run.

        :param run: The run.
        :return: Its bytes.
        """
        return fee_runs.run_file(self.db, self.settings, self.ctx, run.id)[1]

    def xml(self, run: RegisterFeeRun) -> ElementTree.Element:
        """Parses the file of a run.

        :param run: The run.
        :return: The root element.
        """
        return ElementTree.fromstring(self.file(run))


def make_club(
    db: Session,
    settings: Settings,
    slug: str = "beispiel",
    account: Account | None = None,
    permissions: frozenset[str] = frozenset({READ, FEES, SETUP}),
) -> Club:
    """Creates a club with a creditor id and an account for the credit.

    :param db: Database session, committed.
    :param settings: Settings of the app; they get a key for the bank data.
    :param slug: Slug of the group.
    :param account: Account of the group, the default one when left out.
    :param permissions: What the member of the context may do.
    :return: The club.
    """
    if not data_crypto.available(settings):
        settings.data_encryption_key = SecretStr(data_crypto.new_key())
    group = make_group(db, slug, "Stadtkapelle Beispielstadt", account)
    switch_modules(db, group, {*group.enabled_modules, "mitglieder"})
    fees.set_creditor_id(db, group.account_id, CREDITOR)
    fees.set_club_account(
        db,
        settings,
        group.account_id,
        {"iban": CLUB_IBAN, "account_holder": "Stadtkapelle Beispielstadt e.V."},
    )
    user = make_user(db, "Kassier")
    membership = add_member(db, group, user, Role.MEMBER, extra_roles=())
    db.commit()
    return Club(db, settings, group, GroupContext(group, user, membership, permissions))
