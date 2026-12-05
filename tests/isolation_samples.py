# SPDX-License-Identifier: AGPL-3.0-or-later
"""One object per path parameter, owned by the foreign group of the isolation sweep."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tutti.models import (
    AttachmentKind,
    FolderExport,
    FolderExportFormat,
    Group,
    GroupRole,
    ImportJob,
    Instrument,
    InstrumentSynonym,
    InventoryAttachment,
    InventoryCategory,
    InventoryCount,
    InventoryCountEntry,
    InventoryItem,
    InventoryMaintenance,
    InventoryShare,
    Loan,
    MaintenanceKind,
    MaintenanceStatus,
    MemberInstrument,
    Piece,
    QuotaProfile,
    RecipientKind,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetComment,
    ScoreSetStatus,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    ShareLevel,
)

# These objects are shared by all groups, so there is no foreign copy to reach for
# "field" names a field with suggestions, the values come from the group of the path; "type_path"
# names a fixed object type of the inventory; "scope" a scope of loan terms that every group with
# the module has (#419); "kind" a kind of list of makers, models or locations (#490)
GLOBAL_PARAMETERS = {"instrument_id", "synonym_id", "page", "field", "type_path", "scope", "kind"}


def build_foreign_objects(db: Session, foreign: Group) -> dict[str, str]:
    """Creates one object per path parameter inside the foreign group.

    :param db: Database session, committed at the end.
    :param foreign: Group the current user does not belong to.
    :return: Path parameter name mapped to the id of its foreign object.
    """
    foreign_user = make_user(db, "Fremder")
    membership = add_member(db, foreign, foreign_user, Role.MEMBER)

    instrument = db.scalars(select(Instrument).limit(1)).one()
    synonym = db.scalars(
        select(InstrumentSynonym).where(InstrumentSynonym.instrument_id == instrument.id).limit(1)
    ).one()

    own_instrument = MemberInstrument(membership_id=membership.id, instrument_id=instrument.id)
    piece = Piece(account_id=foreign.account_id, title="Fremdes Stück")
    score_set = ScoreSet(group_id=foreign.id, piece=piece, status=ScoreSetStatus.COMPLETE)
    comment = ScoreSetComment(score_set=score_set, author_id=foreign_user.id, body="Fremde Notiz")
    score_file = ScoreFile(
        score_set=score_set,
        role=ScoreFileRole.PART,
        instrument_id=instrument.id,
        stored_name="fremd.pdf",
        sha256="0" * 64,
        size_bytes=1,
        page_count=1,
    )
    setlist = Setlist(group_id=foreign.id, name="Fremde Setlist", kind=SetlistKind.CONCERT)
    import_job = ImportJob(
        group_id=foreign.id,
        filename="fremd.pdf",
        stored_name="fremd.pdf",
        sha256="0" * 64,
        size_bytes=1,
        page_count=1,
    )
    profile = QuotaProfile(name="Profil für den Sweep")
    db.add(profile)
    role = GroupRole(group_id=foreign.id, name="Fremde Rolle")
    db.add(role)
    db.flush()
    db.add_all([own_instrument, piece, score_set, comment, score_file, setlist, import_job, role])
    db.flush()
    entry = SetlistEntry(
        group_id=foreign.id,
        setlist_id=setlist.id,
        position=0,
        kind=SetlistEntryKind.PIECE,
        score_set_id=score_set.id,
    )
    loan = Loan(
        group_id=foreign.id,
        kind="noten.score_set",
        object_id=score_set.id,
        recipient_kind=RecipientKind.TEXT,
        recipient_name="Fremde Kapelle",
        issued_on=date(2026, 1, 1),
    )
    # A grant of the foreign group to a second group of its own account
    partner = make_group(db, f"{foreign.slug}-partner", account=foreign.account)
    share = InventoryShare(
        group_id=foreign.id, recipient_group_id=partner.id, level=ShareLevel.READ
    )
    db.add_all([entry, loan, share])
    # An instrument of the foreign group in one of its categories; its area matches the
    # "type_path" sample, so only the group can make the item unreachable
    category = InventoryCategory(
        group_id=foreign.id, area="instrument", name="Fremde Kategorie", number_prefix="FR"
    )
    db.add(category)
    db.flush()
    item = InventoryItem(
        group_id=foreign.id,
        area="instrument",
        category_id=category.id,
        number="FR-0001",
        name="Fremde Tuba",
    )
    db.add(item)
    db.flush()
    # An open loan of the item, for the routes of the inventory that take loans of items (#209)
    item_loan = Loan(
        group_id=foreign.id,
        kind="inventar.item",
        object_id=item.id,
        recipient_kind=RecipientKind.TEXT,
        recipient_name="Fremde Person",
        issued_on=date(2026, 1, 1),
    )
    # A repair of the item, for the routes of maintenance records (#212)
    record = InventoryMaintenance(
        group_id=foreign.id,
        item_id=item.id,
        kind=MaintenanceKind.REPAIR,
        status=MaintenanceStatus.OPEN,
        description="Fremde Reparatur",
        reported_on=date(2026, 1, 1),
    )
    # An open stocktaking with the item, for the routes of counts (#241)
    count = InventoryCount(group_id=foreign.id, area="instrument")
    count.entries = [
        InventoryCountEntry(
            item_id=item.id,
            number=item.number,
            name=item.name,
            unit="Stück",
            single=True,
            expected_quantity=1,
        )
    ]
    # A photo of the item, for the routes of attachments (#203); no file needed, the sweep
    # never gets past the lookup
    attachment = InventoryAttachment(
        group_id=foreign.id,
        item_id=item.id,
        kind=AttachmentKind.PHOTO,
        filename="fremd.jpg",
        stored_name="fremd.jpg",
        content_type="image/jpeg",
        size_bytes=1,
        sha256="0" * 64,
    )
    # A large folder download of the foreign member (#408), built or not makes no difference
    folder_export = FolderExport(
        group_id=foreign.id,
        user_id=foreign_user.id,
        setlist_id=setlist.id,
        format=FolderExportFormat.PDF,
        cache_key="0" * 64,
    )
    db.add_all([item_loan, record, count, attachment, folder_export])
    db.commit()

    return {
        "instrument_id": str(instrument.id),
        "synonym_id": str(synonym.id),
        "comment_id": str(comment.id),
        "entry_id": str(entry.id),
        "file_id": str(score_file.id),
        "job_id": str(import_job.id),
        "loan_id": str(loan.id),
        "page": "1",
        "field": "noten.composer",
        "type_path": "instruments",
        "scope": "noten",
        "kind": "location",
        "member_instrument_id": str(own_instrument.id),
        "membership_id": str(membership.id),
        "role_id": str(role.id),
        "account_id": str(foreign.account_id),
        "piece_id": str(piece.id),
        "profile_id": str(profile.id),
        "user_id": str(foreign_user.id),
        "score_set_id": str(score_set.id),
        "setlist_id": str(setlist.id),
        "share_id": str(share.id),
        "category_id": str(category.id),
        "item_id": str(item.id),
        "inventory_number": item.number,
        "item_loan_id": str(item_loan.id),
        "maintenance_id": str(record.id),
        "count_id": str(count.id),
        "count_entry_id": str(count.entries[0].id),
        "attachment_id": str(attachment.id),
        "export_id": str(folder_export.id),
    }
