# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the pages of the qualifications of the card index (#718, part B).

Covers the overview page ``/g/{slug}/register/qualifications`` with its filters, the sections
"Qualifikationen" and "Ausbilder-Angaben" on the master sheet (add, change, delete, proof) and the
rules that matter: a wrong entry is refused with a redirect and changes nothing, the hourly rate
field only exists with the fees right, a person of another club answers 404. All people and clubs
are invented; no test calls ``today()`` at import time.
"""

# ruff: noqa: F811
import io
from datetime import timedelta

from pypdf import PdfWriter
from sqlalchemy import select

from tests.helpers import log_in
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.roles import BOARD_KEY
from tutti.models import (
    RegisterPerson,
    RegisterPersonQualification,
    RegisterTeacher,
    User,
    ValueKind,
)

OVERVIEW = "/g/beispiel/register/qualifications"
SHEETS = "/g/beispiel/register/people"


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


def test_the_sheet_adds_changes_and_deletes_a_qualification_with_a_proof(
    env: Env, settings: Settings
) -> None:
    """Add with a proof, download, change and delete on the sheet."""
    anna = env.person("1", "Anna", "Treu")
    sign_in(env, settings)
    kind = env.value(ValueKind.QUALIFICATION, "Erste Hilfe")
    start = (today() - timedelta(days=100)).isoformat()
    end = (today() + timedelta(days=20)).isoformat()

    added = env.client.post(
        f"{SHEETS}/{anna.id}/qualifications",
        data={"kind_value_id": str(kind.id), "obtained_on": start, "valid_to": end},
        files={"proof": ("nachweis.pdf", pdf_bytes(), "application/pdf")},
        follow_redirects=False,
    )

    assert added.status_code == 303
    entry = env.db.scalars(select(RegisterPersonQualification)).one()
    assert entry.proof_key and entry.proof_name == "nachweis.pdf"
    sheet = env.client.get(f"{SHEETS}/{anna.id}").text
    assert "Qualifikationen" in sheet and "Erste Hilfe" in sheet and "Ausbilder" in sheet
    download = env.client.get(f"{SHEETS}/{anna.id}/qualifications/{entry.id}/proof")
    assert download.status_code == 200 and download.content.startswith(b"%PDF")

    changed = env.client.post(
        f"{SHEETS}/{anna.id}/qualifications/{entry.id}",
        data={"obtained_on": start, "valid_to": "", "remark": "neu", "remove_proof": "1"},
        follow_redirects=False,
    )

    assert changed.status_code == 303
    env.db.refresh(entry)
    assert entry.valid_to is None and entry.remark == "neu" and entry.proof_key is None
    missing = env.client.get(f"{SHEETS}/{anna.id}/qualifications/{entry.id}/proof")
    assert missing.status_code == 404

    env.client.post(f"{SHEETS}/{anna.id}/qualifications/{entry.id}/delete")
    assert env.db.scalars(select(RegisterPersonQualification)).all() == []


def test_a_wrong_entry_is_refused_with_a_redirect(env: Env, settings: Settings) -> None:
    """An unknown kind, a bad day, an end before the start and a non-PDF change nothing."""
    anna = env.person("1", "Anna", "Treu")
    sign_in(env, settings)
    kind = str(env.value(ValueKind.QUALIFICATION, "Dirigentenkurs").id)
    day = today().isoformat()
    before = (today() - timedelta(days=5)).isoformat()

    for data, files in (
        ({"kind_value_id": "", "obtained_on": day}, None),
        ({"kind_value_id": "kaputt", "obtained_on": day}, None),
        ({"kind_value_id": kind, "obtained_on": "gestern"}, None),
        ({"kind_value_id": kind, "obtained_on": day, "valid_to": before}, None),
        (
            {"kind_value_id": kind, "obtained_on": day},
            {"proof": ("x.pdf", b"kein pdf", "application/pdf")},
        ),
    ):
        refused = env.client.post(
            f"{SHEETS}/{anna.id}/qualifications", data=data, files=files, follow_redirects=False
        )
        assert refused.status_code == 303
    assert env.db.scalars(select(RegisterPersonQualification)).all() == []


def test_the_overview_page_filters_by_state_kind_and_search(env: Env, settings: Settings) -> None:
    """Expiring entries show under the filter, others do not."""
    anna = env.person("1", "Anna", "Treu")
    berta = env.person("2", "Berta", "Bunt")
    sign_in(env, settings)
    kind = str(env.value(ValueKind.QUALIFICATION, "Erste Hilfe").id)
    old = (today() - timedelta(days=900)).isoformat()
    for person, valid_to in ((anna, today() + timedelta(days=20)), (berta, None)):
        env.client.post(
            f"{SHEETS}/{person.id}/qualifications",
            data={
                "kind_value_id": kind,
                "obtained_on": old,
                "valid_to": valid_to.isoformat() if valid_to else "",
            },
        )

    everyone = env.client.get(OVERVIEW)
    expiring = env.client.get(OVERVIEW, params={"state": "expiring"})
    searched = env.client.get(OVERVIEW, params={"q": "Bunt", "kind": kind})
    garbage = env.client.get(OVERVIEW, params={"kind": "kaputt", "state": "kaputt"})

    assert everyone.status_code == 200 and "Treu" in everyone.text and "Bunt" in everyone.text
    assert "Treu" in expiring.text and "Bunt" not in expiring.text
    assert "Bunt" in searched.text and "Treu" not in searched.text
    assert garbage.status_code == 200


def test_the_hourly_rate_field_needs_the_fees_right(env: Env, settings: Settings) -> None:
    """The keeper saves the teacher data without the rate; the board role may set it."""
    anna = env.person("1", "Anna", "Treu")
    sign_in(env, settings)

    saved = env.client.post(
        f"{SHEETS}/{anna.id}/teacher",
        data={"instruments": "Trompete", "students": "4"},
        follow_redirects=False,
    )

    assert saved.status_code == 303
    teacher = env.db.get(RegisterTeacher, anna.id)
    assert teacher is not None and teacher.students == 4 and teacher.hourly_rate is None
    assert "hourly_rate" not in env.client.get(f"{SHEETS}/{anna.id}").text

    env.give(BOARD_KEY)
    assert "hourly_rate" in env.client.get(f"{SHEETS}/{anna.id}").text
    env.client.post(
        f"{SHEETS}/{anna.id}/teacher", data={"instruments": "Trompete", "hourly_rate": "55"}
    )
    env.db.refresh(teacher)
    assert teacher.hourly_rate == 55
    # A dot between the thousands is no decimal point (#1013)
    env.client.post(
        f"{SHEETS}/{anna.id}/teacher", data={"instruments": "Trompete", "hourly_rate": "1.000"}
    )
    env.db.refresh(teacher)
    assert teacher.hourly_rate == 1000

    env.client.post(f"{SHEETS}/{anna.id}/teacher/delete")
    assert env.db.get(RegisterTeacher, anna.id) is None


def test_a_person_of_another_club_answers_404(env: Env, settings: Settings) -> None:
    """Entries and teacher data of a foreign person are not reachable."""
    foreign = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Fritz", last_name="Fremd"
    )
    env.db.add(foreign)
    env.db.commit()
    sign_in(env, settings)
    kind = env.value(ValueKind.QUALIFICATION, "Dirigentenkurs")

    added = env.client.post(
        f"{SHEETS}/{foreign.id}/qualifications",
        data={"kind_value_id": str(kind.id), "obtained_on": today().isoformat()},
    )
    teacher = env.client.post(f"{SHEETS}/{foreign.id}/teacher", data={"instruments": "Horn"})

    assert added.status_code == 404 and teacher.status_code == 404
