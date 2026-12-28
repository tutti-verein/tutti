# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that pages and API save the sheet music by the same rules and tell the same (#1092).

Score sets, their files and comments, and setlists are written by one service for both. What an
entry with several mistakes is refused with, how many numbers the sync hands out and how many
events the history gets are easy to change by accident, so they are fixed here, together with the
few differences between pages and API that are meant. All names and pieces are invented.
"""

import re
import uuid
from collections.abc import Iterator
from html import unescape
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, seen, use_fake_idp
from tests.factories import (
    add_heading_entry,
    add_member,
    add_piece_entry,
    list_values,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tests.markup import refused_fields
from tests.test_score_files import instrument_named, make_pdf
from tutti.config import Settings
from tutti.db import get_db
from tutti.forscore.metadata import MAX_TEXT_LENGTH
from tutti.models import (
    Group,
    ObjectEvent,
    Piece,
    Role,
    ScoreSet,
    ScoreSetComment,
    ScoreSetStatus,
    Setlist,
    SetlistKind,
    User,
)
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.setlists.history import SETLIST_KIND
from tutti.modules.noten.setlists.templates import save_as_template

WEB = "/g/beispiel"
API = f"/api/v1{WEB}"
NOWHERE = str(uuid.uuid4())
LONG = "x" * (MAX_TEXT_LENGTH + 1)

TITLE = "Bitte einen Titel angeben."
DURATION = "Die Dauer bitte als Minuten:Sekunden angeben, zum Beispiel 3:30."
TEMPO = "Das Tempo bitte als Zahl von 1 bis 400 Schlägen pro Minute angeben."
COST = "Die Kosten bitte als Betrag angeben, zum Beispiel 49,90."
ADDRESS = "Bitte eine vollständige Webadresse mit http:// oder https:// angeben."
TAKEN = "Diese Archivnummer ist in der Gruppe schon vergeben."
CONFLICT = "Jemand hat inzwischen gespeichert. Deine Änderungen stehen noch hier"
NO_TYPE = "Unbekannter Typ."
NO_TEMPLATE = "Unbekannte Vorlage."
PLAYED = "Diese Setlist ist gespielt. Öffne sie wieder, um sie zu ändern."


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel", "Beispielstadt")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Edda Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def client(app: FastAPI, client: TestClient, settings: Settings, editor: User) -> TestClient:
    """Signs the editor in, on the pages and with a token for the API.

    :param app: App under test.
    :param client: Client of the test.
    :param settings: Settings of the app.
    :param editor: The editor.
    :return: The client.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    log_in(client, editor, settings)
    client.headers.update(bearer(idp.token(sub=editor.oidc_subject, email=editor.email)))
    return client


def post(client: TestClient, path: str, **data: Any) -> Response:
    """Sends a form of the pages.

    :param client: The signed-in client.
    :param path: Path below the group.
    :param data: The fields.
    :return: The answer, a redirect not followed.
    """
    return client.post(f"{WEB}/{path}", data=data, follow_redirects=False)


def refused(response: Response) -> tuple[int, str, str, list[str]]:
    """Reads a refusal of the API.

    :param response: The answer.
    :return: Status, code, message and the names of the fields.
    """
    detail = response.json()["detail"]
    fields = [each["field"] for each in detail["errors"]]
    return response.status_code, detail["code"], detail["message"], fields


def counted(db: Session, group: Group, kind: str) -> tuple[int, int]:
    """Counts what a save leaves for sync and history.

    :param db: Database session.
    :param group: The group.
    :param kind: Kind of the object in the history.
    :return: The last change number of the group and the number of events of this kind.
    """
    db.expire_all()
    events = db.scalar(select(func.count(ObjectEvent.id)).where(ObjectEvent.kind == kind))
    return group.change_seq, events or 0


class Watch:
    """Tells how many change numbers and events each step of a test took."""

    def __init__(self, db: Session, group: Group, kind: str) -> None:
        """Starts to count.

        :param db: Database session.
        :param group: The group.
        :param kind: Kind of the object in the history.
        """
        self._counted = lambda: counted(db, group, kind)
        self._last = self._counted()

    def step(self) -> tuple[int, int]:
        """Counts since the last step.

        :return: New change numbers and new events.
        """
        before, self._last = self._last, self._counted()
        return self._last[0] - before[0], self._last[1] - before[1]


# --- score sets ------------------------------------------------------------------------------


@pytest.mark.parametrize("editing", [False, True])
@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"title": " ", "duration": "lang"}, TITLE),
        ({"composer": LONG, "duration": "lang"}, "Komponist"),
        ({"duration": "lang", "tempo": "schnell"}, DURATION),
        ({"tempo": "schnell", "archive_number": LONG}, TEMPO),
        ({"archive_number": LONG, "purchase_cost": "viel"}, "Archivnummer"),
        ({"purchase_cost": "viel", "publisher_url": "nirgends"}, COST),
        ({"publisher_url": "nirgends", "archive_number": "A-1"}, ADDRESS),
        ({"archive_number": "A-1"}, TAKEN),
    ],
)
def test_the_form_of_a_score_set_names_the_first_mistake(
    client: TestClient,
    db_session: Session,
    group: Group,
    changes: dict[str, str],
    message: str,
    editing: bool,
) -> None:
    """Of two mistakes always the same one is told, the input stays and nothing is saved."""
    make_score_set(db_session, group, "Erster", archive_number="A-1")
    score_set = make_score_set(db_session, group, "Marsch", composer="Muster")
    watch = Watch(db_session, group, SCORE_SET_KIND)
    path = f"scores/{score_set.id}/edit" if editing else "scores"

    answer = post(client, path, **({"title": "Neu", "genre": "Polka"} | changes))

    assert answer.status_code == 400
    assert message in answer.text and "Polka" in answer.text
    assert watch.step() == (0, 0)
    assert db_session.scalar(select(func.count()).select_from(ScoreSet)) == 2
    assert (score_set.piece.title, score_set.piece.genre) == ("Marsch", None)


@pytest.mark.parametrize("editing", [False, True])
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("title", " "),
        ("composer", LONG),
        ("gema_work_number", LONG),
        ("musical_key", "Quatsch"),
        ("time_signature", "zwei"),
        ("tempo", "schnell"),
        ("duration", "lang"),
        ("difficulty", LONG),
        ("tags", LONG),
        ("archive_number", "A-1"),
        ("storage_location", LONG),
        ("publisher_url", "nirgends"),
        ("recording_url", "nirgends"),
        ("purchase_date", "gestern"),
        ("purchase_cost", "viel"),
        ("purchase_shop", "Nirgends"),
        ("invoice_number", LONG),
    ],
)
def test_the_form_of_a_score_set_marks_the_wrong_field(
    client: TestClient, db_session: Session, group: Group, field: str, value: str, editing: bool
) -> None:
    """Only this field, with the message below it and on top; what is in it stays (#1264)."""
    make_score_set(db_session, group, "Erster", archive_number="A-1")
    score_set = make_score_set(db_session, group, "Marsch")
    path = f"scores/{score_set.id}/edit" if editing else "scores"

    page = post(client, path, **({"title": "Neu"} | {field: value}))

    assert page.status_code == 400
    assert list(refused_fields(page.text)) == [field]
    assert f'data-nw-refusal="{field}-error"' in page.text
    if field not in ("musical_key", "purchase_shop"):  # lists cannot show what they do not have
        assert fields_of(page.text)[field] == value


@pytest.mark.parametrize(
    ("changes", "status", "code", "field"),
    [
        ({"title": " ", "composer": LONG}, 422, "invalid", "title"),
        ({"composer": LONG, "duration_seconds": 60_000}, 422, "invalid", "composer"),
        ({"duration_seconds": 60_000, "archive_number": LONG}, 422, "invalid", "duration_seconds"),
        (
            {"storage_location": LONG, "purchase": {"purchase_shop": "Nirgends"}},
            422,
            "invalid",
            "storage_location",
        ),
        (
            {"purchase": {"purchase_shop": "Nirgends"}, "archive_number": "A-1"},
            422,
            "invalid",
            "purchase.purchase_shop",
        ),
        ({"archive_number": "A-1"}, 409, "already_exists", "archive_number"),
    ],
)
def test_the_api_names_the_first_mistake_of_a_score_set(
    client: TestClient,
    db_session: Session,
    group: Group,
    changes: dict[str, Any],
    status: int,
    code: str,
    field: str,
) -> None:
    """The same order for a new score set and a changed one; nothing is saved."""
    make_score_set(db_session, group, "Erster", archive_number="A-1")
    score_set = make_score_set(db_session, group, "Marsch")
    url = f"{API}/scores/{score_set.id}"
    body = {"title": "Neu"} | changes
    known = seen(client, url, {})
    watch = Watch(db_session, group, SCORE_SET_KIND)

    for answer in (client.post(f"{API}/scores", json=body), client.put(url, json=body | known)):
        assert (refused(answer)[:2], refused(answer)[3]) == ((status, code), [field])

    # The app closes the session of a refused request, that of the test is shared
    db_session.rollback()
    assert watch.step() == (0, 0)
    assert db_session.scalar(select(func.count()).select_from(ScoreSet)) == 2
    assert score_set.piece.title == "Marsch"


def test_an_outdated_version_counts_after_the_title(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """The title is checked before the group is locked, everything else after it."""
    url = f"{API}/scores/{make_score_set(db_session, group).id}"

    untitled = client.put(url, json={"title": " ", "version": "alt"})
    too_long = client.put(url, json={"title": "Neu", "composer": LONG, "version": "alt"})

    assert refused(untitled) == (422, "invalid", TITLE, ["title"])
    assert refused(too_long)[:2] == (409, "version_conflict")


def opened(client: TestClient, score_set: ScoreSet) -> dict[str, str]:
    """Opens the form of a score set and reads what the browser would send back.

    :param client: The signed-in client.
    :param score_set: The score set.
    :return: Text of every input by name, the chosen option of the lists.
    """
    page = client.get(f"{WEB}/scores/{score_set.id}/edit")
    assert page.status_code == 200
    return fields_of(page.text)


def fields_of(page: str) -> dict[str, str]:
    """Reads the fields of the score set form.

    :param page: HTML of the page.
    :return: Text of every input by name, the chosen option of the lists.
    """
    form = page[page.index("data-warn-unsaved") :]
    form = form[: form.index("</form>")]
    found = {}
    for tag in re.findall(r"<input[^>]*>", form):
        name, value = re.search(r' name="(\w+)"', tag), re.search(r' value="([^"]*)"', tag)
        if name and name[1] != "csrf_token":
            found[name[1]] = unescape(value[1]) if value else ""
    for name, options in re.findall(r'<select[^>]* name="(\w+)"[^>]*>(.*?)</select>', form, re.S):
        chosen = re.search(r'value="([^"]*)"[^>]* selected', options)
        found[name] = chosen[1] if chosen else ""
    return found


def test_the_form_of_a_score_set_notices_a_save_in_between(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """Nothing is written and the input stays; saving again replaces the other save (#1297)."""
    score_set = make_score_set(db_session, group, "Marsch", composer="Alt")
    path = f"scores/{score_set.id}/edit"
    first, second = opened(client, score_set), opened(client, score_set)
    assert post(client, path, **first | {"composer": "Neu"}).status_code == 303
    watch = Watch(db_session, group, SCORE_SET_KIND)

    mine = second | {"storage_location": "Schrank 3"}
    late = post(client, path, **mine)

    assert late.status_code == 409
    assert CONFLICT in late.text
    assert f'href="{WEB}/scores/{score_set.id}" target="_blank"' in late.text
    again = fields_of(late.text)
    assert again | {"version": ""} == mine | {"version": ""}
    assert watch.step() == (0, 0)
    assert (score_set.piece.composer, score_set.storage_location) == ("Neu", None)

    assert post(client, path, **again).status_code == 303
    assert watch.step() != (0, 0)
    assert (score_set.piece.composer, score_set.storage_location) == ("Alt", "Schrank 3")


@pytest.mark.parametrize("by_api", [False, True])
def test_the_form_notices_a_change_of_the_piece_alone(
    client: TestClient, db_session: Session, group: Group, by_api: bool
) -> None:
    """Another group with the same piece changed the composer, the row of this one is the same."""
    score_set = make_score_set(db_session, group, "Marsch", composer="Alt")
    other_group = make_group(db_session, "andere")
    add_member(db_session, other_group, db_session.scalars(select(User)).one(), Role.EDITOR)
    other = make_score_set(db_session, other_group, piece=score_set.piece)
    mine = opened(client, score_set) | {"storage_location": "Schrank 3"}
    if by_api:
        url = f"/api/v1/g/andere/scores/{other.id}"
        body = {"title": "Marsch", "composer": "Neu"} | seen(client, url, {})
        assert client.put(url, json=body).status_code == 200
    else:
        url = f"/g/andere/scores/{other.id}/edit"
        body = {"title": "Marsch", "composer": "Neu"}
        assert client.post(url, data=body, follow_redirects=False).status_code == 303

    late = post(client, f"scores/{score_set.id}/edit", **mine)

    assert late.status_code == 409 and CONFLICT in late.text
    db_session.expire_all()
    assert (score_set.piece.composer, score_set.storage_location) == ("Neu", None)


def test_files_and_comments_do_not_stop_the_form_of_a_score_set(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """Nor does the status they change through the lineup: no save of the form undoes them."""
    score_set = make_score_set(db_session, group, "Marsch")
    horn = instrument_named(db_session, "Horn")
    post(client, f"scores/{score_set.id}/lineup", instrument_id=str(horn.id))
    mine = opened(client, score_set) | {"storage_location": "Schrank 3"}
    assert "status" not in mine

    upload = {"file": ("horn.pdf", make_pdf(), "application/pdf")}
    chosen = {"instrument_id": str(horn.id)}
    client.post(f"{WEB}/scores/{score_set.id}/files", data=chosen, files=upload)
    post(client, f"scores/{score_set.id}/comments", body="Takt 12")
    db_session.expire_all()
    assert score_set.status == ScoreSetStatus.COMPLETE

    assert post(client, f"scores/{score_set.id}/edit", **mine).status_code == 303
    db_session.expire_all()
    assert score_set.storage_location == "Schrank 3"


def test_a_refused_form_of_a_score_set_counts_as_unsaved(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """Leaving it asks first, although nobody has typed on this page yet."""
    score_set = make_score_set(db_session, group, "Marsch")
    path = f"scores/{score_set.id}/edit"
    marked = "data-warn-unsaved data-unsaved"

    fresh = client.get(f"{WEB}/{path}")
    late = post(client, path, title="Marsch", version="alt")
    wrong = post(client, path, title="Marsch", tempo="schnell")
    new = post(client, "scores", title=" ")

    assert "data-warn-unsaved" in fresh.text and marked not in fresh.text
    assert (late.status_code, wrong.status_code, new.status_code) == (409, 400, 400)
    assert marked in late.text and marked in wrong.text and marked in new.text
    # The other save is no mistake in a field (#1264)
    assert CONFLICT in late.text and "data-nw-refusal" not in late.text
    assert refused_fields(late.text) == {}
    assert CONFLICT not in wrong.text and list(refused_fields(wrong.text)) == ["tempo"]


def test_a_removed_lineup_leaves_its_status_in_the_form(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """The form had no status to send, so it must not come back with one nobody chose."""
    score_set = make_score_set(db_session, group, "Marsch")
    horn = instrument_named(db_session, "Horn")
    post(client, f"scores/{score_set.id}/lineup", instrument_id=str(horn.id))
    mine = opened(client, score_set)
    post(client, f"scores/{score_set.id}/lineup/{horn.id}/delete")

    path = f"scores/{score_set.id}/edit"
    late = post(client, path, **mine)
    untitled = post(client, path, **mine | {"title": " "})

    assert (late.status_code, untitled.status_code) == (409, 400)
    assert fields_of(late.text)["status"] == "missing"
    assert fields_of(untitled.text)["status"] == "missing"


def test_a_mistake_in_the_form_does_not_hide_the_save_in_between(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """The version goes out again as it came; without one the form is saved unchecked."""
    score_set = make_score_set(db_session, group, "Marsch", composer="Alt")
    path = f"scores/{score_set.id}/edit"
    mine = opened(client, score_set)
    wrong = post(client, path, **mine | {"tempo": "schnell"})
    assert wrong.status_code == 400 and TEMPO in wrong.text
    assert fields_of(wrong.text)["version"] == mine["version"]
    assert post(client, path, **mine | {"composer": "Neu"}).status_code == 303

    untitled = post(client, path, **mine | {"title": " "})
    assert untitled.status_code == 400 and TITLE in untitled.text
    corrected = fields_of(untitled.text) | {"title": "Marsch"}
    assert post(client, path, **corrected).status_code == 409

    del mine["version"]
    assert post(client, path, **mine).status_code == 303
    db_session.expire_all()
    assert score_set.piece.composer == "Alt"


def test_an_existing_piece_needs_no_title(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """With a piece from the catalog its fields are not even read; an unknown one is 404."""
    piece = make_score_set(db_session, group, "Marsch").piece
    ignored = {"title": "", "composer": LONG}

    page = post(client, "scores", piece_id=str(piece.id), duration="lang", **ignored)
    answer = client.post(f"{API}/scores", json=ignored | {"piece_id": str(piece.id)})

    assert page.status_code == 303
    assert (answer.status_code, answer.json()["piece"]["title"]) == (201, "Marsch")
    assert post(client, "scores", piece_id=NOWHERE).status_code == 404
    assert client.post(f"{API}/scores", json={"piece_id": NOWHERE}).status_code == 404


def test_the_form_keeps_the_piece_that_was_chosen(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """A mistake in the fields of the score set does not lose the chosen piece."""
    piece = make_score_set(db_session, group, "Alpenmarsch").piece

    answer = post(client, "scores", piece_id=str(piece.id), purchase_cost="viel")

    assert answer.status_code == 400
    assert COST in answer.text and "Alpenmarsch" in answer.text


def test_a_saved_score_set_takes_the_same_numbers_from_pages_and_api(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """A save without a change leaves nothing."""
    list_values(db_session, group, shop="Notenladen")
    watch = Watch(db_session, group, SCORE_SET_KIND)
    form = {"title": "Marsch", "composer": "Muster", "duration": "3:30", "tempo": "96"}
    form |= {"archive_number": "A-1", "purchase_shop": "Notenladen", "purchase_cost": "12,50"}

    created = post(client, "scores", **form)
    assert created.status_code == 303
    assert watch.step() == (1, 1)
    path = created.headers["location"].removeprefix(f"{WEB}/")
    assert post(client, f"{path}/edit", **form).status_code == 303
    assert watch.step() == (0, 0)
    assert post(client, f"{path}/edit", **form | {"title": "Neu"}).status_code == 303
    assert watch.step() == (1, 1)
    # Title and archive number: the look at the shop list between them writes the title first
    assert post(client, f"{path}/edit", **form | {"archive_number": "A-2"}).status_code == 303
    assert watch.step() == (2, 2)

    purchase = {"purchase_shop": "Notenladen", "purchase_cost": "12.50"}
    body = {"title": "Walzer", "duration_seconds": 210, "tempo_bpm": 96, "purchase": purchase}
    answer = client.post(f"{API}/scores", json=body)
    assert answer.status_code == 201
    assert watch.step() == (1, 1)
    url = f"{API}/scores/{answer.json()['id']}"
    # Reading it for the first time creates its short link, which the apps get to know (#1339)
    assert client.get(url).status_code == 200
    assert watch.step() == (1, 0)

    def put(**changes: Any) -> tuple[int, int]:
        """Replaces the score set and counts.

        :param changes: Fields that differ.
        :return: New change numbers and events.
        """
        sent = client.put(url, json=body | changes | seen(client, url, {}))
        assert sent.status_code == 200, sent.text
        return watch.step()

    assert put() == (0, 0)
    assert put(title="Neu") == (1, 1)
    assert put(title="Neu", archive_number="A-3") == (1, 1)


def test_pages_and_api_store_the_same_tags(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """Without spaces around them, blanks and duplicates, in alphabetical order (#1312)."""
    sent = ["Polka", " Fest ", "", "Polka", "Fest", "Marsch"]
    clean = ["Fest", "Marsch", "Polka"]

    page = post(client, "scores", title="Seite", tags=",".join(sent))
    answer = client.post(f"{API}/scores", json={"title": "API", "tags": sent})

    assert page.status_code == 303
    assert answer.status_code == 201
    assert answer.json()["piece"]["tags"] == clean
    stored = db_session.execute(select(Piece.title, Piece.tags)).all()
    assert {title: tags for title, tags in stored} == {"Seite": clean, "API": clean}

    url = f"{API}/scores/{answer.json()['id']}"
    more = {"title": "API", "tags": ["Walzer", *sent, "Walzer"]}
    changed = client.put(url, json=more | seen(client, url, {}))
    assert changed.json()["piece"]["tags"] == [*clean, "Walzer"]


@pytest.mark.parametrize("by_api", [False, True])
def test_old_tags_stay_until_somebody_changes_them(
    client: TestClient, db_session: Session, group: Group, by_api: bool
) -> None:
    """Tags stored with duplicates or unsorted are no change of who saves something else (#1312)."""
    old = ["Polka", "Fest", "Polka"]
    score_set = make_score_set(db_session, group, "Marsch")
    score_set.piece.tags = old
    db_session.commit()
    url = f"{API}/scores/{score_set.id}"
    # The first read creates the short link and takes a number of its own (#1339)
    assert client.get(url).status_code == 200
    watch = Watch(db_session, group, SCORE_SET_KIND)

    def save(**changes: Any) -> tuple[int, int]:
        """Saves the score set as it was read, with some changes, and counts.

        :param changes: Fields that differ; ``tags`` as a list.
        :return: New change numbers and events.
        """
        if by_api:
            read = client.get(url).json()
            body = {"title": "Marsch", "tags": read["piece"]["tags"], "version": read["version"]}
            answer = client.put(url, json=body | changes)
            assert answer.status_code == 200, answer.text
        else:
            if "tags" in changes:
                changes["tags"] = ", ".join(changes["tags"])
            form = opened(client, score_set) | changes
            assert post(client, f"scores/{score_set.id}/edit", **form).status_code == 303
        return watch.step()

    assert save() == (0, 0)
    assert score_set.piece.tags == old

    assert save(composer="Muster") == (1, 1)
    assert score_set.piece.tags == old
    event = db_session.scalars(select(ObjectEvent).order_by(ObjectEvent.seq.desc())).first()
    assert event is not None
    assert list(event.data["changes"]) == ["composer"]

    assert save(tags=[*old, "Walzer"], composer="Muster") == (1, 1)
    assert score_set.piece.tags == ["Fest", "Polka", "Walzer"]


def test_duplicate_tags_can_be_removed(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """Sending the tags once each is a change, the stored duplicates go (#1312)."""
    score_set = make_score_set(db_session, group, "Marsch")
    score_set.piece.tags = ["Polka", "Polka"]
    db_session.commit()
    url = f"{API}/scores/{score_set.id}"

    body = {"title": "Marsch", "tags": ["Polka"]} | seen(client, url, {})

    assert client.put(url, json=body).json()["piece"]["tags"] == ["Polka"]


def test_a_reference_piece_keeps_its_tags(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """Its score set gets a copy with the tags as they were, the reference piece stays (#1312)."""
    old = ["Polka", "Fest", "Polka"]
    reference = Piece(account_id=None, title="Marsch", tags=old)
    db_session.add(reference)
    db_session.commit()
    score_set = make_score_set(db_session, group, piece=reference)

    form = opened(client, score_set) | {"storage_location": "Schrank 3"}
    assert post(client, f"scores/{score_set.id}/edit", **form).status_code == 303

    db_session.expire_all()
    assert (reference.tags, score_set.piece.tags) == (old, old)
    assert score_set.piece.id != reference.id


def test_the_status_follows_the_lineup_after_every_change(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """With a lineup neither form nor API set the status, and every changed file counts."""
    score_set = make_score_set(db_session, group, "Marsch")
    horn, trumpet = (instrument_named(db_session, name) for name in ("Horn", "Trompete"))
    url = f"{API}/scores/{score_set.id}"
    body = {"version": seen(client, url, {})["version"]}
    lines = [{"instrument_id": str(horn.id), "parts": []}]
    assert client.put(f"{url}/lineup", json=body | {"lines": lines}).status_code == 200

    def status() -> ScoreSetStatus:
        """Reads the status anew.

        :return: The status of the score set.
        """
        db_session.expire_all()
        return score_set.status

    assert status() == ScoreSetStatus.MISSING
    post(client, f"scores/{score_set.id}/edit", title="Marsch", status="complete")
    client.put(url, json={"title": "Marsch", "status": "complete"} | seen(client, url, {}))
    assert status() == ScoreSetStatus.MISSING

    for on_page in (True, False):
        upload = {"file": ("horn.pdf", make_pdf(), "application/pdf")}
        chosen = {"instrument_id": str(horn.id)}
        base = f"{WEB if on_page else API}/scores/{score_set.id}/files"
        assert client.post(base, data=chosen, files=upload).status_code in (200, 201)
        assert status() == ScoreSetStatus.COMPLETE
        one = f"{base}/{score_set.files[0].id}"
        for instrument, wanted in (
            (trumpet, ScoreSetStatus.MISSING),
            (horn, ScoreSetStatus.COMPLETE),
        ):
            chosen = {"instrument_id": str(instrument.id)}
            answer = (
                client.post(f"{one}/edit", data=chosen)
                if on_page
                else client.patch(one, json=chosen)
            )
            assert answer.status_code == 200
            assert status() == wanted
        gone = client.post(f"{one}/delete") if on_page else client.delete(one)
        assert gone.status_code in (200, 204)
        assert status() == ScoreSetStatus.MISSING


def test_an_empty_comment_is_refused_by_the_api_and_dropped_by_the_page(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """The page says nothing about it, the API names the field."""
    score_set = make_score_set(db_session, group)

    page = post(client, f"scores/{score_set.id}/comments", body="  ")
    answer = client.post(f"{API}/scores/{score_set.id}/comments", json={"body": "  "})

    assert page.status_code == 303
    assert "Kommentar gespeichert." not in client.get(page.headers["location"]).text
    assert refused(answer) == (422, "invalid", "Der Kommentar ist leer.", ["body"])
    assert db_session.scalar(select(func.count()).select_from(ScoreSetComment)) == 0

    page = post(client, f"scores/{score_set.id}/comments", body=" Horn fehlt ")
    assert "Kommentar gespeichert." in client.get(page.headers["location"]).text
    assert db_session.scalars(select(ScoreSetComment.body)).all() == ["Horn fehlt"]


# --- setlists --------------------------------------------------------------------------------


def test_type_and_template_of_a_new_setlist_are_checked_in_the_known_order(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """The page looks at the type first, the API at the template."""
    template = save_as_template(db_session, make_setlist(db_session, group), "Konzert")
    db_session.commit()
    watch = Watch(db_session, group, SETLIST_KIND)
    both = {"name": "Neu", "kind": "event", "type_id": NOWHERE, "template_id": NOWHERE}
    folder = {"name": "Neu", "kind": "repertoire", "template_id": str(template.id)}
    old_day = {"name": "Neu", "kind": "event", "event_date": "0001-01-01"}

    page = post(client, "setlists", **both)
    assert page.status_code == 422 and NO_TYPE in page.text and NO_TEMPLATE not in page.text
    answer = client.post(f"{API}/setlists", json=both)
    assert refused(answer) == (422, "invalid", NO_TEMPLATE, ["template_id"])
    answer = client.post(f"{API}/setlists", json=both | {"template_id": str(template.id)})
    assert refused(answer) == (422, "invalid", NO_TYPE, ["type_id"])

    del both["type_id"]
    page = post(client, "setlists", **both)
    assert page.status_code == 422 and NO_TEMPLATE in page.text
    message = "Eine Vorlage für Mappen passt nicht zu einer Setlist und umgekehrt."
    page = post(client, "setlists", **folder)
    assert page.status_code == 422 and message in page.text
    answer = client.post(f"{API}/setlists", json=folder)
    assert refused(answer) == (422, "invalid", message, ["template_id"])
    assert post(client, "setlists", **old_day).status_code == 422
    assert refused(client.post(f"{API}/setlists", json=old_day))[3] == ["event_date"]
    assert watch.step() == (0, 0)


@pytest.mark.parametrize(
    "wrong", [{"type_id": NOWHERE}, {"template_id": NOWHERE}, {"event_date": "0001-01-01"}]
)
def test_a_refused_new_setlist_still_shows_who_is_signed_in(
    app: FastAPI, client: TestClient, db_session: Session, wrong: dict[str, str]
) -> None:
    """The error page keeps the menu of the member, although the session of the request is over.

    A rollback in the route would expire the member, and the page is rendered after the session
    has let go of them.
    """

    def detach() -> Iterator[Session]:
        """Yields the test session and lets go of every object once the route is done."""
        try:
            yield db_session
        finally:
            db_session.expunge_all()

    app.dependency_overrides[get_db] = detach
    page = post(client, "setlists", name="Neu", kind="event", **wrong)
    assert page.status_code == 422
    assert "Edda Notenwart" in page.text


@pytest.mark.parametrize(
    ("entries", "message", "field"),
    [
        (
            [{"kind": "heading", "text": LONG}, {"kind": "heading", "text": " "}],
            "Eine Überschrift braucht einen Text.",
            "entries.1.text",
        ),
        (
            [{"kind": "piece", "score_set_id": NOWHERE}, {"kind": "piece"}],
            "Ein Stück braucht einen Notensatz.",
            "entries.1.score_set_id",
        ),
        (
            [{"kind": "piece", "score_set_id": NOWHERE}, {"kind": "heading", "text": LONG}],
            None,
            "entries.1.text",
        ),
        (
            [{"kind": "heading", "text": "Teil 1"}, {"kind": "piece", "score_set_id": NOWHERE}],
            "Ein Stück ist nicht mehr vorhanden.",
            "entries.1.score_set_id",
        ),
    ],
)
def test_the_api_names_the_first_wrong_entry_and_keeps_nothing(
    client: TestClient,
    db_session: Session,
    group: Group,
    entries: list[dict[str, str]],
    message: str | None,
    field: str,
) -> None:
    """Neither a new setlist nor a part of a change stays behind, with recordings neither."""
    setlist = make_setlist(db_session, group, "Alt")
    add_heading_entry(db_session, setlist, "Anfang")
    url = f"{API}/setlists/{setlist.id}"
    body = {"name": "Neu", "kind": "event", "entries": entries}
    body |= {"recordings": [{"url": "https://example.org/a"}]}
    known = seen(client, url, {})
    watch = Watch(db_session, group, SETLIST_KIND)

    for answer in (client.post(f"{API}/setlists", json=body), client.put(url, json=body | known)):
        status, code, told, fields = refused(answer)
        assert (status, code, fields) == (422, "invalid", [field])
        assert message is None or told == message

    assert watch.step() == (0, 0)
    assert db_session.scalars(select(Setlist.name)).all() == ["Alt"]
    assert [entry.text for entry in setlist.entries] == ["Anfang"]
    assert not setlist.recordings


def test_an_outdated_version_of_a_setlist_counts_before_or_after_the_type(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """The API compares the version first, the page reads its form first."""
    setlist = make_setlist(db_session, group)
    wrong = {"name": "Neu", "kind": "event", "type_id": NOWHERE, "version": "alt"}

    answer = client.put(f"{API}/setlists/{setlist.id}", json=wrong)
    page = post(client, f"setlists/{setlist.id}/edit", **wrong)

    changed = "Die Setlist hat sich inzwischen geändert."
    assert refused(answer)[:2] == (409, "version_conflict") and changed in refused(answer)[2]
    assert page.status_code == 400 and NO_TYPE in page.text
    del wrong["type_id"]
    page = post(client, f"setlists/{setlist.id}/edit", **wrong)
    assert page.status_code == 400 and changed in page.text
    page = post(client, f"setlists/{setlist.id}/edit", **wrong, entries="1")
    assert page.status_code == 409 and "Jemand hat inzwischen gespeichert." in page.text


def test_a_played_setlist_takes_its_recordings_only(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """The recordings are checked first; the rest has to equal what is stored."""
    setlist = make_setlist(db_session, group, "Konzert", location="Halle")
    add_heading_entry(db_session, setlist, "Teil 1")
    url = f"{API}/setlists/{setlist.id}"
    assert client.post(f"{url}/played").status_code == 200
    watch = Watch(db_session, group, SETLIST_KIND)
    same = {"name": "Konzert", "kind": "event", "location": "Halle"}
    heard = [{"url": "https://example.org/a"}]

    def put(**changes: Any) -> Response:
        """Replaces the setlist as it is by now.

        :param changes: Fields that differ.
        :return: The answer.
        """
        return client.put(url, json=same | changes | seen(client, url, {}))

    for changes in ({"name": "Neu"}, {"location": None}, {"entries": []}, {"kind": "repertoire"}):
        answer = put(recordings=heard, **changes)
        if changes.get("kind"):
            assert answer.status_code == 409
        assert refused(answer) == (409, "closed", PLAYED, [])
    assert watch.step() == (0, 0)
    # The history does not list recordings
    assert put(recordings=heard).status_code == 200
    assert watch.step() == (1, 0)
    assert setlist.recordings == [{"label": None, "url": "https://example.org/a"}]
    page = post(client, f"setlists/{setlist.id}/edit", name="Neu")
    assert page.status_code == 409 and PLAYED in page.text
    page = post(client, f"setlists/{setlist.id}/played")
    assert page.status_code == 409 and PLAYED in page.text


def test_a_folder_is_not_played(client: TestClient, db_session: Session, group: Group) -> None:
    """Pages and API give the same reason."""
    folder = Setlist(group_id=group.id, name="Mappe", kind=SetlistKind.REPERTOIRE)
    db_session.add(folder)
    db_session.commit()
    message = "Eine Mappe wird nicht gespielt, nur eine Setlist."

    page = post(client, f"setlists/{folder.id}/played")
    answer = client.post(f"{API}/setlists/{folder.id}/played")

    assert page.status_code == 409 and message in page.text
    assert refused(answer)[0] == 409 and refused(answer)[2:] == (message, [])


def test_a_saved_setlist_takes_the_same_numbers_from_pages_and_api(
    client: TestClient, db_session: Session, group: Group
) -> None:
    """One event per save, whatever it carries; every entry counts for the sync as well."""
    score_set = make_score_set(db_session, group, "Marsch")
    source = make_setlist(db_session, group, "Quelle")
    add_heading_entry(db_session, source, "Teil 1")
    add_piece_entry(db_session, source, score_set)
    template = save_as_template(db_session, source, "Vorlage")
    db_session.commit()
    watch = Watch(db_session, group, SETLIST_KIND)

    # Pages
    assert post(client, "setlists", name="Leer").status_code == 303
    assert watch.step() == (1, 1)
    created = post(client, "setlists", name="Voll", template_id=str(template.id))
    assert created.status_code == 303
    assert watch.step() == (3, 1)
    path = created.headers["location"].removeprefix(f"{WEB}/")
    form = {"name": "Voll", "entries": "1", "entry_kind": ["heading", "piece"]}
    form |= {"entry_value": ["Teil 1", str(score_set.id)]}
    assert post(client, path, **form | {"name": "Neu"}).status_code == 303
    assert watch.step() == (5, 1)
    form["entry_value"] = ["Teil 2", str(score_set.id)]
    assert post(client, path, **form).status_code == 303
    assert watch.step() == (5, 1)
    assert post(client, path.replace("/edit", "/delete")).status_code == 303
    assert watch.step() == (3, 1)

    # API
    lines = [{"kind": "heading", "text": "Teil 1"}]
    lines += [{"kind": "piece", "score_set_id": str(score_set.id)}]
    body = {"name": "Mit Einträgen", "kind": "event"}
    empty = client.post(f"{API}/setlists", json=body)
    assert (empty.status_code, watch.step()) == (201, (1, 1))
    full = client.post(f"{API}/setlists", json=body | {"entries": lines})
    assert (full.status_code, watch.step()) == (201, (3, 1))
    copied = client.post(f"{API}/setlists", json=body | {"template_id": str(template.id)})
    assert (copied.status_code, watch.step()) == (201, (3, 1))
    assert [row["kind"] for row in copied.json()["rows"]] == ["heading", "piece"]
    url = f"{API}/setlists/{full.json()['id']}"
    heard = [{"url": "https://example.org/a"}]
    changed = body | {"name": "Neu", "entries": lines[1:], "recordings": heard}
    answer = client.put(url, json=changed | seen(client, url, {}))
    assert (answer.status_code, watch.step()) == (200, (4, 1))
    assert (client.delete(url).status_code, watch.step()) == (204, (2, 1))
