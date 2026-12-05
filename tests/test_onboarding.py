# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the onboarding of new members (#534): note in the group, steps on the profile, API."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import API_SUBJECT, FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.auth.oidc import apply_claims
from tutti.config import Settings
from tutti.models import Group, Instrument, MemberInstrument, Membership, OnboardingState, User
from tutti.onboarding import choose_state, onboarding_status

WELCOME_TEXT = "Willkommen bei Tutti!"
HINT_TEXT = "Dein Profil ist noch nicht eingerichtet"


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
    """Creates the group of the tests.

    :param db_session: Database session.
    :return: The group ``beispielstadt``.
    """
    return make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt")


def newcomer(db: Session, group: Group) -> tuple[User, Membership]:
    """Creates a member at the start of the onboarding, as after the first login.

    :param db: Database session, committed at the end.
    :param group: Group the member joins.
    :return: User and membership.
    """
    user = make_user(db, "Nora")
    user.onboarding = OnboardingState.WELCOME
    db.commit()
    return user, add_member(db, group, user)


def give_instrument(db: Session, membership: Membership) -> None:
    """Gives a membership an instrument, as the board or the profile would.

    :param db: Database session, committed at the end.
    :param membership: The membership.
    """
    horn = db.scalar(select(Instrument).where(Instrument.name == "Horn"))
    db.add(MemberInstrument(membership_id=membership.id, instrument_id=horn.id))
    db.commit()


def test_first_login_starts_the_onboarding_and_a_known_user_keeps_their_state(
    db_session: Session, settings: Settings
) -> None:
    """A user created by a login starts with ``welcome``, a second login changes nothing."""
    user = apply_claims(db_session, {"sub": "neu-1", "name": "Nora"}, settings)
    assert user.onboarding == OnboardingState.WELCOME

    user.onboarding = OnboardingState.SKIPPED
    db_session.commit()
    again = apply_claims(db_session, {"sub": "neu-1", "name": "Nora"}, settings)

    assert again.onboarding == OnboardingState.SKIPPED


def test_users_from_seeds_and_before_the_update_count_as_done(db_session: Session) -> None:
    """Users written without the field never see the onboarding (column default ``done``)."""
    assert make_user(db_session).onboarding == OnboardingState.DONE


def test_new_member_sees_the_welcome_on_the_group_pages_but_not_on_the_profile(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The welcome leads to the profile; the profile shows the steps instead of the note."""
    user, _ = newcomer(db_session, group)
    log_in(client, user, settings)

    page = client.get("/g/beispielstadt").text
    profile = client.get("/g/beispielstadt/profile").text

    assert WELCOME_TEXT in page
    assert 'href="/g/beispielstadt/profile#onboarding"' in page
    assert "Profil einrichten" in page
    assert WELCOME_TEXT not in profile
    assert 'id="onboarding"' in profile
    assert "0 von 1 Schritt erledigt" in profile
    assert 'href="#own-instruments"' in profile


def test_later_leaves_a_quiet_hint_and_skip_ends_the_onboarding(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Later keeps a line with the open step, skipping removes every note."""
    user, _ = newcomer(db_session, group)
    log_in(client, user, settings)

    response = client.post(
        "/me/onboarding", data={"state": "open", "next": "/g/beispielstadt"}, follow_redirects=False
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/g/beispielstadt"
    page = client.get("/g/beispielstadt").text
    assert WELCOME_TEXT not in page
    assert HINT_TEXT in page
    assert "Instrumente wählen" in page

    client.post("/me/onboarding", data={"state": "skipped", "next": "/g/beispielstadt"})

    db_session.refresh(user)
    assert user.onboarding == OnboardingState.SKIPPED
    page = client.get("/g/beispielstadt").text
    assert HINT_TEXT not in page
    assert WELCOME_TEXT not in page
    assert 'id="onboarding"' not in client.get("/g/beispielstadt/profile").text


def test_the_first_instrument_finishes_the_onboarding(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Adding an instrument on the profile is the step, the onboarding ends with ``done``."""
    user, _ = newcomer(db_session, group)
    horn = db_session.scalar(select(Instrument).where(Instrument.name == "Horn"))
    log_in(client, user, settings)

    client.post("/g/beispielstadt/profile/instruments", data={"instrument_id": str(horn.id)})

    db_session.refresh(user)
    assert user.onboarding == OnboardingState.DONE
    assert WELCOME_TEXT not in client.get("/g/beispielstadt").text
    assert 'id="onboarding"' not in client.get("/g/beispielstadt/profile").text


def test_an_instrument_set_by_the_board_hides_the_note_and_offers_done(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With every step done elsewhere no note shows; the profile offers "Fertig"."""
    user, membership = newcomer(db_session, group)
    give_instrument(db_session, membership)
    log_in(client, user, settings)

    assert WELCOME_TEXT not in client.get("/g/beispielstadt").text
    profile = client.get("/g/beispielstadt/profile").text
    assert "1 von 1 Schritt erledigt" in profile
    assert 'name="state" value="done"' in profile

    client.post("/me/onboarding", data={"state": "done", "next": "/g/beispielstadt/profile"})

    db_session.refresh(user)
    assert user.onboarding == OnboardingState.DONE


def test_an_instrument_in_another_group_counts_for_every_group(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The step is done for the user, not per group."""
    user, membership = newcomer(db_session, group)
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    add_member(db_session, other, user)
    give_instrument(db_session, membership)
    log_in(client, user, settings)

    assert WELCOME_TEXT not in client.get("/g/musterhausen").text


def test_existing_members_and_admins_without_membership_see_nothing(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Users from before #534 and an app admin outside the group get no note."""
    member = make_user(db_session)
    add_member(db_session, group, member)
    log_in(client, member, settings)
    assert WELCOME_TEXT not in client.get("/g/beispielstadt").text
    assert 'id="onboarding"' not in client.get("/g/beispielstadt/profile").text

    admin = make_user(db_session, "Admin", is_admin=True)
    admin.onboarding = OnboardingState.WELCOME
    db_session.commit()
    log_in(client, admin, settings)
    page = client.get("/g/beispielstadt").text
    assert WELCOME_TEXT not in page
    assert HINT_TEXT not in page


def test_the_web_refuses_welcome_and_goes_back_only_to_local_paths(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """``welcome`` only comes from the first login; a foreign target is not followed."""
    user, _ = newcomer(db_session, group)
    log_in(client, user, settings)

    refused = client.post("/me/onboarding", data={"state": "welcome"}, follow_redirects=False)
    assert refused.status_code == 400
    for target in ("https://example.org/", "//example.org"):
        foreign = client.post(
            "/me/onboarding",
            data={"state": "open", "next": target},
            follow_redirects=False,
        )
        assert foreign.status_code == 303
        assert foreign.headers["location"] == "/"


def test_open_never_brings_a_finished_onboarding_back(db_session: Session) -> None:
    """A late "Später" of an app leaves ``done`` and ``skipped`` as they are."""
    user = make_user(db_session)
    for finished in (OnboardingState.DONE, OnboardingState.SKIPPED):
        user.onboarding = finished
        choose_state(user, OnboardingState.OPEN)
        assert user.onboarding == finished
    with pytest.raises(ValueError):
        choose_state(user, OnboardingState.WELCOME)


def test_status_costs_no_query_outside_the_onboarding(db_session: Session) -> None:
    """``done`` users answer without looking up their instruments."""
    status = onboarding_status(db_session, make_user(db_session))

    assert status.done_steps == frozenset()
    assert status.pending is False
    assert status.active is False


def test_api_reports_the_onboarding_of_a_first_login(
    client: TestClient, idp: FakeIdp, db_session: Session
) -> None:
    """A user the app creates starts the onboarding too, the same as on the web."""
    body = client.get("/api/v1/me", headers=bearer(idp.token(sub="neu-app"))).json()

    assert body["onboarding"] == {
        "state": "welcome",
        "pending": True,
        "steps": [{"key": "instruments", "label": "Instrumente wählen", "done": False}],
    }


def test_api_reports_nothing_for_known_users(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Users from before the onboarding get ``done`` without steps."""
    api_member(db_session, group)

    body = client.get("/api/v1/me", headers=bearer(idp.token())).json()

    assert body["onboarding"] == {"state": "done", "pending": False, "steps": []}


def test_api_stores_the_choice_for_the_web_too(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group
) -> None:
    """Later and skipped from the app hold on the web; unknown values answer 422."""
    api_member(db_session, group)
    user = db_session.scalar(select(User).where(User.oidc_subject == API_SUBJECT))
    user.onboarding = OnboardingState.WELCOME
    db_session.commit()
    headers = bearer(idp.token())

    later = client.put("/api/v1/me/onboarding", json={"state": "open"}, headers=headers)
    assert later.status_code == 200
    assert later.json()["state"] == "open"
    assert later.json()["pending"] is True

    skipped = client.put("/api/v1/me/onboarding", json={"state": "skipped"}, headers=headers)
    assert skipped.json() == {"state": "skipped", "pending": False, "steps": []}
    db_session.refresh(user)
    assert user.onboarding == OnboardingState.SKIPPED

    again = client.put("/api/v1/me/onboarding", json={"state": "open"}, headers=headers)
    assert again.json()["state"] == "skipped"

    for value in ("welcome", "later"):
        response = client.put("/api/v1/me/onboarding", json={"state": value}, headers=headers)
        assert response.status_code == 422


def test_api_onboarding_needs_a_token(client: TestClient, idp: FakeIdp) -> None:
    assert client.put("/api/v1/me/onboarding", json={"state": "open"}).status_code == 401
