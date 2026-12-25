# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of history entries whose details have another form than the app writes (#1266).

An account archive may bring any JSON object as the details of an event. Such an entry shows only
what happened; the page and the API keep answering, and the log tells about it without the
details. All data are invented.
"""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_project, make_score_set, make_user
from tests.helpers import HTMX, log_in
from tutti.config import Settings
from tutti.history import views
from tutti.history.kinds import HistoryKind
from tutti.history.service import record_event
from tutti.models import ObjectEvent, Role
from tutti.modules import MODULES

KINDS = [kind for module in MODULES for kind in module.history_kinds]
# Every detail the page or a module reads, so one entry meets all of them
NAMES = [
    "active_from",
    "amount",
    "answer",
    "assignees",
    "attached",
    "author",
    "by",
    "category",
    "changed",
    "changes",
    "checklist",
    "cleared",
    "condition",
    "counted",
    "counter",
    "cost",
    "data",
    "date",
    "days",
    "description",
    "done_on",
    "due_on",
    "entries",
    "entries_summary",
    "events",
    "files",
    "income",
    "issued_on",
    "item",
    "kind",
    "labels",
    "level",
    "lending_group",
    "name",
    "note",
    "number",
    "old",
    "on",
    "origin",
    "part",
    "parts",
    "person",
    "position",
    "quantity",
    "reason",
    "recipient_name",
    "recipients",
    "remaining",
    "report",
    "responsibles",
    "result",
    "returned_on",
    "revoked",
    "role",
    "scope",
    "sections",
    "status",
    "storage_location",
    "terms",
    "title",
    "unit",
    "value",
]
SHAPES: dict[str, Any] = {
    "number": 5,
    "text": "Geheim",
    "list": ["Geheim"],
    "nested": {"Geheim": None},
    "deep": [{"Geheim": ["Geheim"]}, None],
    "yes": True,
}


def entry(event: str, data: dict[str, Any]) -> ObjectEvent:
    """Builds an event as an import could leave it.

    :param event: What happened.
    :param data: The details.
    :return: The event, not stored.
    """
    return ObjectEvent(
        id=uuid.uuid4(), event=event, occurred_at=datetime.now(UTC), data=data, note="Notiz"
    )


# gettext warns about a count that is no number before it works without it
@pytest.mark.filterwarnings("ignore:Plural value must be an integer:DeprecationWarning")
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("kind", KINDS, ids=lambda kind: kind.key)
def test_no_event_of_any_kind_breaks_on_odd_details(kind: HistoryKind, shape: str) -> None:
    """Every event of every module gives an answer of the API and a part of the page."""
    for event in {**kind.all_events(), "unbekannt": ""}:
        for names in (NAMES, *([name] for name in NAMES)):
            stored = entry(event, dict.fromkeys(names, SHAPES[shape]))
            before = dict(stored.data)
            answer = views.event_out(kind, stored, True)
            assert answer.event == event and answer.note == "Notiz"
            assert isinstance(answer.data, dict)
            view = views.page_event(kind, views.visible_event(stored, True))
            assert view.event == event
            assert stored.data == before


@pytest.mark.parametrize(
    ("event", "data"),
    [
        ("updated", {"changes": ["Geheim"]}),
        ("shifted", {"days": "Geheim"}),
        ("files_added", {"files": 5}),
    ],
)
def test_the_pages_show_only_what_happened(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
    event: str,
    data: dict[str, Any],
) -> None:
    """Project and score set answer 200, sound entries keep their details, the log names no data."""
    group = make_group(db_session, "beispiel")
    group.enabled_modules = [*group.enabled_modules, "organisation"]
    user = make_user(db_session, "Erika Muster")
    add_member(db_session, group, user, Role.EDITOR)
    project, score = make_project(db_session, group), make_score_set(db_session, group, "Marsch")
    paths = {
        "organisation.project": (project.id, f"organisation/projects/{project.id}"),
        "noten.score_set": (score.id, f"scores/{score.id}"),
    }
    for kind, (object_id, _path) in paths.items():
        for name, details in (
            ("updated", {"changes": {"location": ["Halle", "Dorfplatz"]}}),
            (event, data),
        ):
            record_event(
                db_session,
                group_id=group.id,
                kind=kind,
                object_id=object_id,
                event=name,
                data=details,
                note="Hinweis",
            )
    db_session.commit()
    log_in(client, user, settings)
    known = {each.key: each.all_events() for each in KINDS}

    for kind, (_id, path) in paths.items():
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="tutti.history"):
            page = client.get(f"/g/beispiel/{path}/history", headers=HTMX)
        assert page.status_code == 200
        assert page.text.count("Hinweis") == 2
        assert "Halle → Dorfplatz" in page.text
        assert "Geheim" not in page.text and "Geheim" not in caplog.text
        assert "Erika" not in caplog.text
        assert len(caplog.records) == 1
        # What the kind does not know may be any text from an archive
        assert f"({kind}, {event if event in known[kind] else 'unknown event'})" in caplog.text
        assert "_history_details.html" in caplog.text


def test_the_api_answers_without_the_details_it_cannot_describe(
    app: FastAPI,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A module that fails on an entry gives no details and a log entry, not an error 500."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    group = make_group(db_session, "beispiel")
    api_member(db_session, group, Role.EDITOR)
    score = make_score_set(db_session, group, "Marsch")
    db_session.commit()

    def broken(self: HistoryKind, event: str, data: dict[str, Any]) -> dict[str, Any]:
        """Fails like a module that meets an unexpected form.

        :param event: Stored event.
        :param data: Stored details.
        :raises ValueError: always, with the details in its text.
        """
        raise ValueError(f"Geheim {data}")

    monkeypatch.setattr(HistoryKind, "shown_data", broken)
    with caplog.at_level(logging.ERROR, logger="tutti.history"):
        answer = client.get(
            f"/api/v1/g/beispiel/scores/{score.id}/events", headers=bearer(idp.token())
        )
    assert answer.status_code == 200
    assert [each["data"] for each in answer.json()["items"]] == [{}]
    assert "ValueError" in caplog.text
    assert "Geheim" not in caplog.text and "Marsch" not in caplog.text
