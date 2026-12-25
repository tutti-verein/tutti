# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of the offices of the committee (#753).

The catalogue of offices and its settings in the administration (``ausschuss.vorlagen``), the
line-up with offices, kinds and terms, the fragment that suggests the end of a term, "Wahlen
fällig" with a cut-off, the chronicle and the hints. Rights: the everyday pages open with
``ausschuss.lesen``, the setup pages with ``ausschuss.vorlagen``, another group answers 404.
Groups and names are invented.
"""

import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import HTMX, log_in, without_ids
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    CommitteeOffice,
    CommitteeSeat,
    Group,
    GroupRole,
    Membership,
    OfficeAppointment,
    Role,
    RolePermission,
    SeatKind,
    User,
)
from tutti.modules.ausschuss.access import READ, TEMPLATES
from tutti.modules.ausschuss.common import Person
from tutti.modules.ausschuss.offices import (
    OfficeSettings,
    OfficeValues,
    create_default_offices,
    create_office,
    office_settings,
    store_office_settings,
)
from tutti.modules.ausschuss.seats import SeatValues, create_seat

BASE = "/g/beispiel/committee"
SETUP_PAGES = (f"{BASE}/offices", f"{BASE}/seats")
EVERYDAY_PAGES = (f"{BASE}/elections", f"{BASE}/office-history", BASE)


def with_permissions(db: Session, group: Group, name: str, *keys: str) -> tuple[User, Membership]:
    """Creates a member whose only role holds exactly the given permissions.

    :param db: Database session of the test.
    :param group: The group.
    :param name: Name of the user.
    :param keys: Permission keys of the role.
    :return: The user and the membership.
    """
    user = make_user(db, name)
    membership = add_member(db, group, user, Role.MEMBER)
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()
    return user, membership


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


@pytest.fixture
def maintainer(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> TestClient:
    """Logs in a member who reads the minutes and maintains the setup.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db_session: Database session of the test.
    :param group: The group.
    :return: The logged-in client.
    """
    user, _membership = with_permissions(db_session, group, "Pflege", READ, TEMPLATES)
    log_in(client, user, settings)
    return client


@pytest.fixture
def reader(client: TestClient, settings: Settings, db_session: Session, group: Group) -> TestClient:
    """Logs in a member who only reads the minutes.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db_session: Database session of the test.
    :param group: The group.
    :return: The logged-in client.
    """
    user, _membership = with_permissions(db_session, group, "Leser", READ)
    log_in(client, user, settings)
    return client


def offices_of_group(db: Session, group: Group) -> list[CommitteeOffice]:
    """Reads the offices of the group by name.

    :param db: Database session.
    :param group: The group.
    :return: The offices.
    """
    db.expire_all()
    return list(
        db.scalars(
            select(CommitteeOffice)
            .where(CommitteeOffice.group_id == group.id)
            .order_by(CommitteeOffice.name)
        )
    )


def seat_in(
    db: Session,
    group: Group,
    name: str,
    office: CommitteeOffice | None,
    **values: object,
) -> CommitteeSeat:
    """Adds a seat with a free name to an office.

    :param db: Database session.
    :param group: The group.
    :param name: Name of the person.
    :param office: The office, or none.
    :param values: Further fields of ``SeatValues``.
    :return: The seat.
    """
    seat = create_seat(
        db, group, SeatValues(Person(name=name), office_id=office.id if office else None, **values)
    )
    db.commit()
    return seat


# --- Rights ---------------------------------------------------------------------------------


def test_setup_pages_open_with_the_right_to_maintain(maintainer: TestClient) -> None:
    """The catalogue and the line-up answer 200 with ``ausschuss.vorlagen``."""
    for page in SETUP_PAGES:
        assert maintainer.get(page).status_code == 200, page


def test_everyday_pages_open_for_a_reader(reader: TestClient) -> None:
    """ "Wahlen fällig", the chronicle and the start page open with ``ausschuss.lesen``."""
    for page in EVERYDAY_PAGES:
        assert reader.get(page).status_code == 200, page


def test_a_reader_cannot_open_or_change_the_setup(
    reader: TestClient, db_session: Session, group: Group
) -> None:
    """The catalogue, the settings and the fragment answer 403 without ``ausschuss.vorlagen``."""
    office = create_office(db_session, group, OfficeValues("Kassier"))
    db_session.commit()

    assert reader.get(f"{BASE}/offices").status_code == 403
    assert reader.post(f"{BASE}/offices", data={"name": "Neu"}).status_code == 403
    assert reader.post(f"{BASE}/offices/defaults").status_code == 403
    assert reader.post(f"{BASE}/offices/{office.id}", data={"name": "X"}).status_code == 403
    assert reader.post(f"{BASE}/offices/{office.id}/delete").status_code == 403
    assert reader.post(f"{BASE}/office-settings", data={}).status_code == 403
    assert reader.get(f"{BASE}/seats/term-end").status_code == 403


def test_a_member_without_the_read_right_sees_none_of_it(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A plain member gets 403 on every page of the offices."""
    user, _membership = with_permissions(db_session, group, "Nur Mitglied")
    log_in(client, user, settings)

    for page in (*SETUP_PAGES, *EVERYDAY_PAGES[:2]):
        assert client.get(page).status_code == 403, page


def test_the_menu_lists_the_pages(maintainer: TestClient) -> None:
    """ "Wahlen" is an entry of the module menu, "Ämter" one of the administration."""
    assert f'href="{BASE}/elections"' in maintainer.get(BASE).text
    assert f'href="{BASE}/offices"' in maintainer.get(f"{BASE}/seats").text


def test_offices_of_another_group_answer_404(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """An office of another group is not found by any route."""
    other = make_group(db_session, "fremd")
    foreign = create_office(db_session, other, OfficeValues("Fremdes Amt"))
    db_session.commit()

    assert maintainer.post(f"{BASE}/offices/{foreign.id}", data={"name": "X"}).status_code == 404
    assert maintainer.post(f"{BASE}/offices/{foreign.id}/delete").status_code == 404
    assert maintainer.post(f"{BASE}/offices/{foreign.id}/move", data={}).status_code == 404
    assert maintainer.get(f"{BASE}/offices/{foreign.id}/history").status_code == 404
    assert foreign.name in {office.name for office in offices_of_group(db_session, other)}


# --- Catalogue ------------------------------------------------------------------------------


def test_an_office_is_created_changed_moved_and_deleted(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The modal forms save an office; the toasts tell what happened."""
    created = maintainer.post(
        f"{BASE}/offices",
        data={
            "name": "Kassier",
            "seats_min": "1",
            "seats_max": "2",
            "term_years": "3",
            "appointment": "elected",
            "in_committee": "1",
            "bylaw_ref": "§ 8 Abs. 2",
        },
        follow_redirects=True,
    )
    maintainer.post(f"{BASE}/offices", data={"name": "Schriftführung", "in_committee": "1"})

    assert "Amt „Kassier“ angelegt." in created.text
    cashier, scribe = offices_of_group(db_session, group)[0], offices_of_group(db_session, group)[1]
    assert (cashier.name, cashier.seats_max, cashier.term_years) == ("Kassier", 2, 3)
    assert cashier.bylaw_ref == "§ 8 Abs. 2"

    changed = maintainer.post(
        f"{BASE}/offices/{cashier.id}",
        data={"name": "Kassenwart", "seats_min": "1", "seats_max": "1", "term_years": "2"},
        follow_redirects=True,
    )
    assert "Amt gespeichert." in changed.text
    db_session.expire_all()
    assert cashier.name == "Kassenwart"
    # A checkbox that is not ticked is not sent: the office is no longer part of the committee
    assert cashier.in_committee is False and cashier.is_chair is False

    maintainer.post(f"{BASE}/offices/{scribe.id}/move", data={"direction": "up"})
    db_session.expire_all()
    assert scribe.position < cashier.position

    deleted = maintainer.post(f"{BASE}/offices/{scribe.id}/delete", follow_redirects=True)
    assert "gelöscht" in deleted.text
    assert [office.name for office in offices_of_group(db_session, group)] == ["Kassenwart"]


def test_a_refused_entry_comes_back_as_a_toast(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A taken name, a place range turned around and a text that is no number are refused."""
    create_office(db_session, group, OfficeValues("Kassier"))
    db_session.commit()

    taken = maintainer.post(f"{BASE}/offices", data={"name": "kassier"}, follow_redirects=True)
    turned = maintainer.post(
        f"{BASE}/offices",
        data={"name": "Beisitzer", "seats_min": "3", "seats_max": "1"},
        follow_redirects=True,
    )
    broken = maintainer.post(
        f"{BASE}/offices", data={"name": "Beisitzer", "term_years": "x"}, follow_redirects=True
    )

    assert "Es gibt schon ein Amt mit diesem Namen." in taken.text
    assert "Die Höchstzahl der Plätze" in turned.text
    assert "Die Amtsdauer fehlt." in broken.text
    assert len(offices_of_group(db_session, group)) == 1


def test_the_usual_offices_are_created_once_with_a_count(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The button adds the usual offices, a second press adds nothing and says so."""
    first = maintainer.post(f"{BASE}/offices/defaults", follow_redirects=True)
    count = len(offices_of_group(db_session, group))
    second = maintainer.post(f"{BASE}/offices/defaults", follow_redirects=True)

    assert f"{count} Ämter angelegt." in first.text
    assert count >= 7
    assert "Alle üblichen Ämter gibt es schon." in second.text
    assert len(offices_of_group(db_session, group)) == count
    page = maintainer.get(f"{BASE}/offices").text
    assert "Kassenprüfer" in page and "Nicht im Ausschuss" in page


def test_the_reference_to_the_regulations_is_text_without_a_statute(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Without a statute in the group the reference stays plain text."""
    create_office(db_session, group, OfficeValues("Kassier", bylaw_ref="§ 8 Abs. 2"))
    db_session.commit()

    page = maintainer.get(f"{BASE}/offices").text

    assert "§ 8 Abs. 2" in page
    assert "/committee/satzung/" not in page


def test_the_settings_are_saved(maintainer: TestClient, db_session: Session, group: Group) -> None:
    """The day of the next general meeting and the hints are kept."""
    saved = maintainer.post(
        f"{BASE}/office-settings",
        data={"next_assembly_on": "2027-03-20", "hint_many_offices": "1"},
        follow_redirects=True,
    )
    broken = maintainer.post(
        f"{BASE}/office-settings", data={"next_assembly_on": "gestern"}, follow_redirects=True
    )

    assert "Einstellungen gespeichert." in saved.text
    assert "Bitte ein gültiges Datum eingeben." in broken.text
    db_session.expire_all()
    stored = office_settings(db_session, group)
    assert stored.next_assembly_on == date(2027, 3, 20)
    assert (stored.hint_many_offices, stored.hint_chair_staffing) == (True, False)
    assert 'value="2027-03-20"' in maintainer.get(f"{BASE}/offices").text


def test_the_history_of_an_office_is_shown(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """An office links to its history, a rename shows old and new value."""
    office = create_office(db_session, group, OfficeValues("Kassier"))
    db_session.commit()
    maintainer.post(
        f"{BASE}/offices/{office.id}",
        data={"name": "Kassenwart", "in_committee": "1", "seats_min": "1", "seats_max": "1"},
    )

    assert (
        f'hx-get="{BASE}/offices/{office.id}/history"'
        in maintainer.get(f"{BASE}/offices?history={office.id}").text
    )
    shown = maintainer.get(f"{BASE}/offices/{office.id}/history", headers=HTMX).text
    assert "Kassier → Kassenwart" in shown


# --- Line-up --------------------------------------------------------------------------------


def test_the_line_up_is_grouped_by_office_with_kind_and_term(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Seats stand under their office with the term and a badge for the kind."""
    chair = create_office(db_session, group, OfficeValues("1. Vorsitz", is_chair=True))
    helper = create_office(db_session, group, OfficeValues("Beisitzer", 2, 4))
    db_session.commit()
    seat_in(
        db_session,
        group,
        "Anna Beispiel",
        chair,
        elected_on=date(2026, 3, 1),
        elected_until=date(2028, 3, 1),
    )
    seat_in(db_session, group, "Toni Muster", helper, kind=SeatKind.BY_ELECTION)
    seat_in(db_session, group, "Ohne Amt Person", None)

    # The hints above the list name people as well, the list starts at its heading
    page = maintainer.get(f"{BASE}/seats").text.split('id="current-heading"')[1]

    assert page.index("1. Vorsitz") < page.index("Anna Beispiel")
    assert "Amtszeit 01.03.2026 – 01.03.2028" in page
    assert "Ersatzwahl" in page
    assert "1 von 2–4 Plätzen" in page
    assert "1 Person fehlt" in page
    assert page.index("Beisitzer") < page.index("Toni Muster") < page.index("Ohne Amt Person")


def test_a_seat_is_created_with_office_kind_and_term(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The form sets the office; the end of the term is suggested from its term when empty."""
    office = create_office(db_session, group, OfficeValues("Kassier", term_years=3))
    db_session.commit()

    maintainer.post(
        f"{BASE}/seats",
        data={
            "name": "Anna Beispiel",
            "office": str(office.id),
            "kind": "elected",
            "elected_on": "2026-03-20",
        },
    )

    db_session.expire_all()
    seat = db_session.scalars(select(CommitteeSeat).where(CommitteeSeat.group_id == group.id)).one()
    assert seat.office_id == office.id
    assert seat.function == "Kassier"
    assert seat.elected_until == date(2029, 3, 20)


def test_a_seat_refuses_an_unknown_kind_or_office(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A made-up kind, an office of another group and a broken day are refused."""
    other = make_group(db_session, "fremd")
    foreign = create_office(db_session, other, OfficeValues("Fremdes Amt"))
    db_session.commit()

    kind = maintainer.post(
        f"{BASE}/seats", data={"name": "A", "kind": "ehrenhalber"}, follow_redirects=True
    )
    office = maintainer.post(
        f"{BASE}/seats", data={"name": "A", "office": str(foreign.id)}, follow_redirects=True
    )
    day = maintainer.post(
        f"{BASE}/seats", data={"name": "A", "elected_on": "morgen"}, follow_redirects=True
    )

    assert "Diese Art der Besetzung gibt es nicht." in kind.text
    assert "Dieses Amt gehört nicht zur Gruppe." in office.text
    assert "Bitte ein gültiges Datum eingeben." in day.text
    assert db_session.scalars(select(CommitteeSeat)).all() == []


def test_the_term_end_is_suggested_by_the_server(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The fragment adds the term of the office to the day; other kinds keep what was typed."""
    office = create_office(db_session, group, OfficeValues("Kassier", term_years=2))
    db_session.commit()
    url = f"{BASE}/seats/term-end"

    suggested = maintainer.get(
        url, params={"prefix": "new-seat", "office": str(office.id), "elected_on": "2026-03-20"}
    ).text
    interim = maintainer.get(
        url,
        params={
            "office": str(office.id),
            "elected_on": "2026-03-20",
            "kind": "by_election",
            "elected_until": "2026-12-31",
        },
    ).text
    unknown = maintainer.get(url, params={"office": "nope", "elected_on": "2026-03-20"}).text
    hostile = maintainer.get(url, params={"prefix": '"><script>'}).text

    assert 'id="new-seat-until"' in suggested and 'value="2028-03-20"' in suggested
    assert 'value="2026-12-31"' in interim and "Vorschlag" not in interim
    assert 'value=""' in unknown
    assert "<script>" not in hostile and 'id="seat-until"' in hostile


def test_interim_kinds_suggest_the_day_of_the_next_general_meeting(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """By-election and acting take the day from the settings, or stay empty without one."""
    office = create_office(db_session, group, OfficeValues("Kassier", term_years=2))
    db_session.commit()
    url = f"{BASE}/seats/term-end"
    params = {"office": str(office.id), "elected_on": "2026-03-20", "kind": "by_election"}

    without = maintainer.get(url, params={**params, "elected_until": "2028-03-20"}).text
    emptied = maintainer.get(
        url, params={**params, "elected_until": "2028-03-20", "last_suggestion": "2028-03-20"}
    ).text
    store_office_settings(db_session, group, OfficeSettings(next_assembly_on=date(2027, 4, 10)))
    db_session.commit()
    suggested = maintainer.get(url, params=params).text

    assert 'value="2028-03-20"' in without  # typed by hand, nothing suggested
    assert 'value=""' in emptied and "noch nicht eingetragen" in emptied
    assert 'value="2027-04-10"' in suggested and "nächsten Mitgliederversammlung" in suggested
    assert 'name="last_suggestion" value="2027-04-10"' in suggested


def test_a_day_typed_by_hand_survives_a_change_of_the_office(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The suggestion replaces the field only while it is empty or still the last suggestion."""
    office = create_office(db_session, group, OfficeValues("Kassier", term_years=2))
    db_session.commit()
    url = f"{BASE}/seats/term-end"
    params = {"office": str(office.id), "elected_on": "2026-03-20"}

    typed = maintainer.get(
        url, params={**params, "elected_until": "2027-01-01", "last_suggestion": "2028-03-20"}
    ).text
    unchanged = maintainer.get(
        url, params={**params, "elected_until": "2028-03-20", "last_suggestion": "2028-03-20"}
    ).text
    empty = maintainer.get(url, params={**params, "elected_until": ""}).text

    assert 'name="elected_until" value="2027-01-01"' in typed
    assert 'name="elected_until" value="2028-03-20"' in unchanged
    assert 'name="elected_until" value="2028-03-20"' in empty


def test_the_checkboxes_of_the_offices_page_sit_in_touch_sized_rows(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Every checkbox of the page is inside a ``nw-checks`` block (rows of at least 44 px)."""
    create_office(db_session, group, OfficeValues("Kassier"))
    db_session.commit()

    page = maintainer.get(f"{BASE}/offices").text

    # The reminder switch is the one checkbox outside nw-checks: a plain Bootstrap switch
    switches = page.count('role="switch"')
    assert switches == 1
    assert page.count('type="checkbox"') == page.count("nw-checks nw-checks-one") * 2 + 1 + switches
    assert 'class="form-check mb-2"' not in page


def test_the_term_end_at_the_end_of_the_calendar_gives_no_error(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A day in the year 9999 yields an empty field instead of a server error."""
    office = create_office(db_session, group, OfficeValues("Kassier", term_years=2))
    db_session.commit()

    response = maintainer.get(
        f"{BASE}/seats/term-end", params={"office": str(office.id), "elected_on": "9999-06-01"}
    )

    assert response.status_code == 200
    assert 'value=""' in response.text and "Vorschlag" not in response.text


def test_the_reference_in_the_list_does_not_break_after_the_section_sign(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The list shows "§ 8 Abs. 2" with a no-break space after the sign."""
    create_office(db_session, group, OfficeValues("Kassier", bylaw_ref="§ 8 Abs. 2"))
    db_session.commit()

    page = maintainer.get(f"{BASE}/offices").text

    assert "§\u00a08 Abs. 2" in page
    assert "· §\u00a08 Abs. 2" in page


def test_the_term_end_ignores_an_office_of_another_group(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The term of a foreign office is not suggested."""
    other = make_group(db_session, "fremd")
    foreign = create_office(db_session, other, OfficeValues("Fremdes Amt", term_years=5))
    db_session.commit()

    page = maintainer.get(
        f"{BASE}/seats/term-end", params={"office": str(foreign.id), "elected_on": "2026-03-20"}
    ).text

    assert "2031" not in without_ids(page)


def test_seats_move_within_their_office(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Moving a seat swaps it with the next seat of the same office, not with a neighbour's."""
    first_office = create_office(db_session, group, OfficeValues("A-Amt", 1, 2))
    second_office = create_office(db_session, group, OfficeValues("B-Amt", 1, 2))
    db_session.commit()
    one = seat_in(db_session, group, "Eins", first_office)
    other = seat_in(db_session, group, "Dazwischen", second_office)
    two = seat_in(db_session, group, "Zwei", first_office)

    maintainer.post(f"{BASE}/seats/{two.id}/move", data={"direction": "up"})

    db_session.expire_all()
    assert two.position < one.position
    assert other.position == 1


def test_an_overdue_term_is_marked(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A seat whose term has passed shows the badge."""
    office = create_office(db_session, group, OfficeValues("Kassier"))
    db_session.commit()
    seat_in(
        db_session,
        group,
        "Anna Beispiel",
        office,
        elected_on=today() - timedelta(days=900),
        elected_until=today() - timedelta(days=10),
    )

    assert "Amtszeit abgelaufen" in maintainer.get(f"{BASE}/seats").text


def test_appointed_offices_have_their_own_section_and_stay_out_of_the_card(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The page names what the committee appoints apart; the overview card counts only elections."""
    dirigent = create_office(
        db_session, group, OfficeValues("Dirigent", appointment=OfficeAppointment.APPOINTED)
    )
    db_session.commit()
    seat_in(
        db_session,
        group,
        "Anna Beispiel",
        dirigent,
        elected_on=today() - timedelta(days=700),
        elected_until=today() + timedelta(days=30),
    )

    page = maintainer.get(f"{BASE}/elections").text
    card = maintainer.get(BASE).text

    assert "Vom Ausschuss zu bestellen" in page
    assert "Fällige Bestellungen" in page
    assert "Von der Mitgliederversammlung zu wählen" not in page
    assert "Bis" in card and "Amtszeit endet" not in card
    assert "Besetzung, die der Ausschuss selbst bestellt" in card


def test_an_overstaffed_office_shows_a_badge_on_the_line_up(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """More current seats than places: badge and hint appear, an office in order has none."""
    kassier = create_office(db_session, group, OfficeValues("Kassier"))
    db_session.commit()
    seat_in(db_session, group, "Anna Beispiel", kassier)
    assert "überbesetzt" not in maintainer.get(f"{BASE}/seats").text

    seat_in(db_session, group, "Berta Muster", kassier)
    page = maintainer.get(f"{BASE}/seats").text

    assert 'nw-badge-warn" title="1 Person über der Höchstzahl">überbesetzt' in page
    assert "Diese Ämter haben mehr Personen als Plätze" in page


# --- Hints ----------------------------------------------------------------------------------


def make_three_offices(db: Session, group: Group) -> list[CommitteeOffice]:
    """Creates a chair office, a normal office and an office outside the committee.

    :param db: Database session.
    :param group: The group.
    :return: The three offices.
    """
    offices = [
        create_office(db, group, OfficeValues("1. Vorsitz", is_chair=True)),
        create_office(db, group, OfficeValues("Kassier")),
        create_office(db, group, OfficeValues("Kassenprüfer", in_committee=False)),
    ]
    db.commit()
    return offices


def test_hints_show_on_the_setup_page_and_to_readers_of_the_elections(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The hints are listed with the people; they block nothing."""
    chair, cashier, auditor = make_three_offices(db_session, group)
    seat_in(db_session, group, "Anna Beispiel", chair)
    seat_in(db_session, group, "Anna Beispiel", cashier)
    seat_in(db_session, group, "Anna Beispiel", auditor)

    for page in (f"{BASE}/seats", f"{BASE}/elections"):
        text = maintainer.get(page).text
        assert "Hinweise zur Besetzung" in text, page
        assert "Die Vorsitzämter sind mit weniger als zwei Personen besetzt." in text
        assert "außerhalb des Ausschusses" in text


def test_hints_can_be_switched_off(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """With all three rules off the box is gone."""
    chair, _cashier, _auditor = make_three_offices(db_session, group)
    seat_in(db_session, group, "Anna Beispiel", chair)
    assert "Hinweise zur Besetzung" in maintainer.get(f"{BASE}/seats").text

    store_office_settings(db_session, group, OfficeSettings(None, False, False, False))
    db_session.commit()

    assert "Hinweise zur Besetzung" not in maintainer.get(f"{BASE}/seats").text


def test_hints_are_not_shown_without_a_right_to_read(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Somebody who may read neither the committee nor maintain the setup sees no hint."""
    chair, _cashier, _auditor = make_three_offices(db_session, group)
    seat_in(db_session, group, "Anna Beispiel", chair)
    user, _membership = with_permissions(db_session, group, "Nur Mitglied")
    log_in(client, user, settings)

    assert client.get(f"{BASE}/elections").status_code == 403
    assert client.get(f"{BASE}/seats").status_code == 403


# --- Elections due --------------------------------------------------------------------------


def test_elections_due_lists_terms_by_the_cutoff(
    reader: TestClient, db_session: Session, group: Group
) -> None:
    """Seats whose term ends by the cut-off are due, the others are not; ``?cutoff=`` changes it."""
    cashier = create_office(db_session, group, OfficeValues("Kassier"))
    scribe = create_office(db_session, group, OfficeValues("Schriftführung"))
    db_session.commit()
    seat_in(db_session, group, "Anna Beispiel", cashier, elected_until=date(2027, 3, 1))
    seat_in(db_session, group, "Toni Muster", scribe, elected_until=date(2028, 3, 1))
    store_office_settings(db_session, group, OfficeSettings(date(2027, 3, 20)))
    db_session.commit()

    page = reader.get(f"{BASE}/elections").text
    later = reader.get(f"{BASE}/elections?cutoff=2028-04-01").text

    assert "Anna Beispiel" in page and "Toni Muster" not in page
    assert 'value="2027-03-20"' in page
    assert "nächste Mitgliederversammlung aus den Einstellungen" in page
    assert "Anna Beispiel" in later and "Toni Muster" in later
    assert "von Hand gewählt" in later


def test_elections_due_marks_overdue_by_elections_and_vacancies(
    reader: TestClient, db_session: Session, group: Group
) -> None:
    """Overdue seats, by-elections and offices below their minimum are shown as such."""
    cashier = create_office(db_session, group, OfficeValues("Kassier"))
    helper = create_office(db_session, group, OfficeValues("Beisitzer", 2, 4))
    create_office(db_session, group, OfficeValues("Schriftführung"))
    db_session.commit()
    seat_in(db_session, group, "Anna Beispiel", cashier, elected_until=today() - timedelta(days=30))
    seat_in(
        db_session,
        group,
        "Toni Muster",
        helper,
        kind=SeatKind.BY_ELECTION,
        elected_until=today() + timedelta(days=700),
    )

    page = reader.get(f"{BASE}/elections").text

    assert "überfällig" in page
    assert "Ersatzwahl" in page
    assert "Toni Muster" in page
    assert "Unbesetzte Plätze" in page
    assert "1 von mindestens 2 besetzt" in page
    assert "Schriftführung" in page.split("Unbesetzte Plätze")[1]


def test_elections_due_without_anything_says_so(reader: TestClient) -> None:
    """With no office the page shows the empty message and a date for the cut-off."""
    page = reader.get(f"{BASE}/elections").text

    assert "ist keine Wahl fällig." in page
    assert "ein Jahr ab heute" in page


def test_a_broken_cutoff_falls_back_to_the_default(reader: TestClient) -> None:
    """A link with an unreadable day still opens."""
    broken = reader.get(f"{BASE}/elections?cutoff=bald")
    assert broken.status_code == 200 and "ein Jahr ab heute" in broken.text
    for day in ("2028-04-01", " 20280401"):
        assert "ein Jahr ab heute" not in reader.get(f"{BASE}/elections?cutoff={day}").text


def test_the_start_page_counts_the_elections_due(
    reader: TestClient, db_session: Session, group: Group
) -> None:
    """The card on the overview counts due seats and vacancies and links to the page."""
    cashier = create_office(db_session, group, OfficeValues("Kassier"))
    db_session.commit()
    seat_in(db_session, group, "Anna Beispiel", cashier, elected_until=today() + timedelta(days=10))

    page = reader.get(BASE).text

    assert "Wahlen fällig" in page
    assert "1 Amtszeit endet" in page
    assert f'href="{BASE}/elections"' in page


def test_the_elections_page_links_the_settings_for_a_maintainer(maintainer: TestClient) -> None:
    """The link to the settings is for those who maintain the setup."""
    assert f"{BASE}/offices#settings-heading" in maintainer.get(f"{BASE}/elections").text


def test_the_elections_page_hides_the_setup_links_from_a_reader(reader: TestClient) -> None:
    """A plain reader does not get links to pages that would answer 403."""
    page = reader.get(f"{BASE}/elections").text

    assert f"{BASE}/offices#settings-heading" not in page


# --- Chronicle ------------------------------------------------------------------------------


def test_the_chronicle_lists_current_and_former_holders(
    reader: TestClient, db_session: Session, group: Group
) -> None:
    """Each office lists who held it, ended seats included, by start."""
    cashier = create_office(db_session, group, OfficeValues("Kassier"))
    db_session.commit()
    seat_in(
        db_session,
        group,
        "Erika Früher",
        cashier,
        active_from=date(2018, 1, 1),
        active_to=date(2022, 12, 31),
    )
    seat_in(db_session, group, "Anna Beispiel", cashier, active_from=date(2023, 1, 1))

    page = reader.get(f"{BASE}/office-history").text

    assert page.index("Erika Früher") < page.index("Anna Beispiel")
    assert "01.01.2018 – 31.12.2022" in page
    assert "im Amt" in page


def test_the_chronicle_filters_by_office_and_person(
    reader: TestClient, db_session: Session, group: Group
) -> None:
    """Filtering by office and by member narrows the list; a broken id shows everything."""
    cashier = create_office(db_session, group, OfficeValues("Kassier"))
    scribe = create_office(db_session, group, OfficeValues("Schriftführung"))
    member = add_member(db_session, group, make_user(db_session, "Toni Muster"))
    db_session.commit()
    seat_in(db_session, group, "Anna Beispiel", cashier)
    create_seat(db_session, group, SeatValues(Person(membership_id=member.id), office_id=scribe.id))
    db_session.commit()

    def entries(query: str) -> str:
        """Gives the part of the page below the filter, where the entries are."""
        return (
            reader.get(f"{BASE}/office-history?{query}")
            .text.split('class="nw-filters"')[1]
            .split("</form>")[1]
        )

    by_office = entries(f"office={cashier.id}")
    by_person = entries(f"person={member.id}")
    broken = entries("office=x&person=y")
    nothing = reader.get(f"{BASE}/office-history?office={scribe.id}&person={uuid.uuid4()}")

    assert "Anna Beispiel" in by_office and "Toni Muster" not in by_office
    assert "Toni Muster" in by_person and "Anna Beispiel" not in by_person
    assert "Anna Beispiel" in broken and "Toni Muster" in broken
    assert "Dazu gibt es keinen Eintrag." in nothing.text


def test_the_chronicle_of_an_empty_group_says_so(reader: TestClient) -> None:
    """Without seats the page explains where the entries come from."""
    assert "Noch keine Ämter besetzt." in reader.get(f"{BASE}/office-history").text


def test_the_chronicle_shows_nothing_of_another_group(
    reader: TestClient, db_session: Session, group: Group
) -> None:
    """Seats of another group never show up."""
    other = make_group(db_session, "fremd")
    foreign = create_office(db_session, other, OfficeValues("Fremdes Amt"))
    db_session.commit()
    seat_in(db_session, other, "Fremder Kassier", foreign)

    page = reader.get(f"{BASE}/office-history?office={foreign.id}").text

    assert "Fremder Kassier" not in page and "Fremdes Amt" not in page


def test_default_offices_are_created_by_the_service_for_the_page(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The line-up shows offices without a seat as places that are missing."""
    create_default_offices(db_session, group)
    db_session.commit()

    page = maintainer.get(f"{BASE}/seats").text

    assert "1. Vorsitz" in page
    assert "Person fehlt" in page


def test_a_successor_who_starts_later_does_not_overstaff_the_office(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Both are listed, only the one in office today takes the place (#1088)."""
    change = today() + timedelta(days=30)
    chair = CommitteeOffice(group_id=group.id, name="Vorsitz", seats_min=1, seats_max=1)
    db_session.add(chair)
    db_session.flush()
    for name, start, end in (("Anna", None, change), ("Berta", change + timedelta(days=1), None)):
        db_session.add(
            CommitteeSeat(
                group_id=group.id, name=name, office_id=chair.id, active_from=start, active_to=end
            )
        )
    db_session.commit()

    page = maintainer.get(f"{BASE}/seats").text

    assert "Anna" in page and "Berta" in page
    assert "1 von 1 Platz" in page
    assert "überbesetzt" not in page
