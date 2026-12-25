# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the fixes after the review of the access link and the membership sync (#713).

Covers the claim page in a real browser (same-origin referrer policy, so the POST carries the
origin), the account states on the claim (deletion, read-only), the member limit in the sync and
in linking by hand, the daily round for the states of an account, the redirect after a claim,
deleting a person, the default of ``counts_for_honours`` on the API and in the form, switching the
module off, and the open link on the API sheet. All names are invented.
"""

# ruff: noqa: F811
import re
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tests.register_link_helpers import (
    give_area,
    keeper_context,
    make_club,
    make_person,
    membership_of,
)
from tests.test_register_link_pages import CLAIM, SHEET, create_token, kapelle, sign_in  # noqa: F401
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti.auth.csrf import origin_of
from tutti.clock import today
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.groups.roles import COMMITTEE_KEY
from tutti.models import (
    AccountState,
    Group,
    Membership,
    MembershipSource,
    QuotaProfile,
    RegisterAccessLink,
    RegisterAreaPeriod,
    ValueKind,
)
from tutti.models import Role as RoleKey
from tutti.modules import switch_modules
from tutti.modules.mitglieder import people as people_service
from tutti.modules.mitglieder.membership_sync import (
    sync_account,
    sync_account_due,
    sync_person,
)
from tutti.modules.mitglieder.user_link import UserLinkError, link_user


def day() -> date:
    """Returns the local day at call time, never at import (#807)."""
    return today()


def limited_club(db: Session, members: int) -> Group:
    """Builds a club whose profile allows only some members, with the module on.

    :param db: Database session of the test.
    :param members: The member limit of the account.
    :return: The group.
    """
    profile = QuotaProfile(name=f"Profil {uuid.uuid4()}", max_members=members)
    db.add(profile)
    account = create_account(db, "Begrenzter Verein", [make_user(db)])
    account.quota_profile_id = profile.id
    db.commit()
    group = make_group(db, "begrenzt", account=account)
    switch_modules(db, group, {"mitglieder"})
    db.commit()
    return group


# --- 1 CSRF: a browser posts with the origin of the app ----------------------------


def test_claim_page_lets_the_browser_send_its_origin(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """The page keeps the origin on the POST (``same-origin``), and the POST with it works."""
    anna = make_person(db_session, kapelle.account, "17")
    give_area(db_session, anna, kapelle, day() - timedelta(days=3))
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)
    log_in(client, make_user(db_session, "Neu Angemeldet"), settings)

    page = client.get(f"{CLAIM}/{token}")

    assert page.headers["referrer-policy"] == "same-origin"
    # What Chromium sends after "no-referrer" is refused, what it sends after "same-origin" works
    null = client.post(f"{CLAIM}/{token}", headers={"Origin": "null"}, follow_redirects=False)
    assert null.status_code == 403
    done = client.post(
        f"{CLAIM}/{token}",
        headers={"Origin": origin_of(settings.base_url)},
        follow_redirects=False,
    )
    assert done.status_code == 303


# --- 2 account states on the claim ----------------------------


def test_claim_of_a_club_being_deleted_is_the_normal_404(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """A club in deletion answers GET and POST like an unknown token."""
    anna = make_person(db_session, kapelle.account, "1")
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)
    kapelle.account.state = AccountState.DELETION
    db_session.commit()
    log_in(client, make_user(db_session, "Neu"), settings)

    assert client.get(f"{CLAIM}/{token}").status_code == 404
    assert client.post(f"{CLAIM}/{token}").status_code == 404
    db_session.refresh(anna)
    assert anna.user_id is None


def test_claim_of_a_read_only_club_is_refused_without_a_write(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """The page shows, the POST says the club is read-only, names nobody and links nothing."""
    anna = make_person(db_session, kapelle.account, "1", "Geheim")
    give_area(db_session, anna, kapelle, day() - timedelta(days=3))
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)
    kapelle.account.state = AccountState.READ_ONLY
    db_session.commit()
    newcomer = make_user(db_session, "Neu")
    log_in(client, newcomer, settings)

    assert client.get(f"{CLAIM}/{token}").status_code == 200
    refused = client.post(f"{CLAIM}/{token}")

    assert refused.status_code == 403
    assert "nur lesbar" in refused.text
    db_session.refresh(anna)
    assert anna.user_id is None
    assert membership_of(db_session, kapelle, newcomer) is None
    assert db_session.scalars(select(RegisterAccessLink)).one().used_at is None


# --- 3 member limit ----------------------------


def test_sync_skips_a_membership_at_the_member_limit(
    db_session: Session, settings: Settings
) -> None:
    """The second login does not break the sync: it is skipped, counted and logged."""
    group = limited_club(db_session, 1)
    limited = settings.model_copy(update={"quotas_enabled": True})
    users = [make_user(db_session, f"Mitglied {n}") for n in "AB"]
    for number, user in enumerate(users, 1):
        person = make_person(db_session, group.account, str(number), user=user)
        give_area(db_session, person, group, day() - timedelta(days=1))
    db_session.commit()

    result = sync_account(db_session, group.account, settings=limited)

    assert (result.added, result.skipped) == (1, 1)
    assert (
        len(db_session.scalars(select(Membership).where(Membership.group_id == group.id)).all())
        == 1
    )


def test_linking_by_hand_and_claiming_report_the_member_limit(
    db_session: Session, settings: Settings
) -> None:
    """Linking by hand answers 409 with a clear text when the account is full."""
    group = limited_club(db_session, 1)
    limited = settings.model_copy(update={"quotas_enabled": True})
    ctx = keeper_context(db_session, group)
    # With several accounts only an app admin sees who waits without a group (#1125)
    ctx.user.is_admin = True
    # The keeper is the one member the limit allows
    first = make_person(db_session, group.account, "1")
    give_area(db_session, first, group, day() - timedelta(days=1))
    newcomer = make_user(db_session, "Neu")
    db_session.commit()

    with pytest.raises(UserLinkError) as error:
        link_user(db_session, ctx, first, newcomer.id, limited)

    assert error.value.status == 409
    assert "Höchstzahl an Mitgliedern" in error.value.message


# --- 4 worker and account states ----------------------------


def test_daily_round_skips_deletion_and_only_ends_in_read_only(db_session: Session) -> None:
    """A club in deletion is left alone; a read-only club loses expired memberships, gains none."""
    (kapelle,) = make_club(db_session, "kapelle")
    ended_user = make_user(db_session, "Abgelaufen")
    new_user = make_user(db_session, "Neu")
    ended = make_person(db_session, kapelle.account, "1", user=ended_user)
    give_area(db_session, ended, kapelle, day() - timedelta(days=30))
    sync_person(db_session, ended)
    assert membership_of(db_session, kapelle, ended_user) is not None
    period = db_session.scalars(
        select(RegisterAreaPeriod).where(RegisterAreaPeriod.person_id == ended.id)
    ).one()
    period.valid_to = day() - timedelta(days=1)
    fresh = make_person(db_session, kapelle.account, "2", user=new_user)
    give_area(db_session, fresh, kapelle, day() - timedelta(days=1))
    kapelle.account.state = AccountState.DELETION
    db_session.commit()

    assert sync_account_due(db_session).changed is False
    assert membership_of(db_session, kapelle, ended_user) is not None

    kapelle.account.state = AccountState.READ_ONLY
    db_session.commit()
    result = sync_account_due(db_session)

    assert (result.added, result.ended) == (0, 1)
    assert membership_of(db_session, kapelle, ended_user) is None
    assert membership_of(db_session, kapelle, new_user) is None


# --- 5 redirect after a claim ----------------------------


def test_claim_redirects_within_the_club_of_the_link(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """A register membership of the user in another club never decides the target."""
    anna = make_person(db_session, kapelle.account, "1")
    give_area(db_session, anna, kapelle, day() - timedelta(days=1))
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    token = create_token(client, anna)
    newcomer = make_user(db_session, "Neu")
    other = make_group(
        db_session,
        "aaa-fremd",
        account=create_account(db_session, "Anderer Verein", [make_user(db_session)]),
    )
    add_member(db_session, other, newcomer, RoleKey.MEMBER)
    db_session.scalars(select(Membership).where(Membership.group_id == other.id)).all()[
        0
    ].source = MembershipSource.REGISTER
    db_session.commit()
    log_in(client, newcomer, settings)

    done = client.post(f"{CLAIM}/{token}", follow_redirects=False)

    assert done.headers["location"] == "/g/kapelle"


# --- 6 deleting a person ----------------------------


def test_deleting_a_person_ends_their_register_memberships_at_once(db_session: Session) -> None:
    """The memberships made for the login end in the same transaction, not at the next round."""
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    user = make_user(db_session, "Erika Login")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day() - timedelta(days=1))
    sync_person(db_session, person)
    assert membership_of(db_session, kapelle, user) is not None

    people_service.delete_person(db_session, ctx, person)
    db_session.commit()

    assert membership_of(db_session, kapelle, user) is None


# --- 7 counts_for_honours ----------------------------


def test_switch_to_a_non_member_status_does_not_count_for_honours(env: Env) -> None:
    """Left out, the flag follows the status; an explicit value is kept."""
    person = env.person("1", "Anna", "Beispiel")
    helper = env.value(ValueKind.STATUS, "Aushilfe")
    active = env.value(ValueKind.STATUS, "Aktiv")

    first = env.client.post(
        f"{PEOPLE}/{person.id}/status/switch",
        json={"value_id": str(helper.id), "on": "2024-03-01"},
        headers=env.headers,
    )
    assert first.status_code == 201 and first.json()["period"]["counts_for_honours"] is False
    second = env.client.post(
        f"{PEOPLE}/{person.id}/status/switch",
        json={"value_id": str(active.id), "on": "2024-04-01"},
        headers=env.headers,
    )
    assert second.json()["period"]["counts_for_honours"] is True
    explicit = env.client.post(
        f"{PEOPLE}/{person.id}/status/switch",
        json={"value_id": str(helper.id), "on": "2024-05-01", "counts_for_honours": True},
        headers=env.headers,
    )
    assert explicit.json()["period"]["counts_for_honours"] is True


def test_status_form_presets_the_checkbox_from_the_status(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """Each status option says whether it counts by default; Aushilfe and Gast do not."""
    anna = make_person(db_session, kapelle.account, "1")
    sign_in(db_session, kapelle, client, settings, "mitglieder")

    page = client.get(f"{SHEET}/{anna.id}").text

    assert re.search(r'data-counts-default="">Aushilfe', page)
    assert re.search(r'data-counts-default="">Gast', page)
    assert re.search(r'data-counts-default="1">Aktiv', page)


# --- 8 module switched off ----------------------------


def test_switching_the_module_off_makes_register_memberships_manual(db_session: Session) -> None:
    """Nothing keeps them in step any more, so they stay as memberships by hand."""
    (kapelle,) = make_club(db_session, "kapelle")
    user = make_user(db_session, "Erika Login")
    person = make_person(db_session, kapelle.account, "1", user=user)
    give_area(db_session, person, kapelle, day() - timedelta(days=1))
    sync_person(db_session, person)
    assert membership_of(db_session, kapelle, user).source == MembershipSource.REGISTER

    switch_modules(db_session, kapelle, set())

    assert membership_of(db_session, kapelle, user).source == MembershipSource.MANUAL


# --- 9 candidates ----------------------------


def test_candidates_include_users_who_belong_to_no_account(
    client: TestClient, db_session: Session, kapelle: Group, settings: Settings
) -> None:
    """A user who waits after the first login is offered; the instance belongs to one club."""
    anna = make_person(db_session, kapelle.account, "1")
    sign_in(db_session, kapelle, client, settings, "mitglieder")
    make_user(db_session, "Berta Wartend")

    page = client.get(f"{SHEET}/{anna.id}").text

    assert "Berta Wartend" in page


# --- 11 API sheet ----------------------------


def test_api_sheet_shows_the_open_link_only_with_the_right_to_edit(env: Env) -> None:
    """A reader gets ``access_link: null``, the keeper sees the expiry."""
    person = env.person("1", "Anna", "Beispiel")
    env.client.post(f"{PEOPLE}/{person.id}/access-link", headers=env.headers)
    assert env.client.get(f"{PEOPLE}/{person.id}", headers=env.headers).json()["access_link"]

    env.give(COMMITTEE_KEY)
    sheet = env.client.get(f"{PEOPLE}/{person.id}", headers=env.headers)

    assert sheet.status_code == 200 and sheet.json()["access_link"] is None
