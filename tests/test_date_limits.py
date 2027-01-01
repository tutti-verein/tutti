# SPDX-License-Identifier: AGPL-3.0-or-later
"""Date fields refuse a year that cannot be meant (#1183).

``test_every_day_of_the_api_is_limited`` sends each date field of the API a wrong year. The fields
come from the schema, so a new one is covered without touching this file: a field that takes days
before 1900 stands in ``HISTORIC``, every other one has to refuse them.
"""

import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.accounting_helpers import make_books
from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import (
    add_member,
    make_committee_meeting,
    make_group,
    make_project,
    make_user,
)
from tests.helpers import log_in
from tests.isolation_samples import build_foreign_objects, store_sample_files
from tests.test_accounts import exported_archive, second_account
from tutti import date_limits
from tutti.config import Settings
from tutti.date_limits import DAY_RULE, HISTORIC_DAY_RULE, any_day, check_days, last_day
from tutti.groups.account_import import import_archive
from tutti.models import (
    Account,
    AccountingDonation,
    AccountingExpenseClaim,
    BylawKind,
    BylawStatus,
    CommitteeBylaw,
    CommitteeBylawVersion,
    DonationKind,
    ExpenseStatus,
    FeeRunStatus,
    Group,
    MeetingStatus,
    PlanningProject,
    RegisterFeeRun,
    RegisterStatusPeriod,
    RegisterValue,
    Role,
    User,
    ValueKind,
)
from tutti.modules import MODULES

SCHEMA = json.loads((Path(__file__).parent.parent / "docs/api/openapi-v1.json").read_text())
MODELS = SCHEMA["components"]["schemas"]
GROUP = "/api/v1/g/{slug}"

TYPO = "0026-05-10"
LONG_AGO = "1885-05-10"
FAR_AHEAD = "2526-05-10"


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Provides a fake identity provider and wires it into the app.

    :param app: The app under test.
    :param settings: Settings of the app under test.
    :return: The fake provider that signs the test tokens.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


# Fields for something that may be older than 1900; the reason stands next to it
HISTORIC = {
    # Master data and history of members, taken over from old books
    ("PersonIn", "birth_date"),
    ("PersonIn", "wedding_date"),
    ("PersonIn", "initial_status_from"),
    ("PersonPatch", "birth_date"),
    ("PersonPatch", "wedding_date"),
    ("PeriodIn", "valid_from"),
    ("PeriodIn", "valid_to"),
    ("PeriodPatch", "valid_from"),
    ("PeriodPatch", "valid_to"),
    ("SwitchIn", "on"),
    ("SwitchIn", "valid_to"),
    ("BulkPeriodsIn", "valid_from"),
    ("BulkPeriodsIn", "valid_to"),
    ("PersonHonourIn", "awarded_on"),
    ("PersonHonourPatch", "awarded_on"),
    ("HonourAwardIn", "awarded_on"),
    ("HonoraryStatusIn", "on"),
    # Old minutes with their elections, and offices since the club was founded
    ("CommitteeMeetingInput", "day"),
    ("CommitteeMeetingInput", "published_on"),
    ("CommitteeMeetingPatch", "day"),
    ("CommitteeMeetingPatch", "published_on"),
    ("CommitteeNextMeetingInput", "day"),
    ("committee_import_minutes_form", "day"),
    ("ElectionInput", "term_starts_on"),
    ("ElectionPatch", "term_starts_on"),
    ("SeatInput", "elected_on"),
    ("SeatInput", "elected_until"),
    ("SeatInput", "starts_on"),
    ("SeatInput", "ends_on"),
    ("SeatPatch", "elected_on"),
    ("SeatPatch", "elected_until"),
    ("SeatPatch", "starts_on"),
    ("SeatPatch", "ends_on"),
    # Statutes of the founders
    ("CommitteeBylawStatusIn", "adopted_on"),
    ("CommitteeBylawStatusIn", "in_force_from"),
    # Old instruments, flags and scores with a known purchase
    ("ItemPurchaseInput", "purchase_date"),
    ("PurchaseInput", "purchase_date"),
}


@dataclass(frozen=True)
class DateField:
    """A date field in the body of a request.

    :param method: Method of the route.
    :param path: Path of the route.
    :param body: Model of the body.
    :param media: Media type of the body.
    :param at: Names from the body down to the field.
    :param model: Model the field belongs to.
    :param text: Its description.
    """

    method: str
    path: str
    body: str
    media: str
    at: tuple[str, ...]
    model: str
    text: str

    @property
    def historic(self) -> bool:
        """Whether the field takes days before 1900.

        :return: What ``HISTORIC`` says.
        """
        return (self.model, self.at[-1]) in HISTORIC


def _types(part: dict[str, Any]) -> list[dict[str, Any]]:
    """Lists what a field may hold, without ``null``.

    :param part: Schema of the field.
    :return: Its types, a reference followed to the model or list of values.
    """
    if "$ref" in part:
        return _types(MODELS[part["$ref"].rsplit("/", 1)[-1]])
    if "anyOf" in part:
        return [each for choice in part["anyOf"] for each in _types(choice)]
    return [] if part.get("type") == "null" else [part]


def _model_of(part: dict[str, Any]) -> str | None:
    """Names the model a field holds, for a field that holds an object.

    :param part: Schema of the field.
    :return: Name of the model, ``None`` for any other field.
    """
    for choice in [part, *part.get("anyOf", []), *part.get("allOf", [])]:
        name = choice.get("$ref", "").rsplit("/", 1)[-1]
        if name and "properties" in MODELS[name]:
            return name
    return None


def date_fields() -> Iterator[DateField]:
    """Finds every date field in the body of a request.

    :return: The fields, also those of an object inside the body.
    """

    def inside(model: str, at: tuple[str, ...]) -> Iterator[tuple[tuple[str, ...], str, str]]:
        for name, part in MODELS[model]["properties"].items():
            if any(each.get("format") in ("date", "date-time") for each in _types(part)):
                yield (*at, name), model, part.get("description", "")
            elif (nested := _model_of(part)) is not None:
                yield from inside(nested, (*at, name))

    for path, item in SCHEMA["paths"].items():
        for method, operation in item.items():
            for media, content in operation.get("requestBody", {}).get("content", {}).items():
                if body := _model_of(content["schema"]):
                    for at, model, text in inside(body, ()):
                        yield DateField(method.upper(), path, body, media, at, model, text)


def test_schema_says_which_days_a_field_takes() -> None:
    """Every date field carries the sentence of its rule, and none that changes with the day."""
    fields = list(date_fields())
    rules = {(each.model, each.at[-1]): each.text for each in fields}

    assert len(fields) > 100
    assert rules.keys() >= HISTORIC
    for name, text in rules.items():
        assert text.endswith(HISTORIC_DAY_RULE if name in HISTORIC else DAY_RULE), name


# What a request needs besides the day, by model; "{name}" is a sample of the world
NEEDS: dict[str, dict[str, Any]] = {
    "AccountingAuditIn": {"fiscal_year_id": "{fiscal_year_id}", "auditor_ids": ["{user_id}"]},
    "DonationIn": {"donor_id": "{accounting_donor_id}", "kind": "money", "amount": "5.00"},
    "AccountingEntryIn": {
        "direction": "in",
        "amount": "5.00",
        "money_account_id": "{money_account_id}",
    },
    "ReverseIn": {"reason": "Doppelt"},
    "ExpensePaymentIn": {
        "expense_ids": ["{accounting_expense_claim_id}"],
        "money_account_id": "{money_account_id}",
    },
    "ExpensePayIn": {"money_account_id": "{money_account_id}", "version": 1},
    "accounting_add_expense_form": {"user_id": "{user_id}", "amount": "5.00", "purpose": "Saiten"},
    "accounting_add_my_expense_form": {"amount": "5.00", "purpose": "Saiten"},
    "RecurringEntryIn": {
        "name": "Miete",
        "rhythm": "monthly",
        "direction": "out",
        "amount": "5.00",
        "money_account_id": "{money_account_id}",
    },
    "VatPeriodIn": {"status": "small_business"},
    "CommitteeAppointmentInput": {"title": "Ausflug"},
    "CommitteeBirthdayInput": {"name": "Erna Beispiel"},
    "RegisterBirthdayTake": {"person_id": "{person_id}"},
    "CommitteeBylawStatusIn": {"status": "adopted", "adopted_by": "Hauptversammlung"},
    "committee_import_minutes_form": {"title": "Hauptversammlung"},
    "CommitteeMeetingInput": {"title": "Ausschusssitzung"},
    "SeatInput": {"name": "Erna Beispiel"},
    "ElectionInput": {"office_name": "Kassier"},
    "CommitteeTaskInput": {"item_id": "{committee_item_id}", "title": "Halle fragen"},
    "CommitteeTopicInput": {"title": "Neue Halle"},
    "ItemInput": {"area": "other", "name": "Fahne"},
    "IssueInput": {"recipient": "Anna Beispiel"},
    "MaintenanceInput": {"kind": "repair", "description": "Ventil klemmt"},
    "LoanBatchInput": {"action": "issue", "items": [{"item_id": "{item_id}"}], "recipient": "Anna"},
    "LoanInput": {
        "kind": "noten.score_set",
        "object_id": "{score_set_id}",
        "recipient": "Anna Beispiel",
    },
    "LoanManyInput": {
        "kind": "noten.score_set",
        "items": [{"object_id": "{score_set_id}"}],
        "recipient": "Anna Beispiel",
    },
    "HandoverReturnInput": {"lines": [{"loan_id": "{loan_id}"}]},
    "CashCountInput": {
        "kind": "skim",
        "pieces": {"500": 1},
        "people": [{"name": "Erna Beispiel"}],
    },
    "CashCountUpdate": {"kind": "float", "amount": "5.00"},
    "DrinkDeliveryInput": {"items": [{"article_id": "{drink_article_id}", "quantity": 1}]},
    "DrinkDeliveryUpdate": {"items": [{"article_id": "{drink_article_id}", "quantity": 1}]},
    "ProjectInput": {"name": "Fest"},
    "CopyInput": {"name": "Fest"},
    "UseInput": {"name": "Fest"},
    "FeedbackInput": {"text": "Mehr Licht"},
    "MilestoneInput": {"name": "Plakate"},
    "ProjectNoteInput": {"title": "Telefonat"},
    "PackageInput": {"name": "Technik"},
    "ReservationInput": {"object_id": "{item_id}"},
    "TaskInput": {"title": "Strom"},
    "HonourAwardIn": {
        "year": 2026,
        "items": [{"person_id": "{person_id}", "honour_id": "{honour_id}"}],
    },
    "BulkPeriodsIn": {
        "action": "assign",
        "kind": "status",
        "person_ids": ["{person_id}"],
        "value_id": "{value_id}",
    },
    "PersonIn": {"last_name": "Beispiel"},
    "AdmissionIn": {"user_id": "{newcomer_id}", "person": {"last_name": "Neu"}},
    "PersonFeeIn": {"fee_kind_id": "{fee_kind_id}"},
    "FeeRunIn": {"title": "Jahresbeitrag", "fee_kind_ids": ["{fee_kind_id}"]},
    "FeePaymentIn": {"fee_charge_ids": ["{fee_charge_id}"]},
    "PersonHonourIn": {"honour_id": "{honour_id}", "state": "awarded"},
    "QualificationIn": {"kind_value_id": "{course_id}"},
    "PeriodIn": {"value_id": "{value_id}"},
    "SwitchIn": {"value_id": "{other_value_id}", "period_id": "{period_id}"},
    "ScoreSetInput": {"title": "Alte Kameraden"},
    "ScoreSetUpdate": {"title": "Alte Kameraden"},
    "SetlistInput": {"name": "Konzert", "kind": "event"},
    "SetlistUpdate": {"name": "Konzert", "kind": "event"},
}
# What a field needs besides, when it is not the same as for the others of its body
OTHERWISE: dict[tuple[str, str], dict[str, Any]] = {
    ("BulkPeriodsIn", "valid_to"): {"action": "end"},
    ("CommitteeBylawStatusIn", "in_force_from"): {"status": "in_force"},
    ("CatchUpIn", "starts_on"): {"ends_on": "2526-06-01"},
    ("CommitteeStatusInput", "day"): {"status": "final"},
    ("PeriodIn", "valid_to"): {"valid_from": "1850-01-01"},
    ("SwitchIn", "valid_to"): {"on": "1850-01-01"},
}
# Paths that need another sample, by body and field
INSTEAD = {
    ("CommitteeBylawStatusIn", "adopted_on"): {"version_id": "{committee_bylaw_version_id}"},
    ("CommitteeBylawStatusIn", "in_force_from"): {
        "bylaw_id": "{adopted_bylaw_id}",
        "version_id": "{adopted_version_id}",
    },
    ("CommitteeMeetingPatch", "day"): {"meeting_id": "{empty_meeting_id}"},
    ("CommitteeStatusInput", "day"): {"meeting_id": "{old_meeting_id}"},
    ("FeeRunPatch", "starts_on"): {"fee_run_id": "{draft_run_id}"},
    ("FeeRunPatch", "ends_on"): {"fee_run_id": "{draft_run_id}"},
    ("FeeRunPatch", "collect_on"): {"fee_run_id": "{draft_run_id}"},
}
# Fields with a rule of their own that is stricter than the limits; a reversal has its own test
STRICTER = {
    ("AccountingAuditIn", "starts_on"),
    ("AccountingAuditIn", "ends_on"),
    ("ExpensePaymentIn", "execute_on"),
    ("LoanBatchInput", "returned_on"),
    ("LockIn", "until"),
    ("RegisterBirthdayTake", "day"),
    ("ReverseIn", "booked_on"),
    ("SkipIn", "next_on"),
}


@pytest.fixture
def samples(db_session: Session, settings: Settings) -> dict[str, str]:
    """Builds one object of every kind in a group, open for changes.

    :param db_session: Database session of the test.
    :param settings: Settings of the app under test.
    :return: Ids by name, and the slug of the group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [module.key for module in MODULES]
    found = {**build_foreign_objects(db_session, group), "slug": group.slug}
    store_sample_files(db_session, settings, found)
    claim = db_session.get_one(
        AccountingExpenseClaim, uuid.UUID(found["accounting_expense_claim_id"])
    )
    claim.status, claim.payment_id = ExpenseStatus.SUBMITTED, None
    donation = AccountingDonation(
        books_id=group.books_id,
        donor_id=uuid.UUID(found["accounting_donor_id"]),
        kind=DonationKind.MONEY,
        amount=Decimal("5.00"),
        donated_on=date(2026, 5, 4),
    )
    db_session.get_one(PlanningProject, uuid.UUID(found["project_id"])).starts_on = date(2026, 7, 4)
    course = RegisterValue(
        account_id=group.account_id,
        kind=ValueKind.QUALIFICATION,
        name="Jungmusikerleistungsabzeichen",
    )
    db_session.add_all([course, donation])
    meeting = make_committee_meeting(db_session, group)
    old_meeting = make_committee_meeting(db_session, group, date(1850, 1, 1))
    old_meeting.status = MeetingStatus.REVIEW
    period = db_session.get_one(RegisterStatusPeriod, uuid.UUID(found["period_id"]))
    period.valid_from = date(1800, 1, 1)
    honorary = RegisterValue(
        account_id=group.account_id, kind=ValueKind.STATUS, name="Ehrenmitglied"
    )
    # Taking a newcomer in starts an area of the group
    area = RegisterValue(
        account_id=group.account_id, kind=ValueKind.AREA, name="Kapelle", group_id=group.id
    )
    bylaw = CommitteeBylaw(
        id=uuid.uuid4(), group_id=group.id, kind=BylawKind.OTHER, title="Beitragsordnung"
    )
    adopted = CommitteeBylawVersion(
        group_id=group.id,
        bylaw_id=bylaw.id,
        status=BylawStatus.ADOPTED,
        adopted_on=date(1880, 1, 1),
    )
    draft_run = RegisterFeeRun(
        account_id=group.account_id,
        group_id=group.id,
        title="Jahresbeitrag",
        due_from=date(2026, 1, 1),
        due_to=date(2026, 5, 10),
        collect_on=date(2026, 5, 11),
        status=FeeRunStatus.DRAFT,
    )
    db_session.add_all([honorary, area, bylaw, adopted, draft_run])
    db_session.commit()
    return found | {
        "accounting_donation_id": str(donation.id),
        "adopted_bylaw_id": str(bylaw.id),
        "adopted_version_id": str(adopted.id),
        "course_id": str(course.id),
        "draft_run_id": str(draft_run.id),
        "empty_meeting_id": str(meeting.id),
        "newcomer_id": str(make_user(db_session, "Nora Neu").id),
        "old_meeting_id": str(old_meeting.id),
        "other_value_id": str(honorary.id),
    }


def filled(value: Any, samples: dict[str, str]) -> Any:
    """Puts the samples into a body.

    :param value: The body or a part of it.
    :param samples: Ids by name.
    :return: The same with ids.
    """
    if isinstance(value, dict):
        return {key: filled(each, samples) for key, each in value.items()}
    if isinstance(value, list):
        return [filled(each, samples) for each in value]
    return value.format(**samples) if isinstance(value, str) else value


def refused(answer: Any, field: DateField) -> bool:
    """Tells whether an answer refuses the day.

    :param answer: The answer.
    :param field: The field that took it.
    :return: Whether it is a 422 about this field; older rules on the future
        name none.
    """
    if answer.status_code != 422:
        return False
    detail = answer.json()["detail"]
    named = {name for error in detail["errors"] for name in error["field"].split(".")}
    return not named.isdisjoint(field.at) or "liegt in der Zukunft" in detail["message"]


def send(client: TestClient, headers: dict[str, str], samples: dict, field: DateField, day: str):
    """Sends a request that carries a day in one field.

    :param client: Client of the test.
    :param headers: Headers of the acting user.
    :param samples: Ids by name.
    :param field: The field that takes the day.
    :param day: The day in ISO form.
    :return: The answer.
    """
    path = field.path.format(
        **samples | filled(INSTEAD.get((field.body, field.at[-1]), {}), samples)
    )
    schema = MODELS[field.body]
    needs = {**NEEDS.get(field.body, {}), **OTHERWISE.get((field.body, field.at[-1]), {})}
    body = filled(needs, samples)
    if "version" in schema["properties"] and "version" not in body:
        seen = client.get(path, headers=headers)
        body["version"] = seen.json().get("version", 1) if seen.status_code == 200 else 1
    for name in schema.get("required", []):
        if name != "file":
            body.setdefault(name, "2026-05-10")
    at = body
    for name in field.at[:-1]:
        at = at.setdefault(name, {})
    at[field.at[-1]] = f"{day}T10:00:00+01:00" if field.at[-1].endswith("_at") else day
    if field.media == "application/json":
        return client.request(field.method, path, json=body, headers=headers)
    files = {"file": ("beleg.pdf", b"%PDF-1.4", "application/pdf")}
    return client.request(field.method, path, data=body, files=files, headers=headers)


def test_every_day_of_the_api_is_limited(
    client: TestClient, idp: FakeIdp, db_session: Session, samples: dict[str, str]
) -> None:
    """A year with a typing mistake is refused at its field, wherever a day goes in."""
    group = db_session.scalars(select(Group).where(Group.slug == samples["slug"])).one()
    user = make_user(db_session, "Anna")
    add_member(db_session, group, user, Role.EDITOR)
    # Expenses of their own only the member themself may change
    owner = db_session.get_one(User, uuid.UUID(samples["user_id"]))
    headers, own = (
        bearer(idp.token(sub=each.oidc_subject, email=each.email, name=each.display_name))
        for each in (user, owner)
    )
    wrong = []
    fields = [each for each in date_fields() if (each.body, each.at[-1]) not in STRICTER]
    # What is taken may close an object, so it comes after everything that is refused
    for days in ({TYPO: True, FAR_AHEAD: True}, {LONG_AGO: False}):
        for field, day in product(fields, days):
            wanted = days[day] or not field.historic
            acting = own if "/my-expenses" in field.path else headers
            answer = send(client, acting, samples, field, day)
            if refused(answer, field) != wanted:
                wrong.append(
                    f"{field.method} {field.path} {field.body}.{field.at[-1]} {day}: "
                    f"{answer.status_code} {answer.text[:150]}"
                )
    assert not wrong, "\n".join(wrong)


def test_reversal_of_the_api_is_limited(
    client: TestClient, idp: FakeIdp, db_session: Session, settings: Settings
) -> None:
    """The day of a reversal is refused as well; it needs a booked entry of real books."""
    books = make_books(db_session, settings)
    entry = books.booked()
    user = make_user(db_session, "Anna")
    add_member(db_session, books.group, user, Role.EDITOR)
    headers = bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))
    path = f"/api/v1/g/{books.group.slug}/accounting/entries/{entry.id}/reverse"

    for day in (TYPO, LONG_AGO, FAR_AHEAD):
        body = {"version": entry.version, "booked_on": day, "reason": "Doppelt"}
        answer = client.post(path, json=body, headers=headers)
        assert answer.status_code == 422, answer.text
        assert [each["field"] for each in answer.json()["detail"]["errors"]] == ["booked_on"]


# --- The check itself -----------------------------------------------------------------------------


def problem(day: date, stored: object | None = None, *, historic: bool = False) -> str | None:
    """Checks a day in the field ``due_on``.

    :param day: The day.
    :param stored: The object that is being changed.
    :param historic: Whether the field takes days before 1900.
    :return: Name of the refused field and the text, ``None`` when the day is taken.
    """
    try:
        check_days(
            lambda text, name: ValueError(f"{name}: {text}"),
            stored,
            historic=historic,
            due_on=day,
        )
    except ValueError as error:
        return str(error)
    return None


def test_limits_include_their_last_days(monkeypatch: pytest.MonkeyPatch) -> None:
    """1900 to 100 years from today are taken, also when today is 29 February."""
    monkeypatch.setattr(date_limits, "today", lambda: date(2000, 2, 29))
    assert last_day() == date(2100, 2, 28)
    assert problem(date(1900, 1, 1)) is None
    assert problem(date(2100, 2, 28)) is None
    text = "due_on: Bitte prüfe das Jahr. Möglich ist ein Datum vom 01.01.1900 bis zum 28.02.2100."
    assert problem(date(1899, 12, 31)) == text
    assert problem(date(2100, 3, 1)) == text


def test_historic_field_takes_every_year_with_four_digits() -> None:
    """A field for old times keeps out a year with a digit missing, and the far future."""
    assert problem(date(1000, 1, 1), historic=True) is None
    assert problem(date(999, 12, 31), historic=True) is not None
    assert problem(last_day() + timedelta(days=1), historic=True) is not None


def test_day_the_object_holds_and_days_of_an_import_pass() -> None:
    """Only a new day is an input: an old slip may go back unchanged, an import brings its own."""
    old = SimpleNamespace(due_on=date(26, 5, 10))
    assert problem(date(26, 5, 10), old) is None
    assert problem(date(26, 5, 11), old) is not None
    with any_day():
        assert problem(date(26, 5, 11)) is None
    assert problem(date(26, 5, 11)) is not None


# --- What is stored already -----------------------------------------------------------------------


@pytest.fixture
def old_project(
    client: TestClient, db_session: Session, settings: Settings, idp: FakeIdp
) -> PlanningProject:
    """Creates an event with a slip in the year, from before the rule, and logs an editor in.

    :param client: Client of the test, logged in.
    :param db_session: Database session of the test.
    :param settings: Settings of the app.
    :param idp: Sign-in with a token for the API.
    :return: The event.
    """
    user = make_user(db_session, "Anna")
    group = make_group(db_session, "beispiel", account=second_account(db_session, user))
    group.enabled_modules = [module.key for module in MODULES]
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    client.headers.update(
        bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))
    )
    project = make_project(db_session, group, event_starts_on=date(2026, 5, 10))
    project.event_starts_on = date(26, 5, 10)
    db_session.commit()
    return project


def test_api_keeps_a_stored_slip_until_the_day_changes(
    client: TestClient, db_session: Session, old_project: PlanningProject
) -> None:
    """Another field can be saved, with or without the old day, but no other wrong day."""
    path = f"/api/v1/g/beispiel/organisation/projects/{old_project.id}"

    assert client.patch(path, json={"location": "Halle"}).status_code == 200
    same = {"location": "Festplatz", "event_starts_on": TYPO}
    assert client.patch(path, json=same).status_code == 200
    answer = client.patch(path, json={"event_starts_on": "0025-05-10"})
    assert answer.status_code == 422
    assert [each["field"] for each in answer.json()["detail"]["errors"]] == ["event_starts_on"]
    assert client.patch(path, json={"event_starts_on": "2026-05-10"}).status_code == 200
    db_session.refresh(old_project)
    assert (old_project.location, old_project.event_starts_on) == ("Festplatz", date(2026, 5, 10))


def test_page_keeps_a_stored_slip_and_shows_a_new_one(
    client: TestClient, db_session: Session, old_project: PlanningProject
) -> None:
    """The form sends every field again; a wrong day it did not hold comes back with a message."""
    path = f"/g/beispiel/organisation/projects/{old_project.id}"
    form = {"name": "Maifest", "kind": "event", "status": "planning", "event_starts_on": TYPO}

    assert client.post(path, data=form, follow_redirects=False).status_code == 303
    wrong = client.post(path, data=form | {"event_starts_on": FAR_AHEAD})
    assert wrong.status_code == 400
    assert "Bitte prüfe das Jahr." in wrong.text
    db_session.refresh(old_project)
    assert (old_project.name, old_project.event_starts_on) == ("Maifest", date(26, 5, 10))


def test_import_of_an_account_brings_old_days_along(
    db_session: Session, settings: Settings, old_project: PlanningProject
) -> None:
    """What a club has recorded arrives as it was, also a day nobody could enter today."""
    group = db_session.get_one(Group, old_project.group_id)
    account = db_session.get_one(Account, group.account_id)
    archive = exported_archive(db_session, settings, account)

    new_account, notes = import_archive(db_session, settings, archive, [make_user(db_session)])

    assert notes == []
    days = select(PlanningProject.event_starts_on).join(Group)
    assert db_session.scalars(days.where(Group.account_id == new_account.id)).all() == [
        date(26, 5, 10)
    ]
