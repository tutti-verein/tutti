# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the catalog per account: separation, the reference catalog and copy on write."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import Account, ImportJob, Piece, Role, ScoreSet, Setlist
from tutti.modules.importer.suggestions import Suggestion, find_in_catalog
from tutti.modules.noten.catalog.service import delete_score_set, suggest_pieces


def account_named(db: Session, name: str) -> Account:
    """Creates an account with a fresh owner.

    :param db: Database session of the test.
    :param name: Name of the account.
    :return: The account.
    """
    account = create_account(db, name, [make_user(db, f"Besitzer {name}")])
    db.commit()
    return account


def reference_piece(db: Session, title: str = "Radetzky-Marsch") -> Piece:
    """Creates a piece of the reference catalog.

    :param db: Database session of the test.
    :param title: Title of the piece.
    :return: The piece.
    """
    piece = Piece(account_id=None, title=title, composer="Johann Strauss")
    db.add(piece)
    db.commit()
    return piece


def editor_of(db: Session, group) -> object:
    """Adds an editor to a group.

    :param db: Database session of the test.
    :param group: Group to join.
    :return: The user.
    """
    user = make_user(db)
    add_member(db, group, user, Role.EDITOR)
    return user


@pytest.fixture
def two_accounts(db_session: Session):
    """Two accounts with a group each.

    :param db_session: Database session of the test.
    :return: Groups ``a`` and ``b`` of different accounts.
    """
    group_a = make_group(db_session, "alpha", account=account_named(db_session, "Alpha"))
    group_b = make_group(db_session, "beta", account=account_named(db_session, "Beta"))
    return group_a, group_b


def test_pieces_of_other_accounts_are_not_suggested(db_session: Session, two_accounts) -> None:
    group_a, group_b = two_accounts
    make_score_set(db_session, group_a, "Geheimes Stück")

    assert [p.title for p in suggest_pieces(db_session, "Geheimes", group_a.account_id)] == [
        "Geheimes Stück"
    ]
    assert suggest_pieces(db_session, "Geheimes", group_b.account_id) == []


def test_groups_of_one_account_share_their_pieces(db_session: Session) -> None:
    account = account_named(db_session, "Verein")
    first = make_group(db_session, "orchester", account=account)
    second = make_group(db_session, "jugend", account=account)
    make_score_set(db_session, first, "Gemeinsames Stück")

    assert len(suggest_pieces(db_session, "Gemeinsames", second.account_id)) == 1


def test_reference_pieces_are_suggested_to_everybody(db_session: Session, two_accounts) -> None:
    reference_piece(db_session)

    for group in two_accounts:
        assert len(suggest_pieces(db_session, "Radetzky", group.account_id)) == 1


def test_web_suggestions_follow_the_account(
    client: TestClient, settings: Settings, db_session: Session, two_accounts
) -> None:
    group_a, group_b = two_accounts
    make_score_set(db_session, group_a, "Geheimes Stück")
    log_in(client, editor_of(db_session, group_b), settings)

    page = client.get("/g/beta/pieces/suggest?title=Geheimes").text

    assert "Geheimes" not in page


def test_foreign_piece_cannot_be_chosen_for_a_new_score_set(
    client: TestClient, settings: Settings, db_session: Session, two_accounts
) -> None:
    group_a, group_b = two_accounts
    foreign = make_score_set(db_session, group_a, "Geheimes Stück").piece
    log_in(client, editor_of(db_session, group_b), settings)

    form = client.get(f"/g/beta/scores/new?piece_id={foreign.id}")
    created = client.post(
        "/g/beta/scores", data={"piece_id": str(foreign.id), "status": "complete"}
    )

    assert "Geheimes" not in form.text
    assert created.status_code == 404
    assert db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == group_b.id)).all() == []


def test_new_pieces_belong_to_the_account_of_the_group(
    client: TestClient, settings: Settings, db_session: Session, two_accounts
) -> None:
    _, group_b = two_accounts
    log_in(client, editor_of(db_session, group_b), settings)

    client.post("/g/beta/scores", data={"title": "Neues Stück", "status": "complete"})

    piece = db_session.scalar(select(Piece).where(Piece.title == "Neues Stück"))
    assert piece.account_id == group_b.account_id


def test_editing_a_reference_piece_makes_a_copy_for_the_account(
    client: TestClient, settings: Settings, db_session: Session, two_accounts
) -> None:
    group_a, group_b = two_accounts
    reference = reference_piece(db_session)
    own_set = make_score_set(db_session, group_a, piece=reference)
    other_set = make_score_set(db_session, group_b, piece=reference)
    log_in(client, editor_of(db_session, group_a), settings)

    client.post(
        f"/g/alpha/scores/{own_set.id}/edit",
        data={
            "title": "Radetzky-Marsch (Fassung A)",
            "composer": "Johann Strauss",
            "status": "complete",
        },
    )
    db_session.refresh(own_set)
    db_session.refresh(other_set)
    db_session.refresh(reference)

    assert own_set.piece_id != reference.id
    assert own_set.piece.account_id == group_a.account_id
    assert own_set.piece.title == "Radetzky-Marsch (Fassung A)"
    assert own_set.piece.composer == "Johann Strauss"
    assert other_set.piece_id == reference.id and reference.title == "Radetzky-Marsch"


def test_group_changes_do_not_reach_another_account(
    client: TestClient, settings: Settings, db_session: Session, two_accounts
) -> None:
    group_a, group_b = two_accounts
    own_set = make_score_set(db_session, group_a, "Alt")
    log_in(client, editor_of(db_session, group_a), settings)

    client.post(f"/g/alpha/scores/{own_set.id}/edit", data={"title": "Neu", "status": "complete"})

    assert suggest_pieces(db_session, "Neu", group_b.account_id) == []
    assert suggest_pieces(db_session, "Alt", group_b.account_id) == []


def test_api_uses_the_same_rules(
    client: TestClient, settings: Settings, db_session: Session, two_accounts
) -> None:
    from tests.api_helpers import FakeIdp, bearer, seen, use_fake_idp

    group_a, group_b = two_accounts
    foreign = make_score_set(db_session, group_a, "Geheimes Stück").piece
    reference = reference_piece(db_session)
    idp = FakeIdp()
    use_fake_idp(client.app, settings, idp)
    user = editor_of(db_session, group_b)
    headers = bearer(idp.token(sub=user.oidc_subject, email=user.email, groups=[]))

    suggested = client.get("/api/v1/g/beta/pieces/suggest?title=Geheimes", headers=headers).json()
    blocked = client.post(
        "/api/v1/g/beta/scores", headers=headers, json={"piece_id": str(foreign.id)}
    )
    allowed = client.post(
        "/api/v1/g/beta/scores", headers=headers, json={"piece_id": str(reference.id)}
    )
    url = f"/api/v1/g/beta/scores/{allowed.json()['id']}"
    changed = client.put(
        url,
        headers=headers,
        json={"title": "Andere Fassung", "status": "complete", **seen(client, url, headers)},
    )

    assert suggested == [] and blocked.status_code == 404 and allowed.status_code == 201
    assert changed.status_code == 200
    db_session.refresh(reference)
    assert reference.title == "Radetzky-Marsch"
    assert db_session.scalar(select(Piece).where(Piece.title == "Andere Fassung")).account_id == (
        group_b.account_id
    )


def test_import_assistant_finds_only_own_and_reference_pieces(
    db_session: Session, two_accounts
) -> None:
    group_a, group_b = two_accounts
    make_score_set(db_session, group_a, "Egerländer Heimat")
    reference_piece(db_session, "Böhmischer Traum")

    own = find_in_catalog(
        db_session, Suggestion("Egerländer Heimat", None, None, 0.9), group_a.account_id
    )
    foreign = find_in_catalog(
        db_session, Suggestion("Egerländer Heimat", None, None, 0.9), group_b.account_id
    )
    shared = find_in_catalog(
        db_session, Suggestion("Böhmischer Traum", None, None, 0.9), group_b.account_id
    )

    assert own is not None and foreign is None and shared is not None


def test_deleting_a_score_set_keeps_the_reference_piece(db_session: Session, two_accounts) -> None:
    group_a, _ = two_accounts
    reference = reference_piece(db_session)
    score_set = make_score_set(db_session, group_a, piece=reference)

    delete_score_set(db_session, score_set)

    assert db_session.get(Piece, reference.id) is not None


def test_deleting_the_last_score_set_removes_an_account_piece(
    db_session: Session, two_accounts
) -> None:
    group_a, _ = two_accounts
    score_set = make_score_set(db_session, group_a, "Eigenes")
    piece_id = score_set.piece_id

    delete_score_set(db_session, score_set)

    assert db_session.get(Piece, piece_id) is None


# --- reference catalog administration


def test_app_admin_maintains_the_reference_catalog(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    log_in(client, make_user(db_session, is_admin=True), settings)

    created = client.post(
        "/admin/catalog",
        data={"title": "Radetzky-Marsch", "composer": "Johann Strauss"},
        follow_redirects=False,
    )
    piece = db_session.scalar(select(Piece).where(Piece.title == "Radetzky-Marsch"))
    saved = client.post(
        f"/admin/catalog/{piece.id}", data={"title": "Radetzky-Marsch op. 228", "genre": "Marsch"}
    )
    listing = client.get("/admin/catalog?q=Radetzky").text
    deleted = client.post(f"/admin/catalog/{piece.id}/delete", follow_redirects=False)

    assert created.status_code == 303 and saved.status_code in (200, 303)
    assert "op. 228" in listing
    assert deleted.status_code == 303 and db_session.get(Piece, piece.id) is None


def test_reference_piece_in_use_cannot_be_deleted(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session)
    reference = reference_piece(db_session)
    make_score_set(db_session, group, piece=reference)
    log_in(client, make_user(db_session, is_admin=True), settings)

    response = client.post(f"/admin/catalog/{reference.id}/delete")

    assert response.status_code == 400 and "in Gebrauch" in response.text


def test_account_pieces_are_not_part_of_the_reference_catalog_pages(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session)
    own = make_score_set(db_session, group, "Eigenes Stück").piece
    log_in(client, make_user(db_session, is_admin=True), settings)

    assert client.get(f"/admin/catalog/{own.id}").status_code == 404
    assert "Eigenes Stück" not in client.get("/admin/catalog").text
    assert client.post(f"/admin/catalog/{own.id}/delete").status_code == 404


def test_setlists_still_work_with_reference_pieces(db_session: Session, two_accounts) -> None:
    group_a, _ = two_accounts
    reference = reference_piece(db_session)
    score_set = make_score_set(db_session, group_a, piece=reference)

    assert score_set.piece.account_id is None
    assert db_session.scalars(select(Setlist)).all() == []


# --- review findings


def test_moving_a_group_takes_its_pieces_along(db_session: Session, two_accounts) -> None:
    from tutti.groups.accounts import move_group

    group_a, group_b = two_accounts
    own_set = make_score_set(db_session, group_a, "Wandert mit")
    reference = reference_piece(db_session)
    reference_set = make_score_set(db_session, group_a, "Referenz", piece=reference)
    old_piece_id = own_set.piece_id

    move_group(db_session, group_a, group_b.account)
    db_session.commit()
    db_session.refresh(own_set)
    db_session.refresh(reference_set)

    assert own_set.piece.account_id == group_b.account_id and own_set.piece_id != old_piece_id
    assert db_session.get(Piece, old_piece_id) is None
    assert reference_set.piece_id == reference.id
    assert suggest_pieces(db_session, "Wandert", group_a.account_id) != []
    assert [p.title for p in suggest_pieces(db_session, "Wandert", group_b.account_id)] == [
        "Wandert mit"
    ]


def test_a_piece_left_in_the_old_account_is_copied_on_edit(
    client: TestClient, settings: Settings, db_session: Session, two_accounts
) -> None:
    group_a, group_b = two_accounts
    score_set = make_score_set(db_session, group_a, "Altlast")
    original = score_set.piece
    group_a.account_id = group_b.account_id  # moved without the pieces, as before this fix
    db_session.commit()
    log_in(client, editor_of(db_session, group_a), settings)

    client.post(f"/g/alpha/scores/{score_set.id}/edit", data={"title": "Neu", "status": "complete"})
    db_session.refresh(score_set)
    db_session.refresh(original)

    assert score_set.piece.account_id == group_b.account_id
    assert original.title == "Altlast"


def test_editing_one_score_set_keeps_the_other_on_the_shared_reference_piece(
    client: TestClient, settings: Settings, db_session: Session, two_accounts
) -> None:
    group_a, _ = two_accounts
    reference = reference_piece(db_session)
    first = make_score_set(db_session, group_a, piece=reference)
    second = make_score_set(db_session, group_a, piece=reference)
    log_in(client, editor_of(db_session, group_a), settings)

    client.post(f"/g/alpha/scores/{first.id}/edit", data={"title": "Eigene", "status": "complete"})
    db_session.refresh(first)
    db_session.refresh(second)

    assert first.piece_id != reference.id and second.piece_id == reference.id


def test_groups_of_one_account_changing_a_shared_piece_affect_each_other(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Deliberate: inside an account the catalog is shared, as before."""
    account = account_named(db_session, "Verein")
    first = make_group(db_session, "orchester", account=account)
    second = make_group(db_session, "jugend", account=account)
    shared = make_score_set(db_session, first, "Gemeinsam").piece
    other_set = make_score_set(db_session, second, piece=shared)
    log_in(client, editor_of(db_session, first), settings)
    own_set = db_session.scalar(select(ScoreSet).where(ScoreSet.group_id == first.id))

    client.post(
        f"/g/orchester/scores/{own_set.id}/edit", data={"title": "Geändert", "status": "complete"}
    )
    db_session.refresh(other_set)

    assert other_set.piece.title == "Geändert"


def test_reference_piece_with_an_import_suggestion_can_be_deleted(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session)
    reference = reference_piece(db_session)
    job = ImportJob(
        group_id=group.id,
        filename="a.pdf",
        stored_name="a.pdf",
        sha256="0" * 64,
        size_bytes=1,
        page_count=1,
        suggested_piece_id=reference.id,
    )
    db_session.add(job)
    db_session.commit()
    log_in(client, make_user(db_session, is_admin=True), settings)

    response = client.post(f"/admin/catalog/{reference.id}/delete", follow_redirects=False)
    db_session.refresh(job)

    assert response.status_code == 303 and job.suggested_piece_id is None


def test_stock_import_prefers_the_own_piece_over_a_reference_piece(db_session: Session) -> None:
    from tutti.modules.noten.stock_import.service import analyze, parse_table, suggest_mapping

    group = make_group(db_session)
    reference_piece(db_session, "Radetzky-Marsch")
    own = make_score_set(db_session, group, "Radetzky-Marsch").piece
    table = parse_table("liste.csv", b"titel\nRadetzky-Marsch\n")

    report = analyze(db_session, group.id, group.account_id, table, suggest_mapping(table.headers))

    assert report.rows[0].action == "skip" and own.account_id == group.account_id


def import_job_suggesting(db: Session, group, piece: Piece | None):
    """Creates a finished import job of a group with a piece suggestion.

    :param db: Database session of the test, committed at the end.
    :param group: Group owning the job.
    :param piece: Piece the job suggests, ``None`` for no suggestion.
    :return: The job.
    """
    from tutti.models import ImportJob, ImportJobStatus

    job = ImportJob(
        group_id=group.id,
        filename="a.pdf",
        stored_name="a.pdf",
        sha256="0" * 64,
        size_bytes=1,
        page_count=1,
        status=ImportJobStatus.DONE,
        suggested_piece_id=piece.id if piece is not None else None,
    )
    db.add(job)
    db.commit()
    return job


def test_moving_a_group_points_its_import_suggestion_at_the_copy(
    db_session: Session, two_accounts
) -> None:
    """A job suggesting a piece that got a copy suggests the copy in the new account."""
    from tutti.groups.accounts import move_group

    group_a, group_b = two_accounts
    own_set = make_score_set(db_session, group_a, "Wandert mit")
    job = import_job_suggesting(db_session, group_a, own_set.piece)

    move_group(db_session, group_a, group_b.account)
    db_session.commit()
    db_session.refresh(job)
    db_session.refresh(own_set)

    assert job.suggested_piece_id == own_set.piece_id
    assert own_set.piece.account_id == group_b.account_id


def test_moving_a_group_drops_a_suggestion_of_a_piece_without_copy(
    db_session: Session, two_accounts
) -> None:
    """A job suggesting an old-account piece that only another group uses ends up without one."""
    from tutti.groups.accounts import move_group

    group_a, group_b = two_accounts
    sibling = make_group(db_session, "alpha-zwei", account=group_a.account)
    make_score_set(db_session, group_a, "Wandert mit")
    stays = make_score_set(db_session, sibling, "Bleibt")
    job = import_job_suggesting(db_session, group_a, stays.piece)

    move_group(db_session, group_a, group_b.account)
    db_session.commit()
    db_session.refresh(job)

    assert job.suggested_piece_id is None
    assert db_session.get(Piece, stays.piece_id) is not None


def test_moving_a_group_keeps_reference_and_new_account_suggestions(
    db_session: Session, two_accounts
) -> None:
    """Suggestions of reference pieces and of pieces of the new account stay as they are."""
    from tutti.groups.accounts import move_group

    group_a, group_b = two_accounts
    make_score_set(db_session, group_a, "Wandert mit")
    reference = reference_piece(db_session)
    in_target = make_score_set(db_session, group_b, "Schon da")
    reference_job = import_job_suggesting(db_session, group_a, reference)
    target_job = import_job_suggesting(db_session, group_a, in_target.piece)

    move_group(db_session, group_a, group_b.account)
    db_session.commit()
    db_session.refresh(reference_job)
    db_session.refresh(target_job)

    assert reference_job.suggested_piece_id == reference.id
    assert target_job.suggested_piece_id == in_target.piece_id


def test_moving_a_group_clears_suggestions_of_other_groups_before_deleting_the_piece(
    db_session: Session, two_accounts
) -> None:
    """A removed old piece does not fail on a job of another group of the old account."""
    from tutti.groups.accounts import move_group

    group_a, group_b = two_accounts
    sibling = make_group(db_session, "alpha-zwei", account=group_a.account)
    own_set = make_score_set(db_session, group_a, "Wandert mit")
    old_piece_id = own_set.piece_id
    sibling_job = import_job_suggesting(db_session, sibling, own_set.piece)

    move_group(db_session, group_a, group_b.account)
    db_session.commit()
    db_session.refresh(sibling_job)

    assert db_session.get(Piece, old_piece_id) is None
    assert sibling_job.suggested_piece_id is None


def test_deleting_a_score_set_drops_the_suggestion_of_an_import(
    db_session: Session, two_accounts
) -> None:
    """The scan that is to replace the old score set suggests its piece (#1084)."""
    group, _ = two_accounts
    score_set = make_score_set(db_session, group, "Eigenes")
    job = ImportJob(
        group_id=group.id,
        filename="a.pdf",
        stored_name="a.pdf",
        sha256="0" * 64,
        size_bytes=1,
        page_count=1,
        suggested_piece_id=score_set.piece_id,
    )
    db_session.add(job)
    db_session.commit()

    delete_score_set(db_session, score_set)
    db_session.commit()
    db_session.refresh(job)

    assert job.suggested_piece_id is None
