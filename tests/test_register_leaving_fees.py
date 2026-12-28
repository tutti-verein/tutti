# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the fees that end with a leaving (#1224).

Whoever leaves the club or dies has no running fee any more, and nobody else has one this person
paid. Every way to a leaving says so: the service, the bulk action, the API and the pages. All
people are invented.
"""

# ruff: noqa: F811
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.fee_run_helpers import Club, make_club
from tests.helpers import HTMX
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tests.test_register_people_pages import group, login, person, post, value  # noqa: F401
from tutti.bank_days import next_bank_day
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import standard_role
from tutti.models import (
    Group,
    ObjectEvent,
    RegisterFeeCharge,
    RegisterFeeKind,
    RegisterPerson,
    RegisterPersonFee,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.mitglieder import fee_preview, periods

DAY = timedelta(days=1)


def left(club: Club, meaning: StatusMeaning = StatusMeaning.LEFT) -> RegisterValue:
    """Finds the status of a leaving.

    :param club: The club.
    :param meaning: Left or deceased.
    :return: The status.
    """
    return club.db.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == club.account_id, RegisterValue.meaning == meaning
        )
    ).one()


def leave(club: Club, person: RegisterPerson, day: date | None, **more) -> periods.PeriodResult:  # noqa: ANN003
    """Lets a person leave.

    :param club: The club.
    :param person: The person.
    :param day: First day without the club.
    :param more: Further arguments of ``add_period``.
    :return: The outcome.
    """
    return periods.add_period(
        club.db, club.ctx, person, "status", ref_id=left(club).id, valid_from=day, **more
    )


def fee_logs(club: Club, person: RegisterPerson) -> list[list]:
    """Reads what the history of a person says about fees.

    :param club: The club.
    :param person: The person.
    :return: Before and after of each entry.
    """
    club.db.flush()
    rows = club.db.scalars(select(ObjectEvent).where(ObjectEvent.object_id == person.id))
    return [row.data["fees"] for row in rows if "fees" in (row.data or {})]


def test_running_fees_end_with_the_last_day_and_planned_ones_go(
    db_session: Session, settings: Settings
) -> None:
    """A fee that runs ends the day before, a planned one goes, one that is over stays."""
    club = make_club(db_session, settings)
    kind, drums = club.kind(), club.kind("Schlagzeugkurs")
    anna = club.person("Anna")
    day = today() + 10 * DAY
    running = club.assign(anna, kind)
    planned = club.assign(anna, drums, valid_from=day + 30 * DAY)
    over = club.assign(anna, drums, valid_to=date(2021, 12, 31))
    planned_id = planned.id

    result = leave(club, anna, day)

    assert running.valid_to == day - DAY
    assert over.valid_to == date(2021, 12, 31)
    assert db_session.get(RegisterPersonFee, planned_id) is None
    assert [(each.fee_kind_name, each.valid_to) for each in result.ended_fees] == [
        ("Jahresbeitrag", day - DAY),
        ("Schlagzeugkurs", None),
    ]
    assert not any(each.paid_for_other for each in result.ended_fees)
    before = "Jahresbeitrag ab 2020-01-01"
    assert [before, f"{before} bis {(day - DAY).isoformat()}"] in fee_logs(club, anna)
    assert any(entry[1] is None for entry in fee_logs(club, anna))


def test_fees_a_leaving_payer_pays_for_others_end_too(
    db_session: Session, settings: Settings
) -> None:
    """The fee of a child ends when the parent who pays it leaves, and the answer says so."""
    club = make_club(db_session, settings)
    kind = club.kind("Familienbeitrag", family=True)
    parent, child, other = club.person("Petra"), club.person("Lea"), club.person("Otto")
    club.assign(parent, kind)
    paid = club.assign(child, kind, payer_person_id=parent.id)
    untouched = club.assign(other, kind)

    result = leave(club, parent, today())

    assert paid.valid_to == today() - DAY and untouched.valid_to is None
    mine, theirs = result.ended_fees
    assert (mine.person_id, mine.paid_for_other) == (parent.id, False)
    assert (theirs.person_id, theirs.person_name, theirs.paid_for_other) == (
        child.id,
        "Lea Beispiel",
        True,
    )
    assert len(fee_logs(club, child)) == 1


def test_a_death_and_a_switch_end_the_fees_and_charges_stay(
    db_session: Session, settings: Settings
) -> None:
    """The switch to "Verstorben" does the same; what is charged already stays as it is."""
    club = make_club(db_session, settings)
    kind = club.kind()
    karl = club.person("Karl")
    fee = club.assign(karl, kind)
    # A whole year that is over: this one may have nothing due yet when the test runs in January
    year = today().year - 1
    run = club.draft(
        kind,
        due_from=date(year, 1, 1),
        due_to=date(year, 12, 31),
        collect_on=next_bank_day(today() + 20 * DAY),
    )
    club.close(run)
    charge = db_session.scalars(select(RegisterFeeCharge)).one()
    was = (charge.status, charge.amount)

    died = left(club, StatusMeaning.DECEASED)
    result = periods.switch_period(db_session, club.ctx, karl, "status", ref_id=died.id)

    assert fee.valid_to == today() - DAY and len(result.ended_fees) == 1
    db_session.refresh(charge)
    assert (charge.status, charge.amount) == was


def test_a_leaving_that_is_over_and_a_reentry_keep_the_fees(
    db_session: Session, settings: Settings
) -> None:
    """A break entered late ends nothing that runs today; a planned re-entry keeps its fee."""
    club = make_club(db_session, settings)
    kind = club.kind()
    anna, bert = club.person("Anna"), club.person("Bert")
    running = club.assign(anna, kind)
    result = leave(club, anna, date(2022, 1, 1), valid_to=date(2022, 12, 31))
    assert running.valid_to is None and result.ended_fees == []

    first = club.assign(bert, kind)
    back = today() + 400 * DAY
    again = club.assign(bert, kind, valid_from=back)
    result = leave(club, bert, today() + DAY, valid_to=back - DAY)
    assert first.valid_to == today() and again.valid_to is None
    assert db_session.get(RegisterPersonFee, again.id) is not None
    assert len(result.ended_fees) == 1


def test_a_leaving_entered_late_keeps_what_was_over(
    db_session: Session, settings: Settings
) -> None:
    """A fee that began after the leaving ends while it runs, an ended one is history."""
    club = make_club(db_session, settings)
    kind = club.kind()
    anna = club.person("Anna")
    day = today() - 100 * DAY
    over = club.assign(anna, kind, valid_from=day + DAY, valid_to=day + 5 * DAY)
    running = club.assign(anna, kind, valid_from=day + 20 * DAY)
    running_id = running.id
    leave(club, anna, day)
    assert over.valid_to == day + 5 * DAY
    kept = db_session.get(RegisterPersonFee, running_id)
    assert kept is not None and kept.valid_to == today() - DAY


def test_a_leaving_entered_late_ends_what_runs_yesterday(
    db_session: Session, settings: Settings
) -> None:
    """Who pays for somebody else since after the leaving: that fee ends, it is never deleted."""
    club = make_club(db_session, settings)
    kind = club.kind()
    petra, lea = club.person("Petra"), club.person("Lea")
    day = today() - 300 * DAY
    own = club.assign(petra, kind, amount=Decimal("12.50"))
    late = club.assign(petra, kind, valid_from=day + 20 * DAY)
    paid = club.assign(
        lea, kind, valid_from=day + 70 * DAY, payer_person_id=petra.id, amount=Decimal("9.00")
    )
    ids = [own.id, late.id, paid.id]

    result = leave(club, petra, day)

    db_session.expire_all()
    kept = [db_session.get(RegisterPersonFee, each) for each in ids]
    assert [each and each.valid_to for each in kept] == [today() - DAY] * 3
    assert [each and each.amount for each in kept] == [Decimal("12.50"), None, Decimal("9.00")]
    assert [each.valid_to for each in result.ended_fees] == [today() - DAY] * 3
    assert all(entry[1] is not None for entry in fee_logs(club, lea) + fee_logs(club, petra))


def test_a_wrong_year_takes_no_fee_away(db_session: Session, settings: Settings) -> None:
    """A leaving with a typing error ten years back leaves what was over and ends what runs."""
    club = make_club(db_session, settings)
    kind = club.kind()
    petra, lea = club.person("Petra"), club.person("Lea")
    day = today().replace(day=1) - 3650 * DAY
    over = club.assign(petra, kind, valid_from=day - 30 * DAY, valid_to=day + 90 * DAY)
    own = club.assign(petra, kind, valid_from=day + 100 * DAY)
    paid = club.assign(lea, kind, valid_from=day + 200 * DAY, payer_person_id=petra.id)
    ids = [over.id, own.id, paid.id]

    result = leave(club, petra, day)

    db_session.expire_all()
    ends = [db_session.get(RegisterPersonFee, each) for each in ids]
    assert [each and each.valid_to for each in ends] == [
        day + 90 * DAY,
        today() - DAY,
        today() - DAY,
    ]
    assert len(result.ended_fees) == 2


def test_a_fee_that_begins_today_ends_today_and_only_a_later_one_goes(
    db_session: Session, settings: Settings
) -> None:
    """A fee cannot end before it begins; one that begins tomorrow never comes to run."""
    club = make_club(db_session, settings)
    kind = club.kind()
    petra, lea = club.person("Petra"), club.person("Lea")
    first = club.assign(lea, kind, valid_from=today(), payer_person_id=petra.id)
    planned = club.assign(lea, kind, valid_from=today() + DAY, payer_person_id=petra.id)
    ids = [first.id, planned.id]

    result = leave(club, petra, today() - 40 * DAY)

    db_session.expire_all()
    kept = db_session.get(RegisterPersonFee, ids[0])
    assert kept is not None and kept.valid_to == today()
    assert db_session.get(RegisterPersonFee, ids[1]) is None
    assert [each.valid_to for each in result.ended_fees] == [today(), None]


def move(club: Club, person: RegisterPerson, period_id: uuid.UUID, **changes) -> list:  # noqa: ANN003
    """Changes a leaving.

    :param club: The club.
    :param person: The person.
    :param period_id: Id of the period.
    :param changes: Changes of ``update_period``.
    :return: The fees that ended with the change.
    """
    row = periods.find_period(club.db, person, "status", period_id)
    return periods.update_period(club.db, club.ctx, person, "status", row, changes).ended_fees


def test_a_moved_leaving_keeps_fees_given_after_it(db_session: Session, settings: Settings) -> None:
    """Who left and pays for somebody on purpose still does when the day of the leaving changes."""
    club = make_club(db_session, settings)
    kind = club.kind()
    petra, lea = club.person("Petra"), club.person("Lea")
    day = today() - 700 * DAY
    period = leave(club, petra, day).period
    began = club.assign(lea, kind, valid_from=day + 100 * DAY, payer_person_id=petra.id)
    # Given after the leaving too, but for the time from before it
    given = club.assign(lea, club.kind("Kurs"), payer_person_id=petra.id)
    planned = club.assign(lea, kind, valid_from=today() + 9 * DAY, payer_person_id=petra.id)
    ids = [began.id, given.id, planned.id]

    for changes in (
        {"valid_from": day + 5 * DAY},
        {"valid_from": day - 5 * DAY},
        {"valid_to": today() + 60 * DAY},
        {"valid_to": None},
        {"valid_from": None},
        {"valid_from": day},
    ):
        assert move(club, petra, period.id, **changes) == [], changes
        db_session.expire_all()
        kept = [db_session.get(RegisterPersonFee, each) for each in ids]
        assert [each is not None and each.valid_to is None for each in kept] == [True] * 3, changes


def test_a_leaving_that_was_over_ends_only_what_began_before_it(
    db_session: Session, settings: Settings
) -> None:
    """A break that turns into a leaving ends the old fee, not the one given since."""
    club = make_club(db_session, settings)
    kind = club.kind()
    petra, lea = club.person("Petra"), club.person("Lea")
    old = club.assign(petra, kind)
    day = today() - 700 * DAY
    period = leave(club, petra, day, valid_to=day + 100 * DAY).period
    given = club.assign(lea, kind, valid_from=day + 50 * DAY, payer_person_id=petra.id)
    assert old.valid_to is None

    ended = move(club, petra, period.id, valid_to=today())

    db_session.expire_all()
    assert (old.valid_to, given.valid_to) == (today() - DAY, None)
    assert [each.person_name for each in ended] == ["Petra Beispiel"]


@pytest.mark.parametrize("later", [None, 200], ids=["open", "later"])
def test_the_fees_of_a_return_that_is_called_off_go(
    db_session: Session, settings: Settings, later: int | None
) -> None:
    """Who does not come back as planned pays nothing from the day of the return on."""
    club = make_club(db_session, settings)
    kind = club.kind()
    petra, lea = club.person("Petra"), club.person("Lea")
    back = today() + 100 * DAY
    own = club.assign(petra, kind, valid_from=back + DAY)
    paid = club.assign(lea, kind, valid_from=back + DAY, payer_person_id=petra.id)
    period = leave(club, petra, today(), valid_to=back).period
    # Given despite the leaving: Petra goes on paying for the child
    given = club.assign(lea, club.kind("Kurs"), payer_person_id=petra.id)
    ids = [own.id, paid.id, given.id]

    ended = move(club, petra, period.id, valid_to=later and today() + later * DAY)

    db_session.expire_all()
    left_over = [db_session.get(RegisterPersonFee, fee_id) for fee_id in ids]
    assert left_over == [None, None, given]
    assert given.valid_to is None
    assert [(each.person_name, each.valid_to) for each in ended] == [
        ("Petra Beispiel", None),
        ("Lea Beispiel", None),
    ]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (StatusMeaning.LEFT, StatusMeaning.DECEASED),
        (StatusMeaning.DECEASED, StatusMeaning.LEFT),
    ],
)
def test_a_death_after_a_leaving_ends_what_was_given_since(
    db_session: Session, settings: Settings, before: StatusMeaning, after: StatusMeaning
) -> None:
    """Nobody who died goes on paying for somebody else, also when the days stay the same."""
    club = make_club(db_session, settings)
    petra, lea = club.person("Petra"), club.person("Lea")
    period = periods.add_period(
        club.db,
        club.ctx,
        petra,
        "status",
        ref_id=left(club, before).id,
        valid_from=today() - 400 * DAY,
    ).period
    given = club.assign(lea, club.kind(), valid_from=today() - 300 * DAY, payer_person_id=petra.id)

    ended = move(club, petra, period.id, ref_id=left(club, after).id)

    assert [each.fee_id for each in ended] == [given.id]
    assert given.valid_to == today() - DAY


def test_a_planned_leaving_moved_forward_takes_its_fees_along(
    db_session: Session, settings: Settings
) -> None:
    """What ended with the leaving ends earlier with it, and stays ended when it moves back."""
    club = make_club(db_session, settings)
    petra = club.person("Petra")
    fee = club.assign(petra, club.kind())
    period = leave(club, petra, today() + 60 * DAY).period
    assert fee.valid_to == today() + 59 * DAY
    assert len(move(club, petra, period.id, valid_from=today() + 30 * DAY)) == 1
    assert fee.valid_to == today() + 29 * DAY
    assert move(club, petra, period.id, valid_from=today() + 90 * DAY) == []
    assert fee.valid_to == today() + 29 * DAY


def test_a_run_names_what_fell_due_between_the_leaving_and_its_entry(
    db_session: Session, settings: Settings
) -> None:
    """The own fee is not charged any more, and the run says so; the child, who stays, still is."""
    club = make_club(db_session, settings)
    # A fee is due on day 28 at the latest
    due = today() - 30 * DAY
    due = due.replace(day=min(due.day, 28))
    kind = club.kind(due_month=due.month, due_day=due.day)
    petra, lea = club.person("Petra"), club.person("Lea")
    club.assign(petra, kind)
    club.assign(petra, club.kind("Kurs", due_month=due.month, due_day=due.day), exempt=True)
    club.assign(lea, kind, payer_person_id=petra.id, amount=Decimal("9.00"))
    run = club.draft(
        kind, due_from=due - DAY, due_to=due + DAY, collect_on=next_bank_day(today() + 20 * DAY)
    )
    before = club.preview(run)
    assert [each.amount for each in before.positions] == [Decimal("39.00")]

    leave(club, petra, today() - 60 * DAY)

    after = club.preview(run)
    assert [(each.payer.id, each.amount) for each in after.positions] == [
        (petra.id, Decimal("9.00"))
    ]
    assert [(each.person.id, each.reason, each.due_on) for each in after.skipped] == [
        (petra.id, fee_preview.Skipped.LEFT, due)
    ]


def test_a_leaving_on_an_unknown_day_ends_the_fees_yesterday(
    db_session: Session, settings: Settings
) -> None:
    """Nobody knows the day: from today on nothing is charged any more."""
    club = make_club(db_session, settings)
    anna = club.person("Anna")
    fee = club.assign(anna, club.kind())
    result = leave(club, anna, None)
    assert fee.valid_to == today() - DAY and len(result.ended_fees) == 1


def test_a_changed_leaving_moves_the_end_forward_and_an_unchanged_one_does_nothing(
    db_session: Session, settings: Settings
) -> None:
    """Changing a status into a leaving ends the fees, a new remark on it does not again."""
    club = make_club(db_session, settings)
    kind = club.kind()
    anna = club.person("Anna")
    fee = club.assign(anna, kind)
    active = club.db.scalars(
        select(RegisterValue).where(
            RegisterValue.account_id == club.account_id, RegisterValue.name == "Aktiv"
        )
    ).one()
    row = periods.add_period(
        db_session, club.ctx, anna, "status", ref_id=active.id, valid_from=today() - DAY
    )
    period = periods.find_period(db_session, anna, "status", row.period.id)
    result = periods.update_period(
        db_session, club.ctx, anna, "status", period, {"ref_id": left(club).id}
    )
    # Never before yesterday, also for a leaving of yesterday
    assert fee.valid_to == today() - DAY and len(result.ended_fees) == 1
    late = club.assign(anna, kind, valid_from=today() + 5 * DAY)
    result = periods.update_period(db_session, club.ctx, anna, "status", period, {"remark": "Neu"})
    assert result.ended_fees == [] and db_session.get(RegisterPersonFee, late.id) is not None


def give_fees(db: Session, group: Group, parent: RegisterPerson, child: RegisterPerson) -> None:
    """Gives a parent and a child the family fee that the parent pays.

    :param db: Database session, committed.
    :param group: A group of the club.
    :param parent: Who pays.
    :param child: Whose fee is paid.
    """
    kind = RegisterFeeKind(
        account_id=group.account_id, name="Familienbeitrag", amount=Decimal("50"), position=0
    )
    db.add(kind)
    db.flush()
    for who, payer in ((parent, None), (child, parent.id)):
        db.add(
            RegisterPersonFee(
                account_id=group.account_id,
                person_id=who.id,
                fee_kind_id=kind.id,
                valid_from=date(2020, 1, 1),
                payer_person_id=payer,
            )
        )
    db.commit()


def give_roles(env: Env, *keys: str) -> None:
    """Gives the member of the token several standard roles.

    :param env: The test world.
    :param keys: Keys of the standard roles.
    """
    env.membership.roles = [standard_role(env.db, env.group.id, key) for key in keys]
    env.db.commit()


def test_the_api_names_the_ended_fees(env: Env) -> None:
    """One person and the bulk action name them; the dry run does and changes nothing."""
    give_roles(env, "mitglieder", "kassier")
    parent, child = env.person("1", "Petra", "Muster"), env.person("2", "Lea", "Muster")
    give_fees(env.db, env.group, parent, child)
    status = env.value(ValueKind.STATUS, "Ausgetreten")
    day = today().isoformat()
    body = {
        "action": "assign",
        "kind": "status",
        "person_ids": [str(parent.id)],
        "value_id": str(status.id),
        "valid_from": day,
    }
    dry = env.client.post(
        f"{PEOPLE}/bulk-periods", json=body | {"dry_run": True}, headers=env.headers
    )
    assert dry.status_code == 200, dry.text
    ended = dry.json()["results"][0]["ended_fees"]
    assert [each["person_name"] for each in ended] == ["Petra Muster", "Lea Muster"]
    env.db.expire_all()
    assert all(fee.valid_to is None for fee in env.db.scalars(select(RegisterPersonFee)))

    made = env.client.post(
        f"{PEOPLE}/{parent.id}/status",
        json={"value_id": str(status.id), "valid_from": day},
        headers=env.headers,
    )
    assert made.status_code == 201, made.text
    assert made.json()["ended_fees"] == ended
    assert ended[1] == {
        "person_id": str(child.id),
        "person_name": "Lea Muster",
        "fee_kind_name": "Familienbeitrag",
        "valid_from": "2020-01-01",
        "valid_to": (today() - DAY).isoformat(),
        "paid_for_other": True,
    }


def test_the_pages_say_before_and_after_what_ends(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The dialog names the fees and whom the person pays for, the toast what ended."""
    login(db_session, group, client, settings, "mitglieder", "kassier")
    parent = person(db_session, group, "1", "Petra", "Muster")
    child = person(db_session, group, "2", "Lea", "Muster")
    give_fees(db_session, group, parent, child)
    status = value(db_session, group, ValueKind.STATUS, "Ausgetreten")
    sheet = f"/g/beispiel/register/people/{parent.id}"
    page = client.get(sheet).text
    assert "Damit enden auch diese Beiträge am Vortag" in page
    assert "Familienbeitrag von Lea Muster, den Petra Muster zahlt" in page
    assert f'<option value="{status.id}" data-counts-default="1" data-leaves' in page
    # Without a fee there is nothing to say
    alone = person(db_session, group, "3", "Otto", "Muster")
    assert "Damit enden" not in client.get(f"/g/beispiel/register/people/{alone.id}").text
    assert "Damit enden am Vortag, frühestens gestern, auch die laufenden Beiträge" in (
        client.get("/g/beispiel/register/people").text
    )

    day = today()
    post(
        client,
        f"{sheet}/periods/status",
        {"value_id": str(status.id), "valid_from": day.isoformat(), "valid_to": ""},
    )
    page = client.get(sheet).text
    assert "2 Beiträge beendet, davon 1 für eine andere Person." in page


def test_the_bulk_page_counts_the_ended_fees(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The list says how many fees ended and how many of them were paid for others."""
    login(db_session, group, client, settings, "mitglieder", "kassier")
    parent = person(db_session, group, "1", "Petra", "Muster")
    child = person(db_session, group, "2", "Lea", "Muster")
    give_fees(db_session, group, parent, child)
    status = value(db_session, group, ValueKind.STATUS, "Ausgetreten")
    post(
        client,
        "/g/beispiel/register/bulk",
        {
            "action": "assign",
            "kind": "status",
            "status_value": str(status.id),
            "day": today().isoformat(),
            "person_id": [str(parent.id)],
        },
    )
    page = client.get("/g/beispiel/register/people").text
    assert "2 Beiträge beendet, davon 1 für eine andere Person." in page
    assert "überschneidet" not in page


def test_who_keeps_the_card_index_only_learns_how_many_fees_end(env: Env) -> None:
    """Without the fees right the API and the history name no fee and nobody it is paid for."""
    env.give("mitglieder")
    parent, child = env.person("1", "Petra", "Muster"), env.person("2", "Lea", "Muster")
    give_fees(env.db, env.group, parent, child)
    status = env.value(ValueKind.STATUS, "Ausgetreten")
    url = f"{PEOPLE}/{parent.id}/status"
    body = {"value_id": str(status.id), "valid_from": today().isoformat()}
    bulk = {
        "action": "assign",
        "kind": "status",
        "person_ids": [str(parent.id)],
        "value_id": str(status.id),
        "dry_run": True,
    }
    answers = [
        env.client.post(f"{PEOPLE}/bulk-periods", json=bulk, headers=env.headers),
        env.client.post(url, params={"dry_run": True}, json=body, headers=env.headers),
        env.client.post(url, json=body, headers=env.headers),
    ]
    shown = [answers[0].json()["results"][0], *(each.json() for each in answers[1:])]
    for each in shown:
        assert (each["ended_fees"], each["ended_fee_count"]) == ([], 2)
    assert not any("Familienbeitrag" in each.text or "Lea" in each.text for each in answers)

    def told(person: RegisterPerson) -> list:
        """Reads what the history says about fees.

        :param person: The person.
        :return: Before and after of each entry.
        """
        page = env.client.get(f"{PEOPLE}/{person.id}/events", headers=env.headers).json()
        return [row["data"]["fees"] for row in page["items"] if "fees" in row["data"]]

    assert told(parent) == told(child) == [["", "geändert"]]
    give_roles(env, "mitglieder", "kassier")
    assert "Familienbeitrag ab 2020-01-01" in told(child)[0]


def test_a_dry_run_of_one_person_saves_nothing(env: Env) -> None:
    """Adding, switching and changing tell what would happen, also with a last day to come."""
    give_roles(env, "mitglieder", "kassier")
    parent, child = env.person("1", "Petra", "Muster"), env.person("2", "Lea", "Muster")
    give_fees(env.db, env.group, parent, child)
    left_id = str(env.value(ValueKind.STATUS, "Ausgetreten").id)
    active_id = str(env.value(ValueKind.STATUS, "Aktiv").id)
    url = f"{PEOPLE}/{parent.id}/status"
    made = env.client.post(
        url, json={"value_id": active_id, "valid_from": "2020-01-01"}, headers=env.headers
    ).json()
    assert (made["ended_fee_count"], made["kept_ended_fee_count"]) == (0, 0)
    env.db.expire_all()
    before = env.client.get(f"{PEOPLE}/{parent.id}", headers=env.headers).json()
    day, back = (today() + DAY).isoformat(), (today() + 90 * DAY).isoformat()
    calls = [
        ("POST", url, {"value_id": left_id, "valid_from": day, "valid_to": back}),
        ("POST", f"{url}/switch", {"value_id": left_id, "on": day, "valid_to": back}),
        ("PATCH", f"{url}/{made['period']['id']}", {"value_id": left_id, "valid_from": day}),
    ]
    for method, path, body in calls:
        dry = env.client.request(
            method, path, params={"dry_run": True}, json=body, headers=env.headers
        )
        assert dry.is_success, dry.text
        assert [each["valid_to"] for each in dry.json()["ended_fees"]] == [today().isoformat()] * 2
        assert env.client.get(f"{PEOPLE}/{parent.id}", headers=env.headers).json() == before
    env.db.expire_all()
    assert all(fee.valid_to is None for fee in env.db.scalars(select(RegisterPersonFee)))


def test_the_api_says_that_ended_fees_stay_ended(env: Env) -> None:
    """Moving a leaving and turning it into another status count them, the sheet does before."""
    env.give("mitglieder")
    parent, child = env.person("1", "Petra", "Muster"), env.person("2", "Lea", "Muster")
    give_fees(env.db, env.group, parent, child)
    status = env.value(ValueKind.STATUS, "Ausgetreten")
    sheet, url = f"{PEOPLE}/{parent.id}", f"{PEOPLE}/{parent.id}/status"
    body = {"value_id": str(status.id), "valid_from": (today() - 20 * DAY).isoformat()}
    made = env.client.post(url, json=body, headers=env.headers).json()
    period = f"{url}/{made['period']['id']}"

    def counted() -> list[int | None]:
        """Reads the numbers of the sheet.

        :return: One per status.
        """
        rows = env.client.get(sheet, headers=env.headers).json()["statuses"]
        return [row["ended_fee_count"] for row in rows]

    assert counted() == [2]
    remark = env.client.patch(period, json={"remark": "Umzug"}, headers=env.headers).json()
    assert remark["kept_ended_fee_count"] == 0
    moved = env.client.patch(
        period, json={"valid_from": (today() - 9 * DAY).isoformat()}, headers=env.headers
    ).json()
    assert (moved["ended_fee_count"], moved["kept_ended_fee_count"]) == (0, 2)
    active = {"value_id": str(env.value(ValueKind.STATUS, "Aktiv").id)}
    again = env.client.patch(period, json=active, headers=env.headers).json()
    assert again["kept_ended_fee_count"] == 2
    assert counted() == [None]
    # Who only reads the card index is not told
    env.client.patch(period, json={"value_id": str(status.id)}, headers=env.headers)
    assert counted() == [2]
    env.give("kassier")
    assert counted() == [None]


def test_the_dialog_and_the_toast_only_count_without_the_fees_right(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """Who keeps the card index learns the number, neither the fees nor whom they are for."""
    login(db_session, group, client, settings, "mitglieder")
    parent = person(db_session, group, "1", "Petra", "Muster")
    child = person(db_session, group, "2", "Lea", "Muster")
    give_fees(db_session, group, parent, child)
    status = value(db_session, group, ValueKind.STATUS, "Ausgetreten")
    sheet = f"/g/beispiel/register/people/{parent.id}"
    page = client.get(sheet).text
    assert "Damit enden auch 2 Beiträge am Vortag, frühestens gestern. Einzelheiten sieht" in page
    assert "Familienbeitrag" not in page and "Lea" not in page
    form = {"value_id": str(status.id), "valid_from": today().isoformat(), "valid_to": ""}
    post(client, f"{sheet}/periods/status", form)
    page = client.get(sheet).text
    assert "2 Beiträge beendet." in page and "davon" not in page
    history = client.get(f"{sheet}/history", headers=HTMX).text
    assert "Geändert" in history and "Familienbeitrag" not in history


def test_the_pages_say_that_ended_fees_stay_ended(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    """The buttons of a leaving tell the dialogs, the toast counts after moving and deleting."""
    login(db_session, group, client, settings, "mitglieder")
    parent = person(db_session, group, "1", "Petra", "Muster")
    child = person(db_session, group, "2", "Lea", "Muster")
    sheet = f"/g/beispiel/register/people/{parent.id}"
    status = value(db_session, group, ValueKind.STATUS, "Ausgetreten")
    form = {"value_id": str(status.id), "valid_from": today().isoformat(), "valid_to": ""}
    post(client, f"{sheet}/periods/status", form)
    page = client.get(sheet).text
    # A leaving that ended nothing has nothing to tell
    assert page.count(" data-left") == 2 and "data-ended-fees" not in page
    (period,) = db_session.scalars(select(RegisterStatusPeriod)).all()
    post(client, f"{sheet}/periods/status/{period.id}/delete", {})
    assert "bleiben beendet." not in client.get(sheet).text

    give_fees(db_session, group, parent, child)
    post(client, f"{sheet}/periods/status", form)
    page = client.get(sheet).text
    assert page.count(' data-left data-ended-fees="2"') == 2
    assert page.count("data-ended-hint hidden") == 2
    (period,) = db_session.scalars(select(RegisterStatusPeriod)).all()
    path = f"{sheet}/periods/status/{period.id}"
    told = "2 Beiträge, die mit dem Austritt geendet haben, bleiben beendet."
    post(client, f"{path}/edit", form | {"valid_from": (today() + 9 * DAY).isoformat()})
    assert told in client.get(sheet).text
    post(client, f"{path}/edit", form)
    post(client, f"{path}/delete", {})
    assert told in client.get(sheet).text
    assert not db_session.scalars(select(RegisterStatusPeriod)).all()
    db_session.expire_all()
    ends = [fee.valid_to for fee in db_session.scalars(select(RegisterPersonFee))]
    assert ends == [today() - DAY] * 2
