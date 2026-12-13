# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the administration areas (U4): navigation by role, old addresses, pages."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Group, Instrument, MemberInstrument, Role, User

REPOSITORY_ROOT = Path(__file__).parent.parent


@pytest.fixture
def beispiel(db_session: Session) -> Group:
    """Creates the group ``beispiel`` that the tests of this module work in.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def as_member(
    client: TestClient,
    settings: Settings,
    db: Session,
    group: Group,
    role: Role,
    *,
    is_admin: bool = False,
) -> User:
    """Creates a user with the given role in the group and logs the client in as them.

    :param client: Test client to log in.
    :param settings: Settings of the app under test.
    :param db: Database session of the test.
    :param group: Group the user joins.
    :param role: Role in the group.
    :param is_admin: Whether the user is also an app admin.
    :return: The logged-in user.
    """
    user = make_user(db, is_admin=is_admin)
    add_member(db, group, user, role)
    log_in(client, user, settings)
    return user


def test_member_sees_no_administration(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """A plain member gets no menu entry and is turned away from every section."""
    as_member(client, settings, db_session, beispiel, Role.MEMBER)

    page = client.get("/g/beispiel").text

    assert 'href="/g/beispiel/admin/settings"' not in page
    assert 'href="/admin' not in page
    for section in ("settings", "members", "instruments"):
        assert client.get(f"/g/beispiel/admin/{section}").status_code == 403
    assert client.get("/g/beispiel/admin").status_code == 403


def test_editor_sees_the_administration_of_the_group_only(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """The editor reaches the group administration, the app administration stays closed."""
    as_member(client, settings, db_session, beispiel, Role.EDITOR)

    page = client.get("/g/beispiel").text

    assert 'href="/g/beispiel/admin/settings"' in page
    assert 'href="/admin' not in page
    assert client.get("/g/beispiel/admin/settings").status_code == 200
    assert client.get("/admin/groups").status_code == 403
    assert client.get("/admin/instruments").status_code == 403


def test_app_admin_who_is_a_plain_member_runs_the_group_as_well(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """The admin groups of the IdP give every right inside a group, whatever role is stored."""
    as_member(client, settings, db_session, beispiel, Role.MEMBER, is_admin=True)

    page = client.get("/g/beispiel").text

    assert 'href="/admin?from=beispiel"' in page
    assert 'href="/g/beispiel/admin/settings"' in page
    assert client.get("/admin/groups").status_code == 200
    assert client.get("/g/beispiel/admin/settings").status_code == 200


def test_entry_points_lead_to_the_first_section(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """``/g/{slug}/admin`` opens the settings, ``/admin`` the general page."""
    as_member(client, settings, db_session, beispiel, Role.EDITOR, is_admin=True)

    group_entry = client.get("/g/beispiel/admin", follow_redirects=False)
    app_entry = client.get("/admin", follow_redirects=False)

    assert group_entry.headers["location"] == "/g/beispiel/admin/settings"
    assert app_entry.headers["location"] == "/admin/general"


def test_app_administration_leads_back_to_the_group_it_was_opened_from(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """The sidebar of the app administration starts with the way back to the group (#475)."""
    as_member(client, settings, db_session, beispiel, Role.MEMBER, is_admin=True)

    entry = client.get("/admin?from=beispiel", follow_redirects=False)
    page = client.get("/admin/general").text
    back = client.get("/admin/back", follow_redirects=False)

    assert entry.headers["location"] == "/admin/general"
    assert '<a href="/admin/back" title="Zurück zur Gruppe">' in page
    assert "nw-adminband" not in page
    assert back.status_code == 303
    assert back.headers["location"] == "/g/beispiel"


@pytest.mark.parametrize("entry", ["/admin", "/admin?from=gibt-es-nicht"])
def test_app_administration_without_a_group_leads_back_to_the_start_page(
    entry: str, client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """Opened outside a group, or naming an unknown one, the way back forgets any earlier group.

    :param entry: Address the app administration is opened with.
    """
    as_member(client, settings, db_session, beispiel, Role.MEMBER, is_admin=True)
    client.get("/admin?from=beispiel")

    client.get(entry)
    page = client.get("/admin/general").text
    back = client.get("/admin/back", follow_redirects=False)

    assert '<a href="/admin/back" title="Zurück zur Startseite">' in page
    assert back.headers["location"] == "/"


@pytest.mark.parametrize(
    ("section", "location"),
    [("instruments", "/admin/instruments"), ("../evil", "/admin/general"), ("", "/admin/general")],
)
def test_entry_opens_a_named_section_only(
    section: str,
    location: str,
    client: TestClient,
    settings: Settings,
    db_session: Session,
    beispiel,
) -> None:
    """``next`` opens a section of the app administration, anything else the general page.

    :param section: Value of ``next``.
    :param location: Expected target of the redirect.
    """
    as_member(client, settings, db_session, beispiel, Role.MEMBER, is_admin=True)

    entry = client.get(f"/admin?from=beispiel&next={section}", follow_redirects=False)

    assert entry.headers["location"] == location
    assert client.get("/admin/back", follow_redirects=False).headers["location"] == "/g/beispiel"


def test_hint_on_the_instruments_page_keeps_the_group(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """The link to the global instrument list passes the group, the way back finds it again."""
    as_member(client, settings, db_session, beispiel, Role.MEMBER, is_admin=True)

    page = client.get("/g/beispiel/admin/instruments").text

    assert 'href="/admin?from=beispiel&amp;next=instruments"' in page


def test_way_back_ignores_a_group_deleted_meanwhile(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """A group that is gone since sends the admin to the start page instead of a 404."""
    other = make_group(db_session, "weg")
    as_member(client, settings, db_session, beispiel, Role.MEMBER, is_admin=True)
    client.get("/admin?from=weg")
    db_session.delete(other)
    db_session.flush()

    back = client.get("/admin/back", follow_redirects=False)
    page = client.get("/admin/general").text

    assert back.headers["location"] == "/"
    assert 'title="Zurück zur Startseite"' in page


def test_way_back_is_closed_to_members(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """The way back belongs to the app administration and stays closed to everyone else."""
    as_member(client, settings, db_session, beispiel, Role.EDITOR)

    assert client.get("/admin/back", follow_redirects=False).status_code == 403


def test_group_administration_has_no_band_above_the_content(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """The way back stands in the sidebar only, the band above the content is gone (#475)."""
    as_member(client, settings, db_session, beispiel, Role.EDITOR)

    page = client.get("/g/beispiel/admin/members").text

    assert page.count('title="Zurück zur Gruppe"') == 1
    assert "nw-adminband" not in page


@pytest.mark.parametrize("section", ["settings", "members", "instruments"])
def test_former_addresses_redirect_to_the_administration(
    section: str, client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """Bookmarks to the old pages keep working.

    :param section: Last part of the former path.
    """
    as_member(client, settings, db_session, beispiel, Role.EDITOR)

    response = client.get(f"/g/beispiel/{section}", follow_redirects=False)

    assert response.status_code == 307
    assert response.headers["location"] == f"/g/beispiel/admin/{section}"


def test_former_address_of_the_new_group_form_redirects(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The old form address leads app admins to the app administration."""
    log_in(client, make_user(db_session, is_admin=True), settings)

    response = client.get("/groups/new", follow_redirects=False)

    assert response.status_code == 307
    assert response.headers["location"] == "/admin/groups/new"


def test_sidebar_marks_the_active_admin_section(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """Each section is a link in the sidebar, the current one carries ``aria-current``."""
    as_member(client, settings, db_session, beispiel, Role.EDITOR)

    page = client.get("/g/beispiel/admin/members").text

    assert '<a href="/g/beispiel/admin/members" title="Mitglieder" aria-current="page">' in page
    assert '<a href="/g/beispiel/admin/settings" title="Allgemein">' in page
    assert '<a href="/g/beispiel/admin/instruments" title="Instrumente &amp; Stimmen">' in page
    assert "Zurück zur Gruppe" in page


def test_settings_show_the_slug_read_only_and_a_print_preview(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """The short name cannot be edited, the frame shows the print head of the group."""
    as_member(client, settings, db_session, beispiel, Role.EDITOR)

    page = client.get("/g/beispiel/admin/settings").text
    preview = client.get("/g/beispiel/admin/settings/preview")

    assert 'id="slug" value="beispiel" readonly' in page
    # Only the rename modal has a slug field; the settings form does not submit the readonly one
    assert page.count('name="slug"') == 1 and 'id="rename-slug-modal"' in page
    assert "/g/neuer-kurzname/" in page
    assert 'src="/g/beispiel/admin/settings/preview"' in page
    assert preview.status_code == 200
    assert "/g/beispiel/design.css" in preview.text
    assert "data-print-base" in preview.text and "data-print>" not in preview.text
    assert "Beispiel" in preview.text


def test_members_page_lists_instruments_and_role_forms(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """Every member gets a role form and a remove button, nothing is locked by the IdP."""
    editor = as_member(client, settings, db_session, beispiel, Role.EDITOR)
    local = make_user(db_session, "Lena")
    local_membership = add_member(db_session, beispiel, local, Role.MEMBER)
    tuba = db_session.query(Instrument).filter_by(name="Tuba").one()
    db_session.add(
        MemberInstrument(membership_id=local_membership.id, instrument_id=tuba.id, part="2")
    )
    db_session.commit()

    page = client.get("/g/beispiel/admin/members").text

    assert editor.display_name in page
    assert "Tuba 2" in page
    assert "bi-lock-fill" not in page
    assert f"/members/{local_membership.id}/roles" in page
    assert f"/members/{local_membership.id}/remove" in page
    assert "OIDC-Gruppe" not in page


def test_editor_sees_instruments_without_rename_and_delete(
    client: TestClient, settings: Settings, db_session: Session, beispiel
) -> None:
    """Editors add instruments and synonyms, a note points to the app administration."""
    as_member(client, settings, db_session, beispiel, Role.EDITOR)

    page = client.get("/g/beispiel/admin/instruments").text

    assert "/g/beispiel/admin/instruments/" in page
    assert "/rename" not in page
    assert "/delete" not in page
    assert "übernimmt der App-Admin" in page


def test_app_admin_manages_instruments_in_the_app_administration(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The app administration offers renaming and deleting, with paths outside of any group."""
    log_in(client, make_user(db_session, is_admin=True), settings)

    page = client.get("/admin/instruments").text

    assert "/admin/instruments/" in page
    assert "/rename" in page
    assert "/delete" in page
    assert "App-Verwaltung" in page


def test_app_administration_lists_every_group(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """One instance per club: the app admin sees every group, also without membership."""
    own = make_group(db_session, "eigene", "Eigene Gruppe")
    make_group(db_session, "fremde", "Fremde Gruppe")
    admin = make_user(db_session, is_admin=True)
    add_member(db_session, own, admin, Role.MEMBER)
    log_in(client, admin, settings)

    page = client.get("/admin/groups").text

    assert "Eigene Gruppe" in page
    assert "Fremde Gruppe" in page


def test_new_group_form_asks_for_nothing_at_the_identity_provider(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The board takes members in, the form names no group to create at the IdP."""
    log_in(client, make_user(db_session, is_admin=True), settings)

    page = client.get("/admin/groups/new").text

    assert "Mitgliederseite" in page
    assert "-editor" not in page


def test_admin_forms_cannot_widen_the_page_on_phones() -> None:
    """A file field in a growing column fills it, and a color swatch keeps its own outline (#60)."""
    css = (REPOSITORY_ROOT / "src/tutti/static/css/layout.css").read_text()

    assert ".nw-inline .nw-grow .form-control { width: 100%;" in css
    assert ".form-control-color::-webkit-color-swatch { border: 1px solid" in css
