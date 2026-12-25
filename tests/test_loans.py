# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for lending score sets (#222, #223): pages, API, rights, history, deletion and sync.

The loans live in the core (``tutti.loans``), the kind ``noten.score_set`` and the permission
``noten.ausleihen`` come from the module "Noten". The role "Notenwart" may lend, "Mitglied" may not.
"""

import uuid
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import HTMX, log_in
from tutti.access import GroupContext
from tutti.clock import today
from tutti.conditions import Condition
from tutti.config import Settings
from tutti.history.service import ANONYMOUS
from tutti.loans import service as loan_service
from tutti.models import (
    Group,
    Loan,
    Membership,
    ObjectEvent,
    RecipientKind,
    Role,
    ScoreSet,
    UsageDaily,
    User,
)
from tutti.modules.noten.loans import LOAN_KIND

KIND = "noten.score_set"
WEB = "/g/beispiel"
API = "/api/v1/g/beispiel"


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
def group(db_session: Session) -> Group:
    """Creates the group the tests work in.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    return make_group(db_session, "beispiel", "Beispielstadt")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates a "Notenwart" (all permissions, including ``noten.ausleihen``).

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The user.
    """
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member without ``noten.ausleihen``.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The user.
    """
    user = make_user(db_session, "Mitglied")
    add_member(db_session, group, user, Role.MEMBER)
    return user


@pytest.fixture
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates the score set that is lent.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The score set.
    """
    return make_score_set(db_session, group, "Böhmischer Traum", archive_number="A-12")


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def lend(
    db: Session,
    group: Group,
    score_set: ScoreSet,
    name: str = "Frieda Muster",
    *,
    due_on: date | None = None,
    issued_on: date | None = None,
    returned_on: date | None = None,
    membership: Membership | None = None,
) -> Loan:
    """Creates a loan directly in the database, bypassing the routes.

    :param db: Database session, committed at the end.
    :param group: Group of the loan.
    :param score_set: Score set that is lent.
    :param name: Recipient as written.
    :param due_on: Planned return.
    :param issued_on: Day of issue, ten days ago by default.
    :param returned_on: Day of return, ``None`` keeps the loan open.
    :param membership: Makes the recipient a member.
    :return: The loan.
    """
    loan = Loan(
        id=uuid.uuid4(),
        group_id=group.id,
        kind=KIND,
        object_id=score_set.id,
        recipient_kind=RecipientKind.MEMBER if membership else RecipientKind.TEXT,
        recipient_membership_id=membership.id if membership else None,
        recipient_name=name,
        issued_on=issued_on or today() - timedelta(days=10),
        due_on=due_on,
        returned_on=returned_on,
    )
    db.add(loan)
    db.commit()
    return loan


def events_of(db: Session, score_set: ScoreSet, event: str) -> list[ObjectEvent]:
    """Reads the history events of one kind for a score set.

    :param db: Database session.
    :param score_set: The score set.
    :param event: Name of the event.
    :return: The events, oldest first.
    """
    return list(
        db.scalars(
            select(ObjectEvent)
            .where(ObjectEvent.object_id == score_set.id, ObjectEvent.event == event)
            .order_by(ObjectEvent.seq)
        )
    )


# --- pages ----------------------------------------------------------------------------------


def test_editor_sees_the_form_to_lend_a_score_set(
    client: TestClient, settings: Settings, editor: User, score_set: ScoreSet
) -> None:
    """The form answers 200 and names the score set."""
    log_in(client, editor, settings)

    response = client.get(f"{WEB}/loans/new", params={"kind": KIND, "object_id": score_set.id})

    assert response.status_code == 200
    assert "Böhmischer Traum" in response.text
    assert "Notensatz ausleihen" in response.text
    assert "z. B. Tenorhorn 2 fehlt" in response.text


def test_extend_and_return_forms_show_their_own_title(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """The extend form is titled "Rückgabedatum ändern", the return form "Zurücknehmen"."""
    loan = lend(db_session, group, score_set)
    log_in(client, editor, settings)

    extend = client.get(f"{WEB}/loans/{loan.id}/extend")
    back = client.get(f"{WEB}/loans/{loan.id}/return")

    assert extend.status_code == 200
    assert "Rückgabedatum ändern" in extend.text
    assert back.status_code == 200
    assert "<h1>Zurücknehmen" in back.text


def test_lending_stores_the_loan_logs_an_event_and_counts_it(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """POST creates the loan, redirects to the score set, writes "loaned" and counts loans_out."""
    log_in(client, editor, settings)

    response = client.post(
        f"{WEB}/loans",
        data={"kind": KIND, "object_id": str(score_set.id), "recipient": "Frieda Muster"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"{WEB}/scores/{score_set.id}"
    loan = db_session.scalars(select(Loan).where(Loan.object_id == score_set.id)).one()
    assert loan.recipient_name == "Frieda Muster"
    assert loan.returned_on is None
    [event] = events_of(db_session, score_set, "loaned")
    assert event.data["recipient_name"] == "Frieda Muster"
    assert event.actor_name == "Notenwart"
    figure = db_session.scalars(
        select(UsageDaily).where(
            UsageDaily.group_id == group.id, UsageDaily.metric == "noten.loans_out"
        )
    ).one()
    assert figure.value == 1


def test_name_of_a_member_makes_a_member_loan_otherwise_text(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    member: User,
    score_set: ScoreSet,
) -> None:
    """An exact member name links the membership, any other name stays free text."""
    other = make_score_set(db_session, group, "Egerländer")
    log_in(client, editor, settings)

    client.post(
        f"{WEB}/loans",
        data={"kind": KIND, "object_id": str(score_set.id), "recipient": "mitglied"},
    )
    client.post(
        f"{WEB}/loans",
        data={"kind": KIND, "object_id": str(other.id), "recipient": "Fremde Person"},
    )

    by_object = {
        loan.object_id: loan for loan in db_session.scalars(select(Loan).where(Loan.kind == KIND))
    }
    lent_to_member = by_object[score_set.id]
    membership = db_session.scalars(select(Membership).where(Membership.user_id == member.id)).one()
    assert lent_to_member.recipient_kind == RecipientKind.MEMBER
    assert lent_to_member.recipient_membership_id == membership.id
    assert by_object[other.id].recipient_kind == RecipientKind.TEXT
    assert by_object[other.id].recipient_membership_id is None


def test_second_loan_of_the_same_object_is_refused_with_422(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """An object with an open loan cannot be lent again; the form says so."""
    lend(db_session, group, score_set)
    log_in(client, editor, settings)

    response = client.post(
        f"{WEB}/loans",
        data={"kind": KIND, "object_id": str(score_set.id), "recipient": "Anna Beispiel"},
    )

    assert response.status_code == 422
    assert "schon ausgeliehen" in response.text
    assert len(db_session.scalars(select(Loan)).all()) == 1


def test_return_date_before_issue_is_refused_with_422(
    client: TestClient, settings: Settings, db_session: Session, editor: User, score_set: ScoreSet
) -> None:
    """A planned return before the day of issue is a form error and stores nothing."""
    log_in(client, editor, settings)

    response = client.post(
        f"{WEB}/loans",
        data={
            "kind": KIND,
            "object_id": str(score_set.id),
            "recipient": "Frieda Muster",
            "issued_on": "2026-05-10",
            "due_on": "2026-05-01",
        },
    )

    assert response.status_code == 422
    assert "Rückgabe kann nicht vor der Ausgabe liegen" in response.text
    assert db_session.scalars(select(Loan)).first() is None


# --- conditions only from the list (#492) ------------------------------------------------------


def test_issue_and_return_forms_offer_the_conditions_as_a_select(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """Both forms show a select with an empty option and the labels of the list, no text field."""
    other = make_score_set(db_session, group, "Egerländer")
    loan = lend(db_session, group, other)
    log_in(client, editor, settings)

    issue = client.get(f"{WEB}/loans/new", params={"kind": KIND, "object_id": score_set.id})
    back = client.get(f"{WEB}/loans/{loan.id}/return")

    for page in (issue.text, back.text):
        assert '<select class="form-select" id="condition" name="condition">' in page
        assert '<option value="">—</option>' in page
        assert '<option value="needs_repair">Reparaturbedürftig</option>' in page
        assert '<input class="form-control" id="condition"' not in page


def test_lending_with_a_label_stores_the_key_and_pages_show_the_label(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """A chosen condition is stored as key, the event carries the key, the page the label."""
    log_in(client, editor, settings)

    response = client.post(
        f"{WEB}/loans",
        data={
            "kind": KIND,
            "object_id": str(score_set.id),
            "recipient": "Frieda Muster",
            "condition": "Sehr gut",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    loan = db_session.scalars(select(Loan).where(Loan.object_id == score_set.id)).one()
    assert loan.condition_out == Condition.VERY_GOOD
    [event] = events_of(db_session, score_set, "loaned")
    assert event.data["condition"] == "very_good"
    page = client.get(f"{WEB}/scores/{score_set.id}").text
    assert "<dd>Sehr gut</dd>" in page
    assert "very_good" not in page


def test_unknown_condition_is_refused_at_the_form_and_stores_nothing(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """Free text is no condition: issue and return answer 422 with the message, nothing changes."""
    other = make_score_set(db_session, group, "Egerländer")
    loan = lend(db_session, group, other)
    log_in(client, editor, settings)

    issued = client.post(
        f"{WEB}/loans",
        data={
            "kind": KIND,
            "object_id": str(score_set.id),
            "recipient": "Frieda Muster",
            "condition": "leicht abgegriffen",
        },
    )
    returned = client.post(f"{WEB}/loans/{loan.id}/return", data={"condition": "Kratzer"})

    assert issued.status_code == 422
    assert "Unbekannter Zustand" in issued.text
    assert returned.status_code == 422
    assert "Unbekannter Zustand" in returned.text
    db_session.expire_all()
    assert db_session.scalars(select(Loan).where(Loan.object_id == score_set.id)).first() is None
    assert db_session.get(Loan, loan.id).returned_on is None


def test_returning_with_a_key_stores_it_and_the_history_shows_the_label(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """The return keeps the key, the history of the score set reads "Zustand: Defekt"."""
    loan = lend(db_session, group, score_set)
    log_in(client, editor, settings)

    response = client.post(
        f"{WEB}/loans/{loan.id}/return", data={"condition": "defective"}, follow_redirects=False
    )

    assert response.status_code == 303
    db_session.refresh(loan)
    assert loan.condition_in == Condition.DEFECTIVE
    history = client.get(f"{WEB}/scores/{score_set.id}/history", headers=HTMX).text
    assert "Zustand: Defekt" in history


def test_api_takes_key_or_label_returns_the_key_and_refuses_others_with_422(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """Issue with a label, return with a key; unknown values answer 422 and change nothing."""
    headers = auth(idp, editor)
    refused = client.post(
        f"{API}/loans",
        json={
            "kind": KIND,
            "object_id": str(score_set.id),
            "recipient": "Frieda Muster",
            "condition": "neuwertig",
        },
        headers=headers,
    )
    created = client.post(
        f"{API}/loans",
        json={
            "kind": KIND,
            "object_id": str(score_set.id),
            "recipient": "Frieda Muster",
            "condition": "Gut",
        },
        headers=headers,
    )
    loan_id = created.json()["id"]
    refused_return = client.post(
        f"{API}/loans/{loan_id}/return", json={"condition": "Delle"}, headers=headers
    )
    returned = client.post(
        f"{API}/loans/{loan_id}/return", json={"condition": "used"}, headers=headers
    )

    assert refused.status_code == 422
    assert created.status_code == 201
    assert created.json()["condition_out"] == "good"
    assert refused_return.status_code == 422
    assert returned.status_code == 200
    assert (returned.json()["condition_out"], returned.json()["condition_in"]) == ("good", "used")


def test_extending_changes_the_return_date_and_logs_it(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """POST extend stores the new due_on and writes the event "extended"."""
    loan = lend(db_session, group, score_set, due_on=today() + timedelta(days=3))
    new_due = today() + timedelta(days=30)
    log_in(client, editor, settings)

    response = client.post(
        f"{WEB}/loans/{loan.id}/extend",
        data={"due_on": new_due.isoformat()},
        follow_redirects=False,
    )

    assert response.status_code == 303
    db_session.refresh(loan)
    assert loan.due_on == new_due
    assert len(events_of(db_session, score_set, "extended")) == 1


def test_returning_sets_the_day_and_logs_it(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """POST return stores returned_on and writes the event "returned"."""
    loan = lend(db_session, group, score_set)
    log_in(client, editor, settings)

    response = client.post(f"{WEB}/loans/{loan.id}/return", data={}, follow_redirects=False)

    assert response.status_code == 303
    db_session.refresh(loan)
    assert loan.returned_on == today()
    assert len(events_of(db_session, score_set, "returned")) == 1


def test_list_shows_open_returned_and_overdue_loans(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """The list shows open loans, ``returned=1`` returned ones, ``overdue=1`` only late ones."""
    on_time = make_score_set(db_session, group, "Pünktlich")
    late = make_score_set(db_session, group, "Verspätet")
    back = make_score_set(db_session, group, "Zurück")
    lend(db_session, group, on_time, "Otto Offen", due_on=today() + timedelta(days=5))
    lend(db_session, group, late, "Lena Spät", due_on=today() - timedelta(days=2))
    lend(db_session, group, back, "Rita Retour", returned_on=today() - timedelta(days=1))
    log_in(client, editor, settings)

    open_page = client.get(f"{WEB}/loans").text
    returned_page = client.get(f"{WEB}/loans", params={"returned": 1}).text
    overdue_page = client.get(f"{WEB}/loans", params={"overdue": 1}).text

    assert "Otto Offen" in open_page and "Lena Spät" in open_page
    assert "Rita Retour" not in open_page
    assert "Rita Retour" in returned_page
    assert "Otto Offen" not in returned_page and "Lena Spät" not in returned_page
    assert "Lena Spät" in overdue_page
    assert "Otto Offen" not in overdue_page and "Rita Retour" not in overdue_page


# --- rights ---------------------------------------------------------------------------------


def test_member_without_permission_gets_403_on_list_and_forms(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    member: User,
    score_set: ScoreSet,
) -> None:
    """A member without ``noten.ausleihen`` may neither see the list nor open or send forms."""
    loan = lend(db_session, group, score_set)
    log_in(client, member, settings)

    assert client.get(f"{WEB}/loans").status_code == 403
    new = client.get(f"{WEB}/loans/new", params={"kind": KIND, "object_id": score_set.id})
    assert new.status_code == 403
    assert client.get(f"{WEB}/loans/{loan.id}/return").status_code == 403
    assert client.get(f"{WEB}/loans/{loan.id}/extend").status_code == 403
    post = client.post(
        f"{WEB}/loans", data={"kind": KIND, "object_id": str(score_set.id), "recipient": "X"}
    )
    assert post.status_code == 403
    assert client.post(f"{WEB}/loans/{loan.id}/return", data={}).status_code == 403
    db_session.refresh(loan)
    assert loan.returned_on is None


def test_non_member_gets_404(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
) -> None:
    """Someone outside the group learns nothing, not even that the group exists."""
    stranger = make_user(db_session, "Fremder")
    log_in(client, stranger, settings)

    assert client.get(f"{WEB}/loans").status_code == 404
    new = client.get(f"{WEB}/loans/new", params={"kind": KIND, "object_id": score_set.id})
    assert new.status_code == 404


def test_loan_of_another_group_gets_404(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """A loan or score set of a foreign group is not found, even for a Notenwart of this group."""
    foreign_group = make_group(db_session, "fremd", "Fremdhausen")
    foreign_set = make_score_set(db_session, foreign_group, "Fremdes Stück")
    foreign_loan = lend(db_session, foreign_group, foreign_set)
    log_in(client, editor, settings)

    assert client.get(f"{WEB}/loans/{foreign_loan.id}/return").status_code == 404
    assert client.post(f"{WEB}/loans/{foreign_loan.id}/return", data={}).status_code == 404
    new = client.get(f"{WEB}/loans/new", params={"kind": KIND, "object_id": foreign_set.id})
    assert new.status_code == 404
    db_session.refresh(foreign_loan)
    assert foreign_loan.returned_on is None


def test_group_without_module_noten_has_no_loan_list(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """With the module "Noten" switched off nothing lends, so the list answers 404."""
    group.enabled_modules = []
    db_session.commit()
    log_in(client, editor, settings)

    assert client.get(f"{WEB}/loans").status_code == 404


def test_navigation_shows_ausgeliehen_only_with_permission(
    client: TestClient, settings: Settings, editor: User, member: User
) -> None:
    """The entry "Ausgeliehen" is in the sidebar of a Notenwart, not of a plain member."""
    log_in(client, editor, settings)
    with_right = client.get(f"{WEB}/scores").text
    log_in(client, member, settings)
    without_right = client.get(f"{WEB}/scores").text

    assert f'href="{WEB}/loans"' in with_right
    assert f'href="{WEB}/loans"' not in without_right


# --- deleting -------------------------------------------------------------------------------


def test_lent_score_set_cannot_be_deleted_on_web_and_api(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """Deleting a score set with an open loan answers 409 and keeps it."""
    lend(db_session, group, score_set)
    log_in(client, editor, settings)

    web = client.post(f"{WEB}/scores/{score_set.id}/delete", follow_redirects=False)
    api = client.delete(f"{API}/scores/{score_set.id}", headers=auth(idp, editor))

    assert web.status_code == 409
    assert api.status_code == 409
    assert db_session.get(ScoreSet, score_set.id) is not None


def test_deleting_a_returned_score_set_removes_loans_and_anonymises_free_text_names(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """After the delete the loans are gone, free-text names in the history read "Anonymisiert"."""
    score_id = score_set.id
    log_in(client, editor, settings)
    client.post(
        f"{WEB}/loans",
        data={
            "kind": KIND,
            "object_id": str(score_id),
            "recipient": "Frieda Muster",
            "contact": "frieda@example.org",
        },
    )
    loan = db_session.scalars(select(Loan)).one()
    client.post(f"{WEB}/loans/{loan.id}/return", data={})

    response = client.post(f"{WEB}/scores/{score_id}/delete", follow_redirects=False)

    assert response.status_code == 303
    db_session.expire_all()
    assert db_session.scalars(select(Loan).where(Loan.object_id == score_id)).first() is None
    events = list(
        db_session.scalars(
            select(ObjectEvent).where(
                ObjectEvent.object_id == score_id, ObjectEvent.event.in_(["loaned", "returned"])
            )
        )
    )
    assert {event.event for event in events} == {"loaned", "returned"}
    for event in events:
        assert event.data["recipient_name"] == ANONYMOUS
        assert event.data["recipient_contact"] is None
        assert event.actor_name == "Notenwart"


def test_member_who_left_keeps_the_loan_open_and_is_marked(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    group: Group,
    editor: User,
    member: User,
    score_set: ScoreSet,
) -> None:
    """Deleting the membership leaves the loan open; the list marks the recipient."""
    membership = db_session.scalars(select(Membership).where(Membership.user_id == member.id)).one()
    loan = lend(db_session, group, score_set, "Mitglied", membership=membership)
    db_session.delete(membership)
    db_session.commit()
    db_session.expire_all()
    log_in(client, editor, settings)

    page = client.get(f"{WEB}/loans").text

    stored = db_session.get(Loan, loan.id)
    assert stored is not None and stored.returned_on is None
    assert stored.recipient_membership_id is None
    assert "Mitglied" in page
    assert "nicht mehr in der Gruppe" in page


# --- API ------------------------------------------------------------------------------------


def test_api_lends_lists_extends_and_returns(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """POST answers 201, the list has a total, extend and return change the loan."""
    headers = auth(idp, editor)
    created = client.post(
        f"{API}/loans",
        json={"kind": KIND, "object_id": str(score_set.id), "recipient": "Frieda Muster"},
        headers=headers,
    )
    loan_id = created.json()["id"]
    listing = client.get(f"{API}/loans", headers=headers).json()
    new_due = (today() + timedelta(days=14)).isoformat()
    extended = client.post(
        f"{API}/loans/{loan_id}/extend", json={"due_on": new_due}, headers=headers
    )
    returned = client.post(f"{API}/loans/{loan_id}/return", json={}, headers=headers)

    assert created.status_code == 201
    assert created.json()["object_label"] == "A-12 Böhmischer Traum"
    assert listing["total"] == 1
    assert listing["items"][0]["recipient_name"] == "Frieda Muster"
    assert extended.json()["due_on"] == new_due
    assert returned.json()["returned_on"] == today().isoformat()


def test_api_refuses_a_second_loan_of_the_same_object_with_409(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """The API answers 409 for an object that is lent already."""
    lend(db_session, group, score_set)

    response = client.post(
        f"{API}/loans",
        json={"kind": KIND, "object_id": str(score_set.id), "recipient": "Anna Beispiel"},
        headers=auth(idp, editor),
    )

    assert response.status_code == 409


def test_api_member_without_permission_gets_403(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    member: User,
    score_set: ScoreSet,
) -> None:
    """A member without ``noten.ausleihen`` may not list or lend through the API."""
    loan = lend(db_session, group, score_set)
    headers = auth(idp, member)

    assert client.get(f"{API}/loans", headers=headers).status_code == 403
    post = client.post(
        f"{API}/loans",
        json={"kind": KIND, "object_id": str(score_set.id), "recipient": "X"},
        headers=headers,
    )
    assert post.status_code == 403
    assert client.post(f"{API}/loans/{loan.id}/return", json={}, headers=headers).status_code == 403


def test_score_list_shows_recipient_to_editor_but_not_to_member(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
    member: User,
    score_set: ScoreSet,
) -> None:
    """The open loan is visible to everyone, the recipient only with ``noten.ausleihen``."""
    lend(db_session, group, score_set, "Frieda Muster", due_on=today() + timedelta(days=5))

    for_editor = client.get(f"{API}/scores", headers=auth(idp, editor)).json()["items"][0]
    for_member = client.get(f"{API}/scores", headers=auth(idp, member)).json()["items"][0]

    assert for_editor["loan"]["recipient_name"] == "Frieda Muster"
    assert for_editor["loan"]["loan_id"] is not None
    assert for_member["loan"] is not None
    assert for_member["loan"]["recipient_name"] is None
    assert for_member["loan"]["loan_id"] is None


def test_score_list_filters_by_loan_state(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """``loan=lent`` finds lent score sets, ``loan=overdue`` only the late ones."""
    free = make_score_set(db_session, group, "Im Archiv")
    on_time = make_score_set(db_session, group, "Pünktlich")
    late = make_score_set(db_session, group, "Verspätet")
    lend(db_session, group, on_time, due_on=today() + timedelta(days=5))
    lend(db_session, group, late, "Lena Spät", due_on=today() - timedelta(days=2))
    headers = auth(idp, editor)

    def titles(value: str) -> set[str]:
        items = client.get(f"{API}/scores", params={"loan": value}, headers=headers).json()
        return {item["piece"]["title"] for item in items["items"]}

    assert free.piece.title not in titles("lent")
    assert titles("lent") == {"Pünktlich", "Verspätet"}
    assert titles("overdue") == {"Verspätet"}


# --- sync and suggestions -------------------------------------------------------------------


def test_lending_gives_the_score_set_the_next_change_number(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """A loan changes what the app shows offline, so ``change_seq`` of the score set rises."""
    before = score_set.change_seq
    log_in(client, editor, settings)

    client.post(
        f"{WEB}/loans",
        data={"kind": KIND, "object_id": str(score_set.id), "recipient": "Frieda Muster"},
    )

    db_session.refresh(score_set)
    assert score_set.change_seq > before


def test_recipient_suggestions_name_members_and_earlier_recipients_but_not_anonymised(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
    member: User,
) -> None:
    """Suggestions list member names and earlier free-text recipients, never "Anonymisiert"."""
    first = make_score_set(db_session, group, "Eins")
    second = make_score_set(db_session, group, "Zwei")
    lend(db_session, group, first, "Frieda Muster", returned_on=today())
    lend(db_session, group, second, ANONYMOUS, returned_on=today())

    response = client.get(f"{API}/suggest/noten.loan_recipient", headers=auth(idp, editor))

    values = [entry["value"] for entry in response.json()]
    assert response.status_code == 200
    assert "Mitglied" in values
    assert "Frieda Muster" in values
    assert ANONYMOUS not in values


def test_issue_loan_maps_the_unique_index_to_already_lent_and_keeps_the_session_usable(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    group: Group,
    editor: User,
    score_set: ScoreSet,
) -> None:
    """Without the pre-check the index violation is AlreadyLentError, the session stays usable."""
    lend(db_session, group, score_set)
    membership = db_session.scalars(select(Membership).where(Membership.user_id == editor.id)).one()
    ctx = GroupContext(group, editor, membership, frozenset({"noten.ausleihen"}))
    monkeypatch.setattr(loan_service, "open_loan", lambda *args, **kwargs: None)

    with pytest.raises(loan_service.AlreadyLentError):
        loan_service.issue_loan(db_session, ctx, LOAN_KIND, score_set.id, recipient="Hans Muster")

    # The savepoint was rolled back alone: the session still queries and holds only the first loan
    count = db_session.scalar(
        select(func.count()).select_from(Loan).where(Loan.group_id == group.id)
    )
    assert count == 1


def test_record_loan_writes_an_open_loan_with_a_loaned_event(
    db_session: Session, group: Group, score_set: ScoreSet
) -> None:
    """A recorded loan keeps its own dates and logs only ``loaned`` while it is open."""
    loan = loan_service.record_loan(
        db_session,
        group_id=group.id,
        kind=KIND,
        object_id=score_set.id,
        recipient="Frieda Muster",
        membership_id=None,
        issued_on=date(2025, 3, 1),
        due_on=date(2025, 4, 1),
        note="Aus der alten Liste",
    )
    db_session.commit()

    stored = db_session.get(Loan, loan.id)
    assert (stored.recipient_kind, stored.recipient_name) == (RecipientKind.TEXT, "Frieda Muster")
    assert (stored.issued_on, stored.due_on, stored.returned_on) == (
        date(2025, 3, 1),
        date(2025, 4, 1),
        None,
    )
    assert stored.note == "Aus der alten Liste"
    loaned = events_of(db_session, score_set, "loaned")
    assert len(loaned) == 1
    assert loaned[0].data["recipient_name"] == "Frieda Muster"
    assert events_of(db_session, score_set, "returned") == []


def test_record_loan_with_a_return_date_also_logs_returned(
    db_session: Session, group: Group, score_set: ScoreSet
) -> None:
    """A returned loan is stored closed, with condition, and logs ``loaned`` and ``returned``."""
    loan = loan_service.record_loan(
        db_session,
        group_id=group.id,
        kind=KIND,
        object_id=score_set.id,
        recipient="Frieda Muster",
        membership_id=None,
        issued_on=date(2025, 3, 1),
        returned_on=date(2025, 3, 20),
        condition_in=Condition.GOOD,
    )
    db_session.commit()

    stored = db_session.get(Loan, loan.id)
    assert (stored.returned_on, stored.condition_in) == (date(2025, 3, 20), Condition.GOOD)
    assert len(events_of(db_session, score_set, "loaned")) == 1
    returned = events_of(db_session, score_set, "returned")
    assert len(returned) == 1
    assert returned[0].data["condition"] == "good"
    assert loan_service.open_loan(db_session, group.id, KIND, score_set.id) is None


def test_record_loan_for_a_member_is_a_member_loan(
    db_session: Session, group: Group, editor: User, score_set: ScoreSet
) -> None:
    """With a membership id the recipient is a member and linked to the membership."""
    membership = db_session.scalars(select(Membership).where(Membership.user_id == editor.id)).one()

    loan = loan_service.record_loan(
        db_session,
        group_id=group.id,
        kind=KIND,
        object_id=score_set.id,
        recipient="Notenwart",
        membership_id=membership.id,
        issued_on=date(2025, 3, 1),
    )
    db_session.commit()

    assert loan.recipient_kind == RecipientKind.MEMBER
    assert loan.recipient_membership_id == membership.id


def test_record_loan_does_not_count_the_loan_in_the_daily_figures(
    db_session: Session, group: Group, score_set: ScoreSet
) -> None:
    """Loans of the past leave the daily counters untouched, unlike ``issue_loan``."""
    loan_service.record_loan(
        db_session,
        group_id=group.id,
        kind=KIND,
        object_id=score_set.id,
        recipient="Frieda Muster",
        membership_id=None,
        issued_on=date(2025, 3, 1),
    )
    db_session.commit()

    mine = select(UsageDaily).where(UsageDaily.group_id == group.id)
    assert db_session.scalars(mine).all() == []
