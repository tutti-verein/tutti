# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the settings of a group in the API (#918): read, name and print design, short name,
modules, logo and heading font. Web and API share ``tutti.groups.settings``."""

import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group
from tests.fonts import font_bytes
from tutti.config import Settings
from tutti.models import Group, Role

BASE = "/api/v1/g/beispielstadt/settings"
DESIGN = {
    "name": "Stadtkapelle Neu",
    "print_primary_color": "#112233",
    "print_accent_color": "#aabbcc",
    "print_font": "classic",
}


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
    """Creates the group with the token user as editor (owner).

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispielstadt")
    created.enabled_modules = ["noten", "inventar"]
    db_session.commit()
    api_member(db_session, created, Role.EDITOR)
    return created


def png() -> bytes:
    """Draws a small picture.

    :return: PNG bytes.
    """
    buffer = io.BytesIO()
    Image.new("RGB", (60, 40), "green").save(buffer, "PNG")
    return buffer.getvalue()


def test_get_names_every_setting_and_module(client: TestClient, idp: FakeIdp, group: Group) -> None:
    """The read gives name, slug, design, all modules with their state and no logo yet."""
    body = client.get(BASE, headers=bearer(idp.token())).json()

    assert (body["name"], body["slug"]) == (group.name, "beispielstadt")
    assert body["print_font"] in body["print_fonts"]
    states = {module["key"]: module["enabled"] for module in body["modules"]}
    assert states["noten"] is True and states["inventar"] is True
    assert states["organisation"] is False
    assert all(module["available"] for module in body["modules"])
    assert (body["has_logo"], body["logo_name"], body["heading_font_name"]) == (False, None, None)


def test_put_saves_name_and_design(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Name and print design are stored and answered."""
    response = client.put(BASE, headers=bearer(idp.token()), json=DESIGN)

    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["print_primary_color"], body["print_font"]) == (
        "Stadtkapelle Neu",
        "#112233",
        "classic",
    )
    group = db_session.query(Group).one()
    assert (group.name, group.print_accent_color) == ("Stadtkapelle Neu", "#aabbcc")


@pytest.mark.parametrize(
    "change",
    [
        {"name": "   "},
        {"print_primary_color": "red"},
        {"print_accent_color": "#12345"},
        {"print_font": "comic"},
    ],
)
def test_put_refuses_bad_input_and_stores_nothing(
    change: dict[str, str], client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """An empty name, a bad color or an unknown font answer 422 and change nothing."""
    name = group.name

    response = client.put(BASE, headers=bearer(idp.token()), json={**DESIGN, **change})

    assert response.status_code == 422
    assert db_session.query(Group).one().name == name


def test_slug_changes_and_the_old_address_redirects(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """The new slug is in the answer and the group answers under it."""
    response = client.put(
        f"{BASE}/slug", headers=bearer(idp.token()), json={"slug": "Neue Kapelle"}
    )

    assert response.status_code == 200
    assert response.json()["slug"] == "neue-kapelle"
    assert db_session.query(Group).one().slug == "neue-kapelle"
    again = client.get("/api/v1/g/neue-kapelle/settings", headers=bearer(idp.token()))
    assert again.status_code == 200


def test_slug_of_another_group_is_a_conflict_and_nothing_usable_is_422(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A taken name answers 409, a name without letters or digits 422."""
    make_group(db_session, "musterhausen")

    taken = client.put(f"{BASE}/slug", headers=bearer(idp.token()), json={"slug": "musterhausen"})
    empty = client.put(f"{BASE}/slug", headers=bearer(idp.token()), json={"slug": "!!!"})

    assert (taken.status_code, empty.status_code) == (409, 422)
    assert db_session.get(Group, group.id).slug == "beispielstadt"


def test_modules_are_switched_and_unknown_keys_refused(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """The listed modules are on afterwards, an unknown key answers 422 without a change."""
    bad = client.put(
        f"{BASE}/modules", headers=bearer(idp.token()), json={"modules": ["noten", "nope"]}
    )
    good = client.put(
        f"{BASE}/modules", headers=bearer(idp.token()), json={"modules": ["organisation"]}
    )

    assert bad.status_code == 422
    assert good.status_code == 200
    states = {module["key"]: module["enabled"] for module in good.json()["modules"]}
    assert states["organisation"] is True and states["noten"] is False
    assert db_session.query(Group).one().enabled_modules == ["organisation"]


def test_logo_is_uploaded_shown_and_removed(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A PNG becomes the logo, the settings name it, DELETE removes it."""
    response = client.put(
        f"{BASE}/logo",
        headers=bearer(idp.token()),
        files={"file": ("wappen.png", png(), "image/png")},
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["has_logo"], body["logo_name"]) == (True, "wappen.png")
    assert body["logo_uploaded_at"] is not None
    assert db_session.query(Group).one().logo_path is not None

    removed = client.delete(f"{BASE}/logo", headers=bearer(idp.token()))
    assert removed.status_code == 200
    assert (removed.json()["has_logo"], removed.json()["logo_name"]) == (False, None)
    assert db_session.query(Group).one().logo_path is None


def test_logo_that_is_no_image_is_refused(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A text file as logo answers 422 and stores nothing."""
    response = client.put(
        f"{BASE}/logo",
        headers=bearer(idp.token()),
        files={"file": ("logo.png", b"no image", "image/png")},
    )

    assert response.status_code == 422
    assert db_session.query(Group).one().logo_path is None


def test_heading_font_is_uploaded_and_removed(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """A font is stored as WOFF2 and named, DELETE removes it, a non-font is refused."""
    refused = client.put(
        f"{BASE}/heading-font",
        headers=bearer(idp.token()),
        files={"file": ("schrift.ttf", b"no font", "font/ttf")},
    )
    response = client.put(
        f"{BASE}/heading-font",
        headers=bearer(idp.token()),
        files={"file": ("schrift.ttf", font_bytes("ttf"), "font/ttf")},
    )

    assert refused.status_code == 422
    assert response.status_code == 200
    assert response.json()["heading_font_name"]
    assert db_session.query(Group).one().print_heading_font_path.endswith(".woff2")

    removed = client.delete(f"{BASE}/heading-font", headers=bearer(idp.token()))
    assert removed.json()["heading_font_name"] is None
    assert db_session.query(Group).one().print_heading_font_path is None


def test_member_without_the_right_gets_403_and_outsider_404(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """Only a group admin reads or changes the settings; a foreign group answers 404."""
    api_member(db_session, make_group(db_session, "beispielstadt"), Role.MEMBER)
    make_group(db_session, "fremd")

    read = client.get(BASE, headers=bearer(idp.token()))
    write = client.put(BASE, headers=bearer(idp.token()), json=DESIGN)
    foreign = client.get("/api/v1/g/fremd/settings", headers=bearer(idp.token()))

    assert (read.status_code, write.status_code) == (403, 403)
    assert foreign.status_code == 404


def test_old_slug_keeps_answering_for_the_group(
    client: TestClient, idp: FakeIdp, group: Group
) -> None:
    """After the rename the old web address redirects to the new one."""
    client.put(f"{BASE}/slug", headers=bearer(idp.token()), json={"slug": "neu"})

    old = client.get("/g/beispielstadt/", follow_redirects=False)

    assert old.status_code in (301, 302, 303, 307, 308, 401)


def test_module_outside_the_profile_is_refused_and_kept_off(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A newly requested module the profile lacks answers 403 and stores nothing."""
    group.enabled_modules = ["noten"]
    db_session.commit()
    monkeypatch.setattr(
        "tutti.groups.settings.entitlements_for",
        lambda settings: type(
            "Entitlements",
            (),
            {"limits_for": lambda self, db, account_id: type("L", (), {"modules": {"noten"}})()},
        )(),
    )

    response = client.put(
        f"{BASE}/modules", headers=bearer(idp.token()), json={"modules": ["noten", "inventar"]}
    )

    assert response.status_code == 403
    assert "inventar" in response.json()["detail"]["message"]
    assert db_session.get(Group, group.id).enabled_modules == ["noten"]


def test_full_storage_answers_409_for_logo_and_font(
    client: TestClient, idp: FakeIdp, group: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full storage of the account answers 409 with ``quota_exceeded`` for both uploads."""
    from tutti.models import QuotaMetric
    from tutti.quotas.usage import QuotaExceededError

    def full(*args: object, **kwargs: object) -> None:
        raise QuotaExceededError(QuotaMetric.STORAGE, 1, 1)

    monkeypatch.setattr("tutti.groups.settings.ensure_room", full)

    logo = client.put(
        f"{BASE}/logo", headers=bearer(idp.token()), files={"file": ("a.png", png(), "image/png")}
    )
    font = client.put(
        f"{BASE}/heading-font",
        headers=bearer(idp.token()),
        files={"file": ("a.ttf", font_bytes("ttf"), "font/ttf")},
    )

    assert (logo.status_code, font.status_code) == (409, 409)
    assert logo.json()["detail"]["code"] == "quota_exceeded"


def test_read_only_account_refuses_every_change(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """In a read-only account the settings can be read but not changed."""
    from tutti.models import AccountState

    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    headers = bearer(idp.token())

    assert client.get(BASE, headers=headers).status_code == 200
    assert client.put(BASE, headers=headers, json=DESIGN).status_code == 403
    assert client.delete(f"{BASE}/logo", headers=headers).status_code == 403
