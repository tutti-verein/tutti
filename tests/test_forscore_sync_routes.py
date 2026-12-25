# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the web pages and the API of the comparison with forScore (#391).

The service itself is tested in ``test_forscore_sync.py``; here the routes below
``/g/{slug}/admin/forscore`` and ``/api/v1/g/{slug}/forscore-sync`` are checked: rights,
upload, review page, confirming, and the refusals of broken input. The files are built with
``tutti.seed.samples`` (invented pieces and groups), never real exports.
"""

import random
import re
import string
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_forscore_sync import BRASS, LIMIT, STADT, backup, score_set_of
from tests.test_links import own_app
from tutti.config import Settings
from tutti.models import AccountState, Group, Role, Setlist, SetlistStatus, User
from tutti.modules.noten.forscore_sync.routes import FORM_FIELDS, choice_keys, needs_choice
from tutti.modules.noten.forscore_sync.service import (
    Candidate,
    FieldChange,
    Report,
    Selection,
    Work,
    analyze,
)
from tutti.modules.noten.forscore_sync.source import SOURCE_BROKEN, Source, read_source
from tutti.seed.samples import forscore_backup, part_pdf

BASE = "/g/beispiel/admin/forscore"
API = "/api/v1/g/beispiel/forscore-sync"


@pytest.fixture
def group(db_session: Session) -> Group:
    """A group named like the library with the march (empty fields) and the waltz in stock.

    :param db_session: Database session.
    :return: The group ``beispiel``.
    """
    group = make_group(db_session, "beispiel", name=STADT)
    make_score_set(db_session, group, "Beispielmarsch", composer="Anna Muster")
    make_score_set(db_session, group, "Abendwalzer", genre="Konzertwalzer")
    return group


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """A Notenwart (has ``noten.schreiben``) of the group.

    :param db_session: Database session.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """A plain member without ``noten.schreiben``.

    :param db_session: Database session.
    :param group: The group.
    :return: The user.
    """
    user = make_user(db_session, "Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def outsider(db_session: Session) -> User:
    """A user without any membership.

    :param db_session: Database session.
    :return: The user.
    """
    return make_user(db_session, "Fremd")


def packed() -> str:
    """Builds the hidden ``source`` field of the review page for the backup.

    :return: The compressed source.
    """
    return read_source("forscore.4sb", backup(), LIMIT).encode()


def keys(db: Session, group: Group) -> dict[str, str]:
    """Looks up the work keys of the backup's works.

    :param db: Database session.
    :param group: The group.
    :return: Work key by title.
    """
    source = Source.decode(packed())
    report = analyze(db, group, source, Selection(STADT, ()))
    return {work.title: work.key for work in report.works}


def upload(client: TestClient, data: bytes, name: str = "forscore.4sb"):
    """Posts a file to the upload page.

    :param client: Logged-in client.
    :param data: File content.
    :param name: File name.
    :return: The response.
    """
    return client.post(BASE, files={"file": (name, data, "application/octet-stream")})


def headers_of(app: FastAPI, settings: Settings, user: User) -> dict[str, str]:
    """Connects the app to a fake IdP and returns the token header of a user.

    :param app: App under test.
    :param settings: Settings of the app.
    :param user: The user.
    :return: Authorization header.
    """
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    return bearer(idp.token(sub=user.oidc_subject, email=user.email))


def read_api(client: TestClient, headers: dict[str, str]) -> dict:
    """Reads the backup through the API.

    :param client: Test client.
    :param headers: Authorization header of a Notenwart.
    :return: The JSON answer of ``…/read``.
    """
    response = client.post(
        f"{API}/read",
        files={"file": ("forscore.4sb", backup(), "application/octet-stream")},
        headers=headers,
    )
    assert response.status_code == 200
    return response.json()


def sync_body(read: dict, **changes: object) -> dict:
    """Builds the request body of the comparison from the answer of ``…/read``.

    :param read: Answer of ``…/read``.
    :param changes: Fields to set or replace.
    :return: The body.
    """
    body = {"source": read["source"], "library": STADT, "setlists": [0]}
    body.update(changes)
    return body


# --- rights ----------------------------------------------------------------------------------


def test_upload_page_is_open_for_the_notenwart(
    client: TestClient, settings: Settings, editor: User
) -> None:
    """The upload page answers 200 for a user with ``noten.schreiben``."""
    log_in(client, editor, settings)

    assert client.get(BASE).status_code == 200


def test_upload_page_is_404_for_outsiders_and_403_for_members(
    client: TestClient, settings: Settings, member: User, outsider: User
) -> None:
    """A non-member gets 404, a member without ``noten.schreiben`` gets 403, also on upload."""
    log_in(client, outsider, settings)
    assert client.get(BASE).status_code == 404
    assert upload(client, backup()).status_code == 404

    log_in(client, member, settings)
    assert client.get(BASE).status_code == 403
    assert upload(client, backup()).status_code == 403


def test_api_read_is_404_for_outsiders_and_403_for_members(
    client: TestClient, app: FastAPI, settings: Settings, member: User, outsider: User
) -> None:
    """``…/read`` refuses a non-member with 404 and a member without the right with 403."""
    files = {"file": ("forscore.4sb", backup(), "application/octet-stream")}

    headers = headers_of(app, settings, outsider)
    assert client.post(f"{API}/read", files=files, headers=headers).status_code == 404

    headers = headers_of(app, settings, member)
    assert client.post(f"{API}/read", files=files, headers=headers).status_code == 403


def test_api_sync_is_404_for_outsiders_and_403_for_members(
    client: TestClient, app: FastAPI, settings: Settings, member: User, outsider: User
) -> None:
    """The comparison refuses a non-member with 404 and a member without the right with 403."""
    body = {"source": {"kind": "backup", "files": [], "setlists": []}}

    headers = headers_of(app, settings, outsider)
    assert client.post(API, json=body, headers=headers).status_code == 404

    headers = headers_of(app, settings, member)
    assert client.post(API, json=body, headers=headers).status_code == 403


# --- upload and review -----------------------------------------------------------------------


def test_upload_of_a_backup_shows_the_review_page(
    client: TestClient, settings: Settings, editor: User
) -> None:
    """A backup shows the work, the libraries and a setlist checkbox."""
    log_in(client, editor, settings)

    response = upload(client, backup())

    assert response.status_code == 200
    assert "Beispielmarsch" in response.text
    assert STADT in response.text and BRASS in response.text
    assert 'name="library"' in response.text
    assert 'name="setlist"' in response.text and "Frühjahrskonzert" in response.text


def test_upload_of_a_pdf_is_refused(client: TestClient, settings: Settings, editor: User) -> None:
    """A PDF is no forScore file: 400 with a message on the upload page."""
    log_in(client, editor, settings)

    response = upload(client, part_pdf("Horn", "Marsch", pages=1), "marsch.pdf")

    assert response.status_code == 400
    assert "keine forScore-Datei" in response.text


# --- confirming ------------------------------------------------------------------------------


def test_confirm_writes_values_and_creates_the_draft_setlist(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Confirming fills the piece, creates the planned setlist and redirects to the setlists."""
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/confirm",
        data={"source": packed(), "library": STADT, "setlist": "0"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/g/beispiel/setlists"
    assert score_set_of(db_session, group, "Beispielmarsch").piece.tempo_bpm == 116
    (setlist,) = db_session.scalars(select(Setlist).where(Setlist.group_id == group.id)).all()
    assert setlist.name == "Frühjahrskonzert" and setlist.status == SetlistStatus.PLANNED


def test_confirm_without_effect_creates_nothing(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    """With no setlist and nothing to fill the page stays with 400 and a hint."""
    empty = make_group(db_session, "beispiel-leer", name="Leer")
    add_member(db_session, empty, editor, Role.EDITOR)
    log_in(client, editor, settings)

    response = client.post(
        "/g/beispiel-leer/admin/forscore/confirm", data={"source": packed(), "library": STADT}
    )

    assert response.status_code == 400
    assert "nichts zu übernehmen" in response.text
    assert db_session.scalars(select(Setlist).where(Setlist.group_id == empty.id)).first() is None


def test_take_replaces_the_differing_value_only_when_chosen(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """``take_<key>=genre`` takes forScore's genre, without it the Tutti value stays."""
    log_in(client, editor, settings)
    works = {
        w.title: w
        for w in analyze(db_session, group, Source.decode(packed()), Selection(STADT, ())).works
    }
    key = works["Abendwalzer"].key
    form = {
        "source": packed(),
        "library": STADT,
        "setlist": "0",
        f"match_{key}": str(works["Abendwalzer"].score_set_id),
    }

    client.post(f"{BASE}/confirm", data=form)
    assert score_set_of(db_session, group, "Abendwalzer").piece.genre == "Konzertwalzer"

    client.post(f"{BASE}/confirm", data={**form, f"take_{key}": "genre"})
    assert score_set_of(db_session, group, "Abendwalzer").piece.genre == "Walzer"


def hidden(page: str, name: str) -> str:
    """Reads a hidden field of the review page.

    :param page: The page.
    :param name: Name of the field.
    :return: Its value.
    """
    return page.split(f'name="{name}" value="')[1].split('"')[0]


def test_a_value_changed_after_the_review_stays_and_is_named(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """Even with forScore's value for all; the rest is written, the message names the piece."""
    log_in(client, editor, settings)
    page = upload(client, backup()).text
    form = {
        "source": hidden(page, "source"),
        "seen": hidden(page, "seen"),
        "library": STADT,
        "prefer_forscore": "1",
    }
    waltz = score_set_of(db_session, group, "Abendwalzer").piece
    waltz.genre = "Langsamer Walzer"
    db_session.commit()

    done = client.post(f"{BASE}/confirm", data=form).text

    db_session.expire_all()
    assert waltz.genre == "Langsamer Walzer"
    assert score_set_of(db_session, group, "Beispielmarsch").piece.tempo_bpm == 116
    assert "nw-toast-warning" in done
    assert "Abendwalzer (Genre)" in done

    # Nothing else is left to write: the page comes back with the value of now and its own state
    late = client.post(f"{BASE}/confirm", data=form)
    assert late.status_code == 400
    assert "Abendwalzer (Genre)" in late.text and "Langsamer Walzer" in late.text
    form["seen"] = hidden(late.text, "seen")
    client.post(f"{BASE}/confirm", data=form)
    db_session.expire_all()
    assert waltz.genre == "Walzer"


@pytest.mark.parametrize("seen", ["kaputt", "eJyrBQAAeQB6"])
def test_a_broken_state_returns_to_the_upload_page(
    client: TestClient, settings: Settings, editor: User, seen: str
) -> None:
    """Like a broken source; it never counts as no state."""
    log_in(client, editor, settings)
    answer = client.post(f"{BASE}/confirm", data={"source": packed(), "seen": seen})
    assert answer.status_code == 400 and SOURCE_BROKEN in answer.text


def test_broken_source_returns_to_the_upload_page(
    client: TestClient, settings: Settings, editor: User
) -> None:
    """A tampered hidden ``source`` leads back to the upload page with 400 and a message."""
    log_in(client, editor, settings)

    response = client.post(f"{BASE}/check", data={"source": "kaputt"})

    assert response.status_code == 400
    assert 'name="file"' in response.text
    assert SOURCE_BROKEN in response.text


def test_match_with_a_score_set_of_another_group_is_refused(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """``match_<key>`` naming a foreign score set gives 400 and changes nothing."""
    other = make_group(db_session, "fremd", name="Fremdgruppe")
    foreign = make_score_set(db_session, other, "Beispielmarsch")
    key = keys(db_session, group)["Beispielmarsch"]
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/confirm",
        data={"source": packed(), "library": STADT, f"match_{key}": str(foreign.id)},
    )

    assert response.status_code == 400
    assert score_set_of(db_session, group, "Beispielmarsch").piece.tempo_bpm is None
    assert foreign.piece.tempo_bpm is None


# --- API -------------------------------------------------------------------------------------


def test_api_read_answers_source_libraries_and_library(
    client: TestClient, app: FastAPI, settings: Settings, editor: User
) -> None:
    """``…/read`` gives the source, the libraries with their size and the library of the group."""
    read = read_api(client, headers_of(app, settings, editor))

    assert read["source"]["kind"] == "backup"
    sizes = {lib["name"]: lib["files"] for lib in read["libraries"]}
    assert sizes == {STADT: 3, BRASS: 1}
    assert read["library"] == STADT
    assert read["setlists"] == []


def test_api_dry_run_changes_nothing_and_real_run_writes(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """The default dry run only reports; ``dry_run=false`` writes values and the setlist."""
    headers = headers_of(app, settings, editor)
    read = read_api(client, headers)

    dry = client.post(API, json=sync_body(read), headers=headers)

    assert dry.status_code == 200
    assert dry.json()["pieces_changed"] == 0 and dry.json()["created_setlist_ids"] == []
    assert dry.json()["fields"] > 0
    assert score_set_of(db_session, group, "Beispielmarsch").piece.tempo_bpm is None
    assert db_session.scalars(select(Setlist).where(Setlist.group_id == group.id)).first() is None

    real = client.post(API, json=sync_body(read, dry_run=False), headers=headers)

    assert real.status_code == 200
    filled = [w for w in dry.json()["works"] if any(c["action"] != "keep" for c in w["changes"])]
    assert real.json()["pieces_changed"] == len(filled) > 0
    assert real.json()["fields"] == dry.json()["fields"]
    assert len(real.json()["created_setlist_ids"]) == 1
    assert score_set_of(db_session, group, "Beispielmarsch").piece.tempo_bpm == 116
    assert db_session.get(Setlist, uuid.UUID(real.json()["created_setlist_ids"][0])) is not None


def test_api_keeps_values_changed_since_the_dry_run(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """With ``seen`` of the dry run a change in between stays and is marked, without it not."""
    headers = headers_of(app, settings, editor)
    body = sync_body(read_api(client, headers), setlists=[], prefer_forscore=True)
    dry = client.post(API, json=body, headers=headers).json()
    piece = score_set_of(db_session, group, "Abendwalzer").piece
    piece.genre = "Langsamer Walzer"
    db_session.commit()

    body |= {"dry_run": False}
    real = client.post(API, json=body | {"seen": dry["seen"]}, headers=headers)

    assert real.status_code == 200, real.text
    marked = [
        (work["title"], change["field"], change["action"])
        for work in real.json()["works"]
        for change in work["changes"]
        if change["changed"]
    ]
    assert marked == [("Abendwalzer", "genre", "keep")]
    db_session.expire_all()
    assert piece.genre == "Langsamer Walzer"
    client.post(API, json=body, headers=headers)
    db_session.expire_all()
    assert piece.genre == "Walzer"


def test_api_refuses_unknown_library_and_foreign_setlist(
    client: TestClient, app: FastAPI, settings: Settings, editor: User
) -> None:
    """An unknown library and a setlist of another library are 400."""
    headers = headers_of(app, settings, editor)
    read = read_api(client, headers)

    unknown = client.post(API, json=sync_body(read, library="Gibt es nicht"), headers=headers)
    foreign = client.post(API, json=sync_body(read, setlists=[1]), headers=headers)

    assert unknown.status_code == 422
    assert foreign.status_code == 422


def test_api_refuses_a_score_set_of_another_group(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """A decision naming a score set of another group is 400."""
    other = make_group(db_session, "fremd", name="Fremdgruppe")
    foreign = make_score_set(db_session, other, "Beispielmarsch")
    headers = headers_of(app, settings, editor)
    read = read_api(client, headers)
    key = keys(db_session, group)["Beispielmarsch"]

    response = client.post(
        API,
        json=sync_body(read, decisions={key: {"score_set_id": str(foreign.id)}}),
        headers=headers,
    )

    assert response.status_code == 422


def test_api_decision_with_null_drops_a_sure_match(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """``score_set_id: null`` states "none of them": the work is no longer matched."""
    headers = headers_of(app, settings, editor)
    read = read_api(client, headers)
    key = keys(db_session, group)["Beispielmarsch"]

    response = client.post(
        API, json=sync_body(read, decisions={key: {"score_set_id": None}}), headers=headers
    )

    assert response.status_code == 200
    work = next(w for w in response.json()["works"] if w["key"] == key)
    assert work["status"] == "uncertain" and work["score_set_id"] is None
    assert work["candidates"]


# --- read-only accounts ----------------------------------------------------------------------


def test_read_only_account_refuses_confirming(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """In a read-only account confirming is 403 and writes nothing."""
    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/confirm", data={"source": packed(), "library": STADT, "setlist": "0"}
    )

    assert response.status_code == 403
    assert score_set_of(db_session, group, "Beispielmarsch").piece.tempo_bpm is None
    assert db_session.scalars(select(Setlist).where(Setlist.group_id == group.id)).first() is None


def test_read_only_account_refuses_the_api_run(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """In a read-only account ``dry_run=false`` is 403 and writes nothing."""
    headers = headers_of(app, settings, editor)
    read = read_api(client, headers)
    group.account.state = AccountState.READ_ONLY
    db_session.commit()

    response = client.post(API, json=sync_body(read, dry_run=False), headers=headers)

    assert response.status_code == 403
    assert score_set_of(db_session, group, "Beispielmarsch").piece.tempo_bpm is None
    assert db_session.scalars(select(Setlist).where(Setlist.group_id == group.id)).first() is None


# --- choice of works on the review form ---------------------------------------------------------


def make_work(key: str, status: str, conflicts: int = 0, same_as: str | None = None) -> Work:
    """Builds a work of a hand-made report.

    :param key: Work key.
    :param status: ``uncertain`` (candidates, no score set) or ``matched``.
    :param conflicts: Number of differing fields it has.
    :param same_as: Title of the work carrying its changes, if any.
    :return: The work.
    """
    work = Work(key=key, title=f"Titel {key}", composer=None, same_as=same_as)
    if status == "uncertain":
        work.candidates = [Candidate(uuid.uuid4(), "Beispielmarsch", None, None, 80)]
    else:
        work.score_set_id = uuid.uuid4()
        work.changes = [
            FieldChange(f"f{n}", "Feld", "alt", "neu", "neu", "keep") for n in range(conflicts)
        ]
    return work


def test_choice_keys_never_exceed_the_form_budget_and_put_unsure_first() -> None:
    """The cost (1 plus conflicts per work, setlist boxes first) stays within ``FORM_FIELDS``."""
    unsure = [make_work(f"u{n}", "uncertain") for n in range(100)]
    changed = [make_work(f"c{n}", "matched", conflicts=3) for n in range(500)]
    # Changed works are listed before the unsure ones on purpose: the order must come from the rule
    report = Report(Selection(), changed + unsure, [])
    costs = {w.key: 1 + len(w.conflicts) for w in report.works}

    for setlists in (0, 40, 500):
        chosen = choice_keys(report, setlists)

        budget = FORM_FIELDS - setlists
        assert sum(costs[key] for key in chosen) <= budget
        assert {w.key for w in unsure} <= chosen
        # A prefix of the changed works, and the next one would not fit
        taken = [w.key for w in changed if w.key in chosen]
        assert taken == [w.key for w in changed[: len(taken)]]
        if len(taken) < len(changed):
            assert sum(costs[k] for k in chosen) + 4 > budget


def test_choice_keys_is_empty_when_the_setlist_boxes_use_the_budget() -> None:
    """With as many setlist boxes as ``FORM_FIELDS`` no work gets a choice."""
    report = Report(Selection(), [make_work("u", "uncertain")], [])

    assert choice_keys(report, FORM_FIELDS) == set()


def test_choice_keys_skips_works_without_anything_to_decide() -> None:
    """A matched work with no changes and no ``same_as`` gets no choice."""
    quiet = make_work("q", "matched")
    other = make_work("o", "matched", same_as="Titel x")
    report = Report(Selection(), [quiet, other], [])

    assert choice_keys(report, 0) == {"o"}


def big_backup(count: int) -> tuple[bytes, list[str]]:
    """Builds a backup of invented titles, each differing from its score set in three fields.

    :param count: Number of titles.
    :return: The ``.4sb`` bytes and the titles.
    """
    rng = random.Random(391)
    titles = ["".join(rng.choices(string.ascii_lowercase, k=12)).capitalize() for _ in range(count)]
    files = {
        f"{n}.pdf": {
            "title": title,
            "libraries": STADT,
            "genre": "Walzer",
            "bpm": 120,
            "signature": "3/4",
        }
        for n, title in enumerate(titles)
    }
    return forscore_backup(files, {}), titles


def test_review_with_many_differences_stays_a_page_below_the_field_limit(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    """300 works with 3 differences and ``prefer_forscore=1``: 200 and fewer than 1000 fields."""
    data, titles = big_backup(300)
    big = make_group(db_session, "gross", name=STADT)
    add_member(db_session, big, editor, Role.EDITOR)
    for title in titles:
        score_set = make_score_set(db_session, big, title, genre="Konzert")
        score_set.piece.tempo_bpm = 100
        score_set.piece.time_signature = "4/4"
    db_session.commit()
    read = read_source("gross.4sb", data, LIMIT)
    report = analyze(db_session, big, read, Selection(STADT, ()), prefer_forscore=True)
    # The test only means something when not every work fits into the form
    assert len(needs_choice(report)) > len(choice_keys(report, 0))
    log_in(client, editor, settings)

    response = client.post(
        "/g/gross/admin/forscore/check",
        data={"source": read.encode(), "library": STADT, "prefer_forscore": "1"},
    )

    assert response.status_code == 200
    fields = re.findall(r"<(?:input|select)\b[^>]*\bname=", response.text)
    assert 0 < len(fields) < 1000


# --- setlist values ----------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["²", "5" * 5000, "", "-1", "٣"])
def test_odd_setlist_values_are_ignored_on_check_and_confirm(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    value: str,
) -> None:
    """A superscript digit, 5000 digits and the like give no 500; the value is ignored."""
    log_in(client, editor, settings)
    form = {"source": packed(), "library": STADT, "setlist": value}

    checked = client.post(f"{BASE}/check", data=form)
    confirmed = client.post(f"{BASE}/confirm", data=form, follow_redirects=False)

    assert checked.status_code == 200
    # No setlist chosen: the values are written, but no setlist is created
    assert confirmed.status_code == 303
    assert confirmed.headers["location"] == "/g/beispiel/scores"
    assert db_session.scalars(select(Setlist).where(Setlist.group_id == group.id)).first() is None


# --- rate limit --------------------------------------------------------------------------------


def test_check_and_confirm_count_against_the_upload_limit(
    settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """With ``upload=2/60`` an upload and a check pass, the confirm is 429 and writes nothing."""
    idp = FakeIdp()
    application = own_app(
        settings, db_session, idp, rate_limits_enabled=True, rate_limits="upload=2/60"
    )

    with TestClient(application) as limited:
        log_in(limited, editor, settings)
        first = upload(limited, backup())
        second = limited.post(f"{BASE}/check", data={"source": packed(), "library": STADT})
        refused = limited.post(
            f"{BASE}/confirm", data={"source": packed(), "library": STADT, "setlist": "0"}
        )

    assert [first.status_code, second.status_code, refused.status_code] == [200, 200, 429]
    assert score_set_of(db_session, group, "Beispielmarsch").piece.tempo_bpm is None
    assert db_session.scalars(select(Setlist).where(Setlist.group_id == group.id)).first() is None
