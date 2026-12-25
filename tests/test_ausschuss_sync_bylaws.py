# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the versions of the regulations in the sync of the committee (#800).

``GET /api/v1/g/{slug}/committee/sync`` lists the versions in force and superseded with their
outline of sections and paragraphs; drafts and adopted versions stay out. Covers the delta after
a new version, a renamed regulation, deletion records (regulation, version, a version that
leaves the statuses), the decision that adopted a version, the rights and the separation of
groups. Groups, names and texts are invented.
"""

# ruff: noqa: F811
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_group
from tests.test_ausschuss_bylaws import sections, statute_in_force
from tests.test_ausschuss_meetings_api import (  # noqa: F401 - fixtures of the meeting routes
    _meeting_with_items,
    group,
    idp,
    maintainer,
    reader,
    writer,
)
from tests.test_ausschuss_sync import deleted_of, ids, pull, settle
from tutti.change_sync import Cursor
from tutti.models import (
    BylawKind,
    BylawStatus,
    CommitteeBylawVersion,
    CommitteeMeeting,
    CommitteeSyncDeletion,
    Group,
)
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.decisions import (
    DecisionValues,
    create_decision,
    delete_decision,
    update_decision,
)
from tutti.modules.ausschuss.items import ItemValues, delete_item, update_item
from tutti.modules.ausschuss.sync import changes_since


def next_version(db: Session, bylaw, label: str, day: date) -> CommitteeBylawVersion:  # noqa: ANN001
    """Puts a new version in force, the one before is superseded.

    :param db: Database session, committed at the end.
    :param bylaw: The regulation.
    :param label: Name of the version.
    :param day: First day it applies.
    :return: The new version.
    """
    draft = bylaws.create_version(db, bylaw, None, label)
    bylaws.replace_outline(db, draft, sections(("1", "Name", [(None, f"Text {label}.")])))
    bylaws.adopt_version(db, draft, adopted_on=day, adopted_by="Mitgliederversammlung")
    bylaws.put_in_force(db, draft, in_force_from=day)
    db.commit()
    return draft


def adopted_by(db: Session, group: Group, decision) -> CommitteeBylawVersion:  # noqa: ANN001
    """Makes a regulation with a version in force that the decision adopted.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param decision: The decision that adopted the version.
    :return: The version.
    """
    bylaw = bylaws.create_bylaw(db, group, BylawKind.STATUTE, "Satzung")
    draft = bylaws.create_version(db, bylaw, None, "Fassung")
    bylaws.replace_outline(db, draft, sections(("1", None, [(None, "Text")])))
    bylaws.adopt_version(
        db, draft, adopted_on=date(2026, 1, 1), adopted_by="Ausschuss", decision_id=decision.id
    )
    bylaws.put_in_force(db, draft, in_force_from=date(2026, 1, 2))
    db.commit()
    return draft


def test_full_sync_lists_versions_in_force_and_superseded_with_their_outline(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """The outline is nested; drafts and adopted versions stay out."""
    bylaw, first = statute_in_force(db_session, group, date(2020, 1, 1))
    second = next_version(db_session, bylaw, "Fassung 2026", date(2026, 6, 1))
    draft = bylaws.create_version(db_session, bylaw, None, "Entwurf")
    adopted = bylaws.create_version(
        db_session,
        bylaws.create_bylaw(db_session, group, BylawKind.PROCEDURE, "Geschäftsordnung"),
        None,
        "Neu",
    )
    bylaws.replace_outline(db_session, adopted, sections(("1", None, [(None, "Text")])))
    bylaws.adopt_version(db_session, adopted, adopted_on=date(2026, 1, 1), adopted_by="Ausschuss")
    db_session.commit()

    body = pull(client, reader)

    assert ids(body, "bylaw_versions") == {str(first.id), str(second.id)}
    assert str(draft.id) not in ids(body, "bylaw_versions")
    old = next(each for each in body["bylaw_versions"] if each["id"] == str(first.id))
    assert (old["status"], old["bylaw_title"], old["bylaw_kind"]) == (
        "superseded",
        "Satzung",
        "statute",
    )
    assert [each["number"] for each in old["sections"]] == ["1", "2", "3"]
    assert [each["text"] for each in old["sections"][1]["paragraphs"]] == [
        "Er pflegt die Blasmusik.",
        "Er ist gemeinnützig.",
    ]
    assert old["sections"][2]["paragraphs"][0]["number"] is None


def test_delta_brings_a_new_version_and_the_one_it_supersedes(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """Putting a version in force numbers both; drafts alone bring nothing."""
    bylaw, first = statute_in_force(db_session, group)
    cursor = settle(client, reader)
    draft = bylaws.create_version(db_session, bylaw, None, "Entwurf")
    db_session.commit()
    assert pull(client, reader, cursor)["bylaw_versions"] == []

    bylaws.replace_outline(db_session, draft, sections(("1", None, [(None, "Neu")])))
    bylaws.adopt_version(db_session, draft, adopted_on=date(2026, 5, 1), adopted_by="Versammlung")
    db_session.commit()
    assert pull(client, reader, cursor)["bylaw_versions"] == []
    bylaws.put_in_force(db_session, draft, in_force_from=date(2026, 6, 1))
    db_session.commit()

    body = pull(client, reader, cursor)
    assert ids(body, "bylaw_versions") == {str(first.id), str(draft.id)}
    assert {each["status"] for each in body["bylaw_versions"]} == {"superseded", "in_force"}
    assert body["deleted"] == []


def test_renaming_the_regulation_numbers_its_versions(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """The title travels with each version, so a new title brings them all again."""
    bylaw, first = statute_in_force(db_session, group)
    second = next_version(db_session, bylaw, "Fassung 2026", date(2026, 6, 1))
    cursor = settle(client, reader)

    bylaws.update_bylaw(db_session, bylaw, title="Vereinssatzung")
    db_session.commit()

    body = pull(client, reader, cursor)
    assert ids(body, "bylaw_versions") == {str(first.id), str(second.id)}
    assert {each["bylaw_title"] for each in body["bylaw_versions"]} == {"Vereinssatzung"}


def test_deleting_the_regulation_leaves_a_record_per_readable_version(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """Versions in force and superseded get a record, a draft never travelled and gets none."""
    bylaw, first = statute_in_force(db_session, group)
    second = next_version(db_session, bylaw, "Fassung 2026", date(2026, 6, 1))
    draft = bylaws.create_version(db_session, bylaw, None, "Entwurf")
    db_session.commit()
    cursor = settle(client, reader)
    bylaw_id, ids_before = bylaw.id, (first.id, second.id, draft.id)

    db_session.delete(db_session.get(type(bylaw), bylaw_id))
    db_session.commit()

    body = pull(client, reader, cursor)
    assert deleted_of(body) == {
        ("bylaw_version", str(first.id)),
        ("bylaw_version", str(second.id)),
    }
    assert str(ids_before[2]) not in {each["id"] for each in body["deleted"]}
    assert body["bylaw_versions"] == []


def test_deleting_a_version_leaves_a_record_only_for_a_readable_one(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """A draft is deleted by the service without a record; a readable version with one.

    The second deletion goes through the session: it only guards, the service does not allow it
    today.
    """
    bylaw, first = statute_in_force(db_session, group)
    draft = bylaws.create_version(db_session, bylaw, None, "Entwurf")
    db_session.commit()
    cursor = settle(client, reader)

    bylaws.delete_version(db_session, draft)
    db_session.commit()
    assert db_session.scalars(select(CommitteeSyncDeletion)).all() == []

    first_id = first.id
    db_session.delete(db_session.get(CommitteeBylawVersion, first_id))
    db_session.commit()
    body = pull(client, reader, cursor)
    assert deleted_of(body) == {("bylaw_version", str(first_id))}


def test_a_version_that_leaves_the_readable_statuses_is_deleted_for_the_app(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """The row stays but is no longer listed: the app gets a deletion record, then a change.

    Resets the status directly: it only guards, the service does not allow it today.
    """
    _bylaw, version = statute_in_force(db_session, group)
    cursor = settle(client, reader)

    version.status = BylawStatus.ADOPTED
    db_session.commit()
    body = pull(client, reader, cursor)
    assert deleted_of(body) == {("bylaw_version", str(version.id))}
    assert body["bylaw_versions"] == []
    assert ids(pull(client, reader), "bylaw_versions") == set()

    version.status = BylawStatus.IN_FORCE
    db_session.commit()
    again = pull(client, reader, body["cursor"])
    assert ids(again, "bylaw_versions") == {str(version.id)}


def test_the_decision_of_a_version_is_named_while_it_is_public(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """A decision of a confidential item is not named; deleting a decision renumbers the version."""
    meeting, _first, _second, (item, secret, _other) = _meeting_with_items(db_session, group)
    open_decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Satzung", item_id=item.id)
    )
    secret_decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Intern", item_id=secret.id)
    )
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.STATUTE, "Satzung")
    versions = []
    for number, decision in enumerate((open_decision, secret_decision), start=1):
        draft = bylaws.create_version(db_session, bylaw, None, f"V{number}")
        bylaws.replace_outline(db_session, draft, sections(("1", None, [(None, f"T{number}")])))
        bylaws.adopt_version(
            db_session,
            draft,
            adopted_on=date(2026, number, 1),
            adopted_by="Ausschuss",
            decision_id=decision.id,
        )
        bylaws.put_in_force(db_session, draft, in_force_from=date(2026, number, 2))
        versions.append(draft)
    db_session.commit()

    body = pull(client, reader)
    named = {each["id"]: each["decision_id"] for each in body["bylaw_versions"]}
    assert named == {str(versions[0].id): str(open_decision.id), str(versions[1].id): None}

    cursor = settle(client, reader)
    delete_decision(db_session, open_decision)
    db_session.commit()
    delta = pull(client, reader, cursor)
    assert ids(delta, "bylaw_versions") == {str(versions[0].id)}
    assert delta["bylaw_versions"][0]["decision_id"] is None


def test_without_the_right_to_read_the_regulations_nothing_of_them_travels(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """``changes_since`` leaves versions and their deletion records out for such a caller.

    Deletes versions through the session: it only guards, the service does not allow it today.
    """
    bylaw, first = statute_in_force(db_session, group)
    db_session.refresh(group)
    db_session.delete(db_session.get(CommitteeBylawVersion, first.id))
    db_session.commit()
    next_version(db_session, bylaw, "Fassung 2026", date(2026, 6, 1))
    cursor = settle(client, reader)
    db_session.delete(bylaw)
    db_session.commit()

    view = Cursor.decode(cursor).view
    without = changes_since(db_session, group, view, cursor, 100, with_bylaws=False)
    with_right = changes_since(db_session, group, view, cursor, 100)

    assert without.deleted == [] and "bylaw_version" not in without.changed
    assert [kind for kind, _id in with_right.deleted] == ["bylaw_version"]
    full = changes_since(db_session, group, view, None, 100, with_bylaws=False)
    assert "bylaw_version" not in full.changed


def test_a_caller_with_only_the_satzung_right_gets_403_and_others_groups_stay_out(
    client: TestClient, db_session: Session, group: Group, idp, reader: dict[str, str]
) -> None:
    """The sync needs ``ausschuss.lesen``; versions of another group never show up."""
    from tests.test_ausschuss_meetings_api import _limited

    other = make_group(db_session, "nachbar")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    _foreign, foreign_version = statute_in_force(db_session, other)
    _own, own_version = statute_in_force(db_session, group)
    only_satzung, _membership = _limited(db_session, group, idp, "sub-satzung", "ausschuss.satzung")

    assert client.get("/api/v1/g/beispiel/committee/sync", headers=only_satzung).status_code == 403
    body = pull(client, reader)
    assert ids(body, "bylaw_versions") == {str(own_version.id)}
    assert str(foreign_version.id) not in str(body)


def test_deleting_the_meeting_of_the_decision_numbers_the_version(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """The decisions go with the meeting and the database empties ``decision_id`` of the version.

    Deletes through the session and not through ``delete_meeting``, which needs a file store:
    the event is what counts here.
    """
    meeting, _first, _second, (item, _secret, _other) = _meeting_with_items(db_session, group)
    decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Satzung", item_id=item.id)
    )
    version = adopted_by(db_session, group, decision)
    cursor = settle(client, reader)
    version_id = version.id

    db_session.delete(db_session.get(CommitteeMeeting, meeting.id))
    db_session.commit()

    delta = pull(client, reader, cursor)
    assert ids(delta, "bylaw_versions") == {str(version_id)}
    assert delta["bylaw_versions"][0]["decision_id"] is None


def test_deleting_the_item_of_the_decision_numbers_the_version(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """The database empties the item of the decision, which then counts as public."""
    meeting, _first, _second, (item, _secret, _other) = _meeting_with_items(db_session, group)
    decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Satzung", item_id=item.id)
    )
    version = adopted_by(db_session, group, decision)
    cursor = settle(client, reader)

    delete_item(db_session, item)
    db_session.commit()

    delta = pull(client, reader, cursor)
    assert ids(delta, "bylaw_versions") == {str(version.id)}
    assert delta["bylaw_versions"][0]["decision_id"] == str(decision.id)


def test_moving_the_decision_to_a_confidential_item_and_back_numbers_the_version(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """The version names its decision only while the item of the decision is public."""
    meeting, _first, _second, (item, secret, _other) = _meeting_with_items(db_session, group)
    decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Satzung", item_id=item.id)
    )
    version = adopted_by(db_session, group, decision)
    cursor = settle(client, reader)

    update_decision(db_session, decision, DecisionValues(text="Satzung", item_id=secret.id))
    db_session.commit()
    hidden = pull(client, reader, cursor)
    assert ids(hidden, "bylaw_versions") == {str(version.id)}
    assert hidden["bylaw_versions"][0]["decision_id"] is None

    update_decision(db_session, decision, DecisionValues(text="Satzung", item_id=item.id))
    db_session.commit()
    shown = pull(client, reader, hidden["cursor"])
    assert ids(shown, "bylaw_versions") == {str(version.id)}
    assert shown["bylaw_versions"][0]["decision_id"] == str(decision.id)


def test_an_item_that_turns_confidential_and_public_numbers_the_version_of_its_decision(
    client: TestClient, db_session: Session, group: Group, reader: dict[str, str]
) -> None:
    """Flipping the flag of the item of the adopting decision hides and shows ``decision_id``."""
    meeting, _first, _second, (item, _secret, _other) = _meeting_with_items(db_session, group)
    decision = create_decision(
        db_session, group, meeting, DecisionValues(text="Satzung", item_id=item.id)
    )
    version = adopted_by(db_session, group, decision)
    cursor = settle(client, reader)

    update_item(db_session, group, item, ItemValues(title=item.title, confidential=True), None)
    db_session.commit()
    hidden = pull(client, reader, cursor)
    assert str(version.id) in ids(hidden, "bylaw_versions")
    assert hidden["bylaw_versions"][0]["decision_id"] is None

    update_item(db_session, group, item, ItemValues(title=item.title, confidential=False), None)
    db_session.commit()
    shown = pull(client, reader, hidden["cursor"])
    assert ids(shown, "bylaw_versions") == {str(version.id)}
    assert shown["bylaw_versions"][0]["decision_id"] == str(decision.id)
