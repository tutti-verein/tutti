# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the members responsible for rubrics and topics of the committee (#842).

The service (set, read, effective union without doubles, refusal of foreign members, cascade on
leaving, change numbers for the sync, history), the web forms and the API below
``/api/v1/g/{slug}/committee`` and the account export round trip. Names are invented.
"""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_rubric, make_user
from tests.helpers import log_in
from tests.test_ausschuss_meeting_pages import with_permissions
from tests.test_ausschuss_setup_api import give
from tutti.config import Settings
from tutti.groups.roles import COMMITTEE_KEY, standard_role
from tutti.models import (
    CommitteeRubricResponsible,
    CommitteeTopic,
    CommitteeTopicResponsible,
    Group,
    Membership,
    ObjectEvent,
    Role,
)
from tutti.modules.ausschuss.access import READ, TEMPLATES, WRITE
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.responsibles import (
    effective_responsibles,
    effective_responsibles_of,
    rubric_responsibles_of,
    set_rubric_responsibles,
    set_topic_responsibles,
    topic_responsibles_of,
)
from tutti.modules.ausschuss.topics import TopicValues, create_topic

BASE = "/g/beispiel/committee"
API = "/api/v1/g/beispiel/committee"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the module Ausschuss switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


@pytest.fixture
def people(db_session: Session, group: Group) -> dict[str, Membership]:
    """Adds three members of the group.

    :return: The memberships by first name.
    """
    return {
        name: add_member(db_session, group, make_user(db_session, f"{name} Beispiel"))
        for name in ("Anna", "Bernd", "Clara")
    }


def new_topic(db: Session, group: Group, rubric=None, title: str = "Jugendkonzert"):  # noqa: ANN001, ANN201
    """Creates a topic through the service.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param rubric: Rubric of the topic, or none.
    :param title: Title.
    :return: The topic.
    """
    topic = create_topic(
        db, group, TopicValues(title=title, rubric_id=rubric.id if rubric else None)
    )
    db.commit()
    return topic


def seq(db: Session, topic: CommitteeTopic) -> int:
    """Reads the change number of a topic from the database.

    :param db: Database session.
    :param topic: The topic.
    :return: Its `change_seq`.
    """
    db.expire_all()
    return db.scalar(select(CommitteeTopic.change_seq).where(CommitteeTopic.id == topic.id)) or 0


def names(entries) -> list[str]:  # noqa: ANN001
    """Lists the first names of responsibles.

    :param entries: Responsibles.
    :return: Their first names.
    """
    return [each.name.split()[0] for each in entries]


# --- Service ----------------------------------------------------------------------------------


def test_set_and_list_responsibles_of_rubric_and_topic(
    db_session: Session, group: Group, people: dict[str, Membership]
) -> None:
    """Setting replaces the list, doubles count once, nothing changes the second time."""
    rubric = make_rubric(db_session, group)
    topic = new_topic(db_session, group, rubric)

    assert set_rubric_responsibles(
        db_session, group, rubric, [people["Bernd"].id, people["Anna"].id, people["Anna"].id]
    )
    assert set_topic_responsibles(db_session, group, topic, [people["Clara"].id])
    db_session.commit()

    assert names(rubric_responsibles_of(db_session, [rubric])[rubric.id]) == ["Anna", "Bernd"]
    assert names(topic_responsibles_of(db_session, [topic])[topic.id]) == ["Clara"]
    assert not set_rubric_responsibles(
        db_session, group, rubric, [people["Anna"].id, people["Bernd"].id]
    )
    assert set_rubric_responsibles(db_session, group, rubric, [people["Bernd"].id])
    assert set_rubric_responsibles(db_session, group, rubric, [])
    db_session.commit()
    assert rubric_responsibles_of(db_session, [rubric])[rubric.id] == []


def test_effective_responsibles_are_the_union_without_doubles(
    db_session: Session, group: Group, people: dict[str, Membership]
) -> None:
    """The rubric's members apply to every topic, a topic adds its own, each member once."""
    rubric = make_rubric(db_session, group)
    first = new_topic(db_session, group, rubric, "Eins")
    second = new_topic(db_session, group, rubric, "Zwei")
    loose = new_topic(db_session, group, None, "Ohne Rubrik")
    set_rubric_responsibles(db_session, group, rubric, [people["Anna"].id, people["Bernd"].id])
    set_topic_responsibles(db_session, group, first, [people["Bernd"].id, people["Clara"].id])
    set_topic_responsibles(db_session, group, loose, [people["Clara"].id])
    db_session.commit()

    assert names(effective_responsibles(db_session, first)) == ["Anna", "Bernd", "Clara"]
    batch = effective_responsibles_of(db_session, [first, second, loose])
    assert names(batch[second.id]) == ["Anna", "Bernd"]
    assert names(batch[loose.id]) == ["Clara"]


def test_batch_reads_use_a_fixed_number_of_queries(
    db_session: Session, group: Group, people: dict[str, Membership]
) -> None:
    """Many topics cost no query more than one."""
    rubric = make_rubric(db_session, group)
    topics = [new_topic(db_session, group, rubric, f"Thema {n}") for n in range(8)]
    set_rubric_responsibles(db_session, group, rubric, [people["Anna"].id])
    for topic in topics:
        set_topic_responsibles(db_session, group, topic, [people["Bernd"].id])
    db_session.commit()
    # Load the topics once, so the count measures the reads of the responsibles only
    db_session.refresh(rubric)
    for topic in topics:
        db_session.refresh(topic)

    count: list[int] = []

    def counter(*args: object) -> None:
        count.append(1)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", counter)
    try:
        effective_responsibles_of(db_session, topics[:2])
        small = len(count)
        count.clear()
        effective_responsibles_of(db_session, topics)
        large = len(count)
    finally:
        event.remove(engine, "before_cursor_execute", counter)
    assert large == small


def test_a_member_of_another_group_is_refused(
    db_session: Session, group: Group, people: dict[str, Membership]
) -> None:
    """Nothing is written when one of the members belongs to another group."""
    other = make_group(db_session, "nachbar")
    stranger = add_member(db_session, other, make_user(db_session, "Fremd Fremd"))
    rubric = make_rubric(db_session, group)
    topic = new_topic(db_session, group, rubric)

    with pytest.raises(CommitteeError):
        set_topic_responsibles(db_session, group, topic, [people["Anna"].id, stranger.id])
    with pytest.raises(CommitteeError):
        set_rubric_responsibles(db_session, group, rubric, [stranger.id])

    assert names(topic_responsibles_of(db_session, [topic])[topic.id]) == []


def test_a_member_who_leaves_disappears_and_the_topics_are_renumbered(
    db_session: Session, group: Group, people: dict[str, Membership]
) -> None:
    """The rows go with the membership, and the sync numbers the topics of both lists."""
    rubric = make_rubric(db_session, group)
    via_rubric = new_topic(db_session, group, rubric, "Über die Rubrik")
    own = new_topic(db_session, group, None, "Eigenes")
    untouched = new_topic(db_session, group, None, "Unberührt")
    set_rubric_responsibles(db_session, group, rubric, [people["Anna"].id])
    set_topic_responsibles(db_session, group, own, [people["Anna"].id, people["Bernd"].id])
    db_session.commit()
    seqs = {t.id: seq(db_session, t) for t in (via_rubric, own, untouched)}

    db_session.delete(people["Anna"])
    db_session.commit()
    db_session.expire_all()

    assert not db_session.scalars(select(CommitteeRubricResponsible)).all()
    assert [r.membership_id for r in db_session.scalars(select(CommitteeTopicResponsible))] == [
        people["Bernd"].id
    ]
    assert seq(db_session, via_rubric) > seqs[via_rubric.id]
    assert seq(db_session, own) > seqs[own.id]
    assert seq(db_session, untouched) == seqs[untouched.id]


def test_changes_renumber_topics_and_write_history(
    db_session: Session, group: Group, people: dict[str, Membership]
) -> None:
    """A topic's own list renumbers it; a rubric's list renumbers all its topics; both log."""
    rubric = make_rubric(db_session, group)
    inside = new_topic(db_session, group, rubric, "Drin")
    outside = new_topic(db_session, group, None, "Draußen")
    before = {t.id: seq(db_session, t) for t in (inside, outside)}

    set_rubric_responsibles(db_session, group, rubric, [people["Anna"].id])
    db_session.commit()
    assert seq(db_session, inside) > before[inside.id]
    assert seq(db_session, outside) == before[outside.id]

    set_topic_responsibles(db_session, group, outside, [people["Bernd"].id])
    db_session.commit()
    assert seq(db_session, outside) > before[outside.id]
    events = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.event == "responsibles")
    ).all()
    assert {event.object_id for event in events} == {rubric.id, outside.id}
    assert next(e for e in events if e.object_id == outside.id).data == {
        "responsibles": [[], ["Bernd Beispiel"]]
    }


# --- Web ---------------------------------------------------------------------------------------


def login_as(
    client: TestClient, settings: Settings, db: Session, group: Group, name: str, *keys: str
) -> None:
    """Logs in a member whose only role holds exactly the given permissions.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db: Database session.
    :param group: The group.
    :param name: Name of the member and of the role, unique per test.
    :param keys: Permission keys.
    """
    user, _membership = with_permissions(db, group, name, *keys)
    log_in(client, user, settings)


def test_topic_form_sets_responsibles_and_refuses_foreign_members(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    people: dict[str, Membership],
) -> None:
    """The form needs ``ausschuss.schreiben``; a foreign member comes back as a toast."""
    topic = new_topic(db_session, group)
    other = make_group(db_session, "nachbar")
    stranger = add_member(db_session, other, make_user(db_session, "Fremd Fremd"))
    login_as(client, settings, db_session, group, "Nur lesen", READ)
    url = f"{BASE}/topics/{topic.id}/responsibles"
    assert client.post(url, data={"membership_id": [str(people["Anna"].id)]}).status_code == 403

    login_as(client, settings, db_session, group, "Schreiber", READ, WRITE)
    saved = client.post(
        url,
        data={"membership_id": [str(people["Anna"].id), str(people["Bernd"].id)]},
        follow_redirects=True,
    )
    assert saved.status_code == 200
    refused = client.post(url, data={"membership_id": [str(stranger.id)]}, follow_redirects=True)
    assert "gehört nicht zur Gruppe" in refused.text
    db_session.expire_all()
    assert names(topic_responsibles_of(db_session, [topic])[topic.id]) == ["Anna", "Bernd"]

    assert client.post(url, data={}).status_code == 200
    db_session.expire_all()
    assert topic_responsibles_of(db_session, [topic])[topic.id] == []


def test_rubric_form_needs_the_templates_right(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    people: dict[str, Membership],
) -> None:
    """Whoever may edit rubrics may set their responsibles; a rubric of another group is 404."""
    rubric = make_rubric(db_session, group)
    foreign = make_rubric(db_session, make_group(db_session, "nachbar"), "Fremd")
    login_as(client, settings, db_session, group, "Schreiber", READ, WRITE)
    url = f"{BASE}/rubrics/{rubric.id}/responsibles"
    assert client.post(url, data={"membership_id": [str(people["Anna"].id)]}).status_code == 403

    login_as(client, settings, db_session, group, "Vorlagen", READ, TEMPLATES)
    allowed = client.post(url, data={"membership_id": [str(people["Anna"].id)]})
    assert allowed.status_code == 200
    db_session.expire_all()
    assert names(rubric_responsibles_of(db_session, [rubric])[rubric.id]) == ["Anna"]
    assert client.post(f"{BASE}/rubrics/{foreign.id}/responsibles", data={}).status_code == 404


# --- API ---------------------------------------------------------------------------------------


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


@pytest.fixture
def maintainer(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """Makes the API user a member with the role Ausschuss.

    :return: Authorization header.
    """
    membership = api_member(db_session, group, Role.MEMBER)
    membership.roles = [standard_role(db_session, group.id, COMMITTEE_KEY)]
    db_session.commit()
    return bearer(idp.token())


def test_api_reads_and_writes_responsibles(
    client: TestClient,
    db_session: Session,
    group: Group,
    people: dict[str, Membership],
    maintainer: dict[str, str],
) -> None:
    """PATCH replaces the list; rubric and topic show own and effective responsibles."""
    rubric = make_rubric(db_session, group)
    topic = new_topic(db_session, group, rubric)
    anna, bernd = str(people["Anna"].id), str(people["Bernd"].id)

    changed = client.patch(
        f"{API}/rubrics/{rubric.id}", headers=maintainer, json={"responsible_ids": [anna]}
    )
    assert changed.status_code == 200
    assert changed.json()["responsible_ids"] == [anna]
    assert changed.json()["responsibles"] == [{"membership_id": anna, "name": "Anna Beispiel"}]
    patched = client.patch(
        f"{API}/topics/{topic.id}", headers=maintainer, json={"responsible_ids": [bernd, anna]}
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body["responsible_ids"] == [anna, bernd]
    assert [each["name"] for each in body["effective_responsibles"]] == [
        "Anna Beispiel",
        "Bernd Beispiel",
    ]
    listed = client.get(f"{API}/topics", headers=maintainer).json()["items"]
    assert listed[0]["effective_responsibles"] == body["effective_responsibles"]
    assert client.get(f"{API}/topics/{topic.id}", headers=maintainer).json()["responsibles"]
    assert client.get(f"{API}/rubrics", headers=maintainer).json()[0]["responsible_ids"] == [anna]

    cleared = client.patch(
        f"{API}/topics/{topic.id}", headers=maintainer, json={"responsible_ids": []}
    )
    assert cleared.json()["responsibles"] == []
    assert [e["name"] for e in cleared.json()["effective_responsibles"]] == ["Anna Beispiel"]


def test_api_refuses_foreign_members_and_missing_rights(
    client: TestClient,
    db_session: Session,
    group: Group,
    people: dict[str, Membership],
    maintainer: dict[str, str],
    idp: FakeIdp,
) -> None:
    """A foreign member and ``null`` are 422, a reader may not change anything (403)."""
    rubric = make_rubric(db_session, group)
    topic = new_topic(db_session, group, rubric)
    stranger = add_member(
        db_session, make_group(db_session, "nachbar"), make_user(db_session, "Fremd Fremd")
    )

    for path in (f"topics/{topic.id}", f"rubrics/{rubric.id}"):
        wrong = client.patch(
            f"{API}/{path}", headers=maintainer, json={"responsible_ids": [str(stranger.id)]}
        )
        assert wrong.status_code == 422
        null = client.patch(f"{API}/{path}", headers=maintainer, json={"responsible_ids": None})
        assert null.status_code == 422

    reader = api_member(db_session, group, Role.MEMBER, subject="sub-reader")
    give(db_session, group, reader, READ)
    headers = bearer(idp.token(sub="sub-reader", email="reader@example.org"))
    for path in (f"topics/{topic.id}", f"rubrics/{rubric.id}"):
        denied = client.patch(f"{API}/{path}", headers=headers, json={"responsible_ids": []})
        assert denied.status_code == 403


# --- Export and import -------------------------------------------------------------------------


def test_responsibles_survive_the_export_and_import(
    db_session: Session, settings: Settings, tmp_path: Path
) -> None:
    """Responsibles of rubrics and topics travel as members and map to the same-named member."""
    from tests.test_accounts import exported_archive, second_account
    from tutti.groups.account_import import import_archive

    owner = make_user(db_session, "Besitzerin Beispiel")
    account = second_account(db_session, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt", account)
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    membership = db_session.scalars(
        select(Membership).where(Membership.group_id == group.id, Membership.user_id == owner.id)
    ).first() or add_member(db_session, group, owner)
    rubric = make_rubric(db_session, group)
    topic = new_topic(db_session, group, rubric)
    set_rubric_responsibles(db_session, group, rubric, [membership.id])
    set_topic_responsibles(db_session, group, topic, [membership.id])
    db_session.commit()
    archive = exported_archive(db_session, settings, account)

    importer = make_user(db_session, "Besitzerin Beispiel")
    _account, notes = import_archive(db_session, settings, archive, [importer])
    db_session.commit()

    assert notes == []
    new_membership = db_session.scalars(
        select(Membership).where(Membership.user_id == importer.id)
    ).one()
    assert (
        db_session.scalar(
            select(CommitteeRubricResponsible).where(
                CommitteeRubricResponsible.membership_id == new_membership.id
            )
        )
        is not None
    )
    assert (
        db_session.scalar(
            select(CommitteeTopicResponsible).where(
                CommitteeTopicResponsible.membership_id == new_membership.id
            )
        )
        is not None
    )


# --- Pages -------------------------------------------------------------------------------------


def test_rubric_page_shows_responsibles_and_the_dialog(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    people: dict[str, Membership],
) -> None:
    """The rubric page names the responsibles (or nobody) and has a dialog with ticked members."""
    rubric = make_rubric(db_session, group, "Finanzen")
    empty = make_rubric(db_session, group, "Jugend")
    set_rubric_responsibles(db_session, group, rubric, [people["Anna"].id, people["Clara"].id])
    db_session.commit()
    login_as(client, settings, db_session, group, "Vorlagen", READ, TEMPLATES)
    page = client.get(f"{BASE}/rubrics").text
    assert "Anna Beispiel, Clara Beispiel" in page
    assert "Niemand" in page
    assert f'id="responsibles-rubric-{rubric.id}"' in page
    assert f'action="{BASE}/rubrics/{rubric.id}/responsibles"' in page
    assert f'id="responsibles-rubric-{empty.id}"' in page
    ticked = page.split(f'id="responsibles-rubric-{rubric.id}"')[1].split("</form>")[0]
    assert ticked.count(" checked") == 2
    assert "Bernd Beispiel" in ticked


def test_topic_page_marks_responsibles_of_the_rubric(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    people: dict[str, Membership],
) -> None:
    """Topic page and list show the effective responsibles; only the own ones are ticked."""
    rubric = make_rubric(db_session, group, "Finanzen")
    topic = new_topic(db_session, group, rubric)
    set_rubric_responsibles(db_session, group, rubric, [people["Anna"].id])
    set_topic_responsibles(db_session, group, topic, [people["Bernd"].id])
    db_session.commit()
    login_as(client, settings, db_session, group, "Schreiber", READ, WRITE)
    page = client.get(f"{BASE}/topics/{topic.id}").text
    assert 'Anna Beispiel <span class="small nw-muted"' in page and "(Rubrik)" in page
    assert "Bernd Beispiel" in page
    assert "Die Verantwortlichen der Rubrik gelten automatisch auch für dieses Thema." in page
    dialog = page.split('id="topic-responsibles-modal"')[1].split("</form>")[0]
    assert dialog.count(" checked") == 1
    listing = client.get(f"{BASE}/topics").text
    assert "Verantwortlich:" in listing and "Anna Beispiel" in listing

    login_as(client, settings, db_session, group, "Nur lesen", READ)
    read_only = client.get(f"{BASE}/topics/{topic.id}").text
    assert "Anna Beispiel" in read_only
    assert "topic-responsibles-modal" not in read_only
