# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the setup pages of the regulations of the club in the administration (#752).

``ausschuss.vorlagen`` opens them (403 for ``ausschuss.satzung`` and ``ausschuss.lesen``, 404 for
another group and a module switched off), pasted text is shown as a preview without storing and
replaces the outline only when taken over, a version in force cannot be edited and the steps
adopted and in force work on the pages. Groups, names and texts are invented.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_committee_meeting, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import (
    BylawKind,
    BylawStatus,
    CommitteeBylaw,
    CommitteeBylawVersion,
    Group,
    GroupRole,
    Role,
    RolePermission,
    User,
)
from tutti.modules.ausschuss import bylaws
from tutti.modules.ausschuss.access import READ, SATZUNG, TEMPLATES
from tutti.modules.ausschuss.bylaw_routes import outline_stamp
from tutti.modules.ausschuss.bylaws import ParagraphInput, SectionInput
from tutti.modules.ausschuss.decisions import DecisionValues, create_decision

BASE = "/g/beispiel/committee/bylaws"
PASTED = (
    "Satzung der Stadtkapelle\n§ 1 Name\n(1) Der Verein heißt Stadtkapelle Beispielstadt.\n"
    "§ 2 Zweck\n(1) Der Verein pflegt\ndie Blasmusik.\n(2) Er ist gemeinnützig.\n§ 4 Organe\n"
    "(1) Organe sind:\na) die Versammlung\nb) der Ausschuss"
)


def with_permissions(db: Session, group: Group, name: str, *keys: str) -> User:
    """Creates a member whose only role holds exactly the given permissions.

    :param db: Database session of the test.
    :param group: The group.
    :param name: Name of the user.
    :param keys: Permission keys of the role.
    :return: The user.
    """
    user = make_user(db, name)
    membership = add_member(db, group, user, Role.MEMBER)
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=key) for key in keys]
    db.add(role)
    membership.roles = [role]
    db.commit()
    return user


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
def maintainer(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> TestClient:
    """Logs in a member who reads the minutes and maintains the regulations.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db_session: Database session of the test.
    :param group: The group.
    :return: The logged-in client.
    """
    log_in(client, with_permissions(db_session, group, "Pflege", READ, TEMPLATES), settings)
    return client


def make_draft(db: Session, group: Group) -> tuple[CommitteeBylaw, CommitteeBylawVersion]:
    """Creates a statute with a draft of two sections.

    :param db: Database session, committed at the end.
    :param group: The group.
    :return: The regulation and the draft.
    """
    bylaw = bylaws.create_bylaw(db, group, BylawKind.STATUTE, "Satzung")
    draft = bylaws.create_version(db, bylaw, None, "Fassung 2027")
    bylaws.replace_outline(
        db,
        draft,
        [
            SectionInput("1", "Name", [ParagraphInput("Der Verein heißt X.", "1")]),
            SectionInput(
                "2", "Zweck", [ParagraphInput("Eins.", "1"), ParagraphInput("Zwei.", "2")]
            ),
        ],
    )
    db.commit()
    return bylaw, draft


def outline_numbers(db: Session, version: CommitteeBylawVersion) -> list[tuple[str, list[str]]]:
    """Reads the stored outline as numbers and paragraph texts.

    :param db: Database session.
    :param version: The version.
    :return: ``(number, [paragraph text])`` per section.
    """
    db.expire_all()
    return [
        (section.number, [each.text for each in section.paragraphs])
        for section in bylaws.outline_of(db, version)
    ]


def stamp_of(db: Session, version: CommitteeBylawVersion) -> str:
    """Reads the stamp the pages put into their forms for the stored outline.

    :param db: Database session.
    :param version: The version.
    :return: The stamp as the page sends it back.
    """
    db.expire_all()
    return outline_stamp(db.get(CommitteeBylawVersion, version.id))


# --- Access -----------------------------------------------------------------------------------


def test_pages_open_with_the_right_to_maintain(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Pages and forms of the dialog answer 200 with ``ausschuss.vorlagen``."""
    bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{bylaw.id}/versions/{draft.id}"

    assert maintainer.get(BASE).status_code == 200
    assert "Satzung" in maintainer.get(BASE).text
    assert maintainer.get(f"{BASE}/{bylaw.id}").status_code == 200
    assert maintainer.get(page).status_code == 200
    for kind in ("section", "paragraph", "paste", "adopt", "label"):
        query = "?pos=0" if kind == "paragraph" else ""
        assert maintainer.get(f"{page}/form/{kind}{query}").status_code == 200, kind
    assert maintainer.get(f"{page}/form/force").status_code == 404
    assert maintainer.get(f"{page}/form/unbekannt").status_code == 404
    assert f'href="{BASE}"' in maintainer.get(BASE).text


# ``TEMPLATES`` alone: the registry asks for ``READ`` first, so the pages (and the decisions in
# the dialog "adopted") are not reachable without reading the minutes
@pytest.mark.parametrize("keys", [(SATZUNG,), (READ,), (READ, SATZUNG), (TEMPLATES,)])
def test_pages_refuse_members_without_the_right_to_maintain(
    client: TestClient, settings: Settings, db_session: Session, group: Group, keys: tuple[str, ...]
) -> None:
    """Whoever only reads the regulations or the minutes gets 403 on pages and forms."""
    bylaw, draft = make_draft(db_session, group)
    log_in(client, with_permissions(db_session, group, "Leser", *keys), settings)
    page = f"{BASE}/{bylaw.id}/versions/{draft.id}"

    for path in (BASE, f"{BASE}/{bylaw.id}", page, f"{page}/form/paste"):
        assert client.get(path).status_code == 403, path
    assert client.post(BASE, data={"kind": "other", "title": "Neu"}).status_code == 403
    assert client.post(f"{page}/paste", data={"text": PASTED}).status_code == 403
    assert client.post(f"{page}/delete").status_code == 403
    assert outline_numbers(db_session, draft) == [
        ("1", ["Der Verein heißt X."]),
        ("2", ["Eins.", "Zwei."]),
    ]


def test_pages_hide_from_another_group_and_a_module_switched_off(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Another group's member and a switched-off module learn nothing: 404."""
    bylaw, draft = make_draft(db_session, group)
    other = make_group(db_session, "fremd")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    user = with_permissions(db_session, other, "Fremd", READ, TEMPLATES)
    log_in(client, user, settings)
    page = f"{BASE}/{bylaw.id}/versions/{draft.id}"

    assert client.get(BASE).status_code == 404
    assert client.get(page).status_code == 404
    # The regulation exists in the group "beispiel" only: the same ids below the other group
    assert client.get(f"/g/fremd/committee/bylaws/{bylaw.id}").status_code == 404
    assert (
        client.get(f"/g/fremd/committee/bylaws/{bylaw.id}/versions/{draft.id}").status_code == 404
    )
    assert (
        client.post(
            f"/g/fremd/committee/bylaws/{bylaw.id}/versions/{draft.id}/paste", data={"text": PASTED}
        ).status_code
        == 404
    )

    own = with_permissions(db_session, group, "Pflege", READ, TEMPLATES)
    log_in(client, own, settings)
    group.enabled_modules = [key for key in group.enabled_modules if key != "ausschuss"]
    db_session.commit()
    assert client.get(BASE).status_code == 404


def test_menu_entry_only_with_the_right(db_session: Session, group: Group) -> None:
    """The administration lists the regulations for those who maintain them only."""
    from tutti.access import load_group_context
    from tutti.modules import group_admin_sections

    maintainer_user = with_permissions(db_session, group, "Pflege", READ, TEMPLATES)
    reader = with_permissions(db_session, group, "Leser", READ, SATZUNG)

    def urls(user: User) -> set[str]:
        ctx = load_group_context("beispiel", user, db_session)
        return {
            link.url
            for section in group_admin_sections(ctx, "/g/beispiel/admin")
            for link in section.links
        }

    assert BASE in urls(maintainer_user)
    assert BASE not in urls(reader)


# --- Regulations and drafts -------------------------------------------------------------------


def test_regulation_is_created_changed_and_deleted(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A new regulation lands in the list, a second statute is refused, deleting works."""
    created = maintainer.post(
        BASE, data={"kind": "statute", "title": "Satzung"}, follow_redirects=True
    )
    second = maintainer.post(
        BASE, data={"kind": "statute", "title": "Noch eine"}, follow_redirects=True
    )
    bylaw = db_session.scalars(
        select(CommitteeBylaw).where(CommitteeBylaw.group_id == group.id)
    ).one()

    assert "Ordnung „Satzung“ angelegt." in created.text
    assert "Die Gruppe hat schon eine Satzung." in second.text
    renamed = maintainer.post(
        f"{BASE}/{bylaw.id}",
        data={"kind": "statute", "title": "Vereinssatzung"},
        follow_redirects=True,
    )
    assert "Ordnung gespeichert." in renamed.text
    maintainer.post(f"{BASE}/{bylaw.id}/delete")
    assert db_session.scalars(select(CommitteeBylaw)).all() == []


def test_new_version_copies_the_one_in_force(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A new draft starts as a copy and a second draft is refused with a toast."""
    bylaw, draft = make_draft(db_session, group)
    bylaws.adopt_version(db_session, draft, adopted_on=date(2026, 1, 1), adopted_by="MV")
    bylaws.put_in_force(db_session, draft, in_force_from=date(2026, 2, 1))
    db_session.commit()

    response = maintainer.post(
        f"{BASE}/{bylaw.id}/versions", data={"label": "Fassung 2028"}, follow_redirects=True
    )
    again = maintainer.post(f"{BASE}/{bylaw.id}/versions", data={}, follow_redirects=True)

    assert "Neue Fassung angelegt." in response.text
    assert "§ 2" in response.text and "Zwei." in response.text
    assert "Es gibt schon einen Entwurf." in again.text


def test_sections_and_paragraphs_are_edited_on_the_page(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Add, change, move and remove sections and paragraphs write through the service."""
    _bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{draft.bylaw_id}/versions/{draft.id}"

    def post(path: str, **data: str) -> None:
        maintainer.post(f"{page}/{path}", data={**data, "stamp": stamp_of(db_session, draft)})

    post("sections", number="3", heading="Organe")
    post("sections/2/paragraphs", number="1", text="Die Versammlung.")
    post("sections/1/paragraphs/1", number="2", text="Zwei neu.")
    post("sections/1/paragraphs/0/move", direction="down")
    post("sections/0", number="1", heading="Name und Sitz")
    assert outline_numbers(db_session, draft) == [
        ("1", ["Der Verein heißt X."]),
        ("2", ["Zwei neu.", "Eins."]),
        ("3", ["Die Versammlung."]),
    ]
    post("sections/2/move", direction="up")
    post("sections/0/delete")
    assert [number for number, _texts in outline_numbers(db_session, draft)] == ["3", "2"]

    refused = maintainer.post(
        f"{page}/sections",
        data={"number": "2", "heading": "Doppelt", "stamp": stamp_of(db_session, draft)},
        follow_redirects=True,
    )
    assert "Die Paragraphennummer 2 kommt doppelt vor." in refused.text
    assert [number for number, _texts in outline_numbers(db_session, draft)] == ["3", "2"]
    assert (
        maintainer.post(
            f"{page}/sections/9/delete", data={"stamp": stamp_of(db_session, draft)}
        ).status_code
        == 404
    )


def test_a_change_from_an_old_state_is_refused(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Two changes from the same page state: the second is refused and nothing of it is stored."""
    _bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{draft.bylaw_id}/versions/{draft.id}"
    old_stamp = stamp_of(db_session, draft)
    assert f'name="stamp" value="{old_stamp}"' in maintainer.get(page).text
    assert f'name="stamp" value="{old_stamp}"' in maintainer.get(f"{page}/form/paste").text

    maintainer.post(
        f"{page}/sections", data={"number": "3", "heading": "Erste", "stamp": old_stamp}
    )
    after_first = outline_numbers(db_session, draft)
    assert [number for number, _texts in after_first] == ["1", "2", "3"]

    for path, data in (
        ("sections", {"number": "4", "heading": "Zweite"}),
        ("sections/0/delete", {}),
        ("sections/0/move", {"direction": "down"}),
        ("sections/1/paragraphs", {"number": "3", "text": "Neu."}),
        ("sections/1/paragraphs/0/delete", {}),
        ("paste", {"text": PASTED}),
    ):
        answer = maintainer.post(
            f"{page}/{path}", data={**data, "stamp": old_stamp}, follow_redirects=True
        )
        assert "Der Entwurf wurde inzwischen geändert. Bitte neu laden." in answer.text, path
    assert outline_numbers(db_session, draft) == after_first


# --- Pasted text ------------------------------------------------------------------------------


def test_preview_stores_nothing_and_shows_warnings(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The preview names the sections and the hints, and the outline stays as it was."""
    _bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{draft.bylaw_id}/versions/{draft.id}"

    response = maintainer.post(f"{page}/paste/preview", data={"text": PASTED})

    assert response.status_code == 200
    assert "§ 4 Organe" in response.text
    assert "§ 3 fehlt." in response.text
    assert "Text vor dem ersten §" in response.text
    assert "Die bisherige Gliederung des Entwurfs wird ersetzt." in response.text
    assert outline_numbers(db_session, draft) == [
        ("1", ["Der Verein heißt X."]),
        ("2", ["Eins.", "Zwei."]),
    ]


def test_taking_over_replaces_the_outline(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Taking over stores the outline of the text and an empty result is refused."""
    _bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{draft.bylaw_id}/versions/{draft.id}"

    refused = maintainer.post(
        f"{page}/paste",
        data={"text": "Ohne Paragraphen.", "stamp": stamp_of(db_session, draft)},
        follow_redirects=True,
    )
    assert "Es wurde kein Paragraph (§) erkannt." in refused.text
    taken = maintainer.post(
        f"{page}/paste",
        data={"text": PASTED, "stamp": stamp_of(db_session, draft)},
        follow_redirects=True,
    )

    assert "Text übernommen: 3 Paragraphen." in taken.text
    assert outline_numbers(db_session, draft) == [
        ("1", ["Der Verein heißt Stadtkapelle Beispielstadt."]),
        ("2", ["Der Verein pflegt die Blasmusik.", "Er ist gemeinnützig."]),
        ("4", ["Organe sind:\n\n- a) die Versammlung\n- b) der Ausschuss"]),
    ]


# --- Versions in force ------------------------------------------------------------------------


def test_adopted_version_cannot_be_edited_on_the_pages(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Every change of a version beyond the draft is refused with a toast and changes nothing."""
    bylaw, draft = make_draft(db_session, group)
    bylaws.adopt_version(db_session, draft, adopted_on=date(2026, 1, 1), adopted_by="MV")
    bylaws.put_in_force(db_session, draft, in_force_from=date(2026, 2, 1))
    db_session.commit()
    page = f"{BASE}/{bylaw.id}/versions/{draft.id}"
    before = outline_numbers(db_session, draft)

    text = maintainer.get(page).text
    assert "nicht mehr zu bearbeiten" in text
    assert "Text einfügen" not in text and "Paragraph hinzufügen" not in text
    for path, data in (
        (f"{page}/sections", {"number": "9", "heading": "Neu"}),
        (f"{page}/sections/0/delete", {}),
        (f"{page}/sections/0/paragraphs/0", {"number": "1", "text": "Geändert."}),
        (f"{page}/paste", {"text": PASTED}),
        (f"{page}/label", {"label": "Anders"}),
        (f"{page}/delete", {}),
    ):
        answer = maintainer.post(path, data=data, follow_redirects=True)
        assert "Nur ein Entwurf kann bearbeitet werden." in answer.text, path
    assert maintainer.post(f"{page}/paste/preview", data={"text": PASTED}).status_code == 404
    assert maintainer.get(f"{page}/form/paste").status_code == 404
    assert outline_numbers(db_session, draft) == before


def test_adopting_and_putting_in_force_on_the_pages(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The steps work with a decision of the group; a wrong step comes back as a toast."""
    bylaw, draft = make_draft(db_session, group)
    meeting = make_committee_meeting(db_session, group)
    decision = create_decision(db_session, group, meeting, DecisionValues(text="Neue Satzung"))
    db_session.commit()
    page = f"{BASE}/{bylaw.id}/versions/{draft.id}"

    assert "Neue Satzung" in maintainer.get(f"{page}/form/adopt").text
    early = maintainer.post(
        f"{page}/force", data={"in_force_from": "2026-03-01"}, follow_redirects=True
    )
    assert "Nur eine beschlossene Fassung kann in Kraft gesetzt werden." in early.text
    missing = maintainer.post(f"{page}/adopt", data={"adopted_by": "MV"}, follow_redirects=True)
    assert "Das Datum des Beschlusses fehlt." in missing.text
    unknown = maintainer.post(
        f"{page}/adopt",
        data={"adopted_on": "2026-01-01", "decision": "00000000-0000-0000-0000-000000000000"},
        follow_redirects=True,
    )
    assert "Der Beschluss wurde nicht gefunden." in unknown.text

    adopted = maintainer.post(
        f"{page}/adopt",
        data={
            "adopted_on": "2026-01-01",
            "adopted_by": "Mitgliederversammlung",
            "decision": str(decision.id),
        },
        follow_redirects=True,
    )
    assert "Fassung als beschlossen eingetragen." in adopted.text
    assert "In Kraft setzen" in adopted.text
    forced = maintainer.post(
        f"{page}/force", data={"in_force_from": "2026-03-01"}, follow_redirects=True
    )

    assert "Fassung in Kraft gesetzt." in forced.text
    db_session.expire_all()
    version = db_session.get(CommitteeBylawVersion, draft.id)
    assert version.status == BylawStatus.IN_FORCE
    assert version.decision_id == decision.id
    assert version.in_force_from == date(2026, 3, 1)


def test_draft_can_be_deleted_and_a_regulation_with_versions_stays(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """Deleting the draft works; a regulation with an adopted version cannot be deleted."""
    bylaw, draft = make_draft(db_session, group)
    maintainer.post(f"{BASE}/{bylaw.id}/versions/{draft.id}/delete")
    assert db_session.get(CommitteeBylawVersion, draft.id) is None

    fresh = bylaws.create_version(db_session, bylaw, None, "Neu")
    bylaws.replace_outline(db_session, fresh, [SectionInput("1", None, [ParagraphInput("Text.")])])
    bylaws.adopt_version(db_session, fresh, adopted_on=date(2026, 1, 1), adopted_by="MV")
    db_session.commit()
    answer = maintainer.post(f"{BASE}/{bylaw.id}/delete", follow_redirects=True)
    assert "Eine Ordnung mit beschlossenen Fassungen kann nicht gelöscht werden." in answer.text
    assert db_session.get(CommitteeBylaw, bylaw.id) is not None
