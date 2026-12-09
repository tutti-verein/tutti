# SPDX-License-Identifier: AGPL-3.0-or-later
"""One object per path parameter, owned by the foreign group of the isolation sweep."""

import uuid
from datetime import date, time

from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_project, make_task, make_user
from tutti.config import Settings
from tutti.filestore import file_store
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
    PlanningAttachment,
    PlanningReference,
    PlanningReservation,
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
    ShiftRoleKind,
)
from tutti.modules.organisation.blueprint import (
    Blueprint,
    ChecklistPlan,
    MilestonePlan,
    PackagePlan,
    TaskPlan,
    read_template,
)
from tutti.modules.organisation.bring import (
    CategoryValues,
    PledgeValues,
    add_pledge,
    create_category,
)
from tutti.modules.organisation.bring_slips import SlipTemplateValues, create_slip_template
from tutti.modules.organisation.checklists import ChecklistValues, ItemValues, create_checklist
from tutti.modules.organisation.checklists import items as checklist_items
from tutti.modules.organisation.contacts import ContactValues, create_contact, link_contact
from tutti.modules.organisation.documents import file_key, preview_key
from tutti.modules.organisation.feedback import create_feedback
from tutti.modules.organisation.helpers import PersonValues, add_requests, create_person
from tutti.modules.organisation.notes import NoteValues, create_note
from tutti.modules.organisation.plan_templates import create_template
from tutti.modules.organisation.service import (
    MilestoneValues,
    PackageValues,
    Person,
    create_milestone,
    create_package,
)
from tutti.modules.organisation.shifts import (
    AreaValues,
    AssignmentValues,
    DayValues,
    RoleValues,
    ShiftValues,
    add_assignment,
    create_area,
    create_day,
    create_role,
    create_shift,
)

# These objects are shared by all groups, so there is no foreign copy to reach for
# "field" names a field with suggestions, the values come from the group of the path; "type_path"
# names a fixed object type of the inventory; "scope" a scope of loan terms that every group with
# the module has (#419); "kind" a kind of list of makers, models or locations (#490); "print_kind"
# a kind of printed sheet and "side" a side of its preview (#607)
GLOBAL_PARAMETERS = {
    "instrument_id",
    "synonym_id",
    "page",
    "field",
    "type_path",
    "scope",
    "kind",
    "print_kind",
    "side",
}

# Bytes of the stored files of the sample photo; the routes send them as they are
SAMPLE_FILE = b"sample"


def store_sample_files(db: Session, settings: Settings, objects: dict[str, str]) -> None:
    """Writes the files of the sample photo into the file store of the running test.

    The world is built once per module, but every test has a file store of its own, so the files
    cannot be created with the rows. Without them the photo routes would answer 404 for the sample
    and the sweep could not tell that from a refused request (#620).

    :param db: Database session of the test.
    :param settings: Settings of the test, they name the file store.
    :param objects: Result of ``build_foreign_objects``.
    """
    photo = db.get_one(PlanningAttachment, uuid.UUID(objects["photo_id"]))
    store = file_store(settings)
    store.write_bytes(file_key(photo), SAMPLE_FILE)
    store.write_bytes(str(preview_key(photo)), SAMPLE_FILE)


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
    # A project of the foreign group (#443)
    project = make_project(db, foreign, "Fremdes Sommerfest")
    # A work package and a task of it, assigned to the foreign member (#444)
    package = create_package(db, foreign, project, PackageValues(name="Fremde Getränke"))
    db.commit()
    task = make_task(db, project, "Fremde Aufgabe", assignee_membership_id=membership.id)
    milestone = create_milestone(
        db, foreign, project, MilestoneValues(name="Fremder Meilenstein", due_on=date(2030, 5, 1))
    )
    # A checklist with one item assigned to the foreign member (#447)
    checklist = create_checklist(
        db,
        foreign,
        project,
        ChecklistValues(name="Fremde Packliste"),
        [ItemValues(title="Fremder Punkt", assignee=Person(membership_id=membership.id))],
    )
    # A note, a document without file, a contact and its link to the project (#449)
    note = create_note(db, foreign, project, NoteValues(title="Fremde Notiz"), None)
    document = PlanningAttachment(
        group_id=foreign.id,
        project_id=project.id,
        kind=AttachmentKind.DOCUMENT,
        filename="fremd.pdf",
        stored_name="fremd.pdf",
        content_type="application/pdf",
        size_bytes=1,
        sha256="0" * 64,
    )
    db.add(document)
    contact = create_contact(db, foreign, ContactValues(name="Fremder Kontakt"))
    contact_link = link_contact(db, foreign, project, contact.id, "Fremde Rolle")
    # A helper of the card index and its request for the project (#542)
    helper = create_person(db, foreign, PersonValues(last_name="Fremd", first_name="Helga"))
    helper_request = add_requests(db, foreign, project, [helper.id])[0]
    # A shift plan with a day, an area, a shift, a place and a duty (#541)
    shift_day = create_day(db, foreign, project, DayValues(date(2027, 7, 3)))
    shift_area = create_area(db, foreign, project, AreaValues("Fremde Kasse"))
    shift = create_shift(
        db, foreign, project, ShiftValues(shift_area.id, shift_day.id, time(10), time(12))
    )
    shift_assignment = add_assignment(db, foreign, shift, AssignmentValues(person_id=helper.id))
    shift_role = create_role(
        db,
        foreign,
        project,
        RoleValues(shift_day.id, ShiftRoleKind.FIRST, person_id=helper.id),
    )
    # A category of the list to bring with a pledge of the helper (#544)
    # A slip template of the group, used by the category (#608)
    slip_template = create_slip_template(db, foreign, SlipTemplateValues(name="Fremder Zettel"))
    bring_category = create_category(
        db,
        foreign,
        project,
        CategoryValues(shift_day.id, "Fremder Kuchen", 10, slip_template_id=slip_template.id),
    )
    bring_pledge = add_pledge(db, foreign, bring_category, PledgeValues(person_id=helper.id))
    # The item reserved for the project and the setlist linked to it (#453)
    reservation = PlanningReservation(
        group_id=foreign.id,
        project_id=project.id,
        kind="inventar.item",
        object_id=item.id,
        quantity=1,
        starts_on=date(2030, 7, 1),
        ends_on=date(2030, 7, 2),
    )
    reference = PlanningReference(
        group_id=foreign.id, project_id=project.id, kind="noten.setlist", object_id=setlist.id
    )
    db.add_all([reservation, reference])
    db.commit()
    # A feedback entry of the foreign member about the shift (#620)
    feedback, _created = create_feedback(db, foreign, project, "Fremdes Feedback", foreign_user)
    # A photo of that entry with a file and a preview; ``store_sample_files`` writes them (#620)
    feedback_photo = PlanningAttachment(
        group_id=foreign.id,
        project_id=project.id,
        feedback_id=feedback.id,
        kind=AttachmentKind.PHOTO,
        filename="fremd.jpg",
        stored_name="fremd-foto.jpg",
        preview_stored_name="fremd-foto-vorschau.jpg",
        content_type="image/jpeg",
        size_bytes=len(SAMPLE_FILE),
        preview_size_bytes=len(SAMPLE_FILE),
        sha256="1" * 64,
    )
    db.add(feedback_photo)
    db.commit()
    checklist_item = checklist_items(db, checklist)[0]
    # A template made from the project, with one entry of every kind (#448)
    template = create_template(
        db,
        foreign,
        Blueprint(
            name="Fremde Vorlage",
            packages=[PackagePlan(key="p", name="Fremdes Paket")],
            tasks=[TaskPlan(key="t", title="Fremde Aufgabe", due=-7)],
            milestones=[MilestonePlan(key="m", name="Fremder Meilenstein", due=-1)],
            checklists=[ChecklistPlan(key="c", name="Fremde Liste")],
        ),
    )
    db.commit()
    plan = read_template(db, template)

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
        "print_kind": "info_sheet",
        "side": "front",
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
        "project_id": str(project.id),
        "package_id": str(package.id),
        "task_id": str(task.id),
        "milestone_id": str(milestone.id),
        "checklist_id": str(checklist.id),
        "checklist_item_id": str(checklist_item.id),
        "note_id": str(note.id),
        "document_id": str(document.id),
        "contact_id": str(contact.id),
        "contact_link_id": str(contact_link.id),
        "helper_id": str(helper.id),
        "helper_request_id": str(helper_request.id),
        "shift_day_id": str(shift_day.id),
        "shift_area_id": str(shift_area.id),
        "shift_id": str(shift.id),
        "shift_assignment_id": str(shift_assignment.id),
        "feedback_id": str(feedback.id),
        "photo_id": str(feedback_photo.id),
        "shift_role_id": str(shift_role.id),
        "bring_category_id": str(bring_category.id),
        "bring_pledge_id": str(bring_pledge.id),
        "slip_template_id": str(slip_template.id),
        "reservation_id": str(reservation.id),
        "reference_id": str(reference.id),
        "template_id": str(template.id),
        "template_package_id": plan.packages[0].key,
        "template_task_id": plan.tasks[0].key,
        "template_milestone_id": plan.milestones[0].key,
        "template_checklist_id": plan.checklists[0].key,
    }
