# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the pages read a day from the text of a form field or of an address (#1092).

Every module names its own error, message and field; what counts as a day is the same everywhere.
The table of readers keeps the small differences visible: which of them takes an empty field, and
which of them takes a day with a space around it.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from types import SimpleNamespace

import pytest

from tutti.loans.routes import parse_day as loan_day
from tutti.loans.service import LoanError
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.setup_forms import parse_date as committee_day
from tutti.modules.ausschuss.topic_views import parse_month
from tutti.modules.buchhaltung import budget_routes, reading
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.mitglieder import (
    fee_routes,
    honour_routes,
    people_routes,
    period_routes,
    qualification_routes,
)
from tutti.modules.mitglieder.fees import RegisterFeeError
from tutti.modules.mitglieder.honours import RegisterHonourError
from tutti.modules.mitglieder.people import RegisterPersonError
from tutti.modules.mitglieder.qualifications import RegisterQualificationError
from tutti.modules.organisation import (
    drink_routes,
    helper_routes,
    info_sheet_routes,
    reuse_routes,
    routes,
)
from tutti.modules.organisation.service import PlanningError

DAY = date(2026, 12, 24)
PADDED = " 20261224"
# What ``date.fromisoformat`` takes besides the text of a date input
SPELLINGS = ("2026-12-24", "20261224", "2026-W52-4")
NONSENSE = ("bald", "24.12.2026", "2026-02-30", "2026-12", "2026-12-24T10:00")


@dataclass(frozen=True)
class Reader:
    """How one form reads a day.

    :param read: Reads the text.
    :param error: Class of the error.
    :param message: German message of the error.
    :param field: Field the error names.
    :param optional: Whether an empty field is no day instead of an error.
    :param trims: Whether a space around the day does not matter.
    """

    read: Callable[[str], date | None]
    error: type[ValueError]
    message: str
    field: str | None
    optional: bool = True
    trims: bool = True


READERS = {
    "loans": Reader(loan_day, LoanError, "Bitte ein gültiges Datum eingeben.", None),
    "committee": Reader(
        lambda text: committee_day(text, "due_on"),
        CommitteeError,
        "Bitte ein gültiges Datum eingeben.",
        "due_on",
    ),
    "organisation": Reader(
        lambda text: routes._day(text, "starts_on"),
        PlanningError,
        "Bitte ein gültiges Datum eingeben.",
        "starts_on",
    ),
    "project from a template": Reader(
        lambda text: reuse_routes._day(text, "anchor"),
        PlanningError,
        "Bitte ein gültiges Datum eingeben.",
        "anchor",
    ),
    "helper request": Reader(
        lambda text: (
            helper_routes._request_values(helper_routes.RequestForm(requested_on=text)).requested_on
        ),
        PlanningError,
        "Bitte ein gültiges Datum eingeben.",
        "requested_on",
    ),
    "drink delivery": Reader(
        lambda text: (
            drink_routes._read_delivery(
                drink_routes.DeliveryForm.model_construct(
                    day=text, note="", article=[], quantity=[]
                )
            ).delivered_on
        ),
        PlanningError,
        "Bitte den Tag der Lieferung angeben.",
        "delivered_on",
        optional=False,
        trims=False,
    ),
    "person": Reader(
        lambda text: people_routes.parse_values({"birth_date": text})["birth_date"],
        RegisterPersonError,
        "Bitte ein gültiges Datum eingeben.",
        "birth_date",
    ),
    "period": Reader(
        lambda text: period_routes.parse_day(text, "valid_from"),
        RegisterPersonError,
        "Bitte ein gültiges Datum eingeben.",
        "valid_from",
    ),
    "qualification": Reader(
        lambda text: qualification_routes.parse_day(text, "valid_to"),
        RegisterQualificationError,
        "Bitte ein gültiges Datum eingeben.",
        "valid_to",
    ),
    "honour": Reader(
        lambda text: honour_routes.parse_day(text, "awarded_on"),
        RegisterHonourError,
        "Bitte ein gültiges Datum eingeben.",
        "awarded_on",
    ),
    "fee": Reader(
        lambda text: fee_routes.form_day(text, "due_to"),
        RegisterFeeError,
        "Bitte ein gültiges Datum eingeben.",
        "due_to",
        optional=False,
    ),
    "books": Reader(
        lambda text: reading.read_day(text, "booked_on"),
        AccountingError,
        "Bitte ein gültiges Datum eingeben.",
        "booked_on",
        optional=False,
        trims=False,
    ),
}


@pytest.mark.parametrize("name", READERS)
def test_a_form_reads_a_day_or_names_its_field(name: str) -> None:
    """Each reader takes the same spellings and refuses the rest with its own error."""
    reader = READERS[name]
    refused = [*NONSENSE]
    for text in SPELLINGS:
        assert reader.read(text) == DAY, text
    if reader.trims:
        assert reader.read(PADDED) == DAY
    else:
        refused.append(PADDED)
    if reader.optional:
        assert reader.read("") is None
        assert reader.read("  ") is None
    else:
        refused += ["", "  "]
    for text in refused:
        with pytest.raises(reader.error) as error:
            reader.read(text)
        assert type(error.value) is reader.error, text
        assert str(error.value) == reader.message, text
        assert error.value.field == reader.field, text
        assert getattr(error.value, "status", 422) == 422, text


def test_a_filter_ignores_what_is_no_day(monkeypatch: pytest.MonkeyPatch) -> None:
    """The address of a page never fails: what cannot be read does not filter."""
    monkeypatch.setattr(info_sheet_routes, "choose", lambda sheets, day: [day])
    year = SimpleNamespace(starts_on=date(2026, 1, 1), ends_on=date(2026, 12, 31))

    def sheets_of(text: str) -> date | None:
        """Reads the day of the info sheets to print."""
        found = info_sheet_routes.picked(None, None, "day", [], text, "")
        return found[0] if found else None

    readers = {
        people_routes.parse_day: True,
        sheets_of: False,
        lambda text: budget_routes._day(text, year): False,
    }
    for read, trims in readers.items():
        for text in SPELLINGS:
            assert read(text) == DAY, text
        assert read(PADDED) == (DAY if trims else None)
        for text in (*NONSENSE, "", "  "):
            assert read(text) is None, text
    assert budget_routes._day("2031-05-01", year) == year.ends_on
    assert budget_routes._day("2001-05-01", year) == year.starts_on


def test_the_month_filter_ignores_what_is_no_month() -> None:
    """A month input sends ``YYYY-MM``; the first day of it stands for the month."""
    assert parse_month("2026-12") == parse_month(" 2026-12 ") == date(2026, 12, 1)
    for text in ("", "  ", "bald", "2026-13", "202612", "2026-12-24"):
        assert parse_month(text) is None, text
