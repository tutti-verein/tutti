# SPDX-License-Identifier: AGPL-3.0-or-later
# ruff: noqa: F401, F811
"""Tests for setlist and folder templates and for copies of setlists (#854).

Service: saving, applying (deleted pieces dropped and reported, a folder takes each piece once),
kind rules and copies. API: all routes, rights, foreign groups, duplicate names. History: the
origin of a new setlist. Export: the tables and the account import.
"""

import uuid
import zipfile
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import (
    add_heading_entry,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
)
from tests.test_api_noten import BASE, auth, editor, group, idp, member
from tutti.config import Settings
from tutti.groups.account_export import _group_data
from tutti.history.service import record_event  # noqa: F401
from tutti.models import (
    Group,
    ObjectEvent,
    ScoreSet,
    Setlist,
    SetlistKind,
    SetlistSortMode,
    SetlistStatus,
    SetlistTemplate,
    SetlistTemplateEntry,
    User,
)
from tutti.modules.noten.export_tables import noten_tables
from tutti.modules.noten.setlists.history import SETLIST_KIND, present_setlist_event
from tutti.modules.noten.setlists.templates import (
    TemplateError,
    TemplateNameTakenError,
    apply_template,
    copy_setlist,
    delete_template,
    list_templates,
    rename_template,
    save_as_template,
)
from tutti.modules.noten.transfer import _import_setlist_templates


def make_folder(db: Session, group: Group, name: str = "Marschmappe") -> Setlist:
    """Creates an empty repertoire folder.

    :param db: Database session, committed at the end.
    :param group: Group of the folder.
    :param name: Name of the folder.
    :return: The folder.
    """
    folder = Setlist(group_id=group.id, name=name, kind=SetlistKind.REPERTOIRE)
    db.add(folder)
    db.commit()
    return folder


def filled_setlist(db: Session, group: Group, name: str = "Konzert") -> Setlist:
    """Creates a setlist with a heading and two pieces.

    :param db: Database session.
    :param group: Group of the setlist.
    :param name: Name of the setlist.
    :return: The setlist.
    """
    setlist = make_setlist(db, group, name, location="Festhalle", event_date=date(2027, 5, 1))
    add_heading_entry(db, setlist, "Teil 1")
    add_piece_entry(db, setlist, make_score_set(db, group, "Alpenglühen"))
    add_piece_entry(db, setlist, make_score_set(db, group, "Böhmischer Traum"))
    return setlist


def created_event(db: Session, setlist_id: uuid.UUID) -> ObjectEvent:
    """Reads the ``created`` event of a setlist.

    :param db: Database session.
    :param setlist_id: Id of the setlist.
    :return: The event.
    """
    db.expire_all()
    return db.scalars(
        select(ObjectEvent).where(
            ObjectEvent.kind == SETLIST_KIND,
            ObjectEvent.object_id == setlist_id,
            ObjectEvent.event == "created",
        )
    ).one()


# --- service ---------------------------------------------------------------------------------


def test_save_keeps_entries_in_order_and_names_unique(db_session: Session, group: Group) -> None:
    setlist = filled_setlist(db_session, group)

    template = save_as_template(db_session, setlist, "  Standard   Konzert ")
    db_session.commit()

    assert template.name == "Standard Konzert"
    assert template.kind == SetlistKind.EVENT
    assert [(e.kind.value, e.text or e.title) for e in template.entries] == [
        ("heading", "Teil 1"),
        ("piece", "Alpenglühen"),
        ("piece", "Böhmischer Traum"),
    ]
    with pytest.raises(TemplateNameTakenError):
        save_as_template(db_session, setlist, "standard konzert")
    # The same name is fine for the other kind
    folder = make_folder(db_session, group)
    assert save_as_template(db_session, folder, "Standard Konzert").kind == SetlistKind.REPERTOIRE
    with pytest.raises(TemplateError):
        save_as_template(db_session, setlist, "   ")


def test_template_of_a_played_setlist_uses_the_stored_entries(
    db_session: Session, group: Group
) -> None:
    setlist = filled_setlist(db_session, group)
    setlist.status = SetlistStatus.PLAYED
    db_session.commit()

    assert len(save_as_template(db_session, setlist, "Gespielt").entries) == 3


def test_apply_copies_entries_and_reports_deleted_pieces(db_session: Session, group: Group) -> None:
    setlist = filled_setlist(db_session, group)
    template = save_as_template(db_session, setlist, "Vorlage")
    db_session.commit()
    gone = next(e for e in template.entries if e.title == "Böhmischer Traum")
    gone_set = db_session.get(ScoreSet, gone.score_set_id)
    # The setlist still lists the piece, so take that line out before the score set can go
    db_session.delete(setlist.entries[-1])
    db_session.flush()
    db_session.delete(gone_set)
    db_session.commit()
    db_session.refresh(template)

    new = make_setlist(db_session, group, "Neu")
    use = apply_template(db_session, new, template)

    assert use.dropped == ["Böhmischer Traum"]
    assert [e.text or e.score_set.piece.title for e in new.entries] == ["Teil 1", "Alpenglühen"]


def test_folder_template_takes_each_piece_once_and_kinds_must_fit(
    db_session: Session, group: Group
) -> None:
    folder = make_folder(db_session, group)
    score_set = make_score_set(db_session, group, "Alte Kameraden")
    add_piece_entry(db_session, folder, score_set)
    template = save_as_template(db_session, folder, "Märsche")
    # A second line of the same piece, as an old or hand edited template may have
    template.entries.append(
        SetlistTemplateEntry(
            group_id=group.id,
            position=5,
            kind=template.entries[0].kind,
            score_set_id=score_set.id,
            title="Alte Kameraden",
        )
    )
    db_session.commit()
    target = make_folder(db_session, group, "Neue Mappe")

    use = apply_template(db_session, target, template)

    assert use.dropped == [] and len(target.entries) == 1
    with pytest.raises(TemplateError):
        apply_template(db_session, make_setlist(db_session, group, "S"), template)


def test_rename_delete_and_list(db_session: Session, group: Group) -> None:
    setlist = filled_setlist(db_session, group)
    first = save_as_template(db_session, setlist, "Bravo")
    second = save_as_template(db_session, setlist, "alpha")
    db_session.commit()

    assert [t.name for t in list_templates(db_session, group)] == ["alpha", "Bravo"]
    assert list_templates(db_session, group, SetlistKind.REPERTOIRE) == []
    with pytest.raises(TemplateNameTakenError):
        rename_template(db_session, first, "ALPHA")
    assert rename_template(db_session, first, "Bravo").name == "Bravo"
    delete_template(db_session, second)
    db_session.commit()
    assert [t.name for t in list_templates(db_session, group)] == ["Bravo"]
    assert db_session.scalar(select(SetlistTemplateEntry).limit(1)) is not None


def test_copy_of_a_played_setlist_is_planned_and_clean(db_session: Session, group: Group) -> None:
    original = filled_setlist(db_session, group)
    original.status = SetlistStatus.PLAYED
    original.share_token = "geheim"
    original.recordings = [{"label": None, "url": "https://example.org/v"}]
    original.played_snapshot = {"rows": []}
    db_session.commit()

    copy = copy_setlist(db_session, original, None, date(2027, 9, 1), "Marktplatz")

    assert copy.id != original.id
    assert copy.name == "Kopie von Konzert"
    assert copy.status == SetlistStatus.PLANNED and copy.played_snapshot is None
    assert copy.type_id == original.type_id and copy.sort_mode == original.sort_mode
    assert (copy.event_date, copy.location) == (date(2027, 9, 1), "Marktplatz")
    assert copy.share_token is None and copy.recordings == []
    assert [(e.kind, e.score_set_id, e.text) for e in copy.entries] == [
        (e.kind, e.score_set_id, e.text) for e in original.entries
    ]
    undated = copy_setlist(db_session, original, "Wieder")
    assert undated.event_date is None and undated.location is None


def test_copy_of_a_setlist_with_a_name_at_the_limit_gets_a_shortened_default(
    db_session: Session, group: Group
) -> None:
    original = make_setlist(db_session, group, "x" * 100)

    copy = copy_setlist(db_session, original, None)

    assert len(copy.name) == 100 and copy.name.startswith("Kopie von x")
    with pytest.raises(TemplateError):
        copy_setlist(db_session, original, "y" * 101)


def test_copy_of_a_folder_stays_a_folder_with_only_the_name(
    db_session: Session, group: Group
) -> None:
    folder = make_folder(db_session, group)
    folder.sort_mode = SetlistSortMode.ALPHABETICAL
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Zorn"))
    db_session.commit()

    copy = copy_setlist(db_session, folder, "Zweite", date(2027, 1, 1), "Ort")

    assert copy.kind == SetlistKind.REPERTOIRE and copy.type_id is None
    assert (copy.event_date, copy.location) == (None, None)
    assert copy.sort_mode == SetlistSortMode.ALPHABETICAL and len(copy.entries) == 1


# --- history ---------------------------------------------------------------------------------


def test_created_event_names_the_origin(db_session: Session, group: Group) -> None:
    original = filled_setlist(db_session, group)
    copy = copy_setlist(db_session, original, "Zweitauflage")

    event = created_event(db_session, copy.id)

    assert event.data["origin"] == {"type": "copy", "name": "Konzert"}
    assert event.data["entries_added"] == 3
    assert "Konzert" in present_setlist_event("created", event.data)["origin_text"]
    # A setlist made on its own has no origin
    assert "origin" not in created_event(db_session, original.id).data


# --- API -------------------------------------------------------------------------------------


def api_template(client: TestClient, headers: dict, setlist: Setlist, name: str = "Vorlage"):  # noqa: ANN201
    """Saves a template through the API.

    :param client: Test client.
    :param headers: Authorization header.
    :param setlist: Setlist to save.
    :param name: Name of the template.
    :return: The response.
    """
    return client.post(
        f"{BASE}/setlists/{setlist.id}/template", json={"name": name}, headers=headers
    )


def test_api_template_lifecycle(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User, member: User
) -> None:
    headers = auth(idp, editor)
    setlist = filled_setlist(db_session, group)

    created = api_template(client, headers, setlist)
    assert created.status_code == 201
    body = created.json()
    assert body["kind"] == "event" and [e["kind"] for e in body["entries"]] == [
        "heading",
        "piece",
        "piece",
    ]
    assert api_template(client, headers, setlist, "VORLAGE").status_code == 409
    assert api_template(client, headers, setlist, "  ").status_code == 422

    # Reading needs the right to edit setlists, like the other template routes
    assert client.get(f"{BASE}/setlist-templates", headers=auth(idp, member)).status_code == 403
    listing = client.get(f"{BASE}/setlist-templates", headers=headers)
    assert [t["name"] for t in listing.json()] == ["Vorlage"]
    assert client.get(f"{BASE}/setlist-templates?kind=repertoire", headers=headers).json() == []

    other = api_template(client, headers, setlist, "Zweite").json()
    clash = client.put(
        f"{BASE}/setlist-templates/{other['id']}", json={"name": "vorlage"}, headers=headers
    )
    assert clash.status_code == 409
    renamed = client.put(
        f"{BASE}/setlist-templates/{other['id']}", json={"name": "Neu"}, headers=headers
    )
    assert renamed.status_code == 200 and renamed.json()["name"] == "Neu"
    assert (
        client.delete(f"{BASE}/setlist-templates/{other['id']}", headers=headers).status_code == 204
    )
    assert (
        client.delete(f"{BASE}/setlist-templates/{other['id']}", headers=headers).status_code == 404
    )


def test_api_members_cannot_write_and_foreign_groups_are_404(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User, member: User
) -> None:
    setlist = filled_setlist(db_session, group)
    template = api_template(client, auth(idp, editor), setlist).json()
    other = make_group(db_session, "fremd", "Musterhausen")
    foreign = SetlistTemplate(group_id=other.id, kind=SetlistKind.EVENT, name="Fremd")
    db_session.add(foreign)
    db_session.commit()
    member_headers = auth(idp, member)

    assert api_template(client, member_headers, setlist, "X").status_code == 403
    assert (
        client.put(
            f"{BASE}/setlist-templates/{template['id']}", json={"name": "X"}, headers=member_headers
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"{BASE}/setlist-templates/{template['id']}", headers=member_headers
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{BASE}/setlists/{setlist.id}/copy", json={}, headers=member_headers
        ).status_code
        == 403
    )
    headers = auth(idp, editor)
    assert (
        client.delete(f"{BASE}/setlist-templates/{foreign.id}", headers=headers).status_code == 404
    )
    assert (
        client.put(
            f"{BASE}/setlist-templates/{foreign.id}", json={"name": "X"}, headers=headers
        ).status_code
        == 404
    )
    assert client.get(f"{BASE}/setlist-templates", headers=headers).json()[0]["name"] == "Vorlage"
    foreign_setlist = make_setlist(db_session, other, "Fremde Liste")
    assert api_template(client, headers, foreign_setlist).status_code == 404
    assert (
        client.post(
            f"{BASE}/setlists/{foreign_setlist.id}/copy", json={}, headers=headers
        ).status_code
        == 404
    )


def test_api_create_from_template_reports_dropped_pieces(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    headers = auth(idp, editor)
    setlist = filled_setlist(db_session, group)
    template = api_template(client, headers, setlist).json()
    # The piece leaves the template only when its score set is gone: drop the line, delete the set
    last = setlist.entries[-1]
    set_id = last.score_set_id
    db_session.delete(last)
    db_session.flush()
    db_session.delete(db_session.get(ScoreSet, set_id))
    db_session.commit()

    created = client.post(
        f"{BASE}/setlists",
        json={"name": "Aus Vorlage", "kind": "event", "template_id": template["id"]},
        headers=headers,
    )

    assert created.status_code == 201
    body = created.json()
    assert body["dropped_pieces"] == ["Böhmischer Traum"]
    assert [r["kind"] for r in body["rows"]] == ["heading", "piece"]
    event = created_event(db_session, uuid.UUID(body["id"]))
    assert event.data["origin"] == {"type": "template", "name": "Vorlage"}


def test_api_create_with_template_rules(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    headers = auth(idp, editor)
    template = api_template(client, headers, filled_setlist(db_session, group)).json()
    folder_template = api_template(client, headers, make_folder(db_session, group), "Mappe").json()

    def create(**values: object) -> int:
        return client.post(
            f"{BASE}/setlists", json={"name": "N", "kind": "event", **values}, headers=headers
        ).status_code

    assert create(template_id=folder_template["id"]) == 422
    assert create(template_id=template["id"], kind="repertoire") == 422
    assert create(template_id=str(uuid.uuid4())) == 422
    assert create(template_id=template["id"], entries=[]) == 422
    assert create(kind="repertoire", template_id=folder_template["id"]) == 201
    plain = client.post(f"{BASE}/setlists", json={"name": "P", "kind": "event"}, headers=headers)
    assert plain.json()["dropped_pieces"] == []


def test_api_copy(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    headers = auth(idp, editor)
    original = filled_setlist(db_session, group)
    original.status = SetlistStatus.PLAYED
    db_session.commit()

    response = client.post(
        f"{BASE}/setlists/{original.id}/copy",
        json={"event_date": "2027-09-01", "location": " Dorfplatz "},
        headers=headers,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Kopie von Konzert" and body["status"] == "planned"
    assert (body["event_date"], body["location"]) == ("2027-09-01", "Dorfplatz")
    assert len(body["rows"]) == 3
    named = client.post(
        f"{BASE}/setlists/{original.id}/copy", json={"name": "Eigen"}, headers=headers
    )
    assert named.json()["name"] == "Eigen" and named.json()["event_date"] is None


def test_api_copy_rejects_a_name_over_100_characters(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    headers = auth(idp, editor)
    original = make_setlist(db_session, group, "x" * 100)

    too_long = client.post(
        f"{BASE}/setlists/{original.id}/copy", json={"name": "y" * 101}, headers=headers
    )
    default = client.post(f"{BASE}/setlists/{original.id}/copy", json={}, headers=headers)

    assert too_long.status_code == 422
    assert default.status_code == 201 and len(default.json()["name"]) == 100


def test_api_create_from_template_is_one_event_with_origin_and_entries(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    headers = auth(idp, editor)
    template = api_template(client, headers, filled_setlist(db_session, group)).json()

    created = client.post(
        f"{BASE}/setlists",
        json={"name": "Aus Vorlage", "kind": "event", "template_id": template["id"]},
        headers=headers,
    )

    event = created_event(db_session, uuid.UUID(created.json()["id"]))
    assert event.data["origin"] == {"type": "template", "name": "Vorlage"}
    assert event.data["entries_added"] == 3


# --- export ----------------------------------------------------------------------------------


def test_table_export_has_the_templates(db_session: Session, group: Group) -> None:
    setlist = filled_setlist(db_session, group)
    save_as_template(db_session, setlist, "Vorlage")
    db_session.commit()

    tables = {t.name: t for t in noten_tables(db_session, group).tables}

    assert [r["name"] for r in tables["setlist_templates"].rows] == ["Vorlage"]
    assert tables["setlist_templates"].rows[0]["entry_count"] == 3
    assert [r["score_set_title"] for r in tables["setlist_template_entries"].rows] == [
        "",
        "Alpenglühen",
        "Böhmischer Traum",
    ]


def test_account_export_and_import_roundtrip(
    db_session: Session, group: Group, settings: Settings, tmp_path: Path
) -> None:
    setlist = filled_setlist(db_session, group)
    save_as_template(db_session, setlist, "Vorlage")
    db_session.commit()
    with zipfile.ZipFile(tmp_path / "x.zip", "w") as archive:
        data = _group_data(db_session, settings, group, archive, "g")
    assert [t["name"] for t in data["setlist_templates"]] == ["Vorlage"]

    other = make_group(db_session, "ziel", "Musterhausen")
    set_ids = {
        s["id"]: make_score_set(db_session, other, s["piece"]["title"]).id
        for s in data["score_sets"]
    }
    templates = data["setlist_templates"] + [
        {"name": "vorlage", "kind": "event", "entries": []},
        {"name": "", "kind": "event"},
        {"name": "Kaputt", "kind": "unbekannt"},
    ]
    _import_setlist_templates(db_session, other, templates, set_ids)
    db_session.commit()

    imported = list_templates(db_session, other)
    assert [t.name for t in imported] == ["Vorlage"]
    assert [(e.kind.value, e.text or e.title) for e in imported[0].entries] == [
        ("heading", "Teil 1"),
        ("piece", "Alpenglühen"),
        ("piece", "Böhmischer Traum"),
    ]
    assert all(e.score_set_id in set_ids.values() for e in imported[0].entries if e.title)
