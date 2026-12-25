# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the setup pages of the regulations of the club in the administration (#752).

``ausschuss.vorlagen`` opens them (403 for ``ausschuss.satzung`` and ``ausschuss.lesen``, 404 for
another group and a module switched off), pasted text is shown as a preview without storing and
replaces the outline only when taken over, a version in force cannot be edited and the steps
adopted and in force work on the pages. A refused form brings back what was typed (#1314).
Groups, names and texts are invented.
"""

import re
from datetime import date
from html import unescape

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from markupsafe import escape
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_committee_meeting, make_group, make_user
from tests.helpers import log_in
from tests.markup import refused_fields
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
        assert "Der Entwurf wurde inzwischen geändert." in answer.text, path
        assert "Bitte neu laden" not in answer.text, path
    assert outline_numbers(db_session, draft) == after_first


# --- Typed text after a refusal (#1314) ---------------------------------------------------------


def refusal_card(answer: Response) -> str:
    """Cuts the part of the page out that brings back what was typed.

    :param answer: Answer to the refused form.
    :return: HTML of the section, without the outline around it.
    """
    found = re.search(r'<section[^>]*id="refused".*?</section>', answer.text, re.DOTALL)
    assert found, "the page does not bring the typed text back"
    return found.group(0)


@pytest.mark.parametrize(
    ("path", "typed"),
    [
        ("sections", {"number": "4", "heading": "Getippte <Überschrift>"}),
        ("sections/1", {"number": "2a", "heading": "Getippte <Überschrift>"}),
        ("sections/1/paragraphs", {"number": "3", "text": "Getippt <b>neu</b>.\n- Punkt"}),
        ("sections/1/paragraphs/0", {"number": "1", "text": "Getippt <b>neu</b>.\n- Punkt"}),
        ("paste", {"text": "§ 1 Getippt\n(1) Ein <i>eingefügter</i> Text."}),
    ],
)
def test_typed_text_survives_a_change_in_between(
    maintainer: TestClient, db_session: Session, group: Group, path: str, typed: dict[str, str]
) -> None:
    """The page of now shows what was typed to copy it, stores nothing and offers no second save."""
    _bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{draft.bylaw_id}/versions/{draft.id}"
    old_stamp = stamp_of(db_session, draft)
    maintainer.post(
        f"{page}/sections/1/paragraphs/0",
        data={"number": "1", "text": "Von jemand anderem.", "stamp": old_stamp},
    )
    stored = outline_numbers(db_session, draft)

    answer = maintainer.post(f"{page}/{path}", data={**typed, "stamp": old_stamp})

    assert answer.status_code == 409
    card = refusal_card(answer)
    assert "Der Entwurf wurde inzwischen geändert." in card
    for value in typed.values():
        assert str(escape(value)) in card
    # Places of the outline may have moved, so the old form is not offered again
    assert "<form" not in card and card.count("readonly") == len(typed)
    assert "Von jemand anderem." in answer.text
    assert f'name="stamp" value="{old_stamp}"' not in answer.text
    assert outline_numbers(db_session, draft) == stored


@pytest.mark.parametrize(
    ("path", "typed", "changed", "reason"),
    [
        (
            "sections",
            {"number": "2", "heading": "Getippt"},
            {"number": "3"},
            "Die Paragraphennummer 2 kommt doppelt vor.",
        ),
        (
            "sections/1/paragraphs/0",
            {"number": "2", "text": "Getippter Text."},
            {"number": "3"},
            "Die Absatznummer 2 kommt in § 2 doppelt vor.",
        ),
        (
            "paste",
            {"text": "§ 1 Eins\n(1) Getippt.\n§ 1 Doppelt\n(1) Auch."},
            {"text": "§ 1 Eins\n(1) Getippt.\n§ 2 Zwei\n(1) Auch."},
            "Die Paragraphennummer 1 kommt doppelt vor.",
        ),
        (
            "paste",
            {"text": "Ganz ohne Zeichen."},
            {"text": "§ 1 Eins\n(1) Mit Zeichen."},
            "Es wurde kein Paragraph (§) erkannt.",
        ),
    ],
)
def test_a_refused_entry_can_be_corrected(
    maintainer: TestClient,
    db_session: Session,
    group: Group,
    path: str,
    typed: dict[str, str],
    changed: dict[str, str],
    reason: str,
) -> None:
    """After any other refusal the form comes back filled and works once the mistake is gone."""
    _bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{draft.bylaw_id}/versions/{draft.id}"
    stamp = stamp_of(db_session, draft)
    stored = outline_numbers(db_session, draft)

    answer = maintainer.post(f"{page}/{path}", data={**typed, "stamp": stamp})

    assert answer.status_code == 422
    card = refusal_card(answer)
    assert reason in card
    assert refused_fields(card) == {"text" if path == "paste" else "number": reason}
    assert f'action="{page}/{path}"' in card
    assert f'name="stamp" value="{stamp}"' in card
    for name, value in typed.items():
        assert f'name="{name}"' in card and str(escape(value)) in card
    assert outline_numbers(db_session, draft) == stored

    again = maintainer.post(
        f"{page}/{path}", data={**typed, **changed, "stamp": stamp}, follow_redirects=False
    )
    assert again.status_code == 303
    assert outline_numbers(db_session, draft) != stored


def test_correcting_a_refused_entry_checks_the_state_again(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The form that came back keeps the state it was typed on, so a later change is noticed."""
    _bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{draft.bylaw_id}/versions/{draft.id}"
    stamp = stamp_of(db_session, draft)
    typed = {"number": "2", "heading": "Getippt", "stamp": stamp}
    maintainer.post(f"{page}/sections", data=typed)
    maintainer.post(f"{page}/sections/0/delete", data={"stamp": stamp})
    stored = outline_numbers(db_session, draft)

    answer = maintainer.post(f"{page}/sections", data={**typed, "number": "3"})

    assert answer.status_code == 409
    assert "Der Entwurf wurde inzwischen geändert." in refusal_card(answer)
    assert outline_numbers(db_session, draft) == stored


@pytest.mark.parametrize(
    ("path", "typed"),
    [
        ("sections/0/paragraphs/0", {"number": "1", "text": "Getippter Text."}),
        ("paste", {"text": "§ 1 Name\n(1) Getippter Text."}),
        ("label", {"label": "Getippter Name"}),
    ],
)
def test_typed_text_survives_when_the_draft_was_adopted(
    maintainer: TestClient, db_session: Session, group: Group, path: str, typed: dict[str, str]
) -> None:
    """A version adopted in the meantime shows the text to copy, without a form to send it."""
    bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{bylaw.id}/versions/{draft.id}"
    stamp = stamp_of(db_session, draft)
    bylaws.adopt_version(db_session, draft, adopted_on=date(2026, 1, 1), adopted_by="MV")
    db_session.commit()

    answer = maintainer.post(f"{page}/{path}", data={**typed, "stamp": stamp})

    assert answer.status_code == 409
    card = refusal_card(answer)
    assert "Nur ein Entwurf kann bearbeitet werden." in card
    assert all(value in card for value in typed.values())
    assert "<form" not in card


def hidden_fields(html: str) -> dict[str, str]:
    """Reads the hidden fields of a form, as the browser sends them back.

    :param html: HTML of the form.
    :return: Value by name.
    """
    return {
        name: unescape(value)
        for name, value in re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', html)
    }


@pytest.mark.parametrize(
    ("query", "path", "typed", "place"),
    [
        ("paragraph?pos=1", "sections/1/paragraphs", {"text": "Neu."}, "Neuer Absatz in § 2 Zweck"),
        (
            "paragraph?pos=1&index=1",
            "sections/1/paragraphs/1",
            {"number": "2", "text": "Anders."},
            "Geänderter Absatz (2) in § 2 Zweck",
        ),
        ("section", "sections", {"number": "3"}, "Neuer Paragraph"),
        (
            "section?pos=1",
            "sections/1",
            {"number": "5", "heading": "Anders"},
            "Geänderter Paragraph, vorher § 2 Zweck",
        ),
    ],
)
def test_a_typed_text_names_the_place_it_was_written_for(
    maintainer: TestClient,
    db_session: Session,
    group: Group,
    query: str,
    path: str,
    typed: dict[str, str],
    place: str,
) -> None:
    """The place is the one of the opened form, also when another section stands there now."""
    _bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{draft.bylaw_id}/versions/{draft.id}"
    db_session.expire_all()  # the form carries the stored stamp, as with a session of its own
    # Refused for its number first, then sent from an older state
    sent = hidden_fields(maintainer.get(f"{page}/form/{query}").text)
    refused = maintainer.post(f"{page}/{path}", data={**sent, **typed, "number": "x" * 30})
    assert refused.status_code == 422 and place in refusal_card(refused)
    assert hidden_fields(refusal_card(refused))["place"] == sent["place"]
    maintainer.post(f"{page}/sections/1/move", data={**sent, "direction": "up"})

    answer = maintainer.post(f"{page}/{path}", data={**sent, **typed})

    assert answer.status_code == 409
    assert place in refusal_card(answer)
    # A form that does not say where it belongs gets no place instead of a wrong one
    unknown = maintainer.post(f"{page}/{path}", data={"stamp": sent["stamp"], **typed})
    assert unknown.status_code == 409
    assert "Absatz (" not in refusal_card(unknown) and "§" not in refusal_card(unknown)


def test_the_place_of_a_typed_text_is_escaped(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """The place comes back from the browser, so it is shown as text only and not longer."""
    _bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{draft.bylaw_id}/versions/{draft.id}"

    answer = maintainer.post(
        f"{page}/sections/0/paragraphs",
        data={"text": "Neu.", "stamp": "alt", "place": "<b>Ort</b>" + "y" * 5000},
    )

    card = refusal_card(answer)
    assert "&lt;b&gt;Ort&lt;/b&gt;" in card and "<b>" not in card
    assert "y" * 1000 not in card


def test_pasted_text_without_sections_names_the_reason_that_counts(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """An old state and a version that is no draft come before what is wrong with the text."""
    bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{bylaw.id}/versions/{draft.id}"
    text = "Ganz ohne Zeichen."

    outdated = maintainer.post(f"{page}/paste", data={"text": text, "stamp": "alt"})
    assert outdated.status_code == 409
    assert "Der Entwurf wurde inzwischen geändert." in refusal_card(outdated)
    assert "Es wurde kein Paragraph" not in outdated.text

    bylaws.adopt_version(db_session, draft, adopted_on=date(2026, 1, 1), adopted_by="MV")
    db_session.commit()
    adopted = maintainer.post(
        f"{page}/paste", data={"text": text, "stamp": stamp_of(db_session, draft)}
    )
    assert adopted.status_code == 409
    assert "Nur ein Entwurf kann bearbeitet werden." in refusal_card(adopted)
    assert text in refusal_card(adopted)


def test_a_refused_name_of_a_version_comes_back(
    maintainer: TestClient, db_session: Session, group: Group
) -> None:
    """A name that is too long can be shortened instead of typed again."""
    _bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{draft.bylaw_id}/versions/{draft.id}"
    name = "Fassung " + "x" * 300

    answer = maintainer.post(f"{page}/label", data={"label": name})

    assert answer.status_code == 422
    card = refusal_card(answer)
    assert f'action="{page}/label"' in card and name in card


@pytest.mark.parametrize(
    ("path", "data"),
    [
        ("sections/0/delete", {}),
        ("sections/0/move", {"direction": "down"}),
        ("sections/1/paragraphs/0/delete", {}),
        ("sections/1/paragraphs/0/move", {"direction": "down"}),
    ],
)
def test_buttons_of_an_old_state_only_tell_why(
    maintainer: TestClient, db_session: Session, group: Group, path: str, data: dict[str, str]
) -> None:
    """Without typed text the page of now with a message is enough; no dialog opens for it."""
    _bylaw, draft = make_draft(db_session, group)
    page = f"{BASE}/{draft.bylaw_id}/versions/{draft.id}"

    answer = maintainer.post(f"{page}/{path}", data={**data, "stamp": "alt"}, follow_redirects=True)

    assert answer.status_code == 200
    assert "Der Entwurf wurde inzwischen geändert." in answer.text
    assert "data-nw-refused" not in answer.text
    assert 'id="refused"' not in answer.text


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
