# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the web pages of setlist templates and copies (#854).

Detail page: save as template, copy (planned, played, folder). Create form: the select of
templates and the notice for pieces that are gone. Admin page ``/g/{slug}/admin/setlist-templates``:
list, rename, delete. Rights: only whoever may edit setlists; foreign groups answer 404.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    add_piece_entry,
    make_group,
    make_score_set,
    make_user,
)
from tests.helpers import log_in
from tests.test_setlist_templates import filled_setlist, make_folder
from tutti.config import Settings
from tutti.models import (
    Group,
    Role,
    ScoreSet,
    Setlist,
    SetlistKind,
    SetlistStatus,
    SetlistTemplate,
    User,
)
from tutti.modules.noten.setlists.service import InvalidEntryError
from tutti.modules.noten.setlists.templates import save_as_template

ADMIN = "/g/beispiel/admin/setlist-templates"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def editor(db_session: Session, group: Group, client: TestClient, settings: Settings) -> User:
    """Creates an editor of the group and logs them in.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :param client: Test client.
    :param settings: Settings of the app.
    :return: The editor.
    """
    user = make_user(db_session, "Edda")
    add_member(db_session, group, user, Role.EDITOR)
    log_in(client, user, settings)
    return user


def post(client: TestClient, path: str, **data: str):
    """Posts a form without following the redirect.

    :param client: Test client.
    :param path: Path to post to.
    :param data: Form fields.
    :return: The response.
    """
    return client.post(path, data=data, follow_redirects=False)


def templates_of(db: Session, group: Group) -> list[SetlistTemplate]:
    """Reads the templates of a group by name.

    :param db: Database session.
    :param group: The group.
    :return: The templates.
    """
    db.expire_all()
    return list(
        db.scalars(
            select(SetlistTemplate)
            .where(SetlistTemplate.group_id == group.id)
            .order_by(SetlistTemplate.name)
        )
    )


def test_detail_page_offers_the_buttons_only_to_editors(
    client: TestClient, db_session: Session, group: Group, editor: User, settings: Settings
) -> None:
    setlist = filled_setlist(db_session, group)

    page = client.get(f"/g/beispiel/setlists/{setlist.id}")
    assert "Als Vorlage speichern" in page.text
    assert 'id="copy-modal"' in page.text
    assert "Kopie von Konzert" in page.text

    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)
    page = client.get(f"/g/beispiel/setlists/{setlist.id}")
    assert page.status_code == 200
    assert "Als Vorlage speichern" not in page.text


def test_save_as_template_from_a_setlist_and_a_played_one(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    setlist = filled_setlist(db_session, group)
    played = filled_setlist(db_session, group, "Gespielt")
    played.status = SetlistStatus.PLAYED
    db_session.commit()

    first = post(client, f"/g/beispiel/setlists/{setlist.id}/save-template", name=" Konzert Std ")
    second = post(client, f"/g/beispiel/setlists/{played.id}/save-template", name="Aus Gespielt")

    assert first.status_code == second.status_code == 303
    assert first.headers["location"] == f"/g/beispiel/setlists/{setlist.id}"
    assert [(t.name, len(t.entries)) for t in templates_of(db_session, group)] == [
        ("Aus Gespielt", 3),
        ("Konzert Std", 3),
    ]


def test_duplicate_template_name_comes_back_as_a_toast(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    setlist = filled_setlist(db_session, group)
    path = f"/g/beispiel/setlists/{setlist.id}/save-template"
    post(client, path, name="Vorlage")

    response = post(client, path, name="vorlage")

    assert response.status_code == 303
    assert len(templates_of(db_session, group)) == 1
    page = client.get(f"/g/beispiel/setlists/{setlist.id}")
    assert "Es gibt schon eine Vorlage mit diesem Namen." in page.text
    assert 'data-field="name"' in page.text


def test_folder_can_be_saved_as_a_folder_template(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    folder = make_folder(db_session, group)
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Alte Kameraden"))

    post(client, f"/g/beispiel/setlists/{folder.id}/save-template", name="Märsche")

    assert [(t.kind, t.name) for t in templates_of(db_session, group)] == [
        (SetlistKind.REPERTOIRE, "Märsche")
    ]


def test_copy_of_a_played_setlist_is_planned_with_date_and_place(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    original = filled_setlist(db_session, group)
    original.status = SetlistStatus.PLAYED
    db_session.commit()

    response = post(
        client,
        f"/g/beispiel/setlists/{original.id}/copy",
        name="Herbstkonzert",
        event_date="2027-10-02",
        location="Stadthalle",
    )

    assert response.status_code == 303
    copy = db_session.scalars(select(Setlist).where(Setlist.name == "Herbstkonzert")).one()
    assert response.headers["location"] == f"/g/beispiel/setlists/{copy.id}"
    assert copy.status == SetlistStatus.PLANNED
    assert (copy.event_date, copy.location) == (date(2027, 10, 2), "Stadthalle")
    assert len(copy.entries) == 3
    assert original.status == SetlistStatus.PLAYED


def test_copy_without_name_uses_the_default_and_a_folder_takes_only_the_name(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    folder = make_folder(db_session, group)
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Alte Kameraden"))

    page = client.get(f"/g/beispiel/setlists/{folder.id}")
    assert 'name="event_date"' not in page.text

    post(client, f"/g/beispiel/setlists/{folder.id}/copy", name="", event_date="2027-01-01")

    copy = db_session.scalars(select(Setlist).where(Setlist.name == "Kopie von Marschmappe")).one()
    assert copy.kind == SetlistKind.REPERTOIRE and copy.event_date is None
    assert len(copy.entries) == 1


def test_copy_with_a_too_long_name_shows_a_message_and_copies_nothing(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    original = filled_setlist(db_session, group)

    response = post(client, f"/g/beispiel/setlists/{original.id}/copy", name="y" * 101)

    assert response.status_code == 303
    assert response.headers["location"] == f"/g/beispiel/setlists/{original.id}"
    assert db_session.scalars(select(Setlist).where(Setlist.name.like("yyy%"))).first() is None


def test_create_form_lists_only_templates_of_the_matching_kind(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    assert 'name="template_id"' not in client.get("/g/beispiel/setlists/new").text
    assert 'name="template_id"' not in client.get("/g/beispiel/repertoire/new").text
    save_as_template(db_session, filled_setlist(db_session, group), "Konzertvorlage")
    save_as_template(db_session, make_folder(db_session, group), "Mappenvorlage")
    db_session.commit()

    setlist_form = client.get("/g/beispiel/setlists/new").text
    folder_form = client.get("/g/beispiel/repertoire/new").text

    assert "Konzertvorlage" in setlist_form and "Mappenvorlage" not in setlist_form
    assert "Mappenvorlage" in folder_form and "Konzertvorlage" not in folder_form


def test_create_from_template_takes_entries_and_names_dropped_pieces(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    setlist = filled_setlist(db_session, group)
    template = save_as_template(db_session, setlist, "Vorlage")
    db_session.commit()
    gone = next(e for e in template.entries if e.title == "Böhmischer Traum")
    db_session.delete(setlist.entries[-1])
    db_session.flush()
    db_session.delete(db_session.get(ScoreSet, gone.score_set_id))
    db_session.commit()

    response = post(
        client,
        "/g/beispiel/setlists",
        name="Neu",
        template_id=str(template.id),
        kind="event",
    )

    assert response.status_code == 303
    new = db_session.scalars(select(Setlist).where(Setlist.name == "Neu")).one()
    assert [e.text or e.score_set.piece.title for e in new.entries] == ["Teil 1", "Alpenglühen"]
    page = client.get(response.headers["location"])
    assert "Diese Stücke gibt es nicht mehr und fehlen deshalb: Böhmischer Traum" in page.text


def test_a_piece_deleted_at_this_moment_is_told(
    client: TestClient,
    db_session: Session,
    group: Group,
    editor: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Creating from a template answers 422, a copy leads back with a toast; nothing is made."""
    setlist = filled_setlist(db_session, group)
    template = save_as_template(db_session, setlist, "Vorlage")
    db_session.commit()

    def refuse(*_args: object) -> None:
        """Stands in for the save that finds the piece gone."""
        raise InvalidEntryError("Ein Stück ist nicht mehr vorhanden.")

    monkeypatch.setattr("tutti.modules.noten.setlists.templates.replace_entries", refuse)
    created = post(
        client, "/g/beispiel/setlists", name="Neu", template_id=str(template.id), kind="event"
    )
    copied = post(client, f"/g/beispiel/setlists/{setlist.id}/copy", name="Kopie")

    assert created.status_code == 422
    assert copied.headers["location"] == f"/g/beispiel/setlists/{setlist.id}"
    assert "Ein Stück ist nicht mehr vorhanden." in client.get(copied.headers["location"]).text
    assert db_session.scalars(select(Setlist.id)).all() == [setlist.id]


def test_create_with_wrong_or_foreign_template_is_422(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    folder_template = save_as_template(db_session, make_folder(db_session, group), "Mappe")
    other = make_group(db_session, "fremd", "Musterhausen")
    foreign = save_as_template(db_session, make_folder(db_session, other), "Fremd")
    db_session.commit()

    wrong_kind = post(client, "/g/beispiel/setlists", name="X", template_id=str(folder_template.id))
    foreign_one = post(client, "/g/beispiel/setlists", name="X", template_id=str(foreign.id))

    assert wrong_kind.status_code == foreign_one.status_code == 422
    assert db_session.scalars(select(Setlist).where(Setlist.name == "X")).first() is None


def test_admin_page_lists_both_kinds_with_their_counts_and_an_empty_state(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    empty = client.get(ADMIN)
    assert empty.status_code == 200
    assert "Als Vorlage speichern" in empty.text

    save_as_template(db_session, filled_setlist(db_session, group), "Konzertvorlage")
    save_as_template(db_session, make_folder(db_session, group), "Mappenvorlage")
    db_session.commit()
    page = client.get(ADMIN)

    assert "Konzertvorlage" in page.text and "Mappenvorlage" in page.text
    assert "3 Einträge" in page.text and "0 Einträge" in page.text
    assert page.text.index("Vorlagen für Setlists") < page.text.index("Vorlagen für Mappen")


def test_admin_renames_and_deletes(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    template = save_as_template(db_session, filled_setlist(db_session, group), "Alt")
    other = save_as_template(db_session, make_folder(db_session, group), "Zweite")
    db_session.commit()

    assert post(client, f"{ADMIN}/{template.id}", name=" Neu ").status_code == 303
    assert [t.name for t in templates_of(db_session, group)] == ["Neu", "Zweite"]
    # The name is only unique within the kind: the folder template may take it
    post(client, f"{ADMIN}/{other.id}", name="neu")
    assert [t.name for t in templates_of(db_session, group)] == ["Neu", "neu"]

    deleted = post(client, f"{ADMIN}/{template.id}/delete")
    assert deleted.status_code == 303
    assert [t.name for t in templates_of(db_session, group)] == ["neu"]


def test_admin_refuses_a_taken_name_within_the_kind(
    client: TestClient, db_session: Session, group: Group, editor: User
) -> None:
    save_as_template(db_session, filled_setlist(db_session, group), "Eins")
    second = save_as_template(db_session, filled_setlist(db_session, group, "Zwei"), "Zwei")
    db_session.commit()

    post(client, f"{ADMIN}/{second.id}", name="EINS")

    assert [t.name for t in templates_of(db_session, group)] == ["Eins", "Zwei"]
    assert "Es gibt schon eine Vorlage mit diesem Namen." in client.get(ADMIN).text


def test_members_and_foreign_groups_are_turned_away(
    client: TestClient, db_session: Session, group: Group, settings: Settings
) -> None:
    setlist = filled_setlist(db_session, group)
    template = save_as_template(db_session, setlist, "Vorlage")
    other = make_group(db_session, "fremd", "Musterhausen")
    foreign = save_as_template(db_session, make_folder(db_session, other), "Fremd")
    db_session.commit()
    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    assert client.get(ADMIN).status_code == 403
    assert post(client, f"{ADMIN}/{template.id}", name="X").status_code == 403
    assert post(client, f"{ADMIN}/{template.id}/delete").status_code == 403
    assert post(client, f"/g/beispiel/setlists/{setlist.id}/copy", name="X").status_code == 403
    assert (
        post(client, f"/g/beispiel/setlists/{setlist.id}/save-template", name="X").status_code
        == 403
    )

    editor = make_user(db_session, "Edda")
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)
    assert post(client, f"{ADMIN}/{foreign.id}", name="X").status_code == 404
    assert post(client, f"{ADMIN}/{foreign.id}/delete").status_code == 404
