# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the start pages of the modules Noten and Inventar and their current figures.

Covers the live counts of ``overview_figures`` per module (own group only, retired and shared
items), the filter by permission in ``tutti.stats.overview`` and the pages ``/g/{slug}/music`` and
``/g/{slug}/inventory`` (figures, tiles, empty state, 403 and 404). Groups are invented.
"""

import re
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    make_group,
    make_inventory_item,
    make_score_set,
    make_setlist,
    make_user,
)
from tests.helpers import count_queries, log_in
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    Group,
    GroupRole,
    Instrument,
    ItemCondition,
    Loan,
    RecipientKind,
    Role,
    RolePermission,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetStatus,
    User,
)
from tutti.modules.inventar import stats as inventar_stats
from tutti.modules.inventar.service import create_category, retire_item
from tutti.modules.inventar.sharing import ShareLevel, set_grant, visible_items
from tutti.modules.noten import stats as noten_stats
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.permissions import GROUP_ADMIN

MUSIC = "/g/beispiel/music"
INVENTORY = "/g/beispiel/inventory"
# Labels of the figures that need the right to lend or write
RESTRICTED_LABELS = ("ausgeliehen", "überfällig", "ohne Kaufdaten", "Ausgaben")


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with the modules Noten and Inventar switched on.

    :param db_session: Database session of the test.
    :return: The group.
    """
    created = make_group(db_session, "beispiel", "Stadtkapelle Beispielstadt")
    created.enabled_modules = [*created.enabled_modules, "inventar"]
    db_session.commit()
    return created


def member_with(
    db: Session,
    group: Group,
    role: Role,
    *,
    extra_roles: tuple[str, ...] | None = None,
    name: str = "Max",
) -> User:
    """Creates a user with a level and further standard roles in the group.

    :param db: Database session of the test.
    :param group: Group to join.
    :param role: Level in the group.
    :param extra_roles: Keys of further standard roles.
    :param name: Display name.
    :return: The user.
    """
    user = make_user(db, name)
    add_member(db, group, user, role, extra_roles=extra_roles)
    return user


def member_with_permissions(
    db: Session, group: Group, permissions: list[str], name: str = "Gast"
) -> User:
    """Creates a member whose only role holds exactly the given permissions.

    :param db: Database session of the test.
    :param group: Group to join.
    :param permissions: Permission keys of the role, may be empty.
    :param name: Display name.
    :return: The user.
    """
    role = GroupRole(group_id=group.id, name=f"Rolle {name}")
    role.permissions = [RolePermission(permission=key) for key in permissions]
    db.add(role)
    user = make_user(db, name)
    membership = add_member(db, group, user, Role.MEMBER)
    membership.roles = [role]
    db.commit()
    return user


def add_part(db: Session, score_set: ScoreSet, number: int) -> ScoreFile:
    """Adds a part file record to a score set.

    :param db: Database session, committed at the end.
    :param score_set: Score set that owns the part.
    :param number: Part number, also makes the stored name unique.
    :return: The file record.
    """
    part = ScoreFile(
        score_set_id=score_set.id,
        role=ScoreFileRole.PART,
        instrument_id=db.scalars(select(Instrument).where(Instrument.name == "Posaune")).one().id,
        part=str(number),
        stored_name=f"stimme-{number}.pdf",
        sha256=f"{number:064d}",
        size_bytes=1,
        page_count=1,
    )
    db.add(part)
    db.commit()
    return part


def values_of(figures: list) -> dict[str, int]:
    """Maps the figures by key to their values.

    :param figures: List of ``OverviewFigure``.
    :return: Value by key.
    """
    return {figure.key: figure.value for figure in figures}


def figure_html(label: str, value: int | str) -> str:
    """Builds the markup of one figure tile as the template renders it.

    :param label: Label under the value.
    :param value: Shown value.
    :return: The two spans in a row.
    """
    return (
        f'<span class="nw-figure-value">{value}</span><span class="nw-figure-label">{label}</span>'
    )


# --- Noten: overview_figures ---------------------------------------------------------------


def test_noten_figures_count_sets_by_status_parts_and_setlists_of_the_group(
    db_session: Session, group: Group
) -> None:
    """Score sets are counted per status, parts and setlists of the own group are added up."""
    complete = make_score_set(db_session, group, "Marsch", status=ScoreSetStatus.COMPLETE)
    make_score_set(db_session, group, "Walzer", status=ScoreSetStatus.COMPLETE)
    make_score_set(db_session, group, "Polka", status=ScoreSetStatus.INCOMPLETE)
    make_score_set(db_session, group, "Choral", status=ScoreSetStatus.MISSING)
    add_part(db_session, complete, 1)
    add_part(db_session, complete, 2)
    make_setlist(db_session, group, "Frühjahrskonzert")

    values = values_of(noten_stats.overview_figures(db_session, group))

    assert values["noten.sets"] == 4
    assert values["noten.sets_complete"] == 2
    assert values["noten.sets_incomplete"] == 1
    assert values["noten.sets_missing"] == 1
    assert values["noten.parts"] == 2
    assert values["noten.setlists"] == 1


def test_noten_figures_ignore_the_data_of_another_group(db_session: Session, group: Group) -> None:
    """Score sets, parts and setlists of another group never count."""
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = make_score_set(db_session, other, "Fremder Marsch", status=ScoreSetStatus.COMPLETE)
    add_part(db_session, foreign, 1)
    make_setlist(db_session, other, "Fremdes Konzert")
    make_score_set(db_session, group, "Eigene Polka", status=ScoreSetStatus.INCOMPLETE)

    values = values_of(noten_stats.overview_figures(db_session, group))

    assert values["noten.sets"] == 1
    assert values["noten.sets_complete"] == 0
    assert values["noten.sets_incomplete"] == 1
    assert values["noten.parts"] == 0
    assert values["noten.setlists"] == 0


def test_noten_parts_count_only_files_with_the_role_part(db_session: Session, group: Group) -> None:
    """A full score next to a part is no part: ``noten.parts`` counts only ``PART`` files."""
    score_set = make_score_set(db_session, group, "Marsch")
    add_part(db_session, score_set, 1)
    full_score = add_part(db_session, score_set, 2)
    full_score.role = ScoreFileRole.SCORE
    db_session.commit()

    values = values_of(noten_stats.overview_figures(db_session, group))

    assert values["noten.parts"] == 1


def test_noten_loan_figures_count_an_open_overdue_loan_and_link_to_the_list(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """An open loan past its due date is one open and one overdue loan, both tiles link on."""
    score_set = make_score_set(db_session, group, "Marsch")
    db_session.add(
        Loan(
            id=uuid.uuid4(),
            group_id=group.id,
            kind=SCORE_SET_KIND,
            object_id=score_set.id,
            recipient_kind=RecipientKind.TEXT,
            recipient_name="Frieda Muster",
            issued_on=today() - timedelta(days=20),
            due_on=today() - timedelta(days=5),
        )
    )
    db_session.commit()

    values = values_of(noten_stats.overview_figures(db_session, group))
    log_in(client, member_with(db_session, group, Role.EDITOR), settings)
    html = client.get(MUSIC).text

    assert values["noten.loans_open"] == 1
    assert values["noten.loans_overdue"] == 1
    assert 'href="/g/beispiel/loans?module=noten"' in html
    assert 'href="/g/beispiel/loans?module=noten&amp;overdue=true"' in html


def test_noten_spending_of_the_current_year_is_shown_rounded_to_whole_euros(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A score set bought this year for 1234.40 shows as "1.234 €" under "Ausgaben <Jahr>"."""
    score_set = make_score_set(db_session, group, "Marsch")
    score_set.purchase_date = today()
    score_set.purchase_cost = Decimal("1234.40")
    db_session.commit()
    log_in(client, member_with(db_session, group, Role.EDITOR), settings)

    html = client.get(MUSIC).text

    assert figure_html(f"Ausgaben {today().year}", "1.234 €") in html


def test_lending_role_sees_loan_figures_but_not_purchase_figures(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With ``noten.ausleihen`` only the loan figures show, the purchase figures stay hidden."""
    make_score_set(db_session, group, "Marsch")
    user = member_with_permissions(db_session, group, ["noten.lesen", "noten.ausleihen"])
    log_in(client, user, settings)

    html = client.get(MUSIC).text

    assert "ausgeliehen" in html
    assert "überfällig" in html
    assert "Ausgaben" not in html
    assert "ohne Kaufdaten" not in html


def test_writing_role_sees_purchase_figures_but_not_loan_figures(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """With ``noten.schreiben`` only the purchase figures show, the loan figures stay hidden."""
    make_score_set(db_session, group, "Marsch")
    user = member_with_permissions(db_session, group, ["noten.lesen", "noten.schreiben"])
    log_in(client, user, settings)

    html = client.get(MUSIC).text

    assert "Ausgaben" in html
    assert "ohne Kaufdaten" in html
    assert "ausgeliehen" not in html
    assert "überfällig" not in html


# --- Noten: page ---------------------------------------------------------------------------


def test_member_sees_stock_figures_but_not_loans_or_money(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A plain member sees the stock figures, the figures about loans and money stay hidden."""
    make_score_set(db_session, group, "Marsch")
    make_setlist(db_session, group, "Frühjahrskonzert")
    log_in(client, member_with(db_session, group, Role.MEMBER), settings)

    response = client.get(MUSIC)

    assert response.status_code == 200
    assert figure_html("Notensätze", 1) in response.text
    assert figure_html("Setlists", 1) in response.text
    for label in RESTRICTED_LABELS:
        assert label not in response.text, label


def test_notenwart_sees_loan_and_money_figures_and_the_extra_tiles(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The Notenwart sees loans, spending and missing purchase data plus label and import tiles."""
    make_score_set(db_session, group, "Marsch")
    log_in(client, member_with(db_session, group, Role.EDITOR, extra_roles=()), settings)

    response = client.get(MUSIC)

    assert response.status_code == 200
    for label in RESTRICTED_LABELS:
        assert label in response.text, label
    assert figure_html("ohne Kaufdaten", 1) in response.text
    assert "Etiketten drucken" in response.text
    assert "Bestandsimport" in response.text


def test_member_does_not_get_the_label_and_import_tiles(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The tiles for labels and the stock import are only for those who may write."""
    log_in(client, member_with(db_session, group, Role.MEMBER), settings)

    response = client.get(MUSIC)

    assert response.status_code == 200
    assert "Etiketten drucken" not in response.text
    assert "Bestandsimport" not in response.text


def test_music_page_shows_the_empty_state_only_without_score_sets(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """ "Noch keine Notensätze." appears while the group has none and disappears with the first."""
    log_in(client, member_with(db_session, group, Role.MEMBER), settings)
    assert "Noch keine Notensätze." in client.get(MUSIC).text

    make_score_set(db_session, group, "Marsch")

    assert "Noch keine Notensätze." not in client.get(MUSIC).text


def test_music_page_of_a_non_member_is_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Someone outside the group learns nothing about the page."""
    log_in(client, make_user(db_session, "Fremd"), settings)

    assert client.get(MUSIC).status_code == 404


def test_music_page_without_read_permission_is_403(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member whose role holds no permission is refused with 403."""
    log_in(client, member_with_permissions(db_session, group, []), settings)

    assert client.get(MUSIC).status_code == 403


def test_music_page_is_404_while_the_module_is_off(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A switched-off module hides its start page, even from the Notenwart."""
    group.enabled_modules = []
    db_session.commit()
    log_in(client, member_with(db_session, group, Role.EDITOR), settings)

    assert client.get(MUSIC).status_code == 404


# --- Inventar: overview_figures and area_counts --------------------------------------------


def test_inventar_counts_items_per_area_and_keeps_retired_ones_out(
    db_session: Session, group: Group
) -> None:
    """Retired items leave "Gegenstände" and the area counts but show up as "ausgesondert"."""
    make_inventory_item(db_session, group, "Tuba", area="instrument")
    old = make_inventory_item(db_session, group, "Alte Flöte", area="instrument")
    make_inventory_item(db_session, group, "Jacke", area="clothing")
    retire_item(db_session, old, date(2026, 11, 1), "verkauft")
    db_session.commit()

    counts = inventar_stats.area_counts(visible_items(db_session, group, include_retired=True))
    values = values_of(inventar_stats.overview_figures(db_session, group))

    assert counts["instrument"] == 1
    assert counts["clothing"] == 1
    assert counts["technology"] == 0
    assert values["inventar.items"] == 2
    assert values["inventar.retired"] == 1
    assert values["inventar.shared"] == 0


def test_inventar_shared_item_counts_as_stock_but_not_for_the_team_figures(
    db_session: Session, group: Group
) -> None:
    """An item shared by a group of the same account is stock here, but its books stay there."""
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    other.enabled_modules = [*other.enabled_modules, "inventar"]
    db_session.commit()
    make_inventory_item(db_session, group, "Tuba")
    make_inventory_item(db_session, other, "Pauke")
    retired = make_inventory_item(db_session, other, "Alte Trommel")
    retire_item(db_session, retired, date(2026, 11, 1), None)
    set_grant(db_session, other, group.id, ShareLevel.READ)
    db_session.commit()

    counts = inventar_stats.area_counts(visible_items(db_session, group, include_retired=True))
    values = values_of(inventar_stats.overview_figures(db_session, group))

    assert counts["instrument"] == 2
    assert values["inventar.items"] == 2
    assert values["inventar.shared"] == 1
    assert values["inventar.retired"] == 0
    assert values["inventar.without_purchase"] == 1


def test_inventar_without_grant_the_other_group_counts_nothing(
    db_session: Session, group: Group
) -> None:
    """Without a grant the items of another group are not in any figure."""
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    other.enabled_modules = [*other.enabled_modules, "inventar"]
    db_session.commit()
    make_inventory_item(db_session, other, "Pauke")

    values = values_of(inventar_stats.overview_figures(db_session, group))

    assert values["inventar.items"] == 0
    assert values["inventar.shared"] == 0


def test_inventar_attention_counts_items_in_repair_or_defective(
    db_session: Session, group: Group
) -> None:
    """Items that need repair and defective ones count, a good one does not."""
    make_inventory_item(db_session, group, "Tuba").condition = ItemCondition.NEEDS_REPAIR
    make_inventory_item(db_session, group, "Horn").condition = ItemCondition.DEFECTIVE
    make_inventory_item(db_session, group, "Pauke").condition = ItemCondition.GOOD
    db_session.commit()

    values = values_of(inventar_stats.overview_figures(db_session, group))

    assert values["inventar.attention"] == 2


def test_inventar_spending_of_the_current_year_is_shown_on_the_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """An item bought this year for 2500 gives 2500 as figure and "2.500 €" on the page."""
    item = make_inventory_item(db_session, group, "Tuba")
    item.purchase_date = today()
    item.purchase_cost = Decimal("2500")
    db_session.commit()
    log_in(client, member_with(db_session, group, Role.EDITOR), settings)

    values = values_of(inventar_stats.overview_figures(db_session, group))
    html = client.get(INVENTORY).text

    assert values["inventar.purchase_cost_year"] == 2500
    assert figure_html(f"Ausgaben {today().year}", "2.500 €") in html


# --- Inventar: page ------------------------------------------------------------------------


def test_reader_sees_stock_figures_but_no_team_figures(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A role with only ``inventar.lesen`` sees the stock, not retired items or purchase data."""
    make_inventory_item(db_session, group, "Tuba")
    log_in(client, member_with_permissions(db_session, group, ["inventar.lesen"]), settings)

    response = client.get(INVENTORY)

    assert response.status_code == 200
    assert figure_html("Gegenstände", 1) in response.text
    assert "ausgesondert" not in response.text
    assert "ohne Kaufdaten" not in response.text


def test_keeper_sees_the_team_figures(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The Inventarwart also sees retired items and items without purchase data."""
    make_inventory_item(db_session, group, "Tuba")
    old = make_inventory_item(db_session, group, "Alte Flöte")
    retire_item(db_session, old, date(2026, 11, 1), None)
    db_session.commit()
    log_in(client, member_with(db_session, group, Role.EDITOR), settings)

    response = client.get(INVENTORY)

    assert response.status_code == 200
    assert figure_html("ausgesondert", 1) in response.text
    assert figure_html("ohne Kaufdaten", 1) in response.text


def test_area_tile_badge_shows_the_item_count(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The badge on the tile of an area holds the number of items in use of that area."""
    make_inventory_item(db_session, group, "Tuba", area="instrument")
    make_inventory_item(db_session, group, "Horn", area="instrument")
    make_inventory_item(db_session, group, "Jacke", area="clothing")
    log_in(client, member_with(db_session, group, Role.EDITOR), settings)

    html = client.get(INVENTORY).text

    def badge(path: str) -> str:
        found = re.search(
            rf'nw-tile-lead" href="/g/beispiel/inventory/{path}"[^\n]*?nw-badge">(\d+)<',
            html,
        )
        assert found is not None, path
        return found.group(1)

    assert badge("instruments") == "2"
    assert badge("clothing") == "1"
    assert badge("technology") == "0"


def test_inventory_page_shows_the_empty_state_only_without_items(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """ "Noch keine Gegenstände." appears while the group has no items and goes with the first."""
    log_in(client, member_with(db_session, group, Role.EDITOR), settings)
    assert "Noch keine Gegenstände." in client.get(INVENTORY).text

    make_inventory_item(db_session, group, "Tuba")

    assert "Noch keine Gegenstände." not in client.get(INVENTORY).text


def test_inventory_page_of_a_non_member_is_404(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Someone outside the group learns nothing about the page."""
    log_in(client, make_user(db_session, "Fremd"), settings)

    assert client.get(INVENTORY).status_code == 404


def test_inventory_page_without_read_permission_is_403(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member without ``inventar.lesen`` is refused with 403, a plain member too."""
    log_in(client, member_with(db_session, group, Role.MEMBER), settings)

    assert client.get(INVENTORY).status_code == 403


def test_board_sees_every_figure_of_the_music_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Whoever runs the group sees loans and money too, without the right to lend or write."""
    make_score_set(db_session, group, "Marsch")
    user = member_with_permissions(db_session, group, ["noten.lesen", GROUP_ADMIN], "Vorstand")
    log_in(client, user, settings)

    response = client.get(MUSIC)

    assert response.status_code == 200
    for label in RESTRICTED_LABELS:
        assert label in response.text, label


def test_board_sees_every_figure_of_the_inventory_page(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """Whoever runs the group sees condition, retired items and money without writing rights."""
    make_inventory_item(db_session, group, "Tuba")
    user = member_with_permissions(db_session, group, ["inventar.lesen", GROUP_ADMIN], "Vorstand")
    log_in(client, user, settings)

    response = client.get(INVENTORY)

    assert response.status_code == 200
    for label in ("reparaturbedürftig oder defekt", "ausgesondert", "Ausgaben", "ohne Kaufdaten"):
        assert label in response.text, label


# --- Inventar: only count what the member sees (#376) ---------------------------------------


def test_figures_without_any_permission_are_the_stock_and_send_no_query(
    db_session: Session, group: Group
) -> None:
    """``may`` denying everything keeps ``items`` and ``shared`` and asks the database nothing."""
    make_inventory_item(db_session, group, "Tuba")
    everything = visible_items(db_session, group, include_retired=True)

    with count_queries(db_session.get_bind()) as statements:
        figures = inventar_stats.overview_figures(
            db_session, group, items=everything, may=lambda _permission: False
        )

    assert values_of(figures) == {"inventar.items": 1, "inventar.shared": 0}
    assert statements == []


def test_figures_with_only_the_issue_permission_have_loans_but_no_team_figures(
    db_session: Session, group: Group
) -> None:
    """With ``inventar.ausgeben`` alone the loan figures are counted, those of ``schreiben`` not."""
    make_inventory_item(db_session, group, "Tuba")
    everything = visible_items(db_session, group, include_retired=True)

    figures = inventar_stats.overview_figures(
        db_session,
        group,
        items=everything,
        may=lambda permission: permission == "inventar.ausgeben",
    )

    assert set(values_of(figures)) == {
        "inventar.items",
        "inventar.shared",
        "inventar.loans_open",
        "inventar.loans_overdue",
        "inventar.sizes_free",
    }


def add_items_in_categories(db: Session, group: Group, first: int, count: int) -> None:
    """Adds items that each sit in a category of their own with an inspection interval.

    :param db: Database session, committed at the end.
    :param group: The group.
    :param first: Number of the first item, keeps names unique across calls.
    :param count: How many items to add.
    """
    for number in range(first, first + count):
        category = create_category(db, group, "instrument", f"Kategorie {number}", None, 12)
        item = make_inventory_item(db, group, f"Horn {number}")
        item.category_id = category.id
    db.commit()


def test_inventory_page_sends_as_many_queries_for_eight_items_as_for_two(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """The page of the Inventarwart does not send more queries when items and categories grow."""
    keeper = member_with(db_session, group, Role.MEMBER, extra_roles=("inventar",))
    log_in(client, keeper, settings)
    add_items_in_categories(db_session, group, 0, 2)
    client.get(INVENTORY)
    counts = []
    for more in (0, 6):
        add_items_in_categories(db_session, group, 2, more)
        db_session.expire_all()
        with count_queries(db_session.get_bind()) as statements:
            response = client.get(INVENTORY)
        assert response.status_code == 200
        counts.append(len(statements))

    assert counts[0] == counts[1]
    assert figure_html("ausgegeben", 0) in response.text
    assert figure_html("Prüfung überfällig", 0) in response.text


def test_inventory_page_of_a_reader_sends_fewer_queries_and_hides_loan_and_check_figures(
    client: TestClient, settings: Settings, db_session: Session, group: Group
) -> None:
    """A member with only ``inventar.lesen`` costs fewer queries and sees neither figure."""
    add_items_in_categories(db_session, group, 0, 8)
    keeper = member_with(db_session, group, Role.MEMBER, extra_roles=("inventar",))
    reader = member_with_permissions(db_session, group, ["inventar.lesen"])
    counts = {}
    for name, user in (("keeper", keeper), ("reader", reader)):
        log_in(client, user, settings)
        client.get(INVENTORY)
        db_session.expire_all()
        with count_queries(db_session.get_bind()) as statements:
            response = client.get(INVENTORY)
        assert response.status_code == 200
        counts[name] = (len(statements), response.text)

    assert counts["reader"][0] < counts["keeper"][0]
    assert figure_html("ausgegeben", 0) in counts["keeper"][1]
    assert figure_html("ausgegeben", 0) not in counts["reader"][1]
    assert "Prüfung überfällig" not in counts["reader"][1]
    assert figure_html("Gegenstände", 8) in counts["reader"][1]
