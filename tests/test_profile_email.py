# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the email address of a login (#612): which claim it comes from and the profile."""

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.auth.oidc import apply_claims, read_email
from tutti.config import Settings
from tutti.models import Group, Role

NO_ADDRESS = "Keine E-Mail-Adresse vom Anmeldedienst übermittelt."
NO_GRAVATAR = "Ohne Adresse kann Tutti kein Gravatar abrufen."


def from_username(settings: Settings, on: bool = True) -> Settings:
    """Copies the settings with ``OIDC_EMAIL_FROM_USERNAME`` set.

    :param settings: Settings of the app under test.
    :param on: Value of the switch.
    :return: The changed copy.
    """
    return settings.model_copy(update={"oidc_email_from_username": on})


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


def test_email_claim_is_taken_and_named(settings: Settings) -> None:
    """The ``email`` claim is trimmed, lower-cased and named as the source."""
    claims = {"email": " Ada@Example.ORG ", "preferred_username": "eva@example.org"}

    assert read_email(claims, from_username(settings)) == ("ada@example.org", "email")


def test_username_is_ignored_while_the_switch_is_off(settings: Settings) -> None:
    """By default only ``email`` counts, a login name that looks like an address does not."""
    claims = {"preferred_username": "ada@example.org", "upn": "ada@example.org"}

    assert read_email(claims, settings) == (None, None)


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        ({"preferred_username": "Ada@Example.org"}, ("ada@example.org", "preferred_username")),
        ({"upn": "ada@example.org"}, ("ada@example.org", "upn")),
        (
            {"preferred_username": "ada", "upn": "ada@example.org"},
            ("ada@example.org", "upn"),
        ),
        (
            {"email": "", "preferred_username": "ada@example.org"},
            ("ada@example.org", "preferred_username"),
        ),
        ({"preferred_username": "ada"}, (None, None)),
        ({"preferred_username": "ada@localhost"}, (None, None)),
        ({"preferred_username": "ada lovelace@example.org"}, (None, None)),
        ({"upn": "ada_example.org#EXT#@tenant.example"}, (None, None)),
        ({"upn": 42}, (None, None)),
        ({}, (None, None)),
    ],
    ids=[
        "preferred_username",
        "upn",
        "upn when preferred_username is no address",
        "empty email claim",
        "plain login name",
        "no dot in the domain",
        "blank inside",
        "entra guest",
        "no string",
        "no claim",
    ],
)
def test_username_stands_in_only_when_it_looks_like_an_address(
    claims: dict[str, Any], expected: tuple[str | None, str | None], settings: Settings
) -> None:
    """With the switch on ``preferred_username`` and then ``upn`` stand in for ``email``.

    :param claims: Claims of the login.
    :param expected: Address and claim name expected.
    """
    assert read_email(claims, from_username(settings)) == expected


def test_login_stores_the_address_with_its_claim(db_session: Session, settings: Settings) -> None:
    """``apply_claims`` remembers the claim and forgets both when the address goes away."""
    claims = {"sub": "abc", "name": "Ada", "upn": "ada@example.org"}

    user = apply_claims(db_session, claims, from_username(settings))

    assert (user.email, user.email_claim) == ("ada@example.org", "upn")

    user = apply_claims(db_session, {"sub": "abc", "name": "Ada"}, from_username(settings))

    assert (user.email, user.email_claim) == (None, None)


def show_profile(
    client: TestClient,
    db_session: Session,
    settings: Settings,
    group: Group,
    app: FastAPI,
    *,
    email: str | None,
    email_claim: str | None = None,
    gravatar: bool = False,
) -> str:
    """Logs in a member with the given address and returns their profile page.

    :param client: Test client of the app.
    :param db_session: Database session of the test.
    :param settings: Settings of the app under test.
    :param group: Group the member belongs to.
    :param app: The app, its settings are replaced for the Gravatar switch.
    :param email: Address stored at the user.
    :param email_claim: Claim stored as its source.
    :param gravatar: Value of ``GRAVATAR_FALLBACK``.
    :return: HTML of ``/g/beispiel/profile``.
    """
    app.state.settings = settings.model_copy(update={"gravatar_fallback": gravatar})
    user = make_user(db_session, "Ada")
    user.email = email
    user.email_claim = email_claim
    db_session.commit()
    add_member(db_session, group, user, Role.MEMBER)
    log_in(client, user, settings)
    response = client.get("/g/beispiel/profile")
    assert response.status_code == 200
    return response.text


@pytest.mark.parametrize(
    ("claim", "note"),
    [
        ("email", "Vom Anmeldedienst übermittelt (Claim „email“)."),
        ("upn", "Aus dem Anmeldenamen übernommen (Claim „upn“)."),
        ("preferred_username", "Aus dem Anmeldenamen übernommen (Claim „preferred_username“)."),
        (None, "Vom Anmeldedienst übermittelt."),
    ],
)
def test_profile_shows_the_address_and_its_claim(
    claim: str | None,
    note: str,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    group: Group,
    app: FastAPI,
) -> None:
    """The own address appears with its source; without a stored claim only the general note.

    :param claim: Claim stored at the user.
    :param note: Note expected next to the address.
    """
    page = show_profile(
        client, db_session, settings, group, app, email="ada@example.org", email_claim=claim
    )

    assert "ada@<wbr>example.<wbr>org" in page or "ada@example.org" in page
    assert note in page
    assert NO_ADDRESS not in page


@pytest.mark.parametrize("gravatar", [False, True], ids=["fallback off", "fallback on"])
def test_profile_without_address_says_so(
    gravatar: bool,
    client: TestClient,
    db_session: Session,
    settings: Settings,
    group: Group,
    app: FastAPI,
) -> None:
    """Without an address the page says so; the Gravatar note only with the fallback on.

    :param gravatar: Value of ``GRAVATAR_FALLBACK``.
    """
    page = show_profile(client, db_session, settings, group, app, email=None, gravatar=gravatar)

    assert NO_ADDRESS in page
    assert (NO_GRAVATAR in page) is gravatar


def test_profile_with_address_has_no_gravatar_warning(
    client: TestClient, db_session: Session, settings: Settings, group: Group, app: FastAPI
) -> None:
    """With an address and the fallback on nothing warns about Gravatar."""
    page = show_profile(
        client, db_session, settings, group, app, email="ada@example.org", gravatar=True
    )

    assert NO_GRAVATAR not in page


def test_profile_never_shows_the_address_of_another_member(
    client: TestClient, db_session: Session, settings: Settings, group: Group, app: FastAPI
) -> None:
    """Another member's address stays off the own profile, even when the own one is missing."""
    other = make_user(db_session, "Eva")
    other.email = "eva.secret@example.org"
    other.email_claim = "email"
    db_session.commit()
    add_member(db_session, group, other, Role.MEMBER)

    page = show_profile(client, db_session, settings, group, app, email=None)

    assert "eva.secret" not in page
    assert NO_ADDRESS in page
