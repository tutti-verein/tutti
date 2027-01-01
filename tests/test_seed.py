# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the demo data of ``make seed``.

The demo is seeded once for the module (``module_seed``), every test runs in a savepoint inside the
transaction of the module and with its own copy of the seeded files (#564). Tests that need an
empty database or a broken step of the seed are in ``tests/test_seed_runs.py``.
"""

import re
from collections import Counter
from datetime import timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import JSON, Connection, Enum, String, Text, func, or_, select
from sqlalchemy.orm import Session

from tests.conftest import build_settings, module_data_session, settings_with_copied_files
from tests.factories import make_user
from tests.helpers import log_in
from tests.transfer_helpers import changed, differences, export_and_forget, plain
from tutti.access import load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.demo.users import FRIENDS_SLUG, ensure_demo_users
from tutti.filestore import file_store
from tutti.groups.account_deletion import delete_account
from tutti.groups.account_import import import_archive
from tutti.groups.accounts import default_account
from tutti.groups.roles import COMMITTEE_KEY, standard_role, sync_standard_roles
from tutti.loans.people import person_loans, recipients
from tutti.loans.receipt import build_receipt
from tutti.loans.slip import open_handover
from tutti.loans.terms import slip_terms, terms_for
from tutti.models import (
    Account,
    AccountingDocument,
    AccountingEntry,
    AccountingFiscalYear,
    AccountingProposal,
    AccountState,
    AttachmentKind,
    EntryDirection,
    EntryStatus,
    FiscalYearStatus,
    FolderExport,
    FolderExportFormat,
    FolderExportStatus,
    Group,
    ImportJob,
    ImportJobStatus,
    ImportPart,
    Instrument,
    InventoryAttachment,
    InventoryCategory,
    InventoryItem,
    InventoryMaintenance,
    InventoryShare,
    Loan,
    MaintenanceKind,
    MaintenanceStatus,
    MemberInstrument,
    Membership,
    ObjectEvent,
    OnboardingState,
    Piece,
    PlanningCashRegister,
    ProposalStatus,
    QuotaMetric,
    ReportKind,
    Role,
    ScoreSet,
    ScoreSetStatus,
    Setlist,
    SetlistEntryKind,
    SetlistKind,
    SetlistSortMode,
    SetlistStatus,
    SetlistTemplate,
    ShareLevel,
    UsageDaily,
    User,
    membership_roles,
)
from tutti.models.base import Base, utc_now
from tutti.modules.buchhaltung.annual_report import annual_report
from tutti.modules.buchhaltung.audit import check_books
from tutti.modules.buchhaltung.sphere_report import sphere_report
from tutti.modules.buchhaltung.transfer_export import books_data
from tutti.modules.importer.forscore import NO_PDF_PREFIX, PENDING_PREFIX
from tutti.modules.inventar.attachment_storage import file_key
from tutti.modules.inventar.loans import LOAN_KIND as ITEM_LOAN_KIND
from tutti.modules.inventar.loans import slip_details
from tutti.modules.inventar.service import categories
from tutti.modules.inventar.types import CUT_OPTIONS
from tutti.modules.mitglieder.transfer_export import register_data
from tutti.modules.noten.folder import jobs
from tutti.modules.noten.forscore_sync.service import MISSING_PREFIX
from tutti.modules.noten.scores.lineup import parts_overview
from tutti.modules.noten.setlists.service import setlist_rows
from tutti.quotas.reconcile import storage_total
from tutti.quotas.usage import current
from tutti.seed import FULL_GROUPS, seed
from tutti.seed.forscore import NOT_IN_STOCK, TEXTS_EN
from tutti.seed.forscore import SETLIST as SYNC_SETLIST
from tutti.seed.importer import FORSCORE_SETLIST, IMPORT_FILE_EN
from tutti.seed.inventar import CHECKED_TECHNOLOGY, ELECTRICAL_CHECK, text
from tutti.seed.language import english
from tutti.seed.loans import CLOTHING_TERMS, CLOTHING_TERMS_EN, EQUIPMENT_ROLE
from tutti.seed.members import MEMBERS
from tutti.seed.noten import (
    BIG_GROUPS,
    BIG_LINEUP,
    BIG_MISSING_COMMENT_EN,
    ENGLISH_PIECES,
    MISSING_COMMENT_EN,
    PIECES,
    WEB_LINKS,
)
from tutti.storage import receipt_key, score_file_key
from tutti.web_links import clean_url

# Groups with German content; the English group Exampleton has tests of its own below
GERMAN_SLUGS = ("beispielstadt", "musterhausen")

# Every test starts with the demo of the module, see the docstring of the module
pytestmark = [
    pytest.mark.module_data,
    pytest.mark.xdist_group("test_seed"),
    pytest.mark.usefixtures("seeded"),
]


def rows_per_table(db: Session) -> dict[str, int]:
    """Counts the rows of every table.

    :param db: Database session.
    :return: Number of rows by the name of the table.
    """
    return {table.name: count(db, table) for table in Base.metadata.sorted_tables}


@pytest.fixture(scope="module")
def module_seed(
    module_db_connection: Connection, database_url: str, tmp_path_factory: pytest.TempPathFactory
) -> tuple[int, Path, dict[str, int]]:
    """Seeds the demo once for the module, in its transaction; each run took 8 to 10 s (#564).

    :param module_db_connection: Connection of the module, its transaction holds the demo.
    :param database_url: URL of the test database.
    :param tmp_path_factory: Factory for the data directory of the seeded files.
    :return: Number of groups the seed created, the directory of its files and the rows of every
        table before the seed.
    """
    data_dir = tmp_path_factory.mktemp("seed")
    with module_data_session(module_db_connection) as session:
        before = rows_per_table(session)
        created = seed(session, build_settings(database_url, data_dir))
    return created, data_dir, before


@pytest.fixture
def settings(
    module_seed: tuple[int, Path, dict[str, int]], database_url: str, tmp_path: Path
) -> Settings:
    """Settings of the test, with a copy of the files of the seeded demo.

    :param module_seed: The demo seeded for the module.
    :param database_url: URL of the test database.
    :param tmp_path: Temporary directory of the test.
    :return: Settings whose data directory holds the seeded files.
    """
    return settings_with_copied_files(database_url, module_seed[1], tmp_path)


@pytest.fixture
def seeded(module_seed: tuple[int, Path, dict[str, int]], db_session: Session) -> int:
    """Gives a test the seeded demo, in the savepoint of the test.

    :param module_seed: The demo seeded for the module.
    :param db_session: Database session of the test, opened in its savepoint.
    :return: Number of groups the seed created for the module.
    """
    return module_seed[0]


def count(db: Session, model: type) -> int:
    """Counts the rows of a model.

    :param db: Database session.
    :param model: Model class to count.
    :return: Number of rows.
    """
    return db.scalar(select(func.count()).select_from(model))


def german_groups(db: Session) -> list[Group]:
    """Loads the German demo groups, the ones most tests check; Exampleton is English (#576).

    :param db: Database session.
    :return: Beispielstadt and Musterhausen.
    """
    return list(db.scalars(select(Group).where(Group.slug.in_(GERMAN_SLUGS)).order_by(Group.id)))


def all_groups(db: Session) -> list[Group]:
    """Loads all demo groups, German and English, for tests that name items with ``text``.

    :param db: Database session.
    :return: Beispielstadt, Musterhausen and Exampleton; the friends' association has nothing but
        its books (#1390).
    """
    return list(db.scalars(select(Group).where(Group.slug != FRIENDS_SLUG).order_by(Group.id)))


def count_in(db: Session, model: type, group_ids: list[int] | None) -> int:
    """Counts the rows of a model that belong to groups.

    :param db: Database session.
    :param model: Model class with a ``group_id``.
    :param group_ids: Groups to count in, ``None`` for all.
    :return: Number of rows.
    """
    query = select(func.count()).select_from(model)
    if group_ids is not None:
        query = query.where(model.group_id.in_(group_ids))
    return db.scalar(query)


def test_seed_creates_the_groups_with_a_setlist(db_session: Session, seeded: int) -> None:
    """The German groups share the pieces and get their own score sets and setlist."""
    created_groups = seeded

    assert created_groups == 3
    # And the group that keeps the books of the friends' association (#1390)
    assert count(db_session, Group) == 4
    german_ids = [group.id for group in german_groups(db_session)]
    # The concert bands also have the big score set (#904), one more piece per language
    assert count(db_session, Piece) == 12
    assert count_in(db_session, ScoreSet, german_ids) == 11
    assert count_in(db_session, ScoreSet, None) == 17
    setlist = db_session.scalars(select(Setlist).where(Setlist.name == "Jahreskonzert")).first()
    assert [row.title or row.text for row in setlist_rows(setlist)][2] == "Pause"


def test_seed_shows_the_incomplete_filter(db_session: Session, settings: Settings) -> None:
    """Each group has an incomplete score set with a comment explaining what is missing.

    The big one of the concert bands (#904) lacks one more part.
    """

    incomplete = db_session.scalars(
        select(ScoreSet).where(ScoreSet.status == ScoreSetStatus.INCOMPLETE)
    ).all()

    assert len(incomplete) == 5
    assert all(score_set.comments for score_set in incomplete)


def test_running_seed_twice_changes_nothing(db_session: Session, settings: Settings) -> None:
    """A second run finds all groups and adds nothing."""

    assert seed(db_session, settings) == 0
    assert count(db_session, ScoreSet) == 17


def test_deleting_the_club_of_the_demo_leaves_nothing_behind(
    db_session: Session,
    settings: Settings,
    module_seed: tuple[int, Path, dict[str, int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No row of any table and no file stays, whatever module it belongs to.

    The demo fills nearly every table, so a new one that the deletion forgets shows up here. Only
    the logins stay, with their own calendar link: they may be members of other clubs.
    """
    # The books of the demo have to be kept for years, this test is about what comes after that
    monkeypatch.setattr("tutti.groups.account_deletion.refusal", lambda db, account: None)
    before = module_seed[2]
    account = db_session.scalars(select(Account)).one()
    filled = {name for name, rows in rows_per_table(db_session).items() if rows > before[name]}
    assert len(filled) > 100, sorted(filled)
    assert any(path.is_file() for path in settings.data_dir.rglob("*"))
    db_session.add(Account(name="Bleibt"))
    account.state = AccountState.DELETION
    db_session.commit()

    delete_account(db_session, settings, account, account.name)

    after = rows_per_table(db_session)
    left = {name for name, rows in after.items() if rows > before[name]}
    assert left == {"users", "calendar_feeds"}
    assert not [path for path in settings.data_dir.rglob("*") if path.is_file()]


def group_named(db: Session, slug: str) -> Group:
    """Loads a seeded group by its slug.

    :param db: Database session.
    :param slug: Slug of the group.
    :return: The group.
    """
    return db.scalars(select(Group).where(Group.slug == slug)).one()


def items_named(db: Session, group: Group, name: str) -> list[InventoryItem]:
    """Loads the items of a group with a name, in the order of their inventory number.

    :param db: Database session.
    :param group: The group.
    :param name: Name of the items.
    :return: The items.
    """
    return list(
        db.scalars(
            select(InventoryItem)
            .where(InventoryItem.group_id == group.id, InventoryItem.name == name)
            .order_by(InventoryItem.number)
        )
    )


def test_seeded_score_sets_have_stored_files_and_a_status_from_the_lineup(
    db_session: Session, settings: Settings
) -> None:
    """Per group 3 sets are complete, 1 lacks Tenorhorn 2 and 1 has a lineup but no files.

    The concert bands have the big set (#904, lacks Posaune 3) on top.
    """
    store = file_store(settings)

    for group in all_groups(db_session):
        comment = MISSING_COMMENT_EN if english(group) else "Tenorhorn 2 fehlt"
        score_sets = db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == group.id)).all()
        statuses = [score_set.status for score_set in score_sets]
        big = group.slug in BIG_GROUPS
        assert statuses.count(ScoreSetStatus.COMPLETE) == 3
        assert statuses.count(ScoreSetStatus.INCOMPLETE) == (2 if big else 1)
        assert statuses.count(ScoreSetStatus.MISSING) == 1
        for score_set in score_sets:
            if score_set.status == ScoreSetStatus.MISSING:
                assert score_set.lineup
                assert not score_set.files
                continue
            assert score_set.files
            for file in score_set.files:
                key = score_file_key(group.id, score_set.id, file.stored_name)
                assert store.size(key) is not None
            if score_set.status == ScoreSetStatus.INCOMPLETE:
                big_comment = BIG_MISSING_COMMENT_EN if english(group) else "Posaune 3 fehlt"
                wanted = big_comment if len(score_set.lineup) == len(BIG_LINEUP) else comment
                assert [comment.body for comment in score_set.comments] == [wanted]


def test_the_concert_bands_have_a_big_score_set_for_the_sections(
    db_session: Session, settings: Settings
) -> None:
    """25 lineup lines in four sections (#904), one gap, nothing for the brass band."""
    for slug in ("beispielstadt", "exampleton", "musterhausen"):
        group = group_named(db_session, slug)
        big = [
            score_set
            for score_set in db_session.scalars(
                select(ScoreSet).where(ScoreSet.group_id == group.id)
            )
            if len(score_set.lineup) == len(BIG_LINEUP)
        ]
        if slug not in BIG_GROUPS:
            assert big == []
            continue
        (score_set,) = big
        overview = parts_overview(score_set, score_set.files, [])
        assert len(overview.groups) == 25 and overview.is_big
        assert [section.section.value for section in overview.sections] == [
            "partitur",
            "holz",
            "blech",
            "schlagwerk",
        ]
        assert not overview.complete
        assert [g.title for g in overview.groups if not g.gap.complete] == ["Posaune"]
        assert len(score_set.files) == 40


def test_seeded_members_have_one_instrument_and_the_first_is_notenwart(
    db_session: Session, settings: Settings
) -> None:
    """Invented members carry a ``seed:`` subject and one instrument, the first is an editor."""

    for slug, people in MEMBERS.items():
        group = group_named(db_session, slug)
        memberships = db_session.scalars(
            select(Membership)
            .join(User)
            .where(Membership.group_id == group.id, User.oidc_subject.like("seed:%"))
        ).all()
        assert len(memberships) == len(people)
        for membership in memberships:
            instruments = db_session.scalar(
                select(func.count())
                .select_from(MemberInstrument)
                .where(MemberInstrument.membership_id == membership.id)
            )
            assert instruments == 1
        first = db_session.scalars(
            select(Membership)
            .join(User)
            .where(Membership.group_id == group.id, User.oidc_subject == f"seed:{slug}:0")
        ).one()
        assert first.role == Role.EDITOR
        assert all(m.role == Role.MEMBER for m in memberships if m.id != first.id)


def test_one_demo_member_has_a_personal_overview_layout(
    db_session: Session, settings: Settings
) -> None:
    """Lena Beispiel swapped two tiles and hid one (#672), nobody else customized."""

    group = group_named(db_session, "beispielstadt")
    prefs = {
        membership.user.display_name: membership.overview_prefs
        for membership in db_session.scalars(
            select(Membership).where(Membership.group_id == group.id)
        )
        if membership.overview_prefs is not None
    }

    assert list(prefs) == ["Lena Beispiel"]
    assert prefs["Lena Beispiel"]["tiles"] == {"music": ["setlists", "scores"]}
    assert "areas" not in prefs["Lena Beispiel"]
    assert prefs["Lena Beispiel"]["hidden"] == ["incomplete-scores"]


def test_one_demo_member_has_a_personal_start_page(db_session: Session, settings: Settings) -> None:
    """Tom Muster has the shifts first and hides the folder (#1365), nobody else customized."""
    group = group_named(db_session, "beispielstadt")
    prefs = {
        membership.user.display_name: membership.home_prefs
        for membership in db_session.scalars(
            select(Membership).where(Membership.group_id == group.id)
        )
        if membership.home_prefs is not None
    }

    assert list(prefs) == ["Tom Muster"]
    assert prefs["Tom Muster"]["order"][:2] == ["shifts", "tasks"]
    assert prefs["Tom Muster"]["hidden"] == ["folder"]


def test_seed_records_overdue_returned_and_issued_loans(
    db_session: Session, settings: Settings
) -> None:
    """Each group has two overdue and a returned score set loan and open item loans."""

    for group in all_groups(db_session):
        band_name = "Sampletown Youth Band" if english(group) else "Jugendkapelle Musterdorf"
        loans = db_session.scalars(select(Loan).where(Loan.group_id == group.id)).all()
        sets = [
            loan
            for loan in loans
            if loan.kind == "noten.score_set" and not loan.recipient_register_person_id
        ]
        overdue = [loan for loan in sets if loan.returned_on is None]
        assert len(overdue) == 2
        assert all(loan.due_on < today() for loan in overdue)
        band = [loan for loan in overdue if loan.recipient_name == band_name]
        assert band[0].recipient_contact
        assert len([loan for loan in sets if loan.returned_on is not None]) == 1

        open_items = {
            loan.object_id
            for loan in loans
            if loan.kind == "inventar.item" and loan.returned_on is None
        }
        wanted = {
            items_named(db_session, group, text(group, name))[0].id
            for name in ("Uniformjacke", "Uniformhose", "Klarinette")
        }
        assert wanted <= open_items


def test_seeded_issued_items_show_their_facts_on_the_slip(
    db_session: Session, settings: Settings
) -> None:
    """The issued clarinet has maker, model and serial number, the uniform set sizes and cuts.

    Sizes since #422, cuts since #493.
    """

    for group in all_groups(db_session):
        names = ("Klarinette", "Uniformjacke", "Uniformhose")
        ids = [items_named(db_session, group, text(group, name))[0].id for name in names]

        found = slip_details(db_session, group.id, ids)

        assert [found[item_id] for item_id in ids] == [
            f"{text(group, 'Holzklang Muster')} KL-20 · Seriennr. HM-20417",
            f"{text(group, 'Trachten Beispiel')} · Größe 52 · Schnitt {text(group, 'Herren')}",
            f"{text(group, 'Trachten Beispiel')} · Größe 50 · Schnitt {text(group, 'Damen')}",
        ]


def test_seed_gives_the_clothing_categories_value_lists(
    db_session: Session, settings: Settings
) -> None:
    """Uniforms list sizes and colours as a closed list, head wear also takes other sizes (#485)."""

    for group in all_groups(db_session):
        by_name = {c.name: c for c in categories(db_session, group, "clothing")}
        # Keyed by the German name, so one test covers Exampleton's English categories too
        found = {
            german: by_name[text(group, german)]
            for german in ("Uniform", "Kopfbedeckung", "Vereinskleidung")
        }
        cut_options = [text(group, cut) for cut in CUT_OPTIONS]

        assert found["Uniform"].free_fields == []
        assert found["Uniform"].value_options["colour"] == [
            text(group, "Dunkelblau"),
            text(group, "Schwarz"),
        ]
        # Both categories list the default cuts, the parts carry them (#493)
        assert found["Uniform"].value_options["cut"] == cut_options
        assert found["Kopfbedeckung"].value_options["cut"] == cut_options
        jackets = items_named(db_session, group, text(group, "Uniformjacke"))
        assert {item.details.get("cut") for item in jackets} == {
            text(group, "Herren"),
            text(group, "Damen"),
        }
        assert found["Kopfbedeckung"].free_fields == ["size"]
        assert found["Kopfbedeckung"].size_options == ["55", "56", "57", "58", "59"]
        (cap, *_more) = items_named(db_session, group, text(group, "Uniformmütze"))
        assert (cap.details["size"], cap.details["cut"]) == ("57", "Unisex")
        # Clothing is more than the uniform (#494): a stock of polo shirts in its own category
        assert found["Vereinskleidung"].size_options == ["S", "M", "L", "XL", "XXL"]
        (polo,) = items_named(db_session, group, text(group, "Poloshirt"))
        assert (polo.area, polo.quantity, polo.details["size"]) == ("clothing", 12, "L")
        assert polo.category_id == found["Vereinskleidung"].id


def test_seed_gives_sound_and_light_kinds_and_intervals_of_inspection(
    db_session: Session, settings: Settings
) -> None:
    """Beschallung and Licht inspect their items (#488), the clothing categories do not."""

    for group in all_groups(db_session):
        technology = {c.name: c for c in categories(db_session, group, "technology")}
        kinds = [text(group, ELECTRICAL_CHECK), text(group, "Sichtprüfung")]
        for name in CHECKED_TECHNOLOGY:
            category = technology[text(group, name)]
            assert category.check_kinds == kinds
            assert category.check_intervals == [12, 24]
            assert category.check_interval_months == 12
        clothing = categories(db_session, group, "clothing")
        assert clothing
        for category in clothing:
            assert not category.check_kinds
            assert not category.check_intervals
            assert category.check_interval_months is None


def test_seed_has_a_half_returned_handover_for_the_receipt(
    db_session: Session, settings: Settings
) -> None:
    """The tuba is back with both states, the jacket of its handover is still out (#423)."""
    admin = make_user(db_session, "Ada Admin")
    admin.is_admin = True
    db_session.commit()

    for group in all_groups(db_session):
        tuba = items_named(db_session, group, "Tuba")[0]
        loan = db_session.scalars(select(Loan).where(Loan.object_id == tuba.id)).one()
        ctx = load_group_context(group.slug, admin, db_session)

        receipt = build_receipt(db_session, ctx, file_store(settings), loan.id)

        assert receipt.returned_by
        assert [line.label.endswith("Tuba") for line in receipt.lines] == [True]
        assert receipt.lines[0].condition_out
        assert receipt.lines[0].condition_in
        assert [
            line.label.endswith(text(group, "Uniformjacke")) for line in receipt.open_lines
        ] == [True]
        assert not receipt.complete


def test_seed_has_a_uniform_handed_over_in_one_go(db_session: Session, settings: Settings) -> None:
    """Jacket, trousers and cap went to one member on one day, each with its state (#435)."""
    admin = make_user(db_session, "Ada Admin")
    admin.is_admin = True
    db_session.commit()

    for group in all_groups(db_session):
        cap = items_named(db_session, group, text(group, "Uniformmütze"))[0]
        loan = db_session.scalars(select(Loan).where(Loan.object_id == cap.id)).one()
        ctx = load_group_context(group.slug, admin, db_session)

        handover = open_handover(db_session, ctx, loan)

        names = {
            item.name: item.id
            for item in db_session.scalars(
                select(InventoryItem).where(InventoryItem.id.in_([h.object_id for h in handover]))
            )
        }
        assert set(names) == {
            text(group, name) for name in ("Uniformjacke", "Uniformhose", "Uniformmütze")
        }
        assert len({entry.condition_out for entry in handover}) == 3
        assert {entry.recipient_membership_id for entry in handover} == {
            loan.recipient_membership_id
        }


def test_seed_fills_the_overview_by_person(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """A member has scores and items with one overdue, the band has a contact (#433)."""
    admin = make_user(db_session, "Ada Admin")
    admin.is_admin = True
    db_session.commit()

    for group in all_groups(db_session):
        ctx = load_group_context(group.slug, admin, db_session)
        rows, _total = recipients(db_session, ctx)

        both = [row for row in rows if row.recipient.membership_id and row.open >= 2]
        assert any(row.overdue for row in both)
        member = next(row for row in both if row.overdue)
        sections, _count = person_loans(db_session, ctx, member.recipient)
        assert {section.kind.key for section in sections} == {
            "noten.score_set",
            ITEM_LOAN_KIND.key,
        }
        assert any(
            row.recipient.membership_id is None and row.recipient.contact and row.overdue
            for row in rows
        )

    log_in(client, admin, settings)
    assert client.get("/g/beispielstadt/loans/people").status_code == 200


def test_seed_gives_beispielstadt_loan_terms_for_instruments_and_clothing(
    db_session: Session, settings: Settings
) -> None:
    """Beispielstadt has invented terms with headings, the issued items' slips print them (#419)."""

    groups = {group.slug: group for group in german_groups(db_session)}
    terms = terms_for(db_session, groups["beispielstadt"])
    assert sorted(terms) == ["inventar.clothing", "inventar.instrument"]
    for terms_text in terms.values():
        assert terms_text.startswith("# ")
        assert "\n\n# " in terms_text
    assert terms_for(db_session, groups["musterhausen"]) == {}
    group = groups["beispielstadt"]
    ids = [items_named(db_session, group, name)[0].id for name in ("Klarinette", "Uniformjacke")]
    assert [label for label, _text in slip_terms(db_session, group, ITEM_LOAN_KIND, ids)] == [
        "Instrumente",
        "Bekleidung",
    ]


def test_seed_confirms_the_uniform_set_and_leaves_the_clarinet_open(
    db_session: Session, settings: Settings
) -> None:
    """The uniform set is confirmed in the app, with the terms where the group has any (#421)."""

    groups = {group.slug: group for group in all_groups(db_session)}
    for slug, terms in (
        ("beispielstadt", CLOTHING_TERMS.strip()),
        ("musterhausen", None),
        ("exampleton", CLOTHING_TERMS_EN.strip()),
    ):
        group = groups[slug]
        loans = {
            loan.object_id: loan
            for loan in db_session.scalars(
                select(Loan).where(Loan.group_id == group.id, Loan.returned_on.is_(None))
            )
        }
        for name in ("Uniformjacke", "Uniformhose"):
            loan = loans[items_named(db_session, group, text(group, name))[0].id]
            assert loan.confirmed_at is not None
            assert loan.confirmed_terms == terms
            assert db_session.scalar(
                select(ObjectEvent).where(
                    ObjectEvent.object_id == loan.object_id, ObjectEvent.event == "confirmed"
                )
            )
        clarinet = loans[items_named(db_session, group, text(group, "Klarinette"))[0].id]
        assert clarinet.confirmed_at is None


def test_seed_has_an_open_damage_report_with_photo_in_beispielstadt(
    db_session: Session, settings: Settings
) -> None:
    """The member with the clarinet reported damage with a photo in Beispielstadt only (#425)."""

    groups = {group.slug: group for group in german_groups(db_session)}
    group = groups["beispielstadt"]
    clarinet = items_named(db_session, group, "Klarinette")[0]
    loan = db_session.scalars(
        select(Loan).where(Loan.object_id == clarinet.id, Loan.returned_on.is_(None))
    ).one()
    record = db_session.scalars(
        select(InventoryMaintenance).where(
            InventoryMaintenance.report_kind.is_not(None),
            InventoryMaintenance.group_id.in_([g.id for g in groups.values()]),
        )
    ).one()
    assert record.item_id == clarinet.id
    assert record.group_id == group.id
    assert record.report_kind == ReportKind.DAMAGE
    assert record.status == MaintenanceStatus.OPEN
    assert record.kind == MaintenanceKind.REPAIR
    assert record.reported_by_membership_id == loan.recipient_membership_id
    photo = db_session.scalars(
        select(InventoryAttachment).where(InventoryAttachment.maintenance_id == record.id)
    ).one()
    assert photo.kind == AttachmentKind.PHOTO
    assert not photo.is_cover
    assert file_store(settings).size(file_key(photo)) == photo.size_bytes
    assert db_session.scalar(
        select(ObjectEvent).where(
            ObjectEvent.object_id == clarinet.id, ObjectEvent.event == "damage_reported"
        )
    )


def test_seed_lets_members_with_issued_items_open_their_equipment(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """Members with issued items hold "Ausrüstung", which survives the next start (#421)."""
    sync_standard_roles(db_session)
    db_session.commit()

    group = group_named(db_session, "beispielstadt")
    recipients = set(
        db_session.scalars(
            select(Loan.recipient_membership_id).where(
                Loan.group_id == group.id,
                Loan.kind == ITEM_LOAN_KIND.key,
                Loan.returned_on.is_(None),
                Loan.recipient_membership_id.is_not(None),
            )
        )
    )
    members = db_session.scalars(select(Membership).where(Membership.group_id == group.id)).all()
    holders = {
        member.id
        for member in members
        for role in member.roles
        if role.name == EQUIPMENT_ROLE and role.permission_keys == {"inventar.eigene"}
    }
    jacket = items_named(db_session, group, "Uniformjacke")[0]
    wearer = db_session.scalars(
        select(Membership)
        .join(Loan, Loan.recipient_membership_id == Membership.id)
        .where(Loan.object_id == jacket.id, Loan.returned_on.is_(None))
    ).one()
    log_in(client, wearer.user, settings)

    page = client.get("/g/beispielstadt/inventory/mine")

    assert recipients and holders == recipients
    assert page.status_code == 200
    assert "Uniformjacke" in page.text


def test_seed_prints_lines_to_sign_in_beispielstadt_only(
    db_session: Session, settings: Settings
) -> None:
    """Beispielstadt and Exampleton sign their slips with the guardian line, Musterhausen does not
    (#420)."""

    for group in all_groups(db_session):
        wanted = group.slug in FULL_GROUPS
        assert (group.slip_signatures, group.slip_guardian_line) == (wanted, wanted)


def test_seed_stores_the_purchase_receipts(db_session: Session, settings: Settings) -> None:
    """The Ouvertüre has a stored receipt, the Tenorhorn costs and has a receipt document."""
    store = file_store(settings)

    for group in all_groups(db_session):
        # The overture is the fourth piece in both languages
        overture = (ENGLISH_PIECES if english(group) else PIECES)[3][0]
        score_set = db_session.scalars(
            select(ScoreSet)
            .join(Piece)
            .where(ScoreSet.group_id == group.id, Piece.title == overture)
        ).one()
        assert score_set.receipt_stored_name
        key = receipt_key(group.id, score_set.id, score_set.receipt_stored_name)
        assert store.size(key) is not None

        horn = items_named(db_session, group, text(group, "Tenorhorn"))[0]
        assert horn.purchase_cost is not None
        receipts = db_session.scalars(
            select(InventoryAttachment).where(
                InventoryAttachment.item_id == horn.id, InventoryAttachment.purchase_receipt
            )
        ).all()
        assert [receipt.kind for receipt in receipts] == [AttachmentKind.DOCUMENT]


def test_seed_adds_photos_with_a_cover(db_session: Session, settings: Settings) -> None:
    """Items have photos and at least one of them is the cover picture."""

    for group in all_groups(db_session):
        photos = db_session.scalars(
            select(InventoryAttachment).where(
                InventoryAttachment.group_id == group.id,
                InventoryAttachment.kind == AttachmentKind.PHOTO,
            )
        ).all()
        assert photos
        assert any(photo.is_cover for photo in photos)


def test_seed_makes_the_trousers_a_part_of_the_jacket(
    db_session: Session, settings: Settings
) -> None:
    """The first Uniformhose is a part of the first Uniformjacke of the same group."""

    for group in all_groups(db_session):
        jacket = items_named(db_session, group, text(group, "Uniformjacke"))[0]
        trousers = items_named(db_session, group, text(group, "Uniformhose"))[0]
        assert trousers.parent_id == jacket.id


def test_seed_shares_the_sound_equipment_with_the_partner_group(
    db_session: Session, settings: Settings
) -> None:
    """Beispielstadt lets Musterhausen issue the category Beschallung."""
    owner = group_named(db_session, "beispielstadt")
    recipient = group_named(db_session, "musterhausen")

    share = db_session.scalars(
        select(InventoryShare).where(
            InventoryShare.group_id == owner.id, InventoryShare.recipient_group_id == recipient.id
        )
    ).one()

    assert share.level == ShareLevel.ISSUE
    assert db_session.get(InventoryCategory, share.category_id).name == "Beschallung"


def test_seed_writes_download_history_and_weekly_snapshots(
    db_session: Session, settings: Settings
) -> None:
    """Downloads exist for many days and snapshots for today and a week ago."""

    for group in all_groups(db_session):
        days = db_session.scalar(
            select(func.count(func.distinct(UsageDaily.day))).where(
                UsageDaily.group_id == group.id, UsageDaily.metric == "downloads"
            )
        )
        assert days > 7
        snapshot_days = set(
            db_session.scalars(
                select(UsageDaily.day).where(
                    UsageDaily.group_id == group.id, UsageDaily.metric == "sets_complete"
                )
            )
        )
        assert {today(), today() - timedelta(days=7)} <= snapshot_days


def test_seed_import_job_is_done_with_found_parts(db_session: Session, settings: Settings) -> None:
    """Beispielstadt has a finished import job with recognised parts to review."""
    group = group_named(db_session, "beispielstadt")

    job = db_session.scalars(
        select(ImportJob).where(ImportJob.group_id == group.id, ImportJob.source_metadata.is_(None))
    ).one()
    parts = db_session.scalar(
        select(func.count()).select_from(ImportPart).where(ImportPart.job_id == job.id)
    )

    assert job.status == ImportJobStatus.DONE
    assert parts > 0


def test_seed_forscore_export_leaves_draft_setlist_and_jobs(
    db_session: Session, settings: Settings
) -> None:
    """The forScore export becomes a draft setlist with hints and two jobs with forScore fields."""
    group = group_named(db_session, "beispielstadt")

    setlist = db_session.scalars(
        select(Setlist).where(Setlist.group_id == group.id, Setlist.name == FORSCORE_SETLIST)
    ).one()
    texts = [entry.text for entry in sorted(setlist.entries, key=lambda e: e.position)]
    jobs = db_session.scalars(
        select(ImportJob)
        .where(ImportJob.group_id == group.id, ImportJob.source_metadata.is_not(None))
        .order_by(ImportJob.filename)
    ).all()

    assert setlist.status == SetlistStatus.PLANNED
    assert all(entry.kind == SetlistEntryKind.HEADING for entry in setlist.entries)
    assert texts == [
        "Erster Teil",
        f"{PENDING_PREFIX}Beispielmarsch Trompete 1",
        f"{PENDING_PREFIX}Polka aus Musterhausen Tenorhorn 1",
        f"{NO_PDF_PREFIX}Abendlied",
    ]
    assert [job.status for job in jobs] == [ImportJobStatus.DONE] * 2
    assert {job.setlist_id for job in jobs} == {setlist.id}
    march = jobs[0]
    assert march.suggested_title == "Beispielmarsch"
    assert march.suggested_composer == "Erika Muster"
    assert march.suggested_arranger == "Max Beispiel"
    assert march.source_metadata["musical_key"] == "Bb"
    part = db_session.scalars(select(ImportPart).where(ImportPart.job_id == march.id)).one()
    assert db_session.get(Instrument, part.instrument_id).name == "Trompete"
    assert (part.tuning, part.part) == ("B", "1")


def test_demo_user_gets_the_instrument_once_per_group(
    db_session: Session, settings: Settings
) -> None:
    """Max Mitglied plays Posaune in each of the three groups, a second call adds no more."""

    def instruments_of_max() -> list[str]:
        """Lists the instrument names of Max Mitglied's memberships.

        :return: One name per MemberInstrument row.
        """
        user = db_session.scalars(select(User).where(User.oidc_subject == "demo:mitglied")).one()
        return [
            instrument.instrument.name
            for membership in db_session.scalars(
                select(Membership).where(Membership.user_id == user.id)
            )
            for instrument in membership.instruments
        ]

    ensure_demo_users(db_session)
    assert instruments_of_max() == ["Posaune"] * 3

    ensure_demo_users(db_session)
    db_session.expire_all()
    assert instruments_of_max() == ["Posaune"] * 3


def test_the_friends_association_of_the_demo_keeps_books_of_its_own(
    db_session: Session, seeded: int
) -> None:
    """Entries, a draft and the opening balance in separate books, seen by its board (#1390)."""
    from tutti.modules.buchhaltung.audit import check_books

    group = group_named(db_session, FRIENDS_SLUG)
    entries = db_session.scalars(
        select(AccountingEntry).where(AccountingEntry.books_id == group.books_id)
    ).all()
    assert group.books_id != group.account_id == group_named(db_session, "beispielstadt").books_id
    assert group.enabled_modules == ["buchhaltung"]
    assert sorted(entry.status.value for entry in entries) == ["booked"] * 5 + ["draft"]
    assert check_books(db_session, group.books_id) is None
    ensure_demo_users(db_session)
    names = select(User.display_name).join(Membership).where(Membership.group_id == group.id)
    assert set(db_session.scalars(names)) == {
        *("Lena Beispiel", "Paul Klang", "Rita Zug"),
        "Vera Vorstand",
    }


def test_demo_newcomer_starts_the_onboarding_without_an_instrument(
    db_session: Session, settings: Settings
) -> None:
    """Nora Neu shows the onboarding (#534): no instrument, ``welcome``, kept on a second call."""
    ensure_demo_users(db_session)
    user = db_session.scalars(select(User).where(User.oidc_subject == "demo:neu")).one()
    others = db_session.scalars(
        select(User).where(User.oidc_subject.like("demo:%"), User.id != user.id)
    ).all()

    assert user.onboarding == OnboardingState.WELCOME
    assert all(other.onboarding == OnboardingState.DONE for other in others)
    memberships = db_session.scalars(select(Membership).where(Membership.user_id == user.id))
    assert all(not membership.instruments for membership in memberships)

    user.onboarding = OnboardingState.SKIPPED
    ensure_demo_users(db_session)
    assert user.onboarding == OnboardingState.SKIPPED


def test_seed_books_all_stored_files_on_the_storage_counter(
    db_session: Session, settings: Settings
) -> None:
    """Parts, receipts, photos and the import count; the counter matches what is stored."""
    account_id = db_session.scalars(select(Group.account_id)).first()

    booked = current(db_session, account_id, QuotaMetric.STORAGE)

    assert booked > 0
    assert booked == storage_total(db_session, file_store(settings), account_id)


def test_seed_freezes_the_concert_of_last_month_as_played(
    db_session: Session, settings: Settings
) -> None:
    """The past concert is played on its evening with a snapshot, the next one is planned."""

    played = db_session.scalars(select(Setlist).where(Setlist.name == "Kirchenkonzert")).all()
    planned = db_session.scalars(select(Setlist).where(Setlist.name == "Jahreskonzert")).all()

    assert len(played) == 2 and len(planned) == 2
    for setlist in played:
        assert setlist.status == SetlistStatus.PLAYED
        assert setlist.played_snapshot["rows"]
        assert setlist.played_at.date() == setlist.event_date
    assert all(setlist.event_date > today() for setlist in planned)


def test_seed_gives_the_played_concert_recordings_and_no_other_setlist(
    db_session: Session, settings: Settings
) -> None:
    """Only the concert that was played has recordings: one with a label, one without (#778)."""

    setlists = db_session.scalars(select(Setlist)).all()
    played = [setlist for setlist in setlists if setlist.status == SetlistStatus.PLAYED]

    assert played and all(len(setlist.recordings) == 2 for setlist in played)
    for setlist in played:
        assert [line["label"] is not None for line in setlist.recordings] == [True, False]
        assert all(clean_url(line["url"]) == line["url"] for line in setlist.recordings)
        assert all(".example/" in line["url"] for line in setlist.recordings)
    assert all(not s.recordings for s in setlists if s.status != SetlistStatus.PLAYED)
    assert not any(setlist.share_show_recordings for setlist in setlists)


def test_seed_creates_a_repertoire_folder_per_group(
    db_session: Session, settings: Settings
) -> None:
    """Beispielstadt sorts its folder by title per category, Musterhausen keeps its order (#408)."""

    by_slug = {
        slug: folder
        for folder, slug in db_session.execute(
            select(Setlist, Group.slug)
            .join(Group, Group.id == Setlist.group_id)
            .where(Setlist.kind == SetlistKind.REPERTOIRE, Group.slug.in_(GERMAN_SLUGS))
        )
    }
    assert set(by_slug) == {"beispielstadt", "musterhausen"}
    alphabetical = by_slug["beispielstadt"]
    assert alphabetical.sort_mode == SetlistSortMode.ALPHABETICAL
    assert alphabetical.event_date is None
    assert [row.title or row.text for row in setlist_rows(alphabetical)] == [
        "Unterhaltung",
        "Marsch der Probenmuffel",
        "Polka vom Notenständer",
        "Walzer für Blech und Holz",
        "Konzert",
        "Ouvertüre zur Hauptprobe",
        "Kirchennoten",
        "Abendlied am Dirigentenpult",
    ]
    manual = by_slug["musterhausen"]
    assert manual.sort_mode == SetlistSortMode.MANUAL
    assert [row.title or row.text for row in setlist_rows(manual)][:4] == [
        "Start",
        "Marsch der Probenmuffel",
        "Block",
        "Walzer für Blech und Holz",
    ]
    # One piece came in a week ago, the others half a year ago, for the export of new pieces
    recent = [
        entry
        for entry in manual.entries
        if entry.kind == SetlistEntryKind.PIECE and entry.added_at > utc_now() - timedelta(days=30)
    ]
    assert [entry.score_set.piece.title for entry in recent] == ["Ouvertüre zur Hauptprobe"]


def test_seed_gives_the_charts_purchases_repair_cost_and_due_days(
    db_session: Session, settings: Settings
) -> None:
    """The demo has purchases, a paid tuba repair and issued items with a due day (#373)."""

    for group in all_groups(db_session):
        costs = {
            piece_set.purchase_cost
            for piece_set in db_session.scalars(
                select(ScoreSet).where(ScoreSet.group_id == group.id)
            )
            if piece_set.purchase_cost is not None and piece_set.purchase_date is not None
        }
        assert {Decimal("89.90"), Decimal("42.00")} <= costs

        # Musterhausen borrows the speakers, the others own them
        owned = [("Klarinette", "1290.00")]
        if group.slug != "musterhausen":
            owned.append(("Aktivlautsprecher", "890.00"))
        for name, cost in owned:
            item = items_named(db_session, group, text(group, name))[0]
            assert item.purchase_cost == Decimal(cost)
            assert item.purchase_date is not None
            assert item.purchase_date <= today()

        tuba = items_named(db_session, group, "Tuba")[0]
        repair = db_session.scalars(
            select(InventoryMaintenance).where(InventoryMaintenance.item_id == tuba.id)
        ).all()
        assert Decimal("180.00") in {record.cost for record in repair}

        due_days = [
            loan.due_on
            for loan in db_session.scalars(
                select(Loan).where(
                    Loan.group_id == group.id,
                    Loan.kind == "inventar.item",
                    Loan.returned_on.is_(None),
                )
            )
        ]
        assert due_days
        assert all(day is not None and day >= today() for day in due_days)


def test_seed_gives_demo_pieces_key_time_signature_and_tempo(
    db_session: Session, settings: Settings
) -> None:
    """The march has Eb, 2/4 and 116 BPM, the choral stays without the three values."""

    march = db_session.scalars(select(Piece).where(Piece.title == "Marsch der Probenmuffel")).one()
    choral = db_session.scalars(
        select(Piece).where(Piece.title == "Abendlied am Dirigentenpult")
    ).one()

    assert (march.musical_key, march.time_signature, march.tempo_bpm) == ("Eb", "2/4", 116)
    assert (choral.musical_key, choral.time_signature, choral.tempo_bpm) == (None, None, None)


def test_seed_takes_over_a_forscore_backup(db_session: Session, settings: Settings) -> None:
    """The backup fills difficulty and keywords, keeps Tutti's tempo and drafts its setlist."""
    group = group_named(db_session, "beispielstadt")

    march = db_session.scalars(select(Piece).where(Piece.title == "Marsch der Probenmuffel")).one()
    polka = db_session.scalars(select(Piece).where(Piece.title == "Polka vom Notenständer")).one()
    setlist = db_session.scalars(
        select(Setlist).where(Setlist.group_id == group.id, Setlist.name == SYNC_SETLIST)
    ).one()
    lines = [(e.kind, e.text) for e in sorted(setlist.entries, key=lambda e: e.position)]

    assert (march.difficulty, march.tags) == ("mittel", ["Marsch", "Sommerfest"])
    # forScore says 120, Tutti keeps its 126 because nobody chose to take it
    assert (polka.difficulty, polka.tempo_bpm) == ("leicht", 126)
    assert setlist.status == SetlistStatus.PLANNED
    assert lines == [
        (SetlistEntryKind.HEADING, "Eröffnung"),
        (SetlistEntryKind.PIECE, None),
        (SetlistEntryKind.PIECE, None),
        (SetlistEntryKind.HEADING, f"{MISSING_PREFIX}{NOT_IN_STOCK}"),
    ]
    assert not db_session.scalars(select(Setlist).where(Setlist.name == "Jugendkonzert")).first()


def test_seed_gives_the_first_member_an_expired_and_a_failed_folder_export(
    db_session: Session, settings: Settings
) -> None:
    """The first member of each group has an expired done export and a failed one (#408)."""

    for slug in MEMBERS:
        group = group_named(db_session, slug)
        first = db_session.scalars(select(User).where(User.oidc_subject == f"seed:{slug}:0")).one()
        folder = db_session.scalars(
            select(Setlist).where(
                Setlist.group_id == group.id, Setlist.kind == SetlistKind.REPERTOIRE
            )
        ).one()
        rows = db_session.scalars(
            select(FolderExport).where(FolderExport.group_id == group.id)
        ).all()
        assert len(rows) == 2
        assert all(r.user_id == first.id and r.setlist_id == folder.id for r in rows)
        by_status = {r.status: r for r in rows}
        done = by_status[FolderExportStatus.DONE]
        failed = by_status[FolderExportStatus.FAILED]
        assert done.format == FolderExportFormat.PDF and done.finished_at is not None
        assert not jobs.cache_file(settings, group.id, done.format, done.cache_key).is_file()
        assert jobs.export_ready(settings, done) is False
        assert failed.message


def test_seed_issues_parts_of_the_stock_of_ties(db_session: Session, settings: Settings) -> None:
    """20 ties: 2 and 1 out to two members, one more came back already (#483)."""

    for group in all_groups(db_session):
        ties = items_named(db_session, group, text(group, "Krawatte"))[0]
        loans = db_session.scalars(select(Loan).where(Loan.object_id == ties.id)).all()

        assert ties.quantity == 20
        assert all(loan.stock for loan in loans)
        assert sorted(loan.quantity for loan in loans if loan.returned_on is None) == [1, 2]
        assert [loan.quantity for loan in loans if loan.returned_on is not None] == [1]
        assert len({loan.recipient_membership_id for loan in loans}) == 2


def test_seed_gives_score_sets_links_and_one_member_shown_recordings(
    db_session: Session, settings: Settings
) -> None:
    """Both links, only one and none appear, all valid; one member shows recordings (#530)."""

    for score_set in db_session.scalars(select(ScoreSet)).all():
        wanted = WEB_LINKS.get(score_set.piece.title, (None, None))
        assert (score_set.publisher_url, score_set.recording_url) == wanted
        for url in wanted:
            assert url is None or clean_url(url) == url
    shapes = {(p is not None, r is not None) for p, r in WEB_LINKS.values()}
    assert shapes == {(True, True), (False, True), (True, False)}
    users = db_session.scalars(select(User).where(User.oidc_subject.like("%:%"))).all()
    assert any(user.show_recordings for user in users)
    assert not all(user.show_recordings for user in users)


def test_seed_plans_the_summer_festival_in_beispielstadt(
    db_session: Session, settings: Settings
) -> None:
    """Beispielstadt plans its festival copied from last year, Musterhausen a draft (#442)."""
    from tutti.models import PlanningProject, PlanningTask, ProjectStatus

    beispielstadt = db_session.scalar(select(Group).where(Group.slug == "beispielstadt"))
    projects = {
        project.name: project
        for project in db_session.scalars(
            select(PlanningProject).where(PlanningProject.group_id == beispielstadt.id)
        )
    }
    festival = projects["Sommerfest Beispielstadt"]
    last_year = projects["Sommerfest (Vorjahr)"]
    assert festival.origin_project_id == last_year.id
    assert last_year.status == ProjectStatus.DONE
    tasks = db_session.scalars(
        select(PlanningTask).where(PlanningTask.project_id == festival.id)
    ).all()
    assert {task.status for task in tasks} >= {"open", "in_progress", "done"}
    assert any(task.assignee_membership_id is None and task.assignee_name for task in tasks)
    assert any(task.start_time is not None and task.start_time.minute == 45 for task in tasks)
    musterhausen = db_session.scalar(select(Group).where(Group.slug == "musterhausen"))
    statuses = db_session.scalars(
        select(PlanningProject.status).where(PlanningProject.group_id == musterhausen.id)
    ).all()
    assert sorted(statuses) == [ProjectStatus.CANCELLED, ProjectStatus.DRAFT, ProjectStatus.RUNNING]
    assert last_year.closed_on is not None


def test_seed_distributes_tasks_with_notes_for_my_tasks(
    db_session: Session, settings: Settings
) -> None:
    """This year's festival shows overdue, running and dropped tasks with members' notes (#444)."""
    from tutti.models import Membership, ObjectEvent, PlanningProject, PlanningTask, TaskStatus
    from tutti.modules.organisation.service import TASK_KIND

    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    tasks = db_session.scalars(
        select(PlanningTask).where(PlanningTask.project_id == festival.id)
    ).all()
    assert any(task.status == TaskStatus.DROPPED for task in tasks)
    assert any(
        task.status == TaskStatus.OPEN and task.due_on is not None and task.due_on < today()
        for task in tasks
    )
    # One member carries several open tasks, so "Meine Aufgaben" has a list to show
    busy = [
        task.assignee_membership_id
        for task in tasks
        if task.status in (TaskStatus.OPEN, TaskStatus.IN_PROGRESS) and task.assignee_membership_id
    ]
    assert max(busy.count(member) for member in busy) >= 3
    assert db_session.get(Membership, busy[0]) is not None
    notes = db_session.scalars(
        select(ObjectEvent)
        .where(
            ObjectEvent.kind == TASK_KIND,
            ObjectEvent.event == "note",
            ObjectEvent.object_id.in_([task.id for task in tasks]),
        )
        .order_by(ObjectEvent.seq)
    ).all()
    assert len(notes) >= 3
    assert all(note.actor_name for note in notes)


def test_seed_fills_the_change_log(db_session: Session, settings: Settings) -> None:
    """The newest entries of each group name people and all origins, one object is gone (#1458)."""
    from tutti.models.history import EventOrigin

    for slug, title in (("beispielstadt", "Marsch, doppelt erfasst"), ("exampleton", "March, ")):
        group = db_session.scalars(select(Group).where(Group.slug == slug)).one()
        newest = db_session.scalars(
            select(ObjectEvent)
            .where(ObjectEvent.group_id == group.id)
            .order_by(ObjectEvent.seq.desc())
            .limit(5)
        ).all()
        assert {event.origin for event in newest} == set(EventOrigin)
        assert all(event.actor_name for event in newest)
        gone = next(event for event in newest if event.event == "deleted")
        assert gone.data["title"].startswith(title)
        assert db_session.scalars(
            select(ObjectEvent).where(
                ObjectEvent.group_id == group.id,
                ObjectEvent.kind == "gruppe.settings",
                ObjectEvent.origin == EventOrigin.WEB,
            )
        ).one().data["changes"] == {
            "values": [[], ["Vitrine" if slug == "beispielstadt" else "Display cabinet"]]
        }
        older = select(ObjectEvent).where(
            ObjectEvent.group_id == group.id, ObjectEvent.origin.is_(None)
        )
        assert db_session.scalars(older.limit(1)).first() is not None


def test_seed_shows_milestones_in_every_state(db_session: Session, settings: Settings) -> None:
    """This year's festival has milestones in every state, a chain and a date hint (#445)."""
    from tutti.models import PlanningProject
    from tutti.modules.organisation.milestones import (
        EVENT_DAY_NAME,
        MilestoneState,
        project_milestones,
        task_plans,
    )
    from tutti.modules.organisation.service import tasks

    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    views = {view.name: view for view in project_milestones(db_session, festival)}
    assert views["Lageplan genehmigt"].state == MilestoneState.OVERDUE
    assert views["Lageplan genehmigt"].open_tasks
    assert views["Programm steht"].state == MilestoneState.REACHED
    assert len(views["Plakate gedruckt"].open_tasks) == 2
    assert views[EVENT_DAY_NAME].fixed
    plans = task_plans(db_session, tasks(db_session, festival))
    assert any(plan.late for plan in plans.values())


def test_seed_has_checklists_for_the_festival(db_session: Session, settings: Settings) -> None:
    """This year's festival has a packing list and the run of the day (#447)."""
    from tutti.models import PlanningProject
    from tutti.modules.organisation.checklists import checklists, items, progress_of

    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    lists = {each.name: each for each in checklists(db_session, festival)}
    assert set(lists) == {"Packliste", "Ablauf am Festtag", "Material"}
    assert lists["Packliste"].package_id is not None
    # "Material" is made from the reservations (#453) and not ticked off yet
    progress = progress_of(
        db_session, [each.id for name, each in lists.items() if name != "Material"]
    )
    assert all(0 < entry.checked < entry.total for entry in progress.values())
    run = items(db_session, lists["Ablauf am Festtag"])
    times = [item.at_time for item in run]
    assert all(times) and times == sorted(times)
    assert any(item.assignee_membership_id for item in run)
    assert any(item.assignee_membership_id is None and item.assignee_name for item in run)


def test_seed_has_notes_documents_and_contacts_for_the_festival(
    db_session: Session, settings: Settings
) -> None:
    """Last year's festival has a review, both festivals notes, files and contacts (#449)."""
    from tutti.access import GroupContext
    from tutti.models import PlanningAttachment, PlanningProject
    from tutti.modules.organisation.access import FEEDBACK
    from tutti.modules.organisation.contacts import project_links
    from tutti.modules.organisation.documents import documents
    from tutti.modules.organisation.documents import file_key as document_key
    from tutti.modules.organisation.notes import notes, project_review

    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    last_year = db_session.get(PlanningProject, festival.origin_project_id)
    group = db_session.get(Group, festival.group_id)
    review = project_review(db_session, group, last_year.id)
    assert review is not None and "# Was wir ändern" in review.text
    assert notes(db_session, last_year) and len(notes(db_session, festival)) == 2
    assert any(note.package_id for note in notes(db_session, festival))
    # Everything of the project is seen by whoever evaluates its feedback
    viewer = GroupContext(group, None, None, frozenset({FEEDBACK}))  # type: ignore[arg-type]
    files = documents(db_session, festival, viewer)
    assert {each.kind for each in files} == {AttachmentKind.DOCUMENT, AttachmentKind.PHOTO}
    assert any(each.task_id for each in files)
    store = file_store(settings)
    for each in db_session.scalars(select(PlanningAttachment)):
        assert store.size(document_key(each)) == each.size_bytes
    roles = {row.link.role for row in project_links(db_session, festival)}
    assert {"Liefert Getränke", "Festzelt", "Grillgut"} <= roles
    assert len(project_links(db_session, last_year)) == 3


def test_seed_has_feedback_in_every_state_for_the_festival(
    db_session: Session, settings: Settings
) -> None:
    """Last year's festival has feedback in every status, phase and category, merged entries, a
    photo and one entry taken into the template; this year's has fresh ones at a shift (#620).
    """
    from tutti.models import (
        FeedbackCategory,
        FeedbackPhase,
        FeedbackStatus,
        PlanningAttachment,
        PlanningFeedback,
        PlanningProject,
        PlanningTemplate,
        PlanningTemplateTask,
    )

    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    last_year = db_session.get(PlanningProject, festival.origin_project_id)
    entries = list(
        db_session.scalars(
            select(PlanningFeedback).where(PlanningFeedback.project_id == last_year.id)
        )
    )
    assert {each.status for each in entries} == set(FeedbackStatus)
    assert {each.phase for each in entries} == set(FeedbackPhase)
    assert {each.category for each in entries} == {*FeedbackCategory, None}
    assert len({each.author_id for each in entries}) >= 3
    assert sum(1 for each in entries if each.merged_into_id) == 2
    assert any(each.package_id for each in entries) and any(each.task_id for each in entries)
    applied = [each for each in entries if each.applied_template_id]
    assert len(applied) == 1 and applied[0].status == FeedbackStatus.DONE
    template = db_session.get(PlanningTemplate, applied[0].applied_template_id)
    assert template.id == festival.origin_template_id
    assert db_session.scalar(
        select(PlanningAttachment).where(PlanningAttachment.feedback_id.is_not(None))
    )
    fresh = list(
        db_session.scalars(
            select(PlanningFeedback).where(PlanningFeedback.project_id == festival.id)
        )
    )
    assert {each.phase for each in fresh} == {FeedbackPhase.BEFORE}
    assert any(each.shift_id for each in fresh)
    origins = db_session.scalars(
        select(PlanningTemplateTask.origin).where(PlanningTemplateTask.template_id == template.id)
    )
    assert last_year.name in set(origins)


def test_shift_plan_pdf_of_the_demo_has_a_page_per_day(
    db_session: Session, settings: Settings
) -> None:
    """Every day of the demo festival fits one A4 page, the full evening included (#606)."""
    import pymupdf

    from tutti.models import PlanningProject
    from tutti.modules.organisation.shift_pdf import MIN_SIZE, render_shift_plan
    from tutti.modules.organisation.shifts import shift_plan

    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    group = db_session.get(Group, festival.group_id)
    plan = shift_plan(db_session, group, festival)
    grids = [plan.grid(day) for day in plan.days]
    full = max(grids, key=lambda grid: len(grid.areas))
    names = {
        entry.name
        for _slot, cells in full.rows
        for views in cells.values()
        for view in views
        for entry in view.entries
    }

    data = render_shift_plan(grids, festival.name, group.name, festival.event_starts_on)

    document = pymupdf.open(stream=data, filetype="pdf")
    assert document.page_count == len(plan.days)
    assert len(full.areas) == 8 and len(names) >= 35
    sizes = [
        span["size"]
        for page in document
        for block in page.get_text("dict")["blocks"]
        for line in block.get("lines", [])
        for span in line["spans"]
    ]
    assert min(sizes) >= MIN_SIZE - 0.01


def test_red_bars_of_the_demo_are_the_shifts_with_open_places(
    db_session: Session, settings: Settings
) -> None:
    """The working copy of the demo festival: a red bar per shift with open places, yellow people,
    still a page per day (#614)."""
    import pymupdf

    from tests.test_shift_pdf import bars
    from tutti.models import PlanningProject
    from tutti.modules.organisation.helpers import asked_people
    from tutti.modules.organisation.shift_pdf import (
        GAP_RGB,
        UNASKED_RGB,
        PlanMarks,
        render_shift_plan,
    )
    from tutti.modules.organisation.shifts import shift_plan

    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    group = db_session.get(Group, festival.group_id)
    plan = shift_plan(db_session, group, festival)
    marks = PlanMarks(gaps=True, asked=asked_people(db_session, festival))

    data = render_shift_plan(
        [plan.grid(day) for day in plan.days],
        festival.name,
        group.name,
        festival.event_starts_on,
        marks=marks,
    )

    document = pymupdf.open(stream=data, filetype="pdf")
    assert document.page_count == len(plan.days)
    open_shifts = sum(1 for view in plan.views if view.figures.open)
    assert open_shifts >= 3
    assert sum(bars(page, GAP_RGB) for page in document) == open_shifts
    unasked = sum(1 for view in plan.views for entry in view.entries if marks.unasked(entry))
    assert unasked >= 3
    assert sum(bars(page, UNASKED_RGB) for page in document) >= unasked


def test_seed_has_helpers_and_requests_for_the_festival(
    db_session: Session, settings: Settings
) -> None:
    """Every circle, a linked member, an archived and a stale person, both request lists (#542)."""
    from tutti.models import PlanningPerson, PlanningProject, RequestStatus
    from tutti.modules.organisation.helpers import PeopleFilter, people, project_requests

    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    group = db_session.get(Group, festival.group_id)
    persons = list(db_session.scalars(select(PlanningPerson)))
    assert {each.circle for each in persons} >= {"Aktiv", "Passiv", "Extern"}
    assert any(each.membership_id for each in persons)
    assert any(each.archived for each in persons)
    assert [row.name for row in people(db_session, group, PeopleFilter(stale=True))] == [
        "Fritz Vergessen"
    ]
    current = project_requests(db_session, group, festival)
    last_year = project_requests(
        db_session, group, db_session.get(PlanningProject, festival.origin_project_id)
    )
    assert {row.request.status for row in current} == set(RequestStatus)
    assert {row.request.status for row in last_year} >= {RequestStatus.YES, RequestStatus.NO}
    assert any(row.previous is not None for row in current)
    assert any(row.request.wishes for row in current) and any(row.request.note for row in current)


def test_seed_has_a_shift_plan_for_the_festival(db_session: Session, settings: Settings) -> None:
    """Set-up, three days, tear-down, eight areas and every state of a place (#541, #606)."""
    from tutti.models import PlanningProject, ShiftDayKind
    from tutti.modules.organisation.helpers import project_requests
    from tutti.modules.organisation.shifts import people_duties, plan_people, shift_plan

    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    group = db_session.get(Group, festival.group_id)
    plan = shift_plan(db_session, group, festival)
    assert [day.kind for day in plan.days] == [
        ShiftDayKind.SETUP,
        ShiftDayKind.EVENT,
        ShiftDayKind.EVENT,
        ShiftDayKind.EVENT,
        ShiftDayKind.TEARDOWN,
    ]
    assert len(plan.areas) == 8
    figures = plan.figures
    assert figures.firm and figures.tentative and figures.placeholders and figures.open
    assert any(view.shift.until_close for view in plan.views)
    assert any(entry.own_time for view in plan.views for entry in view.entries)
    assert {entry.role.kind.value for entry in plan.roles} == {"lead", "first", "last"}
    assert any(row.overlaps for row in people_duties(plan))
    # One helper is needed in another project at the same time (#1182)
    [found] = plan_people(db_session, group, festival).elsewhere.values()
    assert [duty.project_name for duty in found] == ["Ständchen im Stadtpark"]
    mismatches = {row.mismatch for row in project_requests(db_session, group, festival)}
    assert {"not_promised", "more_than_promised"} <= mismatches


def test_seed_shift_days_lie_in_the_event_period(db_session: Session) -> None:
    """Every shift day of every seeded project lies in its event period (#623).

    Set-up and tear-down may lie one day before and after the event days, nothing further away.
    """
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


def test_seed_has_a_list_to_bring_for_the_festival(db_session: Session, settings: Settings) -> None:
    """Missing cakes, surplus, no target, hints, unsure, free and deleted names (#544)."""
    from tutti.models import PlanningProject
    from tutti.modules.organisation.bring import bring_list, last_year

    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    group = db_session.get(Group, festival.group_id)
    current = bring_list(db_session, group, festival)
    views = current.views
    assert {view.category.name for view in views} == {"Kuchen", "Salat", "Fingerfood"}
    assert any(view.figures.missing for view in views)
    assert any(view.figures.surplus for view in views)
    assert any(view.category.needed == 0 for view in views)
    entries = [entry for view in views for entry in view.entries]
    assert {entry.kind for entry in entries} == {"person", "free", "deleted"}
    assert any(entry.pledge.tentative for entry in entries)
    assert {"glutenfrei", "für Kinder"} <= {entry.pledge.hint for entry in entries}
    before = last_year(db_session, group, current)
    assert before is not None and before.matches


def test_seed_has_templates_and_the_festival_planned_from_one(
    db_session: Session, settings: Settings
) -> None:
    """Last year's festival became "Sommerfest", this year's names it; a second template (#448)."""
    from tutti.models import PlanningProject, PlanningTemplate
    from tutti.modules.organisation.blueprint import read_template
    from tutti.modules.organisation.plan_templates import last_project_of, suggest_people

    german_ids = [group.id for group in german_groups(db_session)]
    templates = {
        each.name: each
        for each in db_session.scalars(
            select(PlanningTemplate).where(PlanningTemplate.group_id.in_(german_ids))
        )
    }
    assert set(templates) == {"Sommerfest", "Frühjahrskonzert"}
    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    summer = templates["Sommerfest"]
    assert festival.origin_template_id == summer.id
    assert summer.source_project_id == festival.origin_project_id
    plan = read_template(db_session, summer)
    assert plan.lead_role == "Vorsitz" and "Getränkewart" in plan.roles()
    assert plan.tasks and plan.milestones and plan.packages
    # The festival of last year names a person for the functions, so the preview suggests them
    suggested = suggest_people(db_session, last_project_of(db_session, summer), plan.roles())
    assert suggested
    concert = read_template(db_session, templates["Frühjahrskonzert"])
    assert any(task.depends_on for task in concert.tasks)


def test_seed_reserves_material_and_links_a_setlist_for_the_festival(
    db_session: Session, settings: Settings
) -> None:
    """The festival reserves drum, tuba and cable, has "Material" and the setlist (#453)."""
    from dataclasses import replace

    from tutti.access import load_group_context
    from tutti.clock import today
    from tutti.loans.reservations import ReservedError
    from tutti.loans.service import issue_loan, loan_kind_for
    from tutti.models import PlanningChecklist, PlanningProject
    from tutti.modules import all_permissions
    from tutti.modules.organisation.module_links import reference_rows, reservation_rows

    group = group_named(db_session, "beispielstadt")
    festival = db_session.scalar(
        select(PlanningProject).where(PlanningProject.name == "Sommerfest Beispielstadt")
    )
    editor = db_session.scalars(
        select(User).where(User.oidc_subject == "seed:beispielstadt:0")
    ).one()
    # The demo member holds only the level of a Notenwart; read and issue as the board would
    ctx = replace(
        load_group_context(group.slug, editor, db_session),
        permissions=frozenset(each.key for each in all_permissions()),
    )
    rows = {row.label.split(" ", 1)[1]: row for row in reservation_rows(db_session, ctx, festival)}
    assert set(rows) == {"Große Trommel", "Tuba", "Lautsprecherkabel"}
    assert rows["Lautsprecherkabel"].reservation.quantity == 20
    assert rows["Tuba"].problem
    assert db_session.scalar(
        select(PlanningChecklist).where(
            PlanningChecklist.project_id == festival.id, PlanningChecklist.name == "Material"
        )
    )
    [linked] = reference_rows(db_session, ctx, festival)
    assert linked.target is not None and linked.target.label == "Jahreskonzert"
    drum = rows["Große Trommel"].reservation
    # Out until the last day of the festival: refused with the project
    with pytest.raises(ReservedError, match="Sommerfest Beispielstadt"):
        issue_loan(
            db_session,
            ctx,
            loan_kind_for(ctx, "inventar.item"),
            drum.object_id,
            recipient="Paul Gast",
            issued_on=today(),
            due_on=drum.ends_on,
        )


def test_seed_fills_the_figures_and_charts_of_the_organisation_start_page(
    db_session: Session, settings: Settings
) -> None:
    """Beispielstadt has overdue tasks, coming milestones and finished tasks in several months
    (#450), so the start page and the statistics show every figure and both charts."""
    from tutti.modules.organisation import stats as org_stats

    group = db_session.scalar(select(Group).where(Group.slug == "beispielstadt"))

    values = org_stats.counts(db_session, group)
    assert values["organisation.projects_open"] >= 1
    assert values["organisation.tasks_overdue"] >= 1
    assert values["organisation.milestones_next"] >= 1
    charts = org_stats.overview_charts(db_session, group, lambda _permission: True)
    due, done = (chart.series[0].values for chart in charts)
    assert due[0] >= 1 and sum(due) > due[0]
    assert sum(1 for value in done if value) >= 2


# Exampleton, the English demo group (#576)

# German words that must not show up in the names of Exampleton's data
GERMAN_WORDS = (
    "Sommerfest",
    "Klarinette",
    "Uniformjacke",
    "Beschallung",
    "Frühjahrskonzert",
    "Leihbedingungen",
    "Jahreskonzert",
    "Ausrüstung",
    "Lautsprecher",
    "Notenständer",
    "Vorsitz",
    "Getränke",
)


def exampleton(db: Session) -> Group:
    """Loads the English demo group.

    :param db: Database session.
    :return: Exampleton.
    """
    return group_named(db, "exampleton")


def test_seed_creates_exampleton_with_every_module(db_session: Session, settings: Settings) -> None:
    """The English group shows every module; the accounting runs in Beispielstadt (#691)."""
    from tutti.modules import MODULES

    group = exampleton(db_session)

    assert group.name == "Exampleton Community Band"
    assert sorted(group.enabled_modules) == sorted(
        module.key for module in MODULES if not module.single_group
    )
    assert len(group.enabled_modules) > 1


def test_seed_has_a_purchase_in_every_state_of_the_books(db_session: Session, seeded: int) -> None:
    """Booked, changed after booking, rejected and waiting, one of them with its payment (#697)."""
    from tutti.modules.buchhaltung.proposal_list import payments

    rows = db_session.scalars(select(AccountingProposal)).all()
    states = {row.status: row for row in rows}
    assert set(states) == set(ProposalStatus)
    assert states[ProposalStatus.ACCEPTED].document_id is not None
    waiting = [row for row in rows if row.status == ProposalStatus.OPEN]
    assert payments(db_session, waiting[0].account_id, waiting)


def test_the_reports_of_the_seeded_years_add_up(db_session: Session, seeded: int) -> None:
    """Both reports agree with every booked entry and the balances of the years (#703).

    Early in a year the entries of the last weeks reach back over new year, the open year before
    then holds them and the new one hardly any (#1286).
    """
    from tutti.modules.buchhaltung.annual_report import annual_report
    from tutti.modules.buchhaltung.sphere_report import sphere_report
    from tutti.modules.buchhaltung.years import closing_balances, opening_balances
    from tutti.seed.buchhaltung import FIRST_DAY

    sign = {EntryDirection.IN: 1, EntryDirection.OUT: -1, EntryDirection.TRANSFER: 0}
    years = db_session.scalars(
        select(AccountingFiscalYear)
        .where(AccountingFiscalYear.books_id == default_account(db_session).id)
        .order_by(AccountingFiscalYear.starts_on)
    ).all()
    open_years = sorted({(today() - timedelta(days=FIRST_DAY)).year, today().year})
    assert [year.starts_on.year for year in years] == [open_years[0] - 1, *open_years]
    assert [year.status for year in years] == [
        FiscalYearStatus.CLOSED,
        *[FiscalYearStatus.OPEN] * len(open_years),
    ]
    reports, counts = [], []
    for year in years:
        entries = db_session.scalars(
            select(AccountingEntry).where(
                AccountingEntry.fiscal_year_id == year.id,
                AccountingEntry.status == EntryStatus.BOOKED,
            )
        ).all()
        counts.append(len(entries))
        moved = sum(sign[entry.direction] * entry.amount for entry in entries)
        report, areas = annual_report(db_session, year), sphere_report(db_session, year)
        assert report.result + report.transit == areas.result + areas.transit == moved
        assert report.opening + moved == report.closing
        balances = closing_balances(db_session, year)
        assert all(row.closing == balances.get(row.money.id, 0) for row in report.money)
        assert (report.income.amount, report.expenses.amount) == (areas.income, areas.expenses)
        centers = [(row.income, row.expenses) for row in report.centers]
        assert tuple(map(sum, zip(*centers, strict=True))) == (areas.income, areas.expenses)
        reports.append(report)
    assert counts[0] > 10 and sum(counts[1:]) > 10
    assert sum(opening_balances(db_session, years[0]).values()) == reports[0].opening
    for earlier, later in pairwise(reports):
        assert (later.opening, later.previous_result) == (earlier.closing, earlier.result)


def test_seed_gives_exampleton_members_with_english_names(
    db_session: Session, settings: Settings
) -> None:
    """Exampleton's members are the invented English ones, the first is an editor."""
    group = exampleton(db_session)

    memberships = db_session.scalars(
        select(Membership)
        .join(User)
        .where(Membership.group_id == group.id, User.oidc_subject.like("seed:%"))
    ).all()

    names = {membership.user.display_name for membership in memberships}
    assert names == {person.name for person in MEMBERS["exampleton"]}
    assert "Claire Sample" in names
    assert not names & {person.name for person in MEMBERS["beispielstadt"]}
    first = db_session.scalars(
        select(Membership).join(User).where(User.oidc_subject == "seed:exampleton:0")
    ).one()
    assert first.role == Role.EDITOR


def test_seed_gives_exampleton_english_pieces_and_setlists(
    db_session: Session, settings: Settings
) -> None:
    """Exampleton has English score sets, an upcoming and a played setlist and a folder."""
    group = exampleton(db_session)

    score_sets = db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == group.id)).all()
    titles = {score_set.piece.title for score_set in score_sets}
    setlists = {
        each.name: each
        for each in db_session.scalars(select(Setlist).where(Setlist.group_id == group.id))
    }

    assert len(score_sets) == 6
    assert "March of the Rehearsal Rascals" in titles
    assert "Grand Festival Overture" in titles
    assert "Marsch der Probenmuffel" not in titles
    assert {"Annual Concert", "Church Concert"} <= set(setlists)
    annual = setlists["Annual Concert"]
    assert [row.title or row.text for row in setlist_rows(annual)][2] == "Intermission"
    assert any(each.kind == SetlistKind.REPERTOIRE for each in setlists.values())
    incomplete = [s for s in score_sets if s.status == ScoreSetStatus.INCOMPLETE]
    assert sorted(c.body for s in incomplete for c in s.comments) == [
        "Tenor horn 2 is missing",
        "Trombone 3 is missing",
    ]
    assert db_session.scalar(
        select(Setlist).where(Setlist.group_id == group.id, Setlist.name == TEXTS_EN.setlist)
    )


def test_seed_gives_exampleton_an_inventory_in_english(
    db_session: Session, settings: Settings
) -> None:
    """Items, default categories, locations and shops of Exampleton are English."""
    group = exampleton(db_session)

    names = set(
        db_session.scalars(select(InventoryItem.name).where(InventoryItem.group_id == group.id))
    )
    category_names = set(
        db_session.scalars(
            select(InventoryCategory.name).where(InventoryCategory.group_id == group.id)
        )
    )

    assert {"Clarinet", "Uniform jacket", "Uniform trousers", "Tuba", "Tie"} <= names
    assert not names & {"Klarinette", "Uniformjacke", "Uniformhose", "Krawatte"}
    assert {"Brass instrument", "Woodwind instrument", "Uniform", "Sound", "Lighting"} <= (
        category_names
    )
    assert not category_names & {"Blechblasinstrument", "Beschallung", "Licht", "Kopfbedeckung"}
    assert not items_named(db_session, group, "Klarinette")
    (clarinet,) = items_named(db_session, group, "Clarinet")
    assert clarinet.name == "Clarinet"
    assert db_session.scalar(
        select(Loan).where(Loan.object_id == clarinet.id, Loan.returned_on.is_(None))
    )


def test_seed_gives_exampleton_english_loan_terms_and_the_equipment_role(
    db_session: Session, settings: Settings
) -> None:
    """The terms are English, the slips print them, holders of issued items get "Equipment"."""
    group = exampleton(db_session)

    terms = terms_for(db_session, group)
    ids = [items_named(db_session, group, name)[0].id for name in ("Clarinet", "Uniform jacket")]
    labels = [label for label, _text in slip_terms(db_session, group, ITEM_LOAN_KIND, ids)]
    holders = {
        role.name
        for member in db_session.scalars(select(Membership).where(Membership.group_id == group.id))
        for role in member.roles
        if role.permission_keys == {"inventar.eigene"}
    }

    assert sorted(terms) == ["inventar.clothing", "inventar.instrument"]
    assert terms["inventar.instrument"].startswith("# Use")
    assert "Exampleton Community Band" in terms["inventar.instrument"]
    assert "Leihbedingungen" not in " ".join(terms.values())
    assert len(labels) == 2
    assert holders == {"Equipment"}


def test_seed_has_an_open_damage_report_in_exampleton(
    db_session: Session, settings: Settings
) -> None:
    """The member with the clarinet reported damage with a photo, in English, still open."""
    group = exampleton(db_session)
    (clarinet,) = items_named(db_session, group, "Clarinet")

    record = db_session.scalars(
        select(InventoryMaintenance).where(
            InventoryMaintenance.group_id == group.id,
            InventoryMaintenance.report_kind.is_not(None),
        )
    ).one()
    photo = db_session.scalars(
        select(InventoryAttachment).where(InventoryAttachment.maintenance_id == record.id)
    ).one()

    assert record.item_id == clarinet.id
    assert record.report_kind == ReportKind.DAMAGE
    assert record.status == MaintenanceStatus.OPEN
    assert photo.kind == AttachmentKind.PHOTO
    assert photo.filename == "clarinet-key.jpg"
    assert file_store(settings).size(file_key(photo)) == photo.size_bytes
    assert "E-flat key" in record.description


def test_seed_plans_the_summer_fair_in_exampleton(db_session: Session, settings: Settings) -> None:
    """Exampleton plans its "Summer Fair" copied from last year, with English templates."""
    from tutti.models import PlanningProject, PlanningTask, PlanningTemplate, ProjectStatus

    group = exampleton(db_session)
    projects = {
        project.name: project
        for project in db_session.scalars(
            select(PlanningProject).where(PlanningProject.group_id == group.id)
        )
    }
    fair = projects["Summer Fair Exampleton"]
    last_year = projects["Summer Fair (last year)"]
    tasks = db_session.scalars(select(PlanningTask).where(PlanningTask.project_id == fair.id)).all()
    templates = {
        each.name
        for each in db_session.scalars(
            select(PlanningTemplate).where(PlanningTemplate.group_id == group.id)
        )
    }

    assert fair.origin_project_id == last_year.id
    assert last_year.status == ProjectStatus.DONE
    assert {task.status for task in tasks} >= {"open", "in_progress", "done"}
    assert "Register the bar with the town council" in {task.title for task in tasks}
    assert "Summer Fair" in templates
    assert "Sommerfest Beispielstadt" not in projects


def test_seed_import_job_of_exampleton_is_done_with_found_parts(
    db_session: Session, settings: Settings
) -> None:
    """Exampleton has a finished import job with recognised parts, titled in English."""
    group = exampleton(db_session)

    job = db_session.scalars(
        select(ImportJob).where(ImportJob.group_id == group.id, ImportJob.source_metadata.is_(None))
    ).one()
    parts = db_session.scalar(
        select(func.count()).select_from(ImportPart).where(ImportPart.job_id == job.id)
    )

    assert job.status == ImportJobStatus.DONE
    assert parts > 0
    assert job.filename == IMPORT_FILE_EN


def test_seed_leaves_no_german_names_in_exampleton(db_session: Session, settings: Settings) -> None:
    """Typical German words appear in no name of Exampleton's data; the instrument list is
    excluded, the interface translates it."""
    from tutti.models import PlanningProject, PlanningTemplate

    group = exampleton(db_session)
    in_group = {
        "project": select(PlanningProject.name).where(PlanningProject.group_id == group.id),
        "item": select(InventoryItem.name).where(InventoryItem.group_id == group.id),
        "category": select(InventoryCategory.name).where(InventoryCategory.group_id == group.id),
        "setlist": select(Setlist.name).where(Setlist.group_id == group.id),
        "score set": select(Piece.title)
        .join(ScoreSet, ScoreSet.piece_id == Piece.id)
        .where(ScoreSet.group_id == group.id),
        "template": select(PlanningTemplate.name).where(PlanningTemplate.group_id == group.id),
    }

    for kind, query in in_group.items():
        names = list(db_session.scalars(query))
        assert names, kind
        for name in names:
            for word in GERMAN_WORDS:
                assert word.lower() not in name.lower(), (kind, name, word)


# Rows the core writes in German for every group, translated on display or out of the seed's hands:
# the history (``object_events``), the role log, the standard roles (named by key on the page) and
# the usage counters
CORE_TABLES = frozenset({"object_events", "role_audit_log", "roles", "role_permissions"})
# Columns holding codes rather than words: tunings are German note names ("Es"), the status text
# of an import is translated on display
CODE_COLUMNS = frozenset({("score_set_lineup", "tuning"), ("member_instruments", "tuning")}) | {
    ("import_parts", "tuning"),
    ("import_jobs", "message"),
}
# Hint lines the core writes into setlists (forScore import and comparison), not seed text
CORE_PREFIXES = (PENDING_PREFIX, NO_PDF_PREFIX, MISSING_PREFIX)
# Whole German words that give away a German free text
GERMAN_TEXT = re.compile(
    r"[äöüÄÖÜß]|\b(und|der|die|das|mit|für|nicht|fehlt|ist|im|vom|zum|bei|Seite|Rechnung"
    r"|Schrank|Fach|Probe|Stück|Beispieldaten|Tenorhorn|Posaune|Trompete)\b"
)


def flat_strings(value: object) -> list[str]:
    """Collects the strings of a column value, also inside JSON lists and objects (their values).

    :param value: Value of a column.
    :return: The strings in it.
    """
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [found for each in value.values() for found in flat_strings(each)]
    if isinstance(value, list):
        return [found for each in value for found in flat_strings(each)]
    return []


def texts_of_group(db: Session, group: Group) -> list[tuple[str, str, str]]:
    """Collects every text a group's rows hold, following foreign keys from the group outwards.

    A row belongs to the group when it points to the group or to a row that belongs to it, e.g.
    a task through its package and project. So comments, notes, contacts, shift areas, value
    lists and whatever a new module adds are checked without naming them here.

    :param db: Database session.
    :param group: The group.
    :return: Table, column and text of each string, also those inside JSON columns.
    """
    owned: dict[str, set] = {"groups": {group.id}}
    found: dict[str, list[tuple[str, str, str]]] = {}
    # Each round reaches one foreign key further; no chain of the schema is longer than this
    for _round in range(8):
        before = sum(len(ids) for ids in owned.values())
        for table in Base.metadata.sorted_tables:
            if table.name == "groups" or table.name in CORE_TABLES:
                continue
            links = [
                key.parent.in_(owned[key.column.table.name])
                for key in table.foreign_keys
                if key.column.name == "id" and owned.get(key.column.table.name)
            ]
            if not links:
                continue
            rows = db.execute(select(table).where(or_(*links))).mappings().all()
            if "id" in table.c:
                owned[table.name] = {row["id"] for row in rows}
            columns = [
                column.name
                for column in table.c
                if isinstance(column.type, String | Text | JSON)
                and not isinstance(column.type, Enum)
                and (table.name, column.name) not in CODE_COLUMNS
            ]
            found[table.name] = [
                (table.name, name, value)
                for row in rows
                for name in columns
                for value in flat_strings(row[name])
            ]
        if sum(len(ids) for ids in owned.values()) == before:
            break
    return [entry for entries in found.values() for entry in entries]


def test_seed_leaves_no_german_texts_in_exampleton(db_session: Session, settings: Settings) -> None:
    """No name or free text of Exampleton's data is German: comments, notes, loans, records,
    tasks, contacts, shift areas, value lists and the rest (#576).

    The instrument list, the standard roles and the history are the core's and translated on
    display; the hint lines of forScore setlists are written by the core too. The default unit
    "Stück" is stored as "pcs" (#579), the demo users keep their names.
    """
    group = exampleton(db_session)

    texts = texts_of_group(db_session, group)
    tables = {table for table, _column, _text in texts}

    assert {
        "score_set_comments",
        "loans",
        "inventory_maintenance",
        "planning_tasks",
        "planning_contacts",
        "planning_shift_areas",
        "value_lists",
        "planning_notes",
        "planning_feedback",
    } <= tables
    for table, column, value in texts:
        for prefix in CORE_PREFIXES:
            value = value.removeprefix(str(prefix))
        assert not GERMAN_TEXT.search(value), (table, column, value)
        for word in GERMAN_WORDS:
            assert word.lower() not in value.lower(), (table, column, value, word)


def test_seed_gives_a_member_a_calendar_subscription(
    db_session: Session, settings: Settings
) -> None:
    """A member of the festival group has a calendar link with every kind (#604).

    Tasks, general and other meetings and accepted dates of the committee are among what it shows.
    """
    from tutti.calendar_feed.service import feed_entries
    from tutti.models import CalendarFeed

    feeds = db_session.scalars(select(CalendarFeed)).all()
    assert feeds
    feed = feeds[0]
    assert set(feed.kinds) == {
        "organisation.tasks",
        "organisation.shifts",
        "organisation.events",
        "ausschuss.tasks",
        "ausschuss.assemblies",
        "ausschuss.meetings",
        "ausschuss.appointments",
    }
    assert feed.last_fetched_at is not None
    user = db_session.get(User, feed.user_id)
    shown = {item.entry.kind for item in feed_entries(db_session, user, feed.kinds)}
    assert shown >= {kind for kind in feed.kinds if kind.startswith("ausschuss.")}


def test_seed_switches_ausschuss_on_for_the_demo_groups(db_session: Session) -> None:
    """All three demo groups show the module Ausschuss (#592)."""
    groups = all_groups(db_session)

    assert len(groups) == 3
    assert all("ausschuss" in demo.enabled_modules for demo in groups)


def test_seed_switches_inventar_on_for_the_demo_groups(db_session: Session) -> None:
    """All three demo groups show the module Inventar.

    Moved here from ``tests/test_inventar_module.py``, where it seeded the whole demo again (#781).
    """
    groups = all_groups(db_session)

    assert len(groups) == 3
    assert all("inventar" in demo.enabled_modules for demo in groups)


def test_seed_gives_the_demo_groups_inventory(db_session: Session) -> None:
    """The demo groups start with categories and invented items in several areas.

    Moved here from ``tests/test_inventar_pages.py``, where it seeded the whole demo again (#781).
    """
    areas = set(db_session.scalars(select(InventoryItem.area)))
    assert {"instrument", "clothing", "event"} <= areas
    assert db_session.scalars(select(InventoryCategory)).first() is not None


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seed_line_up_has_exactly_one_person_without_read_right(
    db_session: Session, slug: str
) -> None:
    """Two seated members hold the role Ausschuss with an address (#599), one cannot read (#593)."""
    from tutti.modules.ausschuss.seats import seats_without_read

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()

    without = seats_without_read(db_session, group)

    assert len(without) == 1
    assert without[0].function in {"Jugendwart", "Youth leader"}
    holders = db_session.scalars(
        select(Membership)
        .join(membership_roles, membership_roles.c.membership_id == Membership.id)
        .where(membership_roles.c.role_id == standard_role(db_session, group.id, COMMITTEE_KEY).id)
    ).all()
    assert len(holders) == 2
    assert all(
        holder.user.email and holder.user.email.endswith("@example.org") for holder in holders
    )
    from tutti.modules.ausschuss.send import committee_recipients

    # "An Ausschuss senden" offers exactly these two (#599)
    recipients = committee_recipients(db_session, group)
    assert {recipient.membership_id for recipient in recipients} == {
        holder.id for holder in holders
    }


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seed_writes_the_committee_in_every_state(db_session: Session, slug: str) -> None:
    """Each group has rubrics, a template and a meeting in every state of the minutes (#592)."""
    from tutti.models import (
        CommitteeAppointment,
        CommitteeBirthday,
        CommitteeDecision,
        CommitteeMeeting,
        CommitteeRubric,
        CommitteeSeat,
        CommitteeTask,
        CommitteeTaskAssignee,
        CommitteeTemplate,
        CommitteeTopic,
        MeetingKind,
        MeetingStatus,
        TopicStatus,
    )

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()
    meetings = db_session.scalars(
        select(CommitteeMeeting)
        .where(
            CommitteeMeeting.group_id == group.id,
            CommitteeMeeting.imported.is_(False),
            CommitteeMeeting.kind == MeetingKind.COMMITTEE,
        )
        .order_by(CommitteeMeeting.day)
    ).all()

    assert [meeting.status for meeting in meetings] == [
        MeetingStatus.FINAL,
        MeetingStatus.FINAL,
        MeetingStatus.SIGNING,
        MeetingStatus.REVIEW,
        MeetingStatus.RUNNING,
        MeetingStatus.PLANNED,
    ]
    assert all(meeting.snapshot for meeting in meetings[:2])
    assert meetings[1].previous_meeting_id == meetings[0].id
    rubrics = db_session.scalars(
        select(CommitteeRubric).where(CommitteeRubric.group_id == group.id)
    ).all()
    # The eight of the minutes and the six of the general meeting (#755)
    assert len(rubrics) == 14
    template = db_session.scalars(
        select(CommitteeTemplate).where(
            CommitteeTemplate.group_id == group.id, CommitteeTemplate.kind == MeetingKind.COMMITTEE
        )
    ).one()
    assert template.is_default
    assert count_where(db_session, CommitteeSeat, group) >= 3
    decisions = db_session.scalars(
        select(CommitteeDecision).where(CommitteeDecision.group_id == group.id)
    ).all()
    assert any(decision.votes_yes for decision in decisions)
    assert any(decision.amount for decision in decisions)
    # Numbers are given on closing: the closed meetings' decisions have one, the running ones do not
    assert any(decision.number for decision in decisions)
    assert any(decision.number is None for decision in decisions)
    assert any(decision.replaced_by_id for decision in decisions)
    assert any(
        row.seat_id
        for row in db_session.scalars(
            select(CommitteeTaskAssignee).where(CommitteeTaskAssignee.group_id == group.id)
        )
    )
    assert any(
        row.tentative
        for row in db_session.scalars(
            select(CommitteeTaskAssignee).where(CommitteeTaskAssignee.group_id == group.id)
        )
    )
    assert any(
        task.completed_at
        for task in db_session.scalars(
            select(CommitteeTask).where(CommitteeTask.group_id == group.id)
        )
    )
    # Tasks in every state (#597): several people, overdue, ticked off, and one handed to a project
    tasks = db_session.scalars(
        select(CommitteeTask).where(CommitteeTask.group_id == group.id)
    ).all()
    assert any(
        task.status in ("open", "in_progress") and task.due_on and task.due_on < today()
        for task in tasks
    )
    assert any(task.item_id is not None and task.status == "done" for task in tasks)
    assert any(task.handover_id is not None and task.status == "done" for task in tasks)
    per_task = Counter(
        row.task_id
        for row in db_session.scalars(
            select(CommitteeTaskAssignee).where(CommitteeTaskAssignee.group_id == group.id)
        )
    )
    assert max(per_task.values()) >= 2
    assert any(decision.condition for decision in decisions)
    statuses = {
        topic.status
        for topic in db_session.scalars(
            select(CommitteeTopic).where(CommitteeTopic.group_id == group.id)
        )
    }
    assert set(TopicStatus) <= statuses
    # The store shows every view (#598): suggestions for the planned meeting by wish and by
    # waiting, a postponed topic with a course over two meetings, a confidential one
    from tutti.modules.ausschuss.topic_planning import SuggestionReason, suggestions, topic_history

    planned = meetings[-1]
    reasons = {
        entry.reason for entry in suggestions(db_session, group, planned, can_confidential=True)
    }
    assert reasons == set(SuggestionReason)
    deferred = db_session.scalars(
        select(CommitteeTopic).where(
            CommitteeTopic.group_id == group.id, CommitteeTopic.status == TopicStatus.DEFERRED
        )
    ).one()
    assert len(topic_history(db_session, deferred, can_confidential=True)) == 2
    assert any(
        topic.confidential
        for topic in db_session.scalars(
            select(CommitteeTopic).where(CommitteeTopic.group_id == group.id)
        )
    )
    assert count_where(db_session, CommitteeAppointment, group) == 7
    assert count_where(db_session, CommitteeBirthday, group) == 5


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seeded_committee_gives_the_sync_of_the_apps_something_to_show(
    db_session: Session, slug: str
) -> None:
    """A full sync of the demo committee carries the main kinds (#601)."""
    from tutti.modules.ausschuss.sync import changes_since

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()

    page = changes_since(db_session, group, "", None, 1000)

    assert page.full
    assert not page.has_more
    for kind in ("meeting", "item", "decision", "task", "topic"):
        assert page.changed.get(kind), kind


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seed_appointments_show_every_state_of_the_pages(db_session: Session, slug: str) -> None:
    """The demo shows open invitations, a weekend hint, a New Year date (#596)."""
    from tutti.clock import today
    from tutti.models import AppointmentOrigin, AppointmentStatus
    from tutti.modules.ausschuss.appointments import (
        SAME_WEEKEND,
        list_appointments,
        overlap_hints,
    )
    from tutti.modules.ausschuss.birthdays import list_birthdays

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()
    listed = list_appointments(db_session, group)
    assert any(
        a.origin == AppointmentOrigin.INVITATION and a.status == AppointmentStatus.OPEN
        for a in listed
    )
    assert any(a.status == AppointmentStatus.POLLING for a in listed)
    assert any(a.starts_on < today() for a in listed)
    over_new_year = [a for a in listed if a.ends_on and a.ends_on.year != a.starts_on.year]
    assert len(over_new_year) == 1
    ahead = [a for a in listed if a.starts_on >= today()]
    assert any(hint.kind == SAME_WEEKEND for hint in overlap_hints(ahead))
    assert any(b.done for b in list_birthdays(db_session, group))
    assert any(not b.done for b in list_birthdays(db_session, group, first=today()))


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seed_running_meeting_has_results_and_every_attendance_status(
    db_session: Session, slug: str
) -> None:
    """The running meeting has results, all statuses and a guest; closed ones keep them (#595)."""
    from tutti.models import (
        AttendanceStatus,
        CommitteeAttendance,
        CommitteeItem,
        CommitteeMeeting,
        CommitteeSection,
        MeetingKind,
        MeetingStatus,
    )

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()
    meetings = {
        meeting.status: meeting
        for meeting in db_session.scalars(
            select(CommitteeMeeting).where(
                CommitteeMeeting.group_id == group.id,
                CommitteeMeeting.kind == MeetingKind.COMMITTEE,
            )
        )
        if meeting.status != MeetingStatus.FINAL
    }
    running = meetings[MeetingStatus.RUNNING]
    statuses = {
        entry.status
        for entry in db_session.scalars(
            select(CommitteeAttendance).where(CommitteeAttendance.meeting_id == running.id)
        )
    }
    assert {
        AttendanceStatus.PRESENT,
        AttendanceStatus.ONLINE,
        AttendanceStatus.EXCUSED,
        AttendanceStatus.GUEST,
    } <= statuses
    items = db_session.scalars(
        select(CommitteeItem)
        .join(CommitteeSection, CommitteeItem.section_id == CommitteeSection.id)
        .where(CommitteeSection.meeting_id == running.id)
    ).all()
    assert any(item.result for item in items)
    assert any(not item.result for item in items)
    closed = db_session.scalars(
        select(CommitteeMeeting).where(
            CommitteeMeeting.group_id == group.id,
            CommitteeMeeting.status == MeetingStatus.FINAL,
            CommitteeMeeting.imported.is_(False),
            CommitteeMeeting.kind == MeetingKind.COMMITTEE,
        )
    ).all()
    for meeting in closed:
        assert meeting.snapshot["items"]
        assert all(
            entry["result"] for entry in meeting.snapshot["items"] if entry["result"] is not None
        )
        assert any(entry["result"] for entry in meeting.snapshot["items"])
        assert any(
            entry["status"] == AttendanceStatus.GUEST.value
            for entry in meeting.snapshot["attendance"]
        )


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seed_links_the_festival_in_two_meetings_with_a_state_and_a_decision(
    db_session: Session, slug: str
) -> None:
    """Two meetings link the festival, the later one took over its state (#592, #772)."""
    from tutti.models import (
        CommitteeDecisionLink,
        CommitteeItem,
        CommitteeItemLink,
        CommitteeMeeting,
        CommitteeSection,
        MeetingStatus,
        PlanningProject,
    )

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()
    links = db_session.scalars(
        select(CommitteeItemLink).where(CommitteeItemLink.group_id == group.id)
    ).all()
    assert len(links) == 2
    project = db_session.get(PlanningProject, links[0].ref_id)
    assert project is not None and project.group_id == group.id
    meetings = {}
    for link in links:
        assert link.kind == "organisation.project" and link.ref_id == project.id
        assert link.label == project.name
        item = db_session.get(CommitteeItem, link.item_id)
        section = db_session.get(CommitteeSection, item.section_id)
        meetings[link.id] = db_session.get(CommitteeMeeting, section.meeting_id)
    earlier, later = sorted(meetings.values(), key=lambda meeting: meeting.day)
    assert earlier.status == MeetingStatus.FINAL and earlier.day < later.day
    adopted = [link for link in links if link.status_snapshot is not None]
    assert len(adopted) == 1 and adopted[0].taken_at is not None
    assert meetings[adopted[0].id].id == later.id
    assert any(
        link["status_snapshot"] is None and link["ref_id"] == str(project.id)
        for link in earlier.snapshot["links"]
    )
    decision_link = db_session.scalars(
        select(CommitteeDecisionLink).where(CommitteeDecisionLink.group_id == group.id)
    ).one()
    assert decision_link.ref_id == project.id


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seed_planned_meeting_has_markdown_and_items_to_carry_over(
    db_session: Session, slug: str
) -> None:
    """The planned meeting has Markdown in a preparation and open items to take over (#594)."""
    from tutti.models import CommitteeMeeting, MeetingKind, MeetingStatus
    from tutti.modules.ausschuss.agenda import carry_over_candidates
    from tutti.modules.ausschuss.visibility import visible_items

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()
    planned = db_session.scalars(
        select(CommitteeMeeting).where(
            CommitteeMeeting.group_id == group.id,
            CommitteeMeeting.status == MeetingStatus.PLANNED,
            CommitteeMeeting.kind == MeetingKind.COMMITTEE,
        )
    ).one()

    items = visible_items(db_session, planned, True)
    candidates = carry_over_candidates(db_session, planned, can_confidential=False)

    assert any(
        item.preparation and "**" in item.preparation and "\n- " in item.preparation
        for item in items
    )
    assert candidates
    assert not any(item.confidential for item in candidates)


def test_seed_keeps_the_confidential_items_out_for_readers(db_session: Session) -> None:
    """Every group has confidential items, which the filter for readers drops (#592)."""
    from tutti.models import CommitteeMeeting
    from tutti.modules.ausschuss.visibility import visible_items

    group = db_session.scalars(select(Group).where(Group.slug == "musterhausen")).one()
    meetings = db_session.scalars(
        select(CommitteeMeeting).where(CommitteeMeeting.group_id == group.id)
    ).all()
    everything = [item for meeting in meetings for item in visible_items(db_session, meeting, True)]
    ordinary = [item for meeting in meetings for item in visible_items(db_session, meeting, False)]

    assert len(everything) > len(ordinary)
    assert any(item.confidential for item in everything)
    assert not any(item.confidential for item in ordinary)


def count_where(db: Session, model: type, group: Group) -> int:
    """Counts the rows of a model that belong to a group.

    :param db: Database session.
    :param model: A model with ``group_id``.
    :param group: The group.
    :return: Number of rows.
    """
    return db.scalar(select(func.count()).select_from(model).where(model.group_id == group.id))


def test_demo_minutes_can_be_searched(db_session: Session) -> None:
    """A word of a closed demo minute is found and the figures count (#600)."""
    from tutti.modules.ausschuss.search import search
    from tutti.modules.ausschuss.stats import counts

    group = db_session.scalars(select(Group).where(Group.slug == "beispielstadt")).one()

    assert search(db_session, group, True, "Kaufen").total >= 1
    assert counts(db_session, group)["ausschuss.meetings_year"] >= 1


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_demo_start_page_fills_every_card(db_session: Session, slug: str) -> None:
    """The start page of the committee fills every card and the search finds text (#600)."""
    from tutti.access import GroupContext
    from tutti.models import MeetingStatus
    from tutti.modules.ausschuss.overview import overview
    from tutti.modules.ausschuss.search import search

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()
    member = db_session.scalars(
        select(Membership)
        .join(User, Membership.user_id == User.id)
        .where(Membership.group_id == group.id, User.oidc_subject == f"seed:{slug}:0")
    ).one()
    context = GroupContext(
        group=group,
        user=member.user,
        membership=member,
        permissions=frozenset({"ausschuss.lesen", "ausschuss.eigene"}),
    )

    page = overview(db_session, context)

    assert page.next_meeting is not None
    assert page.next_meeting.meeting.status == MeetingStatus.RUNNING
    assert page.next_meeting.items >= 1
    assert page.own_tasks
    assert page.overdue_tasks
    assert page.invitations
    assert page.birthdays
    assert page.last_minutes is not None
    assert page.drafts
    assert page.topics_requested >= 1
    # The confidential agenda item is not counted for a reader without the right
    assert all(
        not item.confidential for section in page.next_meeting.sections for item in section.items
    )
    word = "summer festival" if slug == "exampleton" else "Sommerfest"
    assert search(db_session, group, False, word).total >= 2


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seed_has_one_imported_meeting_of_the_year_before_with_its_original(
    db_session: Session, slug: str
) -> None:
    """A taken-over, closed meeting of last year with a PDF and nothing open (#603)."""
    from tutti.clock import today
    from tutti.models import CommitteeDocument, CommitteeMeeting, CommitteeTask, MeetingStatus

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()
    meeting = db_session.scalars(
        select(CommitteeMeeting).where(
            CommitteeMeeting.group_id == group.id, CommitteeMeeting.imported.is_(True)
        )
    ).one()
    assert meeting.status == MeetingStatus.FINAL and meeting.snapshot
    assert meeting.day.year == today().year - 1
    document = db_session.scalars(
        select(CommitteeDocument).where(CommitteeDocument.meeting_id == meeting.id)
    ).one()
    assert document.content_type == "application/pdf" and not document.confidential
    assert not db_session.scalars(
        select(CommitteeTask).where(CommitteeTask.meeting_id == meeting.id)
    ).all()


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seed_has_a_statute_with_two_versions_and_rules_of_procedure(
    db_session: Session, slug: str
) -> None:
    """Each group has an invented statute of 14 sections in two versions, the older superseded,
    the newer in force with all four kinds of change, and rules of procedure (#752)."""
    from tutti.clock import today
    from tutti.models import BylawKind, BylawStatus, CommitteeBylaw, CommitteeMeeting
    from tutti.modules.ausschuss import bylaws
    from tutti.modules.ausschuss.bylaw_refs import BylawLinks
    from tutti.modules.ausschuss.bylaws import Change

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()
    found = {
        each.kind: each
        for each in db_session.scalars(
            select(CommitteeBylaw).where(CommitteeBylaw.group_id == group.id)
        )
    }
    assert set(found) == {BylawKind.STATUTE, BylawKind.PROCEDURE}
    versions = bylaws.list_versions(db_session, found[BylawKind.STATUTE])
    # The draft of the next version belongs to the planned general meeting (#755)
    assert [each.status for each in versions] == [
        BylawStatus.DRAFT,
        BylawStatus.IN_FORCE,
        BylawStatus.SUPERSEDED,
    ]
    newer, older = (bylaws.outline_of(db_session, each) for each in versions[1:])
    assert len(older) == len(newer) == 14
    # A club name that ends in a period gets no second one ("e.V.." in the first paragraph)
    assert ".." not in " ".join(each.text for section in newer for each in section.paragraphs)
    changes = bylaws.compare(older, newer)
    kinds = {paragraph.change for section in changes for paragraph in section.paragraphs} | {
        section.change for section in changes
    }
    assert {Change.ADDED, Change.CHANGED, Change.REMOVED} <= kinds
    assert len(bylaws.list_versions(db_session, found[BylawKind.PROCEDURE])) == 1

    # The reference "§ 8 Abs. 2" of a demo item becomes a link to the version of its day
    first = db_session.scalars(
        select(CommitteeMeeting)
        .where(CommitteeMeeting.group_id == group.id, CommitteeMeeting.day < today())
        .order_by(CommitteeMeeting.day.desc())
    ).first()
    assert first is not None
    ctx = type("Ctx", (), {"group": group, "can": staticmethod(lambda key: True)})()
    linker = BylawLinks(db_session, ctx).linker_for(first.day)  # type: ignore[arg-type]
    assert linker is not None
    assert any(target for _text, target in linker("Siehe § 8 Abs. 2"))


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seed_writes_the_offices_with_terms_and_elections_due(
    db_session: Session, slug: str
) -> None:
    """The demo has the usual offices, seats with terms and something for "Wahlen fällig" (#753)."""
    from tutti.models import CommitteeSeat, SeatKind
    from tutti.modules.ausschuss.offices import (
        DueReason,
        elections_due,
        office_hints,
        office_history,
        offices_of,
    )

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()

    offices = offices_of(db_session, group)
    assert len(offices) == 8
    assert all(office.bylaw_ref for office in offices)
    due = elections_due(db_session, group)
    assert due.source.value == "setting"
    reasons = {(each.reason, each.overdue) for each in due.seats}
    # The treasurer's term ends before the general meeting, the secretary's has ended, and the
    # youth leader sits on a by-election
    assert (DueReason.TERM_ENDS, False) in reasons
    assert (DueReason.TERM_ENDS, True) in reasons
    assert any(each.reason is DueReason.BY_ELECTION for each in due.seats)
    # An assessor (up to four places, two at least) and the second chair are missing
    assert any(vacancy.office.seats_max == 4 for vacancy in due.vacancies)
    assert any(vacancy.office.is_chair for vacancy in due.vacancies)
    # One person holds two offices; the line-up counts them once
    seats = db_session.scalars(
        select(CommitteeSeat).where(
            CommitteeSeat.group_id == group.id,
            CommitteeSeat.active_to.is_(None),
            CommitteeSeat.office_id.is_not(None),
        )
    ).all()
    people = Counter(seat.membership_id or seat.name for seat in seats)
    assert max(people.values()) == 2
    assert {seat.kind for seat in seats} == {
        SeatKind.ELECTED,
        SeatKind.APPOINTED,
        SeatKind.BY_ELECTION,
    }
    assert {hint.code for hint in office_hints(db_session, group, with_roles=False)} == {
        "chair_staffing"
    }
    # The chronicle holds former holders next to the current ones
    entries = office_history(db_session, group)
    assert any(entry.ends_on is not None for entry in entries)
    assert any(entry.ends_on is None for entry in entries)


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seed_writes_the_general_meetings(db_session: Session, slug: str) -> None:
    """Each group has the template, a closed general meeting and a planned one (#755)."""
    from tutti.clock import today
    from tutti.models import (
        BylawStatus,
        CommitteeBylawVersion,
        CommitteeDecision,
        CommitteeElection,
        CommitteeMeeting,
        CommitteeTemplate,
        DecisionKind,
        MeetingKind,
        MeetingStatus,
    )
    from tutti.modules.ausschuss.assembly import timeline

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()
    template = db_session.scalars(
        select(CommitteeTemplate).where(
            CommitteeTemplate.group_id == group.id,
            CommitteeTemplate.kind == MeetingKind.GENERAL_ASSEMBLY,
        )
    ).one()
    assert not template.is_default
    past, upcoming = db_session.scalars(
        select(CommitteeMeeting)
        .where(
            CommitteeMeeting.group_id == group.id,
            CommitteeMeeting.kind == MeetingKind.GENERAL_ASSEMBLY,
        )
        .order_by(CommitteeMeeting.day)
    ).all()

    assert past.status == MeetingStatus.FINAL and past.snapshot
    assert (past.voters_present, past.guests) == (48, 6)
    assert upcoming.status == MeetingStatus.PLANNED and upcoming.day > today()
    assert upcoming.published_on is not None
    kinds = {
        decision.kind
        for decision in db_session.scalars(
            select(CommitteeDecision).where(CommitteeDecision.group_id == group.id)
        )
    }
    assert {DecisionKind.DISCHARGE, DecisionKind.BYLAW_CHANGE} <= kinds
    adopted = db_session.scalars(
        select(CommitteeElection).where(
            CommitteeElection.meeting_id == past.id, CommitteeElection.adopted_seat_id.is_not(None)
        )
    ).all()
    assert len(adopted) == 2
    due = db_session.scalars(
        select(CommitteeElection).where(CommitteeElection.meeting_id == upcoming.id)
    ).all()
    assert due and all(row.adopted_at is None for row in due)
    drafts = db_session.scalars(
        select(CommitteeBylawVersion).where(
            CommitteeBylawVersion.group_id == group.id,
            CommitteeBylawVersion.status == BylawStatus.DRAFT,
        )
    ).all()
    assert len(drafts) == 1
    line = timeline(db_session, upcoming, can_confidential=True)
    assert [each.late for each in line.motions] == [False, True]
    assert not line.warnings or all(each.code != "notice_late" for each in line.warnings)
    if slug == "exampleton":
        assert "general meeting" in upcoming.title.lower()


@pytest.mark.parametrize("slug", ["beispielstadt", "musterhausen", "exampleton"])
def test_seed_signs_the_closed_minutes_and_leaves_one_line_open(
    db_session: Session, slug: str
) -> None:
    """Closed minutes carry both signatures, one meeting waits for the keeper (#756)."""
    from tutti.models import CommitteeMeeting, CommitteeSignature, MeetingStatus
    from tutti.modules.ausschuss.signing import signing_progress, valid_signatures

    group = db_session.scalars(select(Group).where(Group.slug == slug)).one()
    meetings = db_session.scalars(
        select(CommitteeMeeting).where(
            CommitteeMeeting.group_id == group.id,
            CommitteeMeeting.imported.is_(False),
            CommitteeMeeting.status.in_([MeetingStatus.FINAL, MeetingStatus.SIGNING]),
        )
    ).all()

    waiting = [meeting for meeting in meetings if meeting.status == MeetingStatus.SIGNING]
    assert len(waiting) == 1
    assert signing_progress(db_session, waiting[0]) == (1, 2)
    for meeting in meetings:
        valid = valid_signatures(db_session, meeting)
        assert len(valid) == (1 if meeting.status == MeetingStatus.SIGNING else 2)
        assert all(each.drawing and each.drawing.startswith("M ") for each in valid)
    assert (
        db_session.scalars(
            select(CommitteeSignature).where(CommitteeSignature.revoked_at.is_not(None))
        ).all()
        == []
    )


def test_seed_gives_every_group_templates_and_a_copied_setlist(
    db_session: Session, settings: Settings
) -> None:
    """Each demo group has a setlist and a folder template; the copy names its origin (#854)."""

    for group in all_groups(db_session):
        templates = {
            template.kind: template
            for template in db_session.scalars(
                select(SetlistTemplate).where(SetlistTemplate.group_id == group.id)
            )
        }
        assert set(templates) == {SetlistKind.EVENT, SetlistKind.REPERTOIRE}
        event = templates[SetlistKind.EVENT]
        assert event.name == (
            "Christmas Concert" if group.slug == "exampleton" else "Weihnachtskonzert"
        )
        assert any(entry.kind == SetlistEntryKind.HEADING for entry in event.entries)
        assert any(entry.score_set_id for entry in event.entries)
        assert templates[SetlistKind.REPERTOIRE].entries

        copy_name = "Advent Concert" if group.slug == "exampleton" else "Adventskonzert"
        copy = db_session.scalars(
            select(Setlist).where(Setlist.group_id == group.id, Setlist.name == copy_name)
        ).one()
        assert copy.status == SetlistStatus.PLANNED and copy.entries
        created = db_session.scalars(
            select(ObjectEvent).where(
                ObjectEvent.object_id == copy.id, ObjectEvent.event == "created"
            )
        ).one()
        origin = created.data["origin"]
        assert origin["type"] == "copy"
        assert origin["name"] == (
            "Church Concert" if group.slug == "exampleton" else "Kirchenkonzert"
        )


def test_seed_writes_one_card_index_with_every_state(db_session: Session, seeded: int) -> None:
    """The demo club has about forty people showing every state of the card index (#709)."""
    from tutti.clock import today
    from tutti.models import (
        GroupRole,
        RegisterContact,
        RegisterPerson,
        RegisterStatusPeriod,
        RegisterValue,
        Sharing,
        ValueKind,
    )
    from tutti.modules.mitglieder.erasure import due_and_undated
    from tutti.modules.mitglieder.register import (
        current_areas,
        current_functions,
        current_instruments,
        current_statuses,
        main_status,
    )

    account = default_account(db_session)
    people = db_session.scalars(
        select(RegisterPerson).where(RegisterPerson.account_id == account.id)
    ).all()
    # The family of #716 shares last names with older people; the first by number wins
    by_name: dict[str, RegisterPerson] = {}
    for person in sorted(people, key=lambda each: int(each.member_number), reverse=True):
        by_name[person.last_name] = person
    assert len(people) == 50
    assert len({person.member_number for person in people}) == 50
    # Some people are linked to the demo members, some are not
    linked = [person for person in people if person.user_id]
    assert 2 <= len(linked) < len(people)
    assert all(
        db_session.get(User, person.user_id).oidc_subject.startswith("seed:") for person in linked
    )
    assert all(group.enabled_modules.count("mitglieder") == 1 for group in all_groups(db_session))

    def names(periods: list) -> list[str]:
        return [db_session.get(RegisterValue, period.value_id).name for period in periods]

    # Several running statuses: the main status is the first of the value list
    assert names(current_statuses(db_session, by_name["Altmann"])) == [
        "Passiv/Fördernd",
        "Ehrenmitglied",
    ]
    assert names([main_status(db_session, by_name["Altmann"])]) == ["Passiv/Fördernd"]
    # An ended status and a running one after it
    assert names(current_statuses(db_session, by_name["Bühne"])) == ["Passiv/Fördernd"]
    ended = db_session.scalars(
        select(RegisterStatusPeriod).where(
            RegisterStatusPeriod.person_id == by_name["Bühne"].id,
            RegisterStatusPeriod.valid_to.is_not(None),
        )
    ).all()
    assert names(ended) == ["Aktiv"]
    assert names(current_statuses(db_session, by_name["Weber"])) == ["Ausgetreten"]
    assert names(current_statuses(db_session, by_name["Ruhe"])) == ["Verstorben"]
    # Somebody left on a day nobody knows, for the page "Datenschutz" (#1256)
    _, undated = due_and_undated(db_session, account.id)
    assert [entry.person.last_name for entry in undated] == ["Busch"]
    assert current_areas(db_session, by_name["Weber"]) == []
    assert len(current_areas(db_session, by_name["Schlag"])) == 2
    assert names(current_functions(db_session, by_name["Beispiel"])) == ["1. Vorsitzende(r)"]
    ranks = [row.rank for row in current_instruments(db_session, by_name["Probe"])]
    assert ranks == [1, 2]
    areas = {
        value.name
        for value in db_session.scalars(
            select(RegisterValue).where(
                RegisterValue.account_id == account.id, RegisterValue.kind == ValueKind.AREA
            )
        )
    }
    assert {"Förderverein", "Pausiert", "Stadtkapelle Beispielstadt e.V."} <= areas
    # Value lists show their features: an archived status, a function with a role, relations (#710)
    everything = list(
        db_session.scalars(select(RegisterValue).where(RegisterValue.account_id == account.id))
    )
    assert any(v.kind == ValueKind.STATUS and v.archived for v in everything)
    cashier = next(v for v in everything if v.name == "Kassier(in)")
    assert cashier.role_id is not None
    assert db_session.get(GroupRole, cashier.role_id).group_id == next(
        v.group_id for v in everything if v.name == "Stadtkapelle Beispielstadt e.V."
    )
    relations = {v.name for v in everything if v.kind == ValueKind.RELATION}
    assert {"Ehepartner(in)/Lebenspartner(in)", "Elternteil"} <= relations
    levels = set(
        db_session.scalars(
            select(RegisterContact.sharing)
            .join(RegisterPerson, RegisterPerson.id == RegisterContact.person_id)
            .where(RegisterPerson.account_id == account.id)
        )
    )
    assert levels == {Sharing.INTERN, Sharing.CLUB, Sharing.ASSOCIATION}
    # About twenty running memberships per club area, in every state of the value list
    today_ = today()
    running_areas = Counter(
        db_session.get(RegisterValue, period.value_id).name
        for person in people
        for period in current_areas(db_session, person)
    )
    assert 18 <= running_areas["Stadtkapelle Beispielstadt e.V."] <= 22
    assert 18 <= running_areas["Brassband Musterhausen"] <= 22
    main = Counter(
        db_session.get(RegisterValue, main_status(db_session, person).value_id).name
        for person in people
        if current_statuses(db_session, person)
    )
    assert set(main) == {
        "Aktiv",
        "Passiv/Fördernd",
        "Ehrenmitglied",
        "Extern",
        "Ausgetreten",
        "Verstorben",
    }
    assert main["Aktiv"] >= 25
    # The archived status "Ruhend" appears once in the past, a pair shares a last name
    ruhend = db_session.scalars(
        select(RegisterStatusPeriod)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(RegisterValue.name == "Ruhend")
    ).all()
    assert len(ruhend) == 1
    assert ruhend[0].valid_to is not None and ruhend[0].valid_to < today_
    assert max(Counter(person.last_name for person in people).values()) >= 2
    # Ages reach from youth to seniors, some sheets have a memo and a remark
    ages = [(today_ - person.birth_date).days // 365 for person in people]
    assert min(ages) <= 14 and max(ages) >= 75
    assert sum(1 for person in people if person.memo) >= 4
    assert sum(1 for person in people if person.remark) >= 4


def test_seed_links_demo_people_and_keeps_one_access_link_open(
    db_session: Session, seeded: int
) -> None:
    """Linked demo people hold register memberships; one other person has an open link (#713)."""
    from tutti.clock import now
    from tutti.models import Membership, MembershipSource, RegisterAccessLink, RegisterPerson

    account = default_account(db_session)
    linked = db_session.scalars(
        select(RegisterPerson).where(
            RegisterPerson.account_id == account.id, RegisterPerson.user_id.is_not(None)
        )
    ).all()
    sources = {
        membership.source
        for membership in db_session.scalars(
            select(Membership).where(Membership.user_id.in_([p.user_id for p in linked]))
        )
    }
    assert MembershipSource.REGISTER in sources
    links = db_session.scalars(
        select(RegisterAccessLink).where(RegisterAccessLink.account_id == account.id)
    ).all()
    assert len(links) == 1
    link = links[0]
    assert link.used_at is None and link.revoked_at is None and link.expires_at > now()
    assert len(link.token_hash) == 64
    assert db_session.get(RegisterPerson, link.person_id).user_id is None


def test_seed_functions_give_register_roles(db_session: Session, seeded: int) -> None:
    """A running demo function with a role gives its linked member a register role (#714)."""
    from tutti.models import GroupRole, RoleSource

    rows = db_session.execute(
        select(User.display_name, GroupRole.name, membership_roles.c.source)
        .join(Membership, Membership.user_id == User.id)
        .join(membership_roles, membership_roles.c.membership_id == Membership.id)
        .join(GroupRole, GroupRole.id == membership_roles.c.role_id)
        .where(membership_roles.c.source == RoleSource.REGISTER)
    ).all()
    assert ("Hanna Horn", "Organisation", RoleSource.REGISTER) in [tuple(row) for row in rows]


def test_seed_has_consents_and_one_open_change_notice(db_session: Session, seeded: int) -> None:
    """Linked demo people gave consents themselves, others on paper; one notice is open (#715)."""
    from tutti.models import (
        ChangeGroup,
        ConsentKind,
        RegisterChangeNotice,
        RegisterConsent,
        RegisterPerson,
    )

    account = default_account(db_session)
    rows = db_session.execute(
        select(RegisterConsent, RegisterPerson)
        .join(RegisterPerson, RegisterPerson.id == RegisterConsent.person_id)
        .where(RegisterPerson.account_id == account.id)
    ).all()
    own = [consent for consent, person in rows if consent.changed_by_id == person.user_id]
    assert {c.kind for c in own} >= {ConsentKind.PHOTO_WEB, ConsentKind.BIRTHDAY}
    assert any(not c.granted for c in own)
    assert any(consent.changed_by_id is None for consent, _ in rows)
    notice = db_session.scalars(
        select(RegisterChangeNotice).where(
            RegisterChangeNotice.account_id == account.id,
            RegisterChangeNotice.part == ChangeGroup.ADDRESS,
        )
    ).one()
    assert notice.done_at is None
    assert db_session.get(RegisterPerson, notice.person_id).user_id == notice.changed_by_id


def test_seed_has_printed_parts_in_every_state(db_session: Session, seeded: int) -> None:
    """Every demo group has "Fehlende Noten"; the login of the demo waits for parts (#1467)."""
    from tutti.modules.noten.part_requests import service

    for group in all_groups(db_session):
        found, total = service.list_requests(db_session, group, which=service.PartRequestFilter.ALL)
        assert total == 8 and {each.status for each in found} == set(service.PartRequestStatus)
        assert {each.reason for each in found} == set(service.PartRequestReason)
        assert {each.membership is None for each in found} == {True, False}
        assert [each for each in found if each.score_set is None]
        printable = [each for each in found if service.matching_files(each)]
        assert len(printable) >= 3
        first = db_session.scalar(
            select(Membership)
            .join(User, User.id == Membership.user_id)
            .where(Membership.group_id == group.id, User.oidc_subject == f"seed:{group.slug}:0")
        )
        own, _total = service.own_requests(db_session, first, pending=True)
        assert [each.status.value for each in own] == ["ready", "open"]


def test_seed_has_lists_the_club_made_itself(db_session: Session, seeded: int) -> None:
    """The demo club has own lists that fill, and one whose field is gone (#1439)."""
    from tutti.modules.mitglieder.own_list_table import build_table
    from tutti.modules.mitglieder.own_lists import ListViewer, all_lists

    account = default_account(db_session)
    viewer = ListViewer(restricted=True, fees=True)
    tables = {
        own.name: build_table(db_session, own, viewer) for own in all_lists(db_session, account.id)
    }
    assert set(tables) == {
        "Jugend bis 26",
        "Lehrgang D1",
        "Teilnehmerliste mit Unterschrift",
        "Uniformgrößen",
    }
    gone = tables.pop("Lehrgang D1")
    assert gone.missing and not gone.rows
    assert all(table.rows and not table.missing for table in tables.values())
    assert tables["Teilnehmerliste mit Unterschrift"].groups


def test_seed_has_custom_fields_with_values_and_photos(
    db_session: Session, seeded: int, settings: Settings
) -> None:
    """The demo club has fields of every kind (one for editors), values and six photos (#716)."""
    from tutti.filestore import file_store
    from tutti.models import (
        ChangeGroup,
        ConsentKind,
        FieldKind,
        FieldVisibility,
        RegisterChangeNotice,
        RegisterConsent,
        RegisterField,
        RegisterFieldValue,
        RegisterPerson,
    )

    account = default_account(db_session)
    fields = db_session.scalars(
        select(RegisterField).where(RegisterField.account_id == account.id)
    ).all()
    assert {f.kind for f in fields} == set(FieldKind)
    assert [f.visibility for f in fields].count(FieldVisibility.EDIT) == 1
    values = db_session.scalar(
        select(func.count())
        .select_from(RegisterFieldValue)
        .where(RegisterFieldValue.field_id.in_([f.id for f in fields]))
    )
    assert values > len(fields)
    with_photo = db_session.scalars(
        select(RegisterPerson).where(
            RegisterPerson.account_id == account.id, RegisterPerson.photo_key.is_not(None)
        )
    ).all()
    assert len(with_photo) == 6
    store = file_store(settings)
    assert all(store.size(p.photo_key) == p.photo_size_bytes > 0 for p in with_photo)
    consented = db_session.scalars(
        select(RegisterConsent.person_id).where(
            RegisterConsent.kind == ConsentKind.PHOTO_TUTTI,
            RegisterConsent.granted.is_(True),
            RegisterConsent.person_id.in_([p.id for p in with_photo]),
        )
    ).all()
    assert 0 < len(consented) < len(with_photo)
    assert db_session.scalars(
        select(RegisterChangeNotice).where(
            RegisterChangeNotice.account_id == account.id,
            RegisterChangeNotice.part == ChangeGroup.PHOTO,
        )
    ).all()


def test_seed_has_a_family_external_guardians_and_a_minor_without_one(
    db_session: Session, seeded: int
) -> None:
    """The demo club shows a guardian with a login, external guardians and a lone minor (#716)."""
    from tutti.models import RegisterPerson, RegisterRelation
    from tutti.modules.mitglieder.access import maintainable_people
    from tutti.modules.mitglieder.register import is_external, is_minor, member_count

    account = default_account(db_session)
    people = {
        (p.first_name, p.last_name): p
        for p in db_session.scalars(
            select(RegisterPerson).where(RegisterPerson.account_id == account.id)
        )
    }
    mother = people[("Lena", "Beispiel")]
    assert mother.user_id is not None
    user = db_session.get(User, mother.user_id)
    kept = maintainable_people(db_session, user, account.id)
    assert [p.first_name for p in kept] == ["Lena", "Jonas"]
    assert is_external(db_session, people[("Katrin", "Neumann")])
    assert is_minor(people[("Mila", "Findling")])
    related = {
        r.person_b_id
        for r in db_session.scalars(
            select(RegisterRelation).where(RegisterRelation.account_id == account.id)
        )
    }
    assert people[("Mila", "Findling")].id not in related
    assert people[("Paula", "Neumann")].id in related
    assert member_count(db_session, account.id) < len(people)


def test_seed_has_a_honours_catalogue_with_awarded_planned_and_due_honours(
    db_session: Session, seeded: int
) -> None:
    """The demo club shows every state of the honours: awarded, planned, due this and next year."""
    from tutti.clock import today
    from tutti.models import (
        HonourBasis,
        HonourIssuer,
        HonourState,
        RegisterHonour,
        RegisterPerson,
        RegisterPersonHonour,
        RegisterStatusPeriod,
        RegisterValue,
    )
    from tutti.modules.mitglieder.honorary import open_memberships
    from tutti.modules.mitglieder.honours import due_entries, due_honours

    account = default_account(db_session)
    year = today().year

    catalogue = db_session.scalars(
        select(RegisterHonour).where(RegisterHonour.account_id == account.id)
    ).all()
    entries = db_session.scalars(
        select(RegisterPersonHonour).where(RegisterPersonHonour.account_id == account.id)
    ).all()

    assert len(catalogue) == 12
    assert {e.state for e in entries} == {HonourState.AWARDED, HonourState.PLANNED}
    assert {e.year for e in entries if e.state == HonourState.PLANNED} == {year}
    listed = {entry.honour.basis for entry in due_entries(db_session, account.id, year)}
    assert {HonourBasis.SUPPORTING_YEARS, HonourBasis.TOTAL_YEARS} <= listed
    # One honorary member wants no further honours (#1410)
    unwilling = select(RegisterPerson).where(
        RegisterPerson.account_id == account.id, RegisterPerson.no_honours
    )
    assert db_session.scalars(unwilling).one().last_name == "Engel"
    assert due_entries(db_session, account.id, year + 1)
    # Years on the board in different functions count together (#1454)
    board = [
        entry.functions
        for entry in due_entries(db_session, account.id, year)
        if entry.honour.basis == HonourBasis.FUNCTION_YEARS
    ]
    assert any(len(functions) > 1 for functions in board)
    # A planned honour of the club for somebody who is an honorary member by now (#1442)
    assert len(due_honours(db_session, account.id, year).settled) == 1
    # Somebody may become an honorary member, somebody has the honour without the status (#1441)
    assert HonourBasis.CONDITIONS in listed
    waiting = open_memberships(db_session, account.id, today())
    assert [each.entry.entry.state for each in waiting] == [HonourState.AWARDED]
    # Somebody was in another club before and is due for the association only (#1440)
    former = db_session.scalars(
        select(RegisterStatusPeriod.person_id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(RegisterValue.account_id == account.id, RegisterValue.other_club)
    ).one()
    reached = {
        entry.honour.issuer
        for later in range(year - 1, year + 2)
        for entry in due_entries(db_session, account.id, later)
        if entry.person.id == former and entry.honour.basis == HonourBasis.ACTIVE_YEARS
    }
    issuers = {honour.id: honour.issuer for honour in catalogue}
    held = {issuers[entry.honour_id] for entry in entries if entry.person_id == former}
    assert reached | held == {HonourIssuer.ASSOCIATION}


def test_seed_has_fee_kinds_fees_and_bank_data_and_stores_ibans_only_with_a_key(
    db_session: Session, seeded: int, settings: Settings
) -> None:
    """The demo club has fee kinds, fees and bank data; the IBANs exist only with a key (#719)."""
    from pydantic import SecretStr

    from tutti import data_crypto
    from tutti.models import (
        RegisterBankAccount,
        RegisterCreditor,
        RegisterFeeCharge,
        RegisterFeeKind,
        RegisterFeeRun,
        RegisterMandate,
        RegisterPerson,
        RegisterPersonFee,
        RegisterSettings,
    )
    from tutti.modules.mitglieder import fee_preview
    from tutti.modules.mitglieder.own import own_bank
    from tutti.seed import GROUPS
    from tutti.seed.foerderverein import FEE_KIND, seed_friends_fees
    from tutti.seed.mitglieder import (
        demo_register,
        seed_register_fee_runs,
        seed_register_fees,
    )

    account = default_account(db_session)
    club, friends = (
        db_session.scalars(select(Group).where(Group.slug == slug)).one()
        for slug in ("beispielstadt", "foerderverein")
    )

    kinds = db_session.scalars(
        select(RegisterFeeKind).where(RegisterFeeKind.account_id == account.id)
    ).all()
    banks = db_session.scalars(
        select(RegisterBankAccount).where(RegisterBankAccount.account_id == account.id)
    ).all()
    assert len(kinds) == 5 and any(k.family for k in kinds)
    # One of them belongs to the association with books of its own (#1391)
    (own,) = (k for k in kinds if k.accounting_books_id)
    assert (own.name, own.accounting_books_id) == (FEE_KIND, friends.books_id)
    assert db_session.scalars(select(RegisterCreditor)).one().creditor_id
    assert len(db_session.scalars(select(RegisterMandate)).all()) == 2
    assert db_session.scalars(select(RegisterPersonFee)).all()
    assert db_session.scalars(select(RegisterSettings)).one().creditor_id
    assert len(banks) >= 3 and not any(b.iban_token for b in banks)
    # Without a key nobody is debited, a run still says who owes what (#720)
    closed, draft = db_session.scalars(
        select(RegisterFeeRun)
        .where(RegisterFeeRun.accounting_books_id.is_(None))
        .order_by(RegisterFeeRun.status)
    )
    assert (str(closed.status), closed.debit_count) == ("closed", 0)
    assert closed.charge_count == len(db_session.scalars(select(RegisterFeeCharge)).all()) > 5
    assert fee_preview.build(db_session, settings, draft).positions

    for model in (
        RegisterFeeCharge,
        RegisterFeeRun,
        RegisterMandate,
        RegisterBankAccount,
        RegisterPersonFee,
        RegisterCreditor,
        RegisterSettings,
        RegisterFeeKind,
    ):
        for row in db_session.scalars(select(model)).all():
            db_session.delete(row)
        db_session.flush()
    settings.data_encryption_key = SecretStr(data_crypto.new_key())
    demo = demo_register(db_session, account, [slug for slug, _name in GROUPS])
    assert demo.fresh, "the seed must know its own people again"
    seed_register_fees(db_session, settings, demo)
    stored = [b for b in db_session.scalars(select(RegisterBankAccount)).all() if b.iban_token]
    assert stored and all(b.iban_hint.startswith(("DE", "AT")) for b in stored)
    assert all("3000" not in b.iban_token for b in stored)
    # "Meine Daten" of the member the demo logs in as shows them, too (#1240)
    clara = db_session.scalars(
        select(RegisterPerson).where(
            RegisterPerson.account_id == account.id,
            RegisterPerson.first_name == "Clara",
            RegisterPerson.user_id.is_not(None),
        )
    ).one()
    bank = own_bank(db_session, db_session.get(User, clara.user_id), clara)
    assert bank is not None and bank.iban_hint and bank.mandate_date

    seed_register_fee_runs(db_session, settings, demo)
    closed, draft = db_session.scalars(select(RegisterFeeRun).order_by(RegisterFeeRun.status))
    assert closed.debit_count == 3 and closed.file_token
    preview = fee_preview.build(db_session, settings, draft)
    assert (preview.debits.count, preview.blockers) == (1, ())
    # A second run of the seed adds nothing
    seed_register_fee_runs(db_session, settings, demo)
    assert len(db_session.scalars(select(RegisterFeeRun)).all()) == 2

    # The run of the association collects for itself, from those who signed for it (#1391)
    seed_friends_fees(db_session, settings, club, friends)
    run = db_session.scalars(
        select(RegisterFeeRun).where(RegisterFeeRun.accounting_books_id == friends.books_id)
    ).one()
    preview = fee_preview.build(db_session, settings, run)
    assert (len(preview.positions), preview.debits.count, preview.blockers) == (3, 2, ())


def test_seed_register_start_page_has_a_birthday_and_a_mandate(
    db_session: Session, seeded: int
) -> None:
    """The start page of the demo club lists a birthday and an expiring mandate (#725)."""
    from tutti.clock import today
    from tutti.modules.mitglieder.lists import ROUND_BIRTHDAYS, build_list
    from tutti.modules.mitglieder.people import PeopleFilter
    from tutti.modules.mitglieder.start import mandates_expiring, occasions
    from tutti.modules.mitglieder.stats import counts

    account = default_account(db_session)
    assert any(row.birthday for row in occasions(db_session, account.id, today()))
    # The list of the round birthdays of this year is not empty (#1438)
    assert build_list(db_session, account.id, ROUND_BIRTHDAYS, PeopleFilter(sort="name")).rows
    assert mandates_expiring(db_session, account.id, today())
    group = db_session.scalars(select(Group).where(Group.account_id == account.id)).first()
    figures = counts(db_session, group)
    assert figures["mitglieder.members"] > 0 and figures["mitglieder.average_age"] > 0


def test_the_demo_books_travel_with_the_account(
    db_session: Session, settings: Settings, seeded: int
) -> None:
    """Every table and report of the books is the same after an export and import (#706).

    The demo has locked years, reversals, bank statements, claims, donations, a finished audit,
    cash registers and purchases of other modules.
    """
    account_id = default_account(db_session).id
    before = books_data(db_session, settings, account_id)
    people = register_data(db_session, account_id)

    def reports() -> list[object]:
        years = db_session.scalars(select(AccountingFiscalYear).order_by(AccountingFiscalYear.id))
        return [
            plain((annual_report(db_session, year), sphere_report(db_session, year)))
            for year in years
        ]

    def without_committees(data: dict) -> None:
        # A quarter of the time went into their meetings, and the books know nothing of them
        for group in data["groups"]:
            del group["modules"]["ausschuss"]

    figures = reports()
    linked = select(func.count()).where(PlanningCashRegister.money_account_id.is_not(None))
    registers = db_session.scalar(linked)
    shared = select(func.count()).where(AccountingDocument.source_storage_key.is_not(None))
    receipts = db_session.scalar(shared)
    assert figures and registers and receipts
    empty = {name for name, table in before["tables"].items() if not table["rows"]}
    # The demo has no key for bank data, so nothing to pay with
    assert empty <= {"accounting_payout_details", "accounting_expense_payments"}

    path = export_and_forget(db_session, settings, account_id)
    path = changed(path, lambda books: None, account=without_committees)
    account, notes = import_archive(db_session, settings, path, [make_user(db_session)])
    db_session.commit()
    db_session.expire_all()

    # Who has a login in the card index is asked to connect it again
    assert [note.partition(":")[0] for note in notes] == [
        "Mitglieder mit einer Anmeldung in der Kartei"
    ]
    after = books_data(db_session, settings, account.id)
    assert {name.partition(".")[2] for name in differences(before, after)} == {
        # Members stay with the old installation, the books keep their names
        *("user_id", "created_by_id", "closed_by_id", "approved_by_id", "issued_by_id"),
        *("cancelled_by_id", "first_auditor_id", "second_auditor_id", "notes"),
        # Groups, projects and purchases are new rows here
        *("group_id", "planning_project_id", "source_id"),
        # No mail about a claim goes out again, and the import noted the result of its check
        *("notice", "updated_at"),
    }
    assert reports() == figures
    assert check_books(db_session, account.id) is None
    # The card index comes along whole (#1042), only its rows are new ones
    after_people = register_data(db_session, account.id)
    assert {name: len(table["rows"]) for name, table in after_people["tables"].items()} == {
        name: len(table["rows"]) for name, table in people["tables"].items()
    }
    assert len(after_people["helpers"]) == len(people["helpers"]) > 0
    assert db_session.scalar(shared) == receipts
    group_ids = select(Group.id).where(Group.account_id == account.id)
    assert (
        db_session.scalar(linked.where(PlanningCashRegister.group_id.in_(group_ids))) == registers
    )
