# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the edit mode of the overview page (#672): button, hint, page and its actions.

The real modules Noten and Inventar are on; tile keys ``scores`` and ``setlists`` (area "music")
come from the registry. Groups are invented.
"""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import CSRF_TOKEN, log_in
from tutti.config import Settings
from tutti.models import AccountState, Group, Membership, Role, User

BASE = "/g/beispiel"
EDIT = f"{BASE}/overview/edit"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a member with the editor role, so that several areas show up.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The member.
    """
    user = make_user(db_session, "Erika Beispiel")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def logged_in(client: TestClient, member: User, settings: Settings) -> TestClient:
    """Logs the member in.

    :param client: Test client.
    :param member: Member to log in as.
    :param settings: Settings of the app.
    :return: The logged-in client.
    """
    log_in(client, member, settings)
    return client


def tile_ids(html: str) -> list[str]:
    """Lists the tile keys of the edit page in page order.

    :param html: Page of the edit mode.
    :return: Tile keys, e.g. ``["scores", "setlists"]``.
    """
    return re.findall(r'<li id="tile-([\w-]+)"', html)


def act(client: TestClient, action: str, **form: str):
    """Posts one action of the edit mode without following the redirect.

    :param client: Logged-in client.
    :param action: Path below ``/overview/edit``.
    :param form: Form fields.
    :return: The response.
    """
    return client.post(f"{EDIT}/{action}", data=form, follow_redirects=False)


def stored(db_session: Session, user: User) -> object:
    """Reads the stored layout of the member from the database.

    :param db_session: Database session of the test.
    :param user: The member.
    :return: ``Membership.overview_prefs``.
    """
    db_session.expire_all()
    return db_session.query(Membership).filter_by(user_id=user.id).one().overview_prefs


def test_overview_offers_the_edit_mode_to_members(logged_in: TestClient) -> None:
    """A member sees the button, and no hint while nothing is hidden."""
    page = logged_in.get(BASE).text

    assert f'href="{EDIT}"' in page
    assert "ausgeblendet" not in page


def test_read_only_group_has_no_way_into_the_edit_mode(
    db_session: Session, logged_in: TestClient, group: Group
) -> None:
    """In a read-only account neither the button nor the hint link shows, the edit page is 403."""
    act(logged_in, "tile/visibility", tile="scores", hidden="true")
    group.account.state = AccountState.READ_ONLY
    db_session.commit()

    page = logged_in.get(BASE).text

    assert "1 Kachel ausgeblendet" in page
    assert f'href="{EDIT}"' not in page
    assert logged_in.get(EDIT).status_code == 403
    assert act(logged_in, "reset").status_code == 403


def test_app_admin_without_membership_has_no_button_and_no_edit_mode(
    db_session: Session, client: TestClient, settings: Settings, group: Group
) -> None:
    """The app admin who is no member has no layout: no button, edit mode answers 404."""
    admin = make_user(db_session, "Admin", is_admin=True)
    log_in(client, admin, settings)

    assert f'href="{EDIT}"' not in client.get(BASE).text
    assert client.get(EDIT).status_code == 404
    assert act(client, "reset").status_code == 404


def test_edit_page_lists_tiles_with_labelled_controls(logged_in: TestClient) -> None:
    """Every tile has move buttons with a speaking name; the first one cannot move up."""
    page = logged_in.get(EDIT).text

    assert re.search(r'id="tile-scores-up"[^>]*aria-label="[^"]+ nach oben"[^>]* disabled', page)
    assert re.search(r'id="tile-scores-down"(?![^>]* disabled)', page)
    assert 'role="switch"' in page
    assert f'hx-post="{EDIT}/reset"' in page
    assert 'name="csrf_token"' in page


def test_move_tile_changes_the_order(
    logged_in: TestClient, member: User, db_session: Session
) -> None:
    """Moving a tile down swaps it with its neighbour and the overview follows."""
    before = tile_ids(logged_in.get(EDIT).text)
    first = before[0]

    response = act(logged_in, "tile/move", tile=first, direction="down")

    assert response.status_code == 303
    assert response.headers["location"] == f"{EDIT}#tile-{first}"
    after = tile_ids(logged_in.get(EDIT).text)
    assert after[:2] == [before[1], before[0]]
    assert stored(db_session, member) is not None


def test_move_area_changes_the_order(logged_in: TestClient) -> None:
    """Moving an area down swaps it with the next one."""
    before = re.findall(
        r'<div class="nw-edit-area-head" id="area-([\w-]+)"', logged_in.get(EDIT).text
    )
    assert len(before) >= 2

    act(logged_in, "area/move", area=before[0], direction="down")

    after = re.findall(
        r'<div class="nw-edit-area-head" id="area-([\w-]+)"', logged_in.get(EDIT).text
    )
    assert after[:2] == [before[1], before[0]]


def test_hiding_a_tile_dims_it_in_edit_mode_and_hints_on_the_overview(
    logged_in: TestClient,
) -> None:
    """A hidden tile stays in the edit mode (dimmed, labelled) but leaves the overview."""
    act(logged_in, "tile/visibility", tile="scores", hidden="true")

    edit = logged_in.get(EDIT).text
    overview = logged_in.get(BASE).text

    assert "scores" in tile_ids(edit)
    assert re.search(r'<li id="tile-scores" class="nw-edit-tile nw-edit-tile-hidden"', edit)
    assert re.search(r'id="tile-scores-visible"[^>]*aria-checked="false"', edit)
    assert 'class="nw-overview-tile" href="/g/beispiel/scores"' not in overview
    assert "1 Kachel ausgeblendet" in overview
    assert f'<a href="{EDIT}">anpassen</a>' in overview


def test_showing_a_tile_again_removes_the_hint(logged_in: TestClient) -> None:
    """Switching the tile back on shows it and the hint goes."""
    act(logged_in, "tile/visibility", tile="scores", hidden="true")
    act(logged_in, "tile/visibility", tile="scores", hidden="false")

    assert "ausgeblendet" not in logged_in.get(BASE).text


def test_reset_restores_the_default(
    logged_in: TestClient, member: User, db_session: Session
) -> None:
    """Reset clears order and hidden tiles and the stored layout."""
    default = tile_ids(logged_in.get(EDIT).text)
    act(logged_in, "tile/move", tile=default[0], direction="down")
    act(logged_in, "tile/visibility", tile=default[1], hidden="true")

    response = act(logged_in, "reset")

    assert response.status_code == 303
    assert tile_ids(logged_in.get(EDIT).text) == default
    assert stored(db_session, member) is None
    assert "ausgeblendet" not in logged_in.get(BASE).text


@pytest.mark.parametrize(
    ("action", "form"),
    [
        ("tile/move", {"tile": "gibt-es-nicht", "direction": "up"}),
        ("tile/move", {"tile": "Kein Schlüssel!", "direction": "up"}),
        ("tile/visibility", {"tile": "gibt-es-nicht", "hidden": "true"}),
        ("area/move", {"area": "gibt-es-nicht", "direction": "down"}),
    ],
)
def test_unknown_key_is_404(logged_in: TestClient, action: str, form: dict[str, str]) -> None:
    """An unknown or malformed key answers 404."""
    assert act(logged_in, action, **form).status_code == 404


def test_bad_direction_is_rejected(logged_in: TestClient) -> None:
    """Only ``up`` and ``down`` are directions."""
    assert act(logged_in, "tile/move", tile="scores", direction="sideways").status_code == 422


def test_foreign_group_is_404(db_session: Session, logged_in: TestClient, member: User) -> None:
    """A member of one group cannot open or change the layout through another group."""
    make_group(db_session, "fremd", "Brassband Musterhausen")

    assert logged_in.get("/g/fremd/overview/edit").status_code == 404
    response = logged_in.post("/g/fremd/overview/edit/reset", follow_redirects=False)
    assert response.status_code == 404


def test_post_needs_the_csrf_token(logged_in: TestClient) -> None:
    """Without the token (header or field) the action is refused and nothing changes."""
    del logged_in.headers["X-CSRF-Token"]

    refused = logged_in.post(
        f"{EDIT}/tile/visibility", data={"tile": "scores", "hidden": "true"}, follow_redirects=False
    )
    assert refused.status_code == 403

    accepted = logged_in.post(
        f"{EDIT}/tile/visibility",
        data={"tile": "scores", "hidden": "true", "csrf_token": CSRF_TOKEN},
        follow_redirects=False,
    )
    assert accepted.status_code == 303


def test_customize_button_is_the_last_thing_on_the_overview(logged_in: TestClient) -> None:
    """The button sits below the last area and the hint about hidden tiles (#672)."""
    act(logged_in, "tile/visibility", tile="scores", hidden="true")
    page = logged_in.get(BASE).text

    button = page.index("nw-overview-foot")
    assert button > page.rindex('class="nw-overview-area"')
    assert button > page.index("1 Kachel ausgeblendet")
