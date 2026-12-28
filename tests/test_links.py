# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the short links of QR codes (#213, #214, #218): codes, `/l/{code}`, QR images, API,
the rate limit, the server description and the account move.

The links live in the core (``tutti.links``), the kind ``noten.score_set`` comes from the
module "Noten". Opening a link counts in the statistics, drawing its QR code does not.
"""

from collections import Counter

import pytest
import segno
from fastapi import FastAPI
from fastapi.testclient import TestClient
from segno import consts
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in, sent_to_login
from tests.test_accounts import second_account
from tests.test_purchase import exported_archive
from tutti.config import Settings
from tutti.db import get_db
from tutti.groups.account_import import import_archive
from tutti.links import service as link_service
from tutti.links.qr import SIGN_VIEW_BOX, make_sign_qr, qr_png, qr_svg
from tutti.links.service import (
    ALPHABET,
    CODE_LENGTH,
    link_for,
    links_for,
    normalise_code,
)
from tutti.main import create_app
from tutti.models import (
    AccountState,
    Group,
    GroupRole,
    ObjectLink,
    Role,
    ScoreSet,
    UsageDaily,
    User,
)
from tutti.modules.noten.catalog.service import SCORE_SET_KIND

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the tests work in.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    return make_group(db_session, "beispiel", "Beispielstadt")


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The user.
    """
    user = make_user(db_session, "Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def outsider(db_session: Session) -> User:
    """Creates a user who is a member of another group only.

    :param db_session: Database session of the test.
    :return: The user.
    """
    other = make_group(db_session, "musterhausen", "Musterhausen")
    user = make_user(db_session, "Fremder")
    add_member(db_session, other, user, Role.EDITOR)
    return user


@pytest.fixture
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates the score set the links lead to.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The score set.
    """
    return make_score_set(db_session, group, "Böhmischer Traum", archive_number="A-12")


@pytest.fixture
def code(db_session: Session, group: Group, score_set: ScoreSet) -> str:
    """Creates the short link of the score set.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :param score_set: Score set to link.
    :return: The code.
    """
    value = link_for(db_session, group.id, SCORE_SET_KIND, score_set.id)
    db_session.commit()
    return value


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def opens_counted(db: Session, group: Group) -> int:
    """Reads the counter of opened short links of the module "Noten".

    :param db: Database session.
    :param group: Group to read.
    :return: Sum of the daily values, 0 without a row.
    """
    rows = db.scalars(
        select(UsageDaily).where(
            UsageDaily.group_id == group.id, UsageDaily.metric == "noten.link_opens"
        )
    ).all()
    return sum(row.value for row in rows)


def own_app(settings: Settings, db_session: Session, idp: FakeIdp, **changes: object) -> FastAPI:
    """Builds an app with changed settings on the test session.

    :param settings: Test settings.
    :param db_session: Session of the test.
    :param idp: Fake IdP that signs the tokens.
    :param changes: Settings to change.
    :return: The app.
    """
    changed = settings.model_copy(update=changes)
    application = create_app(changed)
    application.dependency_overrides[get_db] = lambda: db_session
    use_fake_idp(application, changed, idp)
    return application


# --- codes ----------------------------------------------------------------------------------


def test_normalise_code_ignores_case_dashes_and_spaces() -> None:
    """A typed code in lower case with dashes or spaces reads as the stored upper case form."""
    assert normalise_code("abcdefghjk") == "ABCDEFGHJK"
    assert normalise_code(" abcde-fghjk ") == "ABCDEFGHJK"
    assert normalise_code("ABCDE FGHJK") == "ABCDEFGHJK"


@pytest.mark.parametrize(
    "value", ["", "ABC", "ABCDEFGHJKM", "ABCDEFGH0K", "ABCDEFGHIK", "ABCDEFGHOK", "ABCDEFGH!K"]
)
def test_normalise_code_refuses_wrong_length_and_look_alike_characters(value: str) -> None:
    """Wrong length and characters outside the alphabet (0, O, I, ...) are no code."""
    assert normalise_code(value) is None


def test_link_for_is_stable_and_stores_one_link(
    db_session: Session, group: Group, score_set: ScoreSet
) -> None:
    """Asking twice returns the same well-formed code and leaves one row."""
    first = link_for(db_session, group.id, SCORE_SET_KIND, score_set.id)
    second = link_for(db_session, group.id, SCORE_SET_KIND, score_set.id)

    assert first == second
    assert len(first) == CODE_LENGTH and set(first) <= set(ALPHABET)
    rows = db_session.scalars(select(ObjectLink).where(ObjectLink.object_id == score_set.id)).all()
    assert [(row.code, row.group_id, row.kind) for row in rows] == [
        (first, group.id, SCORE_SET_KIND)
    ]


def test_links_for_creates_only_the_missing_codes(db_session: Session, group: Group) -> None:
    """Existing codes stay, new objects get their own different code."""
    one = make_score_set(db_session, group, "Egerländer")
    two = make_score_set(db_session, group, "Abendlied")
    existing = link_for(db_session, group.id, SCORE_SET_KIND, one.id)

    codes = links_for(db_session, group.id, SCORE_SET_KIND, [one.id, two.id, two.id])

    assert codes[one.id] == existing
    assert set(codes) == {one.id, two.id}
    assert codes[two.id] != existing


def test_links_for_creates_many_missing_codes_in_one_go(
    db_session: Session, group: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fifty missing ids go through one ``_create_many`` call, each gets its own code, and a second
    call returns the same codes."""
    ids = [make_score_set(db_session, group, f"Stück {number}").id for number in range(50)]
    calls: list[int] = []
    original = link_service._create_many

    def counting(*args, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(link_service, "_create_many", counting)

    first = links_for(db_session, group.id, SCORE_SET_KIND, ids)
    second = links_for(db_session, group.id, SCORE_SET_KIND, ids)

    assert calls == [1]
    assert set(first) == set(ids)
    assert len(set(first.values())) == 50
    assert second == first


def test_links_for_without_create_returns_only_existing_codes(
    db_session: Session, group: Group
) -> None:
    """``create=False`` leaves objects without a code out and stores nothing."""
    one = make_score_set(db_session, group, "Egerländer")
    two = make_score_set(db_session, group, "Abendlied")
    existing = link_for(db_session, group.id, SCORE_SET_KIND, one.id)

    codes = links_for(db_session, group.id, SCORE_SET_KIND, [one.id, two.id], create=False)

    assert codes == {one.id: existing}
    assert (
        db_session.scalars(select(ObjectLink).where(ObjectLink.object_id == two.id)).first() is None
    )


# --- web ------------------------------------------------------------------------------------


def test_link_without_login_goes_to_the_login_and_back(client: TestClient, code: str) -> None:
    """A scan without a session redirects to the login with the link as return path."""
    response = client.get(f"/l/{code}", follow_redirects=False)

    assert sent_to_login(response)
    assert f'href="/auth/login?next=%2Fl%2F{code}"' in response.text


def test_member_is_redirected_to_the_score_set(
    client: TestClient, settings: Settings, member: User, score_set: ScoreSet, code: str
) -> None:
    """A member lands on the page of the score set in its group."""
    log_in(client, member, settings)

    response = client.get(f"/l/{code}", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == f"/g/beispiel/scores/{score_set.id}"


def test_link_in_lower_case_works(
    client: TestClient, settings: Settings, member: User, score_set: ScoreSet, code: str
) -> None:
    """The code is read without regard to case."""
    log_in(client, member, settings)

    response = client.get(f"/l/{code.lower()}", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].endswith(f"/scores/{score_set.id}")


def test_outsider_gets_404_for_the_link(
    client: TestClient, settings: Settings, outsider: User, code: str
) -> None:
    """A user of another group learns nothing: 404 like for an unknown code."""
    log_in(client, outsider, settings)

    assert client.get(f"/l/{code}", follow_redirects=False).status_code == 404


def test_unknown_code_gets_404(client: TestClient, settings: Settings, member: User) -> None:
    """A well-formed code that does not exist and a malformed one answer 404."""
    log_in(client, member, settings)

    assert client.get("/l/AAAAAAAAAA", follow_redirects=False).status_code == 404
    assert client.get("/l/nonsense", follow_redirects=False).status_code == 404


def test_link_of_a_switched_off_module_gets_404(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    code: str,
) -> None:
    """With the module "Noten" off for the group its links answer 404."""
    group.enabled_modules = []
    db_session.commit()
    log_in(client, member, settings)

    assert client.get(f"/l/{code}", follow_redirects=False).status_code == 404


def test_link_of_a_deleted_score_set_gets_404_and_row_is_gone(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
    code: str,
) -> None:
    """Deleting the score set removes its link; the printed code answers 404."""
    editor = make_user(db_session, "Notenwart")
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)

    deleted = client.post(f"/g/beispiel/scores/{score_set.id}/delete", follow_redirects=False)

    assert deleted.status_code in (303, 302)
    assert db_session.scalars(select(ObjectLink).where(ObjectLink.code == code)).first() is None
    assert client.get(f"/l/{code}", follow_redirects=False).status_code == 404


def test_opening_counts_but_drawing_the_qr_code_does_not(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    code: str,
) -> None:
    """Each open adds one to ``noten.link_opens``; svg and png leave it alone."""
    log_in(client, member, settings)
    client.get(f"/l/{code}/qr.svg")
    client.get(f"/l/{code}/qr.png")
    assert opens_counted(db_session, group) == 0

    client.get(f"/l/{code}", follow_redirects=False)
    client.get(f"/l/{code}", follow_redirects=False)

    assert opens_counted(db_session, group) == 2


def test_qr_svg_has_type_and_private_cache(
    client: TestClient, settings: Settings, member: User, code: str
) -> None:
    """The SVG is an image/svg+xml with a private cache header."""
    log_in(client, member, settings)

    response = client.get(f"/l/{code}/qr.svg")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert response.headers["cache-control"].startswith("private")
    assert b"<svg" in response.content


def test_qr_png_is_a_png_and_download_sets_the_file_name(
    client: TestClient, settings: Settings, member: User, code: str
) -> None:
    """The PNG starts with the PNG signature; download=1 adds an attachment named after the code."""
    log_in(client, member, settings)

    plain = client.get(f"/l/{code}/qr.png", params={"size": 256})
    download = client.get(f"/l/{code}/qr.png", params={"size": 256, "download": 1})

    assert plain.status_code == 200
    assert plain.headers["content-type"] == "image/png"
    assert plain.headers["cache-control"].startswith("private")
    assert plain.content.startswith(PNG_MAGIC)
    assert "content-disposition" not in plain.headers
    assert download.headers["content-disposition"] == f'attachment; filename="qr-{code}.png"'


def test_page_draws_the_code_with_the_sign(
    client: TestClient, settings: Settings, member: User, code: str
) -> None:
    """The large codes of the page, as SVG and as download, carry the Tutti sign (#1342)."""
    url = f"http://testserver/l/{code}"
    log_in(client, member, settings)

    svg = client.get(f"/l/{code}/qr.svg").content
    png = client.get(f"/l/{code}/qr.png", params={"size": 256}).content

    assert svg == qr_svg(url, sign=True) != qr_svg(url)
    assert png == qr_png(url, 256, sign=True) != qr_png(url, 256)
    assert f'viewBox="{SIGN_VIEW_BOX}"'.encode() in svg


def spent_correction(code: segno.QRCode, cleared: int) -> float:
    """Counts how much of the error correction of a QR code an empty square in its middle spends.

    A code restores whole codewords of eight modules, and each of its blocks only its own, so the
    share of the area says little. This reads the modules in the order of the standard (two columns
    at a time, up and down) and undoes the interleaving of the blocks.

    :param code: The QR code, level H.
    :param cleared: Edge of the empty square in modules.
    :return: Share spent in the block hit hardest, 1 when nothing is left.
    """
    kinds = [list(row) for row in code.matrix_iter(border=0, verbose=True)]
    size = len(kinds)
    modules, column, upwards = [], size - 1, True
    while column > 0:
        # The timing pattern takes a whole column, the pairs skip it
        column -= column == 6
        for row in range(size - 1, -1, -1) if upwards else range(size):
            for each in (column, column - 1):
                if kinds[row][each] in (consts.TYPE_DATA_DARK, consts.TYPE_DATA_LIGHT):
                    modules.append((row, each))
        upwards, column = not upwards, column - 2
    blocks = [
        (block.num_data, block.num_total - block.num_data)
        for block in consts.ECC[code.version][consts.ERROR_LEVEL_H]
        for _ in range(block.num_blocks)
    ]
    # Codewords alternate between the blocks: first the data, then the correction
    order = [
        index
        for part in (0, 1)
        for position in range(max(block[part] for block in blocks))
        for index, block in enumerate(blocks)
        if position < block[part]
    ]
    square = range((size - cleared) // 2, (size + cleared) // 2)
    hit = {
        place // 8
        for place, (row, each) in enumerate(modules)
        if row in square and each in square and place // 8 < len(order)
    }
    per_block = Counter(order[word] for word in hit)
    # Two correction codewords restore one wrong codeword
    return max(per_block[index] / (block[1] // 2) for index, block in enumerate(blocks))


@pytest.mark.parametrize("length", [17, 27, 37, 47, 57, 77, 92, 107, 122, 142, 162, 182, 212])
def test_the_sign_leaves_enough_error_correction(length: int) -> None:
    """The square for the sign is empty and centred and spends about half of level H at most."""
    url = "https://" + "a" * length
    code, (left, top, width, height) = make_sign_qr(url)
    modules = len(code.matrix)
    cleared = round(height) + 1
    square = slice((modules - cleared) // 2, (modules + cleared) // 2)

    assert code.error == "H"
    assert not any(any(row[square]) for row in code.matrix[square])
    assert spent_correction(code, cleared) <= 0.55
    # The sign keeps white around it and stands in the middle, quiet zone of four included
    assert width < height < cleared
    assert left + width / 2 == pytest.approx(4 + modules / 2)
    assert top + height / 2 == pytest.approx(4 + modules / 2)


def test_outsider_gets_404_for_the_qr_images(
    client: TestClient, settings: Settings, outsider: User, code: str
) -> None:
    """Neither image is shown to a user outside the group."""
    log_in(client, outsider, settings)

    assert client.get(f"/l/{code}/qr.svg").status_code == 404
    assert client.get(f"/l/{code}/qr.png").status_code == 404


def test_detail_page_shows_the_short_link(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    score_set: ScoreSet,
) -> None:
    """The page creates the link on the first visit and shows its address and QR image."""
    log_in(client, member, settings)

    response = client.get(f"/g/beispiel/scores/{score_set.id}")

    stored = db_session.scalar(select(ObjectLink.code).where(ObjectLink.object_id == score_set.id))
    assert response.status_code == 200
    assert stored is not None
    assert f"http://testserver/l/{stored}" in response.text
    assert f"/l/{stored}/qr.svg" in response.text


# --- API ------------------------------------------------------------------------------------


def test_api_resolves_a_code(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    member: User,
    score_set: ScoreSet,
    code: str,
) -> None:
    """The API names kind, group, object, paths and the archive number, and counts the open."""
    response = client.get(f"/api/v1/links/{code}", headers=auth(idp, member))

    assert response.status_code == 200
    body = response.json()
    assert body["code"] == code
    assert body["url"] == f"http://testserver/l/{code}"
    assert body["kind"] == "noten.score_set"
    assert body["group"] == "beispiel"
    assert body["object_id"] == str(score_set.id)
    assert body["label"] == "Böhmischer Traum"
    assert body["number"] == "A-12"
    assert body["web_path"] == f"/g/beispiel/scores/{score_set.id}"
    assert body["api_path"] == f"/api/v1/g/beispiel/scores/{score_set.id}"
    assert opens_counted(db_session, group) == 1


def test_api_gives_404_to_a_foreign_group_and_an_unknown_code(
    client: TestClient, idp: FakeIdp, outsider: User, code: str
) -> None:
    """A user of another group and an unknown code get the same 404."""
    assert client.get(f"/api/v1/links/{code}", headers=auth(idp, outsider)).status_code == 404
    assert client.get("/api/v1/links/AAAAAAAAAA", headers=auth(idp, outsider)).status_code == 404


def test_api_qr_png_and_svg_do_not_count(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, member: User, code: str
) -> None:
    """``/qr`` draws svg by default and png on request, without counting an open."""
    headers = auth(idp, member)

    svg = client.get(f"/api/v1/links/{code}/qr", headers=headers)
    png = client.get(
        f"/api/v1/links/{code}/qr", params={"format": "png", "size": 256}, headers=headers
    )

    assert svg.headers["content-type"].startswith("image/svg+xml")
    assert png.headers["content-type"] == "image/png"
    assert png.content.startswith(PNG_MAGIC)
    assert opens_counted(db_session, group) == 0


def test_api_qr_shows_the_sign_only_on_request(
    client: TestClient, idp: FakeIdp, member: User, code: str
) -> None:
    """Without the parameter an app gets the plain code as before (#1342)."""
    headers = auth(idp, member)
    path, url = f"/api/v1/links/{code}/qr", f"http://testserver/l/{code}"
    png = {"format": "png", "size": 256}

    assert client.get(path, headers=headers).content == qr_svg(url)
    assert client.get(path, headers=headers, params=png).content == qr_png(url, 256)
    signed = client.get(path, headers=headers, params={"sign": True})
    assert signed.content == qr_svg(url, sign=True)
    signed = client.get(path, headers=headers, params={**png, "sign": True})
    assert signed.content == qr_png(url, 256, sign=True)


def test_api_qr_of_a_foreign_group_gets_404(
    client: TestClient, idp: FakeIdp, outsider: User, code: str
) -> None:
    """An outsider gets no picture."""
    response = client.get(f"/api/v1/links/{code}/qr", headers=auth(idp, outsider))

    assert response.status_code == 404


def test_third_call_within_the_window_is_limited(
    settings: Settings, db_session: Session, member: User, code: str
) -> None:
    """With ``links=2/60`` the third call of a user answers 429."""
    fake = FakeIdp()
    application = own_app(
        settings, db_session, fake, rate_limits_enabled=True, rate_limits="links=2/60"
    )
    headers = auth(fake, member)

    with TestClient(application) as limited:
        answers = [
            limited.get(f"/api/v1/links/{code}", headers=headers).status_code for _ in range(3)
        ]

    assert answers == [200, 200, 429]


def test_server_description_names_the_short_link_address_and_feature(client: TestClient) -> None:
    """``short_link_url`` ends on ``/l/{code}``, ``short_links`` is among the features."""
    body = client.get("/api/v1/server").json()

    assert body["short_link_url"].endswith("/l/{code}")
    assert "short_links" in body["features"]


# --- detail in the API ----------------------------------------------------------------------


def test_api_detail_gives_the_short_code_and_it_is_stored(
    client: TestClient, idp: FakeIdp, db_session: Session, member: User, score_set: ScoreSet
) -> None:
    """GET on a score set returns ``short_code`` and the same code is saved in ``object_links``."""
    response = client.get(f"/api/v1/g/beispiel/scores/{score_set.id}", headers=auth(idp, member))

    assert response.status_code == 200
    short_code = response.json()["short_code"]
    db_session.expire_all()
    stored = db_session.scalar(select(ObjectLink.code).where(ObjectLink.object_id == score_set.id))
    assert short_code is not None and short_code == stored


# --- account export and import --------------------------------------------------------------


def moved(
    db: Session, settings: Settings, delete_original: bool
) -> tuple[list[str], ScoreSet, str]:
    """Exports an account with one linked score set and imports the archive again.

    :param db: Database session of the test.
    :param settings: Settings with the data directory.
    :param delete_original: Removes the original link before the import, so its code is free.
    :return: Notes of the import, the imported score set and the original code.
    """
    owner = make_user(db, "Besitzerin")
    account = second_account(db, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db, "orchester", "Orchester", account)
    add_member(db, group, owner, Role.EDITOR)
    original = make_score_set(db, group, "Böhmischer Traum", archive_number="A/1")
    original_code = link_for(db, group.id, SCORE_SET_KIND, original.id)
    db.commit()
    archive = exported_archive(db, settings, account)
    if delete_original:
        db.execute(ObjectLink.__table__.delete().where(ObjectLink.object_id == original.id))
        db.commit()
    new_account, notes = import_archive(db, settings, archive, [make_user(db)])
    db.commit()
    new_group = db.scalars(select(Group).where(Group.account_id == new_account.id)).one()
    new_set = db.scalars(select(ScoreSet).where(ScoreSet.group_id == new_group.id)).one()
    assert new_set.id != original.id
    return notes, new_set, original_code


def test_import_keeps_the_code_when_it_is_free(db_session: Session, settings: Settings) -> None:
    """The imported score set carries the exported code, so printed labels keep working."""
    notes, new_set, original_code = moved(db_session, settings, delete_original=True)

    link = db_session.scalars(select(ObjectLink).where(ObjectLink.object_id == new_set.id)).one()
    assert link.code == original_code
    assert notes == []
    assert link.group_id == new_set.group_id
    assert normalise_code(link.code) == link.code


def test_import_skips_a_code_that_is_taken_and_notes_to_reprint(
    db_session: Session, settings: Settings
) -> None:
    """The original still owns the code: the copy gets none and the notes say "neu drucken"."""
    notes, new_set, _ = moved(db_session, settings, delete_original=False)

    assert (
        db_session.scalars(select(ObjectLink).where(ObjectLink.object_id == new_set.id)).first()
        is None
    )
    assert any("neu drucken" in note for note in notes)


# --- read-only account ----------------------------------------------------------------------


def make_read_only(db: Session, group: Group) -> None:
    """Puts the account of the group into the read-only state.

    :param db: Database session, committed at the end.
    :param group: Group whose account is locked.
    """
    group.account.state = AccountState.READ_ONLY
    db.commit()


def link_rows(db: Session, score_set: ScoreSet) -> list[ObjectLink]:
    """Reads the stored links of a score set.

    :param db: Database session.
    :param score_set: Score set to look up.
    :return: Its link rows.
    """
    db.expire_all()
    return list(db.scalars(select(ObjectLink).where(ObjectLink.object_id == score_set.id)))


def test_read_only_detail_page_creates_no_link_and_hides_the_qr_block(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    score_set: ScoreSet,
) -> None:
    """In a read-only account the page answers 200 without storing a code or showing a QR image."""
    make_read_only(db_session, group)
    log_in(client, member, settings)

    response = client.get(f"/g/beispiel/scores/{score_set.id}")

    assert response.status_code == 200
    assert "qr.svg" not in response.text
    assert link_rows(db_session, score_set) == []


def test_read_only_detail_page_still_shows_an_existing_link(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    score_set: ScoreSet,
    code: str,
) -> None:
    """A code created before the account turned read-only is still shown."""
    make_read_only(db_session, group)
    log_in(client, member, settings)

    response = client.get(f"/g/beispiel/scores/{score_set.id}")

    assert response.status_code == 200
    assert f"/l/{code}/qr.svg" in response.text


def test_read_only_api_detail_creates_no_link(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    member: User,
    score_set: ScoreSet,
) -> None:
    """The API gives ``short_code`` null and stores no row in a read-only account."""
    make_read_only(db_session, group)

    response = client.get(f"/api/v1/g/beispiel/scores/{score_set.id}", headers=auth(idp, member))

    assert response.status_code == 200
    assert response.json()["short_code"] is None
    assert link_rows(db_session, score_set) == []


def test_read_only_api_detail_returns_an_existing_code(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    member: User,
    score_set: ScoreSet,
    code: str,
) -> None:
    """An existing code is returned unchanged in a read-only account."""
    make_read_only(db_session, group)

    response = client.get(f"/api/v1/g/beispiel/scores/{score_set.id}", headers=auth(idp, member))

    assert response.json()["short_code"] == code


def test_read_only_link_redirects_but_is_not_counted(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    score_set: ScoreSet,
    code: str,
) -> None:
    """Opening a code still leads to the page (303), but ``noten.link_opens`` stays at 0."""
    make_read_only(db_session, group)
    log_in(client, member, settings)

    response = client.get(f"/l/{code}", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == f"/g/beispiel/scores/{score_set.id}"
    assert opens_counted(db_session, group) == 0


# --- member without noten.lesen -------------------------------------------------------------


@pytest.fixture
def blind_member(db_session: Session, group: Group) -> User:
    """Creates a member whose only role holds no permission at all.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The user.
    """
    role = GroupRole(group_id=group.id, name="Gast")
    db_session.add(role)
    user = make_user(db_session, "Gast")
    membership = add_member(db_session, group, user, Role.MEMBER)
    membership.roles = [role]
    db_session.commit()
    return user


def test_member_without_read_permission_gets_403_for_the_link(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    blind_member: User,
    code: str,
) -> None:
    """A member without ``noten.lesen`` gets 403, not 404, and the open is not counted."""
    log_in(client, blind_member, settings)

    assert client.get(f"/l/{code}", follow_redirects=False).status_code == 403
    assert opens_counted(db_session, group) == 0


def test_member_without_read_permission_gets_403_from_the_api(
    client: TestClient, idp: FakeIdp, blind_member: User, code: str
) -> None:
    """The API answers 403 for the same member."""
    response = client.get(f"/api/v1/links/{code}", headers=auth(idp, blind_member))

    assert response.status_code == 403


def test_api_link_of_a_switched_off_module_gets_404(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    member: User,
    code: str,
) -> None:
    """With the module "Noten" off the API answers 404 as well."""
    group.enabled_modules = []
    db_session.commit()

    assert client.get(f"/api/v1/links/{code}", headers=auth(idp, member)).status_code == 404
