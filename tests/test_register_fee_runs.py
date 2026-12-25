# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the fee runs (#720): what is charged, the preview, closing, the file, taking it back.

What matters most is that nobody pays twice: the same period is never charged again, not by a
second run, not after the rhythm of a kind changed, not after a run that saw something else. Two
runs closed at the very same moment are tested in ``test_races.py``, the file itself in
``test_sepa_direct_debit.py``. Clubs, people and amounts are invented.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.factories import make_user
from tests.fee_run_helpers import CLUB_IBAN, CREDITOR, IBAN, NS, TODAY, Club, make_club, stop_clock
from tutti import data_crypto
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    DebitSequence,
    FeeChargeStatus,
    FeeRhythm,
    FeeRunStatus,
    PaymentMethod,
    RegisterBankAccess,
    RegisterBankAccount,
    RegisterFeeCharge,
    RegisterFeeCoverage,
    RegisterFeeDebit,
    RegisterFeeDebitCharge,
    RegisterFeeRun,
    RegisterSettings,
    StatusMeaning,
)
from tutti.modules.mitglieder import bank_log, fee_charges, fee_runs, fees
from tutti.modules.mitglieder.fee_preview import Blocker, Caution, Problem, Skipped
from tutti.modules.mitglieder.fees import MandateState, RegisterFeeError

PAY_DAY = date(2027, 4, 1)


@pytest.fixture
def club(db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Club:
    """Creates the club and stops the clock.

    :param db_session: Database session.
    :param settings: Settings of the app.
    :param monkeypatch: Patches the clock.
    :return: The club.
    """
    stop_clock(monkeypatch)
    return make_club(db_session, settings)


def charges(club: Club) -> list[RegisterFeeCharge]:
    """Reads all charges of the club.

    :param club: The club.
    :return: By payer and due day.
    """
    return fee_charges.list_charges(club.db, club.account_id)[0]


def refused(code: int = 409) -> pytest.RaisesExc[RegisterFeeError]:
    """Expects that something is refused.

    :param code: HTTP status of the answer.
    :return: The context manager.
    """
    return pytest.raises(RegisterFeeError, check=lambda error: error.status == code)


# ---- the preview ---------------------------------------------------------------------------


def test_the_preview_charges_what_is_due(club: Club) -> None:
    """Only due days of the run count, with the amount of the person, and free members pay none."""
    yearly, monthly = (
        club.kind(),
        club.kind("Probe", "5.00", rhythm=FeeRhythm.MONTHLY, due_month=1),
    )
    summer = club.kind("Sommer", due_month=7)
    anna, bernd = club.payer("Anna", yearly), club.person("Bernd")
    club.assign(anna, monthly)
    club.assign(anna, summer)
    club.assign(bernd, yearly, amount=Decimal("12.50"))
    club.assign(club.person("Clara"), yearly, exempt=True)
    club.assign(club.person("Dora"), yearly, amount=Decimal(0))
    # Ended before and starting after the day it is due
    club.assign(club.person("Emil"), yearly, valid_to=date(2027, 1, 31))
    club.assign(club.person("Fritz"), yearly, valid_from=date(2027, 2, 2))
    # The last day still counts
    club.assign(club.person("Gerda"), yearly, valid_to=date(2027, 2, 1))

    preview = club.preview(club.draft(yearly, monthly, summer))
    assert [(each.payer.first_name, each.amount) for each in preview.positions] == [
        ("Anna", Decimal("45.00")),
        ("Bernd", Decimal("12.50")),
        ("Gerda", Decimal("30.00")),
    ]
    first = preview.positions[0]
    assert [(item.title, item.due_on) for item in first.items] == [
        ("Probe", date(2027, 1, 1)),
        ("Jahresbeitrag", date(2027, 2, 1)),
        ("Probe", date(2027, 2, 1)),
        ("Probe", date(2027, 3, 1)),
    ]
    assert first.debited and first.sequence == DebitSequence.FIRST
    assert preview.debits.count == 1 and preview.debits.amount == Decimal("45.00")
    assert preview.others.count == 2 and preview.others.amount == Decimal("42.50")
    assert preview.blockers == () and preview.skipped == ()


def test_a_payer_pays_for_others_in_one_debit(club: Club) -> None:
    """Fees of the children go to the account of the parent, each one as a charge of its own."""
    kind = club.kind()
    mother, lena, jonas = club.payer("Maria", kind), club.person("Lena"), club.person("Jonas")
    club.assign(lena, kind, payer_person_id=mother.id, amount=Decimal("10.00"))
    club.assign(jonas, kind, payer_person_id=mother.id)
    run = club.closed(kind)
    (debit,) = fee_runs.run_debits(club.db, run)
    assert debit.amount == Decimal("70.00") and debit.payer_person_id == mother.id
    assert {(each.person_name, each.amount) for each in charges(club)} == {
        ("Maria Beispiel", Decimal("30.00")),
        ("Lena Beispiel", Decimal("10.00")),
        ("Jonas Beispiel", Decimal("30.00")),
    }


def test_a_family_fee_is_charged_once(club: Club) -> None:
    """The family pays one amount, also when somebody joins it later."""
    kind = club.kind("Familie", "50.00", family=True)
    mother, lena = club.payer("Maria", kind), club.person("Lena")
    club.assign(lena, kind, payer_person_id=mother.id, amount=Decimal("99.00"))
    run = club.closed(kind)
    (charge,) = charges(club)
    assert charge.amount == Decimal("50.00") and run.charge_count == 1
    covered = club.db.scalar(select(func.count()).select_from(RegisterFeeCoverage))
    assert covered == 2

    club.assign(club.person("Nico"), kind, payer_person_id=mother.id)
    preview = club.preview(club.draft(kind))
    assert preview.positions == () and preview.skipped == ()


def test_a_family_without_its_payer_pays_the_highest_amount(club: Club) -> None:
    """Without an assignment of the payer the highest amount of the family counts."""
    kind = club.kind("Familie", "50.00", family=True)
    father = club.person("Paul")
    for name, amount in (("Lena", "20.00"), ("Jonas", None)):
        club.assign(
            club.person(name),
            kind,
            payer_person_id=father.id,
            amount=Decimal(amount) if amount else None,
        )
    (position,) = club.preview(club.draft(kind)).positions
    assert position.payer.id == father.id and position.amount == Decimal("50.00")


def test_a_family_member_who_paid_alone_is_shown(club: Club) -> None:
    """When only a child was charged before, the family is not charged but named."""
    kind = club.kind("Familie", "50.00", family=True)
    lena = club.payer("Lena", kind)
    club.closed(kind)
    mother = club.person("Maria")
    club.assign(mother, kind)
    club.db.scalars(
        select(fees.RegisterPersonFee).where(fees.RegisterPersonFee.person_id == lena.id)
    ).one().payer_person_id = mother.id
    club.db.flush()
    preview = club.preview(club.draft(kind))
    assert preview.positions == ()
    assert [(each.person.id, each.reason, each.charged_to) for each in preview.skipped] == [
        (each.id, Skipped.OTHER_FAMILY, "Lena Beispiel") for each in (lena, mother)
    ]


@pytest.mark.parametrize("separate", [False, True], ids=["one run", "a run each"])
@pytest.mark.parametrize("numbers", ["ABCD", "DCBA", "CADB"])
@pytest.mark.parametrize(
    "pays",
    [
        ["AB", "BA"],
        ["AB", "BC", "CA"],
        ["AC", "BA"],
        ["BA", "AC"],
        ["AB", "BC", "CD", "DA"],
        ["AB", "BC", "CD"],
        ["CD", "BC", "AB"],
    ],
    ids=[
        "each other",
        "circle",
        "chain",
        "chain from its end",
        "circle of four",
        "chain of four",
        "chain of four from its end",
    ],
)
def test_families_that_share_somebody_pay_once(
    club: Club, pays: list[str], numbers: str, separate: bool
) -> None:
    """One amount for all who pay for each other, however they are entered; the rest is named."""
    kind = club.kind("Familie", "50.00", family=True)
    # Who has the lowest number pays, so every order of them has to come out the same
    people = {name: club.person(name) for name in numbers}
    # Somebody else's family is not held up by it
    other = club.person("Other")
    club.assign(other, kind)
    club.closed(kind)
    for payer, person in pays:
        club.assign(people[person], kind, payer_person_id=people[payer].id)
        if separate and club.preview(club.draft(kind)).positions:
            club.closed(kind)
    if not separate:
        draft = club.draft(kind)
        before = club.preview(draft).skipped
        run = club.close(draft)
        assert (run.charge_count, run.charge_total) == (1, Decimal("50.00"))
    (charge,) = [each for each in charges(club) if each.payer_person_id != other.id]
    after = club.preview(club.draft(kind))
    assert after.positions == () and charge.amount == Decimal("50.00")
    # Named are all who somebody else than the one charged pays for, before and after the run
    assert separate or after.skipped == before
    left_out = {(people[one].id, people[two].id) for one, two in pays}
    left_out = {each for each in left_out if each[0] != charge.payer_person_id}
    assert left_out and {(each.payer.id, each.person.id) for each in after.skipped} == left_out
    for each in after.skipped:
        assert (each.reason, each.charged_to) == (Skipped.OTHER_FAMILY, charge.payer_name)


def test_a_family_of_somebody_in_another_family_is_not_forgotten(club: Club) -> None:
    """Bernd pays for Anna, she pays for Clara: Clara is named until somebody sorts it out."""
    kind = club.kind("Familie", "50.00", family=True)
    anna, bernd = club.person("Anna"), club.person("Bernd")
    club.assign(anna, kind, payer_person_id=bernd.id)
    club.closed(kind)
    clara = club.person("Clara")
    fee = club.assign(clara, kind, payer_person_id=anna.id)
    preview = club.preview(club.draft(kind))
    assert preview.positions == ()
    assert [(each.person.id, each.reason) for each in preview.skipped] == [
        (clara.id, Skipped.OTHER_FAMILY)
    ]
    # One payer for all of them: Clara is covered by what Bernd paid
    fee.payer_person_id = bernd.id
    club.db.flush()
    preview = club.preview(club.draft(kind))
    assert preview.positions == () and preview.skipped == ()


@pytest.mark.parametrize("meaning", [StatusMeaning.LEFT, StatusMeaning.DECEASED])
def test_who_has_left_is_not_charged_but_named(club: Club, meaning: StatusMeaning) -> None:
    """A fee that was not ended with the membership costs nothing; the treasurer sees it."""
    kind = club.kind()
    anna, bernd = club.payer("Anna", kind), club.payer("Bernd", kind)
    club.status(anna, meaning, date(2026, 12, 31))
    # Left after the day it was due: still owes the fee
    club.status(bernd, StatusMeaning.LEFT, date(2027, 2, 20))
    preview = club.preview(club.draft(kind))
    assert [each.payer.id for each in preview.positions] == [bernd.id]
    assert [(each.person.id, each.reason) for each in preview.skipped] == [(anna.id, Skipped.LEFT)]


@pytest.mark.parametrize(
    ("bank", "problems"),
    [
        ({"iban": ""}, {Problem.NO_IBAN}),
        ({"iban": "CH9300762011623852957"}, {Problem.IBAN_ABROAD}),
        ({"mandate_reference": None, "mandate_date": None}, {Problem.NO_MANDATE}),
        ({"mandate_date": date(2027, 3, 2)}, {Problem.NO_MANDATE}),
        ({"mandate_date": date(2024, 3, 1)}, {Problem.MANDATE_EXPIRED}),
        (
            {"mandate_date": date(2020, 3, 1), "mandate_last_used": date(2024, 3, 1)},
            {Problem.MANDATE_EXPIRED},
        ),
    ],
)
def test_a_direct_debit_with_a_problem_stays_open(
    club: Club, bank: dict, problems: set[Problem]
) -> None:
    """Without a valid mandate and an IBAN nothing is debited; the next run collects the charge."""
    kind = club.kind()
    anna = club.payer("Anna", kind, **bank)
    draft = club.draft(kind)
    (position,) = club.preview(draft).positions
    assert set(position.problems) == problems and not position.debited
    run = club.close(draft)
    assert run.debit_count == 0 and run.charge_count == 1
    with refused():
        club.file(run)

    row = club.db.get_one(RegisterBankAccount, anna.id)
    club.db.delete(row)
    club.db.flush()
    club.bank(anna)
    again = club.closed(kind)
    assert (again.charge_count, again.debit_count) == (1, 1)
    (charge,) = charges(club)
    assert charge.run_id == run.id and charge.status == FeeChargeStatus.PAID


def test_a_payer_who_died_is_not_debited(club: Club) -> None:
    """A mandate ends with the death of the payer, also for the fees of somebody else."""
    kind = club.kind()
    father, lena = club.person("Paul"), club.person("Lena")
    club.bank(father)
    club.assign(lena, kind, payer_person_id=father.id)
    club.status(father, StatusMeaning.DECEASED, date(2027, 2, 10))
    (position,) = club.preview(club.draft(kind)).positions
    assert position.problems == (Problem.PAYER_DECEASED,) and not position.debited


def test_another_kind_in_the_same_period_is_pointed_out(club: Club) -> None:
    """Who changed the kind after paying is about to pay both, so the preview says so."""
    full, reduced, extra = club.kind(), club.kind("Ermäßigt", "15.00"), club.kind("Zuschlag")
    anna = club.payer("Anna", full)
    bernd = club.payer("Bernd", full)
    club.closed(full)
    for fee in fees.person_fees(club.db, anna):
        fee.entry.valid_to = date(2027, 1, 31)
    club.assign(anna, reduced)
    # Beside the first one: no reason to wonder
    club.assign(bernd, extra)
    preview = club.preview(club.draft(reduced, extra))
    assert [(each.payer.first_name, each.items[0].other_kind) for each in preview.positions] == [
        ("Anna", "Jahresbeitrag"),
        ("Bernd", ""),
    ]


# ---- drafts --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "field"),
    [
        ({"title": " "}, "title"),
        ({"title": "x" * 101}, "title"),
        ({"due_from": date(2027, 4, 1)}, "due_to"),
        ({"due_from": date(2026, 1, 1)}, "due_from"),
        ({"collect_on": date(2027, 3, 30)}, "collect_on"),
        # Good Friday of 2027 is the 26th of March, Easter Monday the 29th
        ({"due_to": date(2027, 3, 1), "collect_on": date(2027, 3, 29)}, "collect_on"),
        ({"due_to": date(2027, 3, 1), "collect_on": date(2027, 3, 2)}, "collect_on"),
        ({"collect_on": date(2027, 6, 1)}, "collect_on"),
    ],
)
def test_a_draft_needs_sensible_days(club: Club, fields: dict, field: str) -> None:
    """Days in the wrong order, no bank days and days the bank does not take are refused."""
    kind = club.kind()
    with refused(422) as error:
        club.draft(kind, **fields)
    assert error.value.field == field
    draft = club.draft(kind)
    with refused(422):
        fee_runs.update_run(club.db, club.account_id, draft.id, fee_runs.RunFields(**fields))


def test_a_draft_keeps_the_old_days_it_holds(club: Club) -> None:
    """Days from before the limits are taken as long as nobody changes them (#1183)."""
    draft = club.draft(club.kind())
    draft.due_from, draft.due_to = date(1885, 1, 1), date(1885, 3, 31)
    club.db.flush()
    kept = fee_runs.RunFields(title="Alt", due_from=draft.due_from, due_to=draft.due_to)
    assert fee_runs.update_run(club.db, club.account_id, draft.id, kept).title == "Alt"
    with refused(422) as error:
        fee_runs.update_run(
            club.db, club.account_id, draft.id, fee_runs.RunFields(due_to=date(1885, 3, 30))
        )
    assert error.value.field == "due_to"
    assert draft.due_to == date(1885, 3, 31)


def test_a_draft_needs_kinds_of_the_club(club: Club) -> None:
    """No kind is refused, one of another club does not exist here."""
    with refused(422):
        club.draft()
    other = make_club(
        club.db,
        club.settings,
        "fremd",
        create_account(club.db, "Fremd", [make_user(club.db, "Fremd")]),
    )
    kind = other.kind()
    other.assign(other.person("Xaver"), kind)
    with refused(404):
        club.draft(kind)
    foreign = other.closed(kind)
    for call in (
        lambda: fee_runs.find_run(club.db, club.account_id, foreign.id),
        lambda: club.close(foreign, "x"),
        lambda: club.file(foreign),
        lambda: fee_runs.cancel_run(club.db, club.ctx, foreign.id),
        lambda: fee_runs.delete_run(club.db, club.account_id, foreign.id),
    ):
        with refused(404):
            call()


def test_a_draft_changes_and_goes(club: Club) -> None:
    """Name, days, kinds and who is left out change until the run is closed."""
    first, second = club.kind(), club.kind("Zuschlag", "5.00")
    anna = club.payer("Anna", first)
    club.assign(anna, second)
    bernd = club.payer("Bernd", first)
    draft = club.draft(first)
    fee_runs.update_run(
        club.db,
        club.account_id,
        draft.id,
        fee_runs.RunFields(title=" Neuer  Name ", kind_ids=[second.id]),
    )
    assert draft.title == "Neuer Name"
    assert [each.amount for each in club.preview(draft).positions] == [Decimal("5.00")]
    assert fee_runs.run_kinds(club.db, [draft.id]) == {draft.id: [second]}

    fee_runs.update_run(
        club.db, club.account_id, draft.id, fee_runs.RunFields(kind_ids=[first.id, second.id])
    )
    for _ in range(2):
        fee_runs.set_excluded(club.db, club.account_id, draft.id, anna.id, True)
    preview = club.preview(draft)
    assert [(each.payer.id, each.excluded) for each in preview.positions] == [
        (anna.id, True),
        (bernd.id, False),
    ]
    assert preview.debits.amount == Decimal("30.00")
    fee_runs.set_excluded(club.db, club.account_id, draft.id, anna.id, False)
    assert club.preview(draft).debits.count == 2
    fee_runs.delete_run(club.db, club.account_id, draft.id)
    assert fee_runs.list_runs(club.db, club.account_id) == ([], 0)


def test_blockers_tell_what_is_missing(club: Club, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without creditor id, account, key or a day the bank takes no file can be made."""
    kind = club.kind()
    draft = club.draft(kind)
    assert club.preview(draft).blockers == (Blocker.EMPTY,)
    with refused():
        club.close(draft)
    club.payer("Anna", kind)
    fees.set_creditor_id(club.db, club.account_id, "")
    fees.set_club_account(club.db, club.settings, club.account_id, {"clear_iban": True})
    stop_clock(monkeypatch, date(2027, 3, 31))
    assert club.preview(draft).blockers == (
        Blocker.COLLECT_TOO_SOON,
        Blocker.NO_CREDITOR_ID,
        Blocker.NO_BANK_ACCOUNT,
    )
    with refused():
        club.close(draft)
    club.settings.data_encryption_key = SecretStr("")
    assert Blocker.DATA_LOCKED in club.preview(draft).blockers


def test_a_run_without_a_direct_debit_needs_no_bank(club: Club) -> None:
    """A club whose members all transfer closes a run too, it only charges."""
    kind = club.kind()
    club.assign(club.person("Anna"), kind)
    fees.set_creditor_id(club.db, club.account_id, "")
    run = club.closed(kind)
    assert (run.charge_count, run.debit_count) == (1, 0)
    (charge,) = charges(club)
    assert charge.status == FeeChargeStatus.OPEN and not charge.to_collect
    with refused() as error:
        club.file(run)
    assert error.value.api_code == "nothing_to_download"


# ---- closing -------------------------------------------------------------------------------


def test_a_club_that_never_saved_a_setting_closes_a_run(club: Club) -> None:
    """The row of the settings appears with the lock of closing, which changes nothing."""
    club.db.delete(club.db.get_one(RegisterSettings, club.account_id))
    kind = club.kind()
    club.assign(club.person("Anna"), kind)
    club.db.commit()
    run = club.closed(kind)
    assert (run.status, run.charge_count) == (FeeRunStatus.CLOSED, 1)


def test_closing_writes_everything_down(club: Club) -> None:
    """Charges, debits, sums and the use of the mandate are written, the file is encrypted."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    club.assign(club.person("Bernd"), kind)
    run = club.closed(kind)
    assert run.status == FeeRunStatus.CLOSED and run.closed_by_id == club.ctx.user.id
    assert (run.charge_count, run.charge_total) == (2, Decimal("60.00"))
    assert (run.debit_count, run.debit_total) == (1, Decimal("30.00"))
    assert run.file_token and b"DE89" not in run.file_token.encode()
    paid, still_open = charges(club)
    assert (paid.status, paid.paid_on, paid.paid_via) == (
        FeeChargeStatus.PAID,
        PAY_DAY,
        PaymentMethod.DIRECT_DEBIT,
    )
    assert (paid.period_from, paid.period_to) == (date(2027, 1, 1), date(2027, 12, 31))
    assert still_open.status == FeeChargeStatus.OPEN and not still_open.to_collect
    bank = club.db.get_one(RegisterBankAccount, anna.id)
    assert (bank.mandate_first_used, bank.mandate_last_used) == (PAY_DAY, PAY_DAY)
    (debit,) = fee_runs.run_debits(club.db, run)
    assert debit.end_to_end_id == f"{run.reference}-1"
    assert debit.purpose == f"Nr. {anna.member_number}: Jahresbeitrag 2027"


def test_nobody_pays_twice(club: Club) -> None:
    """A second run for the same days, a longer one and one with a new rhythm charge nothing."""
    kind = club.kind()
    club.payer("Anna", kind)
    club.assign(club.person("Bernd"), kind)
    club.closed(kind)
    assert club.preview(club.draft(kind)).positions == ()
    with refused():
        club.closed(kind)
    longer = club.draft(kind, due_from=date(2026, 6, 1), due_to=date(2027, 4, 1))
    assert club.preview(longer).positions == ()

    kind.rhythm, kind.due_month = FeeRhythm.QUARTERLY, 1
    club.db.flush()
    assert club.preview(club.draft(kind)).positions == ()
    assert len(charges(club)) == 2


def test_the_first_debit_is_the_first_only_once(club: Club) -> None:
    """FRST only for the first debit of a mandate, a new mandate starts over."""
    kind = club.kind(rhythm=FeeRhythm.MONTHLY, due_month=1)
    anna = club.payer("Anna", kind)
    club.payer("Bernd", kind, mandate_first_used=date(2026, 12, 1))
    first = club.closed(kind, due_to=date(2027, 1, 31))
    assert [each.sequence for each in fee_runs.run_debits(club.db, first)] == [
        DebitSequence.FIRST,
        DebitSequence.RECURRING,
    ]
    second = club.closed(kind, due_to=date(2027, 2, 28))
    assert {each.sequence for each in fee_runs.run_debits(club.db, second)} == {
        DebitSequence.RECURRING
    }
    bank = club.db.get_one(RegisterBankAccount, anna.id)
    # Signed anew after the last debit was due
    bank.mandate_first_used = bank.mandate_last_used = date(2026, 12, 1)
    bank.mandate_date, bank.mandate_reference = date(2027, 2, 20), "NEU-1"
    club.db.flush()
    third = club.closed(kind)
    assert [each.sequence for each in fee_runs.run_debits(club.db, third)] == [
        DebitSequence.FIRST,
        DebitSequence.RECURRING,
    ]
    assert bank.mandate_first_used == PAY_DAY


def test_closing_needs_the_preview_somebody_saw(club: Club) -> None:
    """When something changed since the preview nothing is collected."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    draft = club.draft(kind)
    changes = (
        lambda: setattr(kind, "amount", Decimal("31.00")),
        lambda: club.payer("Bernd", kind),
        lambda: setattr(
            club.db.get_one(RegisterBankAccount, anna.id), "mandate_reference", "ANDERS"
        ),
        lambda: fee_runs.set_excluded(club.db, club.account_id, draft.id, anna.id, True),
        lambda: fee_runs.update_run(
            club.db,
            club.account_id,
            draft.id,
            fee_runs.RunFields(collect_on=date(2027, 4, 2)),
        ),
        lambda: fees.set_club_account(
            club.db, club.settings, club.account_id, {"account_holder": "Förderverein"}
        ),
    )
    for change in changes:
        seen = club.preview(draft).fingerprint
        assert seen == club.preview(draft).fingerprint
        change()
        club.db.flush()
        with refused() as error:
            club.close(draft, seen)
        assert error.value.api_code == "version_conflict"
    assert charges(club) == [] and draft.status == FeeRunStatus.DRAFT


def test_a_closed_run_does_not_change(club: Club) -> None:
    """Neither days nor people nor the run itself; a new amount does not reach it."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    run = club.closed(kind)
    before = club.file(run)
    for call in (
        lambda: fee_runs.update_run(
            club.db, club.account_id, run.id, fee_runs.RunFields(title="Neu")
        ),
        lambda: fee_runs.set_excluded(club.db, club.account_id, run.id, anna.id, True),
        lambda: fee_runs.delete_run(club.db, club.account_id, run.id),
        lambda: club.close(run, "x"),
    ):
        with refused() as error:
            call()
        assert error.value.api_code == "closed"
    kind.amount, kind.name = Decimal("99.00"), "Anders"
    club.db.flush()
    assert run.charge_total == Decimal("30.00") and charges(club)[0].title == "Jahresbeitrag"
    assert club.file(run) == before


def test_the_file_is_the_same_every_time_and_every_look_is_logged(club: Club) -> None:
    """Loading it again gives the same bytes, also with a new IBAN; the log names the people."""
    kind = club.kind()
    anna, bernd = club.payer("Anna", kind), club.payer("Bernd", kind)
    run = club.closed(kind)
    first = club.file(run)
    club.db.commit()
    fees.set_club_account(
        club.db, club.settings, club.account_id, {"iban": "DE75512108001245126199"}
    )
    club.db.delete(club.db.get_one(RegisterBankAccount, anna.id))
    club.db.commit()
    club.db.expire_all()
    assert club.file(run) == first
    seen = [
        (row.person_id, row.user_id)
        for row in club.db.scalars(
            select(RegisterBankAccess).where(RegisterBankAccess.action == bank_log.COLLECT)
        )
    ]
    # A second look within minutes is the same one
    assert sorted(seen) == sorted((each.id, club.ctx.user.id) for each in (anna, bernd))


def test_the_database_refuses_a_second_charge_and_a_second_debit(club: Club) -> None:
    """The keys hold even when the code before them makes a mistake."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    run = club.closed(kind)
    (charge,), (debit,) = charges(club), fee_runs.run_debits(club.db, run)
    club.db.commit()
    twin = {
        "account_id": club.account_id,
        "payer_name": "Anna",
        "payer_number": "1",
        "title": "Jahresbeitrag",
    }
    with pytest.raises(IntegrityError), club.db.begin_nested():
        club.db.add(
            RegisterFeeCoverage(
                account_id=club.account_id,
                person_id=anna.id,
                fee_kind_id=kind.id,
                period_from=date(2027, 1, 1),
                period_to=date(2027, 12, 31),
                charge_id=charge.id,
            )
        )
    second = RegisterFeeDebit(
        run_id=run.id,
        holder_name="Anna",
        mandate_reference="M",
        mandate_date=TODAY,
        sequence=DebitSequence.FIRST,
        amount=Decimal("30.00"),
        end_to_end_id="TUTTI-2",
        purpose="",
        **{key: twin[key] for key in ("account_id", "payer_name", "payer_number")},
    )
    club.db.add(second)
    club.db.flush()
    with pytest.raises(IntegrityError), club.db.begin_nested():
        club.db.add(
            RegisterFeeDebitCharge(
                debit_id=second.id, charge_id=charge.id, account_id=club.account_id
            )
        )
    assert debit.id != second.id


# ---- another account, another creditor -----------------------------------------------------


@pytest.mark.parametrize(
    "renewal", [{"mandate_reference": "M-101-2"}, {"mandate_date": date(2027, 2, 26)}]
)
def test_a_new_iban_needs_a_new_mandate(club: Club, renewal: dict) -> None:
    """The mandate was signed for the old account: nothing is collected until it is renewed."""
    kind = club.kind("Monatsbeitrag", "5.00", rhythm=FeeRhythm.MONTHLY)
    anna = club.payer("Anna", kind)
    club.closed(kind, due_to=date(2027, 1, 31), collect_on=date(2027, 3, 3))
    # The same IBAN again changes nothing
    assert not club.give_iban(anna, IBAN).mandate_outdated
    row = club.give_iban(anna, CLUB_IBAN)
    assert fees.mandate_state(row) == MandateState.IBAN_CHANGED
    draft = club.draft(kind)
    (position,) = club.preview(draft).positions
    assert position.problems == (Problem.IBAN_CHANGED,) and not position.debited
    # Neither a second save nor the way back over an empty field lifts it
    fees.set_bank(club.db, club.settings, club.ctx, anna, {"clear_iban": True})
    assert club.give_iban(anna, CLUB_IBAN).mandate_outdated

    row = club.give_iban(anna, "", **renewal)
    assert fees.mandate_state(row) == MandateState.ACTIVE
    assert (row.mandate_first_used, row.mandate_last_used) == (None, None)
    (debit,) = fee_runs.run_debits(club.db, club.close(draft))
    # The new mandate was never used
    assert debit.sequence == DebitSequence.FIRST


@pytest.mark.parametrize("emptied_first", [True, False])
def test_the_same_mandate_entered_again_is_no_new_one(club: Club, emptied_first: bool) -> None:
    """Emptying the day and typing it in again does not renew what was signed for the old IBAN."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    before = club.db.get_one(RegisterBankAccount, anna.id)
    old = {"mandate_reference": before.mandate_reference, "mandate_date": before.mandate_date}
    empty = {"mandate_reference": "", "mandate_date": ""}
    if emptied_first:
        club.give_iban(anna, "", **empty)
        # For the same account it is the same mandate
        assert fees.mandate_state(club.give_iban(anna, "", **old)) == MandateState.ACTIVE
        club.give_iban(anna, "", **empty)
        club.give_iban(anna, CLUB_IBAN)
    else:
        club.give_iban(anna, CLUB_IBAN, mandate_last_used=date(2026, 4, 1))
        club.give_iban(anna, "", **empty)
    row = club.db.get_one(RegisterBankAccount, anna.id)
    assert row.mandate_outdated and fees.mandate_state(row) == MandateState.NONE
    assert fees.mandate_state(club.give_iban(anna, "", **old)) == MandateState.IBAN_CHANGED
    club.give_iban(anna, "", **empty)
    row = club.give_iban(anna, "", **(old | {"mandate_date": date(2027, 2, 26)}))
    assert fees.mandate_state(row) == MandateState.ACTIVE and row.mandate_last_used is None


def test_an_iban_with_its_mandate_in_one_go(club: Club) -> None:
    """Both saved together, or the first IBAN after the mandate, holds right away."""
    kind = club.kind()
    anna, bernd = club.payer("Anna", kind), club.payer("Bernd", kind, iban="")
    row = club.give_iban(anna, CLUB_IBAN, mandate_reference="NEU-1", mandate_date=TODAY)
    assert fees.mandate_state(row) == MandateState.ACTIVE
    assert fees.mandate_state(club.give_iban(bernd, IBAN)) == MandateState.ACTIVE
    # An account the server cannot read any more may be another one
    row.iban_token = "unreadable"
    assert club.give_iban(anna, CLUB_IBAN).mandate_outdated


def test_another_creditor_has_to_be_confirmed(club: Club) -> None:
    """Mandates that were used name the former creditor; a new mandate names the new one."""
    kind = club.kind("Monatsbeitrag", "5.00", rhythm=FeeRhythm.MONTHLY)
    club.payer("Anna", kind)
    first = club.closed(kind, due_to=date(2027, 1, 31), collect_on=date(2027, 3, 3))
    assert first.creditor_id == CREDITOR
    fees.set_creditor_id(club.db, club.account_id, "DE98ZZZ01234567890")
    newcomer = club.draft(kind, due_from=date(2027, 2, 1), due_to=date(2027, 2, 28))
    preview = club.preview(newcomer)
    assert preview.warnings == (Caution.CREDITOR_ID_CHANGED,) and preview.blockers == ()
    with refused() as error:
        club.close(newcomer)
    assert error.value.api_code == "creditor_id_changed"
    fee_runs.close_run(
        club.db,
        club.settings,
        club.ctx,
        newcomer.id,
        preview.fingerprint,
        confirm_creditor_id=True,
    )
    # Confirmed once: the mandate was used for the new creditor since
    club.payer("Bernd", kind)
    assert club.preview(club.draft(kind)).warnings == ()


# ---- taking a run back ---------------------------------------------------------------------


def test_a_run_the_bank_refused_is_taken_back(club: Club) -> None:
    """Its charges go, mandates are unused again, and the next run collects as if for the first."""
    kind = club.kind()
    club.payer("Anna", kind)
    bernd = club.person("Bernd")
    club.assign(bernd, kind)
    run = club.closed(kind)
    paid = next(each for each in charges(club) if each.payer_person_id == bernd.id)
    fee_charges.record_payment(club.db, club.ctx, [paid.id], paid_on=TODAY)
    fee_runs.cancel_run(club.db, club.ctx, run.id)
    assert run.status == FeeRunStatus.CANCELLED and run.file_token == ""
    assert run.debit_total == Decimal("30.00")
    # What was paid in the meantime stays paid
    assert [each.payer_person_id for each in charges(club)] == [bernd.id]
    for call in (
        lambda: club.file(run),
        lambda: fee_runs.cancel_run(club.db, club.ctx, run.id),
        lambda: club.close(run, "x"),
    ):
        with refused():
            call()
    again = club.closed(kind)
    (debit,) = fee_runs.run_debits(club.db, again)
    assert debit.sequence == DebitSequence.FIRST and again.reference != run.reference
    assert club.xml(again).findtext(".//d:SeqTp", namespaces=NS) == "FRST"


def test_after_the_day_of_the_debit_it_takes_a_confirmation(
    club: Club, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bank may have the money by then, and the next run would take it a second time."""
    kind = club.kind()
    club.payer("Anna", kind)
    run = club.closed(kind)
    stop_clock(monkeypatch, run.collect_on)
    with refused() as error:
        fee_runs.cancel_run(club.db, club.ctx, run.id)
    assert error.value.api_code == "collection_due"
    assert run.status == FeeRunStatus.CLOSED and len(charges(club)) == 1
    fee_runs.cancel_run(club.db, club.ctx, run.id, confirm_not_collected=True)
    assert run.status == FeeRunStatus.CANCELLED and charges(club) == []


def test_a_run_without_debits_is_taken_back_any_time(
    club: Club, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing went to the bank, so there is nothing to confirm."""
    kind = club.kind()
    club.assign(club.person("Bernd"), kind)
    run = club.closed(kind)
    stop_clock(monkeypatch, run.collect_on)
    fee_runs.cancel_run(club.db, club.ctx, run.id)
    assert run.status == FeeRunStatus.CANCELLED


# ---- another key ---------------------------------------------------------------------------


def test_another_key_takes_the_files_and_the_account_along(
    club: Club, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the change of the key every file is the same and the former key is not needed."""
    kind = club.kind("Monatsbeitrag", "5.00", rhythm=FeeRhythm.MONTHLY)
    club.payer("Anna", kind)
    runs = [
        club.closed(kind, due_to=due_to, collect_on=day)
        for due_to, day in ((date(2027, 1, 31), date(2027, 3, 3)), (date(2027, 2, 28), PAY_DAY))
    ]
    before = [club.file(run) for run in runs]
    club.db.commit()
    # A block for each file: they are large
    monkeypatch.setattr(data_crypto, "REKEY_FILES", 1)
    settings = club.settings
    settings.data_encryption_key_previous = settings.data_encryption_key
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    assert data_crypto.rekey(club.db, settings) >= 4
    club.db.commit()
    settings.data_encryption_key_previous = SecretStr("")
    club.db.expire_all()
    assert [club.file(run) for run in runs] == before
    row = club.db.get_one(RegisterSettings, club.account_id)
    assert data_crypto.decrypt(settings, row.iban_token) == CLUB_IBAN


def test_taking_back_opens_charges_of_earlier_runs(club: Club) -> None:
    """A charge another run made stays and waits to be collected again."""
    kind = club.kind()
    anna = club.payer("Anna", kind, iban="")
    first = club.closed(kind)
    club.db.delete(club.db.get_one(RegisterBankAccount, anna.id))
    club.db.flush()
    club.bank(anna)
    second = club.closed(kind)
    fee_runs.cancel_run(club.db, club.ctx, second.id)
    (charge,) = charges(club)
    assert charge.run_id == first.id and charge.status == FeeChargeStatus.OPEN and charge.to_collect
    assert club.db.get_one(RegisterBankAccount, anna.id).mandate_first_used is None


def test_a_run_the_bank_carried_out_cannot_be_taken_back(club: Club) -> None:
    """Once a debit came back the bank did collect the others."""
    kind = club.kind()
    club.payer("Anna", kind)
    club.payer("Bernd", kind)
    run = club.closed(kind, due_to=date(2027, 2, 28), collect_on=date(2027, 3, 4))
    debit = fee_runs.run_debits(club.db, run)[0]
    with pytest.MonkeyPatch.context() as patch:
        stop_clock(patch, date(2027, 3, 10))
        fee_charges.return_debit(
            club.db, club.ctx, run, debit.id, fee_charges.ReturnedDebit(date(2027, 3, 9))
        )
    with refused() as error:
        fee_runs.cancel_run(club.db, club.ctx, run.id)
    assert error.value.api_code == "already_done"


def test_a_kind_a_run_charged_is_not_deleted(club: Club) -> None:
    """Deleting it would lose what the charges are for, archiving is offered instead."""
    kind = club.kind()
    anna = club.payer("Anna", kind)
    club.closed(kind)
    for row in fees.person_fees(club.db, anna):
        club.db.delete(row.entry)
    club.db.flush()
    with refused() as error:
        fees.delete_kind(club.db, club.account_id, kind)
    assert error.value.api_code == "in_use"


def test_the_list_shows_the_newest_first(club: Club) -> None:
    """The runs come in pages with their number."""
    kind = club.kind()
    drafts = [club.draft(kind, title=f"Lauf {number}") for number in range(3)]
    for number, draft in enumerate(drafts):
        draft.created_at += timedelta(minutes=number)
    club.db.flush()
    rows, total = fee_runs.list_runs(club.db, club.account_id, limit=2)
    assert [each.title for each in rows] == ["Lauf 2", "Lauf 1"] and total == 3
    assert club.db.scalar(select(func.count()).select_from(RegisterFeeRun)) == 3
