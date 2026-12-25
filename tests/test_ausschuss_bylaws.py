# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the regulations of the club in the committee (#752): service and API.

Draft workflow, one statute per group, only drafts are edited, a version in force supersedes the
one before, ``version_at``, the comparison, and the rights: ``ausschuss.satzung`` reads the versions
in force and superseded ones and nothing else of the module, ``ausschuss.lesen`` reads them too,
``ausschuss.vorlagen`` maintains and sees drafts. Groups, names and texts are invented.
"""

from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import make_committee_meeting, make_group
from tutti.config import Settings
from tutti.models import (
    BylawKind,
    BylawStatus,
    CommitteeBylaw,
    CommitteeBylawVersion,
    CommitteeDecision,
    Group,
    GroupRole,
    Membership,
    ObjectEvent,
    Role,
    RolePermission,
)
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.bylaws import Change, ParagraphInput, SectionInput
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision

BASE = "/api/v1/g/beispiel/committee"
BYLAWS = f"{BASE}/bylaws"
SATZUNG = "ausschuss.satzung"
LESEN = "ausschuss.lesen"
VORLAGEN = "ausschuss.vorlagen"
SCHREIBEN = "ausschuss.schreiben"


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
def other_group(db_session: Session) -> Group:
    """Creates a second group ``nachbar`` with the module on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    group = make_group(db_session, "nachbar")
    group.enabled_modules = [*group.enabled_modules, "ausschuss"]
    db_session.commit()
    return group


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


def member_with(
    db: Session, group: Group, idp: FakeIdp, subject: str, *keys: str
) -> dict[str, str]:
    """Makes a member with exactly the permissions named.

    :param db: Database session.
    :param group: The group.
    :param idp: Fake IdP that signs the token.
    :param subject: OIDC subject of the user.
    :param keys: Permission keys; none gives a member without any right.
    :return: Authorization header.
    """
    membership: Membership = api_member(db, group, Role.MEMBER, subject=subject)
    role = GroupRole(group_id=group.id, name=f"Nur {'+'.join(keys) or 'nichts'} {subject}")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()
    return bearer(idp.token(sub=subject, email=f"{subject}@example.org"))


@pytest.fixture
def maintainer(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """A member who maintains the regulations (``ausschuss.vorlagen`` only).

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP.
    :return: Authorization header.
    """
    return member_with(db_session, group, idp, "sub-pflege", VORLAGEN)


@pytest.fixture
def member(db_session: Session, group: Group, idp: FakeIdp) -> dict[str, str]:
    """A member who holds ``ausschuss.satzung`` and nothing else of the module.

    :param db_session: Database session of the test.
    :param group: The group.
    :param idp: Fake IdP.
    :return: Authorization header.
    """
    return member_with(db_session, group, idp, "sub-mitglied", SATZUNG)


def sections(*entries: tuple[str, str | None, list[tuple[str | None, str]]]) -> list[SectionInput]:
    """Builds an outline for the service.

    :param entries: ``(number, heading, [(paragraph number, text)])`` per section.
    :return: The sections.
    """
    return [
        SectionInput(number, heading, [ParagraphInput(text, nr) for nr, text in paragraphs])
        for number, heading, paragraphs in entries
    ]


def statute_in_force(
    db: Session, group: Group, day: date = date(2020, 1, 1), label: str = "Fassung 2020"
) -> tuple[CommitteeBylaw, CommitteeBylawVersion]:
    """Creates a statute with one version in force from ``day``.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param day: First day it applies.
    :param label: Name of the version.
    :return: The regulation and its version in force.
    """
    bylaw = bylaws.create_bylaw(db, group, BylawKind.STATUTE, "Satzung")
    draft = bylaws.create_version(db, bylaw, None, label)
    bylaws.replace_outline(
        db,
        draft,
        sections(
            ("1", "Name", [("1", "Der Verein heißt Stadtkapelle Beispielstadt.")]),
            ("2", "Zweck", [("1", "Er pflegt die Blasmusik."), ("2", "Er ist gemeinnützig.")]),
            ("3", "Organe", [(None, "Organe sind:\n\n- die Versammlung\n- der Ausschuss")]),
        ),
    )
    bylaws.adopt_version(db, draft, adopted_on=day, adopted_by="Mitgliederversammlung")
    bylaws.put_in_force(db, draft, in_force_from=day)
    db.commit()
    return bylaw, draft


# --- Service -----------------------------------------------------------------------------------


def test_one_statute_per_group_but_other_regulations_are_free(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """A second statute is refused in a group, the other groups and kinds are not affected."""
    bylaws.create_bylaw(db_session, group, BylawKind.STATUTE, "Satzung")
    bylaws.create_bylaw(db_session, group, BylawKind.PROCEDURE, "Geschäftsordnung")
    bylaws.create_bylaw(db_session, group, BylawKind.PROCEDURE, "Wahlordnung")
    bylaws.create_bylaw(db_session, other_group, BylawKind.STATUTE, "Satzung")

    with pytest.raises(CommitteeError, match="schon eine Satzung"):
        bylaws.create_bylaw(db_session, group, BylawKind.STATUTE, "Zweite Satzung")
    other = bylaws.list_bylaws(db_session, group.id)[1]
    with pytest.raises(CommitteeError, match="schon eine Satzung"):
        bylaws.update_bylaw(db_session, other, kind=BylawKind.STATUTE)


def test_database_allows_one_statute_one_draft_and_one_version_in_force(
    db_session: Session, group: Group
) -> None:
    """The partial unique indexes hold even when the service is bypassed."""
    bylaw, _version = statute_in_force(db_session, group)
    db_session.add(CommitteeBylaw(group_id=group.id, kind=BylawKind.STATUTE, title="Doppelt"))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    for status in (BylawStatus.DRAFT, BylawStatus.DRAFT):
        db_session.add(
            CommitteeBylawVersion(
                bylaw_id=bylaw.id,
                group_id=bylaw.group_id,
                status=status,
            )
        )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()
    db_session.add(
        CommitteeBylawVersion(
            bylaw_id=bylaw.id,
            group_id=bylaw.group_id,
            status=BylawStatus.IN_FORCE,
            adopted_on=date(2021, 1, 1),
            in_force_from=date(2021, 1, 1),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_new_draft_is_a_copy_of_the_version_in_force_or_empty(
    db_session: Session, group: Group
) -> None:
    """The draft starts with the outline of the version in force; without one it is empty."""
    empty_bylaw = bylaws.create_bylaw(db_session, group, BylawKind.FEES, "Beitragsordnung")
    empty = bylaws.create_version(db_session, empty_bylaw, None)
    assert bylaws.outline_of(db_session, empty) == []
    assert empty.based_on_id is None

    bylaw, current = statute_in_force(db_session, group)
    draft = bylaws.create_version(db_session, bylaw, None, "Fassung 2027")
    copy = bylaws.outline_of(db_session, draft)
    original = bylaws.outline_of(db_session, current)

    assert draft.status == BylawStatus.DRAFT
    assert draft.based_on_id == current.id
    assert [(s.number, s.heading, [(p.number, p.text) for p in s.paragraphs]) for s in copy] == [
        (s.number, s.heading, [(p.number, p.text) for p in s.paragraphs]) for s in original
    ]
    assert {s.id for s in copy}.isdisjoint({s.id for s in original})
    with pytest.raises(CommitteeError, match="schon einen Entwurf"):
        bylaws.create_version(db_session, bylaw, None)


def test_only_a_draft_can_be_edited_renamed_or_deleted(db_session: Session, group: Group) -> None:
    """Adopted, in force and superseded versions are read-only."""
    bylaw, version = statute_in_force(db_session, group)

    with pytest.raises(CommitteeError, match="Nur ein Entwurf"):
        bylaws.replace_outline(db_session, version, sections(("1", None, [(None, "x")])))
    with pytest.raises(CommitteeError, match="Nur ein Entwurf"):
        bylaws.update_version_label(db_session, version, "Neu")
    with pytest.raises(CommitteeError, match="Nur ein Entwurf"):
        bylaws.delete_version(db_session, version)
    with pytest.raises(CommitteeError, match="beschlossenen Fassungen"):
        bylaws.delete_bylaw(db_session, bylaw)

    draft = bylaws.create_version(db_session, bylaw, None)
    bylaws.replace_outline(db_session, draft, sections(("1", "Neu", [(None, "Text")])))
    bylaws.adopt_version(db_session, draft, adopted_on=date(2026, 5, 1), adopted_by="MV")
    with pytest.raises(CommitteeError, match="Nur ein Entwurf"):
        bylaws.replace_outline(db_session, draft, sections(("1", None, [(None, "y")])))


def test_putting_a_version_in_force_supersedes_the_previous_one(
    db_session: Session, group: Group
) -> None:
    """Exactly one version is in force; the one before becomes superseded."""
    bylaw, first = statute_in_force(db_session, group, date(2020, 1, 1))
    draft = bylaws.create_version(db_session, bylaw, None, "Fassung 2026")
    bylaws.replace_outline(db_session, draft, sections(("1", "Name", [(None, "Anderer Name.")])))
    with pytest.raises(CommitteeError, match="beschlossene Fassung"):
        bylaws.put_in_force(db_session, draft, in_force_from=date(2026, 6, 1))
    bylaws.adopt_version(
        db_session, draft, adopted_on=date(2026, 5, 20), adopted_by="Mitgliederversammlung"
    )
    with pytest.raises(CommitteeError, match="nach der bisherigen"):
        bylaws.put_in_force(db_session, draft, in_force_from=date(2020, 1, 1))
    with pytest.raises(CommitteeError, match="fehlt"):
        bylaws.put_in_force(db_session, draft, in_force_from=None)

    bylaws.put_in_force(db_session, draft, in_force_from=date(2026, 6, 1))
    db_session.commit()
    db_session.refresh(first)

    assert (first.status, draft.status) == (BylawStatus.SUPERSEDED, BylawStatus.IN_FORCE)
    assert draft.in_force_from == date(2026, 6, 1)
    states = db_session.scalars(
        select(CommitteeBylawVersion.status).where(CommitteeBylawVersion.bylaw_id == bylaw.id)
    ).all()
    assert sorted(states) == [BylawStatus.IN_FORCE, BylawStatus.SUPERSEDED]


def test_adopting_needs_a_day_and_sections_and_a_decision_of_the_group(
    db_session: Session, group: Group, other_group: Group
) -> None:
    """The decision that adopted a version is stored; an empty draft cannot be adopted."""
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.OTHER, "Ehrenordnung")
    draft = bylaws.create_version(db_session, bylaw, None)
    with pytest.raises(CommitteeError, match="ohne Paragraphen"):
        bylaws.adopt_version(db_session, draft, adopted_on=date(2026, 1, 1), adopted_by="MV")
    bylaws.replace_outline(db_session, draft, sections(("1", None, [(None, "Text")])))
    with pytest.raises(CommitteeError, match="Datum des Beschlusses"):
        bylaws.adopt_version(db_session, draft, adopted_on=None, adopted_by="MV")
    meeting = make_committee_meeting(db_session, group)
    decision = create_decision(db_session, group, meeting, DecisionValues(text="Angenommen"))

    bylaws.adopt_version(
        db_session, draft, adopted_on=date(2026, 1, 1), adopted_by="MV", decision_id=decision.id
    )
    db_session.commit()
    assert draft.decision_id == decision.id
    assert draft.status == BylawStatus.ADOPTED

    db_session.delete(decision)
    db_session.commit()
    db_session.refresh(draft)
    assert draft.decision_id is None


def test_outline_rules_are_checked_with_german_messages(db_session: Session, group: Group) -> None:
    """Numbers are required and unique, paragraphs not empty."""
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.OTHER, "Ordnung")
    draft = bylaws.create_version(db_session, bylaw, None)

    with pytest.raises(CommitteeError, match="Nummer eines Paragraphen fehlt"):
        bylaws.replace_outline(db_session, draft, sections((" ", None, [])))
    with pytest.raises(CommitteeError, match="kommt doppelt vor"):
        bylaws.replace_outline(db_session, draft, sections(("1", None, []), ("1", None, [])))
    with pytest.raises(CommitteeError, match="Absatznummer"):
        bylaws.replace_outline(db_session, draft, sections(("1", None, [("1", "a"), ("1", "b")])))
    with pytest.raises(CommitteeError, match="nicht leer"):
        bylaws.replace_outline(db_session, draft, sections(("1", None, [(None, "  ")])))
    # A refused outline leaves the old one in place
    bylaws.replace_outline(db_session, draft, sections(("8a", "Neu", [(None, "Text")])))
    with pytest.raises(CommitteeError):
        bylaws.replace_outline(db_session, draft, sections(("1", None, [(None, "")])))
    assert [s.number for s in bylaws.outline_of(db_session, draft)] == ["8a"]


def test_version_at_returns_the_version_that_applied_on_a_day(
    db_session: Session, group: Group
) -> None:
    """Before the first day there is none; later days find the newest version up to them."""
    bylaw, first = statute_in_force(db_session, group, date(2020, 3, 1))
    second = bylaws.create_version(db_session, bylaw, None)
    bylaws.replace_outline(db_session, second, sections(("1", None, [(None, "Neu")])))
    bylaws.adopt_version(db_session, second, adopted_on=date(2024, 1, 5), adopted_by="MV")
    # An adopted version does not apply yet
    assert bylaws.version_at(db_session, bylaw, date(2030, 1, 1)).id == first.id
    bylaws.put_in_force(db_session, second, in_force_from=date(2024, 2, 1))
    db_session.commit()

    assert bylaws.version_at(db_session, bylaw, date(2020, 2, 29)) is None
    assert bylaws.version_at(db_session, bylaw, date(2020, 3, 1)).id == first.id
    assert bylaws.version_at(db_session, bylaw, date(2024, 1, 31)).id == first.id
    assert bylaws.version_at(db_session, bylaw, date(2024, 2, 1)).id == second.id
    assert bylaws.version_at(db_session, bylaw, date(2099, 1, 1)).id == second.id


def changes(result: list[bylaws.SectionChange]) -> dict[str, tuple[Change, list[Change]]]:
    """Condenses a comparison for the assertions.

    :param result: Output of ``bylaws.compare``.
    :return: Section number to the change of the section and those of its paragraphs.
    """
    return {s.number: (s.change, [p.change for p in s.paragraphs]) for s in result}


def test_compare_names_added_changed_removed_and_unchanged_exactly(
    db_session: Session, group: Group
) -> None:
    """The comparison lists per section number and paragraph what was added, changed, removed."""
    bylaw, first = statute_in_force(db_session, group)
    draft = bylaws.create_version(db_session, bylaw, None)
    bylaws.replace_outline(
        db_session,
        draft,
        sections(
            ("1", "Name", [("1", "Der Verein heißt Stadtkapelle Beispielstadt.")]),
            # Changed: paragraph 2 gone, paragraph 1 reworded, paragraph 3 new
            ("2", "Zweck", [("1", "Er pflegt die Blasmusik und das Brauchtum."), ("3", "Neu.")]),
            # Section 3 removed, 3a new
            ("3a", "Mitglieder", [(None, "Mitglied kann jeder werden.")]),
        ),
    )

    result = bylaws.compare(
        bylaws.outline_of(db_session, first), bylaws.outline_of(db_session, draft)
    )

    assert changes(result) == {
        "1": (Change.UNCHANGED, [Change.UNCHANGED]),
        "2": (Change.CHANGED, [Change.CHANGED, Change.REMOVED, Change.ADDED]),
        "3": (Change.REMOVED, [Change.REMOVED]),
        "3a": (Change.ADDED, [Change.ADDED]),
    }
    # Removed sections stand where they were, behind the one before
    assert [s.number for s in result] == ["1", "2", "3", "3a"]
    two = next(s for s in result if s.number == "2")
    assert (two.paragraphs[0].before, two.paragraphs[0].after) == (
        "Er pflegt die Blasmusik.",
        "Er pflegt die Blasmusik und das Brauchtum.",
    )
    assert [p.number for p in two.paragraphs] == ["1", "2", "3"]


def test_compare_recognises_a_pure_move_and_a_changed_heading() -> None:
    """Same number and text in another place is ``moved``; a heading alone counts as changed."""

    def outline(*numbers: str, heading: str = "A") -> list[bylaws.SectionView]:
        import uuid

        return [
            bylaws.SectionView(
                uuid.uuid4(),
                number,
                heading if number == "1" else "H",
                [bylaws.ParagraphView(uuid.uuid4(), "1", f"Text {number}")],
            )
            for number in numbers
        ]

    result = bylaws.compare(outline("1", "2", "3", "4"), outline("1", "3", "4", "2"))
    assert {s.number: s.change for s in result} == {
        "1": Change.UNCHANGED,
        "2": Change.MOVED,
        "3": Change.UNCHANGED,
        "4": Change.UNCHANGED,
    }

    result = bylaws.compare(outline("1", "2"), outline("1", "2", heading="B"))
    assert {s.number: s.change for s in result} == {"1": Change.CHANGED, "2": Change.UNCHANGED}
    assert [p.change for p in result[0].paragraphs] == [Change.UNCHANGED]


def test_unnumbered_paragraphs_match_by_place_and_whitespace_does_not_count(
    db_session: Session, group: Group
) -> None:
    """Paragraphs without a number pair up in order; line ends and edge blanks are ignored."""
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.OTHER, "Ordnung")
    old = bylaws.create_version(db_session, bylaw, None)
    bylaws.replace_outline(db_session, old, sections(("1", None, [(None, "Eins"), (None, "Zwei")])))
    bylaws.adopt_version(db_session, old, adopted_on=date(2020, 1, 1), adopted_by="MV")
    bylaws.put_in_force(db_session, old, in_force_from=date(2020, 1, 1))
    new = bylaws.create_version(db_session, bylaw, None)
    bylaws.replace_outline(
        db_session, new, sections(("1", None, [(None, " Eins\r\n"), (None, "Zwei geändert")]))
    )

    result = bylaws.compare(bylaws.outline_of(db_session, old), bylaws.outline_of(db_session, new))

    assert changes(result) == {"1": (Change.CHANGED, [Change.UNCHANGED, Change.CHANGED])}


def test_history_records_the_steps_without_the_text(db_session: Session, group: Group) -> None:
    """Every step leaves an event; the outline event counts, it never carries the text."""
    bylaw, version = statute_in_force(db_session, group)

    events = db_session.scalars(
        select(ObjectEvent)
        .where(ObjectEvent.group_id == group.id)
        .order_by(ObjectEvent.occurred_at)
    ).all()

    assert {(e.kind, e.event) for e in events} >= {
        ("ausschuss.bylaw", "created"),
        ("ausschuss.bylaw_version", "created"),
        ("ausschuss.bylaw_version", "outline"),
        ("ausschuss.bylaw_version", "status"),
    }
    outline = next(e for e in events if e.event == "outline")
    assert outline.data == {"sections": 3, "paragraphs": 4}
    assert "Blasmusik" not in str([e.data for e in events])
    assert version.id in {e.object_id for e in events}


def test_a_second_statute_from_a_concurrent_request_becomes_a_message(
    db_session: Session, group: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the check is passed twice at once, the unique index answers with the same message."""
    bylaws.create_bylaw(db_session, group, BylawKind.STATUTE, "Satzung")
    other = bylaws.create_bylaw(db_session, group, BylawKind.OTHER, "Ordnung")
    db_session.commit()
    monkeypatch.setattr(bylaws, "_check_statute_free", lambda *args, **kwargs: None)

    with pytest.raises(CommitteeError, match="Die Gruppe hat schon eine Satzung."):
        bylaws.create_bylaw(db_session, group, BylawKind.STATUTE, "Zweite")
    with pytest.raises(CommitteeError, match="Die Gruppe hat schon eine Satzung."):
        bylaws.update_bylaw(db_session, other, kind=BylawKind.STATUTE)

    # The session stays usable and nothing of the failed steps is left
    assert db_session.scalar(select(func.count()).select_from(CommitteeBylaw)) == 2
    assert [each.kind for each in bylaws.list_bylaws(db_session, group.id)].count(
        BylawKind.STATUTE
    ) == 1


# --- API: rights -------------------------------------------------------------------------------


def create_via_api(client: TestClient, headers: dict[str, str]) -> dict:
    """Creates the statute with an adopted and in-force version through the API.

    :param client: Test client.
    :param headers: Authorization of a maintainer.
    :return: ``{"bylaw": …, "version": …}`` as the API answered.
    """
    bylaw = client.post(BYLAWS, headers=headers, json={"kind": "statute", "title": "Satzung"})
    assert bylaw.status_code == 201, bylaw.text
    bylaw_id = bylaw.json()["id"]
    version = client.post(
        f"{BYLAWS}/{bylaw_id}/versions", headers=headers, json={"label": "Fassung 2020"}
    )
    assert version.status_code == 201
    version_id = version.json()["id"]
    patched = client.patch(
        f"{BYLAWS}/{bylaw_id}/versions/{version_id}",
        headers=headers,
        json={
            "sections": [
                {
                    "number": "1",
                    "heading": "Name",
                    "paragraphs": [{"number": "1", "text": "Der Verein heißt Beispielkapelle."}],
                },
                {"number": "2", "heading": "Zweck", "paragraphs": [{"text": "- Musik\n- Pflege"}]},
            ],
            "version": version.json()["version"],
        },
    )
    assert patched.status_code == 200, patched.text
    for body in (
        {"status": "adopted", "adopted_on": "2020-01-10", "adopted_by": "Mitgliederversammlung"},
        {"status": "in_force", "in_force_from": "2020-02-01"},
    ):
        step = client.post(
            f"{BYLAWS}/{bylaw_id}/versions/{version_id}/status", headers=headers, json=body
        )
        assert step.status_code == 200, step.text
    return {"bylaw": bylaw.json(), "version": step.json()}


def test_maintainer_runs_the_whole_workflow_through_the_api(
    client: TestClient, maintainer: dict[str, str]
) -> None:
    """Create, fill, adopt, put in force, list and read."""
    made = create_via_api(client, maintainer)
    bylaw_id = made["bylaw"]["id"]
    version = made["version"]

    assert version["status"] == "in_force"
    assert version["in_force_from"] == "2020-02-01"
    assert [s["number"] for s in version["sections"]] == ["1", "2"]
    assert version["sections"][1]["paragraphs"][0]["text"] == "- Musik\n- Pflege"
    listed = client.get(BYLAWS, headers=maintainer).json()
    assert [(b["title"], b["in_force_version_id"], b["draft_version_id"]) for b in listed] == [
        ("Satzung", version["id"], None)
    ]
    assert client.get(f"{BYLAWS}/{bylaw_id}", headers=maintainer).json()["kind"] == "statute"
    second = client.post(BYLAWS, headers=maintainer, json={"kind": "statute", "title": "Zweite"})
    assert second.status_code == 409
    renamed = client.patch(
        f"{BYLAWS}/{bylaw_id}", headers=maintainer, json={"title": "Vereinssatzung"}
    )
    assert renamed.json()["title"] == "Vereinssatzung"


def test_api_refuses_what_the_edit_rules_forbid(
    client: TestClient, maintainer: dict[str, str]
) -> None:
    """A version that is no draft cannot be changed or deleted, steps must follow in order."""
    made = create_via_api(client, maintainer)
    bylaw_id, version_id = made["bylaw"]["id"], made["version"]["id"]
    path = f"{BYLAWS}/{bylaw_id}/versions/{version_id}"

    assert client.patch(path, headers=maintainer, json={"label": "x"}).status_code == 409
    emptied = {"sections": [], "version": made["version"]["version"]}
    assert client.patch(path, headers=maintainer, json=emptied).status_code == 409
    assert client.delete(path, headers=maintainer).status_code == 409
    assert client.delete(f"{BYLAWS}/{bylaw_id}", headers=maintainer).status_code == 409
    skip = client.post(
        f"{path}/status",
        headers=maintainer,
        json={"status": "in_force", "in_force_from": "2021-01-01"},
    )
    assert skip.status_code == 409
    superseded = client.post(f"{path}/status", headers=maintainer, json={"status": "superseded"})
    assert superseded.status_code == 422

    draft = client.post(f"{BYLAWS}/{bylaw_id}/versions", headers=maintainer, json={})
    draft_id = draft.json()["id"]
    assert [s["number"] for s in draft.json()["sections"]] == ["1", "2"]
    assert (
        client.post(f"{BYLAWS}/{bylaw_id}/versions", headers=maintainer, json={}).status_code == 409
    )
    assert (
        client.delete(f"{BYLAWS}/{bylaw_id}/versions/{draft_id}", headers=maintainer).status_code
        == 204
    )
    assert (
        client.patch(f"{BYLAWS}/{bylaw_id}", headers=maintainer, json={"title": None}).status_code
        == 422
    )


def test_member_with_only_satzung_reads_versions_in_force_and_superseded(
    client: TestClient, maintainer: dict[str, str], member: dict[str, str]
) -> None:
    """The member sees what applies and what applied, never drafts or adopted versions."""
    made = create_via_api(client, maintainer)
    bylaw_id, first_id = made["bylaw"]["id"], made["version"]["id"]
    draft = client.post(f"{BYLAWS}/{bylaw_id}/versions", headers=maintainer, json={}).json()
    client.patch(
        f"{BYLAWS}/{bylaw_id}/versions/{draft['id']}",
        headers=maintainer,
        json={
            "sections": [{"number": "1", "paragraphs": [{"text": "Neuer Text."}]}],
            "version": draft["version"],
        },
    )

    # While only a draft exists beside the version in force, the member sees one version
    listed = client.get(f"{BYLAWS}/{bylaw_id}/versions", headers=member).json()
    assert [(v["id"], v["status"]) for v in listed] == [(first_id, "in_force")]
    assert (
        client.get(f"{BYLAWS}/{bylaw_id}/versions/{draft['id']}", headers=member).status_code == 404
    )
    assert client.get(f"{BYLAWS}/{bylaw_id}", headers=member).json()["draft_version_id"] is None
    assert (
        client.get(f"{BYLAWS}/{bylaw_id}", headers=maintainer).json()["draft_version_id"]
        == draft["id"]
    )

    # Adopted, not yet in force: still hidden
    client.post(
        f"{BYLAWS}/{bylaw_id}/versions/{draft['id']}/status",
        headers=maintainer,
        json={"status": "adopted", "adopted_on": "2026-05-01", "adopted_by": "MV"},
    )
    assert (
        client.get(f"{BYLAWS}/{bylaw_id}/versions/{draft['id']}", headers=member).status_code == 404
    )
    diff_hidden = client.get(
        f"{BYLAWS}/{bylaw_id}/versions/{first_id}/diff",
        headers=member,
        params={"to_version_id": draft["id"]},
    )
    assert diff_hidden.status_code == 404

    client.post(
        f"{BYLAWS}/{bylaw_id}/versions/{draft['id']}/status",
        headers=maintainer,
        json={"status": "in_force", "in_force_from": "2026-06-01"},
    )
    listed = client.get(f"{BYLAWS}/{bylaw_id}/versions", headers=member).json()
    assert [v["status"] for v in listed] == ["in_force", "superseded"]
    old = client.get(f"{BYLAWS}/{bylaw_id}/versions/{first_id}", headers=member)
    assert old.status_code == 200
    assert old.json()["sections"][0]["heading"] == "Name"
    # No write route opens with the right to read
    assert (
        client.post(BYLAWS, headers=member, json={"kind": "other", "title": "X"}).status_code == 403
    )
    assert client.post(f"{BYLAWS}/{bylaw_id}/versions", headers=member, json={}).status_code == 403
    assert (
        client.patch(f"{BYLAWS}/{bylaw_id}", headers=member, json={"title": "X"}).status_code == 403
    )
    assert client.delete(f"{BYLAWS}/{bylaw_id}", headers=member).status_code == 403


def test_regulation_without_a_public_version_is_hidden_from_readers(
    client: TestClient, maintainer: dict[str, str], member: dict[str, str]
) -> None:
    """A regulation that exists only as a draft is not listed and answers 404 for readers."""
    bylaw_id = client.post(
        BYLAWS, headers=maintainer, json={"kind": "youth", "title": "Jugendordnung"}
    ).json()["id"]
    client.post(f"{BYLAWS}/{bylaw_id}/versions", headers=maintainer, json={})

    assert client.get(BYLAWS, headers=member).json() == []
    assert client.get(f"{BYLAWS}/{bylaw_id}", headers=member).status_code == 404
    assert client.get(f"{BYLAWS}/{bylaw_id}/versions", headers=member).status_code == 404
    assert len(client.get(BYLAWS, headers=maintainer).json()) == 1


def test_who_may_read_and_who_may_not(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    maintainer: dict[str, str],
) -> None:
    """satzung, lesen and vorlagen read; schreiben alone and a member without rights get 403."""
    create_via_api(client, maintainer)
    reader = member_with(db_session, group, idp, "sub-leser", LESEN)
    writer = member_with(db_session, group, idp, "sub-schreiber", SCHREIBEN)
    nothing = member_with(db_session, group, idp, "sub-nichts")

    assert client.get(BYLAWS, headers=reader).status_code == 200
    assert len(client.get(BYLAWS, headers=reader).json()) == 1
    assert client.get(BYLAWS, headers=writer).status_code == 403
    assert client.get(BYLAWS, headers=nothing).status_code == 403
    assert client.get(BYLAWS).status_code == 401
    # A reader of the minutes reads, but does not maintain
    assert (
        client.post(BYLAWS, headers=reader, json={"kind": "other", "title": "X"}).status_code == 403
    )


def test_standard_member_role_reads_the_regulations(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, maintainer: dict[str, str]
) -> None:
    """The role "Mitglied" holds ``ausschuss.satzung`` (for_members) and so reads the statute."""
    create_via_api(client, maintainer)
    api_member(db_session, group, Role.MEMBER, subject="sub-standard")
    headers = bearer(idp.token(sub="sub-standard", email="sub-standard@example.org"))

    assert len(client.get(BYLAWS, headers=headers).json()) == 1
    assert (
        client.post(BYLAWS, headers=headers, json={"kind": "other", "title": "X"}).status_code
        == 403
    )


def test_satzung_opens_no_other_route_of_the_module(
    client: TestClient, member: dict[str, str]
) -> None:
    """Every route of the committee besides the regulations stays closed to the member."""
    for path in (
        BASE,
        f"{BASE}/meetings",
        f"{BASE}/decisions",
        f"{BASE}/topics",
        f"{BASE}/tasks",
        f"{BASE}/rubrics",
        f"{BASE}/search",
        f"{BASE}/overview",
    ):
        assert client.get(path, headers=member).status_code in (403, 404), path
    assert client.get(f"{BASE}/meetings", headers=member).status_code == 403
    assert client.get(f"{BASE}/mine/tasks", headers=member).status_code == 403


def test_module_off_and_foreign_group_answer_404(
    client: TestClient,
    db_session: Session,
    group: Group,
    other_group: Group,
    idp: FakeIdp,
    maintainer: dict[str, str],
) -> None:
    """A group without the module and the objects of another group are not there."""
    made = create_via_api(client, maintainer)
    bylaw_id, version_id = made["bylaw"]["id"], made["version"]["id"]
    foreign_member = member_with(db_session, other_group, idp, "sub-fremd", SATZUNG, VORLAGEN)
    foreign_path = "/api/v1/g/nachbar/committee/bylaws"

    # An object of the other group, asked in the own group of the caller
    assert client.get(f"{foreign_path}/{bylaw_id}", headers=foreign_member).status_code == 404
    assert (
        client.get(
            f"{foreign_path}/{bylaw_id}/versions/{version_id}", headers=foreign_member
        ).status_code
        == 404
    )
    assert client.get(f"{foreign_path}/{bylaw_id}/at", headers=foreign_member).status_code == 404
    assert client.get(foreign_path, headers=foreign_member).json() == []
    # The caller of the first group has no membership in the other one
    assert client.get(foreign_path, headers=maintainer).status_code == 404

    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(BYLAWS, headers=maintainer).status_code == 404
    assert (
        client.post(BYLAWS, headers=maintainer, json={"kind": "other", "title": "X"}).status_code
        == 404
    )


def test_version_of_another_regulation_and_foreign_decision_are_refused(
    client: TestClient,
    db_session: Session,
    other_group: Group,
    maintainer: dict[str, str],
) -> None:
    """A version only belongs to its regulation; a decision of another group cannot be linked."""
    made = create_via_api(client, maintainer)
    version_id = made["version"]["id"]
    other_bylaw = client.post(
        BYLAWS, headers=maintainer, json={"kind": "fees", "title": "Beiträge"}
    ).json()["id"]
    assert (
        client.get(f"{BYLAWS}/{other_bylaw}/versions/{version_id}", headers=maintainer).status_code
        == 404
    )

    meeting = make_committee_meeting(db_session, other_group)
    foreign = create_decision(db_session, other_group, meeting, DecisionValues(text="Fremd"))
    db_session.commit()
    draft = client.post(f"{BYLAWS}/{other_bylaw}/versions", headers=maintainer, json={}).json()
    client.patch(
        f"{BYLAWS}/{other_bylaw}/versions/{draft['id']}",
        headers=maintainer,
        json={
            "sections": [{"number": "1", "paragraphs": [{"text": "Betrag."}]}],
            "version": draft["version"],
        },
    )
    response = client.post(
        f"{BYLAWS}/{other_bylaw}/versions/{draft['id']}/status",
        headers=maintainer,
        json={
            "status": "adopted",
            "adopted_on": "2026-01-01",
            "adopted_by": "MV",
            "decision_id": str(foreign.id),
        },
    )
    assert response.status_code == 422
    assert db_session.scalar(select(CommitteeDecision.id).where(CommitteeDecision.id == foreign.id))


def test_decision_of_the_group_is_linked_and_shown_only_to_readers_of_the_minutes(
    client: TestClient,
    db_session: Session,
    group: Group,
    idp: FakeIdp,
    maintainer: dict[str, str],
    member: dict[str, str],
) -> None:
    """``decision_id`` needs the right to read the minutes and is shown only to such readers."""
    reader = member_with(db_session, group, idp, "sub-leser2", LESEN)
    maintaining_reader = member_with(db_session, group, idp, "sub-pflegeleser", VORLAGEN, LESEN)
    meeting = make_committee_meeting(db_session, group)
    decision = create_decision(db_session, group, meeting, DecisionValues(text="Satzung neu"))
    db_session.commit()
    bylaw_id = client.post(
        BYLAWS, headers=maintainer, json={"kind": "other", "title": "Ordnung"}
    ).json()["id"]
    draft = client.post(f"{BYLAWS}/{bylaw_id}/versions", headers=maintainer, json={}).json()
    path = f"{BYLAWS}/{bylaw_id}/versions/{draft['id']}"
    client.patch(
        path,
        headers=maintainer,
        json={
            "sections": [{"number": "1", "paragraphs": [{"text": "Text."}]}],
            "version": draft["version"],
        },
    )
    body = {
        "status": "adopted",
        "adopted_on": "2026-01-01",
        "adopted_by": "MV",
        "decision_id": str(decision.id),
    }
    # Without ausschuss.lesen the decision does not exist for the caller, as an unknown one
    blind = client.post(f"{path}/status", headers=maintainer, json=body)
    unknown = client.post(
        f"{path}/status",
        headers=maintainer,
        json={**body, "decision_id": "00000000-0000-4000-8000-000000000000"},
    )
    assert blind.status_code == unknown.status_code == 422
    assert blind.json() == unknown.json()
    assert db_session.get(CommitteeBylawVersion, draft["id"]).status == BylawStatus.DRAFT

    adopted = client.post(f"{path}/status", headers=maintaining_reader, json=body)
    assert adopted.status_code == 200
    assert adopted.json()["decision_id"] == str(decision.id)
    client.post(
        f"{path}/status",
        headers=maintainer,
        json={"status": "in_force", "in_force_from": "2026-02-01"},
    )

    assert client.get(path, headers=reader).json()["decision_id"] == str(decision.id)
    assert client.get(path, headers=member).json()["decision_id"] is None
    assert db_session.get(CommitteeBylawVersion, draft["id"]).decision_id == decision.id


# --- API: diff and day --------------------------------------------------------------------------


def test_diff_and_at_through_the_api(client: TestClient, maintainer: dict[str, str]) -> None:
    """The diff lists what changed per section; ``at`` finds the version of a day."""
    made = create_via_api(client, maintainer)
    bylaw_id, first_id = made["bylaw"]["id"], made["version"]["id"]
    draft = client.post(
        f"{BYLAWS}/{bylaw_id}/versions", headers=maintainer, json={"label": "2027"}
    ).json()
    client.patch(
        f"{BYLAWS}/{bylaw_id}/versions/{draft['id']}",
        headers=maintainer,
        json={
            "sections": [
                {
                    "number": "1",
                    "heading": "Name",
                    "paragraphs": [{"number": "1", "text": "Der Verein heißt Beispielkapelle."}],
                },
                {"number": "2", "heading": "Zweck", "paragraphs": [{"text": "- Musik"}]},
                {"number": "3", "heading": "Neu", "paragraphs": [{"text": "Etwas Neues."}]},
            ],
            "version": draft["version"],
        },
    )

    diff = client.get(
        f"{BYLAWS}/{bylaw_id}/versions/{first_id}/diff",
        headers=maintainer,
        params={"to_version_id": draft["id"]},
    )

    assert diff.status_code == 200
    body = diff.json()
    assert body["from_version"]["id"] == first_id
    assert body["to_version"]["id"] == draft["id"]
    assert [(s["number"], s["change"]) for s in body["sections"]] == [
        ("1", "unchanged"),
        ("2", "changed"),
        ("3", "added"),
    ]
    paragraph = body["sections"][1]["paragraphs"][0]
    assert (paragraph["before"], paragraph["after"]) == ("- Musik\n- Pflege", "- Musik")
    assert (
        client.get(f"{BYLAWS}/{bylaw_id}/versions/{first_id}/diff", headers=maintainer).status_code
        == 422
    )

    assert (
        client.get(
            f"{BYLAWS}/{bylaw_id}/at", headers=maintainer, params={"day": "2020-01-31"}
        ).status_code
        == 404
    )
    at = client.get(f"{BYLAWS}/{bylaw_id}/at", headers=maintainer, params={"day": "2020-02-01"})
    assert at.status_code == 200
    assert at.json()["id"] == first_id
    assert client.get(f"{BYLAWS}/{bylaw_id}/at", headers=maintainer).json()["id"] == first_id


# --- Pasted text and assistants ----------------------------------------------------------------


def test_parse_gives_a_preview_and_stores_nothing(
    client: TestClient,
    db_session: Session,
    group: Group,
    maintainer: dict[str, str],
    member: dict[str, str],
) -> None:
    """``parse`` answers sections and warnings for a draft, to the maintainer only."""
    bylaw = bylaws.create_bylaw(db_session, group, BylawKind.OTHER, "Ordnung")
    draft = bylaws.create_version(db_session, bylaw, None, None)
    db_session.commit()
    path = f"{BYLAWS}/{bylaw.id}/versions/{draft.id}/parse"
    text = "Vorspann\n§ 1 Name\n(1) Der Verein heißt X.\n§ 3 Sitz\n(1) Er sitzt in Y."

    answer = client.post(path, headers=maintainer, json={"text": text})

    assert answer.status_code == 200
    body = answer.json()
    assert [each["number"] for each in body["sections"]] == ["1", "3"]
    assert body["sections"][0]["paragraphs"] == [{"number": "1", "text": "Der Verein heißt X."}]
    assert "§ 2 fehlt." in body["warnings"]
    assert body["ignored"] == "Vorspann"
    assert bylaws.outline_of(db_session, draft) == []
    assert client.post(path, headers=member, json={"text": text}).status_code == 403
    assert client.post(path, headers=maintainer, json={}).status_code == 422


def test_parse_refuses_a_version_that_is_no_draft(
    client: TestClient, db_session: Session, group: Group, maintainer: dict[str, str]
) -> None:
    """A version in force answers 422 for ``parse``."""
    bylaw, version = statute_in_force(db_session, group)

    answer = client.post(
        f"{BYLAWS}/{bylaw.id}/versions/{version.id}/parse",
        headers=maintainer,
        json={"text": "§ 1 A"},
    )

    assert answer.status_code == 409


def test_an_assistant_cannot_adopt_or_put_in_force(
    app: FastAPI, settings: Settings, db_session: Session
) -> None:
    """Through the MCP server writing the outline works, the status steps answer 403 (#602)."""
    from tests.test_mcp_committee_tools import api, committee_group
    from tests.test_mcp_server import error_text, mcp_client
    from tests.test_mcp_server import member as mcp_member

    committee = committee_group(db_session)
    mcp_member(db_session, committee, extra_roles=("committee",))
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    with mcp_client(app, settings, db_session, fake) as test_client:
        created = api(
            test_client, fake, "POST", "/committee/bylaws", body={"kind": "other", "title": "O"}
        )
        assert not created["isError"], created
        bylaw = db_session.scalars(select(CommitteeBylaw)).one()
        draft = bylaws.create_version(db_session, bylaw, None, None)
        bylaws.replace_outline(db_session, draft, sections(("1", None, [(None, "Text.")])))
        db_session.commit()
        adopted = api(
            test_client,
            fake,
            "POST",
            f"/committee/bylaws/{bylaw.id}/versions/{draft.id}/status",
            body={"status": "adopted", "adopted_on": "2026-01-01"},
        )
    assert "403" in error_text(adopted) and "KI-Assistenten" in error_text(adopted)
    db_session.expire_all()
    assert db_session.get(CommitteeBylawVersion, draft.id).status == BylawStatus.DRAFT
