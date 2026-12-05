# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the demo data of ``make seed``."""

from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_user
from tests.helpers import log_in
from tutti.access import load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.demo.users import ensure_demo_users
from tutti.filestore import file_store
from tutti.groups.roles import sync_standard_roles
from tutti.loans.people import person_loans, recipients
from tutti.loans.receipt import build_receipt
from tutti.loans.slip import open_handover
from tutti.loans.terms import slip_terms, terms_for
from tutti.models import (
    AttachmentKind,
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
    ShareLevel,
    UsageDaily,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.importer.forscore import NO_PDF_PREFIX, PENDING_PREFIX
from tutti.modules.inventar.attachment_storage import file_key
from tutti.modules.inventar.loans import LOAN_KIND as ITEM_LOAN_KIND
from tutti.modules.inventar.loans import slip_details
from tutti.modules.inventar.service import categories
from tutti.modules.inventar.types import CUT_OPTIONS
from tutti.modules.noten.folder import jobs
from tutti.modules.noten.forscore_sync.service import MISSING_PREFIX
from tutti.modules.noten.setlists.service import setlist_rows
from tutti.quotas.reconcile import storage_total
from tutti.quotas.usage import current
from tutti.seed import seed
from tutti.seed.forscore import NOT_IN_STOCK
from tutti.seed.forscore import SETLIST as SYNC_SETLIST
from tutti.seed.importer import FORSCORE_SETLIST
from tutti.seed.inventar import CHECKED_TECHNOLOGY, ELECTRICAL_CHECK
from tutti.seed.loans import CLOTHING_TERMS, EQUIPMENT_ROLE
from tutti.seed.members import MEMBERS
from tutti.seed.noten import WEB_LINKS
from tutti.storage import receipt_key, score_file_key
from tutti.web_links import clean_url


def count(db: Session, model: type) -> int:
    """Counts the rows of a model.

    :param db: Database session.
    :param model: Model class to count.
    :return: Number of rows.
    """
    return db.scalar(select(func.count()).select_from(model))


def test_seed_creates_both_groups_with_a_setlist(db_session: Session, settings: Settings) -> None:
    """Both groups share the pieces and get their own score sets and setlist."""
    created_groups = seed(db_session, settings)

    assert created_groups == 2
    assert count(db_session, Group) == 2
    assert count(db_session, Piece) == 5
    assert count(db_session, ScoreSet) == 10
    setlist = db_session.scalars(select(Setlist).where(Setlist.name == "Jahreskonzert")).first()
    assert [row.title or row.text for row in setlist_rows(setlist)][2] == "Pause"


def test_seed_shows_the_incomplete_filter(db_session: Session, settings: Settings) -> None:
    """Each group has an incomplete score set with a comment explaining what is missing."""
    seed(db_session, settings)

    incomplete = db_session.scalars(
        select(ScoreSet).where(ScoreSet.status == ScoreSetStatus.INCOMPLETE)
    ).all()

    assert len(incomplete) == 2
    assert all(score_set.comments for score_set in incomplete)


def test_running_seed_twice_changes_nothing(db_session: Session, settings: Settings) -> None:
    """A second run finds all groups and adds nothing."""
    seed(db_session, settings)

    assert seed(db_session, settings) == 0
    assert count(db_session, ScoreSet) == 10


def test_seed_only_adds_missing_groups(db_session: Session, settings: Settings) -> None:
    """An existing group is skipped and its pieces are reused, not duplicated."""
    make_group(db_session, "musterhausen", "Brassband Musterhausen")

    assert seed(db_session, settings) == 1
    assert count(db_session, Piece) == 5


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
    """Per group 3 sets are complete, 1 lacks Tenorhorn 2 and 1 has a lineup but no files."""
    seed(db_session, settings)
    store = file_store(settings)

    for group in db_session.scalars(select(Group)):
        score_sets = db_session.scalars(select(ScoreSet).where(ScoreSet.group_id == group.id)).all()
        statuses = [score_set.status for score_set in score_sets]
        assert statuses.count(ScoreSetStatus.COMPLETE) == 3
        assert statuses.count(ScoreSetStatus.INCOMPLETE) == 1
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
                assert [comment.body for comment in score_set.comments] == ["Tenorhorn 2 fehlt"]


def test_seeded_members_have_one_instrument_and_the_first_is_notenwart(
    db_session: Session, settings: Settings
) -> None:
    """Invented members carry a ``seed:`` subject and one instrument, the first is an editor."""
    seed(db_session, settings)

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


def test_seed_records_overdue_returned_and_issued_loans(
    db_session: Session, settings: Settings
) -> None:
    """Each group has two overdue and a returned score set loan and open item loans."""
    seed(db_session, settings)

    for group in db_session.scalars(select(Group)):
        loans = db_session.scalars(select(Loan).where(Loan.group_id == group.id)).all()
        sets = [loan for loan in loans if loan.kind == "noten.score_set"]
        overdue = [loan for loan in sets if loan.returned_on is None]
        assert len(overdue) == 2
        assert all(loan.due_on < today() for loan in overdue)
        band = [loan for loan in overdue if loan.recipient_name == "Jugendkapelle Musterdorf"]
        assert band[0].recipient_contact
        assert len([loan for loan in sets if loan.returned_on is not None]) == 1

        open_items = {
            loan.object_id
            for loan in loans
            if loan.kind == "inventar.item" and loan.returned_on is None
        }
        wanted = {
            items_named(db_session, group, name)[0].id
            for name in ("Uniformjacke", "Uniformhose", "Klarinette")
        }
        assert wanted <= open_items


def test_seeded_issued_items_show_their_facts_on_the_slip(
    db_session: Session, settings: Settings
) -> None:
    """The issued clarinet has maker, model and serial number, the uniform set sizes and cuts.

    Sizes since #422, cuts since #493.
    """
    seed(db_session, settings)

    for group in db_session.scalars(select(Group)):
        names = ("Klarinette", "Uniformjacke", "Uniformhose")
        ids = [items_named(db_session, group, name)[0].id for name in names]

        found = slip_details(db_session, group.id, ids)

        assert [found[item_id] for item_id in ids] == [
            "Holzklang Muster KL-20 · Seriennr. HM-20417",
            "Trachten Beispiel · Größe 52 · Schnitt Herren",
            "Trachten Beispiel · Größe 50 · Schnitt Damen",
        ]


def test_seed_gives_the_clothing_categories_value_lists(
    db_session: Session, settings: Settings
) -> None:
    """Uniforms list sizes and colours as a closed list, head wear also takes other sizes (#485)."""
    seed(db_session, settings)

    for group in db_session.scalars(select(Group)):
        found = {c.name: c for c in categories(db_session, group, "clothing")}

        assert found["Uniform"].free_fields == []
        assert found["Uniform"].value_options["colour"] == ["Dunkelblau", "Schwarz"]
        # Both categories list the default cuts, the parts carry them (#493)
        assert found["Uniform"].value_options["cut"] == list(CUT_OPTIONS)
        assert found["Kopfbedeckung"].value_options["cut"] == list(CUT_OPTIONS)
        cuts = {item.details.get("cut") for item in items_named(db_session, group, "Uniformjacke")}
        assert cuts == {"Herren", "Damen"}
        assert found["Kopfbedeckung"].free_fields == ["size"]
        assert found["Kopfbedeckung"].size_options == ["55", "56", "57", "58", "59"]
        assert items_named(db_session, group, "Uniformmütze")[0].details["size"] == "57"
        assert items_named(db_session, group, "Uniformmütze")[0].details["cut"] == "Unisex"
        # Clothing is more than the uniform (#494): a stock of polo shirts in its own category
        assert found["Vereinskleidung"].size_options == ["S", "M", "L", "XL", "XXL"]
        (polo,) = items_named(db_session, group, "Poloshirt")
        assert (polo.area, polo.quantity, polo.details["size"]) == ("clothing", 12, "L")
        assert polo.category_id == found["Vereinskleidung"].id


def test_seed_gives_sound_and_light_kinds_and_intervals_of_inspection(
    db_session: Session, settings: Settings
) -> None:
    """Beschallung and Licht inspect their items (#488), the clothing categories do not."""
    seed(db_session, settings)

    for group in db_session.scalars(select(Group)):
        technology = {c.name: c for c in categories(db_session, group, "technology")}
        for name in CHECKED_TECHNOLOGY:
            assert technology[name].check_kinds == [ELECTRICAL_CHECK, "Sichtprüfung"]
            assert technology[name].check_intervals == [12, 24]
            assert technology[name].check_interval_months == 12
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
    seed(db_session, settings)
    admin = make_user(db_session, "Ada Admin")
    admin.is_admin = True
    db_session.commit()

    for group in db_session.scalars(select(Group)):
        tuba = items_named(db_session, group, "Tuba")[0]
        loan = db_session.scalars(select(Loan).where(Loan.object_id == tuba.id)).one()
        ctx = load_group_context(group.slug, admin, db_session)

        receipt = build_receipt(db_session, ctx, file_store(settings), loan.id)

        assert receipt.returned_by
        assert [line.label.endswith("Tuba") for line in receipt.lines] == [True]
        assert receipt.lines[0].condition_out
        assert receipt.lines[0].condition_in
        assert [line.label.endswith("Uniformjacke") for line in receipt.open_lines] == [True]
        assert not receipt.complete


def test_seed_has_a_uniform_handed_over_in_one_go(db_session: Session, settings: Settings) -> None:
    """Jacket, trousers and cap went to one member on one day, each with its state (#435)."""
    seed(db_session, settings)
    admin = make_user(db_session, "Ada Admin")
    admin.is_admin = True
    db_session.commit()

    for group in db_session.scalars(select(Group)):
        cap = items_named(db_session, group, "Uniformmütze")[0]
        loan = db_session.scalars(select(Loan).where(Loan.object_id == cap.id)).one()
        ctx = load_group_context(group.slug, admin, db_session)

        handover = open_handover(db_session, ctx, loan)

        names = {
            item.name: item.id
            for item in db_session.scalars(
                select(InventoryItem).where(InventoryItem.id.in_([h.object_id for h in handover]))
            )
        }
        assert set(names) == {"Uniformjacke", "Uniformhose", "Uniformmütze"}
        assert len({entry.condition_out for entry in handover}) == 3
        assert {entry.recipient_membership_id for entry in handover} == {
            loan.recipient_membership_id
        }


def test_seed_fills_the_overview_by_person(
    client: TestClient, db_session: Session, settings: Settings
) -> None:
    """A member has scores and items with one overdue, the band has a contact (#433)."""
    seed(db_session, settings)
    admin = make_user(db_session, "Ada Admin")
    admin.is_admin = True
    db_session.commit()

    for group in db_session.scalars(select(Group)):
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
    seed(db_session, settings)

    groups = {group.slug: group for group in db_session.scalars(select(Group))}
    terms = terms_for(db_session, groups["beispielstadt"])
    assert sorted(terms) == ["inventar.clothing", "inventar.instrument"]
    for text in terms.values():
        assert text.startswith("# ")
        assert "\n\n# " in text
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
    seed(db_session, settings)

    groups = {group.slug: group for group in db_session.scalars(select(Group))}
    for slug, terms in (("beispielstadt", CLOTHING_TERMS.strip()), ("musterhausen", None)):
        group = groups[slug]
        loans = {
            loan.object_id: loan
            for loan in db_session.scalars(
                select(Loan).where(Loan.group_id == group.id, Loan.returned_on.is_(None))
            )
        }
        for name in ("Uniformjacke", "Uniformhose"):
            loan = loans[items_named(db_session, group, name)[0].id]
            assert loan.confirmed_at is not None
            assert loan.confirmed_terms == terms
            assert db_session.scalar(
                select(ObjectEvent).where(
                    ObjectEvent.object_id == loan.object_id, ObjectEvent.event == "confirmed"
                )
            )
        clarinet = loans[items_named(db_session, group, "Klarinette")[0].id]
        assert clarinet.confirmed_at is None


def test_seed_has_an_open_damage_report_with_photo_in_beispielstadt(
    db_session: Session, settings: Settings
) -> None:
    """The member with the clarinet reported damage with a photo in Beispielstadt only (#425)."""
    seed(db_session, settings)

    groups = {group.slug: group for group in db_session.scalars(select(Group))}
    group = groups["beispielstadt"]
    clarinet = items_named(db_session, group, "Klarinette")[0]
    loan = db_session.scalars(
        select(Loan).where(Loan.object_id == clarinet.id, Loan.returned_on.is_(None))
    ).one()
    record = db_session.scalars(
        select(InventoryMaintenance).where(InventoryMaintenance.report_kind.is_not(None))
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
    seed(db_session, settings)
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
    """Beispielstadt signs its slips with the guardian line, Musterhausen does not (#420)."""
    seed(db_session, settings)

    groups = {group.slug: group for group in db_session.scalars(select(Group))}
    beispielstadt, musterhausen = groups["beispielstadt"], groups["musterhausen"]
    assert (beispielstadt.slip_signatures, beispielstadt.slip_guardian_line) == (True, True)
    assert (musterhausen.slip_signatures, musterhausen.slip_guardian_line) == (False, False)


def test_seed_stores_the_purchase_receipts(db_session: Session, settings: Settings) -> None:
    """The Ouvertüre has a stored receipt, the Tenorhorn costs and has a receipt document."""
    seed(db_session, settings)
    store = file_store(settings)

    for group in db_session.scalars(select(Group)):
        score_set = db_session.scalars(
            select(ScoreSet)
            .join(Piece)
            .where(ScoreSet.group_id == group.id, Piece.title == "Ouvertüre zur Hauptprobe")
        ).one()
        assert score_set.receipt_stored_name
        key = receipt_key(group.id, score_set.id, score_set.receipt_stored_name)
        assert store.size(key) is not None

        horn = items_named(db_session, group, "Tenorhorn")[0]
        assert horn.purchase_cost is not None
        receipts = db_session.scalars(
            select(InventoryAttachment).where(
                InventoryAttachment.item_id == horn.id, InventoryAttachment.purchase_receipt
            )
        ).all()
        assert [receipt.kind for receipt in receipts] == [AttachmentKind.DOCUMENT]


def test_seed_adds_photos_with_a_cover(db_session: Session, settings: Settings) -> None:
    """Items have photos and at least one of them is the cover picture."""
    seed(db_session, settings)

    for group in db_session.scalars(select(Group)):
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
    seed(db_session, settings)

    for group in db_session.scalars(select(Group)):
        jacket = items_named(db_session, group, "Uniformjacke")[0]
        trousers = items_named(db_session, group, "Uniformhose")[0]
        assert trousers.parent_id == jacket.id


def test_seed_shares_the_sound_equipment_with_the_partner_group(
    db_session: Session, settings: Settings
) -> None:
    """Beispielstadt lets Musterhausen issue the category Beschallung."""
    seed(db_session, settings)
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
    seed(db_session, settings)

    for group in db_session.scalars(select(Group)):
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
    seed(db_session, settings)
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
    seed(db_session, settings)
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
    """Max Mitglied plays Posaune in each group and a second call adds no second instrument."""
    seed(db_session, settings)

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
    assert instruments_of_max() == ["Posaune", "Posaune"]

    ensure_demo_users(db_session)
    db_session.expire_all()
    assert instruments_of_max() == ["Posaune", "Posaune"]


def test_demo_newcomer_starts_the_onboarding_without_an_instrument(
    db_session: Session, settings: Settings
) -> None:
    """Nora Neu shows the onboarding (#534): no instrument, ``welcome``, kept on a second call."""
    seed(db_session, settings)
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
    seed(db_session, settings)
    account_id = db_session.scalars(select(Group.account_id)).first()

    booked = current(db_session, account_id, QuotaMetric.STORAGE)

    assert booked > 0
    assert booked == storage_total(db_session, file_store(settings), account_id)


def test_seed_freezes_the_concert_of_last_month_as_played(
    db_session: Session, settings: Settings
) -> None:
    """The past concert is played on its evening with a snapshot, the next one is planned."""
    seed(db_session, settings)

    played = db_session.scalars(select(Setlist).where(Setlist.name == "Kirchenkonzert")).all()
    planned = db_session.scalars(select(Setlist).where(Setlist.name == "Jahreskonzert")).all()

    assert len(played) == 2 and len(planned) == 2
    for setlist in played:
        assert setlist.status == SetlistStatus.PLAYED
        assert setlist.played_snapshot["rows"]
        assert setlist.played_at.date() == setlist.event_date
    assert all(setlist.event_date > today() for setlist in planned)


def test_seed_creates_a_repertoire_folder_per_group(
    db_session: Session, settings: Settings
) -> None:
    """Beispielstadt sorts its folder by title per category, Musterhausen keeps its order (#408)."""
    seed(db_session, settings)

    by_slug = {
        slug: folder
        for folder, slug in db_session.execute(
            select(Setlist, Group.slug)
            .join(Group, Group.id == Setlist.group_id)
            .where(Setlist.kind == SetlistKind.REPERTOIRE)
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


def test_failed_seed_leaves_no_half_demo(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure late in the seed rolls everything back and removes the files it wrote."""

    def broken(*args: object, **kwargs: object) -> None:
        """Fails like an unexpected error after the files are written."""
        raise RuntimeError("kaputt")

    monkeypatch.setattr("tutti.seed.seed_history", broken)

    with pytest.raises(RuntimeError):
        seed(db_session, settings)

    assert count(db_session, Group) == 0
    assert count(db_session, ScoreSet) == 0
    assert not any(path.is_file() for path in settings.data_dir.rglob("*.pdf"))


def test_failed_import_keeps_the_rest_of_the_demo(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sample import is optional: it ends as failed, the groups are there."""

    def broken(*args: object, **kwargs: object) -> None:
        """Fails like an unreadable PDF."""
        raise RuntimeError("kaputt")

    monkeypatch.setattr("tutti.seed.importer.process_job", broken)

    assert seed(db_session, settings) == 2
    job = db_session.scalars(select(ImportJob)).one()
    assert job.status == ImportJobStatus.FAILED
    assert count(db_session, ScoreSet) == 10


def test_seed_gives_the_charts_purchases_repair_cost_and_due_days(
    db_session: Session, settings: Settings
) -> None:
    """The demo has purchases, a paid tuba repair and issued items with a due day (#373)."""
    seed(db_session, settings)

    for group in db_session.scalars(select(Group)):
        costs = {
            piece_set.purchase_cost
            for piece_set in db_session.scalars(
                select(ScoreSet).where(ScoreSet.group_id == group.id)
            )
            if piece_set.purchase_cost is not None and piece_set.purchase_date is not None
        }
        assert {Decimal("89.90"), Decimal("42.00")} <= costs

        # Musterhausen borrows the speakers, so only Beispielstadt owns them
        owned = [("Klarinette", "1290.00")]
        if group.slug == "beispielstadt":
            owned.append(("Aktivlautsprecher", "890.00"))
        for name, cost in owned:
            item = items_named(db_session, group, name)[0]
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
    seed(db_session, settings)

    march = db_session.scalars(select(Piece).where(Piece.title == "Marsch der Probenmuffel")).one()
    choral = db_session.scalars(
        select(Piece).where(Piece.title == "Abendlied am Dirigentenpult")
    ).one()

    assert (march.musical_key, march.time_signature, march.tempo_bpm) == ("Eb", "2/4", 116)
    assert (choral.musical_key, choral.time_signature, choral.tempo_bpm) == (None, None, None)


def test_seed_takes_over_a_forscore_backup(db_session: Session, settings: Settings) -> None:
    """The backup fills difficulty and keywords, keeps Tutti's tempo and drafts its setlist."""
    seed(db_session, settings)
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
    seed(db_session, settings)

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
    seed(db_session, settings)

    for group in db_session.scalars(select(Group)):
        ties = items_named(db_session, group, "Krawatte")[0]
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
    seed(db_session, settings)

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
