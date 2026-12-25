# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the GEMA music sequence as CSV: columns, Excel compatibility, injection, snapshot."""

import csv
import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import (
    add_heading_entry,
    add_member,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.table_export import safe_cell
from tutti.models import Group, Role, SetlistEntryKind, User
from tutti.modules.noten.setlists.export import gema_csv
from tutti.modules.noten.setlists.service import SetlistRow, mark_played


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group the tests work in.

    :param db_session: Database session of the test.
    :return: The group ``beispiel``.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor of the group.

    :param db_session: Database session of the test.
    :param group: Group of the test.
    :return: The editor.
    """
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    return user


def parse(content: bytes) -> list[list[str]]:
    """Reads the CSV the way Excel in a German locale does.

    :param content: Response body.
    :return: Rows of cells, the header first.
    """
    assert content.startswith(b"\xef\xbb\xbf"), "Excel needs the byte order mark for umlauts"
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig")), delimiter=";"))


def test_columns_order_and_umlauts(
    client: TestClient, db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    setlist = make_setlist(db_session, group, "Frühjahrskonzert")
    first = make_score_set(db_session, group, "Böhmischer Traum", composer="Norbert Gälle")
    first.piece.arranger = "Jörg Müller"
    first.piece.publisher = "Verlag Ä"
    first.piece.gema_work_number = "W-123"
    first.piece.duration_seconds = 210
    add_heading_entry(db_session, setlist, "Pause")
    add_piece_entry(db_session, setlist, first)
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Walzer"))
    log_in(client, editor, settings)

    response = client.get(f"/g/beispiel/setlists/{setlist.id}/gema.csv")

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert "attachment" in response.headers["content-disposition"]
    assert "GEMA_Fr%C3%BChjahrskonzert.csv" in response.headers["content-disposition"]
    assert parse(response.content) == [
        ["Titel", "Komponist", "Arrangeur", "Verlag", "GEMA-Werknummer", "Dauer"],
        ["Böhmischer Traum", "Norbert Gälle", "Jörg Müller", "Verlag Ä", "W-123", "3:30"],
        ["Walzer", "", "", "", "", ""],
    ]


@pytest.mark.parametrize("start", ["=", "+", "-", "@"])
def test_cells_that_look_like_formulas_are_neutralized(start: str) -> None:
    assert safe_cell(f"{start}SUM(A1)") == f"'{start}SUM(A1)"
    assert safe_cell("Normaler Titel") == "Normaler Titel"


def test_injection_in_every_text_column() -> None:
    row = SetlistRow(
        kind=SetlistEntryKind.PIECE,
        title='=HYPERLINK("http://evil")',
        composer="+1",
        arranger="-2",
        publisher="@x",
        gema_work_number="\t=1",
    )

    cells = parse(gema_csv([row]))[1]

    assert all(cell.startswith("'") for cell in cells[:5])


def test_played_setlist_exports_the_snapshot(
    client: TestClient, db_session: Session, settings: Settings, group: Group, editor: User
) -> None:
    setlist = make_setlist(db_session, group)
    score_set = make_score_set(db_session, group, "Alter Titel")
    add_piece_entry(db_session, setlist, score_set)
    mark_played(db_session, setlist)
    score_set.piece.title = "Neuer Titel"
    db_session.commit()
    log_in(client, editor, settings)

    rows = parse(client.get(f"/g/beispiel/setlists/{setlist.id}/gema.csv").content)

    assert rows[1][0] == "Alter Titel"


def test_member_and_outsider_get_no_export(
    client: TestClient, db_session: Session, settings: Settings, group: Group
) -> None:
    setlist = make_setlist(db_session, group)
    member = make_user(db_session, "Mitglied")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)
    assert client.get(f"/g/beispiel/setlists/{setlist.id}/gema.csv").status_code == 403

    outsider = make_user(db_session, "Fremd")
    log_in(client, outsider, settings)
    assert client.get(f"/g/beispiel/setlists/{setlist.id}/gema.csv").status_code == 404


def test_api_serves_the_same_file(
    client: TestClient,
    app: FastAPI,
    db_session: Session,
    settings: Settings,
    group: Group,
    editor: User,
) -> None:
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    setlist = make_setlist(db_session, group)
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Marsch"))
    token = idp.token(sub=editor.oidc_subject, email=editor.email)

    response = client.get(
        f"/api/v1/g/beispiel/setlists/{setlist.id}/gema.csv", headers=bearer(token)
    )

    assert response.status_code == 200
    assert parse(response.content)[1][0] == "Marsch"
    assert client.get(f"/api/v1/g/beispiel/setlists/{setlist.id}/gema.csv").status_code == 401
