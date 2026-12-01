# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the input help: suggesting existing values (composers, locations, ...) in forms.

Covers the matching and ordering of ``distinct_values``, the visibility of pieces and score sets,
the permission and 404 rules of the web and API routes, escaping, and the form attributes.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import Group, Piece, Role, User
from tutti.suggest.fields import distinct_values

WEB = "/g/beispiel/suggest"
API = "/api/v1/g/beispiel/suggest"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` used by the tests.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel", "Beispielstadt")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor (has ``noten.schreiben``).

    :param db_session: Database session of the test.
    :param group: Group the user joins.
    :return: The editor.
    """
    user = make_user(db_session, "Edda")
    add_member(db_session, group, user, Role.EDITOR)
    return user


@pytest.fixture
def member(db_session: Session, group: Group) -> User:
    """Creates a plain member without ``noten.schreiben``.

    :param db_session: Database session of the test.
    :param group: Group the user joins.
    :return: The member.
    """
    user = make_user(db_session, "Max")
    add_member(db_session, group, user, Role.MEMBER)
    return user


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


def auth(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name))


def add_pieces(db: Session, group: Group, **values: str | None) -> None:
    """Creates one piece per given composer-like value.

    :param db: Database session, committed at the end.
    :param group: Group whose account owns the pieces.
    :param values: ``composer`` and other columns of one new piece.
    """
    db.add(Piece(account_id=group.account_id, title="Stück", **values))
    db.commit()


def composers(client: TestClient, text: str = "", base: str = API, **kw: object) -> list[str]:
    """Fetches the composer values through the API.

    :param client: Logged-in test client or one with bearer headers.
    :param text: Text typed so far.
    :param base: Base path.
    :param kw: Extra arguments for ``client.get`` (headers).
    :return: The suggested values in order.
    """
    response = client.get(f"{base}/noten.composer", params={"q": text}, **kw)  # type: ignore[arg-type]
    assert response.status_code == 200
    return [item["value"] for item in response.json()]


# --- matching and ordering -----------------------------------------------------------------


def test_without_text_most_used_values_come_first(db_session: Session, group: Group) -> None:
    """Without text the values are ordered by how many entries use them."""
    for composer in ["Selten", "Oft", "Oft", "Oft", "Mittel", "Mittel"]:
        add_pieces(db_session, group, composer=composer)

    result = distinct_values(db_session, Piece.composer, [], "", 10)

    assert [(s.value, s.count) for s in result] == [("Oft", 3), ("Mittel", 2), ("Selten", 1)]


def test_empty_blank_and_null_values_never_appear(db_session: Session, group: Group) -> None:
    """NULL, empty and whitespace-only values are not suggested, with or without text."""
    for composer in [None, "", "   ", "Gälle"]:
        add_pieces(db_session, group, composer=composer)

    assert [s.value for s in distinct_values(db_session, Piece.composer, [], "", 10)] == ["Gälle"]
    assert [s.value for s in distinct_values(db_session, Piece.composer, [], "g", 10)] == ["Gälle"]


def test_text_ignores_case_and_accents(db_session: Session, group: Group) -> None:
    """Typing without accents or in other case still finds the stored spelling."""
    add_pieces(db_session, group, composer="Antonín Dvořák")
    add_pieces(db_session, group, composer="Müller")

    assert [s.value for s in distinct_values(db_session, Piece.composer, [], "dvorak", 10)] == [
        "Antonín Dvořák"
    ]
    assert [s.value for s in distinct_values(db_session, Piece.composer, [], "MUELLER", 10)] == [
        "Müller"
    ]
    assert [s.value for s in distinct_values(db_session, Piece.composer, [], "muller", 10)] == [
        "Müller"
    ]


def test_text_matches_inside_a_word(db_session: Session, group: Group) -> None:
    """A part of a name matches even when it is not at the beginning."""
    add_pieces(db_session, group, composer="Ernst Mosch")
    add_pieces(db_session, group, composer="Franz Lehár")

    assert [s.value for s in distinct_values(db_session, Piece.composer, [], "mosch", 10)] == [
        "Ernst Mosch"
    ]


def test_similar_spelling_matches(db_session: Session, group: Group) -> None:
    """A slightly different spelling (typo) still finds the value, an unrelated one does not."""
    add_pieces(db_session, group, composer="Rundel")
    add_pieces(db_session, group, composer="Zimmermann")

    assert [s.value for s in distinct_values(db_session, Piece.composer, [], "Rundl", 10)] == [
        "Rundel"
    ]


def test_start_matches_come_before_middle_matches(db_session: Session, group: Group) -> None:
    """Values starting with the text rank above values that only contain it, despite use count."""
    for composer in ["Hans Maier", "Hans Maier", "Hans Maier", "Maierhofer"]:
        add_pieces(db_session, group, composer=composer)

    result = distinct_values(db_session, Piece.composer, [], "maier", 10)

    assert [s.value for s in result] == ["Maierhofer", "Hans Maier"]


def test_limit_is_respected(db_session: Session, group: Group) -> None:
    """Never more values than the limit are returned."""
    for number in range(5):
        add_pieces(db_session, group, composer=f"Komponist {number}")

    assert len(distinct_values(db_session, Piece.composer, [], "", 3)) == 3


def test_route_returns_at_most_ten_suggestions(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """The route caps the list at 10 even when more values exist."""
    for number in range(14):
        add_pieces(db_session, group, composer=f"Komponist {number:02}")
    log_in(client, editor, settings)

    html = client.get(f"{WEB}/noten.composer").text

    assert html.count("<option") == 10


# --- visibility -----------------------------------------------------------------------------


def test_pieces_of_a_foreign_account_are_not_suggested_but_reference_catalog_is(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """Composers of another account stay hidden, reference catalog ones (no account) show."""
    other_owner = make_user(db_session, "Fremd")
    other_account = create_account(db_session, "Brassband Musterhausen", [other_owner])
    db_session.add(Piece(account_id=other_account.id, title="Fremd", composer="Fremdkomponist"))
    db_session.add(Piece(account_id=None, title="Referenz", composer="Referenzkomponist"))
    add_pieces(db_session, group, composer="Eigenkomponist")

    values = composers(client, headers=auth(idp, editor))

    assert sorted(values) == ["Eigenkomponist", "Referenzkomponist"]


def test_storage_locations_of_a_foreign_group_are_not_suggested(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """Storage locations come only from the score sets of the own group."""
    other = make_group(db_session, "andere")
    mine = make_score_set(db_session, group, "Eigen")
    mine.storage_location = "Schrank 1"
    foreign = make_score_set(db_session, other, "Fremd")
    foreign.storage_location = "Keller"
    db_session.commit()

    response = client.get(f"{API}/noten.storage_location", headers=auth(idp, editor))

    assert response.status_code == 200
    assert response.json() == [{"value": "Schrank 1", "count": 1}]


@pytest.mark.parametrize(
    ("field", "column"),
    [
        ("noten.composer", "composer"),
        ("noten.arranger", "arranger"),
        ("noten.publisher", "publisher"),
        ("noten.genre", "genre"),
    ],
)
def test_each_piece_field_reads_its_own_column(
    client: TestClient,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
    field: str,
    column: str,
) -> None:
    """Each piece field suggests values of its own column only."""
    add_pieces(db_session, group, **{column: f"Wert {column}"})

    response = client.get(f"{API}/{field}", headers=auth(idp, editor))

    assert response.json() == [{"value": f"Wert {column}", "count": 1}]


# --- web and API: permissions and errors ---------------------------------------------------


def test_editor_gets_options_from_the_web_route(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """The web route answers with an option per value."""
    add_pieces(db_session, group, composer="Gälle")
    log_in(client, editor, settings)

    response = client.get(f"{WEB}/noten.composer", params={"q": "galle"})

    assert response.status_code == 200
    assert '<option value="Gälle">' in response.text


def test_web_route_escapes_values(
    client: TestClient, settings: Settings, db_session: Session, group: Group, editor: User
) -> None:
    """A value containing markup is escaped in the option list."""
    add_pieces(db_session, group, composer='<script>alert(1)</script> "x"')
    log_in(client, editor, settings)

    html = client.get(f"{WEB}/noten.composer").text

    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_member_without_write_permission_gets_403_on_web(
    client: TestClient, settings: Settings, db_session: Session, group: Group, member: User
) -> None:
    """A member without ``noten.schreiben`` may not read suggestions."""
    add_pieces(db_session, group, composer="Gälle")
    log_in(client, member, settings)

    assert client.get(f"{WEB}/noten.composer").status_code == 403


def test_member_without_write_permission_gets_403_on_api(
    client: TestClient, idp: FakeIdp, group: Group, member: User
) -> None:
    """The API applies the same permission rule."""
    assert client.get(f"{API}/noten.composer", headers=auth(idp, member)).status_code == 403


def test_unknown_field_gets_404_on_web_and_api(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    group: Group,
    editor: User,
) -> None:
    """A key no module announces answers with 404."""
    assert client.get(f"{API}/noten.unbekannt", headers=auth(idp, editor)).status_code == 404
    log_in(client, editor, settings)
    assert client.get(f"{WEB}/noten.unbekannt").status_code == 404


def test_api_returns_value_and_count(
    client: TestClient, idp: FakeIdp, db_session: Session, group: Group, editor: User
) -> None:
    """The API answers with a JSON list of ``value`` and ``count``."""
    add_pieces(db_session, group, composer="Mosch")
    add_pieces(db_session, group, composer="Mosch")

    response = client.get(f"{API}/noten.composer", headers=auth(idp, editor))

    assert response.json() == [{"value": "Mosch", "count": 2}]


# --- form -----------------------------------------------------------------------------------


def test_score_form_has_suggest_attributes_and_datalists(
    client: TestClient, settings: Settings, group: Group, editor: User
) -> None:
    """The form wires composer, arranger, publisher, genre and storage location to suggestions."""
    log_in(client, editor, settings)

    page = client.get("/g/beispiel/scores/new").text

    for name in ["composer", "arranger", "publisher", "genre", "storage_location"]:
        assert f'data-suggest-url="/g/beispiel/suggest/noten.{name}"' in page
        assert f'<datalist id="{name}-suggestions">' in page


def test_switched_off_module_answers_404_on_web_and_api(
    client: TestClient,
    settings: Settings,
    idp: FakeIdp,
    db_session: Session,
    group: Group,
    editor: User,
) -> None:
    """With the module "noten" switched off its fields are unknown, on web and API."""
    group.enabled_modules = []
    db_session.commit()
    assert client.get(f"{API}/noten.composer", headers=auth(idp, editor)).status_code == 404
    log_in(client, editor, settings)
    assert client.get(f"{WEB}/noten.composer").status_code == 404
