# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the history routes of the objects of all modules (#923).

``GET`` and ``POST …/{id}/events`` come from one function (``tutti.history.api``) and are
registered for setlists, projects, tasks and the objects of the committee. The tests run the same
checks on each of them: add a correction and read it back, refuse a blank note, keep objects of
another group out (404) and ask for the right of the kind (403).
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_group
from tests.isolation_samples import build_foreign_objects
from tutti.config import Settings
from tutti.models import Group, ObjectEvent, Role
from tutti.modules import MODULES

# (path below /api/v1/g/{slug}, key of the object id in the samples, kind of the history)
OBJECTS = [
    ("/setlists/{setlist_id}", "noten.setlist"),
    ("/organisation/projects/{project_id}", "organisation.project"),
    ("/organisation/tasks/{task_id}", "organisation.task"),
    ("/committee/meetings/{meeting_id}", "ausschuss.meeting"),
    ("/committee/rubrics/{rubric_id}", "ausschuss.rubric"),
    ("/committee/templates/{committee_template_id}", "ausschuss.template"),
    ("/committee/seats/{seat_id}", "ausschuss.seat"),
    ("/committee/offices/{office_id}", "ausschuss.office"),
]


# Status a plain member gets when reading the history of each kind: the setlist history is open
# to members, the others ask for a right of the module (the kind's ``read_permission``)
READ_STATUS = {kind: (200,) if kind == "noten.setlist" else (403,) for _, kind in OBJECTS}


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
def samples(db_session: Session) -> tuple[dict[str, str], dict[str, str]]:
    """Creates two groups with every module on and one sample of each object in ``beispiel``.

    :param db_session: Database session of the test.
    :return: The ids of the objects of ``beispiel``, and the same ids again for the test of the
        other group ``fremd``, which has none of them.
    """
    own = make_group(db_session, "beispiel")
    other = make_group(db_session, "fremd")
    for group in (own, other):
        group.enabled_modules = [module.key for module in MODULES]
    db_session.commit()
    objects = build_foreign_objects(db_session, own)
    return objects, objects


def url(template: str, ids: dict[str, str], slug: str = "beispiel") -> str:
    """Builds the URL of the events of an object.

    :param template: Path with a placeholder for the id.
    :param ids: Ids of the samples.
    :param slug: Group of the URL.
    :return: Path of the events.
    """
    return f"/api/v1/g/{slug}{template.format(**ids)}/events"


def admin(idp: FakeIdp) -> dict[str, str]:
    """Headers of a token of an app admin, who holds every right of every group.

    :param idp: The fake IdP.
    :return: Bearer header.
    """
    return bearer(idp.token(groups=["tutti-admins"]))


@pytest.mark.parametrize(("template", "kind"), OBJECTS, ids=[kind for _, kind in OBJECTS])
def test_a_correction_is_added_and_listed(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    samples: tuple[dict[str, str], dict[str, str]],
    template: str,
    kind: str,
) -> None:
    """The correction comes back as an event and shows in the history of that object only."""
    ids, _ = samples
    headers = admin(idp)

    created = client.post(
        url(template, ids), json={"note": "  Tippfehler im Titel  "}, headers=headers
    )
    listed = client.get(url(template, ids), headers=headers)

    assert created.status_code == 201
    assert created.json()["event"] == "correction"
    assert created.json()["note"] == "Tippfehler im Titel"
    assert listed.status_code == 200
    assert "Tippfehler im Titel" in [item["note"] for item in listed.json()["items"]]
    stored = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.kind == kind, ObjectEvent.event == "correction")
    ).all()
    assert len(stored) == 1


@pytest.mark.parametrize(("template", "kind"), OBJECTS, ids=[kind for _, kind in OBJECTS])
def test_a_blank_note_is_refused(
    client: TestClient,
    idp: FakeIdp,
    samples: tuple[dict[str, str], dict[str, str]],
    template: str,
    kind: str,
) -> None:
    """Only spaces are no correction."""
    ids, _ = samples

    answer = client.post(url(template, ids), json={"note": "   "}, headers=admin(idp))

    assert answer.status_code == 422
    assert [error["field"] for error in answer.json()["detail"]["errors"]] == ["note"]


@pytest.mark.parametrize(("template", "kind"), OBJECTS, ids=[kind for _, kind in OBJECTS])
def test_an_object_of_another_group_is_not_found(
    client: TestClient,
    idp: FakeIdp,
    samples: tuple[dict[str, str], dict[str, str]],
    template: str,
    kind: str,
) -> None:
    """The id of an object of another group does not exist in this one."""
    _, ids = samples
    headers = admin(idp)

    assert client.get(url(template, ids, "fremd"), headers=headers).status_code == 404
    answer = client.post(url(template, ids, "fremd"), json={"note": "x"}, headers=headers)
    assert answer.status_code == 404


@pytest.mark.parametrize(("template", "kind"), OBJECTS, ids=[kind for _, kind in OBJECTS])
def test_a_plain_member_lacks_the_right(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    samples: tuple[dict[str, str], dict[str, str]],
    template: str,
    kind: str,
) -> None:
    """The kind names the right to add a correction; a plain member does not have it."""
    ids, _ = samples
    group = db_session.scalars(select(Group).where(Group.slug == "beispiel")).one()
    api_member(db_session, group, Role.MEMBER)
    headers = bearer(idp.token())

    assert client.post(url(template, ids), json={"note": "x"}, headers=headers).status_code == 403
    # Reading may need a right too (the committee kinds, projects, tasks); a setlist's history
    # is open to members, so only the 403 or the 200 of the kind's own rule is allowed here.
    assert client.get(url(template, ids), headers=headers).status_code in READ_STATUS[kind]
