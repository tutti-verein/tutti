# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of the start page "Für mich" (#1365): the page itself and its edit mode.

The real modules Noten, Inventar and Organisation are on; the member has the blocks ``tasks``,
``shifts``, ``receipts`` and ``folder``. Groups are invented.
"""

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_project, make_setlist, make_task, make_user
from tests.helpers import CSRF_TOKEN, log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import AccountState, Group, Membership, Role, User

BASE = "/g/beispiel"
EDIT = f"{BASE}/overview/edit"
# Every block a Notenwart with the modules of the tests has, in the usual order
ALL_BLOCKS = ["tasks", "shifts", "part-requests", "receipts", "my-part-requests", "folder"]


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar", "organisation"]
    db_session.commit()
    return created


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a member with the editor role, so that several blocks show up.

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


def block_ids(html: str) -> list[str]:
    """Lists the block keys of the edit page in page order.

    :param html: Page of the edit mode.
    :return: Keys, e.g. ``["tasks", "shifts"]``.
    """
    return re.findall(r'<li id="block-([\w-]+)"', html)


def shown_blocks(html: str) -> list[str]:
    """Lists the block keys of the start page in page order.

    :param html: Start page of the group.
    :return: Keys of the blocks with an entry.
    """
    return re.findall(r'aria-labelledby="home-([\w-]+)"', html)


def act(client: TestClient, action: str, **form: str) -> Response:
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
    :return: ``Membership.home_prefs``.
    """
    db_session.expire_all()
    return db_session.query(Membership).filter_by(user_id=user.id).one().home_prefs


@pytest.fixture
def open_things(db_session: Session, group: Group, member: User) -> None:
    """Gives the member six tasks, the first overdue, and a repertoire for the folder.

    :param db_session: Database session of the test.
    :param group: The group.
    :param member: The member.
    """
    own = db_session.query(Membership).filter_by(user_id=member.id).one()
    project = make_project(db_session, group, "Sommerfest")
    for number in range(6):
        due = today() + timedelta(days=number - 1)
        make_task(
            db_session, project, f"Aufgabe {number}", assignee_membership_id=own.id, due_on=due
        )
    make_setlist(db_session, group, "Maikonzert", event_date=today() + timedelta(days=9))


# --- Start page -----------------------------------------------------------------------------------


def test_start_page_shows_the_open_things_with_links(
    logged_in: TestClient, open_things: None
) -> None:
    """Five entries, the number of all, the overdue marked, links to the page of the module."""
    page = logged_in.get(BASE).text

    assert "<title>Für mich" in page
    assert shown_blocks(page) == ["tasks", "folder"]
    assert [f"Aufgabe {number}" in page for number in range(6)] == [True] * 5 + [False]
    assert page.count("überfällig</span>") == 1
    assert 'href="/g/beispiel/organisation/mine#task-' in page
    assert re.search(r'href="/g/beispiel/mine/tasks">\s*1 weiterer Eintrag und die ganze', page)
    assert re.search(r'<span>Aufgaben</span> <span class="nw-badge">6</span>', page)
    # The folder asks for nothing, so its heading has no number
    assert re.search(r"<span>Meine Mappe</span></h2>", page)
    assert "Für dich ist gerade nichts offen." not in page


def test_start_page_without_anything_open_is_friendly(
    db_session: Session, logged_in: TestClient, group: Group, member: User
) -> None:
    """Nothing open is good news; without any module of one's own the page explains itself."""
    page = logged_in.get(BASE).text
    assert "Für dich ist gerade nichts offen." in page and shown_blocks(page) == []
    assert "nw-overview-tile" not in page

    group.enabled_modules = []
    db_session.commit()
    page = logged_in.get(BASE).text
    assert "Hier gibt es noch nichts zu tun." in page
    assert f'href="{EDIT}"' not in page


def test_sidebar_has_one_entry_for_the_start_page_with_the_own_pages_below(
    logged_in: TestClient,
) -> None:
    """ "Für mich" is the start page, its pages stand below, there is no second entry."""
    page = logged_in.get(BASE).text
    nav = page[page.index('aria-label="Bereiche der Gruppe"') :]
    nav = nav[: nav.index("</nav>")]

    assert re.findall(r'<span class="nw-side-label">(Für mich|Meine Mappe)</span>', nav) == [
        "Für mich",
        "Meine Mappe",
    ]
    assert re.search(r'href="/g/beispiel"[^>]*aria-current="page"', nav)
    assert "Startseite" not in nav
    assert nav.index('href="/g/beispiel/folder"') < nav.index('href="/g/beispiel/music"')


def test_app_admin_without_membership_gets_the_areas_of_the_group(
    db_session: Session, client: TestClient, settings: Settings, group: Group
) -> None:
    """The app admin who is no member has no own things: areas instead, no edit mode."""
    log_in(client, make_user(db_session, "Admin", is_admin=True), settings)
    page = client.get(BASE).text

    tiles = re.findall(r'<a class="nw-overview-tile" href="([^"]+)"', page)
    assert "/g/beispiel/music" in tiles and "/g/beispiel/organisation" in tiles
    assert tiles[-1] == "/g/beispiel/admin/members"
    assert "Du bist kein Mitglied" in page and shown_blocks(page) == []
    assert 'title="Startseite"' in page and 'title="Für mich"' not in page
    assert f'href="{EDIT}"' not in page
    assert client.get(EDIT).status_code == 404
    assert act(client, "reset").status_code == 404


# --- Edit mode ------------------------------------------------------------------------------------


def test_read_only_group_has_no_way_into_the_edit_mode(
    db_session: Session, logged_in: TestClient, group: Group
) -> None:
    """In a read-only account neither the button nor the hint link shows, the edit page is 403."""
    act(logged_in, "block/visibility", block="tasks", hidden="true")
    group.account.state = AccountState.READ_ONLY
    db_session.commit()

    page = logged_in.get(BASE).text

    assert "1 Block ausgeblendet" in page
    assert f'href="{EDIT}"' not in page
    assert logged_in.get(EDIT).status_code == 403
    assert act(logged_in, "reset").status_code == 403


def test_edit_page_lists_all_blocks_with_labelled_controls(logged_in: TestClient) -> None:
    """Also the empty blocks are listed; every one has buttons with a speaking name."""
    page = logged_in.get(EDIT).text

    assert block_ids(page) == ALL_BLOCKS
    assert re.search(r'id="block-tasks-up"[^>]*aria-label="Aufgaben nach oben"[^>]* disabled', page)
    assert re.search(r'id="block-tasks-down"(?![^>]* disabled)', page)
    assert re.search(r'id="block-folder-down"[^>]* disabled', page)
    assert 'role="switch"' in page
    assert f'hx-post="{EDIT}/reset"' in page
    assert 'name="csrf_token"' in page


def test_moving_a_block_changes_the_start_page(
    logged_in: TestClient, member: User, db_session: Session, open_things: None
) -> None:
    """The edit page jumps back to the moved block and the start page follows the order."""
    for _step in ALL_BLOCKS[:-1]:
        response = act(logged_in, "block/move", block="folder", direction="up")

    assert response.status_code == 303
    assert response.headers["location"] == f"{EDIT}#block-folder"
    assert block_ids(logged_in.get(EDIT).text) == ["folder", *ALL_BLOCKS[:-1]]
    assert shown_blocks(logged_in.get(BASE).text) == ["folder", "tasks"]
    assert stored(db_session, member) is not None


def test_hiding_dims_the_block_and_hints_on_the_start_page(
    logged_in: TestClient, open_things: None
) -> None:
    """A hidden block stays in the edit mode but leaves the page; showing it again undoes it."""
    act(logged_in, "block/visibility", block="tasks", hidden="true")
    edit, page = logged_in.get(EDIT).text, logged_in.get(BASE).text

    assert re.search(r'<li id="block-tasks" class="nw-edit-tile nw-edit-tile-hidden"', edit)
    assert re.search(r'id="block-tasks-visible"[^>]*aria-checked="false"', edit)
    assert shown_blocks(page) == ["folder"]
    assert "1 Block ausgeblendet" in page
    assert f'<a href="{EDIT}">anpassen</a>' in page
    # The way into the edit mode is the last thing on the page (#672)
    assert page.index("nw-overview-foot") > page.index("1 Block ausgeblendet")

    # With the rest hidden too, the page does not claim that nothing at all is open
    act(logged_in, "block/visibility", block="folder", hidden="true")
    empty = logged_in.get(BASE).text
    assert "In den eingeblendeten Blöcken ist gerade nichts offen." in empty
    assert "Für dich ist gerade nichts offen." not in empty
    act(logged_in, "block/visibility", block="folder", hidden="false")

    act(logged_in, "block/visibility", block="tasks", hidden="false")
    assert "ausgeblendet" not in logged_in.get(BASE).text


def test_reset_restores_the_default(
    logged_in: TestClient, member: User, db_session: Session
) -> None:
    """Reset clears order and hidden blocks and the stored layout."""
    default = block_ids(logged_in.get(EDIT).text)
    act(logged_in, "block/move", block="tasks", direction="down")
    act(logged_in, "block/visibility", block="folder", hidden="true")

    response = act(logged_in, "reset")

    assert response.status_code == 303
    assert block_ids(logged_in.get(EDIT).text) == default
    assert stored(db_session, member) is None


@pytest.mark.parametrize(
    ("action", "form", "status"),
    [
        ("block/move", {"block": "gibt-es-nicht", "direction": "up"}, 404),
        ("block/move", {"block": "Kein Schlüssel!", "direction": "up"}, 404),
        ("block/visibility", {"block": "signatures", "hidden": "true"}, 404),
        ("block/move", {"block": "tasks", "direction": "sideways"}, 422),
        # The tiles of the modules had an edit mode until 28.12.2026
        ("tile/move", {"tile": "scores", "direction": "up"}, 404),
    ],
)
def test_wrong_input_is_refused(
    logged_in: TestClient, action: str, form: dict[str, str], status: int
) -> None:
    """An unknown block, one of a module that is off, a wrong direction and the old routes."""
    assert act(logged_in, action, **form).status_code == status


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
        f"{EDIT}/block/visibility",
        data={"block": "tasks", "hidden": "true"},
        follow_redirects=False,
    )
    assert refused.status_code == 403

    accepted = logged_in.post(
        f"{EDIT}/block/visibility",
        data={"block": "tasks", "hidden": "true", "csrf_token": CSRF_TOKEN},
        follow_redirects=False,
    )
    assert accepted.status_code == 303
