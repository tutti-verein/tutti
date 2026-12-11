# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the load-test seed in the size ``SMALL``, seeded once for the module (#564).

Every test runs in a savepoint inside the transaction of the module, see ``tests/conftest.py``.
Tests with another size or an empty database stay in ``tests/test_loadtest.py``.
"""

from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, func, select
from sqlalchemy.orm import Session

from tests.conftest import build_settings, module_data_session, settings_with_copied_files
from tests.test_loadtest import SMALL
from tutti.auth.oidc import apply_claims
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.loadtest.identities import group_slug, identity
from tutti.loadtest.seed import (
    CHECK_KINDS,
    FORSCORE_BACKUP_LIBRARY,
    FORSCORE_BACKUP_UNKNOWN,
    OUTSIDE_RECIPIENTS,
    PUBLISHER_PAGE_EVERY,
    RECORDING_EVERY,
    STOCK_LOANS,
    STOCK_NAME,
    STOCK_UNITS,
    forscore_backup_sample,
    seed,
)
from tutti.models import (
    Group,
    InventoryItem,
    Loan,
    MemberInstrument,
    Membership,
    Piece,
    PlanningAttachment,
    QuotaMetric,
    Role,
    ScoreFile,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistSortMode,
    User,
)
from tutti.modules.inventar.service import ITEM_LOAN_KIND, categories
from tutti.modules.inventar.types import CUT_OPTIONS
from tutti.modules.noten.forscore_sync.service import Selection, analyze
from tutti.modules.noten.forscore_sync.source import read_source
from tutti.musical_keys import KEY_CHOICES, MusicalKey, check_tempo, clean_time_signature
from tutti.quotas.usage import current
from tutti.storage import score_file_key
from tutti.web_links import clean_url

# Every test starts with the seed of the module, see the docstring of the module
pytestmark = [pytest.mark.module_data, pytest.mark.usefixtures("seeded")]


@pytest.fixture(scope="module")
def module_seed(
    module_db_connection: Connection, database_url: str, tmp_path_factory: pytest.TempPathFactory
) -> tuple[dict, Path]:
    """Seeds the size ``SMALL`` once for the module, in its transaction (#564).

    :param module_db_connection: Connection of the module, its transaction holds the seed.
    :param database_url: URL of the test database.
    :param tmp_path_factory: Factory for the data directory of the seeded files.
    :return: What the seed writes to data.json, and the directory of its files.
    """
    data_dir = tmp_path_factory.mktemp("loadtest-seed")
    with module_data_session(module_db_connection) as session:
        data = seed(session, build_settings(database_url, data_dir), SMALL)
    return data, data_dir


@pytest.fixture
def settings(module_seed: tuple[dict, Path], database_url: str, tmp_path: Path) -> Settings:
    """Settings of the test, with a copy of the seeded files.

    :param module_seed: The seed of the module.
    :param database_url: URL of the test database.
    :param tmp_path: Temporary directory of the test.
    :return: Settings whose data directory holds the seeded files.
    """
    return settings_with_copied_files(database_url, module_seed[1], tmp_path)


@pytest.fixture
def seeded(module_seed: tuple[dict, Path], db_session: Session) -> dict:
    """Gives a test the seed of the module, in the savepoint of the test.

    :param module_seed: The seed of the module.
    :param db_session: Database session of the test, opened in its savepoint.
    :return: What the seed writes to data.json; tests copy it before changing it.
    """
    return module_seed[0]


def test_seed_fills_a_small_database(db_session: Session, settings: Settings, seeded: dict) -> None:
    """Groups, accounts, members, score sets, files on disk and setlists are all there."""
    data = deepcopy(seeded)

    groups = db_session.scalars(select(Group).order_by(Group.slug)).all()
    assert [group.slug for group in groups] == ["lastgruppe-000", "lastgruppe-001"]
    assert len({group.account_id for group in groups}) == 2
    group = groups[0]
    memberships = db_session.scalars(
        select(Membership).where(Membership.group_id == group.id)
    ).all()
    assert len(memberships) == 3
    assert sorted(membership.role for membership in memberships) == [
        Role.EDITOR,
        Role.MEMBER,
        Role.MEMBER,
    ]
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(MemberInstrument)
            .join(Membership)
            .where(Membership.group_id == group.id)
        )
        == 3
    )
    files = db_session.execute(
        select(ScoreFile, ScoreSet.group_id).join(ScoreSet).where(ScoreSet.group_id == group.id)
    ).all()
    assert len(files) == 4 * 3
    store = file_store(settings)
    score_file = files[0][0]
    key = score_file_key(group.id, score_file.score_set_id, score_file.stored_name)
    with store.local_path(key) as path:
        assert path.read_bytes().startswith(b"%PDF")
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(SetlistEntry)
            .join(Setlist)
            .where(Setlist.group_id == group.id, Setlist.kind != SetlistKind.REPERTOIRE)
        )
        == 2 * 3
    )
    # One repertoire folder with every piece in categories, sorted by title within each (#408)
    folder = db_session.scalars(
        select(Setlist).where(Setlist.group_id == group.id, Setlist.kind == SetlistKind.REPERTOIRE)
    ).one()
    assert folder.sort_mode == SetlistSortMode.ALPHABETICAL
    pieces = [entry for entry in folder.entries if entry.kind == SetlistEntryKind.PIECE]
    assert len(pieces) == 4
    titles: list[list[str]] = [[]]
    for entry in folder.entries:
        if entry.kind == SetlistEntryKind.HEADING:
            titles.append([])
        else:
            titles[-1].append(entry.score_set.piece.title.casefold())
    assert all(block == sorted(block) for block in titles)
    # The storage counter was corrected although the files bypassed the mapper events, the
    # documents of the projects (#449) included
    documents = db_session.scalars(
        select(PlanningAttachment.size_bytes).where(PlanningAttachment.group_id == group.id)
    ).all()
    assert documents
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == sum(
        row[0].size_bytes for row in files
    ) + sum(documents)

    assert sorted(data["groups"]) == ["lastgruppe-000", "lastgruppe-001"]
    assert len(data["groups"]["lastgruppe-000"]["score_sets"]) == 4
    assert len(data["groups"]["lastgruppe-000"]["score_sets"][0]["files"]) == 3
    assert len(data["groups"]["lastgruppe-000"]["setlists"]) == 3
    # One of them is the repertoire folder, the only kind with a table of contents
    assert len(data["groups"]["lastgruppe-000"]["repertoire"]) == 1
    assert (
        data["groups"]["lastgruppe-000"]["repertoire"][0]
        in (data["groups"]["lastgruppe-000"]["setlists"])
    )
    assert len(data["users"]) == 6
    assert data["users"][0] == {
        "email": identity(0, 3).email,
        "group": "lastgruppe-000",
        "editor": True,
        "inventory": False,
        "committee": False,
    }
    assert data["users"][1]["inventory"] is True
    assert data["users"][2]["committee"] is True
    assert {item["path"] for item in data["groups"]["lastgruppe-000"]["items"]} >= {
        "instruments",
        "clothing",
    }


def test_seed_skips_groups_already_there(db_session: Session, settings: Settings) -> None:
    """A second run creates nothing new, so an interrupted seed can be started again."""

    seed(db_session, settings, SMALL)

    assert db_session.scalar(select(func.count()).select_from(Group)) == 2


def test_login_of_a_test_user_finds_the_seeded_member(
    db_session: Session, settings: Settings
) -> None:
    """The claims Dex sends map onto the seeded user and its membership, no second user."""
    person = identity(4, SMALL.members)

    user = apply_claims(
        db_session, {"sub": person.subject, "email": person.email, "name": person.name}, settings
    )

    membership = db_session.scalar(select(Membership).where(Membership.user_id == user.id))
    assert membership is not None
    assert membership.group.slug == "lastgruppe-001"


def test_seed_fills_the_inventory(db_session: Session, settings: Settings) -> None:
    """Every area has items, most issues go to members, member 1 runs the inventory."""
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    assert group is not None

    assert "inventar" in group.enabled_modules
    items = db_session.scalars(
        select(InventoryItem).where(InventoryItem.group_id == group.id)
    ).all()
    assert {item.area for item in items} == {
        "instrument",
        "clothing",
        "office",
        "technology",
        "event",
        "other",
    }
    # Instruments and clothing are single items, except the stocks of ties for Locust (#483)
    assert all(
        item.quantity == 1
        for item in items
        if item.area in ("instrument", "clothing") and item.name != STOCK_NAME
    )
    # Every clothing part, the reserved ones too, has a cut of the default list (#493)
    seeded = [item for item in items if item.area == "clothing"]
    assert seeded
    assert all(item.details.get("cut") in CUT_OPTIONS for item in seeded)
    loans = db_session.scalars(
        select(Loan).where(Loan.group_id == group.id, Loan.kind == ITEM_LOAN_KIND)
    ).all()
    assert any(loan.returned_on is None for loan in loans)
    outside = {name for name, _contact in OUTSIDE_RECIPIENTS}
    # Besides the members only the recipients without an account of #433
    assert all(
        loan.recipient_membership_id is not None or loan.recipient_name in outside for loan in loans
    )
    keeper = db_session.scalar(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id, User.email == identity(1, SMALL.members).email)
    )
    assert keeper is not None
    assert "inventar" in {role.key for role in keeper.roles}


def test_seed_gives_member_two_the_committee_role(db_session: Session, settings: Settings) -> None:
    """Member 2 of each group holds the role "committee", the Inventarwart does not (#590)."""
    seed(db_session, settings, SMALL)
    group = db_session.scalar(select(Group).where(Group.slug == group_slug(0)))
    assert group is not None

    def role_keys(person_index: int) -> set[str]:
        membership = db_session.scalar(
            select(Membership)
            .join(User, User.id == Membership.user_id)
            .where(
                Membership.group_id == group.id,
                User.email == identity(person_index, SMALL.members).email,
            )
        )
        assert membership is not None
        return {role.key for role in membership.roles}

    assert "committee" in role_keys(2)
    assert "committee" not in role_keys(1)


def test_seed_gives_the_technology_categories_lists_of_inspection(
    db_session: Session, settings: Settings
) -> None:
    """Technology categories list kinds and intervals (#488), other areas inspect nothing."""
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    assert group is not None

    technology = categories(db_session, group, "technology")
    assert technology
    for category in technology:
        assert category.check_kinds == CHECK_KINDS
        assert category.check_intervals == [12, 24]
        assert category.check_interval_months == 12
    others = [c for c in categories(db_session, group) if c.area != "technology"]
    assert others
    assert not any(c.check_kinds or c.check_intervals for c in others)
    items = db_session.scalars(
        select(InventoryItem).where(
            InventoryItem.group_id == group.id, InventoryItem.area == "technology"
        )
    ).all()
    assert items
    assert {item.check_kind for item in items} <= set(CHECK_KINDS)
    assert any(item.check_kind is not None for item in items)


def test_seed_gives_returned_handovers_for_the_receipt(
    db_session: Session, settings: Settings, seeded: dict
) -> None:
    """Each handover of two free items is back on one day, data.json lists their loans (#423)."""
    data = deepcopy(seeded)
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    assert group is not None

    returned = db_session.scalars(
        select(Loan).where(Loan.group_id == group.id, Loan.returned_on.is_not(None))
    ).all()
    keeper = db_session.scalar(select(User).where(User.email == identity(1, SMALL.members).email))
    assert keeper is not None

    # Two items per handover, fewer handovers only when free single items run out
    assert returned
    assert len(returned) % 2 == 0
    assert len(returned) <= SMALL.returns * 2
    assert all(loan.kind == ITEM_LOAN_KIND for loan in returned)
    assert all(loan.returned_by_id == keeper.id for loan in returned)
    assert all(loan.returned_on is not None and loan.returned_on < today() for loan in returned)
    assert len([loan for loan in returned if loan.condition_in]) == len(returned) // 2
    # Never a second loan of an item that is still issued
    open_items = db_session.scalars(
        select(Loan.object_id).where(Loan.group_id == group.id, Loan.returned_on.is_(None))
    ).all()
    assert not {loan.object_id for loan in returned} & set(open_items)
    assert sorted(data["groups"]["lastgruppe-000"]["returned_loans"]) == sorted(
        str(loan.id) for loan in returned
    )


def test_seed_gives_every_piece_a_valid_key_time_signature_and_tempo(
    db_session: Session, settings: Settings
) -> None:
    """Each load-test piece has a known key code, a valid time signature and a tempo in range."""

    pieces = db_session.scalars(select(Piece)).all()

    assert pieces
    for piece in pieces:
        assert piece.musical_key is not None
        assert MusicalKey.from_code(piece.musical_key) in KEY_CHOICES
        assert clean_time_signature(piece.time_signature) == piece.time_signature
        assert piece.tempo_bpm is not None
        assert check_tempo(piece.tempo_bpm) == piece.tempo_bpm


def test_forscore_backup_sample_matches_seeded_pieces(
    db_session: Session, settings: Settings
) -> None:
    """The backup for Locust finds the seeded pieces, fills fields and drafts its setlist."""
    group = db_session.scalars(select(Group)).first()
    titles = list(
        db_session.scalars(select(Piece.title).join(ScoreSet).where(ScoreSet.group_id == group.id))
    )

    source = read_source("Lasttest.4sb", forscore_backup_sample(titles), 50 * 1024 * 1024)
    report = analyze(db_session, group, source, Selection(FORSCORE_BACKUP_LIBRARY, (0,)))

    assert report.count("missing") == FORSCORE_BACKUP_UNKNOWN
    assert report.count("matched") >= len(set(titles)) // 2
    assert report.changed_fields > 0
    assert report.setlists[0].lines[0].kind == SetlistEntryKind.HEADING


def test_seed_reserves_clothing_parts_for_the_issue_of_several_items(
    db_session: Session, settings: Settings, seeded: dict
) -> None:
    """data.json names clothing parts the seed never lent, for Locust to issue and return (#435)."""
    data = deepcopy(seeded)

    for slug, group_data in data["groups"].items():
        group = db_session.scalar(select(Group).where(Group.slug == slug))
        assert group is not None
        reserved = list(group_data["reserved_items"])
        assert len(reserved) == SMALL.reserved
        items = db_session.scalars(
            select(InventoryItem).where(InventoryItem.id.in_(reserved))
        ).all()
        assert {(item.group_id, item.area, item.quantity) for item in items} == {
            (group.id, "clothing", 1)
        }
        assert not db_session.scalars(select(Loan).where(Loan.object_id.in_(reserved))).all()


def test_seed_gives_stocks_partly_out_for_locust(
    db_session: Session, settings: Settings, seeded: dict
) -> None:
    """data.json names stocks with several open loans of their own quantities (#483)."""
    data = deepcopy(seeded)

    for group_data in data["groups"].values():
        stocks = list(group_data["stock_items"])
        assert len(stocks) == SMALL.stocks
        loans = db_session.scalars(select(Loan).where(Loan.object_id.in_(stocks))).all()
        assert all(loan.stock and loan.returned_on is None for loan in loans)
        assert sorted(loan.quantity for loan in loans) == sorted(
            [*STOCK_LOANS[: SMALL.members]] * SMALL.stocks
        )
        items = db_session.scalars(select(InventoryItem).where(InventoryItem.id.in_(stocks)))
        assert {item.quantity for item in items} == {STOCK_UNITS}


def test_seed_gives_part_of_the_score_sets_links_and_of_the_people_shown_recordings(
    db_session: Session, settings: Settings
) -> None:
    """Every n-th score set has a recording, every m-th a publisher page, half show them (#530)."""

    for group in db_session.scalars(select(Group)).all():
        score_sets = db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == group.id)).all()
        recordings = [s.recording_url for s in score_sets if s.recording_url]
        pages = [s.publisher_url for s in score_sets if s.publisher_url]
        assert len(recordings) == -(-len(score_sets) // RECORDING_EVERY)
        assert len(pages) == -(-len(score_sets) // PUBLISHER_PAGE_EVERY)
        assert all(clean_url(url) == url for url in recordings + pages)
    shown = [user.show_recordings for user in db_session.scalars(select(User)).all()]
    assert any(shown) and not all(shown)


def test_seed_gives_every_project_feedback(db_session: Session, seeded: dict) -> None:
    """Each project holds feedback in every status, part of it linked and merged (#620)."""
    from tutti.models import FeedbackStatus, PlanningFeedback, PlanningProject

    projects = db_session.scalars(select(PlanningProject.id)).all()
    entries = db_session.scalars(select(PlanningFeedback)).all()
    assert projects and {each.project_id for each in entries} == set(projects)
    assert {each.status for each in entries} == set(FeedbackStatus)
    assert any(each.merged_into_id for each in entries)
    assert any(each.task_id for each in entries) and any(each.package_id for each in entries)
    assert any(each.client_id for each in entries)
    assert all(each.author_id for each in entries)


def test_seed_shift_days_lie_in_the_event_period(db_session: Session, settings: Settings) -> None:
    """Every shift day of the load-test projects lies in its event period (#623)."""
    from datetime import timedelta

    from sqlalchemy import select

    from tutti.models import PlanningProject, PlanningShiftDay

    planned = 0
    for project in db_session.scalars(select(PlanningProject)).all():
        days = db_session.scalars(
            select(PlanningShiftDay.day).where(PlanningShiftDay.project_id == project.id)
        ).all()
        if not days:
            continue
        planned += 1
        first = project.event_starts_on
        assert first is not None, project.name
        last = project.event_ends_on or first
        assert min(days) >= first - timedelta(days=1), project.name
        assert max(days) <= last + timedelta(days=1), project.name
    assert planned


def test_seed_gives_calendar_links_locust_can_fetch(
    client: TestClient, db_session: Session, settings: Settings, seeded: dict
) -> None:
    """data.json names calendar tokens whose feeds answer like a calendar app expects (#604)."""
    data = deepcopy(seeded)

    tokens = [token for group in data["groups"].values() for token in group["calendar_tokens"]]
    assert tokens
    response = client.get(f"/calendar/{tokens[0]}.ics")
    assert response.status_code == 200
    assert response.text.startswith("BEGIN:VCALENDAR")
