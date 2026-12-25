# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the pages of a general meeting (#755, part 2).

The button for the preset template, the rules of the template, the timeline with its warnings, the
day of publication (htmx), head counts instead of a list of names, a motion with the mark of a
late one, the point "Wahlen", a change of the statute with its draft and the member view that a
member with only ``ausschuss.satzung`` reads. Groups, names and dates are invented.
"""

# ruff: noqa: F811
from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_group
from tests.markup import refused_fields
from tests.test_ausschuss_assembly import (
    DAY,
    _assembly_meeting,
    _bylaw_decision,
    _bylaw_draft,
    assembly_sections,
)
from tests.test_ausschuss_offices import office, seat_for
from tests.test_ausschuss_offices_web import (  # noqa: F401 - fixture and helpers of the offices
    BASE,
    group,
)
from tests.test_ausschuss_quorum_web import sign_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import CommitteeTemplate, CommitteeTopic, Group, MeetingKind, MeetingStatus, User
from tutti.modules.ausschuss.access import READ, SATZUNG, TEMPLATES, WRITE
from tutti.modules.ausschuss.assembly import AssemblyDetails, details_of, update_assembly
from tutti.modules.ausschuss.items import ItemValues, create_item
from tutti.modules.ausschuss.meetings import start_meeting
from tutti.modules.ausschuss.topics import TopicValues, create_topic

HTMX = {"HX-Request": "true"}


# --- Templates ------------------------------------------------------------------------------


def test_the_button_makes_the_preset_template_once(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The button creates "Mitgliederversammlung"; pressing it again adds none."""
    maintainer = sign_in(client, settings, db_session, group, READ, TEMPLATES)

    page = maintainer.get(f"{BASE}/templates").text
    assert "Vorlage Mitgliederversammlung anlegen" in page
    maintainer.post(f"{BASE}/assembly-template")
    maintainer.post(f"{BASE}/assembly-template")

    found = db_session.scalars(
        select(CommitteeTemplate).where(
            CommitteeTemplate.group_id == group.id,
            CommitteeTemplate.kind == MeetingKind.GENERAL_ASSEMBLY,
        )
    ).all()
    assert len(found) == 1
    assert "Mitgliederversammlung" in maintainer.get(f"{BASE}/templates").text


def test_the_button_needs_the_right_for_templates(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A writer without ``ausschuss.vorlagen`` cannot make the template."""
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    assert writer.post(f"{BASE}/assembly-template").status_code == 403


def test_the_rules_of_a_general_meeting_are_saved(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Notice, form, motions and the kind of a template come from the modal; a text is refused."""
    maintainer = sign_in(client, settings, db_session, group, READ, TEMPLATES)
    maintainer.post(f"{BASE}/assembly-template")
    template = db_session.scalars(
        select(CommitteeTemplate).where(CommitteeTemplate.kind == MeetingKind.GENERAL_ASSEMBLY)
    ).one()

    page = maintainer.get(f"{BASE}/templates/{template.id}").text
    assert 'id="assembly-modal"' in page
    answer = maintainer.post(
        f"{BASE}/templates/{template.id}/assembly",
        data={
            "kind": "general_assembly",
            "notice_days": "21",
            "notice_form": "Aushang und Website",
            "motion_days": "10",
            "extraordinary": "1",
        },
    )
    refused = maintainer.post(
        f"{BASE}/templates/{template.id}/assembly",
        data={"kind": "general_assembly", "notice_days": "viele"},
    )

    db_session.expire_all()
    assert answer.status_code == 200
    assert (template.notice_days, template.motion_days, template.extraordinary) == (21, 10, True)
    assert template.notice_form == "Aushang und Website"
    assert refused.status_code == 200
    assert template.notice_days == 21


# --- Meeting page ---------------------------------------------------------------------------


def test_the_meeting_page_shows_badges_and_the_timeline_with_a_late_warning(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A late invitation (05.05.2027 for 12.05.2027) shows the deadline and the warning."""
    meeting = _assembly_meeting(db_session, group)
    update_assembly(
        db_session,
        group,
        meeting,
        AssemblyDetails(details_of(meeting).rules, date(2027, 5, 5)),
    )
    db_session.commit()
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    page = writer.get(f"{BASE}/meetings/{meeting.id}").text

    assert "Mitgliederversammlung" in page
    assert "ordentlich" in page
    assert 'id="assembly-timeline"' in page
    assert "28.04.2027" in page
    assert 'data-warning="notice_late"' in page
    assert writer.get(f"{BASE}/meetings/{meeting.id}/minutes").status_code == 200


def test_a_committee_meeting_has_no_timeline(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The committee sitting keeps its page without the card."""
    from tests.factories import make_template
    from tutti.modules.ausschuss.meetings import MeetingValues, plan_meeting

    template = make_template(db_session, group)
    meeting = plan_meeting(db_session, group, MeetingValues(day=DAY, title="Sitzung"), template)
    db_session.commit()
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    page = writer.get(f"{BASE}/meetings/{meeting.id}").text

    assert 'id="assembly-timeline"' not in page
    assert writer.post(f"{BASE}/meetings/{meeting.id}/assembly/publish", data={}).status_code == 404


def test_the_publication_day_is_set_by_htmx_and_the_warning_goes(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The form answers the card; in time (20.04.2027) no warning remains, taking it back clears."""
    meeting = _assembly_meeting(db_session, group)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    answer = writer.post(
        f"{BASE}/meetings/{meeting.id}/assembly/publish",
        data={"published_on": "2027-04-20"},
        headers=HTMX,
    )

    assert answer.status_code == 200
    assert 'id="assembly-timeline"' in answer.text
    assert "<html" not in answer.text
    assert "notice_late" not in answer.text
    db_session.expire_all()
    assert meeting.published_on == date(2027, 4, 20)

    late = writer.post(
        f"{BASE}/meetings/{meeting.id}/assembly/publish",
        data={"published_on": "2027-05-06"},
        headers=HTMX,
    )
    assert 'data-warning="notice_late"' in late.text

    # Only the timeline is swapped, with the day marked and its message on top of the part (#1264)
    after = writer.post(
        f"{BASE}/meetings/{meeting.id}/assembly/publish",
        data={"published_on": "2099-01-01"},
        headers=HTMX,
    )
    assert "<html" not in after.text
    assert list(refused_fields(after.text)) == ["published_on"]
    assert 'data-nw-refusal="published_on-error"' in after.text
    assert 'value="2099-01-01"' in after.text

    writer.post(f"{BASE}/meetings/{meeting.id}/assembly/publish", data={"published_on": ""})
    db_session.expire_all()
    assert meeting.published_on is None


def test_a_reader_cannot_set_the_publication_day(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Without ``ausschuss.schreiben`` the routes answer 403 and the form is not drawn."""
    meeting = _assembly_meeting(db_session, group)
    reader = sign_in(client, settings, db_session, group, READ)

    page = reader.get(f"{BASE}/meetings/{meeting.id}").text

    assert 'id="published-on"' not in page
    for tail in ("publish", "heads", "elections"):
        assert (
            reader.post(f"{BASE}/meetings/{meeting.id}/assembly/{tail}", data={}).status_code == 403
        )


def test_the_head_counts_replace_the_list_of_names(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Voters and guests are numbers; the quorum of a general meeting counts the voters."""
    meeting = _assembly_meeting(db_session, group)
    start_meeting(db_session, meeting)
    db_session.commit()
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    writer.post(
        f"{BASE}/meetings/{meeting.id}/assembly/heads",
        data={"voters_present": "37", "guests": "4"},
    )

    db_session.expire_all()
    assert (meeting.voters_present, meeting.guests) == (37, 4)
    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    assert 'id="heads-modal"' in page
    assert "Person oder Gast hinzufügen" not in page
    assert "37" in page.split('id="teilnahme"')[1]
    assert "ohne Rücksicht auf die Zahl" in page or "37 Stimmberechtigte anwesend" in page


def test_a_motion_after_the_period_shows_the_late_badge(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A motion that came in on 08.05.2027 is late, one from 04.05.2027 is not."""
    meeting = _assembly_meeting(db_session, group)
    create_topic(
        db_session,
        group,
        TopicValues(
            title="Neue Trommel",
            is_motion=True,
            motion_by="Anna",
            received_on=date(2027, 5, 4),
            wanted_for=DAY,
        ),
    )
    create_topic(
        db_session,
        group,
        TopicValues(
            title="Eisverkauf",
            is_motion=True,
            motion_by="Bernd",
            received_on=date(2027, 5, 8),
            wanted_for=DAY,
        ),
    )
    db_session.commit()
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    page = writer.get(f"{BASE}/meetings/{meeting.id}").text

    assert page.count("verspätet") >= 1
    assert "Eisverkauf" in page and "Neue Trommel" in page
    assert 'data-warning="late_motion"' in page
    rows = page.split('id="motion-')[1:]
    early = next(row for row in rows if "Neue Trommel" in row.split("</li>")[0]).split("</li>")[0]
    late = next(row for row in rows if "Eisverkauf" in row.split("</li>")[0]).split("</li>")[0]
    assert "verspätet" not in early
    assert "verspätet" in late
    assert "Dringlichkeitsantrag" not in late
    assert "Bernd" in late


def test_the_topic_form_saves_a_motion_with_its_author_and_day(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The topic dialog carries ``is_motion``, ``motion_by`` and ``received_on``."""
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    page = writer.get(f"{BASE}/topics").text
    assert 'name="motion_by"' in page

    writer.post(
        f"{BASE}/topics",
        data={
            "title": "Beitrag senken",
            "is_motion": "1",
            "motion_by": "Clara",
            "received_on": "2027-05-03",
        },
    )

    topic = db_session.scalars(
        select(CommitteeTopic).where(CommitteeTopic.title == "Beitrag senken")
    ).one()
    assert (topic.is_motion, topic.motion_by, topic.received_on) == (
        True,
        "Clara",
        date(2027, 5, 3),
    )
    writer.post(
        f"{BASE}/topics/{topic.id}",
        data={"title": "Beitrag senken", "motion_by": "Clara"},
    )
    db_session.expire_all()
    assert topic.is_motion is False


def test_the_elections_point_lists_due_elections_and_prepares_them(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The point "Wahlen" names the offices that are due; the link makes the result rows."""
    obmann = office(db_session, group, "Obmann")
    seat_for(db_session, group, "Anna Muster", obmann, elected_until=date(2027, 4, 1))
    meeting = _assembly_meeting(db_session, group)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)

    page = writer.get(f"{BASE}/meetings/{meeting.id}").text
    assert 'id="wahlen"' in page
    assert "Obmann" in page.split('id="wahlen"')[1]
    assert "Wahlen vorbereiten" in page

    writer.post(f"{BASE}/meetings/{meeting.id}/assembly/elections")
    after = writer.get(f"{BASE}/meetings/{meeting.id}").text
    assert 'id="wahlen"' in after
    assert "Wahlen vorbereiten" not in after


def test_a_change_of_the_statute_shows_the_draft_and_the_warning(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The decision carries the kind, "nicht angekündigt" and the link to the comparison."""
    meeting = _assembly_meeting(db_session, group)
    draft = _bylaw_draft(db_session, group)
    update_assembly(
        db_session,
        group,
        meeting,
        AssemblyDetails(details_of(meeting).rules, date(2027, 4, 20)),
    )
    db_session.commit()
    item = create_item(
        db_session, group, assembly_sections(db_session, meeting)[0], ItemValues(title="Satzung")
    )
    db_session.commit()
    _bylaw_decision(db_session, group, meeting, draft, item_id=item.id)
    start_meeting(db_session, meeting)
    db_session.commit()
    maintainer = sign_in(client, settings, db_session, group, READ, WRITE, TEMPLATES)

    page = maintainer.get(f"{BASE}/meetings/{meeting.id}/minutes").text

    assert "Satzungsänderung" in page
    assert "nicht angekündigt" in page
    assert "Fassung 2027" in page
    assert f"/satzung/{draft.bylaw_id}/compare?" in page
    assert f"to={draft.id}" in page
    assert 'name="bylaw_version"' in page
    assert f'<option value="{draft.id}"' in page


def test_the_decision_dialog_saves_kind_and_draft(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A decision of a general meeting keeps ``kind``, the body of a discharge and the draft."""
    from tutti.models import CommitteeDecision, DecisionKind

    meeting = _assembly_meeting(db_session, group)
    draft = _bylaw_draft(db_session, group)
    start_meeting(db_session, meeting)
    db_session.commit()
    maintainer = sign_in(client, settings, db_session, group, READ, WRITE, TEMPLATES)

    maintainer.post(
        f"{BASE}/meetings/{meeting.id}/decisions",
        data={"text": "Neue Satzung", "kind": "bylaw_change", "bylaw_version": str(draft.id)},
    )
    maintainer.post(
        f"{BASE}/meetings/{meeting.id}/decisions",
        data={"text": "Vorstand entlasten", "kind": "discharge", "discharge_body": "Vorstand"},
    )

    found = {
        each.text: each
        for each in db_session.scalars(
            select(CommitteeDecision).where(CommitteeDecision.meeting_id == meeting.id)
        )
    }
    assert found["Neue Satzung"].kind == DecisionKind.BYLAW_CHANGE
    assert found["Neue Satzung"].bylaw_version_id == draft.id
    assert found["Vorstand entlasten"].kind == DecisionKind.DISCHARGE
    assert found["Vorstand entlasten"].discharge_body == "Vorstand"


def test_a_writer_without_drafts_keeps_the_draft_and_cannot_name_another(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Votes change without ``ausschuss.vorlagen`` and keep the draft; a foreign id is refused."""
    from tutti.models import BylawKind, CommitteeDecision
    from tutti.modules.ausschuss import bylaws

    meeting = _assembly_meeting(db_session, group)
    draft = _bylaw_draft(db_session, group)
    other = bylaws.create_version(
        db_session,
        bylaws.create_bylaw(db_session, group, BylawKind.FEES, "Beitragsordnung"),
        None,
        "B",
    )
    db_session.commit()
    start_meeting(db_session, meeting)
    db_session.commit()
    decision = _bylaw_decision(db_session, group, meeting, draft)
    writer = sign_in(client, settings, db_session, group, READ, WRITE)
    page = writer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    base_form = {"text": "Satzung neu", "kind": "bylaw_change", "votes_yes": "9", "votes_no": "1"}

    assert str(draft.id) not in page

    kept = writer.post(f"{BASE}/decisions/{decision.id}", data=base_form)
    db_session.refresh(decision)
    assert kept.status_code in (200, 303)
    assert (decision.votes_yes, decision.bylaw_version_id) == (9, draft.id)

    writer.post(
        f"{BASE}/decisions/{decision.id}",
        data={**base_form, "votes_yes": "7", "bylaw_version": str(other.id)},
    )
    db_session.refresh(decision)
    assert (decision.votes_yes, decision.bylaw_version_id) == (9, draft.id)
    assert db_session.get(CommitteeDecision, decision.id) is not None


def test_the_dialog_takes_over_the_tick_for_the_announcement(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The box "In der Einladung angekündigt" sets ``announced``; it is ticked once published."""
    from tutti.models import CommitteeDecision

    meeting = _assembly_meeting(db_session, group)
    draft = _bylaw_draft(db_session, group)
    meeting.published_on = today() - timedelta(days=1)
    start_meeting(db_session, meeting)
    db_session.commit()
    maintainer = sign_in(client, settings, db_session, group, READ, WRITE, TEMPLATES)
    page = maintainer.get(f"{BASE}/meetings/{meeting.id}/minutes").text
    base_form = {
        "kind": "bylaw_change",
        "bylaw_version": str(draft.id),
        "announced_sent": "1",
    }

    maintainer.post(
        f"{BASE}/meetings/{meeting.id}/decisions",
        data={**base_form, "text": "Angekündigt", "announced": "1"},
    )
    maintainer.post(
        f"{BASE}/meetings/{meeting.id}/decisions", data={**base_form, "text": "Nachgereicht"}
    )

    found = {
        each.text: each.announced
        for each in db_session.scalars(
            select(CommitteeDecision).where(CommitteeDecision.meeting_id == meeting.id)
        )
    }
    assert 'name="announced"' in page and "In der Einladung angekündigt" in page
    assert (
        'id="decision-announced" name="announced" value="1" data-field="announced" checked' in page
    )
    assert found == {"Angekündigt": True, "Nachgereicht": False}


# --- Rules: foreign groups ------------------------------------------------------------------


def test_a_foreign_group_answers_404_on_every_new_route(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The meeting of another group is not found, however the route is named."""
    other = make_group(db_session, "anders")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    foreign = _assembly_meeting(db_session, other)
    writer = sign_in(client, settings, db_session, group, READ, WRITE, TEMPLATES, SATZUNG)

    for tail in ("publish", "heads", "elections"):
        assert (
            writer.post(f"{BASE}/meetings/{foreign.id}/assembly/{tail}", data={}).status_code == 404
        )
    assert writer.get(f"{BASE}/assemblies/{foreign.id}").status_code == 404


# --- Member view ----------------------------------------------------------------------------


def test_a_member_with_only_the_statute_right_reads_published_meetings(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Only a published general meeting is listed; sittings, drafts and confidential parts not."""
    from tests.factories import make_template
    from tutti.modules.ausschuss.meetings import MeetingValues, plan_meeting

    meeting = _assembly_meeting(db_session, group)
    hidden = _assembly_meeting(db_session, group, DAY + timedelta(days=30))
    hidden.title = "Verborgene Versammlung"
    committee = plan_meeting(
        db_session,
        group,
        MeetingValues(day=DAY, title="Vorstandssitzung"),
        make_template(db_session, group),
    )
    section = assembly_sections(db_session, meeting)[3]
    create_item(db_session, group, section, ItemValues(title="Wahl des Obmanns"))
    create_item(db_session, group, section, ItemValues(title="Personalie", confidential=True))
    meeting.published_on = today() - timedelta(days=1)
    db_session.commit()
    member = sign_in(client, settings, db_session, group, SATZUNG)
    base = f"{BASE}/assemblies"

    listing = member.get(base)
    page = member.get(f"{base}/{meeting.id}")

    assert listing.status_code == 200
    assert f"{base}/{meeting.id}" in listing.text
    assert str(hidden.id) not in listing.text
    assert str(committee.id) not in listing.text
    assert page.status_code == 200
    assert "Wahl des Obmanns" in page.text
    assert "Personalie" not in page.text
    assert member.get(f"{base}/{hidden.id}").status_code == 404
    assert member.get(f"{base}/{committee.id}").status_code == 404
    assert member.get(f"{BASE}/meetings/{meeting.id}").status_code == 403
    assert "Mitgliederversammlungen" in member.get(f"{BASE}/satzung").text


def test_closed_minutes_are_read_without_confidential_parts(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A closed meeting shows its minutes to a member, with no confidential item or decision."""
    from tutti.modules.ausschuss.decisions import DecisionValues, create_decision
    from tutti.modules.ausschuss.meetings import close_meeting

    meeting = _assembly_meeting(db_session, group)
    section = assembly_sections(db_session, meeting)[3]
    open_item = create_item(db_session, group, section, ItemValues(title="Bericht der Kasse"))
    secret = create_item(
        db_session, group, section, ItemValues(title="Streitfall Meier", confidential=True)
    )
    start_meeting(db_session, meeting)
    create_decision(
        db_session,
        group,
        meeting,
        DecisionValues(text="Kassenbericht genehmigt", item_id=open_item.id),
    )
    create_decision(
        db_session,
        group,
        meeting,
        DecisionValues(text="Abfindung für Meier", item_id=secret.id),
    )
    update_assembly(
        db_session,
        group,
        meeting,
        AssemblyDetails(details_of(meeting).rules, None, 41, 3),
    )
    db_session.commit()
    member = sign_in(client, settings, db_session, group, SATZUNG)
    meeting.status = MeetingStatus.REVIEW
    db_session.commit()
    user = db_session.scalars(select(User)).first()
    close_meeting(db_session, meeting, user, require_signatures=False)
    db_session.commit()
    assert meeting.status == MeetingStatus.FINAL

    page = member.get(f"{BASE}/assemblies/{meeting.id}").text

    assert "Bericht der Kasse" in page
    assert "Kassenbericht genehmigt" in page
    assert "Streitfall Meier" not in page
    assert "Abfindung" not in page
    assert "41" in page


def test_a_foreign_group_member_view_answers_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Another group's slug is not found for a member of this group."""
    other = make_group(db_session, "anders")
    other.enabled_modules = [*other.enabled_modules, "ausschuss"]
    db_session.commit()
    member = sign_in(client, settings, db_session, group, SATZUNG)

    assert member.get("/g/anders/committee/assemblies").status_code == 404


def test_the_rules_dialog_of_a_general_meeting_offers_no_share(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The template of a general meeting shows no share and refuses one sent by hand."""
    from tests.test_ausschuss_assembly import create_assembly_template

    template, _created = create_assembly_template(db_session, group)
    db_session.commit()
    maintainer = sign_in(client, settings, db_session, group, READ, TEMPLATES)
    page = maintainer.get(f"{BASE}/templates/{template.id}").text

    refused = maintainer.post(
        f"{BASE}/templates/{template.id}/rules",
        data={"quorum_mode": "share", "quorum_share": "1/2", "default_majority": "simple"},
    )
    db_session.refresh(template)

    assert 'id="rules-mode-share"' not in page
    assert refused.status_code in (200, 303)
    assert template.quorum_mode.value == "any"
