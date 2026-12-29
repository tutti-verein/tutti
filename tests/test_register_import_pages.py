# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the pages of the member import below ``/g/{slug}/register/import`` (#722).

What the lists become is tested through the API in ``test_register_import.py``. Here: rights, the
upload, the review page with its choices, the way from the page to the card index with exactly the
fields a browser sends, a choice changed at the last moment, broken forms and the photos.
"""

# ruff: noqa: F811
import re

import httpx2
import pytest
from sqlalchemy import func, select

from tests.helpers import large_csv
from tests.markup import refused_fields
from tests.test_inventar_import_pages import form_of
from tests.test_register_honours_pages import sign_in
from tests.test_register_import import LISTS, SAME_NAMES, files_of, picture, stored, zipped
from tests.test_register_people_api import Env, env  # noqa: F401
from tutti.config import Settings
from tutti.models import RegisterPerson, RolePermission, ValueKind
from tutti.modules.mitglieder.access import SETUP, WRITE
from tutti.modules.mitglieder.people import RegisterPersonError
from tutti.modules.mitglieder.register_import import service
from tutti.modules.mitglieder.register_import.service import MAX_TOTAL_SHEETS
from tutti.table_import import pack_field

BASE = "/g/beispiel/register/import"


@pytest.fixture
def page(env: Env, settings: Settings) -> Env:
    """Signs the keeper of the card index in.

    :param env: The test world.
    :param settings: Settings of the app.
    :return: The world.
    """
    sign_in(env, settings)
    return env


def upload(env: Env, lists: dict[str, str]) -> httpx2.Response:
    """Uploads lists on the page.

    :param env: The test world.
    :param lists: Text by file name.
    :return: The answer.
    """
    return env.client.post(BASE, files=files_of(lists))


def count(env: Env) -> int:
    """Counts the people of the club.

    :param env: The test world.
    :return: Their number.
    """
    env.db.expire_all()
    return env.db.scalar(select(func.count()).select_from(RegisterPerson)) or 0


def test_from_the_upload_to_the_card_index(page: Env) -> None:
    """The page sends everything the next step needs; confirming leads to the list."""
    start = page.client.get(BASE)
    assert start.status_code == 200
    assert 'name="files"' in start.text and "multiple" in start.text

    review = upload(page, LISTS)
    assert review.status_code == 200, review.text
    assert count(page) == 0
    assert "Mitglieder nach Bereichen: Stammorchester, Jugendkapelle" in review.text
    assert "Dirigent" in review.text
    fields = form_of(review.text, "/check")

    checked = page.client.post(f"{BASE}/check", data=fields)
    assert checked.status_code == 200
    # Nothing was changed, so the page shows the same report
    assert form_of(checked.text, "/check")["checked"] == fields["checked"]

    done = page.client.post(f"{BASE}/confirm", data=fields, follow_redirects=False)
    assert done.status_code == 303, done.text
    assert done.headers["location"] == "/g/beispiel/register/people"
    assert count(page) == 5
    assert "5 neu" in page.client.get(done.headers["location"]).text

    again = upload(page, LISTS)
    assert "Aus diesen Listen entsteht nichts Neues." in again.text
    assert f"{BASE}/confirm" not in again.text


def test_a_choice_changed_at_the_last_moment_is_shown_first(page: Env) -> None:
    """Importing writes only what the page has shown."""
    review = upload(page, LISTS).text
    fields = form_of(review, "/check")
    name = re.search(r'name="(drop_[^"]+)"', review[review.index("Früher, Otto") :])
    assert name
    answer = page.client.post(f"{BASE}/confirm", data={**fields, name[1]: "1"})
    assert answer.status_code == 400
    assert "noch einmal" in answer.text
    assert count(page) == 0
    done = page.client.post(
        f"{BASE}/confirm", data=form_of(answer.text, "/check"), follow_redirects=False
    )
    assert done.status_code == 303
    assert count(page) == 4


def test_the_page_asks_once_for_the_people_without_a_word(page: Env) -> None:
    """One select among the names, "ohne Status" by default; new values are no answer to it."""
    review = upload(page, LISTS).text
    start = review.index("Personen ohne Angabe")
    select_html = review[start : review.index("</select>", start)]
    assert 'value="skip" selected>ohne Status' in select_html and 'value="new"' not in select_html
    left = page.value(ValueKind.STATUS, "Ausgetreten")
    fields = form_of(review, "/check")
    name = re.search(r'name="(value_[^"]+)"', select_html)
    assert name and fields[name[1]] == "skip"
    checked = page.client.post(f"{BASE}/check", data={**fields, name[1]: str(left.id)}).text
    assert "Status: Ausgetreten" in checked and "Kein Status zugeordnet" not in checked
    done = page.client.post(
        f"{BASE}/confirm", data=form_of(checked, "/check"), follow_redirects=False
    )
    assert done.status_code == 303 and count(page) == 5


def test_a_name_nobody_knows_waits_for_an_answer(page: Env) -> None:
    """The select starts with "bitte wählen", not with a new value."""
    review = upload(page, LISTS).text
    start = review.index("Vorstand Verwaltung <span")
    select_html = review[start : review.index("</select>", start)]
    assert re.findall(r'value="([^"]*)" selected', select_html) == [""]
    checked = page.client.post(f"{BASE}/check", data=form_of(review, "/check")).text
    start = checked.index("Vorstand Verwaltung <span")
    assert "Nicht in der Werteliste" in checked[start : start + 1500]


def test_the_page_asks_who_a_row_is(page: Env) -> None:
    """The question offers both people; the answer decides."""
    review = upload(page, SAME_NAMES).text
    assert "Wer ist das?" in review and "1 offene Frage" in review
    name = re.search(r'name="(match_[^"]+)"', review)
    option = re.search(r'<option value="([^"]+)"[^>]*>Doppelt, Eva \(Nr\. 22', review)
    assert name and option
    fields = {**form_of(review, "/check"), name[1]: option[1]}
    checked = page.client.post(f"{BASE}/check", data=fields).text
    assert "offene Frage" not in checked
    page.client.post(f"{BASE}/confirm", data=form_of(checked, "/check"))
    page.db.expire_all()
    assert stored(page, "22").birth_date is not None
    assert stored(page, "21").birth_date is None


def test_sending_the_form_twice_creates_nobody_twice(page: Env) -> None:
    """The new person is one more candidate of the question, so the page asks again."""
    page.person("1", "Hans", "Doppelt")
    page.person("2", "Hans", "Doppelt")
    review = upload(page, {"A.csv": "Vorname,Name,Ort\nHans,Doppelt,Dorf\n"}).text
    fields = {**form_of(review, "/check"), "match_0-2": "new"}
    fields = form_of(page.client.post(f"{BASE}/check", data=fields).text, "/check")
    sent = [
        page.client.post(f"{BASE}/confirm", data=fields, follow_redirects=False).status_code
        for _again in range(2)
    ]
    assert sent == [303, 400] and count(page) == 3


def buttons(html: str) -> list[str]:
    """Lists the submit buttons of the review form in the order of the page.

    :param html: Page body.
    :return: Where each one sends the form, ``check`` for the form's own address.
    """
    form = html[html.index(f'action="{BASE}/check"') :]
    found = re.findall(r"<button\b[^>]*>", form[: form.index("</form>")])
    targets = [
        re.search(r'formaction="[^"]*/(\w+)"', tag) for tag in found if "button" not in tag[7:]
    ]
    return [target[1] if target else "check" for target in targets]


def test_enter_never_imports(page: Env) -> None:
    """A browser presses the first submit button for Enter, so that one only checks."""
    assert buttons(upload(page, LISTS).text) == ["check", "confirm"]
    page.client.post(f"{BASE}/confirm", data=form_of(upload(page, LISTS).text, "/check"))
    assert buttons(upload(page, LISTS).text) == ["check"]


def test_the_page_names_columns_that_are_left_out(page: Env) -> None:
    """The note stands above the choices, not only in the folded list of columns."""
    lists = {"Größen.csv": "Nummer,Vorname,Name,Kleidergröße\n12,Anna,Beispiel,M\n"}
    text = upload(page, lists).text
    note = text[: text.index('id="columns-heading"')]
    assert "Nicht übernommene Spalten" in note and "Kleidergröße" in note
    known = {"Aktive Mitglieder.csv": LISTS["Aktive Mitglieder.csv"]}
    assert "Nicht übernommene Spalten" not in upload(page, known).text


def test_the_result_says_once_that_the_import_is_done(
    page: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The heading says it, the line below only counts."""

    def refuse(*_args: object) -> None:
        raise RegisterPersonError("Das geht nicht.", 422)

    monkeypatch.setattr(service, "_write_entry", refuse)
    lists = {"Liste.csv": "Nummer,Vorname,Name,Aktiv\n12,Anna,Beispiel,ja\n"}
    fields = form_of(upload(page, lists).text, "/check")
    done = page.client.post(f"{BASE}/confirm", data=fields).text
    main = done[done.index("<h1>") :]
    assert "Nicht übernommen" in main and "1 neu" in main
    assert main.count("Import abgeschlossen") == 1


def test_a_hidden_field_with_too_many_sheets_is_refused(page: Env) -> None:
    """Each sheet costs time on the page, so their number has a limit before they are read."""
    sheet = {"name": "A", "headers": ["Name"], "rows": []}
    sheets = pack_field([sheet] * (MAX_TOTAL_SHEETS + 1))
    answer = page.client.post(f"{BASE}/check", data={"sheets": sheets})
    assert answer.status_code == 400 and "lade die Datei neu hoch" in answer.text


def test_a_large_list_reaches_the_next_step(page: Env) -> None:
    """Its text is longer than a form field may be, packed it fits (#1384)."""
    lists = {"Liste.csv": large_csv(["Nummer", "Vorname", "Name"], ["{n}", "Anna", "Muster {n}"])}
    review = page.client.post(BASE, files=files_of(lists))
    answer = page.client.post(f"{BASE}/check", data=form_of(review.text, "/check"))
    assert answer.status_code == 200 and "Muster 1" in answer.text


@pytest.mark.parametrize(
    "sheets",
    [
        "",
        "[]",
        "nothing",
        *(pack_field(data) for data in ([], {}, [{"name": 1}], [{"name": "A", "headers": 5}])),
    ],
)
@pytest.mark.parametrize("step", ["check", "confirm"])
def test_a_broken_form_asks_for_the_file_again(page: Env, step: str, sheets: str) -> None:
    """A tampered hidden field is an error on the page, never a crash."""
    answer = page.client.post(f"{BASE}/{step}", data={"sheets": sheets})
    assert answer.status_code == 400
    assert "lade die Datei neu hoch" in answer.text
    assert count(page) == 0


def test_a_file_that_is_no_table_is_named(page: Env) -> None:
    """The upload page comes back with the name of the file."""
    answer = page.client.post(
        BASE, files=[("files", ("kaputt.xlsx", b"nothing", "application/zip"))]
    )
    assert answer.status_code == 400
    shown = refused_fields(answer.text)
    assert list(shown) == ["files"]
    assert "kaputt.xlsx" in shown["files"]


def test_the_page_names_the_photos_it_left_out(page: Env) -> None:
    """Stored photos and problems are shown together."""
    page.person("12", "Anna", "Beispiel")
    archive = zipped({"12.jpg": picture(), "99.jpg": picture()})
    answer = page.client.post(
        f"{BASE}/photos", files={"file": ("fotos.zip", archive, "application/zip")}
    )
    assert answer.status_code == 200
    assert "1 Foto übernommen." in answer.text and "99.jpg" in answer.text
    page.db.expire_all()
    assert stored(page, "12").photo_key
    wrong = page.client.post(
        f"{BASE}/photos", files={"file": ("fotos.zip", b"none", "application/zip")}
    )
    assert wrong.status_code == 400
    assert "keine lesbare ZIP-Datei" in wrong.text


def test_setting_up_alone_is_not_enough(page: Env) -> None:
    """Whoever may only maintain the lists sees why the forms are missing."""
    role = page.membership.roles[0]
    kept = {entry.permission for entry in role.permissions}
    assert {SETUP, WRITE} <= kept
    for entry in list(role.permissions):
        if entry.permission == WRITE:
            page.db.delete(entry)
    page.db.commit()
    page.db.expire_all()
    assert not page.db.scalars(
        select(RolePermission).where(
            RolePermission.role_id == role.id, RolePermission.permission == WRITE
        )
    ).all()
    start = page.client.get(BASE)
    assert start.status_code == 200
    assert "Dir fehlt das Recht" in start.text and 'name="files"' not in start.text
    assert upload(page, LISTS).status_code == 403
    page.give("committee")
    assert page.client.get(BASE).status_code == 403
