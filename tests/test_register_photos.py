# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the photo of a person of the card index (#716, part A).

Covers the API ``/register/people/{id}/photo`` and ``/register/me/photo``, the pages, and the
service ``photos.py``: the picture is checked and shrunk, counts in the storage of the account and
leaves with the person, others see it only with the consent "Foto in Tutti" (the keeper and the
person themselves always), a person without a photo shows the profile picture of the login, and
a member's own change leaves the notice "Foto". All people are invented, the pictures are drawn.
"""

# ruff: noqa: F811
import io

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_user
from tests.helpers import log_in
from tests.test_register_people_api import PEOPLE, Env, count_queries, env  # noqa: F401
from tutti.avatars import store_picture
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.roles import COMMITTEE_KEY
from tutti.models import (
    ChangeGroup,
    ConsentKind,
    ObjectEvent,
    QuotaMetric,
    RegisterChangeNotice,
    RegisterConsent,
    Role,
)
from tutti.modules.mitglieder import people, photos
from tutti.quotas.usage import current
from tutti.seed.samples import portrait_jpeg

ME = "/api/v1/g/beispiel/register/me"


def png(size: tuple[int, int] = (600, 400), colour: tuple[int, int, int] = (200, 80, 80)) -> bytes:
    """Draws a PNG picture.

    :param size: Width and height.
    :param colour: Fill colour.
    :return: PNG bytes.
    """
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, "PNG")
    return buffer.getvalue()


def upload(env: Env, path: str, content: bytes, name: str = "foto.png"):  # noqa: ANN201
    """Posts a picture as multipart upload.

    :param env: The test world.
    :param path: The photo route.
    :param content: The file.
    :param name: File name.
    :return: The response.
    """
    return env.client.post(
        path, files={"file": (name, content, "application/octet-stream")}, headers=env.headers
    )


def consent(env: Env, person, granted: bool = True) -> None:  # noqa: ANN001
    """Stores the consent "Foto in Tutti" of a person.

    :param env: The test world.
    :param person: The person.
    :param granted: The state.
    """
    env.db.add(RegisterConsent(person_id=person.id, kind=ConsentKind.PHOTO_TUTTI, granted=granted))
    env.db.commit()


def storage(env: Env) -> int:
    """Reads the storage counter of the club.

    :param env: The test world.
    :return: Booked bytes.
    """
    env.db.expire_all()
    return current(env.db, env.group.account_id, QuotaMetric.STORAGE)


def test_the_keeper_uploads_a_photo_that_is_shrunk_and_counted(
    env: Env, settings: Settings
) -> None:
    """The picture is re-encoded to at most 256 pixels, stored under a key and booked."""
    anna = env.person("1", "Anna", "Beispiel")
    before = storage(env)

    made = upload(env, f"{PEOPLE}/{anna.id}/photo", png((1200, 800)))

    assert made.status_code == 201
    assert made.json()["source"] == "register" and made.json()["consent"] is False
    env.db.refresh(anna)
    assert anna.photo_key and anna.photo_key.startswith(
        f"accounts/{anna.account_id}/register/{anna.id}/"
    )
    shown = env.client.get(f"{PEOPLE}/{anna.id}/photo", headers=env.headers)
    stored = shown.content
    assert max(Image.open(io.BytesIO(stored)).size) == 256
    assert anna.photo_size_bytes == file_store(settings).size(anna.photo_key) == len(stored)
    assert storage(env) - before == len(stored)
    sheet = env.client.get(f"{PEOPLE}/{anna.id}", headers=env.headers).json()
    assert sheet["photo"]["source"] == "register"
    assert shown.status_code == 200 and shown.headers["content-type"] == "image/png"
    assert shown.headers["cache-control"] == "private, no-cache"
    again = env.client.get(
        f"{PEOPLE}/{anna.id}/photo",
        headers={**env.headers, "If-None-Match": shown.headers["etag"]},
    )
    assert again.status_code == 304


def test_a_new_photo_replaces_the_old_file_and_a_delete_gives_the_bytes_back(
    env: Env, settings: Settings
) -> None:
    """The old file goes after the commit, the counter follows, delete leaves nothing."""
    anna = env.person("1", "Anna", "Beispiel")
    path = f"{PEOPLE}/{anna.id}/photo"
    before = storage(env)
    upload(env, path, png((100, 100), (10, 10, 10)))
    env.db.refresh(anna)
    first = anna.photo_key
    upload(env, path, portrait_jpeg("AB", (90, 120, 150)), "foto.jpg")
    env.db.refresh(anna)
    store = file_store(settings)

    assert anna.photo_key != first and anna.photo_key.endswith(".jpg")
    assert store.size(first) is None and store.size(anna.photo_key) == anna.photo_size_bytes
    assert storage(env) - before == anna.photo_size_bytes

    assert env.client.delete(path, headers=env.headers).status_code == 204
    env.db.refresh(anna)
    assert anna.photo_key is None and anna.photo_size_bytes == 0
    assert storage(env) == before
    assert env.client.get(path, headers=env.headers).status_code == 404
    assert env.client.delete(path, headers=env.headers).status_code == 404


def test_a_bad_file_is_refused_and_nothing_is_stored(env: Env, settings: Settings) -> None:
    """A text file, an SVG and a too large picture answer 422 and leave no file and no booking."""
    anna = env.person("1", "Anna", "Beispiel")
    path = f"{PEOPLE}/{anna.id}/photo"
    before = storage(env)

    assert upload(env, path, b"kein Bild").status_code == 422
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    assert upload(env, path, svg, "x.svg").status_code == 422
    assert upload(env, path, b"\x89PNG\r\n\x1a\n" + b"0" * 1_100_000).status_code == 422

    env.db.refresh(anna)
    assert anna.photo_key is None and storage(env) == before
    assert not list((settings.data_dir / "accounts").rglob("*.*"))


def test_others_see_the_photo_only_with_the_consent(env: Env) -> None:
    """Acceptance of the consent: a reader gets 404 and ``has_photo`` false until it is given."""
    anna = env.person("1", "Anna", "Beispiel")
    upload(env, f"{PEOPLE}/{anna.id}/photo", png())

    keeper = env.client.get(PEOPLE, headers=env.headers).json()
    assert keeper["items"][0]["has_photo"] is True
    env.give(COMMITTEE_KEY)
    reader_list = env.client.get(PEOPLE, headers=env.headers).json()
    assert reader_list["items"][0]["has_photo"] is False
    assert env.client.get(f"{PEOPLE}/{anna.id}/photo", headers=env.headers).status_code == 404
    assert env.client.get(f"{PEOPLE}/{anna.id}", headers=env.headers).json()["photo"] is None

    consent(env, anna)

    assert env.client.get(f"{PEOPLE}/{anna.id}/photo", headers=env.headers).status_code == 200
    assert env.client.get(PEOPLE, headers=env.headers).json()["items"][0]["has_photo"] is True
    sheet = env.client.get(f"{PEOPLE}/{anna.id}", headers=env.headers).json()
    assert sheet["photo"]["consent"] is True
    # A reader cannot upload or delete
    assert upload(env, f"{PEOPLE}/{anna.id}/photo", png()).status_code == 403
    assert env.client.delete(f"{PEOPLE}/{anna.id}/photo", headers=env.headers).status_code == 403


def test_a_withdrawn_consent_hides_the_photo_again(env: Env) -> None:
    """With the consent withdrawn the reader gets 404 and the keeper sees the missing consent."""
    anna = env.person("1", "Anna", "Beispiel")
    upload(env, f"{PEOPLE}/{anna.id}/photo", png())
    consent(env, anna, granted=False)

    keeper = env.client.get(f"{PEOPLE}/{anna.id}", headers=env.headers).json()
    assert keeper["photo"] == {**keeper["photo"], "source": "register", "consent": False}
    env.give(COMMITTEE_KEY)
    assert env.client.get(f"{PEOPLE}/{anna.id}/photo", headers=env.headers).status_code == 404


def test_without_a_photo_the_profile_picture_of_the_login_shows(
    env: Env, settings: Settings, db_session: Session
) -> None:
    """A linked person without a photo of their own shows the profile picture, to every reader."""
    user = make_user(db_session, "Anna Beispiel")
    add_member(db_session, env.group, user, Role.MEMBER)
    anna = env.person("1", "Anna", "Beispiel", user_id=user.id)
    content = portrait_jpeg("AB", (120, 150, 190))
    store_picture(settings, user, content, "jpg", "manual")
    db_session.commit()
    env.give(COMMITTEE_KEY)

    shown = env.client.get(f"{PEOPLE}/{anna.id}/photo", headers=env.headers)

    assert shown.status_code == 200 and shown.content == content
    assert env.client.get(f"{PEOPLE}/{anna.id}", headers=env.headers).json()["photo"] == {
        "source": "profile",
        "consent": True,
        "version": user.picture_sha256[:12],
    }
    assert env.client.get(PEOPLE, headers=env.headers).json()["items"][0]["has_photo"] is True


def test_the_list_needs_a_fixed_number_of_queries_for_photos(
    env: Env, settings: Settings, db_session: Session
) -> None:
    """Photos and profile pictures add the same few queries for 5 and for 35 people."""
    account = env.group.account_id
    flt = people.PeopleFilter(per_page=100)
    content = png((40, 40))

    def grow(start: int, stop: int) -> None:
        for number in range(start, stop):
            user = make_user(db_session, f"Nutzer {number}")
            person = env.person(str(number + 1), f"P{number}", "Beispiel", user_id=user.id)
            photos.store_photo(db_session, settings, person, content)
        db_session.commit()
        db_session.expire_all()

    grow(0, 5)
    small = count_queries(db_session, lambda: people.list_people(db_session, account, flt))
    grow(5, 35)
    large = count_queries(db_session, lambda: people.list_people(db_session, account, flt))

    assert small == large
    assert len(people.list_people(db_session, account, flt, can_edit=True).rows) == 35


def test_deleting_a_person_deletes_the_photo_file_and_the_booking(
    env: Env, settings: Settings
) -> None:
    """The file leaves the store and the bytes leave the counter with the person."""
    anna = env.person("1", "Anna", "Beispiel")
    before = storage(env)
    upload(env, f"{PEOPLE}/{anna.id}/photo", png())
    env.db.refresh(anna)
    key = anna.photo_key
    assert file_store(settings).size(key)

    assert env.client.delete(f"{PEOPLE}/{anna.id}", headers=env.headers).status_code == 204

    assert file_store(settings).size(key) is None
    assert storage(env) == before


def test_a_person_of_another_club_is_not_found(env: Env) -> None:
    """Upload, read and delete of a foreign person answer 404."""
    from tutti.models import RegisterPerson

    foreign = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Fritz", last_name="Fremd"
    )
    env.db.add(foreign)
    env.db.commit()
    path = f"{PEOPLE}/{foreign.id}/photo"

    assert upload(env, path, png()).status_code == 404
    assert env.client.get(path, headers=env.headers).status_code == 404
    assert env.client.delete(path, headers=env.headers).status_code == 404


def test_the_history_records_the_fact_and_no_notice_for_the_keeper(env: Env) -> None:
    """A photo change of the keeper is an event ``photo`` without values and opens no notice."""
    anna = env.person("1", "Anna", "Beispiel")
    upload(env, f"{PEOPLE}/{anna.id}/photo", png())
    env.client.delete(f"{PEOPLE}/{anna.id}/photo", headers=env.headers)

    events = env.db.scalars(select(ObjectEvent).where(ObjectEvent.object_id == anna.id)).all()
    assert [e.data for e in events if "photo" in e.data] == [{"photo": [None, None]}] * 2
    assert env.db.scalars(select(RegisterChangeNotice)).all() == []


# --- "Meine Daten" ---------------------------------------------------------------------------


def link_member(env: Env, **fields):  # noqa: ANN003, ANN201
    """Creates a record for the member of the token and links the login to it.

    :param env: The test world.
    :param fields: More columns of the record.
    :return: The record.
    """
    env.give("member")
    return env.person("1", "Anna", "Beispiel", user_id=env.membership.user_id, **fields)


def test_a_member_keeps_their_own_photo_and_the_keeper_gets_a_notice(env: Env) -> None:
    """The member uploads, sees and removes their photo; each change opens the notice "Foto"."""
    anna = link_member(env)

    made = upload(env, f"{ME}/photo", png())

    assert made.status_code == 201 and made.json()["source"] == "register"
    env.db.refresh(anna)
    assert anna.photo_key
    own = env.client.get(ME, headers=env.headers).json()
    assert own["photo"]["source"] == "register" and own["photo"]["consent"] is False
    assert env.client.get(f"{ME}/photo", headers=env.headers).status_code == 200
    env.db.expire_all()
    notices = env.db.scalars(select(RegisterChangeNotice)).all()
    assert [(n.part, n.done_at) for n in notices] == [(ChangeGroup.PHOTO, None)]
    upload(env, f"{ME}/photo", png((50, 50)))
    env.db.expire_all()
    assert len(env.db.scalars(select(RegisterChangeNotice)).all()) == 1

    assert env.client.delete(f"{ME}/photo", headers=env.headers).status_code == 204
    assert env.client.get(f"{ME}/photo", headers=env.headers).status_code == 404
    assert env.client.delete(f"{ME}/photo", headers=env.headers).status_code == 404
    keeper = env.client
    env.give("mitglieder")
    changes = keeper.get("/api/v1/g/beispiel/register/changes", headers=env.headers).json()["items"]
    assert [row["part"] for row in changes] == ["photo"]


def test_a_member_without_a_record_gets_404_for_the_photo_routes(env: Env) -> None:
    """Without a linked record every own photo route answers 404, also before the file is read."""
    env.give("member")
    env.person("1", "Anna", "Beispiel")

    assert env.client.get(f"{ME}/photo", headers=env.headers).status_code == 404
    assert upload(env, f"{ME}/photo", png()).status_code == 404
    assert env.client.delete(f"{ME}/photo", headers=env.headers).status_code == 404


def test_a_member_never_changes_the_photo_of_another_person(env: Env) -> None:
    """The own routes take no id: the upload goes to the own record only."""
    anna = link_member(env)
    bernd = env.person("2", "Bernd", "Muster")

    upload(env, f"{ME}/photo", png())

    env.db.refresh(anna)
    env.db.refresh(bernd)
    assert anna.photo_key and bernd.photo_key is None
    assert upload(env, f"{PEOPLE}/{bernd.id}/photo", png()).status_code == 403


# --- Pages -----------------------------------------------------------------------------------


def login(env: Env, client: TestClient, settings: Settings, *roles: str):  # noqa: ANN201
    """Logs a new member in on the web client; returns the user.

    :param env: The test world.
    :param client: The test client.
    :param settings: Settings of the app.
    :param roles: Keys of standard roles.
    :return: The user.
    """
    user = make_user(env.db, f"Web {'-'.join(roles) or 'plain'}")
    add_member(env.db, env.group, user, Role.MEMBER, extra_roles=roles)
    log_in(client, user, settings)
    return user


def test_the_sheet_page_uploads_shows_and_removes_the_photo(
    env: Env, client: TestClient, settings: Settings
) -> None:
    """The modal "Foto" stores and removes a photo; the page shows it with the missing consent."""
    anna = env.person("1", "Anna", "Beispiel")
    login(env, client, settings, "mitglieder")
    path = f"/g/beispiel/register/people/{anna.id}"

    sent = client.post(
        f"{path}/photo", files={"photo": ("foto.png", png(), "image/png")}, follow_redirects=False
    )
    assert sent.status_code == 303
    page = client.get(path)
    assert f"{path}/photo?v=" in page.text and "keine Einwilligung" in page.text
    assert client.get(f"{path}/photo").status_code == 200
    assert 'id="photo-modal"' in page.text

    bad = client.post(
        f"{path}/photo", files={"photo": ("x.txt", b"text", "text/plain")}, follow_redirects=False
    )
    assert bad.status_code == 303
    assert "Bitte eine PNG-" in client.get(path).text

    client.post(f"{path}/photo/delete")
    env.db.refresh(anna)
    assert anna.photo_key is None
    login(env, client, settings, COMMITTEE_KEY)
    assert (
        client.post(f"{path}/photo", files={"photo": ("a.png", png(), "image/png")}).status_code
        == 403
    )


def test_the_list_page_shows_small_portraits_only_where_allowed(
    env: Env, client: TestClient, settings: Settings
) -> None:
    """A reader sees the portrait of the person with the consent, not of the one without."""
    anna = env.person("1", "Anna", "Beispiel")
    bernd = env.person("2", "Bernd", "Muster")
    upload(env, f"{PEOPLE}/{anna.id}/photo", png())
    upload(env, f"{PEOPLE}/{bernd.id}/photo", png())
    consent(env, anna)
    login(env, client, settings, COMMITTEE_KEY)

    page = client.get("/g/beispiel/register/people")

    assert f"/people/{anna.id}/photo?v=" in page.text
    assert f"/people/{bernd.id}/photo" not in page.text
    assert client.get(f"/g/beispiel/register/people/{bernd.id}/photo").status_code == 404
    assert client.get(f"/g/beispiel/register/people/{anna.id}/photo").status_code == 200


def test_the_own_page_uploads_and_removes_the_photo(
    env: Env, client: TestClient, settings: Settings
) -> None:
    """The member's dialog stores the photo, the page shows the note about the consent."""
    user = login(env, client, settings, "member")
    anna = env.person("1", "Anna", "Beispiel", user_id=user.id)
    base = "/g/beispiel/register/me"

    assert (
        client.post(
            f"{base}/photo", files={"photo": ("a.png", png(), "image/png")}, follow_redirects=False
        ).status_code
        == 303
    )
    page = client.get(base)
    assert f"{base}/photo?v=" in page.text and "„Foto in Tutti“" in page.text
    assert client.get(f"{base}/photo").status_code == 200
    env.db.expire_all()
    assert env.db.get(type(anna), anna.id).photo_key
    assert [n.part for n in env.db.scalars(select(RegisterChangeNotice))] == [ChangeGroup.PHOTO]

    client.post(f"{base}/photo/delete")
    env.db.expire_all()
    assert env.db.get(type(anna), anna.id).photo_key is None


def test_the_photos_of_a_deleted_account_go_with_its_files(env: Env, settings: Settings) -> None:
    """The photo lies below the folder of the account, so deleting the account removes it (#716)."""
    from tutti.groups.account_deletion import remove_files

    anna = env.person("1", "Anna", "Beispiel")
    upload(env, f"{PEOPLE}/{anna.id}/photo", png())
    env.db.refresh(anna)
    key = anna.photo_key
    assert file_store(settings).size(key)

    remove_files(settings, env.group.account_id, [env.group.id])

    assert file_store(settings).size(key) is None


def test_the_web_routes_of_the_photo_and_fields_answer_404_for_a_foreign_person(
    env: Env, client: TestClient, settings: Settings
) -> None:
    """A person of another club is not found by the sheet routes of photo and custom fields."""
    from tutti.models import RegisterPerson

    foreign = RegisterPerson(
        account_id=env.foreign.account_id, member_number="1", first_name="Fritz", last_name="Fremd"
    )
    env.db.add(foreign)
    env.db.commit()
    login(env, client, settings, "mitglieder")
    base = f"/g/beispiel/register/people/{foreign.id}"
    files = {"photo": ("a.png", png(), "image/png")}

    assert client.get(f"{base}/photo").status_code == 404
    assert client.post(f"{base}/photo", files=files).status_code == 404
    assert client.post(f"{base}/photo/delete").status_code == 404
    assert client.post(f"{base}/fields", data={}).status_code == 404


def test_a_foreign_field_in_the_values_form_changes_nothing(
    env: Env, client: TestClient, settings: Settings
) -> None:
    """A field id of another club in the form is refused with a toast and stores nothing."""
    from tutti.models import FieldKind
    from tutti.modules.mitglieder import fields

    anna = env.person("1", "Anna", "Beispiel")
    foreign = fields.create_field(env.db, env.foreign.account_id, "Fremd", FieldKind.TEXT)
    env.db.commit()
    login(env, client, settings, "mitglieder")

    response = client.post(
        f"/g/beispiel/register/people/{anna.id}/fields", data={f"field_{foreign.id}": "x"}
    )

    assert response.status_code in (200, 303)
    assert "Diese Auswahl gibt es nicht." in response.text
    from tutti.models import RegisterFieldValue

    env.db.expire_all()
    assert env.db.scalars(select(RegisterFieldValue)).all() == []


def test_a_photo_without_consent_does_not_give_way_to_the_profile_picture(
    env: Env, settings: Settings, db_session: Session
) -> None:
    """With a photo but no consent a reader sees neither it nor the profile picture (initials)."""
    user = make_user(db_session, "Anna Beispiel")
    add_member(db_session, env.group, user, Role.MEMBER)
    anna = env.person("1", "Anna", "Beispiel", user_id=user.id)
    store_picture(settings, user, portrait_jpeg("AB", (120, 150, 190)), "jpg", "manual")
    db_session.commit()
    upload(env, f"{PEOPLE}/{anna.id}/photo", png())
    env.give(COMMITTEE_KEY)

    assert env.client.get(f"{PEOPLE}/{anna.id}/photo", headers=env.headers).status_code == 404
    assert env.client.get(f"{PEOPLE}/{anna.id}", headers=env.headers).json()["photo"] is None
    assert env.client.get(PEOPLE, headers=env.headers).json()["items"][0]["has_photo"] is False
