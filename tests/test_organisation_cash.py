# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the cash registers of an event (#698) at the level of the service: counting, expenses,
the result, splitting it, closing it with two members, the sheet as PDF and who sees what."""

import io
from datetime import UTC, datetime
from decimal import Decimal

import pymupdf
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.cash_helpers import EVENING, FEST, Festival, make_festival, member_with, money
from tests.factories import make_group
from tests.test_inventar_attachments import pdf_bytes
from tutti.config import Settings
from tutti.db import SETTINGS
from tutti.filestore import FileStore, file_store
from tutti.history.actor import set_actor
from tutti.loans.slip_render import FOOTER_SPACE, MARGIN, PAGE_HEIGHT, PAGE_WIDTH
from tutti.models import (
    CashCountKind,
    CashRegisterStatus,
    Membership,
    ObjectEvent,
    PlanningAttachment,
    PlanningCashPerson,
    PlanningCashRegister,
    PlanningShiftArea,
    ProjectStatus,
)
from tutti.modules.organisation import cash, shifts
from tutti.modules.organisation.access import OWN
from tutti.modules.organisation.cash_pdf import load_sheet, render_sheet
from tutti.modules.organisation.documents import file_key
from tutti.modules.organisation.service import Person, PlanningError, delete_project
from tutti.quotas.usage import QuotaExceededError


@pytest.fixture
def fest(db_session: Session, settings: Settings) -> Festival:
    """Creates a festival with a manager, somebody who counts and a helper.

    :param db_session: Database session of the test.
    :param settings: Settings of the test.
    :return: The festival.
    """
    return make_festival(db_session, settings)


def there(store: FileStore, key: str) -> bool:
    """Tells whether a file is in the store.

    :param store: The file store.
    :param key: Key of the file.
    :return: Whether it can be read.
    """
    try:
        with store.local_path(key) as path:
            return path.exists()
    except FileNotFoundError:
        return False


# --- Setting up ---------------------------------------------------------------------------------


def test_register_without_lines_gets_one_with_its_name(fest: Festival) -> None:
    """Most registers have one kind of income; nobody has to name it twice."""
    register = fest.register("Kasse Getränke")

    assert [line.text for line in register.lines] == ["Kasse Getränke"]
    assert register.status == CashRegisterStatus.OPEN
    assert [each.name for each in register.people] == ["Zacharias Zähler"]


@pytest.mark.parametrize(
    ("values", "field"),
    [
        (cash.RegisterValues(" "), "name"),
        (cash.RegisterValues("x" * 101), "name"),
        (cash.RegisterValues("Kasse", lines=[cash.LineValues("")]), "lines.0.text"),
        (cash.RegisterValues("Kasse", lines=[cash.LineValues("a")] * 13), "lines"),
        (cash.RegisterValues("Kasse", people=[Person(name=f"P{n}") for n in range(7)]), "people"),
    ],
)
def test_register_rules(fest: Festival, values: cash.RegisterValues, field: str) -> None:
    """Names are needed and short, and nothing grows without end."""
    with pytest.raises(PlanningError) as error:
        cash.create_register(fest.db, fest.group, fest.project, values)
    assert error.value.field == field


def test_register_refuses_area_and_member_of_another_group(fest: Festival) -> None:
    """Area and people come from the group and the project of the register."""
    other = make_festival(fest.db, fest.settings, make_group(fest.db, "anders", "Brassband"))
    area = shifts.create_area(fest.db, other.group, other.project, shifts.AreaValues("Bar"))

    for values, field in (
        (cash.RegisterValues("Kasse", area_id=area.id), "area_id"),
        (cash.RegisterValues("Kasse", people=[Person(other.helper.id)]), "people.0.membership_id"),
    ):
        with pytest.raises(PlanningError) as error:
            cash.create_register(fest.db, fest.group, fest.project, values)
        assert error.value.field == field


def test_update_keeps_lines_by_id_and_refuses_an_old_version(fest: Festival) -> None:
    """A line keeps its share when only its text changes; a form from before is refused."""
    register = fest.register("Kasse", cash.LineValues("Speisen"), cash.LineValues("Getränke"))
    food, drinks = register.lines
    seen = register.version
    values = cash.RegisterValues("Kasse 1", lines=[cash.LineValues("Essen", id=food.id)])

    cash.update_register(fest.db, fest.group, register, values, seen)

    assert [(line.id, line.text) for line in register.lines] == [(food.id, "Essen")]
    assert drinks not in register.lines
    with pytest.raises(PlanningError) as error:
        cash.update_register(fest.db, fest.group, register, values, seen)
    assert error.value.field == "version"


# --- Counting -----------------------------------------------------------------------------------


def test_result_is_counted_minus_float_plus_expenses(fest: Festival) -> None:
    """The formula of the issue, with money taken out in between and all notes and coins."""
    register = fest.register()
    fest.count(register, CashCountKind.FLOAT, {1000: 10, 200: 25, 100: 50})
    fest.count(register, CashCountKind.SKIM, {5000: 20})
    every = dict.fromkeys(cash.DENOMINATIONS, 1)
    fest.count(register, CashCountKind.FINAL, every)
    cash.save_expense(
        fest.db, fest.context(fest.counter), fest.settings, register, "Eis", money("12.50")
    )

    result = cash.result_of(register)

    assert result.start == money("200.00")
    assert result.counted == money("1888.88")
    assert result.expenses == money("12.50")
    assert result.earned == money("1688.88")
    assert result.income == money("1701.38")


def test_float_may_be_a_sum_without_pieces(fest: Festival) -> None:
    """The change often comes counted from the bank; the end never does."""
    register = fest.register()
    fest.count(register, CashCountKind.FLOAT, {}, amount=money("150.00"), people=[])

    assert cash.result_of(register).start == money("150.00")
    with pytest.raises(PlanningError) as error:
        fest.count(register, CashCountKind.FINAL, {}, amount=money("150.00"))
    assert error.value.field == "pieces"


def test_empty_register_is_a_count_and_saves_again(fest: Festival) -> None:
    """Everything was taken out before the end: zero, entered as such, is a result."""
    register = fest.register()
    fest.count(register, CashCountKind.SKIM)
    fest.count(register, CashCountKind.FINAL, {}, amount=money("0"))
    end = next(each for each in register.counts if each.kind == CashCountKind.FINAL)
    assert (end.pieces, end.amount) == ({}, money("0.00"))

    values = cash.CountValues(
        CashCountKind.FINAL, {5000: 0}, counted_at=end.counted_at, people=[Person(fest.helper.id)]
    )
    cash.save_count(fest.db, fest.context(fest.counter), register, values, end.id)
    fest.db.commit()

    assert cash.result_of(register).income == money("500.00")
    event = fest.db.scalars(select(ObjectEvent).where(ObjectEvent.event == "count_changed")).one()
    assert event.data["changes"] == {"people": ["Zacharias Zähler", "Hanna Helferin"]}


@pytest.mark.parametrize(
    ("values", "field"),
    [
        ({"pieces": {5000: -1}}, "pieces.5000"),
        ({"pieces": {5000: 100_000}}, "pieces.5000"),
        ({"pieces": {300: 1}}, "pieces.300"),
        ({"amount": Decimal("1.00")}, "amount"),
        ({"people": []}, "people"),
        ({"counted_at": datetime(2999, 1, 1, tzinfo=UTC)}, "counted_at"),
        ({"note": "x" * 301}, "note"),
    ],
)
def test_count_rules(fest: Festival, values: dict, field: str) -> None:
    """A count has real pieces, somebody who counted and no moment to come."""
    register = fest.register()
    with pytest.raises(PlanningError) as error:
        fest.count(register, **values)
    assert error.value.field == field


def test_only_one_start_and_one_end(fest: Festival) -> None:
    """Money may be taken out several times, start and end exist once and are corrected."""
    register = fest.register()
    fest.count(register, CashCountKind.SKIM)
    fest.count(register, CashCountKind.SKIM)
    fest.count(register)
    with pytest.raises(PlanningError) as error:
        fest.count(register)
    assert error.value.field == "kind"
    fest.db.rollback()

    end = cash.final_count(register)
    assert end is not None
    cash.save_count(
        fest.db,
        fest.context(fest.manager),
        register,
        cash.CountValues(
            CashCountKind.FINAL, {1000: 3}, counted_at=EVENING, people=[Person(name="Gast")]
        ),
        end.id,
        register.version,
    )
    assert end.amount == money("30.00")
    assert [(each.membership_id, each.name) for each in end.people] == [(None, "Gast")]


# --- Expenses and receipts ----------------------------------------------------------------------


def test_expense_receipt_is_replaced_and_goes_with_the_expense(fest: Festival) -> None:
    """One receipt per expense; no file is left behind."""
    register, ctx = fest.register(), fest.context(fest.counter)
    upload = cash.Upload(pdf_bytes(), "eis.pdf")
    expense = cash.save_expense(
        fest.db, ctx, fest.settings, register, "Eis", money("12.50"), upload
    )
    fest.db.commit()
    first = fest.db.get_one(PlanningAttachment, expense.receipt_id)
    key, store = file_key(first), file_store(fest.settings)
    assert there(store, key)

    cash.set_receipt(
        fest.db, ctx, fest.settings, register, expense.id, cash.Upload(pdf_bytes(), "neu.pdf")
    )
    fest.db.commit()
    assert not there(store, key)
    second = file_key(fest.db.get_one(PlanningAttachment, expense.receipt_id))

    cash.delete_expense(fest.db, fest.settings, register, expense.id, register.version)
    fest.db.commit()
    assert not there(store, second)
    assert fest.db.scalar(select(func.count()).select_from(PlanningAttachment)) == 0


@pytest.mark.parametrize("amount", ["0", "-1", "1.234", "NaN", "10000000"])
def test_expense_needs_a_real_amount(fest: Festival, amount: str) -> None:
    """Nothing, less than nothing and fractions of a cent are refused."""
    with pytest.raises(PlanningError) as error:
        cash.save_expense(
            fest.db,
            fest.context(fest.counter),
            fest.settings,
            fest.register(),
            "Eis",
            Decimal(amount),
        )
    assert error.value.field == "amount"


# --- Splitting and closing ----------------------------------------------------------------------


def test_single_line_closes_without_a_split(fest: Festival) -> None:
    """With one line there is nothing to ask; it has the whole income once closed."""
    register = fest.register()
    fest.count(register, CashCountKind.FLOAT, {5000: 2})
    fest.count(register)

    assert cash.missing(register) == ""
    assert fest.confirm(register)
    assert register.lines[0].amount == money("400.00")
    assert register.closed_at is not None


def test_two_lines_need_a_split_that_adds_up(fest: Festival) -> None:
    """The shares together are the income, else the register does not close."""
    register = fest.register("Kasse", cash.LineValues("Speisen"), cash.LineValues("Getränke"))
    food, drinks = (line.id for line in register.lines)
    with pytest.raises(PlanningError):
        cash.split_income(fest.db, register, {food: money("1")}, "")
    fest.db.rollback()
    fest.count(register)

    assert cash.missing(register) == "split"
    with pytest.raises(PlanningError):
        fest.confirm(register, fest.counter)
    fest.db.rollback()
    with pytest.raises(PlanningError) as error:
        cash.split_income(fest.db, register, {food: money("499.99")}, "")
    assert error.value.field == "shares"
    fest.db.rollback()

    cash.split_income(fest.db, register, {food: money("300"), drinks: money("200")}, "Strichliste")
    fest.db.commit()
    assert fest.confirm(register)
    assert [line.amount for line in register.lines] == [money("300.00"), money("200.00")]
    assert register.split_basis == "Strichliste"


def test_new_count_after_the_split_asks_again(fest: Festival) -> None:
    """A split of the old income does not hold for a new one."""
    register = fest.register("Kasse", cash.LineValues("Speisen"), cash.LineValues("Getränke"))
    fest.count(register)
    cash.split_income(fest.db, register, {line.id: money("250") for line in register.lines}, "")
    fest.count(register, CashCountKind.SKIM)

    assert cash.missing(register) == "split"


def test_two_who_counted_do_not_close(fest: Festival) -> None:
    """Somebody who did not count has to look at it; a third member does."""
    register = fest.register()
    fest.count(register, people=[Person(fest.counter.id), Person(fest.helper.id)])

    assert not fest.confirm(register, fest.counter, fest.helper)
    assert register.status == CashRegisterStatus.OPEN
    assert fest.confirm(register, fest.manager)


def test_whoever_enters_the_count_of_others_did_not_stay_out_of_it(fest: Festival) -> None:
    """Entering the end others counted takes part in it (#1126); preparing the change does not."""
    register = fest.register()
    fest.count(register, people=[Person(fest.helper.id)])

    assert not fest.confirm(register, fest.counter, fest.helper)
    assert [each.counted for each in register.confirmations] == [True, True]
    assert fest.confirm(register, fest.manager)

    other = fest.register("Kasse Getränke")
    fest.count(other, CashCountKind.FLOAT, {1000: 1}, people=[Person(fest.helper.id)])
    cash.save_count(
        fest.db,
        fest.context(fest.manager),
        other,
        cash.CountValues(
            CashCountKind.FINAL, {5000: 10}, counted_at=EVENING, people=[Person(fest.helper.id)]
        ),
    )
    fest.db.commit()
    assert fest.confirm(other, fest.helper, fest.counter)


def test_whoever_corrects_a_count_took_part_in_it(fest: Festival) -> None:
    """Overwriting the figures of others is counting (#1126), a new note is not."""
    register = fest.register()
    fest.count(register)
    end = register.counts[0]

    def correct(who: Membership, pieces: dict[int, int], note: str) -> None:
        """Saves the count again as another member."""
        set_actor(fest.db, who.user)
        values = cash.CountValues(
            CashCountKind.FINAL, pieces, None, EVENING, [Person(fest.counter.id)], note
        )
        cash.save_count(fest.db, fest.context(who), register, values, end.id)
        fest.db.commit()

    correct(fest.manager, {5000: 9}, "")
    correct(fest.helper, {5000: 9}, "Beutel 3")

    assert not fest.confirm(register, fest.counter, fest.manager)
    assert [each.counted for each in register.confirmations] == [True, True]
    assert fest.confirm(register, fest.helper)


def test_somebody_written_by_name_counted_too(fest: Festival) -> None:
    """Writing the own name instead of choosing it does not make two confirmations of one."""
    register = fest.register()
    fest.count(register, people=[Person(fest.counter.id), Person(name="klara kasse")])

    assert not fest.confirm(register, fest.counter, fest.manager)


def test_nobody_confirms_twice_and_a_change_starts_over(fest: Festival) -> None:
    """Two confirmations are two people, on the same figures."""
    register = fest.register()
    fest.count(register)
    seen = register.version
    fest.confirm(register, fest.manager)
    with pytest.raises(PlanningError):
        fest.confirm(register, fest.manager)
    fest.db.rollback()

    fest.count(register, CashCountKind.SKIM)

    assert register.confirmations == []
    with pytest.raises(PlanningError) as error:
        cash.confirm(fest.db, fest.context(fest.manager), fest.settings, register, seen)
    assert error.value.field == "version"


def test_less_money_than_change_is_not_confirmed(fest: Festival) -> None:
    """A negative income is a mistake in counting."""
    register = fest.register()
    fest.count(register, CashCountKind.FLOAT, {5000: 11})
    fest.count(register)

    assert cash.missing(register) == "negative"


def test_closed_register_changes_only_after_reopening(fest: Festival) -> None:
    """Every change is refused; opening it needs a reason and removes the sheet."""
    register, ctx = fest.register(), fest.context(fest.manager)
    fest.count(register)
    fest.confirm(register)
    sheet = fest.db.get_one(PlanningAttachment, register.protocol_id)
    key, store = file_key(sheet), file_store(fest.settings)
    assert there(store, key)

    for change in (
        lambda: fest.count(register, CashCountKind.SKIM),
        lambda: cash.save_expense(fest.db, ctx, fest.settings, register, "Eis", money("1")),
        lambda: cash.split_income(fest.db, register, {}, ""),
        lambda: cash.update_register(fest.db, fest.group, register, cash.RegisterValues("Neu")),
        lambda: cash.delete_register(fest.db, fest.settings, register),
        lambda: fest.confirm(register, fest.helper),
        lambda: cash.reopen(fest.db, fest.settings, register, " "),
    ):
        with pytest.raises(PlanningError):
            change()
        fest.db.rollback()

    cash.reopen(fest.db, fest.settings, register, "Zählung vertauscht")
    fest.db.commit()
    assert register.status == CashRegisterStatus.OPEN
    assert (register.protocol_id, register.closed_at) == (None, None)
    assert register.confirmations == []
    assert not there(store, key)
    kinds = set(fest.db.scalars(select(ObjectEvent.event)))
    assert {"created", "cash_counted", "cash_confirmed", "closed", "reopened"} <= kinds


def test_full_storage_stops_receipts_but_not_the_closing(fest: Festival) -> None:
    """The money of the evening is accounted for even when no photo fits any more."""
    fest.settings = fest.settings.model_copy(update={"quotas_enabled": True})
    fest.db.info[SETTINGS] = fest.settings
    register = fest.register()
    fest.count(register)
    fest.group.account.quota_overrides = {"storage": 0}
    fest.db.commit()

    with pytest.raises(QuotaExceededError):
        cash.save_expense(
            fest.db,
            fest.context(fest.counter),
            fest.settings,
            register,
            "Eis",
            money("1"),
            cash.Upload(pdf_bytes(), "eis.pdf"),
        )
    fest.db.rollback()
    assert fest.confirm(register)


# --- Who sees what ------------------------------------------------------------------------------


def test_only_those_working_at_a_register_see_it(fest: Festival) -> None:
    """The right shows all; the own task shows the own register, also after counting once."""
    register = fest.register()
    other = fest.register("Kasse Getränke", people=())
    counter, helper = fest.context(fest.counter), fest.context(fest.helper)

    assert cash.registers_of(fest.db, fest.context(fest.manager), fest.project) == [register, other]
    assert cash.registers_of(fest.db, counter, fest.project) == [register]
    assert cash.registers_of(fest.db, helper, fest.project) == []
    with pytest.raises(LookupError):
        cash.register_for(fest.db, helper, register.id)

    fest.count(other, people=[Person(fest.helper.id)])
    assert [each for each, _name in cash.my_registers(fest.db, helper)] == [other]


def test_my_registers_end_with_the_project(fest: Festival) -> None:
    """ "Meine Aufgaben" lists what is still to do."""
    register, ctx = fest.register(), fest.context(fest.counter)
    assert [(each.id, name) for each, name in cash.my_registers(fest.db, ctx)] == [
        (register.id, "Sommerfest")
    ]
    fest.project.status, fest.project.closed_on = ProjectStatus.DONE, FEST
    fest.db.commit()
    assert cash.my_registers(fest.db, ctx) == []


def test_own_task_without_the_right_for_it_shows_nothing(fest: Festival) -> None:
    """Being named in a register does not replace ``organisation.eigene``."""
    guest = member_with(fest.db, fest.group, "Gerd Gast")
    register = fest.register(people=(guest,))

    assert not cash.may_see(fest.context(guest), register)
    assert OWN not in fest.context(guest).permissions


def test_people_choices_do_not_list_the_club_to_everybody(fest: Festival) -> None:
    """Only the manager chooses from all members."""
    register = fest.register()

    names = [name for _id, name in cash.people_choices(fest.db, fest.context(fest.manager))]
    assert {"Klara Kasse", "Zacharias Zähler", "Hanna Helferin"} <= set(names)
    own = cash.people_choices(fest.db, fest.context(fest.counter), register)
    assert [name for _id, name in own] == ["Zacharias Zähler"]


def test_assistant_never_can_confirm(fest: Festival) -> None:
    """Two people confirm, the assistant of one of them is nobody."""
    register = fest.register()
    fest.count(register)

    assert cash.view_of(fest.db, fest.context(fest.manager), register).can_confirm
    ctx = fest.context(fest.manager, assistant=True)
    assert not cash.view_of(fest.db, ctx, register).can_confirm


# --- The sheet ----------------------------------------------------------------------------------


def sheet_text(content: bytes) -> tuple[int, str]:
    """Reads a PDF.

    :param content: The PDF.
    :return: Number of pages and the text of all of them.
    """
    with pymupdf.open(stream=io.BytesIO(content), filetype="pdf") as document:
        return len(document), "\n".join(page.get_text() for page in document)


def test_closed_register_fits_one_page(fest: Festival) -> None:
    """Change, money taken out, all pieces, expenses and split on one A4 page with both names."""
    register = fest.register("Kasse Essen", cash.LineValues("Speisen"), cash.LineValues("Getränke"))
    every = dict.fromkeys(cash.DENOMINATIONS, 7)
    fest.count(register, CashCountKind.FLOAT, {1000: 10})
    fest.count(register, CashCountKind.SKIM, every)
    fest.count(register, CashCountKind.FINAL, every)
    for number in range(5):
        cash.save_expense(
            fest.db,
            fest.context(fest.counter),
            fest.settings,
            register,
            f"Einkauf {number}",
            money("10.00"),
        )
    income = cash.result_of(register).income
    food, drinks = (line.id for line in register.lines)
    cash.split_income(fest.db, register, {food: income, drinks: money("0")}, "Verbrauch")
    fest.db.commit()
    fest.confirm(register)

    document = fest.db.get_one(PlanningAttachment, register.protocol_id)
    with file_store(fest.settings).local_path(file_key(document)) as path:
        pages, text = sheet_text(path.read_bytes())

    assert pages == 1
    for part in ("Kassenabrechnung", "Kasse Essen", "Sommerfest", "Klara Kasse", "Verbrauch"):
        assert part in text
    assert document.filename == "Kassenabrechnung Kasse Essen.pdf"


def test_sheet_of_an_uncounted_register_is_for_counting_by_hand(fest: Festival) -> None:
    """Without network the paper replaces the page."""
    register = fest.register()

    pages, text = sheet_text(render_sheet(load_sheet(fest.db, fest.group, fest.settings, register)))

    assert pages == 1
    assert "500" in text
    assert "Unterschrift" in text


def sheet_of(fest: Festival, register: PlanningCashRegister) -> pymupdf.Document:
    """Draws the sheet of a register.

    :param fest: The festival.
    :param register: The register.
    :return: The open PDF.
    """
    content = render_sheet(load_sheet(fest.db, fest.group, fest.settings, register))
    return pymupdf.open(stream=io.BytesIO(content), filetype="pdf")


def overlapping(document: pymupdf.Document) -> list[tuple[str, str]]:
    """Finds words of a PDF that are printed over each other.

    Two lines may touch, the box of a line is higher than its letters.

    :param document: The PDF.
    :return: Pairs of words.
    """
    found = []
    for page in document:
        words = [(pymupdf.Rect(word[:4]), word[4]) for word in page.get_text("words")]
        for index, (box, word) in enumerate(words):
            for other, text in words[index + 1 :]:
                shared = box & other
                if not shared.is_empty and shared.width > 0.5 and shared.height > 4:
                    found.append((word, text))
    return found


# Lowest baseline and right edge of the content of a page
BOTTOM = PAGE_HEIGHT - MARGIN - FOOTER_SPACE
RIGHT = PAGE_WIDTH - MARGIN
LONG_PROJECT = "Jubiläumskonzert zum 150-jährigen Bestehen der Stadtkapelle Beispielstadt"
LONG_REGISTER = "Kasse Essen und Getränke im großen Festzelt neben der Bühne"
LONG_AREA = "Getränkeausschank am Haupteingang und an der Weinlaube hinter dem Festzelt"


@pytest.mark.parametrize("counted", [False, True])
def test_long_names_are_wrapped_in_the_head_of_the_sheet(fest: Festival, counted: bool) -> None:
    """Project, register, area and everybody responsible stand there in full, on one page."""
    fest.project.name = LONG_PROJECT
    area = PlanningShiftArea(
        group_id=fest.group.id, project_id=fest.project.id, name=LONG_AREA, position=0
    )
    fest.db.add(area)
    fest.db.flush()
    register = fest.register(
        LONG_REGISTER,
        cash.LineValues("Speisen"),
        people=(fest.manager, fest.counter, fest.helper),
        area_id=area.id,
    )
    if counted:
        fest.count(register)

    with sheet_of(fest, register) as document:
        text = " ".join(word[4] for word in document[0].get_text("words"))
        assert document.page_count == 1
        assert "…" not in text
        for name in (LONG_PROJECT, LONG_REGISTER, LONG_AREA, "Klara Kasse, Zacharias Zähler,"):
            assert set(name.split()) <= set(text.split())
        assert overlapping(document) == []


@pytest.mark.parametrize("counted", [False, True])
def test_words_without_a_space_run_over_as_many_pages_as_they_need(
    fest: Festival, counted: bool
) -> None:
    """The longest names there can be: nothing is lost, overlaps or runs into the footer."""
    fest.project.name = "P" + "W" * 199
    area = PlanningShiftArea(
        group_id=fest.group.id, project_id=fest.project.id, name="B" + "M" * 199, position=0
    )
    fest.db.add(area)
    fest.db.flush()
    register = fest.register("K" + "W" * 99, cash.LineValues("Speisen"), area_id=area.id)
    for person in register.people:
        fest.db.delete(person)
    register.people = [
        PlanningCashPerson(group_id=fest.group.id, name="V" + "Q" * 199, position=position)
        for position in range(cash.MAX_PEOPLE)
    ]
    fest.db.commit()
    if counted:
        fest.count(register)

    with sheet_of(fest, register) as document:
        text = "".join(page.get_text() for page in document)
        assert document.page_count > 1
        # Every letter of the names is there; the labels of the sheet hold some of them as well
        lines = text.split()
        for letter, number in (("W", 199 + 99), ("M", 199), ("Q", 199 * cash.MAX_PEOPLE)):
            assert sum(line.count(letter) for line in lines if letter * 2 in line) == number
        assert overlapping(document) == []
        for page in document:
            content = [word for word in page.get_text("words") if word[1] < BOTTOM]
            assert all(word[3] < BOTTOM + 6 and word[2] <= RIGHT + 1 for word in content)
            assert page.get_text().count("500 €") <= 1
        # The table of notes and coins is never torn apart
        tables = [page.number for page in document if "500 €" in page.get_text()]
        assert [page.number for page in document if "1 Cent" in page.get_text()] == tables


# --- Deleting -----------------------------------------------------------------------------------


def test_deleting_the_project_takes_registers_and_files_along(fest: Festival) -> None:
    """Nothing stays behind, neither rows nor files."""
    register = fest.register()
    cash.save_expense(
        fest.db,
        fest.context(fest.counter),
        fest.settings,
        register,
        "Eis",
        money("1"),
        cash.Upload(pdf_bytes(), "eis.pdf"),
    )
    fest.count(register)
    fest.confirm(register)
    store = file_store(fest.settings)
    keys = [file_key(each) for each in fest.db.scalars(select(PlanningAttachment))]
    assert len(keys) == 2

    delete_project(fest.db, fest.project, store, with_cash=True)
    fest.db.commit()

    assert fest.db.scalar(select(func.count()).select_from(PlanningCashRegister)) == 0
    assert not any(there(store, key) for key in keys)


def test_deleting_an_open_register_deletes_its_files(fest: Festival) -> None:
    """An open register may go, with its receipts."""
    register = fest.register()
    cash.save_expense(
        fest.db,
        fest.context(fest.counter),
        fest.settings,
        register,
        "Eis",
        money("1"),
        cash.Upload(pdf_bytes(), "eis.pdf"),
    )
    fest.db.commit()

    cash.delete_register(fest.db, fest.settings, register, register.version)
    fest.db.commit()

    assert fest.db.scalar(select(func.count()).select_from(PlanningAttachment)) == 0
