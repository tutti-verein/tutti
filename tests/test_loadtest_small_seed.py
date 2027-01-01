# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the load-test seed in the size ``SMALL``, seeded once for the module (#564).

Every test runs in a savepoint inside the transaction of the module, see ``tests/conftest.py``.
Tests with another size or an empty database stay in ``tests/test_loadtest.py``.
"""

from copy import deepcopy
from datetime import timedelta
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
from tutti.loadtest.accounting import OPEN_CLAIMS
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
    AccountingBooks,
    AccountingDocument,
    AccountingDonationReceipt,
    AccountingEntry,
    AccountingEntryLine,
    AccountingExpenseClaim,
    CommitteeDocument,
    CommitteeLetter,
    Group,
    InventoryItem,
    Loan,
    MemberInstrument,
    Membership,
    ObjectEvent,
    Piece,
    PlanningAttachment,
    QuotaMetric,
    RegisterPerson,
    Role,
    ScoreFile,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistSortMode,
    SetlistTemplate,
    User,
)
from tutti.models.base import utc_now
from tutti.models.history import EventOrigin
from tutti.modules.buchhaltung import bank_matching
from tutti.modules.buchhaltung.audit import check_books
from tutti.modules.buchhaltung.setup import settings_of
from tutti.modules.inventar.history import ITEM_KIND
from tutti.modules.inventar.service import ITEM_LOAN_KIND, categories
from tutti.modules.inventar.types import CUT_OPTIONS
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.forscore_sync.service import Selection, analyze
from tutti.modules.noten.forscore_sync.source import read_source
from tutti.musical_keys import KEY_CHOICES, MusicalKey, check_tempo, clean_time_signature
from tutti.quotas.usage import current
from tutti.storage import score_file_key
from tutti.web_links import clean_url

# Every test starts with the seed of the module, see the docstring of the module
pytestmark = [
    pytest.mark.module_data,
    pytest.mark.xdist_group("test_loadtest_small_seed"),
    pytest.mark.usefixtures("seeded"),
]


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


def full_groups(db: Session) -> list[Group]:
    """Loads the test groups with every module, without the friends' associations (#1390).

    :param db: Database session.
    :return: The groups by slug.
    """
    return list(
        db.scalars(select(Group).where(Group.slug.startswith("lastgruppe-")).order_by(Group.slug))
    )


def test_every_account_has_a_friends_association_with_its_own_books(
    db_session: Session, seeded: dict
) -> None:
    """Locust opens both sets of books; the change numbers of the account go on (#1390)."""
    [club, _other] = full_groups(db_session)
    friends = db_session.scalars(select(Group).where(Group.slug == "lastfoerderverein-000")).one()
    entries = select(func.count()).select_from(AccountingEntry)

    assert seeded["groups"][club.slug]["friends"] == friends.slug
    assert friends.account_id == club.account_id != friends.books_id
    assert friends.enabled_modules == ["buchhaltung"]
    assert db_session.scalar(entries.where(AccountingEntry.books_id == friends.books_id)) == 10
    numbers = select(AccountingEntry.change_seq).where(
        AccountingEntry.books_id.in_([club.books_id, friends.books_id])
    )
    found = db_session.scalars(numbers).all()
    assert len(found) == len(set(found)) and max(found) <= club.account.accounting_change_seq


def test_seed_fills_a_small_database(db_session: Session, settings: Settings, seeded: dict) -> None:
    """Groups, accounts, members, score sets, files on disk and setlists are all there."""
    data = deepcopy(seeded)

    groups = full_groups(db_session)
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
        # The two setlists and the copy of the first one (#854)
        == 3 * 3
    )
    # Every second setlist has an own recording (#778)
    recordings = db_session.scalars(
        select(Setlist.recordings)
        .where(Setlist.group_id == group.id, Setlist.kind != SetlistKind.REPERTOIRE)
        .order_by(Setlist.event_date)
    ).all()
    # The copy (#854) is the last one by date and has none
    assert [bool(lines) for lines in recordings] == [True, False, False]
    assert recordings[0][0]["url"].startswith("https://video.example/")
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
    # ... and the documents of the meetings (#599), the links among them hold no bytes
    meeting_documents = db_session.scalars(
        select(CommitteeDocument).where(CommitteeDocument.group_id == group.id)
    ).all()
    assert any(row.url for row in meeting_documents)
    assert any(not row.url for row in meeting_documents)
    # ... and the PDFs of the sent letters (#1433)
    letters = db_session.scalars(
        select(CommitteeLetter.size_bytes).where(CommitteeLetter.group_id == group.id)
    ).all()
    assert any(letters)
    # ... and the photos of the member records (#716)
    photos = db_session.scalar(
        select(func.coalesce(func.sum(RegisterPerson.photo_size_bytes), 0)).where(
            RegisterPerson.account_id == group.account_id
        )
    )
    assert photos
    # ... and the receipts of the books (#692)
    accounting = db_session.scalars(
        select(AccountingDocument.size).where(
            AccountingDocument.books_id == group.books_id,
            # The receipt of a claim is stored only once, at the claim
            AccountingDocument.source_storage_key.is_(None),
        )
    ).all()
    assert len(accounting) == SMALL.bookings / 8
    # ... and those of the expense claims (#699), paid back and waiting
    claims = db_session.scalars(
        select(AccountingExpenseClaim).where(AccountingExpenseClaim.books_id == group.books_id)
    ).all()
    assert {claim.status.value for claim in claims} == {"reimbursed", "submitted", "approved"}
    assert len({claim.number for claim in claims}) == len(claims) > OPEN_CLAIMS
    # ... and the donation receipts (#700)
    confirmed = db_session.scalars(
        select(AccountingDonationReceipt.size).where(
            AccountingDonationReceipt.books_id == group.books_id
        )
    ).all()
    assert confirmed
    # ... and all of that in the books of the friends' association of the account (#1390)
    [friends] = db_session.scalars(
        select(AccountingBooks.id).where(
            AccountingBooks.account_id == group.account_id, AccountingBooks.id != group.account_id
        )
    )
    theirs = [
        db_session.scalar(select(func.sum(size)).where(table.books_id == friends, *only)) or 0
        for table, size, only in (
            (
                AccountingDocument,
                AccountingDocument.size,
                [AccountingDocument.source_storage_key.is_(None)],
            ),
            (AccountingExpenseClaim, AccountingExpenseClaim.size, []),
            (AccountingDonationReceipt, AccountingDonationReceipt.size, []),
        )
    ]
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == (
        sum(row[0].size_bytes for row in files)
        + sum(documents)
        + sum(row.size_bytes for row in meeting_documents)
        + sum(letters)
        + photos
        + sum(accounting)
        + sum(claim.size for claim in claims)
        + sum(confirmed)
        + sum(theirs)
    )

    assert sorted(data["groups"]) == ["lastgruppe-000", "lastgruppe-001"]
    assert len(data["groups"]["lastgruppe-000"]["score_sets"]) == 4
    assert len(data["groups"]["lastgruppe-000"]["score_sets"][0]["files"]) == 3
    # Two setlists, the copy of the first (#854) and the folder
    assert len(data["groups"]["lastgruppe-000"]["setlists"]) == 4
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


def test_seed_fills_the_change_log(db_session: Session, seeded: dict) -> None:
    """The change log of a group reaches back for years, over people, origins and deletions."""
    group = db_session.scalar(select(Group).where(Group.slug == group_slug(0)))
    events = list(
        db_session.scalars(
            select(ObjectEvent).where(
                ObjectEvent.group_id == group.id,
                ObjectEvent.kind.in_([SCORE_SET_KIND, ITEM_KIND]),
                ObjectEvent.actor_id.is_not(None),
            )
        )
    )

    assert len(events) >= SMALL.changes
    assert {event.origin for event in events} == {*EventOrigin, None}
    assert len({event.actor_id for event in events}) == SMALL.members
    assert any(event.event == "deleted" for event in events)
    assert min(event.occurred_at for event in events) < utc_now() - timedelta(days=1000)


def test_seed_skips_groups_already_there(db_session: Session, settings: Settings) -> None:
    """A second run creates nothing new, so an interrupted seed can be started again."""

    seed(db_session, settings, SMALL)

    # Each with the friends' association of its account (#1390)
    assert db_session.scalar(select(func.count()).select_from(Group)) == 4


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
    group = full_groups(db_session)[0]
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

    for group in full_groups(db_session):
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


def test_seed_gives_every_group_offices_with_terms_due(db_session: Session, seeded: dict) -> None:
    """Each group has the usual offices, seats with terms and entries for "Wahlen fällig" (#753)."""
    from tutti.modules.ausschuss.offices import elections_due, offices_of

    groups = full_groups(db_session)
    assert len(groups) == SMALL.groups
    for group in groups:
        assert len(offices_of(db_session, group)) == 8
        due = elections_due(db_session, group)
        assert due.source.value == "setting"
        # The second seat's term has ended, the third one's ends before the general meeting
        assert sum(each.overdue for each in due.seats) == 1
        assert len(due.seats) == 2
        assert due.vacancies


def test_seed_signs_the_newest_closed_minutes(db_session: Session, seeded: dict) -> None:
    """The newest closed meetings carry a snapshot and both signatures that match it (#756)."""
    from tutti.models import CommitteeMeeting, CommitteeSignature, MeetingKind, MeetingStatus
    from tutti.modules.ausschuss.snapshot import snapshot_checksum

    for group in full_groups(db_session):
        signed = db_session.scalars(
            select(CommitteeMeeting).where(
                CommitteeMeeting.group_id == group.id,
                CommitteeMeeting.kind == MeetingKind.COMMITTEE,
                CommitteeMeeting.status == MeetingStatus.FINAL,
                CommitteeMeeting.snapshot.is_not(None),
            )
        ).all()
        assert signed
        for meeting in signed:
            checksums = {
                each.snapshot_sha256
                for each in db_session.scalars(
                    select(CommitteeSignature).where(CommitteeSignature.meeting_id == meeting.id)
                )
            }
            assert checksums == {snapshot_checksum(meeting.snapshot)}


def test_seed_gives_every_group_a_committee(db_session: Session, seeded: dict) -> None:
    """Each group holds rubrics and meetings in every state with their minutes (#592)."""
    from tutti.models import (
        CommitteeDecision,
        CommitteeElection,
        CommitteeItem,
        CommitteeMeeting,
        CommitteeRubric,
        CommitteeSection,
        CommitteeTaskAssignee,
        MeetingKind,
        MeetingStatus,
    )

    groups = full_groups(db_session)
    assert len(groups) == SMALL.groups
    for group in groups:
        meetings = db_session.scalars(
            select(CommitteeMeeting)
            .where(
                CommitteeMeeting.group_id == group.id,
                CommitteeMeeting.kind == MeetingKind.COMMITTEE,
            )
            .order_by(CommitteeMeeting.day)
        ).all()
        assert len(meetings) == SMALL.meetings
        # The general meeting (#755) is the one more, with its elections and candidates
        assembly = db_session.scalars(
            select(CommitteeMeeting).where(
                CommitteeMeeting.group_id == group.id,
                CommitteeMeeting.kind == MeetingKind.GENERAL_ASSEMBLY,
            )
        ).one()
        assert assembly.published_on is not None
        assert (
            db_session.scalar(
                select(func.count())
                .select_from(CommitteeElection)
                .where(CommitteeElection.meeting_id == assembly.id)
            )
            == SMALL.assembly_elections
        )
        assert meetings[-1].status == MeetingStatus.PLANNED
        assert meetings[-2].status == MeetingStatus.RUNNING
        assert meetings[1].previous_meeting_id == meetings[0].id
        for model in (CommitteeRubric, CommitteeSection, CommitteeItem, CommitteeTaskAssignee):
            assert db_session.scalar(
                select(func.count()).select_from(model).where(model.group_id == group.id)
            )
        items = db_session.scalar(
            select(func.count())
            .select_from(CommitteeItem)
            .where(CommitteeItem.group_id == group.id)
        )
        assert items == SMALL.meetings * SMALL.agenda_items
        assert db_session.scalar(
            select(func.count())
            .select_from(CommitteeDecision)
            .where(CommitteeDecision.group_id == group.id)
        )


def test_seed_links_agenda_items_and_decisions_to_projects(
    db_session: Session, seeded: dict
) -> None:
    """Every meeting links its first items to projects of the group, decisions follow (#772)."""
    from tutti.models import CommitteeDecisionLink, CommitteeItemLink, PlanningProject

    for group in full_groups(db_session):
        links = db_session.scalars(
            select(CommitteeItemLink).where(CommitteeItemLink.group_id == group.id)
        ).all()
        assert len(links) == SMALL.meetings * SMALL.project_links
        project_ids = set(
            db_session.scalars(
                select(PlanningProject.id).where(PlanningProject.group_id == group.id)
            )
        )
        assert {link.ref_id for link in links} <= project_ids
        assert db_session.scalar(
            select(func.count())
            .select_from(CommitteeDecisionLink)
            .where(CommitteeDecisionLink.group_id == group.id)
        )


def test_seed_links_items_to_topics_in_every_status(db_session: Session, seeded: dict) -> None:
    """Items deal with topics, so the course of a topic has data; the statuses fit (#598)."""
    from tutti.models import CommitteeItem, CommitteeTopic, TopicStatus

    for group in full_groups(db_session):
        topics = {
            topic.id: topic
            for topic in db_session.scalars(
                select(CommitteeTopic).where(CommitteeTopic.group_id == group.id)
            )
        }
        linked = db_session.scalars(
            select(CommitteeItem).where(
                CommitteeItem.group_id == group.id, CommitteeItem.topic_id.is_not(None)
            )
        ).all()
        assert linked
        touched = {topics[item.topic_id].status for item in linked}
        assert TopicStatus.SCHEDULED in touched
        assert touched <= {TopicStatus.SCHEDULED, TopicStatus.DEFERRED, TopicStatus.DONE}


def test_seed_gives_every_group_letters_and_an_address_book(
    db_session: Session, seeded: dict
) -> None:
    """Each group holds an address book and letters, every other one sent with its PDF (#1433)."""
    from tutti.models import Address, CommitteeLetterRecipient

    for group in full_groups(db_session):
        letters = db_session.scalars(
            select(CommitteeLetter).where(CommitteeLetter.group_id == group.id)
        ).all()
        counts = [
            db_session.scalar(
                select(func.count()).select_from(table).where(table.group_id == group.id)
            )
            for table in (Address, CommitteeLetterRecipient)
        ]
        assert len(letters) == SMALL.letters
        assert {letter.sent_on is None for letter in letters} == {True, False}
        assert counts == [SMALL.addresses, SMALL.letters * min(5, SMALL.addresses)]


def test_seed_gives_every_group_appointments_and_birthdays(
    db_session: Session, seeded: dict
) -> None:
    """Each group holds dates, invitations, birthdays and the blocks of the first rubric (#596)."""
    from tutti.models import (
        AppointmentOrigin,
        CommitteeAppointment,
        CommitteeBirthday,
        CommitteeSection,
    )
    from tutti.modules.ausschuss.appointments import SAME_WEEKEND, overlap_hints

    for group in full_groups(db_session):
        appointments = db_session.scalars(
            select(CommitteeAppointment).where(CommitteeAppointment.group_id == group.id)
        ).all()
        assert len(appointments) == SMALL.appointments
        assert {a.origin for a in appointments} == set(AppointmentOrigin)
        assert any(a.ends_on for a in appointments)
        assert any(hint.kind == SAME_WEEKEND for hint in overlap_hints(list(appointments)))
        assert (
            db_session.scalar(
                select(func.count())
                .select_from(CommitteeBirthday)
                .where(CommitteeBirthday.group_id == group.id)
            )
            == SMALL.birthdays
        )
        sections = db_session.scalars(
            select(CommitteeSection).where(
                CommitteeSection.group_id == group.id, CommitteeSection.position == 0
            )
        ).all()
        assert sections
        assert all(section.blocks == ["appointments", "birthdays"] for section in sections)


def test_seed_gives_the_minutes_words_to_search_for(db_session: Session, seeded: dict) -> None:
    """data.json names words of the minutes that the committee search finds (#600)."""
    from tutti.modules.ausschuss.search import search

    group = full_groups(db_session)[0]
    terms = seeded["committee_terms"]

    assert terms
    for term in terms[:3]:
        page = search(db_session, group, False, term)
        assert page.total >= 1
        assert page.hits
    # The typo of a term still finds it
    assert search(db_session, group, False, f"{terms[0][:-2]}{terms[0][-1]}").total >= 1


def test_seed_spreads_meetings_by_the_interval_asked_for(
    db_session: Session, settings: Settings
) -> None:
    """``meeting_interval_days`` sets the days between two meetings (#600)."""
    from datetime import timedelta

    from tests.factories import add_member, make_group, make_user
    from tutti.loadtest.seed import SeedSize, seed_committee
    from tutti.models import CommitteeMeeting

    group = make_group(db_session, "intervall")
    members = [(add_member(db_session, group, user), user) for user in (make_user(db_session),)]
    seed_committee(db_session, group, 30, 2, members, interval_days=18)
    db_session.commit()

    days = db_session.scalars(
        select(CommitteeMeeting.day)
        .where(CommitteeMeeting.group_id == group.id)
        .order_by(CommitteeMeeting.day)
    ).all()
    assert {later - earlier for earlier, later in zip(days, days[1:], strict=False)} == {
        timedelta(days=18)
    }
    assert SeedSize().meeting_interval_days == 14


def test_seed_writes_the_statute_in_three_versions(db_session: Session, settings: Settings) -> None:
    """``seed_regulations`` writes three versions, two superseded and one in force, and the
    agenda items refer to a section (#752)."""
    from tests.factories import make_group
    from tutti.loadtest.seed import seed_regulations
    from tutti.models import BylawStatus, CommitteeBylawSection, CommitteeBylawVersion

    group = make_group(db_session, "satzungslast")
    seed_regulations(db_session, group, 4)
    db_session.commit()

    versions = db_session.scalars(
        select(CommitteeBylawVersion).where(CommitteeBylawVersion.group_id == group.id)
    ).all()
    assert sorted(each.status for each in versions) == [
        BylawStatus.IN_FORCE,
        BylawStatus.SUPERSEDED,
        BylawStatus.SUPERSEDED,
    ]
    sections = db_session.scalars(
        select(CommitteeBylawSection).where(CommitteeBylawSection.group_id == group.id)
    ).all()
    assert len(sections) == 12


def test_seed_saves_templates_and_a_copy_with_its_origin(db_session: Session, seeded: dict) -> None:
    """Every group has templates and a folder template; the copy names the original (#854)."""
    for group in db_session.scalars(select(Group).where(Group.slug.startswith("lastgruppe"))):
        templates = db_session.scalars(
            select(SetlistTemplate).where(SetlistTemplate.group_id == group.id)
        ).all()
        kinds = [template.kind for template in templates]
        assert kinds.count(SetlistKind.EVENT) == SMALL.setlist_templates
        assert kinds.count(SetlistKind.REPERTOIRE) == 1
        assert all(template.entries for template in templates)
        copy = db_session.scalars(
            select(Setlist).where(
                Setlist.group_id == group.id, Setlist.name == "Kopie von Konzert 1"
            )
        ).one()
        created = db_session.scalars(
            select(ObjectEvent).where(
                ObjectEvent.object_id == copy.id, ObjectEvent.event == "created"
            )
        ).one()
        assert created.data["origin"] == {"type": "copy", "name": "Konzert 1"}


def test_seed_writes_a_card_index_per_group_with_running_and_ended_statuses(
    db_session: Session, settings: Settings
) -> None:
    """Each account has ``register`` people, linked members and ended statuses (#709)."""
    from tutti.models import (
        RegisterAccessLink,
        RegisterPerson,
        RegisterStatusPeriod,
        RegisterValue,
    )
    from tutti.modules.mitglieder.register import main_status

    for group in db_session.scalars(select(Group).where(Group.slug.startswith("lastgruppe"))):
        people = db_session.scalars(
            select(RegisterPerson)
            .where(RegisterPerson.account_id == group.account_id)
            .order_by(RegisterPerson.member_number)
        ).all()
        assert len(people) == SMALL.register
        assert sum(1 for person in people if person.user_id) == SMALL.members
        names = {
            db_session.get(RegisterValue, main_status(db_session, person).value_id).name
            for person in people
            if main_status(db_session, person)
        }
        assert {"Aktiv", "Ausgetreten"} <= names
        ended = db_session.scalar(
            select(func.count())
            .select_from(RegisterStatusPeriod)
            .join(RegisterPerson, RegisterPerson.id == RegisterStatusPeriod.person_id)
            .where(
                RegisterPerson.account_id == group.account_id,
                RegisterStatusPeriod.valid_to.is_not(None),
            )
        )
        assert ended >= 1
        # People without a login hold open access links, people with one never do (#713)
        linked_links = db_session.scalar(
            select(func.count())
            .select_from(RegisterAccessLink)
            .join(RegisterPerson, RegisterPerson.id == RegisterAccessLink.person_id)
            .where(
                RegisterAccessLink.account_id == group.account_id,
                RegisterPerson.user_id.is_not(None),
            )
        )
        assert linked_links == 0
        assert db_session.scalar(
            select(func.count())
            .select_from(RegisterAccessLink)
            .where(RegisterAccessLink.account_id == group.account_id)
        )
        # A closed fee run with open and paid charges, and a draft that has something to show (#720)
        from tutti.models import RegisterFeeCharge, RegisterFeeRun
        from tutti.modules.mitglieder import fee_preview

        runs = {
            str(run.status): run
            for run in db_session.scalars(
                select(RegisterFeeRun).where(RegisterFeeRun.account_id == group.account_id)
            )
        }
        assert runs.keys() == {"draft", "closed"}
        assert set(
            db_session.scalars(
                select(RegisterFeeCharge.status).where(
                    RegisterFeeCharge.account_id == group.account_id
                )
            )
        ) == {"open", "paid", "waived"}
        assert fee_preview.build(db_session, settings, runs["draft"]).positions
        # Consents "Geburtstag in Listen" and open notices of changed data (#715)
        from tutti.models import RegisterChangeNotice, RegisterConsent

        assert db_session.scalar(
            select(func.count())
            .select_from(RegisterConsent)
            .join(RegisterPerson, RegisterPerson.id == RegisterConsent.person_id)
            .where(RegisterPerson.account_id == group.account_id)
        )
        assert db_session.scalar(
            select(func.count())
            .select_from(RegisterChangeNotice)
            .where(RegisterChangeNotice.account_id == group.account_id)
        )


def test_seed_writes_a_catalogue_of_honours_with_awarded_and_planned_ones(
    db_session: Session,
) -> None:
    """Each account has the catalogue and some honours awarded and planned for this year (#717)."""
    from tutti.clock import today
    from tutti.models import HonourState, RegisterHonour, RegisterPersonHonour
    from tutti.modules.mitglieder.honorary import open_memberships
    from tutti.modules.mitglieder.honours import due_entries

    for group in db_session.scalars(select(Group).where(Group.slug.startswith("lastgruppe"))):
        assert (
            db_session.scalar(
                select(func.count())
                .select_from(RegisterHonour)
                .where(RegisterHonour.account_id == group.account_id)
            )
            == 12
        )
        states = set(
            db_session.scalars(
                select(RegisterPersonHonour.state).where(
                    RegisterPersonHonour.account_id == group.account_id
                )
            )
        )
        assert states == {HonourState.AWARDED, HonourState.PLANNED}
        # The honorary membership has conditions, and somebody waits for the status (#1441)
        assert open_memberships(db_session, group.account_id, today())
        assert any(
            entry.condition for entry in due_entries(db_session, group.account_id, today().year)
        )


def test_seed_lets_functions_give_register_roles(db_session: Session) -> None:
    """Some linked members hold a role by a running function, the sync wrote it (#714)."""
    from tutti.models import RoleSource, membership_roles

    given = db_session.scalar(
        select(func.count())
        .select_from(membership_roles)
        .where(membership_roles.c.source == RoleSource.REGISTER)
    )
    assert given


def test_seed_writes_custom_fields_values_and_stand_in_photos(
    db_session: Session, settings: Settings, seeded: dict
) -> None:
    """The card index has the custom fields with values and some photos in the store (#716)."""
    from tutti.filestore import file_store
    from tutti.models import RegisterField, RegisterFieldValue, RegisterPerson

    store = file_store(settings)
    for group in db_session.scalars(select(Group).where(Group.slug.startswith("lastgruppe"))):
        fields = db_session.scalars(
            select(RegisterField).where(RegisterField.account_id == group.account_id)
        ).all()
        assert len(fields) == 4
        assert db_session.scalar(
            select(func.count())
            .select_from(RegisterFieldValue)
            .where(RegisterFieldValue.field_id.in_([f.id for f in fields]))
        )
        with_photo = db_session.scalars(
            select(RegisterPerson).where(
                RegisterPerson.account_id == group.account_id,
                RegisterPerson.photo_key.is_not(None),
            )
        ).all()
        assert with_photo
        assert all(store.size(p.photo_key) == p.photo_size_bytes for p in with_photo)


def test_seed_writes_requests_for_printed_parts(db_session: Session, seeded: dict) -> None:
    """Members wait for parts in every state, some with a PDF to print (#1467)."""
    from tutti.modules.noten.part_requests import service

    for group in db_session.scalars(select(Group).where(Group.slug.startswith("lastgruppe"))):
        found, total = service.list_requests(db_session, group, which=service.PartRequestFilter.ALL)
        assert total and {each.status for each in found} == set(service.PartRequestStatus)
        assert any(service.matching_files(each) for each in found)


def test_seed_writes_lists_the_club_made_itself(db_session: Session, seeded: dict) -> None:
    """Every club has own lists with filters, groups and an empty column (#1439)."""
    from tutti.modules.mitglieder.own_list_table import build_table
    from tutti.modules.mitglieder.own_lists import ListViewer, all_lists

    viewer = ListViewer(restricted=True, fees=True)
    for group in db_session.scalars(select(Group).where(Group.slug.startswith("lastgruppe"))):
        lists = all_lists(db_session, group.account_id)
        assert len(lists) == 8
        assert any(own.area_id for own in lists) and any(own.group_by for own in lists)
        table = build_table(db_session, lists[0], viewer)
        assert table.rows and not table.missing and len(table.columns) == 6


def test_seed_writes_relations_parents_and_minors_without_a_guardian(
    db_session: Session, seeded: dict
) -> None:
    """Login members are parents of minors without a login; other minors have no guardian (#716)."""
    from tutti.models import RegisterRelation, RegisterValue, ValueKind
    from tutti.modules.mitglieder.access import maintainable_people
    from tutti.modules.mitglieder.register import people_without_guardian

    for group in db_session.scalars(select(Group).where(Group.slug.startswith("lastgruppe"))):
        relations = db_session.scalars(
            select(RegisterRelation).where(RegisterRelation.account_id == group.account_id)
        ).all()
        kinds = {
            value.id: value.name
            for value in db_session.scalars(
                select(RegisterValue).where(
                    RegisterValue.account_id == group.account_id,
                    RegisterValue.kind == ValueKind.RELATION,
                )
            )
        }
        assert {kinds[r.kind_value_id] for r in relations} >= {"Erziehungsberechtigte(r)"}
        parents = [r for r in relations if kinds[r.kind_value_id] == "Erziehungsberechtigte(r)"]
        maintained = set()
        for parent in parents:
            user_id = db_session.get(RegisterPerson, parent.person_a_id).user_id
            assert user_id is not None
            mine = maintainable_people(db_session, db_session.get(User, user_id), group.account_id)
            maintained |= {p.id for p in mine}
        assert {r.person_b_id for r in parents} & maintained
        everyone = list(
            db_session.scalars(
                select(RegisterPerson.id).where(RegisterPerson.account_id == group.account_id)
            )
        )
        assert people_without_guardian(db_session, everyone)


def test_seed_writes_books_whose_lines_and_numbers_add_up(
    db_session: Session, seeded: dict
) -> None:
    """The bulk rows (#692) keep the rules of the services: sums, numbers without gaps, drafts."""
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    entries = db_session.scalars(
        select(AccountingEntry).where(AccountingEntry.books_id == group.books_id)
    ).all()
    sums = dict(
        db_session.execute(
            select(AccountingEntryLine.entry_id, func.sum(AccountingEntryLine.amount)).group_by(
                AccountingEntryLine.entry_id
            )
        ).all()
    )

    assert len(entries) == SMALL.bookings
    assert all(sums[entry.id] == entry.amount for entry in entries)
    assert sum(entry.number is None for entry in entries) == 5
    numbers: dict[str, list[int]] = {}
    for entry in entries:
        if entry.number is not None:
            numbers.setdefault(entry.fiscal_year.name, []).append(entry.number)
    assert all(sorted(found) == list(range(1, len(found) + 1)) for found in numbers.values())
    # Everything but the last months is locked, and the checksums hold (#695)
    locked_until = settings_of(db_session, group.account_id).locked_until
    assert locked_until is not None
    assert all((entry.booked_on <= locked_until) == bool(entry.locked_at) for entry in entries)
    assert check_books(db_session, group.account_id) is None
    # Transactions of the bank (#696): assigned ones have an entry, some wait with a suggestion
    account_id = group.account_id
    done = bank_matching.list_transactions(
        db_session, account_id, bank_matching.TransactionFilter(is_open=False)
    )
    waiting = bank_matching.list_transactions(
        db_session, account_id, bank_matching.TransactionFilter(is_open=True)
    )
    assert done.total and all(row.entries for row in done.rows)
    assert bank_matching.suggest(db_session, account_id, waiting.rows)
