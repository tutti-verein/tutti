# SPDX-License-Identifier: AGPL-3.0-or-later
"""One object per path parameter, owned by the foreign group of the isolation sweep."""

import uuid
from datetime import date, time
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import (
    add_member,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_group,
    make_project,
    make_task,
    make_user,
)
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import (
    AccountExport,
    AttachmentKind,
    BylawKind,
    ChangeGroup,
    CommitteeDecisionLink,
    CommitteeItemLink,
    CommitteeMeetingVersion,
    ContactKind,
    ExportState,
    FieldKind,
    FolderExport,
    FolderExportFormat,
    Group,
    GroupRole,
    HonourBasis,
    HonourState,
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
    MeetingKind,
    MemberInstrument,
    Piece,
    PlanningAttachment,
    PlanningReference,
    PlanningReservation,
    QuotaProfile,
    RecipientKind,
    RegisterBankAccount,
    RegisterChangeNotice,
    RegisterContact,
    RegisterFeeKind,
    RegisterField,
    RegisterHonour,
    RegisterPerson,
    RegisterPersonFee,
    RegisterPersonHonour,
    RegisterPersonQualification,
    RegisterRelation,
    RegisterSettings,
    RegisterStatusPeriod,
    RegisterTeacher,
    RegisterValue,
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
    SetlistTemplate,
    ShareLevel,
    ShiftRoleKind,
    ValueKind,
)
from tutti.modules.ausschuss import bylaws as committee_bylaws
from tutti.modules.ausschuss.appointments import AppointmentValues as CommitteeAppointmentValues
from tutti.modules.ausschuss.appointments import create_appointment as create_committee_appointment
from tutti.modules.ausschuss.assembly import ElectionValues
from tutti.modules.ausschuss.assembly import create_election as create_committee_election
from tutti.modules.ausschuss.birthdays import BirthdayValues as CommitteeBirthdayValues
from tutti.modules.ausschuss.birthdays import create_birthday as create_committee_birthday
from tutti.modules.ausschuss.common import Person as CommitteePerson
from tutti.modules.ausschuss.decisions import DecisionValues as CommitteeDecisionValues
from tutti.modules.ausschuss.decisions import create_decision as create_committee_decision
from tutti.modules.ausschuss.documents import add_link as add_committee_link
from tutti.modules.ausschuss.offices import OfficeValues, create_office
from tutti.modules.ausschuss.rubrics import create_rubric
from tutti.modules.ausschuss.seats import SeatValues, create_seat
from tutti.modules.ausschuss.snapshot import build_snapshot
from tutti.modules.ausschuss.tasks import TaskValues as CommitteeTaskValues
from tutti.modules.ausschuss.tasks import create_task as create_committee_task
from tutti.modules.ausschuss.templates import SectionValues, TemplateValues
from tutti.modules.ausschuss.templates import create_template as create_committee_template
from tutti.modules.noten.setlists.types import setlist_types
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
# a kind of printed sheet and "side" a side of its preview (#607); "module" a module key of the
# export of one module (#924); "value_id" a value of the card
# index and "person_id" a person of it, which belong to the account that all groups of the world
# share, "period_id" a status period of that person and "period_kind" the history it belongs to
# (#710, #711, #712; the foreign account is covered in test_register_values_api.py and
# test_register_people_api.py and test_register_periods_api.py), "own_contact_id" a contact of that
# person and "notice_id" a change notice of it (#715, covered in test_register_own.py), "field_id" a
# custom field of the card index (#716, covered in test_register_fields.py), "relation_id" a
# relation of that person (#716, covered in test_register_relations.py), "honour_id" an honour of
# the catalogue and "honour_entry_id" an honour of a person (#717, covered in
# test_register_honours.py) and "qualification_entry_id" a qualification of a person (#718, covered
# in test_register_qualifications.py), "fee_kind_id" a fee kind and "fee_id" a fee of a person
# (#719, covered in test_register_fees.py), "list_kind" a list of the card index (#723, covered in
# test_register_lists.py)
GLOBAL_PARAMETERS = {
    "module",
    "instrument_id",
    "synonym_id",
    "page",
    "field",
    "type_path",
    "scope",
    "kind",
    "list_kind",
    "print_kind",
    "side",
    "value_id",
    "person_id",
    "field_id",
    "relation_id",
    "honour_id",
    "honour_entry_id",
    "qualification_entry_id",
    "fee_kind_id",
    "fee_id",
    "period_id",
    "period_kind",
    "own_contact_id",
    "notice_id",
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
    setlist_type = setlist_types(db, foreign)[0]
    setlist = Setlist(
        group_id=foreign.id,
        name="Fremde Setlist",
        kind=SetlistKind.EVENT,
        type=setlist_type,
    )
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
    # A value of the card index of the account (#710); the groups of the world share one account
    register_value = RegisterValue(
        account_id=foreign.account_id, kind=ValueKind.STATUS, name="Fremder Status"
    )
    db.add(register_value)
    register_person = RegisterPerson(
        account_id=foreign.account_id, member_number="1", last_name="Fremd"
    )
    db.add(register_person)
    db.flush()
    register_period = RegisterStatusPeriod(
        person_id=register_person.id, value_id=register_value.id, valid_from=date(2020, 1, 1)
    )
    db.add(register_period)
    register_contact = RegisterContact(
        person_id=register_person.id, kind=ContactKind.EMAIL, value="fremd@beispiel.example"
    )
    register_notice = RegisterChangeNotice(
        account_id=foreign.account_id, person_id=register_person.id, part=ChangeGroup.ADDRESS
    )
    register_field = RegisterField(
        account_id=foreign.account_id, name="Fremdes Feld", kind=FieldKind.TEXT, position=0
    )
    register_other = RegisterPerson(
        account_id=foreign.account_id, member_number="2", first_name="Fritz", last_name="Fremd"
    )
    db.add(register_other)
    db.flush()
    register_relation = RegisterRelation(
        account_id=foreign.account_id,
        person_a_id=register_other.id,
        kind_value_id=register_value.id,
        person_b_id=register_person.id,
    )
    register_honour = RegisterHonour(
        account_id=foreign.account_id, name="Fremde Ehrung", basis=HonourBasis.NONE
    )
    db.add(register_honour)
    db.flush()
    register_entry = RegisterPersonHonour(
        account_id=foreign.account_id,
        person_id=register_person.id,
        honour_id=register_honour.id,
        state=HonourState.AWARDED,
        year=2020,
        awarded_on=date(2020, 5, 1),
    )
    register_qualification = RegisterPersonQualification(
        account_id=foreign.account_id,
        person_id=register_person.id,
        kind_value_id=register_value.id,
        obtained_on=date(2020, 5, 1),
    )
    db.add_all(
        [
            register_contact,
            register_notice,
            register_field,
            register_relation,
            register_entry,
            register_qualification,
        ]
    )
    db.add(RegisterTeacher(person_id=register_person.id, account_id=foreign.account_id))
    register_fee_kind = RegisterFeeKind(
        account_id=foreign.account_id, name="Fremder Beitrag", amount=Decimal("10.00")
    )
    db.add(register_fee_kind)
    db.flush()
    register_fee = RegisterPersonFee(
        account_id=foreign.account_id,
        person_id=register_person.id,
        fee_kind_id=register_fee_kind.id,
        valid_from=date(2020, 1, 1),
    )
    db.add_all(
        [
            register_fee,
            RegisterBankAccount(person_id=register_person.id, account_id=foreign.account_id),
            RegisterSettings(account_id=foreign.account_id, creditor_id=""),
        ]
    )
    db.add_all([own_instrument, piece, score_set, comment, score_file, setlist, import_job, role])
    db.flush()
    setlist_template = SetlistTemplate(
        group_id=foreign.id, kind=SetlistKind.EVENT, name="Fremde Vorlage"
    )
    db.add(setlist_template)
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
    # A finished export of one module of the foreign group (#728); the file does not exist
    module_export = AccountExport(
        account_id=foreign.account_id,
        group_id=foreign.id,
        module_key="noten",
        state=ExportState.DONE,
        file_name="export-sample.zip",
    )
    db.add_all([item_loan, record, count, attachment, folder_export, module_export])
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
    # A rubric, a template that lists it and a seat of the committee (#593); the path parameter
    # ``template_id`` already names the template of Organisation
    committee_rubric = create_rubric(db, foreign, "Fremde Rubrik")
    committee_template = create_committee_template(
        db,
        foreign,
        TemplateValues(
            name="Fremde Sitzungsvorlage", sections=[SectionValues(committee_rubric.id)]
        ),
    )
    committee_seat = create_seat(db, foreign, SeatValues(CommitteePerson(name="Fremder Kassier")))
    # An office of the committee (#753)
    committee_office = create_office(db, foreign, OfficeValues("Fremdes Amt"))
    # A meeting with a section and an item of the committee (#594); the path parameter ``item_id``
    # already names the inventory item, so the agenda item is ``committee_item_id``
    committee_meeting = make_committee_meeting(db, foreign, title="Fremde Sitzung")
    # A general meeting for the routes of #755 (member view and elections answer only for it)
    committee_meeting.kind = MeetingKind.GENERAL_ASSEMBLY
    # An earlier version of reopened minutes (#756); ``meeting_version_id`` as ``version_id``
    # already names the version of a regulation
    committee_meeting_version = CommitteeMeetingVersion(
        group_id=foreign.id,
        meeting_id=committee_meeting.id,
        snapshot=build_snapshot(db, committee_meeting),
        snapshot_sha256="a" * 64,
        reopened_reason="Fremder Grund",
    )
    db.add(committee_meeting_version)
    db.flush()
    committee_election = create_committee_election(
        db, foreign, committee_meeting, ElectionValues(office_name="Fremdes Amt")
    )
    committee_section = make_committee_section(db, foreign, committee_meeting, "Fremde Rubrik")
    committee_item = make_committee_item(db, foreign, committee_section, "Fremder Punkt")
    # A decision and a task at that item (#597); the task is ``committee_task_id`` because
    # ``task_id`` already names the task of a project of the organisation
    committee_decision = create_committee_decision(
        db, foreign, committee_meeting, CommitteeDecisionValues(text="Fremder Beschluss")
    )
    committee_task = create_committee_task(
        db, foreign, committee_meeting, CommitteeTaskValues(title="Fremde Aufgabe")
    )
    # The item and the decision are linked to the foreign project (#772); the path parameters are
    # ``committee_item_link_id`` and ``committee_decision_link_id`` because ``link_id`` is taken
    committee_item_link = CommitteeItemLink(
        group_id=foreign.id,
        item_id=committee_item.id,
        kind="organisation.project",
        ref_id=project.id,
        label=project.name,
    )
    committee_decision_link = CommitteeDecisionLink(
        group_id=foreign.id,
        decision_id=committee_decision.id,
        kind="organisation.project",
        ref_id=project.id,
        label=project.name,
    )
    db.add_all([committee_item_link, committee_decision_link])
    db.flush()
    # A topic of the topic store (#598)
    committee_topic = make_committee_topic(db, foreign, "Fremdes Thema")
    # A link of that meeting (#599); the path parameter is ``committee_document_id`` because
    # ``document_id`` already names the document of a project of the organisation
    committee_document = add_committee_link(db, committee_meeting, "https://example.org/fremd")
    # An appointment and a birthday of the committee (#596)
    committee_appointment = create_committee_appointment(
        db, foreign, CommitteeAppointmentValues(title="Fremder Termin", starts_on=date(2027, 6, 5))
    )
    committee_birthday = create_committee_birthday(
        db, foreign, CommitteeBirthdayValues(name="Fremder Geburtstag", day=date(2027, 6, 6))
    )
    # A statute with one version in force (#752); ``at`` finds it, the sweep needs no draft
    committee_bylaw = committee_bylaws.create_bylaw(
        db, foreign, BylawKind.STATUTE, "Fremde Satzung"
    )
    committee_bylaw_version = committee_bylaws.create_version(db, committee_bylaw, None)
    committee_bylaws.replace_outline(
        db,
        committee_bylaw_version,
        [committee_bylaws.SectionInput("1", "Fremd", [committee_bylaws.ParagraphInput("Fremd.")])],
    )
    committee_bylaws.adopt_version(
        db, committee_bylaw_version, adopted_on=date(2020, 1, 1), adopted_by="Fremde MV"
    )
    committee_bylaws.put_in_force(db, committee_bylaw_version, in_force_from=date(2020, 1, 1))
    # The pages of the administration change drafts only: a second version for them (#752)
    committee_bylaw_draft = committee_bylaws.create_version(db, committee_bylaw, None)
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
        "list_kind": "address",
        "print_kind": "info_sheet",
        "side": "front",
        "member_instrument_id": str(own_instrument.id),
        "membership_id": str(membership.id),
        "role_id": str(role.id),
        "value_id": str(register_value.id),
        "person_id": str(register_person.id),
        "period_id": str(register_period.id),
        "period_kind": "status",
        "own_contact_id": str(register_contact.id),
        "notice_id": str(register_notice.id),
        "field_id": str(register_field.id),
        "relation_id": str(register_relation.id),
        "honour_id": str(register_honour.id),
        "honour_entry_id": str(register_entry.id),
        "qualification_entry_id": str(register_qualification.id),
        "fee_kind_id": str(register_fee_kind.id),
        "fee_id": str(register_fee.id),
        "account_id": str(foreign.account_id),
        "piece_id": str(piece.id),
        "profile_id": str(profile.id),
        "user_id": str(foreign_user.id),
        "score_set_id": str(score_set.id),
        "setlist_id": str(setlist.id),
        "type_id": str(setlist_type.id),
        "setlist_type_id": str(setlist_type.id),
        "setlist_template_id": str(setlist_template.id),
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
        "module_export_id": str(module_export.id),
        # The module of that sample export; the API routes of the export name it in the path (#924)
        "module": module_export.module_key,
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
        "rubric_id": str(committee_rubric.id),
        "committee_template_id": str(committee_template.id),
        "seat_id": str(committee_seat.id),
        "office_id": str(committee_office.id),
        "meeting_id": str(committee_meeting.id),
        "committee_item_id": str(committee_item.id),
        "section_id": str(committee_section.id),
        "committee_item_link_id": str(committee_item_link.id),
        "committee_decision_link_id": str(committee_decision_link.id),
        "decision_id": str(committee_decision.id),
        "election_id": str(committee_election.id),
        "meeting_version_id": str(committee_meeting_version.id),
        "committee_task_id": str(committee_task.id),
        "topic_id": str(committee_topic.id),
        "committee_document_id": str(committee_document.id),
        "appointment_id": str(committee_appointment.id),
        "birthday_id": str(committee_birthday.id),
        "bylaw_id": str(committee_bylaw.id),
        "version_id": str(committee_bylaw_version.id),
        "pos": "0",
        "index": "0",
        "form_name": "paste",
        "committee_bylaw_id": str(committee_bylaw.id),
        "committee_bylaw_version_id": str(committee_bylaw_draft.id),
        "template_package_id": plan.packages[0].key,
        "template_task_id": plan.tasks[0].key,
        "template_milestone_id": plan.milestones[0].key,
        "template_checklist_id": plan.checklists[0].key,
    }
