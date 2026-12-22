# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the order and the register section of the instrument list (#904)."""

import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.models import Instrument, InstrumentSection, InstrumentSynonym, Role

MIGRATION = Path(__file__).parent.parent / "alembic" / "versions" / "0119_instrument_section.py"


def names(db: Session) -> list[str]:
    """Lists the instrument names in list order.

    :param db: Database session of the test.
    :return: Names ordered by ``sort_order``.
    """
    db.expire_all()
    return list(db.scalars(select(Instrument.name).order_by(Instrument.sort_order)))


def by_name(db: Session, name: str) -> Instrument:
    """Loads an instrument of the base list.

    :param db: Database session of the test.
    :param name: Instrument name.
    :return: The instrument.
    """
    return db.scalars(select(Instrument).where(Instrument.name == name)).one()


def as_app_admin(client: TestClient, settings: Settings, db: Session) -> None:
    """Logs in an app admin.

    :param client: Test client.
    :param settings: Settings of the test app.
    :param db: Database session of the test.
    """
    log_in(client, make_user(db, is_admin=True), settings)


def test_move_buttons_post_without_javascript(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The arrow buttons are plain forms: one POST swaps two neighbours and renumbers by tens."""
    as_app_admin(client, settings, db_session)
    before = names(db_session)
    first, second = before[1], before[2]

    page = client.get("/admin/instruments").text
    client.post(
        f"/admin/instruments/{by_name(db_session, second).id}/move", data={"direction": "up"}
    )

    after = names(db_session)
    assert 'action="/admin/instruments/' in page and 'name="direction" value="up"' in page
    assert after[1:3] == [second, first]
    orders = list(db_session.scalars(select(Instrument.sort_order).order_by(Instrument.sort_order)))
    assert orders == [position * 10 for position in range(1, len(orders) + 1)]


def test_the_first_cannot_move_up_nor_the_last_down(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Moving past the ends keeps the order."""
    as_app_admin(client, settings, db_session)
    before = names(db_session)

    client.post(
        f"/admin/instruments/{by_name(db_session, before[0]).id}/move", data={"direction": "up"}
    )
    client.post(
        f"/admin/instruments/{by_name(db_session, before[-1]).id}/move", data={"direction": "down"}
    )

    assert names(db_session) == before


def test_drag_and_drop_saves_the_whole_order_in_steps_of_ten(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The order form sends all ids; the list follows and is renumbered."""
    as_app_admin(client, settings, db_session)
    instruments = list(db_session.scalars(select(Instrument).order_by(Instrument.sort_order)))
    wanted = [i.id for i in reversed(instruments)]

    response = client.post(
        "/admin/instruments/order", data={"ids": [str(i) for i in wanted]}, follow_redirects=False
    )

    assert response.status_code == 303
    assert names(db_session) == [i.name for i in reversed(instruments)]
    orders = list(db_session.scalars(select(Instrument.sort_order).order_by(Instrument.sort_order)))
    assert orders == [position * 10 for position in range(1, len(orders) + 1)]


def test_an_unknown_id_in_the_order_is_refused(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """An id that is no instrument changes nothing."""
    as_app_admin(client, settings, db_session)
    before = names(db_session)

    response = client.post(
        "/admin/instruments/order", data={"ids": ["6b0e7e3e-0000-4000-8000-000000000001"]}
    )

    assert response.status_code == 400
    assert names(db_session) == before


def test_a_new_instrument_lands_after_the_chosen_one(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """ "Einfügen nach …" puts the instrument right behind the chosen one."""
    as_app_admin(client, settings, db_session)
    horn = by_name(db_session, "Horn")
    before = names(db_session)

    client.post(
        "/admin/instruments",
        data={"name": "Wagnertuba", "section": "blech", "after": str(horn.id)},
    )

    after = names(db_session)
    assert after[after.index("Horn") + 1] == "Wagnertuba"
    assert [n for n in after if n != "Wagnertuba"] == before
    assert by_name(db_session, "Wagnertuba").section is InstrumentSection.BLECH


def test_a_new_instrument_defaults_to_the_end_of_its_section(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Without a choice it follows the last instrument of its section."""
    as_app_admin(client, settings, db_session)
    last_brass = max(
        (i for i in db_session.scalars(select(Instrument)) if i.section is InstrumentSection.BLECH),
        key=lambda i: i.sort_order,
    )

    client.post("/admin/instruments", data={"name": "Basstrompete", "section": "blech"})
    client.post("/admin/instruments", data={"name": "Cajón"})
    client.post("/admin/instruments", data={"name": "Ganz vorn", "after": "start"})

    after = names(db_session)
    assert after[after.index(last_brass.name) + 1] == "Basstrompete"
    assert after[after.index("E-Bass") + 1] == "Cajón"
    assert after[0] == "Ganz vorn"
    assert by_name(db_session, "Cajón").section is InstrumentSection.SONSTIGES


def test_the_section_is_edited_in_the_dialog(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The edit dialog posts the section; the page names it for each instrument."""
    as_app_admin(client, settings, db_session)
    instrument = by_name(db_session, "E-Bass")

    client.post(f"/admin/instruments/{instrument.id}/edit", data={"section": "blech"})
    invalid = client.post(f"/admin/instruments/{instrument.id}/edit", data={"section": "wind"})
    page = client.get("/admin/instruments").text

    db_session.refresh(instrument)
    assert instrument.section is InstrumentSection.BLECH
    assert invalid.status_code == 422
    assert f'id="edit-{instrument.id}"' in page


def test_editors_reorder_in_a_single_account_group_but_not_with_several_accounts(
    client: TestClient, settings: Settings, db_session: Session, monkeypatch
) -> None:
    """Group admins order like they add; with several accounts only the app admin does."""
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session)
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)
    horn = by_name(db_session, "Horn")
    base = "/g/beispiel/admin/instruments"
    before = names(db_session)

    allowed = client.post(f"{base}/{horn.id}/move", data={"direction": "up"})
    page = client.get(base).text
    monkeypatch.setattr("tutti.admin.group_routes.accounts_visible", lambda db: True)
    monkeypatch.setattr("tutti.admin.instruments.accounts_visible", lambda db: True)
    denied = client.post(f"{base}/{horn.id}/move", data={"direction": "up"})
    denied_edit = client.post(f"{base}/{horn.id}/edit", data={"section": "holz"})
    denied_order = client.post(f"{base}/order", data={"ids": [str(horn.id)]})
    denied_empty = client.post(f"{base}/order")
    denied_add = client.post(base, data={"name": "Sousaphon", "after": str(horn.id)})

    assert allowed.status_code == 200
    assert "data-instrument-list" in page
    assert (denied.status_code, denied_edit.status_code) == (403, 403)
    # A refusal wins over a missing field, so the answer is 403 and not 422
    codes = (denied_order.status_code, denied_empty.status_code, denied_add.status_code)
    assert codes == (403, 403, 403)
    assert names(db_session) != before
    assert by_name(db_session, "Horn").section is InstrumentSection.BLECH


def test_a_plain_member_cannot_reorder(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A member without ``noten.schreiben`` neither moves an instrument nor saves an order."""
    group = make_group(db_session, "beispiel")
    member = make_user(db_session)
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)
    horn = by_name(db_session, "Horn")
    base = "/g/beispiel/admin/instruments"
    before = names(db_session)

    moved = client.post(f"{base}/{horn.id}/move", data={"direction": "up"})
    ordered = client.post(f"{base}/order", data={"ids": [str(horn.id)]})

    assert (moved.status_code, ordered.status_code) == (403, 403)
    assert names(db_session) == before


def test_moving_redirects_to_the_row_of_the_instrument(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The redirect carries the fragment of the moved row, so the focus can come back to it."""
    as_app_admin(client, settings, db_session)
    horn = by_name(db_session, "Horn")

    response = client.post(
        f"/admin/instruments/{horn.id}/move", data={"direction": "up"}, follow_redirects=False
    )
    page = client.get("/admin/instruments").text

    assert response.headers["location"] == f"/admin/instruments#instrument-{horn.id}"
    assert f'id="instrument-{horn.id}"' in page and 'data-move="up"' in page


def test_the_migration_maps_the_base_instruments_to_their_section(db_session: Session) -> None:
    """Existing instruments are filled by name: score, woodwinds, brass, percussion, the rest."""
    spec = importlib.util.spec_from_file_location("migration_0119", MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    assert migration.section_for("Partitur/Direktion", True) == "partitur"
    assert migration.section_for("Bassklarinette", False) == "holz"
    assert migration.section_for("Bassposaune", False) == "blech"
    # Woodwinds that end in "horn" must not fall into the brass fragment "horn"
    assert migration.section_for("Englischhorn", False) == "holz"
    assert migration.section_for("Bassetthorn", False) == "holz"
    assert migration.section_for("Horn in F", False) == "blech"
    assert migration.section_for("E-Bass", False) == "sonstiges"
    assert migration.section_for("Sousaphon", False) == "sonstiges"
    expected = {
        "Partitur/Direktion": InstrumentSection.PARTITUR,
        "Flöte": InstrumentSection.HOLZ,
        "Altsaxophon": InstrumentSection.HOLZ,
        "Horn": InstrumentSection.BLECH,
        "Tuba": InstrumentSection.BLECH,
        "Pauken": InstrumentSection.SCHLAGWERK,
        "Schlagwerk": InstrumentSection.SCHLAGWERK,
    }
    for name, section in expected.items():
        assert by_name(db_session, name).section is section


def test_a_row_is_one_line_and_the_forms_live_in_the_edit_dialog(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A row has no form for synonyms or renaming, the dialog of the instrument has them (#904)."""
    as_app_admin(client, settings, db_session)
    horn = by_name(db_session, "Horn")

    page = client.get("/admin/instruments").text
    row = page.split(f'id="instrument-{horn.id}"')[1].split("</li>")[0]
    dialog = page.split(f'id="edit-{horn.id}"')[1].split('<div class="modal fade"')[0]

    assert "/rename" not in row and "/synonyms" not in row and 'name="synonym"' not in row
    assert f"/admin/instruments/{horn.id}/rename" in dialog
    assert f"/admin/instruments/{horn.id}/synonyms" in dialog
    assert f"/admin/instruments/{horn.id}/edit" in dialog


def test_forms_of_the_dialog_redirect_to_the_row(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Rename, register, synonym add and remove lead back to ``#instrument-<id>``."""
    as_app_admin(client, settings, db_session)
    horn = by_name(db_session, "Horn")
    anchor = f"/admin/instruments#instrument-{horn.id}"

    renamed = client.post(
        f"/admin/instruments/{horn.id}/rename", data={"name": "Ventilhorn"}, follow_redirects=False
    )
    edited = client.post(
        f"/admin/instruments/{horn.id}/edit", data={"section": "blech"}, follow_redirects=False
    )
    added = client.post(
        f"/admin/instruments/{horn.id}/synonyms",
        data={"synonym": "Jagdhorn"},
        follow_redirects=False,
    )
    synonym = db_session.scalar(
        select(InstrumentSynonym).where(InstrumentSynonym.synonym == "Jagdhorn")
    )
    removed = client.post(
        f"/admin/instruments/{horn.id}/synonyms/{synonym.id}/delete", follow_redirects=False
    )

    assert [r.status_code for r in (renamed, edited, added, removed)] == [303] * 4
    assert [r.headers["location"] for r in (renamed, edited, added, removed)] == [anchor] * 4


def test_an_editor_without_list_rights_still_gets_the_synonym_form(
    client: TestClient, settings: Settings, db_session: Session, monkeypatch
) -> None:
    """With several accounts the dialog has the synonym form, but no register or name form."""
    group = make_group(db_session, "beispiel")
    editor = make_user(db_session)
    add_member(db_session, group, editor, Role.EDITOR)
    log_in(client, editor, settings)
    monkeypatch.setattr("tutti.admin.group_routes.accounts_visible", lambda db: True)
    monkeypatch.setattr("tutti.admin.instruments.accounts_visible", lambda db: True)
    horn = by_name(db_session, "Horn")

    page = client.get("/g/beispiel/admin/instruments").text
    dialog = page.split(f'id="edit-{horn.id}"')[1].split('<div class="modal fade"')[0]

    assert f"/g/beispiel/admin/instruments/{horn.id}/synonyms" in dialog
    assert "/edit" not in dialog and "/rename" not in dialog


def test_renaming_to_an_existing_name_is_a_400_page_not_a_500(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The refusal renders the error page; the session must survive the failed change (#904)."""
    as_app_admin(client, settings, db_session)
    bassoon, oboe = by_name(db_session, "Fagott"), by_name(db_session, "Oboe")

    response = client.post(f"/admin/instruments/{bassoon.id}/rename", data={"name": "Oboe"})

    assert response.status_code == 400
    assert "gibt es schon" in response.text
    assert by_name(db_session, "Fagott").id == bassoon.id
    assert by_name(db_session, "Oboe").id == oboe.id


def test_a_duplicate_synonym_is_a_400_page_not_a_500(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Adding the same synonym twice renders the error page instead of failing with a 500."""
    as_app_admin(client, settings, db_session)
    horn = by_name(db_session, "Horn")
    url = f"/admin/instruments/{horn.id}/synonyms"
    first = client.post(url, data={"synonym": "Waldhorn-Test"}, follow_redirects=False)

    second = client.post(url, data={"synonym": "Waldhorn-Test"}, follow_redirects=False)

    assert first.status_code == 303
    assert second.status_code == 400
