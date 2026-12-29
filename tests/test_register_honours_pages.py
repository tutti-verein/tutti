# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the pages of the honours of the card index (#717, part B).

Covers the page "Ehrungen" (``/g/{slug}/register/honours``) with planning, awarding and taking
back, the order list as CSV, the "Laudatio-Spickzettel" as PDF and the topic for the committee, the
section "Ehrungen" on the master sheet with the certificate, and the catalogue in the
administration. The rules that matter: a planned honour leaves the due list and shows in the
planned section, an awarded one is no longer due, the committee topic needs the committee module
and its right, a person of another club answers 404. All people and clubs are invented.
"""

# ruff: noqa: F811
import io
from datetime import date, timedelta

from pypdf import PdfReader, PdfWriter
from sqlalchemy import select

from tests.helpers import log_in
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    CommitteeTopic,
    GroupRole,
    HonourState,
    Instrument,
    RegisterFunctionPeriod,
    RegisterHonour,
    RegisterInstrument,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterStatusPeriod,
    RolePermission,
    User,
    ValueKind,
)
from tutti.modules import switch_modules
from tutti.modules.mitglieder import honours

DUE = "/g/beispiel/register/honours"
SHEETS = "/g/beispiel/register/people"
CATALOGUE = "/g/beispiel/register/honour-catalog"


def sign_in(env: Env, settings: Settings) -> None:
    """Logs the member of the world in for the pages.

    :param env: The test world.
    :param settings: Settings of the app.
    """
    log_in(env.client, env.db.get(User, env.membership.user_id), settings)


def pdf_bytes() -> bytes:
    """Draws a one-page synthetic PDF.

    :return: PDF bytes.
    """
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def catalogue(env: Env) -> dict[str, RegisterHonour]:
    """Creates the default catalogue and returns it by name.

    :param env: The test world.
    :return: The honours by name.
    """
    honours.create_default_honours(env.db, env.group.account_id)
    env.db.commit()
    return {h.name: h for h in env.db.scalars(select(RegisterHonour))}


def member_since(env: Env, person: RegisterPerson, start: date, end: date | None = None) -> None:
    """Stores an "Aktiv" status period that counts for the honours.

    :param env: The test world.
    :param person: The person.
    :param start: First day.
    :param end: Last day, ``None`` while it runs.
    """
    env.db.add(
        RegisterStatusPeriod(
            person_id=person.id,
            value_id=env.value(ValueKind.STATUS, "Aktiv").id,
            valid_from=start,
            valid_to=end,
        )
    )
    env.db.commit()


def pick(person: RegisterPerson, honour: RegisterHonour) -> str:
    """Writes a checked box of the page.

    :param person: The person.
    :param honour: The honour.
    :return: ``<person id>:<honour id>``.
    """
    return f"{person.id}:{honour.id}"


def test_the_page_lists_who_falls_due_and_a_break_pushes_it_back(
    env: Env, settings: Settings
) -> None:
    """20 active years hit a member with a break one year later than one without."""
    names = catalogue(env)
    anna = env.person("1", "Anna", "Ohnepause")
    member_since(env, anna, date(2000, 1, 1))
    berta = env.person("2", "Berta", "Mitpause")
    member_since(env, berta, date(2000, 1, 1), date(2009, 12, 31))
    member_since(env, berta, date(2011, 1, 1))
    sign_in(env, settings)

    page_2019 = env.client.get(DUE, params={"year": 2019}).text
    page_2020 = env.client.get(DUE, params={"year": 2020}).text

    silver = names["Verbandsehrennadel Silber"]
    assert pick(anna, silver) in page_2019
    assert pick(berta, silver) not in page_2019
    assert pick(berta, silver) in page_2020
    assert "Anna Ohnepause" in page_2019 and "01.01.2000" in page_2019
    # The issuer has a colour of its own (#1412)
    assert '<span class="nw-badge nw-issuer-verband ms-1">Verband</span>' in page_2019


def test_a_bad_year_goes_back_to_the_default(env: Env, settings: Settings) -> None:
    """A year out of range or no number does not break the page."""
    sign_in(env, settings)

    assert env.client.get(DUE, params={"year": 1700}, follow_redirects=False).status_code == 303
    assert env.client.get(DUE, params={"year": "abc"}, follow_redirects=False).status_code == 303
    assert env.client.get(DUE).status_code == 200


def test_planning_moves_a_pair_to_the_planned_section_and_unplanning_back(
    env: Env, settings: Settings
) -> None:
    """A planned honour is not due any more but listed as planned; taking it back restores it."""
    names = catalogue(env)
    silver = names["Verbandsehrennadel Silber"]
    anna = env.person("1", "Anna", "Treu")
    member_since(env, anna, date(1995, 1, 1))
    sign_in(env, settings)

    planned = env.client.post(
        f"{DUE}/plan",
        data={"year": "2015", "pick": [pick(anna, silver)]},
        follow_redirects=False,
    )

    assert planned.status_code == 303
    entry = env.db.scalars(select(RegisterPersonHonour)).one()
    assert (entry.state, entry.year) == (HonourState.PLANNED, 2015)
    page = env.client.get(DUE, params={"year": 2015}).text
    assert "Vorgesehen für 2015" in page
    due_section = page.split('id="planned-heading"')[0]
    assert pick(anna, silver) not in due_section
    assert pick(anna, silver) in page.split('id="planned-heading"')[1]

    env.client.post(
        f"{DUE}/unplan", data={"year": "2015", "pick": [pick(anna, silver)]}, follow_redirects=False
    )

    assert env.db.scalars(select(RegisterPersonHonour)).all() == []
    assert pick(anna, silver) in env.client.get(DUE, params={"year": 2015}).text


def test_a_refused_selection_changes_nothing_and_shows_a_toast(
    env: Env, settings: Settings
) -> None:
    """A pair that does not fall due is refused as a whole; the page answers with a redirect."""
    names = catalogue(env)
    anna = env.person("1", "Anna", "Neu")
    member_since(env, anna, date(2020, 1, 1))
    sign_in(env, settings)

    refused = env.client.post(
        f"{DUE}/plan",
        data={"year": "2021", "pick": [pick(anna, names["Verbandsehrennadel Silber"])]},
        follow_redirects=False,
    )

    assert refused.status_code == 303
    assert env.db.scalars(select(RegisterPersonHonour)).all() == []
    assert (
        env.client.post(
            f"{DUE}/plan", data={"year": "2021", "pick": ["kaputt"]}, follow_redirects=False
        ).status_code
        == 303
    )
    assert (
        env.client.post(f"{DUE}/plan", data={"year": "2021"}, follow_redirects=False).status_code
        == 303
    )


def test_awarding_enters_the_day_and_the_honour_is_no_longer_due(
    env: Env, settings: Settings
) -> None:
    """Due and planned pairs are awarded in one step with the day and the occasion."""
    names = catalogue(env)
    bronze, silver = names["Verbandsehrennadel Bronze"], names["Verbandsehrennadel Silber"]
    anna = env.person("1", "Anna", "Treu")
    member_since(env, anna, date(1995, 1, 1))
    sign_in(env, settings)
    env.client.post(f"{DUE}/plan", data={"year": "2015", "pick": [pick(anna, silver)]})
    day = (today() - timedelta(days=1)).isoformat()

    done = env.client.post(
        f"{DUE}/award",
        data={
            "year": "2015",
            "pick": [pick(anna, silver), pick(anna, bronze)],
            "awarded_on": day,
            "occasion": "Jahreskonzert",
        },
        follow_redirects=False,
    )

    assert done.status_code == 303
    rows = {r.honour_id: r for r in env.db.scalars(select(RegisterPersonHonour))}
    assert {r.state for r in rows.values()} == {HonourState.AWARDED}
    assert rows[silver.id].occasion == "Jahreskonzert"
    assert rows[silver.id].awarded_on == today() - timedelta(days=1)
    assert pick(anna, silver) not in env.client.get(DUE, params={"year": 2015}).text
    without_day = env.client.post(
        f"{DUE}/award", data={"year": "2015", "pick": [pick(anna, silver)]}, follow_redirects=False
    )
    assert without_day.status_code == 303


def test_the_order_list_and_the_speech_notes_hold_due_and_planned(
    env: Env, settings: Settings
) -> None:
    """CSV and PDF hold the people falling due and the planned ones, with instruments, functions."""
    names = catalogue(env)
    silver = names["Verbandsehrennadel Silber"]
    anna = env.person("1", "Anna", "Treu")
    berta = env.person("2", "Berta", "Plan")
    for person in (anna, berta):
        member_since(env, person, date(1995, 1, 1))
    instrument = env.db.scalars(select(Instrument)).first()
    assert instrument is not None
    env.db.add(RegisterInstrument(person_id=anna.id, instrument_id=instrument.id, rank=1))
    env.db.add(
        RegisterFunctionPeriod(
            person_id=anna.id,
            value_id=env.value(ValueKind.FUNCTION, "Kassier(in)").id,
            valid_from=date(2005, 1, 1),
            valid_to=date(2012, 12, 31),
        )
    )
    env.db.commit()
    sign_in(env, settings)
    env.client.post(f"{DUE}/plan", data={"year": "2015", "pick": [pick(berta, silver)]})

    csv = env.client.get(f"{DUE}/due.csv", params={"year": 2015})
    pdf = env.client.get(f"{DUE}/laudatio.pdf", params={"year": 2015})

    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    assert "Anna Treu" in csv.text and "Berta Plan" in csv.text
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf.content)).pages)
    assert "Anna Treu" in text and "Berta Plan" in text
    assert "Kassier" in text and "2005" in text and instrument.name in text
    assert env.client.get(f"{DUE}/laudatio.pdf", params={"year": 1500}).status_code == 404
    assert env.client.get(f"{DUE}/due.csv", params={"year": "x"}).status_code == 404


def test_an_empty_year_still_gives_a_pdf(env: Env, settings: Settings) -> None:
    """Without anybody due the notes are one page with a short sentence."""
    sign_in(env, settings)

    pdf = env.client.get(f"{DUE}/laudatio.pdf", params={"year": 2015})

    assert pdf.status_code == 200
    assert len(PdfReader(io.BytesIO(pdf.content)).pages) == 1


def test_the_topic_for_the_committee_needs_the_module_and_the_right(
    env: Env, settings: Settings
) -> None:
    """With the committee on and the right to submit topics the list becomes a topic."""
    names = catalogue(env)
    anna = env.person("1", "Anna", "Treu")
    member_since(env, anna, date(1995, 1, 1))
    sign_in(env, settings)
    assert env.client.post(f"{DUE}/topic", data={"year": "2015"}).status_code == 404
    assert "Thema für den Ausschuss" not in env.client.get(DUE, params={"year": 2015}).text

    switch_modules(env.db, env.group, {"mitglieder", "ausschuss"})
    env.membership.roles = [
        standard_role(env.db, env.group.id, "mitglieder"),
        standard_role(env.db, env.group.id, COMMITTEE_KEY),
    ]
    env.db.commit()
    assert (
        "Als vertrauliches Thema für den Ausschuss"
        in env.client.get(DUE, params={"year": 2015}).text
    )
    made = env.client.post(f"{DUE}/topic", data={"year": "2015"}, follow_redirects=False)

    assert made.status_code == 303 and made.headers["location"].endswith("/committee/topics")
    topic = env.db.scalars(select(CommitteeTopic)).one()
    assert topic.title == "Ehrungen 2015"
    assert "Anna Treu" in (topic.description or "")
    assert names["Verbandsehrennadel Silber"].name in (topic.description or "")
    assert topic.requested_by_membership_id == env.membership.id
    # The committee role holds the right for confidential items: confidential, with the joining day
    assert topic.confidential and "01.01.1995" in (topic.description or "")


def test_without_the_confidential_right_the_topic_is_open_and_names_no_joining_day(
    env: Env, settings: Settings
) -> None:
    """Only name, honour and years reach an open topic; the button says nothing confidential."""
    names = catalogue(env)
    anna = env.person("1", "Anna", "Treu")
    member_since(env, anna, date(1995, 1, 1))
    switch_modules(env.db, env.group, {"mitglieder", "ausschuss"})
    writer = GroupRole(group_id=env.group.id, name="Themen einreichen")
    writer.permissions = [RolePermission(permission="ausschuss.schreiben")]
    env.db.add(writer)
    env.membership.roles = [standard_role(env.db, env.group.id, "mitglieder"), writer]
    env.db.commit()
    sign_in(env, settings)

    page = env.client.get(DUE, params={"year": 2015}).text
    made = env.client.post(f"{DUE}/topic", data={"year": "2015"}, follow_redirects=False)

    assert "Als Thema für den Ausschuss vormerken" in page
    assert "Als vertrauliches Thema" not in page
    assert made.status_code == 303
    topic = env.db.scalars(select(CommitteeTopic)).one()
    assert not topic.confidential
    assert "Anna Treu" in (topic.description or "")
    assert names["Verbandsehrennadel Silber"].name in (topic.description or "")
    assert "1995" not in (topic.description or "") and "Eintritt" not in (topic.description or "")


def test_the_sheet_shows_honours_and_takes_a_certificate(env: Env, settings: Settings) -> None:
    """Add, change and delete an honour on the sheet; the certificate downloads and goes with it."""
    names = catalogue(env)
    bronze = names["Verbandsehrennadel Bronze"]
    anna = env.person("1", "Anna", "Treu")
    sign_in(env, settings)
    day = (today() - timedelta(days=3)).isoformat()

    added = env.client.post(
        f"{SHEETS}/{anna.id}/honours",
        data={
            "honour_id": str(bronze.id),
            "state": "awarded",
            "awarded_on": day,
            "occasion": "Jahreskonzert",
            "remark": "mit Urkunde",
        },
        files={"certificate": ("urkunde.pdf", pdf_bytes(), "application/pdf")},
        follow_redirects=False,
    )

    assert added.status_code == 303
    entry = env.db.scalars(select(RegisterPersonHonour)).one()
    assert entry.certificate_key and entry.certificate_name == "urkunde.pdf"
    sheet = env.client.get(f"{SHEETS}/{anna.id}").text
    assert "Ehrungen" in sheet and bronze.name in sheet and "Jahreskonzert" in sheet
    download = env.client.get(f"{SHEETS}/{anna.id}/honours/{entry.id}/certificate")
    assert download.status_code == 200 and download.content.startswith(b"%PDF")

    changed = env.client.post(
        f"{SHEETS}/{anna.id}/honours/{entry.id}",
        data={"state": "planned", "year": "2031", "remove_certificate": "1"},
        follow_redirects=False,
    )

    assert changed.status_code == 303
    env.db.refresh(entry)
    assert (entry.state, entry.year, entry.awarded_on) == (HonourState.PLANNED, 2031, None)
    assert entry.certificate_key is None
    assert env.client.get(f"{SHEETS}/{anna.id}/honours/{entry.id}/certificate").status_code == 404

    env.client.post(f"{SHEETS}/{anna.id}/honours/{entry.id}/delete")
    assert env.db.scalars(select(RegisterPersonHonour)).all() == []


def test_a_wrong_entry_on_the_sheet_is_refused_with_a_redirect(
    env: Env, settings: Settings
) -> None:
    """A missing day, an unknown state and a file that is no PDF change nothing."""
    names = catalogue(env)
    bronze = names["Verbandsehrennadel Bronze"]
    anna = env.person("1", "Anna", "Treu")
    sign_in(env, settings)
    base = {"honour_id": str(bronze.id)}

    for data, files in (
        ({**base, "state": "awarded"}, None),
        ({**base, "state": "unbekannt"}, None),
        ({"honour_id": "", "state": "planned", "year": "2020"}, None),
        (
            {**base, "state": "planned", "year": "2020"},
            {"certificate": ("x.pdf", b"kein pdf", "application/pdf")},
        ),
    ):
        refused = env.client.post(
            f"{SHEETS}/{anna.id}/honours", data=data, files=files, follow_redirects=False
        )
        assert refused.status_code == 303
    assert env.db.scalars(select(RegisterPersonHonour)).all() == []


def test_rights_and_other_clubs(env: Env, settings: Settings) -> None:
    """Without the module role the pages are closed; a person of another club is a 404."""
    names = catalogue(env)
    foreign_person = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Fritz", last_name="Fremd"
    )
    env.db.add(foreign_person)
    env.db.commit()
    sign_in(env, settings)
    assert (
        env.client.post(
            f"{SHEETS}/{foreign_person.id}/honours",
            data={
                "honour_id": str(names["Verbandsehrennadel Bronze"].id),
                "state": "planned",
                "year": "2020",
            },
        ).status_code
        == 404
    )

    env.give(COMMITTEE_KEY)
    assert env.client.get(DUE).status_code == 200
    assert env.client.post(f"{DUE}/plan", data={"year": "2015"}).status_code == 403
    assert env.client.get(CATALOGUE).status_code == 403

    env.give("member")
    assert env.client.get(DUE).status_code in (403, 404)
    assert env.client.get(f"{DUE}/laudatio.pdf").status_code in (403, 404)


def test_the_catalogue_page_creates_changes_archives_and_deletes(
    env: Env, settings: Settings
) -> None:
    """Defaults once, then create, rename, archive; one in use cannot be deleted."""
    sign_in(env, settings)
    assert env.client.get(CATALOGUE).status_code == 200

    assert env.client.post(f"{CATALOGUE}/defaults", follow_redirects=False).status_code == 303
    assert len(env.db.scalars(select(RegisterHonour)).all()) == 7
    env.client.post(f"{CATALOGUE}/defaults")
    assert len(env.db.scalars(select(RegisterHonour)).all()) == 7

    env.client.post(
        CATALOGUE,
        data={
            "name": "Ehrennadel Sonne",
            "issuer": "verein",
            "basis": "member_years",
            "years": "12",
        },
    )
    sun = env.db.scalars(
        select(RegisterHonour).where(RegisterHonour.name == "Ehrennadel Sonne")
    ).one()
    assert (sun.years, sun.basis.value) == (12, "member_years")
    page = env.client.get(CATALOGUE).text
    assert "Ehrennadel Sonne" in page and "Verbandsehrennadel Gold mit Diamant" in page
    for issuer, label in (("verband", "Verband"), ("verein", "Verein")):
        assert f'<span class="nw-badge nw-issuer-{issuer} ms-1">{label}</span>' in page

    refused = env.client.post(
        CATALOGUE,
        data={"name": "ehrennadel sonne", "issuer": "verein", "basis": "none"},
        follow_redirects=False,
    )
    assert refused.status_code == 303
    assert len(env.db.scalars(select(RegisterHonour)).all()) == 8

    env.client.post(
        f"{CATALOGUE}/{sun.id}",
        data={"name": "Ehrennadel Mond", "issuer": "kreis", "basis": "none", "archived": "1"},
    )
    env.db.refresh(sun)
    assert (sun.name, sun.years, sun.archived, sun.issuer.value) == (
        "Ehrennadel Mond",
        None,
        True,
        "kreis",
    )
    env.client.post(f"{CATALOGUE}/{sun.id}/move", data={"direction": "up"})
    env.client.post(f"{CATALOGUE}/{sun.id}/delete")
    assert env.db.get(RegisterHonour, sun.id) is None

    used = env.db.scalars(select(RegisterHonour)).first()
    anna = env.person("1", "Anna", "Treu")
    env.db.add(
        RegisterPersonHonour(
            account_id=env.group.account_id,
            person_id=anna.id,
            honour_id=used.id,
            state=HonourState.PLANNED,
            year=2030,
        )
    )
    env.db.commit()
    env.client.post(f"{CATALOGUE}/{used.id}/delete")
    assert env.db.get(RegisterHonour, used.id) is not None


def test_a_honour_of_another_club_answers_404_on_the_catalogue_page(
    env: Env, settings: Settings
) -> None:
    """An honour id from another club is not found."""
    foreign = honours.create_honour(env.db, env.foreign.account_id, "Fremde Ehrung")
    env.db.commit()
    sign_in(env, settings)

    assert env.client.post(f"{CATALOGUE}/{foreign.id}", data={"name": "X"}).status_code == 404
    assert env.client.post(f"{CATALOGUE}/{foreign.id}/delete").status_code == 404
